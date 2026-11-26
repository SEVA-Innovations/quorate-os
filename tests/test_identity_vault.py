"""Device vault (S2): Vaultwarden's Devices collection in the consumer editions (Bitwarden encryption done by
Quorate, the server in memory), the OpenSSL-sealed store in the DOD editions (real openssl), ONVIF cameras."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import stat
import subprocess

import pytest

from s2tools import act, box, realm, request, Engine
from quorate import cli
from quorate.errors import SetupError
from quorate.modules import _bitwarden as bw
from quorate.modules import _onvif


# ---------------------------------------------------------------------------------------------- Bitwarden format
def test_encstrings_round_trip_and_catch_tampering():
    key = bw.SymKey.new()
    text = bw.encrypt(key, "hunter2 and more")
    assert text.startswith("2.") and text.count("|") == 2
    assert bw.decrypt(key, text) == b"hunter2 and more"
    iv, ct, mac = text[2:].split("|")
    broken = base64.b64decode(ct)
    broken = base64.b64encode(bytes([broken[0] ^ 1]) + broken[1:]).decode()
    with pytest.raises(SetupError, match="integrity"):
        bw.decrypt(key, f"2.{iv}|{broken}|{mac}")
    with pytest.raises(SetupError):
        bw.decrypt(bw.SymKey.new(), text)
    pub, priv = bw.rsa_keypair()
    assert bw.rsa_decrypt(priv, bw.rsa_encrypt(pub, key.raw)) == key.raw


def test_master_key_and_hash_follow_bitwarden():
    # PBKDF2-SHA256(password, email) and the one-round hash, computed here with hashlib as a second implementation
    mk = bw.master_key("correct horse", "Jim@Example.com", bw.KDF_PBKDF2, 5000)
    assert mk == hashlib.pbkdf2_hmac("sha256", b"correct horse", b"jim@example.com", 5000, 32)
    assert bw.master_password_hash(mk, "correct horse") == base64.b64encode(
        hashlib.pbkdf2_hmac("sha256", mk, b"correct horse", 1, 32)).decode()
    import hmac as _hmac
    enc = _hmac.new(mk, b"enc\x01", hashlib.sha256).digest()          # HKDF-Expand, one block
    assert bw.stretch(mk).enc == enc


def test_admin_token_hash_is_argon2id_phc():
    phc = bw.admin_token_hash("x")
    if phc is None:
        pytest.skip("this python3-cryptography has no Argon2")
    assert re.match(r"^\$argon2id\$v=19\$m=65540,t=3,p=4\$[A-Za-z0-9+/]{43}\$[A-Za-z0-9+/]{43}$", phc)


# ------------------------------------------------------------------------------------------- consumer: Vaultwarden
def admins_vault(tmp_path):
    ctx, kc = box(tmp_path, vault=True, identity={"admin_email": "jim@example.com"})
    return ctx, kc, ctx.vault_transport


def test_apply_makes_quorates_account_the_org_and_the_devices_collection(tmp_path):
    ctx, kc, vw = admins_vault(tmp_path)
    me = vw.users["quorate-vault@quorate.home.arpa"]
    assert me["status"] == "active" and me["kdfIterations"] == 600000
    org = next(iter(vw.orgs.values()))
    assert org["name"] == "Quorate" and len(org["collections"]) == 1
    members = {m["email"]: m for m in org["members"].values()}
    assert members["jim@example.com"]["status"] == bw.INVITED and members["jim@example.com"]["type"] == bw.ORG_ADMIN
    env = (tmp_path / "srv/stacks/vault/.env").read_text()
    token = ctx.secrets.get("vault.admin-token")
    assert token not in env and ("$argon2id$" in env or "VW_ADMIN_TOKEN=" in env)
    assert "VW_SSO_ENABLED=true" in env and "VW_SSO_AUTHORITY=https://auth.quorate.home.arpa/realms/quorate" in env
    assert next(c for c in realm(kc)["clients"].values() if c["clientId"] == "vaultwarden")["redirectUris"] == [
        "https://vault.quorate.home.arpa/identity/connect/oidc-signin"]
    bundle = (tmp_path / "etc/pki/quorate/ca-bundle.crt").read_text()
    assert "BEGIN CERTIFICATE" in bundle
    assert any("Vault: https://vault.quorate.home.arpa" in l for l in ctx.lines)


def test_a_device_password_is_made_stored_encrypted_and_shown_once(tmp_path):
    ctx, kc, vw = admins_vault(tmp_path)
    r = act(ctx, "vault", "add_device_credential", {"name": "Living room router", "kind": "router",
                                                     "address": "192.168.1.1", "username": "admin"})
    pw = r["secret"]
    assert len(pw) == 24 and r["url"] == "https://vault.quorate.home.arpa" and "Devices collection" in r["message"]
    cid = r["values"]["credential"]["id"]
    index = (tmp_path / "var/lib/quorate/vault/devices.json")
    assert pw not in index.read_text() and stat.S_IMODE(index.stat().st_mode) == 0o600
    listed = act(ctx, "vault", "list_device_credentials")["values"]["credentials"]
    assert [c["id"] for c in listed] == [cid] and pw not in json.dumps(listed)
    assert set(listed[0]) >= {"id", "name", "kind", "address", "username", "updated_at"}
    # the server only has ciphertext; the org key (as an admin will get it) opens it
    cipher = next(iter(vw.ciphers.values()))
    assert pw not in json.dumps(cipher) and cipher["collectionIds"] == [next(iter(next(iter(vw.orgs.values()))["collections"]))]
    vault = Engine(ctx).module("vault")
    org = vault.vaultwarden_org(ctx.scoped("vault"))
    assert org["client"].get_login(org, cipher["id"]) == {"name": "Living room router", "username": "admin",
                                                          "password": pw}
    assert bw.decrypt(org["key"], cipher["login"]["uris"][0]["uri"]) == b"http://192.168.1.1"
    # rotate, then remove
    r2 = act(ctx, "vault", "rotate_device_credential", {"id": cid})
    assert r2["secret"] != pw and org["client"].get_login(org, cipher["id"])["password"] == r2["secret"]
    act(ctx, "vault", "remove_device_credential", {"id": cid})
    assert vw.ciphers[cipher["id"]].get("deletedDate") and act(ctx, "vault", "list_device_credentials")[
        "values"]["credentials"] == []
    log = (tmp_path / "var/log/quorate/vault.log").read_text()
    assert pw not in log and r2["secret"] not in log and '"action": "rotate"' in log


def test_device_checks(tmp_path):
    ctx, kc, vw = admins_vault(tmp_path)
    for payload, words in (({"name": ""}, "Name"), ({"name": "x", "kind": "toaster"}, "Kind"),
                           ({"name": "x", "address": "a b"}, "Address")):
        with pytest.raises(SetupError, match=words):
            act(ctx, "vault", "add_device_credential", payload)
    act(ctx, "vault", "add_device_credential", {"name": "Printer", "kind": "printer", "symbols": False, "length": 16})
    with pytest.raises(SetupError, match="already a device"):
        act(ctx, "vault", "add_device_credential", {"name": "printer", "kind": "printer"})
    with pytest.raises(SetupError, match="not in the vault"):
        act(ctx, "vault", "reveal_device_credential", {"id": "nope"})
    cid = act(ctx, "vault", "list_device_credentials")["values"]["credentials"][0]["id"]
    r = act(ctx, "vault", "reveal_device_credential", {"id": cid})        # consumer: the vault shows it
    assert "secret" not in r and r["url"] == "https://vault.quorate.home.arpa"


def test_admins_get_the_devices_collection_once_they_made_their_vault(tmp_path):
    ctx, kc, vw = admins_vault(tmp_path)
    jim = bw.Vaultwarden("http://127.0.0.1:8960", "jim@example.com", "jims own master password", transport=vw)
    vw.users["jim@example.com"] = {"id": "u-jim", "email": "jim@example.com", "status": "invited"}
    jim.register("Jim")
    r = act(ctx, "vault", "share_devices")
    assert "1 confirmed" in r["message"]
    made = act(ctx, "vault", "add_device_credential", {"name": "Garage camera", "kind": "camera"})
    jim.login()
    sync = jim.sync()
    org = sync["profile"]["organizations"][0]
    cipher = sync["ciphers"][0]
    assert bw.decrypt(jim.org_key(org), cipher["login"]["password"]).decode() == made["secret"]


def test_admin_token_reveal_and_a_vault_that_is_off(tmp_path):
    ctx, kc, vw = admins_vault(tmp_path)
    r = act(ctx, "vault", "admin_token")
    assert r["secret"] == ctx.secrets.get("vault.admin-token") and r["url"].endswith("/admin")
    assert Engine(ctx).apply(request(vault={"enabled": False}), only=["vault"])
    with pytest.raises(SetupError, match="not set up"):
        act(ctx, "vault", "add_device_credential", {"name": "x"})


def test_the_cli_prints_one_json_object_for_an_action(tmp_path):
    ctx, kc, vw = admins_vault(tmp_path)
    out = io.StringIO()
    rc = cli.main(["action", "vault", "add_device_credential"], ctx=ctx,
                  stdin=io.StringIO(json.dumps({"name": "Switch", "kind": "switch"})), stdout=out)
    assert rc == 0 and len(out.getvalue().strip().splitlines()) == 1 and json.loads(out.getvalue())["secret"]


# ----------------------------------------------------------------------------------------------- DOD: sealed
def test_dod_seals_with_openssl_and_reveals_only_on_request(tmp_path):
    ctx, kc = box(tmp_path, "dod-server", vault=True)
    assert (tmp_path / "etc/quorate/vault/sealed.key").is_file()
    assert stat.S_IMODE((tmp_path / "etc/quorate/vault").stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "etc/quorate/vault/sealed.key").stat().st_mode) == 0o600
    assert not (tmp_path / "srv/stacks/vault").exists()             # no Vaultwarden in DOD
    r = act(ctx, "vault", "add_device_credential", {"name": "Core switch", "kind": "switch", "address": "10.0.0.2"})
    pw, cid = r["secret"], r["values"]["credential"]["id"]
    sealed = tmp_path / f"var/lib/quorate/vault/sealed/{cid}.cms"
    assert sealed.read_text().startswith("-----BEGIN CMS-----") and pw not in sealed.read_text()
    assert stat.S_IMODE(sealed.stat().st_mode) == 0o600
    info = subprocess.run(["openssl", "cms", "-cmsout", "-print", "-inform", "PEM", "-in", str(sealed)],
                          capture_output=True, text=True).stdout
    assert "authEnvelopedData" in info and "aes-256-gcm" in info and "rsaesOaep" in info and "sha256" in info
    seal_cmd = next(c for c in ctx.runner.find("openssl", "cms", "-encrypt"))
    assert pw not in " ".join(seal_cmd.cmd) and pw in seal_cmd.input            # only on stdin
    shown = act(ctx, "vault", "reveal_device_credential", {"id": cid})
    assert shown["secret"] == pw and "audit log" in shown["message"]
    log = (tmp_path / "var/log/quorate/vault.log").read_text()
    assert '"action": "reveal"' in log and pw not in log
    act(ctx, "vault", "remove_device_credential", {"id": cid})
    assert not sealed.exists()


def test_dod_recovery_key_opens_the_escrow_copy(tmp_path):
    ctx, kc = box(tmp_path, "dod-server", vault=True)
    key = act(ctx, "vault", "recovery_key")["secret"]
    escrow = tmp_path / "var/lib/quorate/vault/escrow.p8"
    assert "ENCRYPTED PRIVATE KEY" in escrow.read_text()
    opened = subprocess.run(["openssl", "pkey", "-in", str(escrow), "-passin", "stdin"], input=key + "\n",
                            capture_output=True, text=True)
    assert opened.returncode == 0 and "PRIVATE KEY" in opened.stdout
    with pytest.raises(SetupError):
        act(ctx, "vault", "admin_token")


# ----------------------------------------------------------------------------------------------------- ONVIF
class FakeCamera:
    def __init__(self, users):
        self.users = dict(users)
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        text = body.decode()
        self.calls.append((url, text))
        user = re.search(r"<wsse:Username>([^<]+)<", text).group(1)
        digest = re.search(r'PasswordDigest">([^<]+)<', text).group(1)
        nonce = base64.b64decode(re.search(r"<wsse:Nonce[^>]*>([^<]+)<", text).group(1))
        created = re.search(r"<wsu:Created>([^<]+)<", text).group(1)
        want = base64.b64encode(hashlib.sha1(nonce + created.encode() + self.users.get(user, "\0").encode()).digest())
        if user not in self.users or want.decode() != digest:
            return 400, {}, b"<s:Fault><s:Text>Sender not authorized</s:Text>NotAuthorized</s:Fault>"
        if "<tds:CreateUsers>" in text:
            name = re.search(r"<tt:Username>([^<]+)<", text).group(1)
            if name in self.users:
                return 400, {}, b"<s:Fault><s:Value>ter:UsernameClash</s:Value></s:Fault>"
            self.users[name] = re.search(r"<tt:Password>([^<]+)<", text).group(1)
            return 200, {}, b"<tds:CreateUsersResponse/>"
        if "<tds:SetUser>" in text:
            self.users[re.search(r"<tt:Username>([^<]+)<", text).group(1)] = re.search(
                r"<tt:Password>([^<]+)<", text).group(1)
            return 200, {}, b"<tds:SetUserResponse/>"
        if "GetDeviceInformation" in text:
            return 200, {}, b"<tds:GetDeviceInformationResponse><tds:Model>X</tds:Model></tds:GetDeviceInformationResponse>"
        return 400, {}, b""


def test_onvif_camera_gets_the_generated_account(tmp_path):
    ctx, kc, vw = admins_vault(tmp_path)
    cam = FakeCamera({"admin": "12345"})
    ctx.camera_transport = cam
    r = act(ctx, "vault", "add_device_credential", {"name": "Door camera", "kind": "camera", "address": "192.168.1.50",
                                                     "onvif": {"current_username": "admin", "current_password": "12345"}})
    assert cam.users["quorate"] == r["secret"] and "(created)" in r["message"]
    assert cam.calls[0][0] == "http://192.168.1.50/onvif/device_service"
    assert "12345" not in cam.calls[0][1]                     # the old password never crosses as text
    with pytest.raises(SetupError, match="did not accept"):
        act(ctx, "vault", "add_device_credential", {"name": "Back camera", "kind": "camera", "address": "192.168.1.51",
                                                     "onvif": {"current_username": "admin", "current_password": "x"}})
    rot = act(ctx, "vault", "rotate_device_credential", {"id": r["values"]["credential"]["id"],
                                                        "onvif": {"current_username": "admin",
                                                                  "current_password": "12345"}})
    assert cam.users["quorate"] == rot["secret"] and "(changed)" in rot["message"]


def test_dod_refuses_onvif_over_plain_http(tmp_path):
    ctx, kc = box(tmp_path, "dod-server", vault=True)
    ctx.camera_transport = FakeCamera({"admin": "12345"})
    with pytest.raises(SetupError, match="unencrypted"):
        act(ctx, "vault", "add_device_credential", {"name": "Cam", "kind": "camera", "address": "10.0.0.9",
                                                     "onvif": {"current_password": "12345"}})
    r = act(ctx, "vault", "add_device_credential", {"name": "Cam", "kind": "camera", "address": "https://10.0.0.9",
                                                     "onvif": {"current_password": "12345"}})
    assert ctx.camera_transport.calls[0][0] == "https://10.0.0.9/onvif/device_service" and r["secret"]


def test_onvif_digest_matches_the_ws_security_profile():
    header = _onvif.security_header("admin", "pw", nonce=b"\x01" * 16, created="2026-11-26T00:00:00Z")
    want = base64.b64encode(hashlib.sha1(b"\x01" * 16 + b"2026-11-26T00:00:00Z" + b"pw").digest()).decode()
    assert want in header and "#PasswordDigest" in header
    assert _onvif.device_url("cam.local:8080", False) == "http://cam.local:8080/onvif/device_service"
    with pytest.raises(SetupError):
        _onvif.device_url("bad host;rm", False)
