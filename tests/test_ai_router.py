"""The one AI endpoint (router.py) and the agents' MCP tools (mcp.py), with a fake model server on 127.0.0.1 (S3):
keys, model routing, streaming, embeddings, an agent's tool loop over a real MCP files server, usage, errors.
python3 -m pytest tests/test_ai_router.py"""
import hashlib
import http.client
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import ai_fixtures  # noqa: F401

from quorate.modules._ai import mcp, router

KEY = "qai-test-key-for-jim"


class Upstream:
    """An OpenAI-like model server: echoes, streams, asks for a tool once when tools are offered."""

    def __init__(self):
        self.seen = []
        up = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                up.seen.append({"path": self.path, "body": body, "auth": self.headers.get("Authorization")})
                if self.path.endswith("/embeddings"):
                    return self.json({"object": "list", "model": body["model"],
                                      "data": [{"embedding": [0.1, 0.2, 0.3], "index": 0}]})
                if body.get("stream"):
                    chunks = [f'data: {{"model":"{body["model"]}","choices":[{{"delta":{{"content":"{w}"}}}}]}}\n\n'
                              for w in ("Hel", "lo")] + ["data: [DONE]\n\n"]
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    for c in chunks:
                        raw = c.encode()
                        self.wfile.write(f"{len(raw):x}\r\n".encode() + raw + b"\r\n")
                    self.wfile.write(b"0\r\n\r\n")
                    return None
                msgs = body.get("messages") or []
                if body.get("tools") and not any(m.get("role") == "tool" for m in msgs):
                    return self.json({"model": body["model"], "choices": [{"message": {
                        "role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {
                            "name": "files__search_files", "arguments": json.dumps({"query": "budget"})}}]}}]})
                tool_text = next((m["content"] for m in msgs if m.get("role") == "tool"), "")
                system = msgs[0]["content"] if msgs and msgs[0].get("role") == "system" else ""
                return self.json({"id": "x", "model": body["model"], "choices": [{"message": {
                    "role": "assistant", "content": f"answer [{system[:20]}] tool={tool_text[:200]}"}}]})

            def json(self, data):
                raw = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def stack(tmp_path):
    up = Upstream()
    files = tmp_path / "files"
    (files / "reports").mkdir(parents=True)
    (files / "reports/q3.md").write_text("# Q3\nThe budget is 42 thousand.\n")
    tools = mcp.make_server("files", "127.0.0.1:0", mcp.Files({"Shared": files}), key="tool-key")
    threading.Thread(target=tools.serve_forever, daemon=True).start()
    tools_url = f"http://127.0.0.1:{tools.server_address[1]}/mcp"
    config, state = tmp_path / "config", tmp_path / "state"
    config.mkdir()
    (config / "routes.json").write_text(json.dumps({
        "models": {"gpt-oss-20b": {"upstream": up.url + "/api/v1", "model": "extra.gpt-oss-20b-MXFP4",
                                   "runtime": "lemonade", "kind": "chat", "api_key": "runtime-secret"},
                   "embed": {"upstream": up.url + "/v1", "model": "embed", "runtime": "llamacpp", "kind": "embedding"}},
        "agents": {"assistant": {"name": "Assistant", "model": "gpt-oss-20b", "instructions": "You are Quorate.",
                                 "tools": [{"name": "files", "url": tools_url, "key": "tool-key"}]},
                   "plain": {"name": "Plain", "model": "gpt-oss-20b", "instructions": "Be brief.", "tools": []}},
        "default": "gpt-oss-20b", "embedding": "embed"}))
    (config / "keys.json").write_text(json.dumps({"keys": [
        {"id": "k1", "owner": "jim", "label": "laptop", "kind": "person", "enabled": True,
         "sha256": hashlib.sha256(KEY.encode()).hexdigest()},
        {"id": "k2", "owner": "old", "label": "revoked", "kind": "person", "enabled": False,
         "sha256": hashlib.sha256(b"qai-old").hexdigest()}]}))
    srv = router.make_server("127.0.0.1:0", str(config), str(state))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield {"port": srv.server_address[1], "up": up, "server": srv, "state": state}
    srv.shutdown()
    tools.shutdown()
    up.server.shutdown()


def call(stack, method, path, body=None, key=KEY, raw=False):
    conn = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=20)
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    conn.request(method, path, json.dumps(body).encode() if body is not None else None, headers)
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    return resp.status, (data if raw else json.loads(data or b"{}")), dict(resp.getheaders())


def test_health_needs_no_key_but_everything_else_does(stack):
    assert call(stack, "GET", "/health", key=None)[1]["ok"] is True
    status, body, _ = call(stack, "GET", "/v1/models", key=None)
    assert status == 401 and "API key" in body["error"]["message"]
    assert call(stack, "GET", "/v1/models", key="qai-wrong")[0] == 401
    assert call(stack, "GET", "/v1/models", key="qai-old")[0] == 401          # a revoked key


def test_models_and_agents_are_listed(stack):
    _, body, _ = call(stack, "GET", "/v1/models")
    ids = {m["id"]: m for m in body["data"]}
    assert set(ids) == {"gpt-oss-20b", "embed", "assistant", "plain"}
    assert ids["assistant"]["meta"]["kind"] == "agent" and ids["assistant"]["meta"]["tools"] == ["files"]
    assert call(stack, "GET", "/v1/models/embed")[1]["meta"]["kind"] == "embedding"


def test_chat_goes_to_the_models_server_with_its_own_name_and_key(stack):
    status, body, _ = call(stack, "POST", "/v1/chat/completions",
                           {"model": "gpt-oss-20b", "messages": [{"role": "user", "content": "hi"}]})
    assert status == 200 and body["model"] == "gpt-oss-20b"                # its own name, not Lemonade's
    seen = stack["up"].seen[-1]
    assert seen["path"] == "/api/v1/chat/completions" and seen["body"]["model"] == "extra.gpt-oss-20b-MXFP4"
    assert seen["auth"] == "Bearer runtime-secret"


def test_streaming_passes_through(stack):
    status, raw, headers = call(stack, "POST", "/v1/chat/completions",
                                {"model": "gpt-oss-20b", "stream": True, "messages": [{"role": "user", "content": "x"}]},
                                raw=True)
    text = raw.decode()
    assert status == 200 and headers["Content-Type"] == "text/event-stream"
    assert '"content":"Hel"' in text and "data: [DONE]" in text and '"model":"gpt-oss-20b"' in text


def test_embeddings_default_to_the_embedding_model(stack):
    status, body, _ = call(stack, "POST", "/v1/embeddings", {"input": "Quorate"})
    assert status == 200 and stack["up"].seen[-1]["body"]["model"] == "embed"


def test_unknown_model_lists_what_there_is(stack):
    status, body, _ = call(stack, "POST", "/v1/chat/completions", {"model": "gpt-5", "messages": []})
    assert status == 404 and "gpt-oss-20b" in body["error"]["message"]


def test_an_agent_gets_its_instructions(stack):
    _, body, _ = call(stack, "POST", "/v1/chat/completions",
                      {"model": "plain", "messages": [{"role": "user", "content": "hi"}]})
    assert "[Be brief.]" in body["choices"][0]["message"]["content"]


def test_an_agent_uses_its_mcp_tools(stack):
    status, body, _ = call(stack, "POST", "/v1/chat/completions",
                           {"model": "assistant", "messages": [{"role": "user", "content": "What is the budget?"}]})
    text = body["choices"][0]["message"]["content"]
    assert status == 200 and body["model"] == "assistant"
    assert "You are Quorate." in text and "Shared/reports/q3.md" in text and "42 thousand" in text
    first = stack["up"].seen[-2]["body"]
    assert [t["function"]["name"] for t in first["tools"]] == ["files__list_folder", "files__read_file",
                                                               "files__search_files", "files__file_info"]


def test_an_agent_answer_can_be_streamed(stack):
    status, raw, _ = call(stack, "POST", "/v1/chat/completions",
                          {"model": "assistant", "stream": True, "messages": [{"role": "user", "content": "budget?"}]},
                          raw=True)
    assert status == 200 and "42 thousand" in raw.decode() and raw.decode().rstrip().endswith("data: [DONE]")


def test_a_model_server_that_is_down_is_a_503(stack, tmp_path):
    cfg = json.loads((tmp_path / "config/routes.json").read_text())
    cfg["models"]["gpt-oss-20b"]["upstream"] = "http://127.0.0.1:1/v1"
    (tmp_path / "config/routes.json").write_text(json.dumps(cfg))
    stack["server"].RequestHandlerClass.config.reload(force=True)
    status, body, _ = call(stack, "POST", "/v1/chat/completions", {"model": "gpt-oss-20b", "messages": []})
    assert status == 503 and "not answering" in body["error"]["message"]


def test_usage_per_key_is_kept(stack):
    call(stack, "POST", "/v1/embeddings", {"input": "a"})
    usage = stack["server"].RequestHandlerClass.usage
    usage.flush()
    data = json.loads((stack["state"] / "usage.json").read_text())
    assert data["k1"]["requests"] >= 1 and data["k1"]["last_model"] == "embed"


def test_a_request_that_is_too_big_is_refused(stack, monkeypatch):
    monkeypatch.setattr(router, "MAX_BODY", 10)
    status, _, _ = call(stack, "POST", "/v1/chat/completions", {"model": "gpt-oss-20b", "messages": ["x" * 100]})
    assert status == 413


# ------------------------------------------------------------------------------------------------- MCP tools
def test_files_stay_inside_their_folders(tmp_path):
    root = tmp_path / "shared"
    (root / "a").mkdir(parents=True)
    (root / "a/notes.txt").write_text("hello world\n")
    (tmp_path / "secret.txt").write_text("no")
    (root / "escape").symlink_to(tmp_path)
    f = mcp.Files({"Shared": root})
    assert f.list_folder("") == {"folders": [{"name": "Shared", "type": "folder"}]}
    assert [i["name"] for i in f.list_folder("Shared")["items"]] == ["Shared/a", "Shared/escape"]
    assert f.read_file("Shared/a/notes.txt")["text"] == "hello world\n"
    for bad in ("Shared/../secret.txt", "Shared/escape/secret.txt", "/etc/passwd", "Other/x"):
        with pytest.raises(ValueError):
            f.read_file(bad)
    assert f.search_files("world")["results"] == [{"path": "Shared/a/notes.txt", "line": 1, "text": "hello world"}]


def test_fetch_page_refuses_private_addresses():
    w = mcp.Web("http://searx:8080")
    for url in ("http://127.0.0.1/", "http://10.0.0.1/admin", "file:///etc/passwd", "http://localhost:9090/"):
        with pytest.raises(ValueError):
            w.fetch_page(url)
    assert mcp.public_address("127.0.0.1") is False


def test_mcp_protocol_over_http(tmp_path):
    (tmp_path / "x.md").write_text("budget 42")
    srv = mcp.make_server("files", "127.0.0.1:0", mcp.Files({"K": tmp_path}), key="k-123")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with pytest.raises(RuntimeError, match="401"):                          # R1-007: no key, no files
        router.Mcp("files", f"http://127.0.0.1:{srv.server_address[1]}/mcp").tools()
    with pytest.raises(RuntimeError, match="401"):
        router.Mcp("files", f"http://127.0.0.1:{srv.server_address[1]}/mcp", key="wrong").tools()
    client = router.Mcp("files", f"http://127.0.0.1:{srv.server_address[1]}/mcp", key="k-123")
    tools = client.tools()
    assert client.session and {t["name"] for t in tools} == {"list_folder", "read_file", "search_files", "file_info"}
    assert "budget 42" in client.call("read_file", {"path": "K/x.md"})
    assert client.call("read_file", {"path": "K/../../etc/passwd"}).startswith("ERROR: ")
    srv.shutdown()
