"""Integration (I1, wave 3): the AI parts of three agents working together, with the real modules and the real
openssl: S7's ai-devices (join, workers' CA, router certificate) and S3's ai module and router. A device that joined
is served through the one endpoint, over mutual TLS with the router's certificate; nothing else may connect.
python3 -m pytest tests/test_integration_ai.py"""
from __future__ import annotations

import json
import shutil
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from ai_fixtures import HALO, drivers_in_place
from coretools import request, server
from quorate.engine import Engine
from quorate.modules import _ai_join as join
from quorate.modules import ai_devices as dev
from quorate.modules._ai import router

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")
STATE = dev.STATE_DIR.lstrip("/")


def make_csr(folder: Path) -> tuple[Path, str]:
    key, req = folder / "w.key", folder / "w.csr"
    subprocess.run(["openssl", "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", str(key)],
                   check=True, capture_output=True)
    subprocess.run(["openssl", "req", "-new", "-key", str(key), "-subj", "/CN=ai-worker", "-out", str(req)],
                   check=True, capture_output=True)
    return key, req.read_text()


class Worker:
    """The device's front door as S7's worker sets it up: TLS with its own certificate, client certificates from the
    workers' CA required, an OpenAI-like answer behind it."""

    def __init__(self, folder: Path, cert_pem: str, key: Path, ca_pem: str):
        (folder / "w.crt").write_text(cert_pem)
        (folder / "ca.crt").write_text(ca_pem)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(str(folder / "w.crt"), str(key))
        tls.load_verify_locations(str(folder / "ca.crt"))
        tls.verify_mode = ssl.CERT_REQUIRED
        self.peers = []
        me = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                me.peers.append(dict(x[0] for x in self.connection.getpeercert()["subject"]))
                data = json.dumps({"model": body["model"], "choices": [{"message": {"role": "assistant",
                                                                                    "content": "from the device"}}]})
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data.encode())

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.socket = tls.wrap_socket(self.httpd.socket, server_side=True)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


def test_a_joined_ai_device_is_served_through_the_one_endpoint_over_mutual_tls(tmp_path, monkeypatch):
    drivers_in_place(tmp_path, HALO)
    ctx = server(tmp_path, real=("openssl",), hardware=HALO)
    assert Engine(ctx).apply(request(gateway={"enabled": True}, ai_devices={"enabled": True},
                                     ai={"enabled": True, "web_search": False}),
                             only=["gateway", "ai-devices", "ai"]), "\n".join(ctx.lines)
    # a Linux PC with a GPU joins (what quorate-ai-worker.sh does): its own key, a CSR, a one-time code
    store = join.Store(tmp_path / STATE)
    _, code = store.add_token("Garage PC", "linux", 30)
    key, csr = make_csr(tmp_path)
    svc = join.Service(tmp_path / STATE)
    answer = svc.join({"code": code, "name": "Garage PC", "csr": csr, "os": {"family": "linux"}, "port": 8443,
                       "hardware": {"profile": "nvidia"}, "runtime": {"kind": "llamacpp", "port": 8080,
                                                                      "models": [{"id": "qwen3-32b"}]}},
                      "192.168.1.50")
    svc.heartbeat(answer["worker_id"], answer["token"], {"state": "ready", "runtime": {
        "kind": "llamacpp", "models": [{"id": "qwen3-32b"}]}}, "192.168.1.50")

    # Heal's next look at the AI (health) picks the device up: its model is on the endpoint
    Engine(ctx).health()
    routes = json.loads((tmp_path / "srv/appdata/ai/router/config/routes.json").read_text())
    route = routes["models"]["qwen3-32b"]
    assert route["upstream"] == f"https://{answer['server_name']}:8443/v1"
    assert route["connect"] == "192.168.1.50" and route["tls"] == "workers"
    tls_dir = tmp_path / "srv/appdata/ai/router/config/workers"
    assert sorted(p.name for p in tls_dir.iterdir()) == ["ca.crt", "router.crt", "router.key"]   # never ca.key
    assert oct((tls_dir / "router.key").stat().st_mode & 0o777) == "0o640"

    # the router reaches the device at its address, checks it is that worker, and shows its own certificate
    worker = Worker(tmp_path, answer["certificate"], key, answer["worker_ca"])
    try:
        monkeypatch.setattr(router, "WORKERS_TLS", str(tls_dir))
        here = dict(route, connect="127.0.0.1", upstream=f"https://{answer['server_name']}:{worker.port}/v1")
        status, data = router.post_json(here["upstream"] + "/chat/completions",
                                        {"model": "qwen3-32b", "messages": []}, route=here)
        assert status == 200 and data["choices"][0]["message"]["content"] == "from the device"
        assert worker.peers[-1]["commonName"].startswith("router.workers.")
        # another name than the worker's certificate holds is refused (no talking to an impostor)
        wrong = dict(here, upstream=f"https://w0000000000.workers.quorate.home.arpa:{worker.port}/v1")
        with pytest.raises(ssl.SSLError):
            router.post_json(wrong["upstream"] + "/chat/completions", {"model": "qwen3-32b"}, route=wrong)
    finally:
        worker.close()

    # the device leaves: its model goes from the endpoint at the next look
    svc.leave(answer["worker_id"], answer["token"])
    Engine(ctx).health()
    routes = json.loads((tmp_path / "srv/appdata/ai/router/config/routes.json").read_text())
    assert "qwen3-32b" not in routes["models"]


def test_cipher_gets_quorates_lemonade_on_an_amd_machine(tmp_path):
    """S3's ai module and S5's cipher module together on a DOD Server with a Ryzen AI Max: CIPHER drives Lemonade
    Server's own API, so it gets Quorate's Lemonade on the shared Docker network, with Lemonade's key."""
    from ciphertools import make_kit, start_reply
    from quorate.modules import _cipher_kit as kit
    drivers_in_place(tmp_path, HALO)
    ctx = server(tmp_path, "dod-server", base="el", hardware=HALO)
    make_kit(tmp_path / "usr/share/quorate/cipher/CIPHER-0.20.1.zip")
    ctx.runner.on("bash", reply=start_reply())
    ctx.runner.on("docker", "image", "inspect", rc=1)
    assert Engine(ctx).apply(request(ai={"enabled": True}, cipher={"enabled": True})), "\n".join(ctx.lines)
    env = (tmp_path / "srv/cipher/.env").read_text()
    assert kit.env_get(env, "LEMONADE_URL") == "http://ai-lemonade:13305"
    assert kit.env_get(env, "LEMONADE_API_KEY") == ctx.secrets.get("stacks.ai-lemonade.lemonade_api_key")
    user = (tmp_path / "srv/cipher" / kit.USER_COMPOSE).read_text()
    api = user.split("  cipher-api:", 1)[1].split("\n  cipher-", 1)[0]
    assert "      quorate: {}" in api and "      default: {}" in api
    assert user.rstrip().endswith("networks:\n  quorate:\n    external: true")
    assert "quorate: {}" not in user.split("  cipher-proxy:", 1)[1].split("\n  cipher-", 1)[0]  # only AI callers
    # CIPHER's provider is there now; it offers no MCP search tool (0.20.1), so no CIPHER analyst agent yet
    from quorate.modules._ai import store
    assert Engine(ctx).ctx.provider("cipher").mcp_url(ctx) is None
    assert "cipher-analyst" not in store.agents(ctx)
