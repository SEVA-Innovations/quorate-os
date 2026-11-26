#!/usr/bin/env python3
"""Small MCP servers for Quorate's agents (Model Context Protocol, Streamable HTTP transport, JSON answers).

  python3 /app/mcp.py files     read-only files: list_folder, read_file, search_files, file_info over the folders
                                in QUORATE_MCP_ROOTS ("/data/files=Shared files,/data/knowledge=Knowledge"), which
                                the compose file mounts read-only
  python3 /app/mcp.py web       web_search (the local SearXNG at QUORATE_SEARXNG) and fetch_page (public http/https
                                addresses only); consumer editions only

Listens on QUORATE_MCP_LISTEN (default 0.0.0.0:8090) at /mcp, only on the shared Docker network (no host port).
Standard library only; runs in the same UBI Python image as the router.
"""

from __future__ import annotations

import html
import http.client
import ipaddress
import json
import os
import re
import socket
import sys
import time
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

PROTOCOL = "2025-06-18"
TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".xml", ".html", ".htm",
            ".log", ".ini", ".conf", ".cfg", ".toml", ".py", ".js", ".ts", ".sh", ".sql", ".srt", ".vtt", ".rst",
            ".tex", ".eml"}
MAX_READ = 200_000
MAX_SEARCH_FILE = 4 * 1024 * 1024


# ------------------------------------------------------------------------------------------------------ files
def parse_roots(text: str) -> dict[str, Path]:
    """"/data/files=Shared files,/data/knowledge=Knowledge" -> {"Shared files": Path("/data/files"), ...}"""
    roots: dict[str, Path] = {}
    for part in (text or "").split(","):
        if not part.strip():
            continue
        path, _, label = part.partition("=")
        p = Path(path.strip())
        roots[(label or p.name).strip()] = p
    return roots


class Files:
    def __init__(self, roots: dict[str, Path]) -> None:
        self.roots = {k: v.resolve() for k, v in roots.items()}

    def _resolve(self, path: str) -> tuple[str, Path, Path]:
        """'Shared files/reports/q3.md' -> (root label, root, the file), refusing anything outside the roots."""
        path = (path or "").strip().lstrip("/")
        if not path:
            raise ValueError("Give a path that starts with one of: " + ", ".join(self.roots))
        for label, root in sorted(self.roots.items(), key=lambda kv: -len(kv[0])):
            if path == label or path.startswith(label + "/"):
                rest = path[len(label):].lstrip("/")
                target = (root / rest).resolve()
                if target != root and root not in target.parents:
                    raise ValueError("That path leaves the shared folders.")
                return label, root, target
        raise ValueError(f"Unknown folder. The folders are: {', '.join(self.roots)}")

    def _name(self, label: str, root: Path, p: Path) -> str:
        rel = p.relative_to(root).as_posix()
        return label if rel == "." else f"{label}/{rel}"

    def list_folder(self, path: str = "") -> dict:
        if not path:
            return {"folders": [{"name": k, "type": "folder"} for k in self.roots]}
        label, root, target = self._resolve(path)
        if not target.is_dir():
            raise ValueError("That is not a folder.")
        items = []
        for child in sorted(target.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower()))[:500]:
            if child.name.startswith("."):
                continue
            try:
                st = child.stat()
            except OSError:
                continue
            items.append({"name": self._name(label, root, child), "type": "folder" if child.is_dir() else "file",
                          "size": None if child.is_dir() else st.st_size,
                          "modified": time.strftime("%Y-%m-%d %H:%M", time.gmtime(st.st_mtime))})
        return {"folder": path, "items": items}

    def read_file(self, path: str, offset: int = 0, max_chars: int = 40_000) -> dict:
        label, root, target = self._resolve(path)
        if not target.is_file():
            raise ValueError("That is not a file.")
        if target.suffix.lower() not in TEXT_EXT:
            raise ValueError(f"Only text files can be read here ({target.suffix or 'no extension'} is not one); "
                             "upload documents in the chat instead.")
        text = target.read_text(encoding="utf-8", errors="replace")
        if target.suffix.lower() in (".html", ".htm"):
            text = html_to_text(text)
        offset = max(0, int(offset or 0))
        size = max(1000, min(int(max_chars or 40_000), MAX_READ))
        part = text[offset:offset + size]
        return {"path": self._name(label, root, target), "offset": offset, "length": len(text),
                "more": offset + size < len(text), "text": part}

    def search_files(self, query: str, path: str = "", max_results: int = 25) -> dict:
        q = (query or "").strip().lower()
        if len(q) < 2:
            raise ValueError("Search for at least two characters.")
        bases = [self._resolve(path)] if path else [(k, v, v) for k, v in self.roots.items()]
        hits: list[dict] = []
        limit = max(1, min(int(max_results or 25), 100))
        for label, root, base in bases:
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
                for name in sorted(filenames):
                    if len(hits) >= limit:
                        return {"query": query, "results": hits, "more": True}
                    p = Path(dirpath) / name
                    if name.startswith("."):
                        continue
                    shown = self._name(label, root, p)
                    if q in name.lower():
                        hits.append({"path": shown, "match": "name"})
                        continue
                    if p.suffix.lower() not in TEXT_EXT:
                        continue
                    try:
                        if p.stat().st_size > MAX_SEARCH_FILE:
                            continue
                        with p.open(encoding="utf-8", errors="replace") as fh:
                            for n, line in enumerate(fh, 1):
                                if q in line.lower():
                                    hits.append({"path": shown, "line": n, "text": line.strip()[:300]})
                                    break
                    except OSError:
                        continue
        return {"query": query, "results": hits, "more": False}

    def file_info(self, path: str) -> dict:
        label, root, target = self._resolve(path)
        st = target.stat()
        return {"path": self._name(label, root, target), "type": "folder" if target.is_dir() else "file",
                "size": st.st_size, "modified": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime))}


def html_to_text(text: str) -> str:
    text = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</h\d>|</li>|</tr>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


# ------------------------------------------------------------------------------------------------------ web
# addresses that are never a public web page, beside what ipaddress calls not global (R1-008): the tailnet / CGNAT
# range (this server's own Tailscale address, where published ports and Dozzle answer), NAT64 and 6to4 (they carry
# an IPv4 address inside), and Teredo
NOT_PUBLIC = [ipaddress.ip_network(n) for n in ("100.64.0.0/10", "64:ff9b::/96", "64:ff9b:1::/48", "2002::/16",
                                                 "2001::/32", "fc00::/7", "fe80::/10")]
PORTS = (80, 443)
MAX_REDIRECTS = 5


def public_ip(text: str) -> bool:
    """True for an address on the public internet only (ip.is_global, and none of NOT_PUBLIC)."""
    try:
        ip = ipaddress.ip_address(str(text).split("%")[0])
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    if not ip.is_global or ip.is_multicast:
        return False
    return not any(ip in net for net in NOT_PUBLIC if net.version == ip.version)


def resolve(host: str) -> list[str]:
    """Every address of `host` (one DNS lookup; the fetch then connects to one of these, not to a new lookup)."""
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return []
    return list(dict.fromkeys(info[4][0].split("%")[0] for info in infos))


def public_address(host: str) -> bool:
    """True when every address of `host` is a public one (no loopback, private, link-local, tailnet, NAT64 ...)."""
    found = resolve(host)
    return bool(found) and all(public_ip(a) for a in found)


class _PinnedHTTP(http.client.HTTPConnection):
    """An HTTP connection to the address that was checked (the Host header still names the site)."""

    def __init__(self, host: str, port: int, *, ip: str, timeout: float) -> None:
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self) -> None:
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


class _PinnedHTTPS(http.client.HTTPSConnection):
    """HTTPS to the checked address; the certificate is still checked against the site's name (SNI)."""

    def __init__(self, host: str, port: int, *, ip: str, timeout: float, context: Any) -> None:
        super().__init__(host, port, timeout=timeout, context=context)
        self._ip = ip

    def connect(self) -> None:
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class Web:
    def __init__(self, searxng: str, opener: Any = None, check_host: Callable[[str], bool] = public_address,
                 check_ip: Callable[[str], bool] | None = None, ports: tuple | None = PORTS) -> None:
        """check_host: may this name be fetched; check_ip: may this address be connected to (default: public_ip,
        or check_host itself when only that is given); ports: the ports a page may be on (None: any, for tests)."""
        self.searxng = searxng.rstrip("/")
        self.opener = opener or urllib.request.build_opener()
        self.check_host = check_host
        self.check_ip = check_ip or (public_ip if check_host is public_address else check_host)
        self.ports = ports

    def web_search(self, query: str, max_results: int = 8) -> dict:
        q = (query or "").strip()
        if not q:
            raise ValueError("Say what to search for.")
        url = f"{self.searxng}/search?{urllib.parse.urlencode({'q': q, 'format': 'json', 'safesearch': 1})}"
        with self.opener.open(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=20) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        out = []
        for item in (data.get("results") or [])[:max(1, min(int(max_results or 8), 20))]:
            out.append({"title": item.get("title"), "url": item.get("url"),
                        "snippet": (item.get("content") or "")[:400]})
        return {"query": q, "results": out}

    def _checked(self, url: str) -> tuple:
        """(parts, address to connect to) or ValueError: http(s), a public name, a public address, port 80/443."""
        u = urllib.parse.urlsplit(url or "")
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError("Only http and https addresses can be fetched.")
        try:
            port = u.port or (443 if u.scheme == "https" else 80)
        except ValueError:
            raise ValueError("That address has a port that is not a number.") from None
        if self.ports is not None and port not in self.ports:
            raise ValueError("Agents may only fetch web pages on the usual ports (80 and 443).")
        if not self.check_host(u.hostname):
            raise ValueError("That address is on a private network; agents may only fetch public pages.")
        addresses = resolve(u.hostname)
        if not addresses or not all(self.check_ip(a) for a in addresses):
            raise ValueError("That address is on a private network; agents may only fetch public pages.")
        return u, port, addresses[0]

    def fetch_page(self, url: str, max_chars: int = 30_000) -> dict:
        """A public page as text. Every redirect is checked like the first address (R1-008), and the connection
        goes to the address that was checked (no second DNS lookup in between)."""
        import ssl
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            u, port, ip = self._checked(current)
            path = (u.path or "/") + (f"?{u.query}" if u.query else "")
            if u.scheme == "https":
                conn = _PinnedHTTPS(u.hostname, port, ip=ip, timeout=20, context=ssl.create_default_context())
            else:
                conn = _PinnedHTTP(u.hostname, port, ip=ip, timeout=20)
            try:
                conn.request("GET", path, headers={"User-Agent": "quorate-agent/2.0", "Accept": "text/html,*/*",
                                                   "Accept-Encoding": "identity"})
                resp = conn.getresponse()
                if resp.status in (301, 302, 303, 307, 308):
                    where = resp.getheader("Location") or ""
                    resp.read(64 * 1024)
                    if not where:
                        raise ValueError("The page redirects nowhere.")
                    current = urllib.parse.urljoin(current, where)
                    continue
                if resp.status >= 400:
                    raise ValueError(f"The page answered HTTP {resp.status}.")
                raw = resp.read(3 * 1024 * 1024)
                ctype = resp.getheader("Content-Type") or ""
            finally:
                conn.close()
            text = raw.decode("utf-8", "replace")
            if "html" in ctype or "<html" in text[:500].lower():
                text = html_to_text(text)
            limit = max(1000, min(int(max_chars or 30_000), 100_000))
            return {"url": current, "text": text[:limit], "more": len(text) > limit}
        raise ValueError(f"The page redirects more than {MAX_REDIRECTS} times.")


# ------------------------------------------------------------------------------------------------------ MCP server
TOOLS: dict[str, list[dict]] = {
    "files": [
        {"name": "list_folder", "description": "List a shared folder (empty path: the top folders).",
         "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}}},
        {"name": "read_file", "description": "Read a text file from the shared folders (in parts for long files).",
         "inputSchema": {"type": "object", "required": ["path"], "properties": {
             "path": {"type": "string"}, "offset": {"type": "integer"}, "max_chars": {"type": "integer"}}}},
        {"name": "search_files", "description": "Find files by name or by text inside them.",
         "inputSchema": {"type": "object", "required": ["query"], "properties": {
             "query": {"type": "string"}, "path": {"type": "string"}, "max_results": {"type": "integer"}}}},
        {"name": "file_info", "description": "Size and date of a file or folder.",
         "inputSchema": {"type": "object", "required": ["path"], "properties": {"path": {"type": "string"}}}},
    ],
    "web": [
        {"name": "web_search", "description": "Search the web (privately, through this server's SearXNG).",
         "inputSchema": {"type": "object", "required": ["query"], "properties": {
             "query": {"type": "string"}, "max_results": {"type": "integer"}}}},
        {"name": "fetch_page", "description": "Read a public web page as text.",
         "inputSchema": {"type": "object", "required": ["url"], "properties": {
             "url": {"type": "string"}, "max_chars": {"type": "integer"}}}},
    ],
}


def authorized(header: str | None, key: str | None = None) -> bool:
    """`Authorization: Bearer <key>` with the key the ai module made (QUORATE_MCP_KEY); no key set: nobody."""
    import hmac
    key = os.environ.get("QUORATE_MCP_KEY", "") if key is None else key
    if not key or not header or not header.startswith("Bearer "):
        return False
    return hmac.compare_digest(header[7:].strip().encode(), key.encode())


def make_handler(kind: str, impl: Any, key: str | None = None) -> type:
    sessions: set[str] = set()
    key = os.environ.get("QUORATE_MCP_KEY", "") if key is None else key

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = f"quorate-mcp-{kind}/2.0"

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def reply(self, status: int, data: Any = None, headers: dict | None = None) -> None:
            raw = json.dumps(data).encode() if data is not None else b""
            self.send_response(status)
            if data is not None:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            if self.path.split("?", 1)[0] == "/health":
                self.reply(200, {"ok": True})
            else:
                self.reply(405, {"error": "this server sends no event stream"})

        def do_DELETE(self) -> None:  # noqa: N802
            sessions.discard(self.headers.get("Mcp-Session-Id") or "")
            self.reply(200, {})

        def do_POST(self) -> None:  # noqa: N802
            if self.path.split("?", 1)[0] != "/mcp":
                self.reply(404, {"error": "not found"})
                return
            if not authorized(self.headers.get("Authorization"), key):  # R1-007: only the AI router's key
                try:
                    self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 4 * 1024 * 1024))
                except (ValueError, OSError):
                    pass
                self.close_connection = True
                self.reply(401, {"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": "unauthorized"}},
                           {"WWW-Authenticate": "Bearer"})
                return
            try:
                length = min(int(self.headers.get("Content-Length") or 0), 4 * 1024 * 1024)
                msg = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            except ValueError:
                self.reply(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
                return
            method, mid = msg.get("method"), msg.get("id")
            if mid is None:                                   # a notification
                self.reply(202)
                return
            headers = {}
            try:
                if method == "initialize":
                    sid = uuid.uuid4().hex
                    sessions.add(sid)
                    headers["Mcp-Session-Id"] = sid
                    result: Any = {"protocolVersion": PROTOCOL, "capabilities": {"tools": {"listChanged": False}},
                                   "serverInfo": {"name": f"quorate-{kind}", "version": "2.0"}}
                elif method == "ping":
                    result = {}
                elif method == "tools/list":
                    result = {"tools": TOOLS[kind]}
                elif method == "tools/call":
                    params = msg.get("params") or {}
                    name = params.get("name")
                    if name not in {t["name"] for t in TOOLS[kind]}:
                        raise LookupError(f"unknown tool {name}")
                    try:
                        data = getattr(impl, name)(**(params.get("arguments") or {}))
                        result = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                                  "isError": False}
                    except (ValueError, OSError, TypeError) as exc:
                        result = {"content": [{"type": "text", "text": str(exc)}], "isError": True}
                else:
                    raise LookupError(f"unknown method {method}")
                self.reply(200, {"jsonrpc": "2.0", "id": mid, "result": result}, headers)
            except LookupError as exc:
                self.reply(200, {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": str(exc)}})

    return Handler


def make_server(kind: str, listen: str | None = None, impl: Any = None, key: str | None = None) -> ThreadingHTTPServer:
    """key: the bearer key callers must send (default: $QUORATE_MCP_KEY; none set: every call is refused)."""
    if impl is None:
        if kind == "files":
            impl = Files(parse_roots(os.environ.get("QUORATE_MCP_ROOTS", "/data/files=Shared files")))
        elif kind == "web":
            impl = Web(os.environ.get("QUORATE_SEARXNG", "http://ai-searxng:8080"))
        else:
            raise SystemExit(f"unknown MCP server {kind!r} (files or web)")
    host, _, port = (listen or os.environ.get("QUORATE_MCP_LISTEN", "0.0.0.0:8090")).rpartition(":")
    server = ThreadingHTTPServer((host or "0.0.0.0", int(port)), make_handler(kind, impl, key))
    server.daemon_threads = True
    return server


def main(argv: list[str]) -> int:
    kind = argv[1] if len(argv) > 1 else "files"
    server = make_server(kind)
    print(json.dumps({"event": "start", "server": kind, "listen": server.server_address}), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
