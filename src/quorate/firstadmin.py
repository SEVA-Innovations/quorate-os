"""Tools that make their first visitor their administrator (R1-011) get an administrator from Quorate instead, with a
password made on this server (shown once in the Control Center, kept in the secrets store):

  dockge_has_admin(ctx)               Dockge's own database (/srv/appdata/dockge/dockge.db) has a user
  dockge_setup(url, user, password)   Dockge's first-run "setup" call over Socket.IO (Engine.IO 4, HTTP long-polling,
                                      standard library only): the same call its setup page makes
Portainer takes its first administrator from --admin-password-file (core/compose.yaml); Open WebUI from
WEBUI_ADMIN_EMAIL / WEBUI_ADMIN_PASSWORD with sign-up off (ai/compose.yaml).
"""

from __future__ import annotations

import json
import sqlite3
import time
import urllib.parse
import urllib.request
from typing import Any, Callable

DOCKGE_DB = "/srv/appdata/dockge/dockge.db"
DOCKGE_URL = "http://127.0.0.1:5001"
DOCKGE_SECRET = "stacks.core.dockge_admin"
ADMIN_USER = "admin"
SEP = "\x1e"                       # Engine.IO 4 packet separator in a polling payload


def dockge_has_admin(ctx: Any) -> bool:
    path = ctx.path(DOCKGE_DB)
    if not path.is_file():
        return False
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        try:
            row = con.execute("SELECT COUNT(*) FROM user").fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return False
    return bool(row and row[0])


class SocketIoError(Exception):
    pass


def _http(opener: Callable[..., Any], method: str, url: str, body: str | None = None, timeout: float = 10) -> str:
    req = urllib.request.Request(url, data=body.encode() if body is not None else None, method=method,
                                 headers={"Content-Type": "text/plain;charset=UTF-8"} if body is not None else {})
    with opener(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def dockge_setup(url: str, username: str, password: str, *, opener: Callable[..., Any] | None = None,
                 wait: float = 20) -> dict:
    """Emit Dockge's "setup" (username, password) with an acknowledgement and return its answer ({"ok", "msg"}).
    SocketIoError when Dockge cannot be reached or does not answer."""
    opener = opener or urllib.request.urlopen
    base = url.rstrip("/") + "/socket.io/?EIO=4&transport=polling"
    try:
        first = _http(opener, "GET", base)
    except OSError as exc:
        raise SocketIoError(f"Dockge does not answer ({exc})") from None
    if not first.startswith("0"):
        raise SocketIoError("Dockge's answer is not Socket.IO")
    sid = json.loads(first[1:].split(SEP)[0]).get("sid")
    if not sid:
        raise SocketIoError("Dockge gave no session")
    poll = f"{base}&sid={urllib.parse.quote(sid)}"
    _http(opener, "POST", poll, "40")                                   # connect to the main namespace
    payload = json.dumps(["setup", username, password])
    sent = False
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        for packet in _http(opener, "GET", poll, timeout=30).split(SEP):
            if packet == "2":                                           # Engine.IO ping
                _http(opener, "POST", poll, "3")
            elif packet.startswith("40") and not sent:                  # connected: now ask
                _http(opener, "POST", poll, "420" + payload)
                sent = True
            elif packet.startswith("430"):                              # the acknowledgement of call 0
                answer = json.loads(packet[3:])
                result = answer[0] if isinstance(answer, list) and answer else answer
                return result if isinstance(result, dict) else {"ok": False, "msg": str(result)}
            elif packet.startswith("44"):
                raise SocketIoError(f"Dockge refused the connection: {packet[2:200]}")
    raise SocketIoError("Dockge did not answer the setup in time")
