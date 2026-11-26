"""S4: file services: group folders over the web/WebDAV (SFTPGo stack) and SMB; DOD hardening, audit, the split with
Quorate 1's media share; the stack itself."""
from __future__ import annotations

import json
import re

import pytest
import yaml

from compliance_fixtures import ROOT, dod, request, server
from quorate.engine import Engine
from quorate.errors import SetupError
from quorate.modules import files

STACK = ROOT / "src/stacks/files"


def apply_files(ctx, only=("files",), **choices):
    engine = Engine(ctx)
    ok = engine.apply(request(files={"enabled": True, **choices}), only=list(only))
    return engine, ok


def test_pbkdf2_hash_is_sftpgos_form_and_checks():
    h = files.pbkdf2_hash("correct horse", salt="00ff")
    assert re.fullmatch(r"\$pbkdf2-sha512\$210000\$00ff\$[A-Za-z0-9+/=]{88}", h)
    assert files.check_pbkdf2("correct horse", h) and not files.check_pbkdf2("wrong", h)


def test_provision_has_groups_folders_and_people():
    people = [{"username": "alice", "groups": ["cui-users", "other"], "password_hash": "$pbkdf2-sha512$1$a$b"},
              {"username": "bob", "groups": [], "state": "disabled"}]
    data = files.provision(people, ["cui-users"], dod=True)
    assert data["folders"] == [{"name": "cui-users", "mapped_path": "/srv/files/groups/cui-users",
                                "description": "Group folder of cui-users"}]
    alice, bob = data["users"]
    assert alice["groups"] == [{"name": "cui-users", "type": 2}] and alice["password"].startswith("$pbkdf2")
    assert "shares-disabled" in alice["filters"]["web_client"] and bob["status"] == 0 and "password" not in bob
    assert "password-change-disabled" in alice["filters"]["web_client"]


def test_dod_smb_is_smb3_encrypted_without_ntlm():
    g = files.smb_global(True, "q-field-01")
    for line in ("server min protocol = SMB3_11", "server smb encrypt = required", "server signing = mandatory",
                 "ntlm auth = disabled", "kerberos encryption types = strong", "disable netbios = yes"):
        assert line in g
    algos = re.search(r"encryption algorithms = (.*)", g).group(1)
    assert set(a.strip() for a in algos.split(",")) == {"AES-256-GCM", "AES-128-GCM", "AES-256-CCM", "AES-128-CCM"}
    shares = files.smb_shares(["cui-users"], True)
    assert "valid users = @cui-users" in shares and "vfs objects = full_audit" in shares
    assert "openat" in shares and "smb encrypt = required" in shares
    consumer = files.smb_global(False, "quorate")
    assert "SMB2_10" in consumer and "ntlm auth" not in consumer


def test_includes_sit_in_global_and_at_the_end_once():
    media = "[global]\n    workgroup = WORKGROUP\n    security = user\n\n[media]\n    path = /mnt/media\n"
    out = files.with_includes(media)
    lines = out.splitlines()
    g, m = lines.index("[global]"), lines.index("[media]")
    inc = lines.index(f"   include = {files.SMB_GLOBAL}")
    assert g < inc < m and lines[-1] == f"include = {files.SMB_SHARES}"
    assert files.with_includes(out) == out and "[media]" in out


def test_dod_web_files(tmp_path):
    ctx = dod(tmp_path)
    engine, ok = apply_files(ctx, group_folders=["cui-users"])
    assert ok, ctx.lines
    router = (tmp_path / files.ROUTER_CONF.lstrip("/"))
    assert router.is_file() and "rewrite ^ /dav/ last;" in router.read_text()     # a file, made before the stack
    prov = json.loads((tmp_path / files.PROVISION.lstrip("/")).read_text())
    names = {u["username"] for u in prov["users"]}
    assert {"admin", "alice"} <= names and prov["groups"][0]["name"] == "cui-users"
    assert (tmp_path / files.PROVISION.lstrip("/")).stat().st_mode & 0o777 == 0o600
    env = (tmp_path / "srv/stacks/files/.env").read_text()
    assert "FILES_GODEBUG=fips140=on" in env and "FILES_OIDC_CLIENT_ID=files" in env
    routes = json.loads((tmp_path / "etc/quorate/routes.json").read_text())["routes"]
    route = next(r for r in routes if r["host"] == "files.quorate.internal")
    assert route["upstream"] == "http://127.0.0.1:8750"
    oidc = json.loads((tmp_path / "etc/quorate/oidc-clients.json").read_text())["clients"]["files"]
    assert oidc["redirect_uris"] == ["https://files.quorate.internal/web/oidc/redirect"]
    audit = (tmp_path / files.AUDIT_RULES.lstrip("/")).read_text()
    assert "-w /srv/files/ -p rwa -k quorate-files" in audit
    assert ctx.runner.ran("setfacl")
    st = engine.status()["modules"]["files"]
    assert st["urls"]["files_webdav"] == "webdavs://files.quorate.internal/dav/" and "files_smb" not in st["urls"]
    claims = {c["id"]: c for c in st["controls"]}
    assert {"3.1.2", "3.3.1", "3.13.8", "3.5.10"} <= set(claims)
    assert all(c["state"] in ("met", "partial") for c in claims.values())


def test_dod_smb_needs_a_kerberos_domain(tmp_path):
    ctx = dod(tmp_path)
    engine, ok = apply_files(ctx, group_folders=["cui-users"], smb="on")
    assert not ok and any("needs Kerberos" in line for line in ctx.lines)
    assert not (tmp_path / files.SMB_GLOBAL.lstrip("/")).exists()
    (tmp_path / "etc/krb5.keytab").write_text("keytab")
    ctx2 = dod(tmp_path)
    ctx2.runner.on("realm", "list", stdout="corp.example.mil\n")
    ctx2.runner.on("testparm", "-s", stdout="[global]\n\tsecurity = ADS\n\trealm = CORP.EXAMPLE.MIL\n")
    (tmp_path / "etc/samba").mkdir(parents=True, exist_ok=True)
    (tmp_path / "etc/samba/smb.conf").write_text("[global]\n   security = ads\n   realm = CORP.EXAMPLE.MIL\n")
    engine, ok = apply_files(ctx2, group_folders=["cui-users"], smb="on")
    assert ok, ctx2.lines
    conf = (tmp_path / "etc/samba/smb.conf").read_text()
    assert "security = ads" in conf and f"include = {files.SMB_SHARES}" in conf
    assert "smbd_anon_write" in " ".join(ctx2.runner.commands)
    assert engine.status()["modules"]["files"]["urls"]["files_smb"].startswith("smb://quorate.quorate.internal")


def test_consumer_keeps_the_media_share(tmp_path):
    ctx = server(tmp_path)
    engine = Engine(ctx)
    assert engine.apply(request(share={"enabled": True, "password": "media-share-pw-1"},
                                files={"enabled": True, "group_folders": ["family"], "web": False}),
                        only=["share", "files"])
    conf = (tmp_path / "etc/samba/smb.conf").read_text()
    assert "[media]" in conf and "path = /mnt/media" in conf
    assert f"include = {files.SMB_GLOBAL}" in conf and f"include = {files.SMB_SHARES}" in conf
    shares = (tmp_path / files.SMB_SHARES.lstrip("/")).read_text()
    assert "[family]" in shares and "full_audit" not in shares
    st = engine.status()["modules"]["files"]
    assert st["media_share"] is True and st["shares"][0]["smb"] == "\\\\quorate\\family"
    assert "controls" not in st                                  # consumer editions report no controls
    # the share module applied on its own later (I1: it writes the two include lines itself now)
    ctx.runner.on("pdbedit", rc=0)                               # its Samba user exists by then
    assert Engine(ctx).apply(request(share={"enabled": True}), only=["share"])
    conf = (tmp_path / "etc/samba/smb.conf").read_text()
    assert conf.count(f"include = {files.SMB_GLOBAL}") == 1 and conf.count(f"include = {files.SMB_SHARES}") == 1


def test_file_password_is_shown_once_and_stored_hashed(tmp_path):
    ctx = server(tmp_path)
    engine = Engine(ctx)
    engine.apply(request(files={"enabled": True, "group_folders": ["family"], "web": False}), only=["files"])
    out = engine.action("files", "file_password", {"username": "admin"})
    secret = out["secret"]
    assert len(secret) >= 20 and "webdavs://files.quorate.home.arpa/dav/" in out["message"]
    stored = json.loads((tmp_path / files.PASSWORDS.lstrip("/")).read_text())
    assert files.check_pbkdf2(secret, stored["admin"]["hash"])
    assert (tmp_path / files.PASSWORDS.lstrip("/")).stat().st_mode & 0o777 == 0o600
    smb = next(c for c in ctx.runner.find("smbpasswd", "-a"))
    assert secret not in " ".join(smb.cmd) and secret in smb.input            # on stdin, never on the command line
    status = json.dumps(engine.status())
    assert secret not in status and stored["admin"]["hash"] not in status
    with pytest.raises(SetupError):
        engine.action("files", "file_password", {"username": "../etc"})


def test_turning_files_off_keeps_the_files(tmp_path):
    ctx = dod(tmp_path)
    apply_files(ctx, group_folders=["cui-users"])
    (tmp_path / "srv/files/groups/cui-users/plan.txt").write_text("keep me")
    engine = Engine(ctx)
    assert engine.apply(request(files={"enabled": False}), only=["files"])
    assert (tmp_path / "srv/files/groups/cui-users/plan.txt").read_text() == "keep me"
    assert any("files" in c and "down" in c for c in ctx.runner.commands)


def test_the_stack_is_loopback_only_pinned_and_without_admin_pages():
    doc = yaml.safe_load((STACK / "compose.yaml").read_text())
    meta = json.loads((STACK / "stack.json").read_text())
    assert meta["module"] == "files" and meta["services"][0]["oidc"]["client"] == "files"
    for name, svc in doc["services"].items():
        assert svc["network_mode"] == "host" and "ports" not in svc, name
        image = svc["image"]
        assert ":" in image and not image.endswith(":latest"), image
    env = doc["services"]["files-sftpgo"]["environment"]
    assert env["SFTPGO_HTTPD__BINDINGS__0__ADDRESS"] == env["SFTPGO_WEBDAVD__BINDINGS__0__ADDRESS"] == "127.0.0.1"
    assert env["SFTPGO_HTTPD__BINDINGS__0__ENABLE_WEB_ADMIN"] == "false"
    assert env["SFTPGO_HTTPD__BINDINGS__0__ENABLE_REST_API"] == "false" and env["SFTPGO_SFTPD__BINDINGS__0__PORT"] == "0"
    assert env["SFTPGO_DATA_PROVIDER__CREATE_DEFAULT_ADMIN"] == "false"
    assert "listen 127.0.0.1:8750;" in files.ROUTER and "proxy_pass http://127.0.0.1:8752" in files.ROUTER


def test_schema_offers_identity_groups(tmp_path):
    for edition, group in (("dod-server", "cui-users"), ("consumer-server", "family")):
        ctx = server(tmp_path / edition, edition)
        mod = next(m for m in Engine(ctx).schema()["modules"] if m["id"] == "files")
        gf = next(f for f in mod["fields"] if f["key"] == "group_folders")
        assert group in [o["value"] for o in gf["options"]] and gf["default"] == [group]
        assert "media" not in [o["value"] for o in gf["options"]]           # consumer: that is \\server\media
        smb = next(f for f in mod["fields"] if f["key"] == "smb")
        assert smb["default"] == ("off" if edition.startswith("dod") else "on")
