"""AI on this machine (blueprint 1.3; owner S3): the model servers chosen for the hardware, one OpenAI-compatible
endpoint in front of them (https://ai.<domain>/v1, 127.0.0.1:8000, http://ai-router:8000/v1 for containers), per-
person API keys, Open WebUI for chat and the agents, and the starter models of the first setup.

docs/decisions/ai.md has the runtime matrix and the sources; the helpers are in quorate/modules/_ai/. The models
themselves (USB AI packs, Hugging Face links, the catalogue) are the ai-models module's.

Providers: "ai" (AiProvider below) for CIPHER (S5) and anything else that wants the endpoint:

    ai = ctx.provider("ai")
    ai.status(ctx)   {"base_url": "http://ai-router:8000/v1", "host_url": "http://127.0.0.1:8000/v1",
                      "public_url": "https://ai.<domain>/v1", "models": [...], "default", "embedding", "agents"}
    ai.key(ctx, "cipher")     the service's API key (made once, kept in the secrets store)
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any

from quorate.module import Module, SetupError
from quorate.modules._ai import catalogue, runtimes, store, work
from quorate.modules._ai.work import friendly
from quorate.schema import field, info, option, warning

ROUTER_LOCAL = f"http://127.0.0.1:{runtimes.ROUTER_PORT}"
CHAT_ADMIN = "ai.chat-admin"          # Open WebUI's administrator password (R1-011)
ROUTER_INTERNAL = f"http://ai-router:{runtimes.ROUTER_PORT}/v1"
RUNTIME_STACKS = runtimes.STACKS


def gb(n: Any) -> float:
    return round((float(n or 0)) / 1000 ** 3, 1)


class AiProvider:
    """What the AI module offers the other modules while it is on (ctx.provider("ai"))."""

    base_url = ROUTER_INTERNAL
    host_url = f"{ROUTER_LOCAL}/v1"

    def status(self, ctx: Any) -> dict:
        routes = ctx.read_json(f"{store.ROUTER_DIR}/config/routes.json", {}) or {}
        return {"base_url": self.base_url, "host_url": self.host_url, "public_url": f"https://{ctx.fqdn('ai')}/v1",
                "models": sorted(routes.get("models") or {}), "agents": sorted(routes.get("agents") or {}),
                "default": routes.get("default"), "embedding": routes.get("embedding")}

    def models(self, ctx: Any) -> list[str]:
        return self.status(ctx)["models"]

    def endpoint(self, ctx: Any) -> dict:
        """For CIPHER (S5's cipher module): CIPHER drives Lemonade Server's own API (/v1/load, /v1/health, its
        speech models), so on a machine whose models run on Quorate's Lemonade it gets that server, on the shared
        Docker network "quorate" (http://ai-lemonade:13305) with Lemonade's key (a secret's name, never the key);
        elsewhere only the OpenAI-compatible endpoint (and its own service key, ai.key.cipher).

        {"engine": "lemonade" | "openai", "url", "lemonade_url" | None, "api_key_secret", "network": "quorate"}"""
        plan = work.current_plan(ctx)
        lemonade = any(r["id"] == "lemonade" for r in plan["runtimes"])
        if lemonade:
            meta = runtimes.RUNTIMES["lemonade"]
            return {"engine": "lemonade", "url": f"http://{meta['container']}:{meta['port']}",
                    "lemonade_url": f"http://{meta['container']}:{meta['port']}",
                    "api_key_secret": f"stacks.{meta['stack']}.lemonade_api_key", "network": "quorate",
                    "openai_url": self.base_url}
        return {"engine": "openai", "url": self.base_url, "lemonade_url": None, "api_key_secret": "ai.key.cipher",
                "network": "quorate"}

    def chosen(self, ctx: Any, drivers: dict | None = None) -> dict:
        """The runtimes this module chose among what the drivers make possible (S7's AI hardware page shows it):
        {"runtimes": [id], "engines": ["lemonade" | "llama.cpp" | "vllm"], "backend": "vulkan" | "rocm" | "cuda" |
        "cpu", "npu": bool}."""
        plan = work.current_plan(ctx, drivers=drivers)
        ids = [r["id"] for r in plan["runtimes"]]
        engines = []
        for rid in ids:
            name = {"lemonade": "lemonade", "vllm": "vllm", "vllm-rocm": "vllm"}.get(rid, "llama.cpp" if rid != "npu"
                                                                                       else "")
            if name and name not in engines:
                engines.append(name)
        backend = plan.get("backend") if plan["gguf"] == "lemonade" else (
            "cuda" if plan["gguf"] == "llamacpp-cuda" else "cpu")
        return {"runtimes": ids, "engines": engines, "backend": backend, "npu": bool(plan.get("npu"))}

    def key(self, ctx: Any, service: str) -> str:
        """A service's API key (CIPHER: key(ctx, "cipher")); the router learns it at once."""
        if not store.NAME.match(service or ""):
            raise SetupError(f"Bad service name {service!r} (a bug in Quorate)")
        key = store.service_key(ctx, service)
        work.write_configs(ctx, work.current_plan(ctx))
        return key


class Ai(Module):
    id = "ai"
    title = "AI"
    summary = "Local AI models, one endpoint for apps and agents, and chat in the browser - tuned to this machine."
    group = "AI"
    order = 60
    requires = ("stacks", "gateway")
    optional = True
    default_enabled = True

    # ---------------------------------------------------------------------------------------------- schema
    def schema(self, ctx):
        hw = ctx.hardware
        plan = work.current_plan(ctx, ctx.config)
        names = ", ".join(f"{r['title']} ({r['engine']})" for r in plan["runtimes"])
        fields = [info(f"{hw.get('machine') or 'This machine'}: {names}. About {plan['budget_gb']} GB of memory for "
                       "models.", key="plan", icon="cpu")]
        for note in plan["notes"]:
            fields.append(warning(note, level="info"))
        fields.append(field("starter", "toggle", "Bring the starter models",
                            default=not ctx.is_dod,
                            help="Downloads the models chosen for this machine (or imports them from the AI pack of "
                                 "the offline installer). " + ("DOD editions: off, models come on a USB AI pack."
                                                               if ctx.is_dod else "")))
        fields.append(field("chat", "toggle", "Chat in the browser (Open WebUI)", default=True,
                            help=f"https://{ctx.fqdn('chat')}, with single sign-on when people have accounts."))
        fields.append({"key": "chat_admin", "type": "secret_reveal", "action": "chat_admin",
                       "label": "Chat administrator password", "when": {"key": "chat", "truthy": True},
                       "help": f"Open WebUI's own administrator (admin@{ctx.domain}), for when single sign-on is "
                               "not there. Nobody can sign up with a password."})
        if hw.get("profile") in ("amd-halo", "amd") and ctx.arch == "x86_64":
            fields.append(field("backend", "select", "Engine on the Radeon GPU", default="vulkan", options=[
                option("vulkan", "Vulkan (RADV)", help="Works on every kernel; usually the fastest for chat."),
                option("rocm", "ROCm", help="AMD's compute stack; faster prompt reading on some models.")]))
        if hw.get("profile") in ("amd-halo", "amd", "nvidia", "nvidia-gb10"):
            fields.append(field("vllm", "select", "vLLM for Hugging Face models", default="auto", options=[
                option("auto", "When a model needs it"), option("on", "Always"), option("off", "Never")],
                help="vLLM runs safetensors models as Hugging Face publishes them. Its image is 10-23 GB."))
        if hw.get("npu"):
            fields.append(field("npu", "toggle", "Use the NPU too", default=True,
                                help="Small models on the XDNA 2 NPU next to the GPU, once its driver is ready."))
        if not ctx.is_dod:
            fields.append(field("web_search", "toggle", "Web search for the agents", default=True,
                                help="A private SearXNG on this server; nothing is sent to an AI company."))
        fields.append(field("shared_folder", "text", "Folder the agents may read", default="",
                            placeholder="/srv/files/groups/family" if not ctx.is_dod else "/srv/ai/shared",
                            pattern=r"/(srv|mnt|home|data)(/[^\s'\",=]+)+",
                            error="Folder the agents may read: a folder under /srv, /mnt, /home or /data (no , or =)",
                            help="Read-only for the agents' file tool. Everyone who can chat can read it through an "
                                 "agent, whatever their own folder rights are." + (
                                     " Not the file server's folders (CUI stays with its groups)." if ctx.is_dod
                                     else "") + " Empty: only the knowledge folder."))
        if hw.get("unified_memory"):
            fields.append(field("reserve_gb", "number", "Memory kept for the system and apps", unit="GB",
                                default=max(8, round(float(hw.get("memory_gb") or 0) * 0.15)), min=4,
                                max=max(8, int(float(hw.get("memory_gb") or 16) * 0.75))))
        return {"fields": fields, "icon": "sparkles", "recommended": True, "default_enabled": self.default_on(ctx)}

    # folders the agents' file tool never gets (R1-007 / R1-017): app data and secrets, the stacks, the top folders
    # themselves, and on DOD the file server's group folders (CUI stays with its groups; the tool has no idea who asks)
    NEVER_SHARED = ("/srv/appdata", "/srv/stacks", "/srv/ai/models", "/srv/cipher")
    DOD_NEVER_SHARED = ("/srv/files",)

    def shared_folder(self, ctx, value) -> str:
        """The "Folder the agents may read", normalised (links resolved) and checked; "" for none."""
        import os
        text = str(value or "").strip()
        if not text:
            return ""
        if any(c in text for c in ",=\n\x00") or ".." in text.split("/") or not text.startswith("/"):
            raise SetupError("Folder the agents may read: a plain folder path (no '..', ',' or '=').")
        norm = os.path.normpath(text)
        real = ctx.path(norm).resolve() if ctx.exists(norm) else ctx.path(norm)
        root = ctx.path("/").resolve()
        try:
            norm = "/" + str(real.relative_to(root)) if str(root) != "/" else str(real)
        except ValueError:
            raise SetupError("Folder the agents may read: it leads outside this system's folders.") from None
        norm = os.path.normpath(norm)
        if norm.count("/") < 2 or norm.split("/")[1] not in ("srv", "mnt", "home", "data"):
            raise SetupError("Folder the agents may read: a folder under /srv, /mnt, /home or /data (not the top "
                             "folder itself).")
        never = self.NEVER_SHARED + (self.DOD_NEVER_SHARED if ctx.is_dod else ())
        for bad in never:
            if norm == bad or norm.startswith(bad + "/") or bad.startswith(norm + "/"):
                raise SetupError(f"Folder the agents may read: {norm} is or holds {bad}, which the agents may not "
                                 "read" + (" (on DOD the file server's folders keep CUI with their groups; copy what "
                                           "the agents should read to a folder of its own)" if bad == "/srv/files"
                                           else "") + ".")
        return norm

    @staticmethod
    def default_on(ctx) -> bool:
        """On by default where models run well: a GPU or NPU for AI, or 32 GB of memory or more. A small
        processor-only box gets AI only when the person turns it on (it would take half its memory and its CPU)."""
        hw = ctx.hardware
        return (hw.get("profile") or "cpu") != "cpu" or bool(hw.get("npu")) or float(hw.get("memory_gb") or 0) >= 32

    # ---------------------------------------------------------------------------------------------- status
    def status(self, ctx):
        choices = dict(ctx.config)
        plan = work.current_plan(ctx, choices)
        items = store.models(ctx)
        routes = ctx.read_json(f"{store.ROUTER_DIR}/config/routes.json", {}) or {}
        usage = ctx.read_json(f"{store.ROUTER_DIR}/state/usage.json", {}) or {}
        states = {}
        try:
            states = ctx.stacks.states()
        except Exception:  # noqa: BLE001 - Docker may be down; the page still shows the rest
            states = {}
        default = routes.get("default") or choices.get("default_model")
        budget = plan["budget_gb"]
        model_rows = []
        for name, m in sorted(items.items(), key=lambda kv: (kv[1].get("kind") != "chat", kv[0])):
            need = catalogue.need_gb(int(m.get("size") or 0), m.get("kind", "chat"))
            model_rows.append({"name": name, "title": m.get("title") or name, "kind": m.get("kind", "chat"),
                               "format": m.get("format"), "quant": m.get("quant"), "size": m.get("size"),
                               "need_gb": need, "fits": need <= budget, "runtime": m.get("runtime"),
                               "state": m.get("state", "ready"), "source": m.get("source"), "license": m.get("license"),
                               "added_at": m.get("added_at"), "added_by": m.get("added_by"),
                               "default": name == default, "served": name in (routes.get("models") or {})})
        runtime_rows = []
        for r in plan["runtimes"]:
            st = states.get(r["stack"] or "", {})
            runtime_rows.append({**r, "running": bool(st.get("running")), "installed": bool(st.get("made")),
                                 "models": [m["name"] for m in model_rows if m["runtime"] == r["id"]]})
        jobs = [store.Jobs.public(j, lines=6) for j in store.Jobs(ctx).all()[:8]]
        agents = [{"id": a["id"], "name": a.get("name"), "description": a.get("description"),
                   "model": a.get("model") or default, "tools": a.get("tools") or [], "builtin": a.get("builtin", False),
                   "served": a["id"] in (routes.get("agents") or {})} for a in store.agents(ctx).values()]
        used = sum(m["need_gb"] for m in model_rows if m["served"] and m["kind"] in ("chat", "embedding"))
        ready = bool(states.get("ai", {}).get("running")) and bool(routes.get("models"))
        state = "ready" if ready else ("starting" if states.get("ai", {}).get("made") else "not set up")
        if any(j["state"] in ("queued", "running") for j in jobs):
            state = "ready" if ready else "loading models"
        default_title = next((m["title"] for m in model_rows if m["name"] == default), None)
        return {
            "state": state, "model": default_title, "models": [m["title"] for m in model_rows if m["served"]],
            "default": default, "embedding": routes.get("embedding"),
            "plan": {k: plan[k] for k in ("profile", "gguf", "safetensors", "npu", "backend", "budget_gb", "notes",
                                          "runtimes")},
            "runtimes": runtime_rows, "registry": model_rows, "agents": agents, "jobs": jobs,
            "memory": {"budget_gb": budget, "models_gb": round(used, 1), "total_gb": ctx.hardware.get("memory_gb"),
                       "unified": bool(ctx.hardware.get("unified_memory"))},
            "endpoint": {"url": f"https://{ctx.fqdn('ai')}/v1", "local": f"{ROUTER_LOCAL}/v1", "internal": ROUTER_INTERNAL},
            "chat_url": f"https://{ctx.fqdn('chat')}" if choices.get("chat", True) else None,
            "keys": store.public_keys(ctx, usage), "drivers": runtimes.drivers_status(ctx),
            "links": [{"name": "Open WebUI", "url": f"https://{ctx.fqdn('chat')}", "about": "Chat and agents"}]
            if choices.get("chat", True) else [],
        }

    # ---------------------------------------------------------------------------------------------- apply
    def apply(self, ctx, choices):
        hw = ctx.hardware
        first = not ctx.previous
        plan = work.current_plan(ctx, choices)
        ctx.say(f"AI on {hw.get('machine') or 'this machine'} ({hw.get('profile')}): "
                + ", ".join(r["title"] for r in plan["runtimes"]) + f"; {plan['budget_gb']} GB for models")
        for note in plan["notes"]:
            ctx.detail(note)
        for folder in (f"{store.MODELS_DIR}/gguf", f"{store.MODELS_DIR}/hf", store.KNOWLEDGE_DIR):
            ctx.mkdir(folder, 0o755)
        if store.agents(ctx) == {}:
            store.save_agents(ctx, store.default_agents(dod=ctx.is_dod, cipher=self.cipher_tool(ctx, choices),
                                                        web=bool(choices.get("web_search", True))))
            ctx.detail("Agents: " + ", ".join(a["name"] for a in store.agents(ctx).values()))
        else:
            self.update_builtin_agents(ctx, choices)
        keep = {k: choices.get(k) for k in ("default_model", "embedding_model", "vllm_model")}
        for key, value in keep.items():
            if value is None and ctx.previous.get(key):
                ctx.config[key] = ctx.previous[key]
        work.assign(ctx, plan)
        work.install_app(ctx)
        webui_key = store.service_key(ctx, "open-webui")
        work.write_configs(ctx, plan, {**choices, **ctx.config})

        # the endpoint and chat
        shared = self.shared_folder(ctx, choices.get("shared_folder"))
        roots = "/data/knowledge=Knowledge" + (f",/data/files={shared.split('/')[-1] or 'Files'}" if shared else "")
        client = ctx.identity.oidc_client("open-webui", ["/oauth/oidc/callback"], name="Open WebUI", route="chat")
        from quorate.modules._idhelpers import write_ca_bundle
        write_ca_bundle(ctx)          # Open WebUI checks https://auth.<domain> against it (compose.yaml)
        env = {"OPENWEBUI_AI_KEY": webui_key, "AI_EMBEDDING_MODEL": self.embedding(ctx) or "",
               "AI_WEB_SEARCH": "true" if (not ctx.is_dod and choices.get("web_search", True)) else "false",
               "OPENID_PROVIDER_URL": f"{client.issuer.rstrip('/')}/.well-known/openid-configuration"
               if client.issuer else "",
               "AI_LOGIN_FORM": "false" if client.ready else "true",
               "AI_CHAT_GROUPS": ",".join(g for g in ctx.identity.groups() if g not in ("guests",)),
               "AI_OFFLINE": "true" if (ctx.is_dod or not work.links_allowed(ctx)) else "false",
               "AI_HF_OFFLINE": "1", "AI_FILES_ROOTS": roots, "AI_FILES_SHARED": shared or store.KNOWLEDGE_DIR,
               "AI_MCP_KEY": work.mcp_key(ctx),
               # R1-011: Open WebUI's administrator from Quorate (first start only; sign-up stays off)
               "AI_ADMIN_EMAIL": f"admin@{ctx.domain}",
               "AI_ADMIN_PASSWORD": ctx.secrets.get_or_create(CHAT_ADMIN, 18, "urlsafe"),
               "COMPOSE_PROFILES": "chat" if choices.get("chat", True) else ""}
        ctx.stacks.install("ai", env=env)
        if not choices.get("chat", True):
            ctx.gateway.remove_route("chat")
        if ctx.stacks.up("ai") != 0:
            raise SetupError("The AI endpoint did not start; its log is in Dozzle (ai-router, open-webui).")
        if not choices.get("chat", True):
            ctx.run(ctx.stacks.compose_cmd("ai", "--profile", "chat", "rm", "-s", "-f", "open-webui"), check=False,
                    timeout=120)

        # the model servers this machine uses; the others stop (their files stay)
        wanted = {r["stack"]: r["id"] for r in plan["runtimes"] if r["stack"]}
        if not ctx.is_dod and choices.get("web_search", True):
            wanted["ai-search"] = "search"
            self.searxng(ctx)
        failed = []
        for stack, rid in wanted.items():
            ctx.stacks.install(stack, env=work.stack_env(ctx, rid, plan) if rid != "search"
                               else {"AI_MCP_KEY": work.mcp_key(ctx)})
            if ctx.stacks.up(stack) != 0:
                failed.append(stack)
        for stack in RUNTIME_STACKS + ["ai-search"]:
            if stack not in wanted and ctx.stacks.is_installed(stack):
                ctx.say(f"Stopping {stack} (not used on this machine now; its files stay)")
                ctx.stacks.down(stack)
        work.write_configs(ctx, plan, {**choices, **ctx.config})
        ctx.say(f"AI endpoint: https://{ctx.fqdn('ai')}/v1 (on this server: {ROUTER_LOCAL}/v1)")
        if choices.get("chat", True):
            ctx.say(f"Chat: https://{ctx.fqdn('chat')}")

        # the starter models: from the offline installer's AI pack, else from Hugging Face (in the background)
        if first or not ctx.store.config("ai").get("starter_done"):
            self.starter(ctx, choices, plan)
        if failed:
            raise SetupError(f"Set up, but these model servers did not start: {', '.join(failed)} (Dozzle has their "
                             "logs; a missing GPU driver is the usual reason).")

    def starter(self, ctx, choices, plan) -> None:
        if store.models(ctx):
            ctx.config["starter_done"] = True
            return
        from quorate.modules._ai import pack
        on_image = pack.find_packs([ctx.path(store.PACK_ON_IMAGE)], depth=1)
        if on_image:
            job = work.enqueue(ctx, "pack", "Starter models from the installer's AI pack",
                               {"path": str(on_image[0])})
            ctx.say(f"Importing the installer's AI pack in the background (job {job['id']})")
            ctx.config["starter_done"] = True
            return
        if not choices.get("starter", not ctx.is_dod):
            ctx.detail("No starter models: add models on the AI page (USB pack, Hugging Face link or the catalogue).")
            return
        if not work.links_allowed(ctx):
            ctx.detail("Starter models need Hugging Face, and links are off here: bring a USB AI pack instead.")
            return
        specs = work.starter_specs(ctx, plan)
        size = sum(int(f["size"]) for s in specs for f in s["files"]) or sum(
            int((catalogue.entry(s.get("catalogue") or "") or {}).get("size") or 0) for s in specs)
        job = work.enqueue(ctx, "starter", "Starter models", {"specs": specs})
        ctx.say(f"Downloading the starter models in the background: {', '.join(s['title'] for s in specs)} "
                f"(about {gb(size)} GB; job {job['id']}, progress on the AI page)")
        ctx.config["starter_done"] = True

    def update_builtin_agents(self, ctx, choices) -> None:
        """Built-in agents follow the edition and what is there (CIPHER, web search); the person's are kept."""
        items = store.agents(ctx)
        fresh = store.default_agents(dod=ctx.is_dod, cipher=self.cipher_tool(ctx, choices),
                                     web=bool(choices.get("web_search", True)))
        changed = False
        for aid, a in fresh.items():
            if aid not in items:
                items[aid] = a
                changed = True
        for aid in [k for k, a in items.items() if a.get("builtin") and k not in fresh]:
            del items[aid]
            changed = True
        if changed:
            store.save_agents(ctx, items)

    @staticmethod
    def cipher_tool(ctx, choices) -> bool:
        """The CIPHER analyst exists only when CIPHER offers its search tool (an MCP URL from its provider)."""
        return bool(work.router_tools(ctx, choices).get("cipher"))

    def embedding(self, ctx) -> str | None:
        routes = ctx.read_json(f"{store.ROUTER_DIR}/config/routes.json", {}) or {}
        return routes.get("embedding")

    def searxng(self, ctx) -> None:
        secret = ctx.secrets.get_or_create("ai.searxng-secret", 32)
        folder = f"{work.APPDATA}/searxng"
        ctx.mkdir(folder, 0o755)
        text = ("# Made by Quorate Setup (ai module): SearXNG for the agents' web tool; only reachable inside this\n"
                "# server's Docker network. Edit freely; it is written only when missing.\n"
                "use_default_settings: true\n"
                f"server:\n  secret_key: \"{secret}\"\n  limiter: false\n  image_proxy: false\n"
                "search:\n  safe_search: 1\n  formats: [html, json]\n"
                "general:\n  instance_name: Quorate search\n")
        if not ctx.exists(f"{folder}/settings.yml"):
            ctx.write_file(f"{folder}/settings.yml", text, 0o640, backup=False)

    def disable(self, ctx):
        for stack in ["ai"] + RUNTIME_STACKS + ["ai-search"]:
            if ctx.stacks.is_installed(stack):
                ctx.stacks.down(stack)

    # ---------------------------------------------------------------------------------------------- heal
    def health(self, ctx):
        states = ctx.stacks.states()
        plan = work.current_plan(ctx)
        services = []
        ok_router = False
        try:
            with urllib.request.urlopen(f"{ROUTER_LOCAL}/health", timeout=3) as resp:  # noqa: S310 - loopback
                ok_router = json.loads(resp.read().decode()).get("ok") is True
        except (OSError, ValueError):
            ok_router = False
        services.append({"name": "AI endpoint", "ok": ok_router, "detail": "" if ok_router else "not answering"})
        runtime_ok = []
        for r in plan["runtimes"]:
            if not r["stack"]:
                continue
            st = states.get(r["stack"], {})
            up = bool(st.get("running")) and not st.get("unhealthy")
            runtime_ok.append({"id": r["id"], "ok": up})
            services.append({"name": r["title"], "ok": up, "detail": "" if up else "not running"})
        routes = ctx.read_json(f"{store.ROUTER_DIR}/config/routes.json", {}) or {}
        if self.workers_changed(ctx, routes):
            # an AI device joined, left or changed its models (the join service only writes workers.json)
            work.write_configs(ctx, plan)
            routes = ctx.read_json(f"{store.ROUTER_DIR}/config/routes.json", {}) or {}
        offers = ctx.read_json(store.USB_OFFERS, {}) or {}
        items = store.models(ctx)
        default = routes.get("default")
        active = len(store.Jobs(ctx).active())
        ok = ok_router and all(r["ok"] for r in runtime_ok)
        return {"ok": ok, "detail": "" if ok else "the AI endpoint or a model server is down", "services": services,
                "public": {"state": "ready" if ok and routes.get("models") else ("loading models" if active else
                                                                                   "starting"),
                           "model": (items.get(default) or {}).get("title") or default,
                           "models": sorted(routes.get("models") or {}), "agents": sorted(routes.get("agents") or {}),
                           "endpoint": f"https://{ctx.fqdn('ai')}/v1", "runtimes": runtime_ok, "jobs": active,
                           "usb_packs": len(offers.get("packs") or [])}}

    @staticmethod
    def workers_changed(ctx, routes: dict) -> bool:
        served = {(mid, m.get("upstream"), m.get("connect")) for mid, m in (routes.get("models") or {}).items()
                  if str(m.get("runtime") or "").startswith("worker:")}
        local = set(routes.get("models") or {}) - {s[0] for s in served}
        now = set()
        for w in work.workers(ctx):
            for wm in w.get("models") or []:
                mid = wm.get("id") if isinstance(wm, dict) else str(wm)
                if mid and mid not in local:
                    now.add((mid, w["base_url"].rstrip("/"), w.get("connect")))
        return served != now

    # ---------------------------------------------------------------------------------------------- actions
    def actions(self):
        return friendly({"create_key": self.create_key, "revoke_key": self.revoke_key, "list_keys": self.list_keys,
                         "set_default": self.set_default, "serve": self.serve, "test_model": self.test_model,
                         "save_agent": self.save_agent, "remove_agent": self.remove_agent, "overview": self.overview,
                         "chat_admin": self.chat_admin})

    def chat_admin(self, ctx, payload):
        """Open WebUI's administrator password (made here, given to Open WebUI at its first start)."""
        return {"secret": ctx.secrets.get_or_create(CHAT_ADMIN, 18, "urlsafe"), "secret_label":
                f"Open WebUI (admin@{ctx.domain})", "message": f"Sign in at https://{ctx.fqdn('chat')} with "
                f"admin@{ctx.domain} when single sign-on is not there."}

    def overview(self, ctx, payload):
        return {"ok": True, "values": self.status(ctx)}

    def list_keys(self, ctx, payload):
        usage = ctx.read_json(f"{store.ROUTER_DIR}/state/usage.json", {}) or {}
        return {"ok": True, "values": {"keys": store.public_keys(ctx, usage)}}

    def create_key(self, ctx, payload):
        owner = str(payload.get("owner") or ctx.user or "admin").strip()[:64]
        label = str(payload.get("label") or "API key").strip()[:80]
        if not owner or any(c in owner for c in "\n\r\t"):
            raise SetupError("Say whose key it is.")
        record, key = store.make_key(ctx, owner=owner, label=label, by=ctx.user)
        work.write_configs(ctx, work.current_plan(ctx))
        url = f"https://{ctx.fqdn('ai')}/v1"
        return {"ok": True, "message": f"A key for {owner}. Copy it now: Quorate keeps only a fingerprint of it.",
                "secret": key, "secret_label": f"API key ({label})",
                "values": {"key": {k: record[k] for k in ("id", "owner", "label", "prefix", "created_at")},
                           "base_url": url}}

    def revoke_key(self, ctx, payload):
        key_id = str(payload.get("id") or "")
        items = store.keys(ctx)
        hit = next((k for k in items if k.get("id") == key_id), None)
        if hit is None:
            raise SetupError("There is no such key.")
        if hit.get("kind") == "service":
            raise SetupError(f"That is {hit['owner']}'s own key; switch the service off instead.")
        store.save_keys(ctx, [k for k in items if k.get("id") != key_id])
        work.write_configs(ctx, work.current_plan(ctx))
        return {"ok": True, "message": f"The key {hit.get('label')} of {hit.get('owner')} no longer works."}

    def set_default(self, ctx, payload):
        name = str(payload.get("model") or "")
        items = store.models(ctx)
        if name not in items:
            raise SetupError("There is no such model.")
        key = "embedding_model" if items[name].get("kind") == "embedding" else "default_model"
        work._set_choice(ctx, key, name)
        work.write_configs(ctx, work.current_plan(ctx))
        what = "embedding model" if key == "embedding_model" else "default model"
        return {"ok": True, "message": f"{items[name].get('title') or name} is now the {what}."}

    def serve(self, ctx, payload):
        """vLLM serves one model at a time: switch it."""
        name = str(payload.get("model") or "")
        m = store.models(ctx).get(name)
        if not m or m.get("runtime") not in ("vllm", "vllm-rocm"):
            raise SetupError("Only vLLM models are switched like this; the others are always ready.")
        work._set_choice(ctx, "vllm_model", name)
        work.sync(ctx, restart={m["runtime"]})
        return {"ok": True, "message": f"vLLM is loading {m.get('title') or name}; that takes a few minutes."}

    def test_model(self, ctx, payload):
        name = str(payload.get("model") or "")
        key = store.service_key(ctx, "control-center")
        work.write_configs(ctx, work.current_plan(ctx))
        body = {"model": name, "max_tokens": 64,
                "messages": [{"role": "user", "content": "Say hello to the person setting up this server, in one "
                                                         "short sentence."}]}
        kind = (store.models(ctx).get(name) or {}).get("kind")
        path = "/v1/embeddings" if kind == "embedding" else "/v1/chat/completions"
        if kind == "embedding":
            body = {"model": name, "input": "Quorate"}
        if ctx.dry_run:
            return {"ok": True, "message": f"{name}: (dry run) no request sent."}
        req = urllib.request.Request(f"{ROUTER_LOCAL}{path}", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        import time
        started = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=300) as resp:  # noqa: S310 - loopback
                data = json.loads(resp.read().decode())
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"{name} did not answer: {exc}"}
        ms = int((time.monotonic() - started) * 1000)
        if kind == "embedding":
            dims = len(((data.get("data") or [{}])[0]).get("embedding") or [])
            return {"ok": True, "message": f"{name} answered in {ms} ms ({dims} dimensions)."}
        text = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        return {"ok": True, "message": f"{name} ({ms} ms): {text[:300]}", "values": {"reply": text, "ms": ms}}

    def save_agent(self, ctx, payload):
        agent = payload.get("agent") or payload
        aid = str(agent.get("id") or "").strip().lower()
        if not store.NAME.match(aid):
            raise SetupError("The agent's id: lower-case letters, digits, '.', '_' and '-'.")
        name = str(agent.get("name") or "").strip()[:80]
        if not name:
            raise SetupError("Give the agent a name.")
        tools = [t for t in agent.get("tools") or [] if t in ("files", "web", "cipher")]
        model = str(agent.get("model") or "")
        if model and model not in store.models(ctx):
            raise SetupError(f"There is no model called {model}.")
        items = store.agents(ctx)
        old = items.get(aid) or {}
        items[aid] = {"id": aid, "name": name, "model": model, "tools": tools,
                      "description": str(agent.get("description") or "")[:300],
                      "instructions": str(agent.get("instructions") or "")[:8000],
                      "knowledge": old.get("knowledge") or [], "builtin": bool(old.get("builtin"))}
        store.save_agents(ctx, items)
        work.write_configs(ctx, work.current_plan(ctx))
        return {"ok": True, "message": f"{name} is ready (model id {aid} on the endpoint and in Open WebUI)."}

    def remove_agent(self, ctx, payload):
        aid = str(payload.get("id") or "")
        items = store.agents(ctx)
        if aid not in items:
            raise SetupError("There is no such agent.")
        gone = items.pop(aid)
        store.save_agents(ctx, items)
        work.write_configs(ctx, work.current_plan(ctx))
        return {"ok": True, "message": f"{gone.get('name') or aid} was removed."}

    # ---------------------------------------------------------------------------------------------- providers
    def providers(self, ctx):
        return {"ai": AiProvider()}
