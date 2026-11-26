"""Accounts (S2): Keycloak set up through its admin API (in memory here), the groups, OIDC clients for the apps,
the gateway's sign-in in front of apps without their own, and the people actions of blueprint 3.9a."""
from __future__ import annotations

import hashlib
import json
import re
import stat

import pytest

from s2tools import act, box, kc_client, kc_groups_of, kc_user, realm, request, Engine
from quorate import identity as registry
from quorate.errors import SetupError
from quorate.modules import identity as idm
from quorate.modules import _idhelpers as h

OTP = re.compile(r"^[A-Za-z2-9]{4}(-[A-Za-z2-9]{4}){3}$")


def test_first_apply_makes_the_realm_groups_and_quorates_own_admin_access(tmp_path):
    ctx, kc = box(tmp_path)
    rep = realm(kc)["rep"]
    assert rep["displayName"] == "Quorate" and rep["registrationAllowed"] is False and rep["bruteForceProtected"]
    assert rep["passwordPolicy"] == idm.CONSUMER_POLICY and rep["accessTokenLifespan"] >= 600
    names = {g["name"] for g in realm(kc)["groups"].values()}
    assert names == set(registry.groups(False))
    scope = next(s for s in realm(kc)["scopes"].values() if s["name"] == "groups")
    assert scope["protocolMappers"][0]["config"]["claim.name"] == "groups" and scope["id"] in realm(kc)["default_scopes"]
    # the first-start client is gone; Quorate's own one is in master with the admin role
    master = kc.realm("master")["clients"].values()
    assert not any(c["clientId"] == "quorate-bootstrap" for c in master)
    assert any(c["clientId"] == "quorate-setup" and c["secret"] == ctx.secrets.get("identity.admin-client")
               for c in master)
    # admins may use Keycloak's own console for the realm; the profile asks for no email or names
    mgmt = next(c for c in realm(kc)["clients"].values() if c["clientId"] == "realm-management")
    assert realm(kc)["role_maps"] and all(not a.get("required") for a in realm(kc)["profile"]["attributes"]
                                          if a["name"] in ("email", "firstName", "lastName"))
    assert realm(kc)["profile"]["unmanagedAttributePolicy"] == "ADMIN_EDIT" and mgmt
    # the administrator who ran the setup is the first person, an administrator
    assert kc_groups_of(kc, "admin") == {"quorate-admins", "quorate-users"}
    assert "» Added you (admin) as the first person, in Administrators" in ctx.lines
    secret = tmp_path / "etc/quorate/secrets/identity.admin-client"
    assert stat.S_IMODE(secret.stat().st_mode) == 0o600


def test_the_stack_runs_on_loopback_with_its_secrets_in_env(tmp_path):
    ctx, _ = box(tmp_path)
    env = (tmp_path / "srv/stacks/identity/.env").read_text()
    assert stat.S_IMODE((tmp_path / "srv/stacks/identity/.env").stat().st_mode) == 0o600
    for name in ("KC_DB_PASSWORD", "KC_BOOTSTRAP_SECRET", "OAUTH2_PROXY_COOKIE_SECRET", "OAUTH2_PROXY_CLIENT_SECRET"):
        assert re.search(rf"^{name}=\S{{16,}}$", env, re.M), name
    assert "OAUTH2_PROXY_GODEBUG=" in env and "KC_FEATURES" not in env
    assert "KC_FIPS" not in (tmp_path / "srv/stacks/identity/keycloak.env").read_text()
    assert ctx.runner.ran("docker", "compose") and any("identity" in c and " up " in f" {c} "
                                                        for c in ctx.runner.commands)
    routes = json.loads((tmp_path / "etc/quorate/routes.json").read_text())["routes"]
    auth = next(r for r in routes if r["host"] == "auth.quorate.home.arpa")
    assert auth["upstream"] == "http://127.0.0.1:8950" and auth["module"] == "identity"


def test_cookie_secret_is_a_length_oauth2_proxy_takes(tmp_path):
    ctx, _ = box(tmp_path)
    env = dict(l.split("=", 1) for l in (tmp_path / "srv/stacks/identity/.env").read_text().splitlines()
               if "=" in l and not l.startswith("#"))
    assert len(env["OAUTH2_PROXY_COOKIE_SECRET"]) in (16, 24, 32)


def test_every_requested_oidc_client_is_made_with_the_apps_secret(tmp_path):
    ctx, kc = box(tmp_path)
    client = ctx.identity.oidc_client("jellyfin", ["/sso/OID/redirect/quorate"], name="Jellyfin", route="jellyfin")
    assert client.ready and client.issuer == "https://auth.quorate.home.arpa/realms/quorate"
    assert Engine(ctx).apply(request(identity={}), only=["identity"])
    made = kc_client(kc, "jellyfin")
    assert made["secret"] == client.secret() and made["redirectUris"] == [
        "https://jellyfin.quorate.home.arpa/sso/OID/redirect/quorate"]
    scope = next(s["id"] for s in realm(kc)["scopes"].values() if s["name"] == "groups")
    assert scope in made["_scopes"] and made["attributes"]["quorate.managed"] == "true"
    proxy = kc_client(kc, "oauth2-proxy")
    assert "https://dockge.quorate.home.arpa/oauth2/callback" in proxy["redirectUris"]
    assert "https://plex.quorate.home.arpa/oauth2/callback" not in proxy["redirectUris"]
    # a client nobody asks for any more goes
    ctx.identity.remove("jellyfin")
    assert kc_client(kc, "jellyfin") is None


def test_the_gateway_asks_for_the_sign_in_in_front_of_apps_without_their_own(tmp_path):
    ctx, _ = box(tmp_path)
    conf = (tmp_path / "etc/nginx/conf.d/quorate.conf").read_text()
    blocks = {m.group(1): m.group(0) for m in re.finditer(r"server \{\n(?:(?!\n\}).)*?server_name (\S+);.*?\n\}",
                                                          conf, re.S)}
    dockge = blocks["dockge.quorate.home.arpa"]
    assert "auth_request /oauth2/auth;" in dockge and "allowed_groups=quorate-admins" in dockge
    assert "error_page 401 = /oauth2/sign_in;" in dockge and "proxy_pass http://127.0.0.1:8951;" in dockge
    assert "proxy_set_header Remote-User $quorate_user;" in dockge
    homepage = blocks["homepage.quorate.home.arpa"]
    assert "auth_request /oauth2/auth;" in homepage and "allowed_groups" not in homepage
    sonarr = blocks["sonarr.quorate.home.arpa"]
    assert re.search(r"location \^~ /api/ \{\n\s+auth_request off;\n\s+proxy_pass http://127.0.0.1:8989;", sonarr)
    for open_app in ("plex", "jellyfin", "romm"):
        assert "auth_request" not in blocks.get(f"{open_app}.quorate.home.arpa", ""), open_app
    auth = blocks["auth.quorate.home.arpa"]
    assert "auth_request" not in auth and "proxy_buffer_size 32k;" in auth and "ssl_verify_client" not in auth


def test_the_gate_choice_keeps_later_apps_gated_by_default(tmp_path):
    ctx, _ = box(tmp_path, identity={"gate": ["homepage"]})
    assert idm.gated_routes(ctx) == ["homepage"]
    cfg = ctx.store.config("identity")
    cfg["gate_known"] = [r for r in cfg["gate_known"] if r != "tdarr"]      # tdarr came after the choice
    assert idm.gated_routes(ctx) == ["homepage", "tdarr"]


def test_no_gate_while_accounts_are_off_or_broken(tmp_path):
    ctx, kc = box(tmp_path)
    kc.down = True
    assert not Engine(ctx).apply(request(identity={}), only=["identity"])
    conf = (tmp_path / "etc/nginx/conf.d/quorate.conf").read_text()
    assert "auth_request" not in conf           # a dead sign-in must not lock every app
    kc.down = False
    assert Engine(ctx).apply(request(identity={"enabled": False}), only=["identity"])
    assert "auth_request" not in (tmp_path / "etc/nginx/conf.d/quorate.conf").read_text()


def test_dod_realm_policy_lockout_sessions_and_fips_warning(tmp_path):
    ctx, kc = box(tmp_path, "dod-server")
    rep = realm(kc)["rep"]
    assert "length(15)" in rep["passwordPolicy"] and "hashAlgorithm(pbkdf2-sha512)" in rep["passwordPolicy"]
    assert "passwordHistory(5)" in rep["passwordPolicy"]
    assert rep["failureFactor"] == 3 and rep["ssoSessionIdleTimeout"] == 900 and rep["rememberMe"] is False
    assert {g["name"] for g in realm(kc)["groups"].values()} == set(registry.groups(True))
    env = (tmp_path / "srv/stacks/identity/.env").read_text()
    assert "OAUTH2_PROXY_GODEBUG=fips140=on" in env
    assert "KC_FEATURES" not in (tmp_path / "srv/stacks/identity/keycloak.env").read_text()
    assert any("WITHOUT FIPS mode" in l for l in ctx.lines)
    # MFA for administrators by default in DOD
    assert "CONFIGURE_TOTP" in kc_user(kc, "admin")["requiredActions"]
    health = Engine(ctx).modules[[m.id for m in Engine(ctx).modules].index("identity")].health(ctx.scoped("identity"))
    assert "not in FIPS mode" in health["detail"]


def test_dod_fips_mode_with_the_bouncy_castle_files(tmp_path, monkeypatch):
    fake = []
    for i in range(4):
        data = f"jar {i}".encode()
        fake.append((f"bc-{i}.jar", f"https://example.invalid/{i}", hashlib.sha256(data).hexdigest(), data))
    monkeypatch.setattr(idm, "BCFIPS", tuple(x[:3] for x in fake))
    ctx, _ = box(tmp_path, "dod-server", apply=False)
    src = tmp_path / "var/lib/quorate/identity/bcfips"
    src.mkdir(parents=True)
    for name, _, _, data in fake:
        (src / name).write_bytes(data)
    (src / "bc-3.jar").write_bytes(b"tampered")
    assert Engine(ctx).apply(request(gateway={"enabled": True}, identity={"enabled": True}))
    assert "KC_FEATURES" not in (tmp_path / "srv/stacks/identity/keycloak.env").read_text()
    assert any("does not match its known checksum" in l for l in ctx.lines)
    (src / "bc-3.jar").write_bytes(fake[3][3])
    assert Engine(ctx).apply(request(identity={}), only=["identity"])
    env = (tmp_path / "srv/stacks/identity/keycloak.env").read_text()
    assert "KC_FEATURES=fips" in env and "KC_FIPS_MODE=strict" in env
    assert (tmp_path / "srv/appdata/keycloak/providers/bc-0.jar").read_bytes() == b"jar 0"


def test_the_real_bouncy_castle_list_is_pinned():
    names = [n for n, _, _ in idm.BCFIPS]
    assert names == ["bc-fips-2.1.3.jar", "bctls-fips-2.1.25.jar", "bcpkix-fips-2.1.13.jar", "bcutil-fips-2.1.8.jar"]
    assert all(u.startswith("https://repo1.maven.org/maven2/org/bouncycastle/") and len(s) == 64
               for _, u, s in idm.BCFIPS)


def test_smart_card_sign_in_needs_the_cas_then_sets_the_flow_and_nginx(tmp_path):
    ctx, kc = box(tmp_path, "dod-server")
    assert not Engine(ctx).apply(request(identity={"cac": True}), only=["identity"])
    assert any("no certificate authorities" in l for l in ctx.lines)
    (tmp_path / "etc/sssd/pki").mkdir(parents=True)
    (tmp_path / "etc/sssd/pki/sssd_auth_ca_db.pem").write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n")
    assert Engine(ctx).apply(request(identity={"cac": True}), only=["identity"])
    assert realm(kc)["rep"]["browserFlow"] == "quorate-browser"
    x509 = next(e for e in realm(kc)["flows"]["quorate-browser"] if e.get("providerId") == "auth-x509-client-username-form")
    assert x509["requirement"] == "ALTERNATIVE" and x509["level"] == 0
    cfg = realm(kc)["configs"][x509["authenticationConfig"]]["config"]
    assert cfg["x509-cert-auth.mapper-selection.user-attribute-name"] == "cac_upn"
    conf = (tmp_path / "etc/nginx/conf.d/quorate.conf").read_text()
    auth = conf.split("server_name auth.quorate.internal;", 1)[1].split("\n}", 1)[0]
    assert "ssl_verify_client optional_no_ca;" in auth and "ssl-client-cert $ssl_client_escaped_cert" in auth
    assert (tmp_path / "srv/appdata/keycloak/truststores/smartcard-cas.pem").is_file()
    assert Engine(ctx).apply(request(identity={"cac": False}), only=["identity"])
    assert realm(kc)["rep"]["browserFlow"] == "browser"


# --------------------------------------------------------------------------------------------------- people
def test_add_person_gives_a_one_time_password_and_a_sign_in_qr(tmp_path):
    ctx, kc = box(tmp_path)
    r = act(ctx, "identity", "add_person", {"username": "Aroha", "name": "Aroha Smith", "email": "",
                                            "groups": ["family", "media"]})
    assert OTP.match(r["secret"]) and r["qr"] == r["url"] == "https://auth.quorate.home.arpa/realms/quorate/account"
    assert "aroha" in r["message"] and r["values"]["person"]["groups"] == ["family", "media", "quorate-users"]
    user = kc_user(kc, "aroha")
    assert user["_password"] == r["secret"] and user["_temporary"] and "UPDATE_PASSWORD" in user["requiredActions"]
    assert user["email"] == "aroha@quorate.home.arpa" and user["emailVerified"]           # made up: apps need one
    people = act(ctx, "identity", "list_people")["values"]["people"]
    row = next(p for p in people if p["username"] == "aroha")
    assert row["email"] == "" and row["state"] == "invited" and row["name"] == "Aroha Smith"
    assert set(row) >= {"username", "name", "email", "groups", "devices", "state"}
    assert r["secret"] not in json.dumps(people) and r["secret"] not in (tmp_path / "etc/quorate/setup.json").read_text()
    log = (tmp_path / "var/log/quorate/accounts.log").read_text()
    assert '"action": "add_person"' in log and r["secret"] not in log


def test_add_person_refusals(tmp_path):
    ctx, kc = box(tmp_path)
    for payload, words in (({"username": "root"}, "kept for the system"), ({"username": "1x"}, "User name"),
                           ({"username": "tv-room"}, "kept for the system"),
                           ({"username": "kid", "groups": ["wizards"]}, "Unknown group"),
                           ({"username": "kid", "email": "not-an-email"}, "Email")):
        with pytest.raises(SetupError, match=words):
            act(ctx, "identity", "add_person", payload)
    act(ctx, "identity", "add_person", {"username": "kid"})
    with pytest.raises(SetupError, match="already someone"):
        act(ctx, "identity", "add_person", {"username": "kid"})


def test_invitations_by_email_need_a_mail_server(tmp_path):
    ctx, kc = box(tmp_path)
    with pytest.raises(SetupError, match="need a mail server"):
        act(ctx, "identity", "add_person", {"username": "nan", "email": "nan@example.com", "invite": "email"})
    assert not any(u["username"] == "nan" for u in realm(kc)["users"].values())   # nothing half-made
    assert Engine(ctx).apply(request(identity={"mail": True, "mail_host": "mail.example.com", "mail_from":
                                               "quorate@example.com", "mail_user": "q", "mail_password": "pw-123"}),
                             only=["identity"])
    smtp = realm(kc)["rep"]["smtpServer"]
    assert smtp["host"] == "mail.example.com" and smtp["starttls"] == "true" and smtp["password"] == "pw-123"
    assert "pw-123" not in (tmp_path / "etc/quorate/setup.json").read_text()
    r = act(ctx, "identity", "add_person", {"username": "nan", "email": "nan@example.com", "invite": "email"})
    assert "secret" not in r and "nan@example.com" in r["message"] and r["qr"]
    assert kc_user(kc, "nan")["_emails"] == [["UPDATE_PASSWORD"]]


def test_set_groups_reset_and_remove(tmp_path):
    ctx, kc = box(tmp_path)
    act(ctx, "identity", "add_person", {"username": "jim2", "groups": ["quorate-admins"]})
    r = act(ctx, "identity", "set_groups", {"username": "jim2", "groups": ["media"]})
    assert kc_groups_of(kc, "jim2") == {"media", "quorate-users"} and "Media" in r["message"]
    first = kc_user(kc, "jim2")["_password"]
    r = act(ctx, "identity", "reset_person", {"username": "jim2"})
    assert OTP.match(r["secret"]) and r["secret"] != first and kc_user(kc, "jim2")["_password"] == r["secret"]
    assert ("POST", "/admin/realms/quorate/users/%s/logout" % kc_user(kc, "jim2")["id"]) in kc.calls
    r = act(ctx, "identity", "remove_person", {"username": "jim2"})
    assert "cannot sign in" in r["message"] and not any(u["username"] == "jim2" for u in realm(kc)["users"].values())
    with pytest.raises(SetupError, match="nobody called"):
        act(ctx, "identity", "reset_person", {"username": "jim2"})


def test_the_last_administrator_stays(tmp_path):
    ctx, kc = box(tmp_path)
    with pytest.raises(SetupError, match="last administrator"):
        act(ctx, "identity", "set_groups", {"username": "admin", "groups": ["media"]})
    with pytest.raises(SetupError, match="last administrator"):
        act(ctx, "identity", "remove_person", {"username": "admin"})
    act(ctx, "identity", "add_person", {"username": "ana", "groups": ["quorate-admins"]})
    with pytest.raises(SetupError, match="yourself"):
        act(ctx, "identity", "remove_person", {"username": "admin"})
    act(ctx, "identity", "set_groups", {"username": "admin", "groups": ["media"]})


def test_admin_password_is_new_each_time(tmp_path):
    ctx, kc = box(tmp_path)
    a = act(ctx, "identity", "admin_password")["secret"]
    b = act(ctx, "identity", "admin_password")["secret"]
    assert OTP.match(a) and a != b and kc_user(kc, "admin")["_password"] == b


def test_dod_one_time_passwords_meet_the_policy(tmp_path):
    ctx, kc = box(tmp_path, "dod-server")
    r = act(ctx, "identity", "add_person", {"username": "patel", "name": "S. Patel", "email": "s.patel@example.mil",
                                            "groups": ["cipher-analysts"], "cac_upn": "1234567890@mil"})
    pw = r["secret"]
    assert len(pw) >= 15 and re.search(r"[A-Z]", pw) and re.search(r"[a-z]", pw) and re.search(r"\d", pw) and "-" in pw
    assert kc_user(kc, "patel")["attributes"]["cac_upn"] == ["1234567890@mil"]
    with pytest.raises(SetupError, match="Unknown group"):
        act(ctx, "identity", "add_person", {"username": "kid", "groups": ["family"]})     # no family in DOD


def test_actions_before_setup_and_while_keycloak_is_down(tmp_path):
    ctx, kc = box(tmp_path, apply=False)
    with pytest.raises(SetupError, match="not set up yet"):
        act(ctx, "identity", "list_people")
    ctx, kc = box(tmp_path / "b")
    kc.down = True
    with pytest.raises(SetupError, match="does not answer"):
        act(ctx, "identity", "list_people")


def test_devices_per_person_come_from_remote_access_when_it_lists_them(tmp_path, monkeypatch):
    ctx, kc = box(tmp_path)
    act(ctx, "identity", "add_person", {"username": "aroha"})
    monkeypatch.setattr(h, "has_action", lambda c, m, n: (m, n) == ("remote-access", "list_devices"))
    monkeypatch.setattr(h, "call_action", lambda c, m, n, p: {"values": {"devices": [
        {"id": "1", "owner": "aroha"}, {"id": "2", "owner": "aroha"}, {"id": "3", "owner": None}]}})
    rows = {p["username"]: p for p in act(ctx, "identity", "list_people")["values"]["people"]}
    assert rows["aroha"]["devices"] == 2 and rows["admin"]["devices"] == 0


# --------------------------------------------------------------------------------------------- computer accounts
def test_desktop_people_can_get_a_computer_account(tmp_path):
    ctx, kc = box(tmp_path, "consumer-desktop")
    r = act(ctx, "identity", "add_person", {"username": "mere", "name": "Mere", "groups": ["family"],
                                            "os_account": True})
    useradd = ctx.runner.find("useradd")
    assert useradd and useradd[-1].cmd[-1] == "mere" and r["secret"] not in " ".join(useradd[-1].cmd)
    chpasswd = ctx.runner.find("chpasswd")[-1]
    assert chpasswd.input == f"mere:{r['secret']}\n" and r["secret"] not in " ".join(chpasswd.cmd)
    assert not ctx.runner.find("chage")
    assert "also for this computer" in r["message"]
    assert kc_user(kc, "mere")["attributes"]["quorate_os"] == ["quorate"]


def test_dod_desktop_accounts_must_change_the_password_first(tmp_path):
    ctx, kc = box(tmp_path, "dod-desktop")
    act(ctx, "identity", "add_person", {"username": "chen", "groups": ["auditors"], "os_account": True})
    assert ctx.runner.find("chage")[-1].cmd == ("chage", "--lastday", "0", "chen")


def test_an_existing_computer_account_is_linked_not_taken_over(tmp_path):
    ctx, kc = box(tmp_path, "consumer-desktop")
    with open(tmp_path / "etc/passwd", "a") as fh:
        fh.write("tama:x:1001:1001:Tama:/home/tama:/bin/bash\n")
    with pytest.raises(SetupError, match="already has an account"):
        act(ctx, "identity", "add_person", {"username": "tama", "os_account": True})
    act(ctx, "identity", "add_person", {"username": "tama", "os_account": True, "use_existing": True})
    assert not ctx.runner.find("chpasswd") and kc_user(kc, "tama")["attributes"]["quorate_os"] == ["existing"]


def test_servers_never_make_computer_accounts(tmp_path):
    ctx, _ = box(tmp_path)
    act(ctx, "identity", "add_person", {"username": "kid", "os_account": True})
    assert not ctx.runner.find("useradd")


# ---------------------------------------------------------------------------------------------------- helpers
def test_password_helpers():
    for _ in range(50):
        pw = h.device_password()
        assert len(pw) == 24 and any(c in h.DEVICE_SYMBOLS for c in pw) and pw[0].isalnum()
        assert h.device_password(16, symbols=False).isalnum()
        assert OTP.match(h.one_time_password())
    assert len(h.device_password(4)) == 12 and len(h.device_password(500)) == 64
    assert h.clean_name("a:b\nc,d") == "a b c d"


def test_dry_run_keeps_keycloak_in_a_file_between_commands(tmp_path):
    from coretools import server
    ctx = server(tmp_path)
    assert Engine(ctx).apply(request(gateway={"enabled": True}, identity={"enabled": True}, vault={"enabled": False}))
    store = tmp_path / "var/lib/quorate/identity/dry-run-keycloak.json"
    assert store.is_file() and stat.S_IMODE(store.stat().st_mode) == 0o600
    idm._DRY.clear()                            # a new command (process)
    act(ctx, "identity", "add_person", {"username": "kid"})
    idm._DRY.clear()
    assert "kid" in [p["username"] for p in act(ctx, "identity", "list_people")["values"]["people"]]
