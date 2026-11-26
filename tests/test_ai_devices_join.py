"""AI devices (S7): the module's apply (workers' CA, router certificate, join service, gateway route, setup files),
the actions, and the join service: one-time codes (single use, expiry, wrong secrets), certificates signed by the
workers' CA, heartbeats, removal, DOD rules, and the HTTP API on a loopback socket. Real openssl in a temp root."""
from __future__ import annotations

import base64
import json
import shutil
import stat
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from coretools import request, server
from quorate.engine import Engine
from quorate.modules import _ai_join as join
from quorate.modules import ai_devices as dev

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")
STATE = dev.STATE_DIR.lstrip("/")


def quorate(tmp_path, edition="consumer-server", **choices):
    ctx = server(tmp_path, edition, real=("openssl",), base="el" if edition.startswith("dod") else "fedora")
    ok = Engine(ctx).apply(request(gateway={"enabled": True}, ai_devices={"enabled": True, **choices}),
                           only=["gateway", "ai-devices"])
    assert ok, "\n".join(ctx.lines)
    return ctx


def csr(tmp_path, name="w", curve="P-256"):
    key, req = tmp_path / f"{name}.key", tmp_path / f"{name}.csr"
    algo = ["-algorithm", "EC", "-pkeyopt", f"ec_paramgen_curve:{curve}"] if curve != "RSA2048" else \
        ["-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048"]
    subprocess.run(["openssl", "genpkey", *algo, "-out", str(key)], check=True, capture_output=True)
    subprocess.run(["openssl", "req", "-new", "-key", str(key), "-subj", "/CN=ai-worker", "-out", str(req)], check=True,
                   capture_output=True)
    return req.read_text()


def body(code, csr_pem, family="linux", fips=False):
    return {"code": code, "name": "box", "csr": csr_pem, "os": {"family": family, "distro": "fedora"}, "fips": fips,
            "port": 8443, "hardware": {"profile": "amd-halo"}, "runtime": {"kind": "lemonade", "port": 13305,
                                                                          "models": [{"id": "qwen3-32b"}]}}


def test_apply_makes_the_ca_the_service_and_the_route(tmp_path):
    ctx = quorate(tmp_path)
    state = tmp_path / STATE
    assert stat.S_IMODE(state.stat().st_mode) == 0o700
    assert stat.S_IMODE((state / "ca.key").stat().st_mode) == 0o600
    text = subprocess.run(["openssl", "x509", "-in", str(state / "ca.crt"), "-noout", "-text"], capture_output=True,
                          text=True).stdout
    assert "Permitted:" in text and "DNS:workers.quorate.home.arpa" in text and "192.168.0.0/255.255.0.0" in text
    assert "secp384r1" in text or "P-384" in text
    router = subprocess.run(["openssl", "x509", "-in", str(state / "router.crt"), "-noout", "-subject", "-ext",
                             "extendedKeyUsage"], capture_output=True, text=True).stdout
    assert "router.workers.quorate.home.arpa" in router and "Client Authentication" in router
    assert subprocess.run(["openssl", "verify", "-CAfile", str(state / "ca.crt"), str(state / "router.crt")],
                          capture_output=True).returncode == 0
    cfg = json.loads((state / "join.json").read_text())
    assert cfg["server_address"] == "192.168.1.10" and cfg["join_host"] == "ai-join.quorate.home.arpa"
    assert len(cfg["ca_sha256"]) == 64 and cfg["dod"] is False and cfg["allow_windows"] is True
    unit = (tmp_path / dev.UNIT_FILE.lstrip("/")).read_text()
    assert "--listen 127.0.0.1:8018" in unit and "IPAddressDeny=any" in unit and "ReadWritePaths=/etc/quorate/ai-devices" in unit
    assert "systemctl enable --now quorate-ai-join.service" in ctx.runner.commands
    routes = json.loads((tmp_path / "etc/quorate/routes.json").read_text())["routes"]
    assert any(r["host"] == "ai-join.quorate.home.arpa" and r["upstream"] == "http://127.0.0.1:8018" for r in routes)
    assert "server_name ai-join.quorate.home.arpa;" in (tmp_path / "etc/nginx/conf.d/quorate.conf").read_text()
    sh = (state / "setup/quorate-ai-worker.sh").read_text()
    assert "QUORATE_SERVER='192.168.1.10'" in sh and "-----BEGIN CERTIFICATE-----" in sh
    assert sh.count("#__QUORATE_AGENT__") == 2 and "def join_quorate" in sh          # agent appended
    ps1 = (state / "setup/quorate-ai-worker.ps1").read_bytes()
    assert b"$QuorateServer = '192.168.1.10'\r\n" in ps1 and b"\n" not in ps1.replace(b"\r\n", b"")
    assert all(b < 128 for b in ps1)


def test_a_second_apply_changes_nothing(tmp_path):
    quorate(tmp_path)
    snap = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file() and "log" not in p.parts
            and p.name not in ("setup.json", "setup.lock")}
    ctx = server(tmp_path, mounted=True, real=("openssl",))
    assert Engine(ctx).apply({"user": "admin"}, only=["gateway", "ai-devices"]), ctx.lines
    assert not any("Made" in line for line in ctx.lines), ctx.lines
    after = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file() and "log" not in p.parts
             and p.name not in ("setup.json", "setup.lock")}
    assert after == snap


def test_add_worker_gives_a_one_time_code_and_keeps_only_its_hash(tmp_path):
    ctx = quorate(tmp_path)
    result = Engine(ctx).action("ai-devices", "add_worker", {"name": "Halo two", "os": "linux"})
    code = result["secret"]
    assert join.parse_code(code) and result["url"] == "https://ai-join.quorate.home.arpa/v1/setup/linux"
    assert result["qr"] == result["url"] and result["values"]["minutes"] == 60
    cmd = result["values"]["command"]
    assert "--resolve ai-join.quorate.home.arpa:443:192.168.1.10" in cmd and result["values"]["ca_fingerprint"] in cmd
    tokens = (tmp_path / STATE / "tokens.json").read_text()
    assert code not in tokens and code.split("-")[2] not in tokens
    everything = json.dumps(Engine(ctx).status()) + json.dumps(Engine(ctx).action("ai-devices", "list_workers", {}))
    assert code not in everything and "".join(code.split("-")[2:]) not in everything
    assert json.loads(json.dumps(Engine(ctx).status()))["modules"]["ai-devices"]["pending"][0]["name"] == "Halo two"
    with pytest.raises(Exception, match="name"):
        Engine(ctx).action("ai-devices", "add_worker", {"name": "", "os": "linux"})


def test_the_join_works_once_and_signs_a_worker_certificate(tmp_path):
    ctx = quorate(tmp_path)
    code = Engine(ctx).action("ai-devices", "add_worker", {"name": "Halo two", "os": "linux"})["secret"]
    svc = join.Service(tmp_path / STATE)
    answer = svc.join(body(code, csr(tmp_path)), "192.168.1.50")
    wid = answer["worker_id"]
    assert join.WORKER_ID.match(wid) and answer["server_name"] == f"{wid}.workers.quorate.home.arpa"
    cert = tmp_path / "w.crt"
    cert.write_text(answer["certificate"])
    (tmp_path / "wca.crt").write_text(answer["worker_ca"])
    assert subprocess.run(["openssl", "verify", "-CAfile", str(tmp_path / "wca.crt"), str(cert)],
                          capture_output=True).returncode == 0
    text = subprocess.run(["openssl", "x509", "-in", str(cert), "-noout", "-text"], capture_output=True, text=True).stdout
    assert f"DNS:{wid}.workers.quorate.home.arpa" in text and "IP Address:192.168.1.50" in text
    assert "TLS Web Server Authentication" in text and "TLS Web Client Authentication" in text
    worker = join.Store(tmp_path / STATE).workers()[wid]
    assert worker["name"] == "Halo two" and worker["models"] == ["qwen3-32b"] and "token" not in worker
    assert worker["token_hash"] == join.bearer_hash(wid, answer["token"])
    with pytest.raises(join.JoinError) as again:                                   # single use
        svc.join(body(code, csr(tmp_path, "x")), "192.168.1.51")
    assert again.value.status == 401
    # the provider S3 routes with
    prov = ctx.provider("ai-devices") or Engine(ctx).module("ai-devices").providers(ctx)["ai-devices"]
    found = prov.workers(ctx)
    assert [w["id"] for w in found] == [wid] and found[0]["endpoint"] == f"https://{wid}.workers.quorate.home.arpa:8443/v1"
    assert "token_hash" not in found[0] and prov.client_tls(ctx)["cert"].endswith("router.crt")


def test_expired_and_guessed_codes(tmp_path):
    quorate(tmp_path)
    now = [time.time()]
    store = join.Store(tmp_path / STATE, now=lambda: now[0])
    _, code = store.add_token("a", "linux", 5)
    now[0] += 301
    with pytest.raises(join.JoinError, match="not valid"):
        store.redeem(code)
    _, code = store.add_token("b", "linux", 60)
    tid = join.parse_code(code)[0]
    wrong = f"QJ-{tid}-AAAA-AAAA-AAAA-AAAA"
    for _ in range(join.MAX_BAD):
        with pytest.raises(join.JoinError):
            store.redeem(wrong)
    with pytest.raises(join.JoinError):                     # five wrong guesses end the code, even the right one
        store.redeem(code)
    for bad in ("", "QJ-1", "hello", None):
        with pytest.raises(join.JoinError):
            store.redeem(bad)


def test_join_rules(tmp_path):
    ctx = quorate(tmp_path)
    svc = join.Service(tmp_path / STATE)
    add = lambda kind="linux": Engine(ctx).action("ai-devices", "add_worker", {"name": "x", "os": kind})["secret"]  # noqa: E731
    c = csr(tmp_path)
    with pytest.raises(join.JoinError, match="local network") as e:
        svc.join(body(add(), c), "8.8.8.8")
    assert e.value.status == 403
    with pytest.raises(join.JoinError, match="Windows device"):
        svc.join(body(add("windows"), c), "192.168.1.60")
    with pytest.raises(join.JoinError, match="ECDSA P-256/P-384 or RSA 3072"):
        svc.join(body(add(), csr(tmp_path, "rsa", "RSA2048")), "192.168.1.60")
    with pytest.raises(join.JoinError, match="certificate request"):
        svc.join(body(add(), "garbage"), "192.168.1.60")
    # a code is not used up by a request that failed before it was checked (wrong CSR): it still works
    code = add()
    with pytest.raises(join.JoinError):
        svc.join(body(code, "garbage"), "192.168.1.61")
    assert svc.join(body(code, c), "192.168.1.61")["worker_id"]
    svc.attempts["192.168.1.99"] = [time.time()] * 20
    with pytest.raises(join.JoinError) as e:
        svc.join(body(add(), c), "192.168.1.99")
    assert e.value.status == 429


def test_dod_needs_fips_lan_networks_and_linux(tmp_path):
    ctx = quorate(tmp_path, "dod-server", lan_networks=["192.168.1.0/24"])
    cfg = json.loads((tmp_path / STATE / "join.json").read_text())
    assert cfg["fips_required"] and not cfg["allow_windows"] and not cfg["allow_online"] and cfg["dod"]
    with pytest.raises(Exception, match="Windows AI devices are off"):
        Engine(ctx).action("ai-devices", "add_worker", {"name": "pc", "os": "windows"})
    svc = join.Service(tmp_path / STATE)
    code = Engine(ctx).action("ai-devices", "add_worker", {"name": "el", "os": "linux"})["secret"]
    assert Engine(ctx).action("ai-devices", "add_worker", {"name": "el", "os": "linux"})["values"]["minutes"] == 30
    with pytest.raises(join.JoinError, match="FIPS mode"):
        svc.join(body(code, csr(tmp_path)), "192.168.1.70")
    with pytest.raises(join.JoinError, match="local network"):
        svc.join(body(code, csr(tmp_path), fips=True), "10.9.9.9")                # not in lan_networks
    assert svc.join(body(code, csr(tmp_path, "p384", "P-384"), fips=True), "192.168.1.70")["worker_id"]


def test_heartbeat_renew_and_removal(tmp_path):
    ctx = quorate(tmp_path)
    svc = join.Service(tmp_path / STATE)
    code = Engine(ctx).action("ai-devices", "add_worker", {"name": "box", "os": "linux"})["secret"]
    a = svc.join(body(code, csr(tmp_path)), "192.168.1.50")
    wid, token = a["worker_id"], a["token"]
    beat = svc.heartbeat(wid, token, {"state": "ready", "runtime": {"kind": "lemonade", "models": ["m1", "bad name!"]}},
                         "192.168.1.50")
    assert beat["ok"] and beat["renew"] is False
    assert join.Store(tmp_path / STATE).workers()[wid]["models"] == ["m1"]
    with pytest.raises(join.JoinError) as e:
        svc.heartbeat(wid, "wrong", {}, "192.168.1.50")
    assert e.value.status == 401
    # a certificate close to its end is renewed
    later = join.Service(tmp_path / STATE, now=lambda: time.time() + 380 * 86400)
    assert later.heartbeat(wid, token, {}, "192.168.1.50")["renew"] is True
    new = svc.renew(wid, token, {"csr": csr(tmp_path, "n")})
    assert "BEGIN CERTIFICATE" in new["certificate"]
    result = Engine(ctx).action("ai-devices", "remove_worker", {"id": wid})
    assert result["ok"] and "no longer" in result["message"]
    with pytest.raises(join.JoinError) as e:
        svc.heartbeat(wid, token, {}, "192.168.1.50")
    assert e.value.status == 410
    assert json.loads((tmp_path / STATE / "revoked.json").read_text())[0]["id"] == wid


def test_the_workers_ca_refuses_names_outside_its_constraints(tmp_path):
    quorate(tmp_path)
    state = tmp_path / STATE
    pem = join._issue(state, "evil.example.com", "8.8.8.8", "serverAuth", csr_pem=csr(tmp_path))
    (tmp_path / "evil.crt").write_text(pem)
    r = subprocess.run(["openssl", "verify", "-CAfile", str(state / "ca.crt"), str(tmp_path / "evil.crt")],
                       capture_output=True, text=True)
    assert r.returncode != 0 and "subtree" in (r.stdout + r.stderr).lower()


def test_worker_status_asks_over_mutual_tls(tmp_path):
    ctx = quorate(tmp_path)
    code = Engine(ctx).action("ai-devices", "add_worker", {"name": "box", "os": "linux"})["secret"]
    a = join.Service(tmp_path / STATE).join(body(code, csr(tmp_path)), "192.168.1.50")
    ctx.runner.on("curl", stdout=json.dumps({"ok": True, "state": "ready", "models": ["m1"]}))
    result = Engine(ctx).action("ai-devices", "worker_status", {})
    assert result["values"]["workers"][0]["probe"]["ok"] and result["message"].startswith("1 of 1")
    call = ctx.runner.find("curl")[-1].cmd
    assert "--cert" in call and "--resolve" in call and f"{a['server_name']}:8443:192.168.1.50" in call
    assert call[-1] == f"https://{a['server_name']}:8443/quorate/health"


def test_setup_file_and_usb_bundle(tmp_path):
    ctx = quorate(tmp_path)
    r = Engine(ctx).action("ai-devices", "setup_file", {"os": "windows"})
    data = base64.b64decode(r["values"]["content_b64"])
    assert r["values"]["filename"] == "quorate-ai-worker.ps1" and data.startswith(b"# Quorate AI worker setup")
    usb = tmp_path / "run/media/admin/STICK"
    usb.mkdir(parents=True)
    r = Engine(ctx).action("ai-devices", "usb_bundle", {"target": "/run/media/admin/STICK", "os": "windows",
                                                        "include_code": True, "name": "Gaming PC"})
    folder = usb / "quorate-ai-worker"
    assert {p.name for p in folder.iterdir()} >= {"quorate-ai-worker.sh", "quorate-ai-worker.ps1",
                                                  "quorate-ai-worker.cmd", "README.txt", "join-code.txt"}
    assert (folder / "join-code.txt").read_text().strip() == r["secret"]
    assert stat.S_IMODE((folder / "join-code.txt").stat().st_mode) == 0o600
    with pytest.raises(Exception, match="USB drive"):
        Engine(ctx).action("ai-devices", "usb_bundle", {"target": "/etc", "os": "linux"})


def test_the_http_api_on_loopback(tmp_path):
    ctx = quorate(tmp_path)
    code = Engine(ctx).action("ai-devices", "add_worker", {"name": "box", "os": "linux"})["secret"]
    httpd = join.serve(str(tmp_path / STATE), "127.0.0.1:0")
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    def post(path, data, token=None, ip="192.168.1.50"):
        req = urllib.request.Request(base + path, data=json.dumps(data).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-Real-IP": ip,
                                              **({"Authorization": f"Bearer {token}"} if token else {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    try:
        with urllib.request.urlopen(base + "/v1/info", timeout=10) as resp:
            info = json.loads(resp.read())
        assert info["domain"] == "quorate.home.arpa" and "token" not in json.dumps(info)
        with urllib.request.urlopen(base + "/v1/setup/linux", timeout=10) as resp:
            assert resp.headers["Content-Disposition"].endswith('"quorate-ai-worker.sh"')
            assert b"QUORATE_SERVER='192.168.1.10'" in resp.read()
        status, a = post("/v1/join", body(code, csr(tmp_path)))
        assert status == 200 and a["token"]
        status, again = post("/v1/join", body(code, csr(tmp_path)))
        assert status == 401 and "not valid" in again["error"]
        status, beat = post(f"/v1/workers/{a['worker_id']}/heartbeat", {"state": "ready"}, a["token"])
        assert status == 200 and beat["ok"]
        status, _ = post(f"/v1/workers/{a['worker_id']}/heartbeat", {}, "nope")
        assert status == 401
        status, big = post("/v1/join", {"code": "x" * (join.MAX_BODY + 10)})
        assert status == 413
        status, _ = post(f"/v1/workers/{a['worker_id']}/leave", {}, a["token"])
        assert status == 200 and not join.Store(tmp_path / STATE).workers()
    finally:
        httpd.shutdown()
    with pytest.raises(SystemExit):
        join.serve(str(tmp_path / STATE), "0.0.0.0:8018")


def test_switching_ai_devices_off(tmp_path):
    quorate(tmp_path)
    ctx = server(tmp_path, mounted=True, real=("openssl",))
    assert Engine(ctx).apply(request(ai_devices={"enabled": False}), only=["ai-devices"])
    assert "systemctl disable --now quorate-ai-join.service" in ctx.runner.commands
    routes = json.loads((tmp_path / "etc/quorate/routes.json").read_text())["routes"]
    assert not any(r["host"].startswith("ai-join.") for r in routes)
    assert (tmp_path / STATE / "ca.key").exists()                                 # the CA stays
    assert Path(tmp_path / dev.UNIT_FILE.lstrip("/")).exists()
