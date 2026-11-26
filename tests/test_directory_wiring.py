"""S8: the directory wired into the other areas — Keycloak's LDAP federation (S2), the People actions writing to
FreeIPA, Samba as a domain member for Files (S4), the compliance controls, Heal, the curl transport."""
from __future__ import annotations

import json

import pytest

from dirtools import Engine, MemoryIPA, act, box, d, join, request, secrets_in_argv, state
from quorate.errors import SetupError
from quorate.modules import _directory_conf as conf
from quorate.modules import _directory_kc as fed


def components(kc) -> dict:
    return kc.state.get("components", {}).get("quorate", {})


def test_keycloak_federates_the_directory_read_only(tmp_path):
    ctx, kc, mem = box(tmp_path)
    assert join(ctx), "\n".join(ctx.lines)
    comps = components(kc)
    ldap = next(c for c in comps.values() if c["providerId"] == "ldap")
    cfg = {k: v[0] for k, v in ldap["config"].items()}
    assert ldap["name"] == "quorate-directory" and ldap["providerType"] == fed.PROVIDER_TYPE
    assert ldap["parentId"] == "quorate"
    assert cfg["vendor"] == "rhds" and cfg["editMode"] == "READ_ONLY" and cfg["importEnabled"] == "true"
    assert cfg["connectionUrl"] == "ldaps://ipa1.corp.example.test" and cfg["useTruststoreSpi"] == "always"
    assert cfg["usersDn"] == "cn=users,cn=accounts,dc=corp,dc=example,dc=test"
    assert cfg["bindDn"] == "uid=quorate-sso,cn=sysaccounts,cn=etc,dc=corp,dc=example,dc=test"
    assert cfg["bindCredential"] == ctx.secrets.get(d.BIND_SECRET)
    assert cfg["customUserSearchFilter"] == \
        "(memberOf=cn=quorate-users,cn=groups,cn=accounts,dc=corp,dc=example,dc=test)"
    assert cfg["usernameLDAPAttribute"] == "uid" and cfg["uuidLDAPAttribute"] == "ipaUniqueID"
    mapper = next(c for c in comps.values() if c["providerId"] == "group-ldap-mapper")
    mcfg = {k: v[0] for k, v in mapper["config"].items()}
    assert mapper["parentId"] == ldap["id"] and mcfg["mode"] == "READ_ONLY"
    assert mcfg["groups.dn"] == "cn=groups,cn=accounts,dc=corp,dc=example,dc=test"
    assert "(cn=quorate-admins)" in mcfg["groups.ldap.filter"] and "(cn=cui-users)" in mcfg["groups.ldap.filter"]
    synced = kc.federation.calls
    assert any(p.endswith("/sync") for _, p, _ in synced)
    env = ctx.path("/srv/stacks/identity/.env").read_text()
    assert "QUORATE_DIRECTORY_HOST=ipa1.corp.example.test" in env and "QUORATE_DIRECTORY_ADDRESS=10.9.8.5" in env
    assert state(ctx)["federation"]["id"] == ldap["id"]


def test_federation_goes_when_it_is_switched_off(tmp_path):
    ctx, kc, mem = box(tmp_path)
    assert join(ctx)
    assert Engine(ctx).apply(request(directory={"federate": False}), only=["directory"]), "\n".join(ctx.lines)
    assert not components(kc) and not state(ctx).get("federation")


def test_ad_federation_needs_an_account_given_by_the_admin(tmp_path):
    ctx, kc, mem = box(tmp_path, "consumer-server")
    assert join(ctx, mode="join-ad", domain="ad.example.test", principal="Administrator")
    assert any("Web sign-in keeps its own accounts" in line for line in ctx.lines)
    assert join(ctx, mode="join-ad", domain="ad.example.test", bind_dn="CN=svc-quorate,CN=Users,DC=ad,DC=example,"
                "DC=test", bind_password="Bind-Pw-998877"), "\n".join(ctx.lines)
    ldap = next(c for c in components(kc).values() if c["providerId"] == "ldap")
    cfg = {k: v[0] for k, v in ldap["config"].items()}
    assert cfg["vendor"] == "ad" and cfg["usernameLDAPAttribute"] == "sAMAccountName"
    assert cfg["bindCredential"] == "Bind-Pw-998877" and ctx.secrets.get(d.BIND_SECRET) == "Bind-Pw-998877"
    assert "Bind-Pw-998877" not in ctx.path("/etc/quorate/setup.json").read_text()


def test_people_are_added_and_changed_in_the_directory(tmp_path):
    ctx, kc, mem = box(tmp_path)
    assert join(ctx)
    local_before = {u["username"] for u in kc.realm("quorate")["users"].values()}
    r = act(ctx, "identity", "add_person", {"username": "alice", "name": "Alice Liddell", "email": "alice@example.test",
                                            "groups": ["cui-users"]})
    assert r["secret"] and "in the directory" in r["message"]
    password, expired = mem.password_of("alice")
    assert password == r["secret"] and expired                   # must be changed at the first sign-in
    assert {"alice"} <= set(mem.state["groups"]["cui-users"]["members"]) & set(
        mem.state["groups"]["quorate-users"]["members"])
    assert {u["username"] for u in kc.realm("quorate")["users"].values()} == local_before     # not in Keycloak
    assert r["values"]["person"]["source"] == "directory"
    people = act(ctx, "identity", "list_people")["values"]
    assert people["directory"] is True
    rows = {p["username"]: p for p in people["people"]}
    assert rows["alice"]["source"] == "directory" and rows["admin"]["source"] == "local"
    act(ctx, "identity", "set_groups", {"username": "alice", "groups": ["auditors"]})
    assert "alice" in mem.state["groups"]["auditors"]["members"]
    assert "alice" not in mem.state["groups"]["cui-users"]["members"]
    r2 = act(ctx, "identity", "reset_person", {"username": "alice"})
    assert mem.password_of("alice") == (r2["secret"], True) and r2["secret"] != r["secret"]
    act(ctx, "identity", "remove_person", {"username": "alice"})
    assert "alice" not in mem.state["users"]
    log = ctx.path(d.ACCOUNTS_LOG).read_text()
    assert '"where": "directory"' in log and r["secret"] not in log and r2["secret"] not in log


def test_the_last_directory_administrator_stays(tmp_path):
    ctx, kc, mem = box(tmp_path)
    assert join(ctx)
    act(ctx, "identity", "add_person", {"username": "bob", "groups": ["quorate-admins"]})
    with pytest.raises(SetupError, match="last administrator"):
        act(ctx, "identity", "set_groups", {"username": "bob", "groups": []})
    with pytest.raises(SetupError, match="last administrator"):
        act(ctx, "identity", "remove_person", {"username": "bob"})
    with pytest.raises(SetupError, match="Unknown group"):
        act(ctx, "identity", "add_person", {"username": "carol", "groups": ["wheel"]})


def test_people_made_before_the_directory_stay_in_keycloak(tmp_path):
    ctx, kc, mem = box(tmp_path)
    act(ctx, "identity", "add_person", {"username": "dora", "groups": []})          # before the directory
    assert join(ctx)
    act(ctx, "identity", "set_groups", {"username": "dora", "groups": ["auditors"]})
    assert "dora" not in mem.state["users"]                         # still Keycloak's own person


def test_a_read_only_directory_leaves_people_to_keycloak(tmp_path):
    ctx, kc, mem = box(tmp_path)
    assert join(ctx, enrol="otp", otp="One-Time-77", federate=False)
    act(ctx, "identity", "add_person", {"username": "erin", "groups": []})
    assert "erin" not in mem.state["users"]


def test_the_curl_transport_sends_passwords_on_stdin_only(tmp_path):
    ctx, kc, mem = box(tmp_path)
    assert join(ctx)
    ctx.ipa_transport = "curl"
    ctx.runner.on("curl", reply=mem.curl_reply)
    r = act(ctx, "identity", "add_person", {"username": "fred", "groups": []})
    curls = [c for c in ctx.runner.find("curl") if "--negotiate" in c.cmd]
    assert curls and all(c.cmd[-1] == "https://ipa1.corp.example.test/ipa/json" for c in curls)
    assert all("Referer: https://ipa1.corp.example.test/ipa" in c.cmd for c in curls)
    add = next(c for c in curls if json.loads(c.input)["method"] == "user_add")
    assert json.loads(add.input)["params"][1]["userpassword"] == r["secret"]
    assert secrets_in_argv(ctx, r["secret"]) == []
    kinits = ctx.runner.find("kinit", "-k", "-t")
    assert kinits and kinits[-1].cmd[-1] == state(ctx)["principal"]
    assert ctx.runner.ran("kdestroy")


def test_samba_joins_the_directory_for_files_in_fips_mode(tmp_path):
    ctx, kc, mem = box(tmp_path)
    assert join(ctx)
    ctx.runner.on("testparm", "-s", stdout="[global]\n\tsecurity = ADS\n\tserver role = member server\n")
    ok = Engine(ctx).apply(request(files={"enabled": True, "smb": "on", "group_folders": ["cui-users"]}),
                           only=["files"])
    assert ok, "\n".join(ctx.lines)
    assert ctx.runner.ran("ipa-client-samba", "--unattended") and state(ctx)["samba"] is True
    assert "server smb encrypt = required" in ctx.path("/etc/samba/quorate-files-global.conf").read_text()


def test_samba_on_the_directorys_own_server_is_refused_in_plain_words(tmp_path):
    ctx, *_ = box(tmp_path, "dod-server", server="quorate.quorate.internal", realm="QUORATE.INTERNAL")
    assert Engine(ctx).apply(request(directory={"enabled": True, "mode": "host-ipa"}), only=["directory"])
    assert not Engine(ctx).apply(request(files={"enabled": True, "smb": "on", "group_folders": ["cui-users"]}),
                                 only=["files"])
    assert any("FreeIPA does not allow Samba as a domain member on its servers" in line for line in ctx.lines)
    assert not ctx.runner.ran("ipa-client-samba")


def test_idm_without_a_trust_controller_says_what_the_idm_admin_does(tmp_path):
    ctx, *_ = box(tmp_path)
    assert join(ctx)
    ctx.runner.on("ipa-client-samba", rc=1, stderr="No configured trust controller detected on IPA masters. Use "
                                                   "ipa-adtrust-install on an IPA master")
    assert not Engine(ctx).apply(request(files={"enabled": True, "smb": "on", "group_folders": ["cui-users"]}),
                                 only=["files"])
    assert any("runs ipa-adtrust-install on one IdM server" in line for line in ctx.lines)


def test_controls_claim_only_what_the_directory_enforces(tmp_path):
    ctx, kc, mem = box(tmp_path)
    module = Engine(ctx).module("directory")
    assert module.status(ctx.scoped("directory")).get("controls") == []
    assert join(ctx, smartcard=True)
    rows = {c["id"]: c for c in module.status(ctx.scoped("directory"))["controls"]}
    assert rows["3.5.1"]["state"] == "met" and rows["3.5.4"]["state"] == "met" and rows["3.5.9"]["state"] == "met"
    assert rows["3.5.7"]["state"] == "partial"           # the joined IdM's own policy (8 characters) is weaker
    assert rows["3.5.3"]["state"] == "partial" and "3.1.1" not in rows
    for row in rows.values():
        assert set(row) == {"id", "state", "title", "detail", "evidence"} and row["detail"]
    consumer, *_ = box(tmp_path / "c", "consumer-server")
    assert join(consumer, federate=False)
    assert "controls" not in Engine(consumer).module("directory").status(consumer.scoped("directory"))


def test_health_and_the_public_summary(tmp_path):
    ctx, *_ = box(tmp_path)
    assert join(ctx)
    ctx.runner.on("systemctl", "is-active", "sssd", stdout="active\n")
    ctx.runner.on("sssctl", "domain-status", stdout="Online status: Online\n")
    h = Engine(ctx).health()["directory"]
    assert h["ok"] and h["public"] == {"mode": "join-ipa", "domain": "corp.example.test", "people": 0}
    ctx.runner.on("sssctl", "domain-status", stdout="Online status: Offline\n")
    h = Engine(ctx).health()["directory"]
    assert h["ok"] and "offline" in h["detail"]           # cached sign-ins keep working: not a failure to heal


def test_status_says_what_it_changes_without_secrets(tmp_path):
    ctx, *_ = box(tmp_path)
    assert join(ctx)
    st = Engine(ctx).module("directory").status(ctx.scoped("directory"))
    text = json.dumps(st)
    assert st["mode"] == "join-ipa" and st["writable"] and st["kind"] == "ipa"
    assert any("joins corp.example.test" in c["title"] for c in st["changes"])
    assert "Admin-Pass" not in text and ctx.secrets.get(d.BIND_SECRET) not in text
    prev = Engine(ctx).action("directory", "preview", {"mode": "host-ipa"})["values"]["changes"]
    assert any(c["title"] == "Port 443 is shared" for c in prev)


def test_the_hostname_stays_short_when_the_directory_makes_it_a_full_name(tmp_path):
    ctx, *_ = box(tmp_path)
    ctx.path("/etc/hostname").write_text("quorate.corp.example.test\n")
    assert ctx.hostname() == "quorate"
    assert ctx.fqdn("files") == "files.quorate.internal"


def test_memory_ipa_matches_the_errors_quorate_relies_on():
    mem = MemoryIPA()
    reply = mem({"method": "group_add", "params": [["ipausers"], {}]})
    assert reply["error"]["code"] == 4002
    reply = mem({"method": "user_show", "params": [["nobody"], {}]})
    assert reply["error"]["code"] == 4001
    assert conf.realm_of("corp.example.test.") == "CORP.EXAMPLE.TEST"


def test_the_fragment_carries_the_packages_per_base():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "build"))
    import editions as ed
    for edition, want, absent in (("dod-server", {"ipa-client", "ipa-client-samba", "ipa-server", "nginx-mod-stream",
                                                  "sssd-ipa", "realmd", "adcli"}, {"freeipa-client"}),
                                  ("consumer-desktop", {"freeipa-client", "freeipa-client-samba", "nginx-mod-stream",
                                                        "sssd-ad"}, {"ipa-server", "ipa-client"})):
        plan = ed.merge(edition, "x86_64", allow_missing=True)
        assert want <= set(plan["packages"]), want - set(plan["packages"])
        assert not absent & set(plan["packages"])
