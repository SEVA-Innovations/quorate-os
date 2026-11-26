#!/usr/bin/python3
"""Serve the Control Center like Cockpit does (same paths, same Content-Security-Policy) with a fake cockpit.js.

  python3 tests/ui/harness/serve.py [port]        then open
  http://127.0.0.1:8765/cockpit/quorate/index.html?edition=dod-server#/wizard

Paths: /cockpit/quorate/* -> src/cockpit/quorate/*, /cockpit/base1/cockpit.js -> fake-cockpit.js,
/fixtures/* -> tests/ui/fixtures/*, /login/<edition>/... -> a Cockpit login page preview with Quorate branding
(needs Cockpit's login.html and login.css in $QUORATE_COCKPIT_STATIC, see tests/ui/screenshots.py).
"""

from __future__ import annotations

import os
import re
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
QUORATE = REPO / "src/cockpit/quorate"
BRANDING = REPO / "src/cockpit/branding"
FIXTURES = REPO / "tests/ui/fixtures"
# Cockpit's default policy for package pages (cockpit_web_response_security_policy); no manifest override needed.
CSP = ("default-src 'self'; connect-src 'self' ws: wss:; form-action 'self'; base-uri 'self'; object-src 'none'; "
       "font-src 'self' data:; img-src 'self' data:; block-all-mixed-content")
TYPES = {".js": "text/javascript", ".css": "text/css", ".html": "text/html; charset=utf-8", ".json": "application/json",
         ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2", ".ico": "image/x-icon", ".txt": "text/plain"}
OS_RELEASE = {
    "consumer-server": {"NAME": "Quorate", "VARIANT": "Server", "VARIANT_ID": "consumer-server", "ID": "quorate"},
    "consumer-desktop": {"NAME": "Quorate", "VARIANT": "Desktop", "VARIANT_ID": "consumer-desktop", "ID": "quorate"},
    "dod-server": {"NAME": "Quorate", "VARIANT": "DOD Server", "VARIANT_ID": "dod-server", "ID": "quorate"},
    "dod-desktop": {"NAME": "Quorate", "VARIANT": "DOD Desktop", "VARIANT_ID": "dod-desktop", "ID": "quorate"},
}


def branding_file(edition: str, name: str) -> Path | None:
    """Cockpit's lookup order: branding/<ID>-<VARIANT_ID>, then branding/<ID> (then ID_LIKE, default)."""
    for d in (BRANDING / f"quorate-{edition}", BRANDING / "quorate"):
        p = d / name
        if p.is_file():
            return p
    return None


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *args):  # quiet
        pass

    def send_file(self, path: Path, csp: bool = False, template: dict | None = None):
        if not path or not path.is_file():
            self.send_error(404)
            return
        data = path.read_bytes()
        if template is not None:
            text = data.decode()
            text = re.sub(r"\$\{([A-Z_]+)\}", lambda m: template.get(m.group(1), ""), text)
            data = text.encode()
        self.send_response(200)
        self.send_header("Content-Type", TYPES.get(path.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if csp:
            self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0].split("#", 1)[0]
        if path == "/cockpit/base1/cockpit.js":
            return self.send_file(HERE / "fake-cockpit.js")
        if path.startswith("/cockpit/quorate/"):
            rel = path[len("/cockpit/quorate/"):] or "index.html"
            target = (QUORATE / rel).resolve()
            if QUORATE not in target.parents and target != QUORATE:
                return self.send_error(403)
            return self.send_file(target, csp=True)
        if path == "/login-preview.js":
            return self.send_file(HERE / "login-preview.js")
        if path.startswith("/fixtures/"):
            return self.send_file(FIXTURES / Path(path).name)
        m = re.match(r"^/login/([a-z-]+)/(.*)$", path)
        if m:
            edition, rest = m.group(1), m.group(2) or "login.html"
            static = Path(os.environ.get("QUORATE_COCKPIT_STATIC", "/opt/quorate-dev/ui-research"))
            if rest == "login.html":
                # Cockpit's own login.html, its login.js swapped for a small preview script
                html = (static / "login.html").read_text()
                html = re.sub(r'<script type="text/javascript" src="cockpit/static/login.js"></script>',
                              '<script src="/login-preview.js"></script>', html)
                data = html.encode()
                self.send_response(200)
                self.send_header("Content-Type", TYPES[".html"])
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return None
            if rest.startswith("cockpit/static/"):
                name = rest[len("cockpit/static/"):]
                if name == "login.css":
                    return self.send_file(static / "login.css")
                if name == "anaconda-branding.css":     # cockpit-ws links it to quorate-logos' installer CSS (U2)
                    return self.send_file(REPO / "src/boot/art/consumer/anaconda/webui.css")
                f = branding_file(edition, name)
                return self.send_file(f, template=OS_RELEASE.get(edition, {}) if name.endswith(".css") else None)
        self.send_error(404)


def start(port: int = 0) -> tuple[ThreadingHTTPServer, int]:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


if __name__ == "__main__":
    srv, port = start(int(sys.argv[1]) if len(sys.argv) > 1 else 8765)
    print(f"http://127.0.0.1:{port}/cockpit/quorate/index.html?edition=consumer-server")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        srv.shutdown()
