"""R1 review: the agents' fetch_page checks only the first address; redirects (and 100.64.0.0/10, the tailnet) are
not checked (R1-008). Fixed by F1 (the xfail marker is gone)."""
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import coretools  # noqa: E402,F401  (puts src/ on sys.path)

from quorate.modules._ai import mcp  # noqa: E402


class _H(BaseHTTPRequestHandler):
    def log_message(self, *a):  # noqa: D401
        pass

    def do_GET(self):  # noqa: N802
        if self.path == "/go":
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/inside")
            self.end_headers()
            return
        body = b"<html>INTERNAL-ONLY container logs</html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def site():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv.server_port
    srv.shutdown()


def test_a_redirect_to_a_private_address_is_refused(site):
    # "public.test" stands for a public web page (the check says yes for it); the page redirects to loopback
    web = mcp.Web("http://searxng.invalid", check_host=lambda h: h == "localhost" or mcp.public_address(h))
    try:
        got = web.fetch_page(f"http://localhost:{site}/go")
    except (ValueError, OSError):
        return
    assert "INTERNAL-ONLY" not in got["text"]


def test_tailnet_addresses_are_not_public(monkeypatch):
    monkeypatch.setattr(mcp.socket, "getaddrinfo", lambda host, port: [(2, 1, 6, "", ("100.101.102.103", 0))])
    assert mcp.public_address("my-server.tailnet.ts.net") is False


def test_each_redirect_is_checked_like_the_first_address(site):
    """R1-008 fixed: the redirect handling itself (a test-only Web that lets 'localhost' and its port through)."""
    web = mcp.Web("http://searxng.invalid", check_host=lambda h: h == "localhost", check_ip=lambda ip: True,
                  ports=None)
    with pytest.raises(ValueError, match="private network"):
        web.fetch_page(f"http://localhost:{site}/go")              # -> http://127.0.0.1:<port>/inside
    assert "INTERNAL-ONLY" in web.fetch_page(f"http://localhost:{site}/inside")["text"]


def test_only_the_usual_ports(monkeypatch):
    monkeypatch.setattr(mcp.socket, "getaddrinfo", lambda host, port: [(2, 1, 6, "", ("93.184.216.34", 0))])
    with pytest.raises(ValueError, match="usual ports"):
        mcp.Web("http://s").fetch_page("http://example.com:8080/")


@pytest.mark.parametrize("ip", ["100.64.0.1", "::ffff:10.0.0.1", "64:ff9b::7f00:1", "2002:7f00:1::", "fd00::1",
                                "172.18.0.5", "169.254.169.254"])
def test_addresses_that_are_not_public(ip):
    assert mcp.public_ip(ip) is False


def test_the_connection_goes_to_the_checked_address(monkeypatch):
    """No second DNS lookup between the check and the connection (DNS rebinding)."""
    answers = iter([[(2, 1, 6, "", ("93.184.216.34", 0))], [(2, 1, 6, "", ("127.0.0.1", 0))]])
    monkeypatch.setattr(mcp.socket, "getaddrinfo", lambda host, port: next(answers))
    seen = []

    def connect(address, timeout=None):
        seen.append(address)
        raise OSError("stop here")

    monkeypatch.setattr(mcp.socket, "create_connection", connect)
    with pytest.raises(OSError):
        mcp.Web("http://s", check_host=lambda h: True).fetch_page("http://example.com/")
    assert seen == [("93.184.216.34", 80)]
