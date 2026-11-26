"""R1-007 and R1-017 fixed: the agents' file tool is on an internal network only the AI router joins and answers only
the router's key (the web tool too); "Folder the agents may read" is normalised and refuses app data, the stacks,
the top folders, ',' '=' '..', and on DOD the file server's folders. python3 -m pytest tests/review/test_r1_agent_files.py"""
import json
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_ai_module import env, setup  # noqa: E402

from quorate.engine import Engine  # noqa: E402
from quorate.errors import SetupError  # noqa: E402


def test_the_file_tool_is_internal_and_keyed(tmp_path):
    ctx, ok = setup(tmp_path)
    assert ok, "\n".join(ctx.lines)
    compose = yaml.safe_load((tmp_path / "srv/stacks/ai/compose.yaml").read_text())
    svc = compose["services"]
    assert svc["ai-mcp-files"]["networks"] == ["tools"], "not on the shared network every stack joins"
    assert "tools" in svc["ai-router"]["networks"] and "default" in svc["ai-router"]["networks"]
    assert compose["networks"]["tools"]["internal"] is True
    assert "ports" not in svc["ai-mcp-files"]
    key = ctx.secrets.get("ai.mcp-key")
    assert key and env(tmp_path, "ai")["AI_MCP_KEY"] == key and env(tmp_path, "ai-search")["AI_MCP_KEY"] == key
    assert svc["ai-mcp-files"]["environment"]["QUORATE_MCP_KEY"] == "${AI_MCP_KEY:-}"
    search = yaml.safe_load((tmp_path / "srv/stacks/ai-search/compose.yaml").read_text())
    assert search["services"]["ai-mcp-web"]["environment"]["QUORATE_MCP_KEY"] == "${AI_MCP_KEY:-}"
    from quorate.modules._ai import store
    routes = store.router_config({"m": {"name": "m", "runtime": "lemonade", "state": "ready", "kind": "chat",
                                        "served_as": "m", "format": "gguf"}},
                                 {"a": {"id": "a", "name": "A", "model": "m", "tools": ["files", "web"]}},
                                 {"runtimes": [{"id": "lemonade"}]}, upstreams={"lemonade": "http://x/v1"},
                                 tools={"files": "http://ai-mcp-files:8090/mcp", "web": "http://ai-mcp-web:8091/mcp"},
                                 default="m", embedding=None, tool_keys={"files": key, "web": key})
    tools = routes["agents"]["a"]["tools"]
    assert [t["name"] for t in tools] == ["files", "web"] and all(t["key"] == key for t in tools)
    assert key not in json.dumps(Engine(ctx).status(), default=str)


def test_the_mcp_server_refuses_calls_without_the_key():
    from quorate.modules._ai import mcp
    assert not mcp.authorized(None, "k") and not mcp.authorized("Bearer x", "k") and mcp.authorized("Bearer k", "k")
    assert not mcp.authorized("Bearer ", ""), "no key configured: nobody"


@pytest.mark.parametrize("folder,ok", [
    ("/srv/media/docs", True), ("/home/jim/Documents/", True), ("/srv/files/groups/family", True),
    ("/srv", False), ("/home", False), ("/srv/../etc", False), ("/srv/a,b", False), ("/srv/a=b", False),
    ("/srv/appdata", False), ("/srv/appdata/keycloak", False), ("/srv/stacks/ai", False), ("/etc", False),
])
def test_the_folder_the_agents_may_read(tmp_path, folder, ok):
    ctx, _ = setup(tmp_path)
    module = Engine(ctx).by_id["ai"]
    if ok:
        assert module.shared_folder(ctx, folder) == folder.rstrip("/")
    else:
        with pytest.raises(SetupError):
            module.shared_folder(ctx, folder)


def test_a_link_to_app_data_is_followed_and_refused(tmp_path):
    ctx, _ = setup(tmp_path)
    (tmp_path / "srv/appdata").mkdir(parents=True, exist_ok=True)
    (tmp_path / "srv/media").mkdir(parents=True, exist_ok=True)
    (tmp_path / "srv/media/sneaky").symlink_to(tmp_path / "srv/appdata")
    with pytest.raises(SetupError, match="appdata"):
        Engine(ctx).by_id["ai"].shared_folder(ctx, "/srv/media/sneaky")


def test_dod_keeps_the_file_servers_folders_from_the_agents(tmp_path):
    ctx, _ = setup(tmp_path, edition="dod-server")
    module = Engine(ctx).by_id["ai"]
    for folder in ("/srv/files", "/srv/files/groups/cui-users"):
        with pytest.raises(SetupError, match="CUI"):
            module.shared_folder(ctx, folder)
    assert module.shared_folder(ctx, "/srv/ai/shared") == "/srv/ai/shared"
    form = next(m for m in Engine(ctx).schema()["modules"] if m["id"] == "ai")
    help_ = next(f for f in form["fields"] if f["key"] == "shared_folder")["help"]
    assert "Everyone who can chat can read it" in help_
