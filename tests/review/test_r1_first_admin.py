"""R1-011 fixed: Dockge, Portainer and Open WebUI never make their first visitor an administrator. Quorate makes
Dockge's administrator with Dockge's own first-run call (Socket.IO) and keeps Dockge on this server until it exists;
Portainer takes its administrator from a password made on this server (--admin-password-file); Open WebUI gets its
administrator from WEBUI_ADMIN_* with sign-up off. The passwords are shown in Setup, never in status.
python3 -m pytest tests/review/test_r1_first_admin.py"""
import json
import sqlite3
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from coretools import ROOT, request, server  # noqa: E402

from quorate import firstadmin  # noqa: E402
from quorate import stacks as stacklib  # noqa: E402
from quorate.engine import Engine  # noqa: E402


class FakeDockge(BaseHTTPRequestHandler):
    """Engine.IO 4 polling, as Dockge's Socket.IO server answers it."""
    queue: list = []
    got: list = []

    def log_message(self, *a):
        pass

    def _send(self, text):
        raw = text.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802
        if "sid=" not in self.path:
            self._send('0{"sid":"abc","upgrades":[],"pingInterval":25000,"pingTimeout":20000}')
            return
        q = type(self).queue
        self._send("\x1e".join(q) if q else "2")
        q.clear()

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        type(self).got.append(body)
        if body == "40":
            type(self).queue.append('40{"sid":"xyz"}')
            type(self).queue.append('42["info",{"version":"1.5.0"}]')
        elif body.startswith('420["setup"'):
            type(self).queue.append('430[{"ok":true,"msg":"successAdded","msgi18n":true}]')
        self._send("ok")


def test_the_dockge_setup_call():
    FakeDockge.queue, FakeDockge.got = [], []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeDockge)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        answer = firstadmin.dockge_setup(f"http://127.0.0.1:{srv.server_address[1]}", "admin", "s3cret-pass-word")
    finally:
        srv.shutdown()
    assert answer["ok"] is True
    assert '420["setup", "admin", "s3cret-pass-word"]' in FakeDockge.got


def test_dockge_has_admin_reads_its_database(tmp_path):
    ctx = server(tmp_path, "consumer-server")
    assert not firstadmin.dockge_has_admin(ctx)
    db = tmp_path / "srv/appdata/dockge/dockge.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE user (id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
    con.commit()
    assert not firstadmin.dockge_has_admin(ctx)
    con.execute("INSERT INTO user (username, password) VALUES ('admin', 'x')")
    con.commit()
    con.close()
    assert firstadmin.dockge_has_admin(ctx)


def test_core_tools_get_their_administrators(tmp_path):
    ctx = server(tmp_path, "consumer-server")
    ctx.dockge_ready = True
    assert Engine(ctx).apply(request(stacks={}), only=["stacks"]), "\n".join(ctx.lines)
    env = stacklib.read_env(tmp_path / "srv/stacks/core/.env")
    assert env["DOCKGE_BIND"] == "0.0.0.0"                     # the administrator is there: Quorate 1's LAN port
    portainer = env["PORTAINER_ADMIN_PASSWORD"]
    compose = yaml.safe_load((tmp_path / "srv/stacks/core/compose.yaml").read_text())
    p = compose["services"]["portainer"]
    assert p["command"] == ["--admin-password-file", "/run/secrets/portainer_admin"] and p["secrets"] == ["portainer_admin"]
    assert compose["secrets"]["portainer_admin"]["environment"] == "PORTAINER_ADMIN_PASSWORD"
    revealed = Engine(ctx).action("stacks", "portainer_password", {})
    assert revealed["secret"] == portainer
    dockge = Engine(ctx).action("stacks", "dockge_password", {})["secret"]
    status = json.dumps(Engine(ctx).status(), default=str)
    assert portainer not in status and dockge not in status
    schema = next(m for m in Engine(ctx).schema()["modules"] if m["id"] == "stacks")
    assert {f["key"] for f in schema["fields"]} >= {"dockge_password", "portainer_password"}


def test_without_an_administrator_dockge_stays_on_this_server(tmp_path):
    ctx = server(tmp_path, "consumer-server")
    ctx.dockge_ready = False
    Engine(ctx).apply(request(stacks={}), only=["stacks"])
    env = stacklib.read_env(tmp_path / "srv/stacks/core/.env")
    assert env["DOCKGE_BIND"] == "127.0.0.1"
    assert any("Dockge has no administrator yet" in line for line in ctx.lines)
    routes = json.loads((tmp_path / "etc/quorate/routes.json").read_text()) if (tmp_path / "etc/quorate/routes.json").exists() else {}
    assert "dockge" not in json.dumps(routes.get("routes", routes))


def test_open_webui_never_takes_a_first_visitor_as_admin():
    compose = yaml.safe_load((ROOT / "src/stacks/ai/compose.yaml").read_text())
    env = compose["services"]["open-webui"]["environment"]
    assert env["ENABLE_SIGNUP"] == "false"
    assert env["WEBUI_ADMIN_EMAIL"] == "${AI_ADMIN_EMAIL:-}" and env["WEBUI_ADMIN_PASSWORD"] == "${AI_ADMIN_PASSWORD:-}"
