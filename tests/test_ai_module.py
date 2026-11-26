"""The ai and ai-models setup modules in the dry run (S3): what the first setup does on each target machine and
edition, the stacks and their .env, the gateway routes, single sign-on for Open WebUI, API keys (hashes only), the
provider for CIPHER, the agents, the starter models, status, health and switching off.
python3 -m pytest tests/test_ai_module.py"""
import json

import pytest
import yaml

from ai_fixtures import CPU, GB10, HALO, RTX, drivers_in_place
from coretools import request, server

from quorate import stacks as stacklib
from quorate.engine import Engine
from quorate.modules._ai import store, work


def setup(tmp_path, hw=HALO, edition="consumer-server", ai=None, models=None, drivers=True, **kw):
    if drivers:
        drivers_in_place(tmp_path, hw)
    ctx = server(tmp_path, edition, hardware=hw, base="el" if edition.startswith("dod") else "fedora",
                 arch=hw["arch"], **kw)
    req = request(ai={"enabled": True, **(ai or {})}, **({"ai_models": models} if models is not None else {}))
    ok = Engine(ctx).apply(req)
    return ctx, ok


def env(tmp_path, stack):
    return stacklib.read_env(tmp_path / f"srv/stacks/{stack}/.env")


def installed(tmp_path):
    return {p.parent.name for p in (tmp_path / "srv/stacks").glob("ai*/compose.yaml")}


def test_halo_first_setup(tmp_path):
    ctx, ok = setup(tmp_path)
    assert ok, "\n".join(ctx.lines)
    assert installed(tmp_path) == {"ai", "ai-lemonade", "ai-search"}
    e = env(tmp_path, "ai-lemonade")
    assert e["LEMONADE_API_KEY"] and e["VIDEO_GID"] and e["RENDER_GID"]
    conf = json.loads((tmp_path / "srv/appdata/ai/lemonade/config/config.json").read_text())
    assert conf["broadcast"] is False and conf["llamacpp"]["backend"] == "vulkan" and conf["extra_models_dir"] == "/models"
    routes = {r["name"]: r for r in json.loads((tmp_path / "etc/quorate/routes.json").read_text())["routes"]}
    assert routes["ai"]["upstream"] == "http://127.0.0.1:8000" and routes["ai"]["module"] == "ai"
    assert routes["chat"]["upstream"] == "http://127.0.0.1:8001" and routes["chat"]["max_body"] == "200m"
    assert (tmp_path / "srv/stacks/ai/app/router.py").exists() and (tmp_path / "srv/stacks/ai/app/mcp.py").exists()
    assert "» AI endpoint: https://ai.quorate.home.arpa/v1 (on this server: http://127.0.0.1:8000/v1)" in ctx.lines
    jobs = store.Jobs(ctx).all()
    assert jobs[0]["kind"] == "starter" and jobs[0]["state"] == "queued"                # dry run: not started
    assert [s["name"] for s in jobs[0]["payload"]["specs"]] == ["gpt-oss-120b", "qwen3.6-35b-a3b",
                                                                "qwen3-embedding-0.6b"]
    assert set(store.agents(ctx)) == {"assistant", "researcher"}
    oidc = json.loads((tmp_path / "etc/quorate/oidc-clients.json").read_text())["clients"]["open-webui"]
    assert oidc["redirect_uris"] == ["https://chat.quorate.home.arpa/oauth/oidc/callback"]


def test_open_webui_talks_to_the_router_with_its_own_key(tmp_path):
    ctx, ok = setup(tmp_path)
    e = env(tmp_path, "ai")
    key = e["OPENWEBUI_AI_KEY"]
    keys = json.loads((tmp_path / "etc/quorate/ai/keys.json").read_text())["keys"]
    svc = next(k for k in keys if k["owner"] == "open-webui")
    assert svc["sha256"] == store.hash_key(key) and key not in json.dumps(keys)
    assert oct((tmp_path / "etc/quorate/ai/keys.json").stat().st_mode & 0o777) == "0o600"
    router_keys = json.loads((tmp_path / "srv/appdata/ai/router/config/keys.json").read_text())["keys"]
    assert {k["owner"] for k in router_keys} == {"open-webui"} and key not in json.dumps(router_keys)
    assert e["COMPOSE_PROFILES"] == "chat" and e["AI_WEB_SEARCH"] == "true" and e["AI_OFFLINE"] == "false"
    compose = yaml.safe_load((tmp_path / "srv/stacks/ai/compose.yaml").read_text())
    assert compose["services"]["open-webui"]["environment"]["OPENAI_API_BASE_URL"] == "http://ai-router:8000/v1"


def test_gb10(tmp_path):
    ctx, ok = setup(tmp_path, hw=GB10)
    assert ok, "\n".join(ctx.lines)
    assert installed(tmp_path) == {"ai", "ai-llamacpp-cuda", "ai-vllm", "ai-search"}
    assert env(tmp_path, "ai-vllm")["COMPOSE_PROFILES"] == "ngc"
    compose = yaml.safe_load((tmp_path / "srv/stacks/ai-vllm/compose.yaml").read_text())
    assert compose["services"]["ai-vllm-ngc"]["image"] == "nvcr.io/nvidia/vllm:26.11-py3"
    specs = store.Jobs(ctx).all()[0]["payload"]["specs"]
    assert specs[0]["name"] == "gpt-oss-120b" and specs[0]["format"] == "safetensors" and specs[0]["files"] == []


def test_cpu_box_is_off_by_default_and_small_when_on(tmp_path):
    ctx = server(tmp_path / "a", "consumer-server", hardware=CPU)
    assert Engine(ctx).apply(request())
    assert not installed(tmp_path / "a")                       # 16 GB, no GPU: AI only when chosen
    ctx2, ok = setup(tmp_path / "b", hw=CPU)
    assert ok and installed(tmp_path / "b") == {"ai", "ai-llamacpp", "ai-search"}
    presets = (tmp_path / "b/srv/appdata/ai/llamacpp/presets.ini").read_text()
    assert presets.startswith("; Made by Quorate Setup") and "[*]" in presets


def test_dod_server(tmp_path):
    ctx, ok = setup(tmp_path, edition="dod-server")
    assert ok, "\n".join(ctx.lines)
    assert installed(tmp_path) == {"ai", "ai-lemonade"}                       # no web search on DOD
    assert set(store.agents(ctx)) == {"assistant"}
    assert not store.Jobs(ctx).all()                                          # no starter download on DOD
    e = env(tmp_path, "ai")
    assert e["AI_OFFLINE"] == "true" and e["AI_WEB_SEARCH"] == "false"
    assert env(tmp_path, "ai")["QUORATE_BIND"] == "127.0.0.1"
    conf = json.loads((tmp_path / "srv/appdata/ai/lemonade/config/config.json").read_text())
    assert conf["offline"] is True
    assert not work.links_allowed(ctx)
    status = Engine(ctx).status()["modules"]["ai-models"]
    assert status["links_allowed"] is False


def test_dod_with_cipher_gets_the_cipher_analyst(tmp_path):
    ctx = server(tmp_path, "dod-server", hardware=HALO, base="el")

    class Cipher:
        def mcp_url(self, ctx):
            return "http://cipher-api:8000/mcp"
    ctx.provide("cipher", Cipher())
    assert Engine(ctx).apply(request(ai={"enabled": True}))
    agents = store.agents(ctx)
    assert "cipher-analyst" in agents and "CUI" in agents["cipher-analyst"]["instructions"]
    assert work.router_tools(ctx, {})["cipher"] == "http://cipher-api:8000/mcp"


def test_the_offline_installers_pack_is_imported_first(tmp_path):
    from ai_fixtures import make_pack
    make_pack(tmp_path / "var/lib/quorate/ai-pack")
    ctx, ok = setup(tmp_path, edition="dod-server")
    jobs = store.Jobs(ctx).all()
    assert ok and jobs[0]["kind"] == "pack"
    done = Engine(ctx).action("ai-models", "run_job", {"id": jobs[0]["id"]})["values"]["job"]
    assert done["state"] == "done" and set(store.models(ctx)) == {"tiny-chat", "tiny-embed"}
    presets_or_routes = json.loads((tmp_path / "srv/appdata/ai/router/config/routes.json").read_text())
    assert presets_or_routes["default"] == "tiny-chat"


def test_amd_rocm_and_vllm_choices(tmp_path):
    ctx, ok = setup(tmp_path, ai={"backend": "rocm", "vllm": "on", "web_search": False, "chat": False})
    assert ok, "\n".join(ctx.lines)
    assert installed(tmp_path) == {"ai", "ai-lemonade", "ai-vllm-rocm"}
    conf = json.loads((tmp_path / "srv/appdata/ai/lemonade/config/config.json").read_text())
    assert conf["llamacpp"]["backend"] == "rocm"
    assert env(tmp_path, "ai")["COMPOSE_PROFILES"] == ""
    routes = {r["name"] for r in json.loads((tmp_path / "etc/quorate/routes.json").read_text())["routes"]}
    assert "chat" not in routes and "ai" in routes
    assert ctx.runner.ran("docker", "compose") and any("rm" in c and "open-webui" in c for c in ctx.runner.commands)


def test_runtimes_follow_the_machine_on_the_next_apply(tmp_path):
    ctx, _ = setup(tmp_path, hw=RTX, ai={"web_search": False})
    assert installed(tmp_path) == {"ai", "ai-llamacpp-cuda"}
    # the model registered for llama.cpp CUDA moves when the hardware changes (here: the driver went away)
    store.register(ctx, {"name": "m", "format": "gguf", "kind": "chat", "files": [{"path": "gguf/m/m-Q4_K_M.gguf"}],
                         "size": 1000})
    work.sync(ctx, start=False)
    assert store.models(ctx)["m"]["runtime"] == "llamacpp-cuda"
    ctx.platform._hardware = dict(RTX, nvidia_driver=False)
    assert Engine(ctx).apply(request(ai={"enabled": True}))
    assert store.models(ctx)["m"]["runtime"] == "llamacpp"
    assert any("Stopping ai-llamacpp-cuda" in line for line in ctx.lines)


def test_api_keys(tmp_path):
    ctx, _ = setup(tmp_path)
    eng = Engine(ctx)
    r = eng.action("ai", "create_key", {"owner": "jim", "label": "laptop"})
    key = r["secret"]
    assert key.startswith("qai-") and r["values"]["base_url"] == "https://ai.quorate.home.arpa/v1"
    stored = (tmp_path / "etc/quorate/ai/keys.json").read_text()
    assert key not in stored and store.hash_key(key) in stored
    assert key not in json.dumps(eng.status())                               # never in status
    listed = eng.action("ai", "list_keys", {})["values"]["keys"]
    mine = next(k for k in listed if k["owner"] == "jim")
    assert mine["prefix"] == key[:8] and "sha256" not in mine
    router_keys = json.loads((tmp_path / "srv/appdata/ai/router/config/keys.json").read_text())["keys"]
    assert store.hash_key(key) in {k["sha256"] for k in router_keys}
    assert eng.action("ai", "revoke_key", {"id": mine["id"]})["ok"]
    router_keys = json.loads((tmp_path / "srv/appdata/ai/router/config/keys.json").read_text())["keys"]
    assert store.hash_key(key) not in {k["sha256"] for k in router_keys}
    svc = next(k for k in listed if k["kind"] == "service")
    assert not eng.action("ai", "revoke_key", {"id": svc["id"]})["ok"]       # a service's own key stays


def test_the_provider_gives_cipher_its_endpoint_and_key(tmp_path):
    ctx, _ = setup(tmp_path)
    ai = Engine(ctx).ctx.provider("ai")
    status = ai.status(ctx)
    assert status["base_url"] == "http://ai-router:8000/v1" and status["public_url"] == "https://ai.quorate.home.arpa/v1"
    key = ai.key(ctx, "cipher")
    assert key == ai.key(ctx, "cipher") and ctx.secrets.get("ai.key.cipher") == key
    router_keys = json.loads((tmp_path / "srv/appdata/ai/router/config/keys.json").read_text())["keys"]
    assert "cipher" in {k["owner"] for k in router_keys}


def test_agents_can_be_added_and_removed(tmp_path):
    ctx, _ = setup(tmp_path)
    eng = Engine(ctx)
    store.register(ctx, {"name": "m", "format": "gguf", "kind": "chat", "files": [{"path": "gguf/m/m.gguf"}],
                         "size": 1})
    r = eng.action("ai", "save_agent", {"agent": {"id": "writer", "name": "Writer", "model": "m", "tools": ["files", "bad"],
                                                  "instructions": "Write well."}})
    assert r["ok"] and store.agents(ctx)["writer"]["tools"] == ["files"]
    routes = json.loads((tmp_path / "srv/appdata/ai/router/config/routes.json").read_text())
    assert routes["agents"]["writer"]["model"] == "m"
    assert not eng.action("ai", "save_agent", {"agent": {"id": "Bad Id", "name": "x"}})["ok"]
    assert eng.action("ai", "remove_agent", {"id": "writer"})["ok"] and "writer" not in store.agents(ctx)


def test_status_and_health(tmp_path):
    ctx, _ = setup(tmp_path)
    store.register(ctx, {"name": "gpt-oss-20b", "title": "gpt-oss 20B", "format": "gguf", "kind": "chat",
                         "files": [{"path": "gguf/gpt-oss-20b/gpt-oss-20b-MXFP4.gguf"}], "size": 12109566624})
    work.sync(ctx, start=False)
    s = Engine(ctx).status()["modules"]["ai"]
    assert s["registry"][0]["fits"] and s["registry"][0]["runtime"] == "lemonade" and s["registry"][0]["served"]
    assert s["plan"]["budget_gb"] == 104.4 and s["runtimes"][0]["id"] == "lemonade"
    assert s["endpoint"]["url"] == "https://ai.quorate.home.arpa/v1" and s["model"] == "gpt-oss 20B"
    assert s["memory"]["models_gb"] > 13
    h = Engine(ctx).health()["ai"]
    assert h["public"]["models"] == ["gpt-oss-20b"] and h["public"]["endpoint"].endswith("/v1")
    assert h["ok"] is False                                   # nothing answers in the dry run


def test_schema_follows_the_hardware(tmp_path):
    def keys(hw, edition="consumer-server"):
        ctx = server(tmp_path / hw["profile"] / edition, edition, hardware=hw)
        mod = next(m for m in Engine(ctx).schema()["modules"] if m["id"] == "ai")
        return {f["key"] for f in mod["fields"]}, mod
    halo, mod = keys(HALO)
    assert {"backend", "vllm", "npu", "reserve_gb", "web_search", "starter", "chat"} <= halo
    assert mod["default_enabled"] is True and mod["group"] == "AI"
    cpu, mod = keys(CPU)
    assert "backend" not in cpu and "vllm" not in cpu and mod["default_enabled"] is False
    dod, _ = keys(HALO, "dod-server")
    assert "web_search" not in dod


def test_switching_off_stops_every_ai_stack(tmp_path):
    ctx, _ = setup(tmp_path)
    assert Engine(ctx).apply(request(ai={"enabled": False}))
    downs = [c for c in ctx.runner.commands if c.endswith(" down") and "/srv/stacks/ai" in c]
    assert len(downs) >= 3
    assert "ai" not in {r["name"] for r in json.loads((tmp_path / "etc/quorate/routes.json").read_text())["routes"]}


def test_ai_models_writes_the_usb_watcher(tmp_path):
    ctx, ok = setup(tmp_path, models={"usb": True})
    rule = (tmp_path / "etc/udev/rules.d/90-quorate-ai-usb.rules").read_text()
    assert 'ENV{ID_BUS}=="usb"' in rule and "quorate-ai-usb-scan.service" in rule
    assert "action ai-models scan_usb" in (tmp_path / "etc/systemd/system/quorate-ai-usb-scan.service").read_text()
    assert Engine(ctx).apply(request(ai_models={"usb": False}))
    assert not (tmp_path / "etc/udev/rules.d/90-quorate-ai-usb.rules").exists()


def test_the_hf_token_goes_to_the_secrets_store_only(tmp_path):
    ctx, ok = setup(tmp_path, models={"hf_token": "hf_abcdefghijkl123"})
    assert ok and ctx.secrets.get("ai.hf-token") == "hf_abcdefghijkl123"
    assert "hf_abcdefghijkl123" not in (tmp_path / "etc/quorate/setup.json").read_text()


def test_catalogue_marks_what_fits(tmp_path):
    ctx, _ = setup(tmp_path, hw=CPU)
    cat = Engine(ctx).action("ai-models", "catalogue", {})["values"]["catalogue"]
    by = {c["id"]: c for c in cat}
    assert by["qwen3.5-4b"]["fits"] and by["qwen3.5-4b"]["recommended"]
    assert not by["gpt-oss-120b-gguf"]["fits"] and by["gpt-oss-120b"]["runtime"] is None
    assert cat[0]["recommended"]


@pytest.mark.parametrize("stack", ["ai", "ai-lemonade", "ai-llamacpp", "ai-llamacpp-cuda", "ai-vllm",
                                   "ai-vllm-rocm", "ai-search"])
def test_stacks_are_pinned_and_publish_loopback_only(stack):
    from ai_fixtures import ROOT
    text = (ROOT / f"src/stacks/{stack}/compose.yaml").read_text()
    for image in stacklib.stack_images(ROOT / f"src/stacks/{stack}/compose.yaml"):
        assert ":" in image and not image.endswith(":latest"), image
    for svc in yaml.safe_load(text)["services"].values():
        for port in svc.get("ports", []):
            assert port.startswith("127.0.0.1:80"), port
    meta = json.loads((ROOT / f"src/stacks/{stack}/stack.json").read_text())
    assert meta["module"] == "ai"
