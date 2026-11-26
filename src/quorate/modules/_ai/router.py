#!/usr/bin/env python3
"""Quorate's AI endpoint: one OpenAI-compatible API in front of every model server on this machine.

Runs in the container "ai-router" (stack "ai"; Red Hat's UBI 10 Python image, so its OpenSSL is the FIPS-capable
one the host's FIPS mode switches on) as `python3 /app/router.py`. Standard library only. The ai module writes its
two files and the router reads them again whenever they change:

  /config/routes.json  {"models": {id: {"upstream": "http://ai-lemonade:13305/api/v1", "model": "<name there>",
                                         "runtime", "kind", "title", "ctx", "api_key"?}},
                        "agents": {id: {"name", "model", "instructions", "description", "tools": [{"name", "url"}]}},
                        "default": <model id>, "embedding": <model id>}
  /config/keys.json    {"keys": [{"id", "owner", "label", "kind", "sha256", "enabled"}]}   (hashes, never keys)

  GET  /health                     no key needed: {"ok", "models"}
  GET  /v1/models[/<id>]           the models and agents a key may use
  POST /v1/<anything>              chat/completions, completions, embeddings, responses, rerank ...: the "model" in
                                   the body picks the model server (or the agent); streamed answers pass through

Every request needs `Authorization: Bearer <key>` (a person's key from the Control Center, or a service key: Open
WebUI, CIPHER). One JSON line per request goes to stdout (Docker -> journald): who, which model, status, time;
never the prompts. An agent is a model with instructions and tools: the router adds its instructions and, when it
has tools (MCP servers over Streamable HTTP), runs the tool calls itself before it answers.
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

CONFIG_DIR = os.environ.get("QUORATE_AI_CONFIG", "/config")
STATE_DIR = os.environ.get("QUORATE_AI_STATE", "/state")
LISTEN = os.environ.get("QUORATE_AI_LISTEN", "0.0.0.0:8000")
MAX_BODY = int(os.environ.get("QUORATE_AI_MAX_BODY", str(64 * 1024 * 1024)))
UPSTREAM_TIMEOUT = float(os.environ.get("QUORATE_AI_TIMEOUT", "900"))
MAX_TOOL_STEPS = 8
MCP_PROTOCOL = "2025-06-18"
VERSION = "2.0"


def now() -> float:
    return time.time()


def log(**fields: Any) -> None:
    fields.setdefault("t", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    try:
        sys.stdout.write(json.dumps(fields, separators=(",", ":"), default=str) + "\n")
        sys.stdout.flush()
    except (OSError, ValueError):
        pass


# ------------------------------------------------------------------------------------------------------ config
class Config:
    """routes.json and keys.json, read again when they change (checked at most every two seconds)."""

    def __init__(self, directory: str) -> None:
        self.directory = directory
        self.routes: dict = {"models": {}, "agents": {}}
        self.keys: dict[str, dict] = {}
        self._stamp: tuple = ()
        self._checked = 0.0
        self._lock = threading.Lock()
        self.reload(force=True)

    def _mtimes(self) -> tuple:
        out = []
        for name in ("routes.json", "keys.json"):
            try:
                st = os.stat(os.path.join(self.directory, name))
                out.append((st.st_mtime_ns, st.st_size))
            except OSError:
                out.append(None)
        return tuple(out)

    def reload(self, force: bool = False) -> None:
        with self._lock:
            if not force and now() - self._checked < 2:
                return
            self._checked = now()
            stamp = self._mtimes()
            if not force and stamp == self._stamp:
                return
            self._stamp = stamp
            routes = _read_json(os.path.join(self.directory, "routes.json"), {})
            keys = _read_json(os.path.join(self.directory, "keys.json"), {})
            self.routes = {"models": dict(routes.get("models") or {}), "agents": dict(routes.get("agents") or {}),
                           "default": routes.get("default"), "embedding": routes.get("embedding")}
            self.keys = {k["sha256"]: k for k in keys.get("keys") or []
                         if isinstance(k, dict) and k.get("sha256") and k.get("enabled", True)}

    def key_for(self, presented: str) -> dict | None:
        if not presented:
            return None
        digest = hashlib.sha256(presented.encode("utf-8")).hexdigest()
        for stored, record in self.keys.items():
            if hmac.compare_digest(stored, digest):
                return record
        return None


def _read_json(path: str, default: Any) -> Any:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else default
    except (OSError, ValueError):
        return default


class Usage:
    """Requests per key and when each key was last used, kept in /state/usage.json (every 30 seconds)."""

    def __init__(self, directory: str) -> None:
        self.path = os.path.join(directory, "usage.json")
        self.data: dict = _read_json(self.path, {})
        self.dirty = False
        self.lock = threading.Lock()

    def hit(self, key_id: str, model: str) -> None:
        with self.lock:
            rec = self.data.setdefault(key_id, {"requests": 0})
            rec["requests"] = int(rec.get("requests", 0)) + 1
            rec["last_used"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            rec["last_model"] = model
            self.dirty = True

    def flush(self) -> None:
        with self.lock:
            if not self.dirty:
                return
            data = json.dumps(self.data, sort_keys=True)
            self.dirty = False
        try:
            tmp = self.path + ".new"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(data)
            os.replace(tmp, self.path)
        except OSError:
            pass


# ------------------------------------------------------------------------------------------------------ upstreams
WORKERS_TLS = os.path.join(CONFIG_DIR, "workers")       # ca.crt, router.crt, router.key (the ai module copies them)


class _WorkerConnection(http.client.HTTPSConnection):
    """An AI worker device (S7's ai-devices): connect to its LAN address, check its certificate against the workers'
    CA under its name (w<id>.workers.<domain>, also the SNI), and show the router's own client certificate."""

    def __init__(self, address: str, port: int, server_name: str, context: Any, timeout: float) -> None:
        super().__init__(server_name, port, timeout=timeout, context=context)
        self._address = address
        self._tls = context

    def connect(self) -> None:
        import socket
        sock = socket.create_connection((self._address, self.port), self.timeout)
        self.sock = self._tls.wrap_socket(sock, server_hostname=self.host)


def worker_tls(directory: str | None = None) -> Any:
    import ssl
    directory = directory or WORKERS_TLS
    tls = ssl.create_default_context(cafile=os.path.join(directory, "ca.crt"))
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(os.path.join(directory, "router.crt"), os.path.join(directory, "router.key"))
    return tls


def _conn(url: str, timeout: float, route: dict | None = None) -> tuple[http.client.HTTPConnection, str]:
    u = urllib.parse.urlsplit(url)
    port = u.port or (443 if u.scheme == "https" else 80)
    if route and route.get("tls") == "workers" and u.scheme == "https" and route.get("connect"):
        return _WorkerConnection(str(route["connect"]), port, u.hostname or "", worker_tls(), timeout), (u.path or "")
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    return cls(u.hostname, port, timeout=timeout), (u.path or "")


def post_json(url: str, body: dict, headers: dict | None = None, timeout: float = UPSTREAM_TIMEOUT,
              route: dict | None = None) -> tuple[int, dict]:
    conn, path = _conn(url, timeout, route)
    try:
        conn.request("POST", path, json.dumps(body).encode(), {"Content-Type": "application/json", **(headers or {})})
        resp = conn.getresponse()
        data = resp.read()
        try:
            return resp.status, json.loads(data.decode("utf-8") or "{}")
        except ValueError:
            return resp.status, {"error": {"message": data.decode("utf-8", "replace")[:300]}}
    finally:
        conn.close()


class Mcp:
    """A small MCP client (Streamable HTTP transport): initialize, tools/list, tools/call."""

    def __init__(self, name: str, url: str, timeout: float = 120, key: str | None = None) -> None:
        self.name, self.url, self.timeout, self.key = name, url, timeout, key
        self.session: str | None = None
        self._id = 0
        self._tools: list[dict] | None = None
        self._tools_at = 0.0

    def _rpc(self, method: str, params: dict | None = None, notify: bool = False) -> Any:
        conn, path = _conn(self.url, self.timeout)
        body: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notify:
            self._id += 1
            body["id"] = self._id
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": MCP_PROTOCOL}
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        try:
            conn.request("POST", path, json.dumps(body).encode(), headers)
            resp = conn.getresponse()
            sid = resp.getheader("Mcp-Session-Id")
            if sid:
                self.session = sid
            raw = resp.read().decode("utf-8", "replace")
            if notify:
                return None
            if resp.status >= 400:
                raise RuntimeError(f"{self.name}: HTTP {resp.status}")
            ctype = resp.getheader("Content-Type") or ""
            msg = None
            if "text/event-stream" in ctype:
                for line in raw.splitlines():
                    if line.startswith("data:"):
                        try:
                            cand = json.loads(line[5:].strip())
                        except ValueError:
                            continue
                        if isinstance(cand, dict) and cand.get("id") == body.get("id"):
                            msg = cand
            else:
                msg = json.loads(raw or "{}")
            if not isinstance(msg, dict):
                raise RuntimeError(f"{self.name}: no answer")
            if msg.get("error"):
                raise RuntimeError(f"{self.name}: {msg['error'].get('message', 'error')}")
            return msg.get("result")
        finally:
            conn.close()

    def ensure(self) -> None:
        if self.session is None:
            self._rpc("initialize", {"protocolVersion": MCP_PROTOCOL, "capabilities": {},
                                     "clientInfo": {"name": "quorate-ai-router", "version": VERSION}})
            self._rpc("notifications/initialized", notify=True)

    def tools(self) -> list[dict]:
        if self._tools is not None and now() - self._tools_at < 60:
            return self._tools
        self.ensure()
        result = self._rpc("tools/list", {}) or {}
        self._tools = list(result.get("tools") or [])
        self._tools_at = now()
        return self._tools

    def call(self, tool: str, arguments: dict) -> str:
        self.ensure()
        try:
            result = self._rpc("tools/call", {"name": tool, "arguments": arguments}) or {}
        except RuntimeError:
            self.session = None                      # the server may have restarted: one new session
            self.ensure()
            result = self._rpc("tools/call", {"name": tool, "arguments": arguments}) or {}
        parts = []
        for item in result.get("content") or []:
            if item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            else:
                parts.append(json.dumps(item)[:2000])
        text = "\n".join(parts) or json.dumps(result.get("structuredContent") or {})
        return ("ERROR: " if result.get("isError") else "") + text[:60000]


_MCP: dict[str, Mcp] = {}
_MCP_LOCK = threading.Lock()


def mcp_client(name: str, url: str, key: str | None = None) -> Mcp:
    with _MCP_LOCK:
        client = _MCP.get(url)
        if client is None:
            client = _MCP[url] = Mcp(name, url, key=key)
        client.key = key
        return client


# ------------------------------------------------------------------------------------------------------ agents
def agent_messages(agent: dict, messages: list) -> list:
    system = (agent.get("instructions") or "").strip()
    if not system:
        return list(messages)
    msgs = list(messages)
    if msgs and isinstance(msgs[0], dict) and msgs[0].get("role") == "system":
        first = dict(msgs[0])
        first["content"] = f"{system}\n\n{first.get('content') or ''}".strip()
        return [first] + msgs[1:]
    return [{"role": "system", "content": system}] + msgs


def tool_specs(agent: dict) -> tuple[list[dict], dict]:
    """OpenAI tool definitions for an agent's MCP tools, and {function name: (client, tool)}."""
    specs, table = [], {}
    for server in agent.get("tools") or []:
        if not isinstance(server, dict) or not server.get("url"):
            continue
        client = mcp_client(server.get("name", "tools"), server["url"], server.get("key"))
        try:
            tools = client.tools()
        except Exception as exc:  # noqa: BLE001 - a tool server that is down leaves the agent without it
            log(event="mcp_unavailable", server=server.get("name"), error=str(exc)[:200])
            continue
        for tool in tools:
            fname = f"{server.get('name', 'tools')}__{tool.get('name')}"[:64]
            specs.append({"type": "function", "function": {
                "name": fname, "description": (tool.get("description") or "")[:1024],
                "parameters": tool.get("inputSchema") or {"type": "object", "properties": {}}}})
            table[fname] = (client, tool.get("name"))
    return specs, table


def run_agent(route: dict, agent: dict, body: dict, auth: dict) -> tuple[int, dict]:
    """The tool loop: ask the model, run the tools it asks for, ask again (at most MAX_TOOL_STEPS times)."""
    specs, table = tool_specs(agent)
    req = {k: v for k, v in body.items() if k not in ("stream", "stream_options")}
    req["model"] = route["model"]
    req["messages"] = agent_messages(agent, body.get("messages") or [])
    if specs:
        req["tools"] = specs
        req.setdefault("tool_choice", "auto")
    url = route["upstream"].rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {route['api_key']}"} if route.get("api_key") else {}
    answer: dict = {}
    for step in range(MAX_TOOL_STEPS + 1):
        status, answer = post_json(url, req, headers, route=route)
        if status >= 400:
            return status, answer
        choice = (answer.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        calls = msg.get("tool_calls") or []
        if not calls or step == MAX_TOOL_STEPS:
            break
        req["messages"] = req["messages"] + [{"role": "assistant", "content": msg.get("content") or "",
                                              "tool_calls": calls}]
        for call in calls:
            fn = (call.get("function") or {})
            name = fn.get("name", "")
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {}
            client_tool = table.get(name)
            if client_tool is None:
                result = f"ERROR: there is no tool called {name}"
            else:
                try:
                    result = client_tool[0].call(client_tool[1], args if isinstance(args, dict) else {})
                except Exception as exc:  # noqa: BLE001
                    result = f"ERROR: {exc}"
            log(event="tool", agent=agent.get("id"), tool=name, key=auth.get("id"), ok=not result.startswith("ERROR"))
            req["messages"].append({"role": "tool", "tool_call_id": call.get("id", ""), "content": result})
    return 200, answer


# ------------------------------------------------------------------------------------------------------ server
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "quorate-ai-router/" + VERSION
    config: Config
    usage: Usage

    def log_message(self, fmt: str, *args: Any) -> None:  # the JSON lines replace the access log
        pass

    # -------------------------------------------------------------------------------------------- helpers
    def send_json(self, status: int, data: Any, extra: dict | None = None) -> None:
        raw = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def error(self, status: int, message: str, kind: str = "invalid_request_error") -> None:
        self.send_json(status, {"error": {"message": message, "type": kind, "code": status}})

    def authorize(self) -> dict | None:
        self.config.reload()
        header = self.headers.get("Authorization") or ""
        token = header[7:].strip() if header.lower().startswith("bearer ") else (self.headers.get("x-api-key") or "")
        key = self.config.key_for(token.strip())
        if key is None:
            self.error(401, "A valid API key is needed (Authorization: Bearer <key>). Make one on the Control "
                            "Center's AI page.", "authentication_error")
        return key

    def who(self, key: dict) -> str:
        """The key's owner: who the request is from, as far as the router knows."""
        return str(key.get("owner"))

    def reported_user(self, key: dict) -> str | None:
        """The person Open WebUI says it asks for (R1-015): only from Open WebUI's own service key; anyone else could
        put any name in these headers. Logged as reported_user, beside the key's owner."""
        if key.get("kind") != "service" or key.get("owner") != "open-webui":
            return None
        user = self.headers.get("X-OpenWebUI-User-Email") or self.headers.get("X-OpenWebUI-User-Name")
        return str(user)[:200] if user else None

    def model_list(self) -> list[dict]:
        out = []
        for mid, m in sorted(self.config.routes["models"].items()):
            out.append({"id": mid, "object": "model", "created": 0, "owned_by": "quorate",
                        "meta": {"kind": m.get("kind", "chat"), "runtime": m.get("runtime"), "title": m.get("title"),
                                 "context_length": m.get("ctx")}})
        for aid, a in sorted(self.config.routes["agents"].items()):
            out.append({"id": aid, "object": "model", "created": 0, "owned_by": "quorate-agent",
                        "meta": {"kind": "agent", "title": a.get("name"), "description": a.get("description"),
                                 "base_model": a.get("model"),
                                 "tools": [t.get("name") for t in a.get("tools") or [] if isinstance(t, dict)]}})
        return out

    # -------------------------------------------------------------------------------------------- GET
    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0].rstrip("/")
        if path in ("/health", "/v1/health"):
            self.config.reload()
            self.send_json(200, {"ok": True, "models": len(self.config.routes["models"]),
                                 "agents": len(self.config.routes["agents"]), "version": VERSION})
            return
        if path == "/v1/models" or path.startswith("/v1/models/"):
            key = self.authorize()
            if key is None:
                return
            models = self.model_list()
            if path == "/v1/models":
                self.send_json(200, {"object": "list", "data": models})
                return
            wanted = urllib.parse.unquote(path[len("/v1/models/"):])
            found = next((m for m in models if m["id"] == wanted), None)
            if found:
                self.send_json(200, found)
            else:
                self.error(404, f"There is no model called {wanted!r} here.", "not_found_error")
            return
        self.error(404, "Not found. The OpenAI-compatible API is under /v1.", "not_found_error")

    # -------------------------------------------------------------------------------------------- POST
    def do_POST(self) -> None:  # noqa: N802
        started = now()
        path = self.path.split("?", 1)[0]
        if not path.startswith("/v1/"):
            self.error(404, "Not found. The OpenAI-compatible API is under /v1.", "not_found_error")
            return
        key = self.authorize()
        if key is None:
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self.error(413, "The request is too large.")
            return
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            self.error(400, "The request body is not JSON.")
            return
        if not isinstance(body, dict):
            self.error(400, "The request body must be a JSON object.")
            return
        routes = self.config.routes
        sub = path[len("/v1"):]
        model_id = body.get("model") or (routes.get("embedding") if sub == "/embeddings" else routes.get("default"))
        agent = routes["agents"].get(model_id) if model_id else None
        route = routes["models"].get(agent["model"] if agent else model_id) if model_id else None
        if route is None:
            names = ", ".join(sorted(list(routes["models"]) + list(routes["agents"]))) or "none yet"
            self.error(404, f"There is no model called {model_id!r} on this server (it has: {names}).",
                       "not_found_error")
            return
        self.usage.hit(key.get("id", "?"), model_id)
        status = 0
        try:
            if agent and sub == "/chat/completions":
                if agent.get("tools") and not body.get("tools"):
                    status = self.agent_reply(route, dict(agent, id=model_id), body, key, model_id)
                else:
                    body = dict(body, messages=agent_messages(agent, body.get("messages") or []))
                    status = self.forward(route, sub, body, model_id)
            else:
                status = self.forward(route, sub, body, model_id)
        except (OSError, http.client.HTTPException) as exc:
            status = 503
            try:
                self.error(503, f"The model server for {model_id} is not answering ({exc}). It may still be "
                                "starting or loading the model; try again in a minute.", "unavailable")
            except OSError:
                pass
        extra = {"reported_user": self.reported_user(key)} if self.reported_user(key) else {}
        log(event="request", key=key.get("id"), who=self.who(key), kind=key.get("kind"), path=sub, model=model_id,
            runtime=route.get("runtime"), status=status, ms=int((now() - started) * 1000), **extra)

    def forward(self, route: dict, sub: str, body: dict, model_id: str) -> int:
        upstream = route["upstream"].rstrip("/") + sub
        body = dict(body, model=route.get("model") or model_id)
        stream = bool(body.get("stream"))
        conn, path = _conn(upstream, UPSTREAM_TIMEOUT, route)
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream" if stream else "application/json"}
        if route.get("api_key"):
            headers["Authorization"] = f"Bearer {route['api_key']}"
        try:
            conn.request("POST", path, json.dumps(body).encode(), headers)
            resp = conn.getresponse()
            ctype = resp.getheader("Content-Type") or "application/json"
            theirs = (route.get("model") or model_id).encode()
            ours = model_id.encode()
            if stream and "text/event-stream" in ctype:
                self.send_response(resp.status)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Transfer-Encoding", "chunked")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()
                while True:
                    chunk = resp.read1(65536) if hasattr(resp, "read1") else resp.read(4096)
                    if not chunk:
                        break
                    if theirs != ours:
                        chunk = chunk.replace(b'"model":"' + theirs + b'"', b'"model":"' + ours + b'"')
                        chunk = chunk.replace(b'"model": "' + theirs + b'"', b'"model": "' + ours + b'"')
                    self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
                return resp.status
            data = resp.read()
            if theirs != ours and "json" in ctype:
                data = data.replace(b'"model":"' + theirs + b'"', b'"model":"' + ours + b'"')
                data = data.replace(b'"model": "' + theirs + b'"', b'"model": "' + ours + b'"')
            self.send_response(resp.status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return resp.status
        finally:
            conn.close()

    def agent_reply(self, route: dict, agent: dict, body: dict, key: dict, model_id: str) -> int:
        status, answer = run_agent(route, agent, body, key)
        if status >= 400:
            self.send_json(status, answer)
            return status
        answer["model"] = model_id
        if not body.get("stream"):
            self.send_json(200, answer)
            return 200
        msg = ((answer.get("choices") or [{}])[0].get("message") or {})
        created = int(now())
        rid = answer.get("id") or f"chatcmpl-{created}"
        events = [{"id": rid, "object": "chat.completion.chunk", "created": created, "model": model_id,
                   "choices": [{"index": 0, "delta": {"role": "assistant", "content": msg.get("content") or ""},
                                "finish_reason": None}]},
                  {"id": rid, "object": "chat.completion.chunk", "created": created, "model": model_id,
                   "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}]
        payload = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
        raw = payload.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
        return 200


def make_server(listen: str = LISTEN, config_dir: str = CONFIG_DIR, state_dir: str = STATE_DIR) -> ThreadingHTTPServer:
    host, _, port = listen.rpartition(":")
    config = Config(config_dir)
    os.makedirs(state_dir, exist_ok=True)
    usage = Usage(state_dir)
    handler = type("QuorateHandler", (Handler,), {"config": config, "usage": usage})
    server = ThreadingHTTPServer((host or "0.0.0.0", int(port)), handler)
    server.daemon_threads = True
    server.usage = usage  # type: ignore[attr-defined]

    def flusher() -> None:
        while True:
            time.sleep(30)
            usage.flush()

    threading.Thread(target=flusher, daemon=True).start()
    return server


def main() -> int:
    server = make_server()
    log(event="start", listen=LISTEN, version=VERSION, models=len(server.RequestHandlerClass.config.routes["models"]))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.RequestHandlerClass.usage.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
