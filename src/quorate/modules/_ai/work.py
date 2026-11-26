"""The work both AI modules share: the runtime configs, the router's config, the job runner, AI pack imports and
Hugging Face downloads. ai.py (apply) and ai_models.py (actions) call these; everything goes through ctx.

  current_plan(ctx)              the runtimes for this machine (runtimes.plan with the ai module's choices)
  sync(ctx)                      models -> runtimes, Lemonade config, llama.cpp presets, vLLM settings, routes.json and
                                 keys.json for the router; restarts the runtimes whose models changed
  enqueue(ctx, kind, title, p)   a job (systemd-run in the background, or now with wait/dry run)
  run_job(ctx, job_id)           runs one job (one at a time: a lock), then sync()
  hf_plan(ctx, link)             what a Hugging Face link would download here (files, quantisation, fit, runtime)
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import tarfile
import time
from pathlib import Path
from typing import Any

from quorate import paths
from quorate.errors import SetupError
from quorate.modules._ai import catalogue, hf, pack, quant, runtimes, store

LEMONADE_UID = 10001                      # the user Lemonade's image runs as (since v10.10.1)
TOOLS = {"files": "http://ai-mcp-files:8090/mcp", "web": "http://ai-mcp-web:8091/mcp"}
MCP_KEY = "ai.mcp-key"          # the router's key for Quorate's own tool servers (R1-007)


def mcp_key(ctx: Any) -> str:
    return ctx.secrets.get_or_create(MCP_KEY, 32)
JOB_LOCK = "/run/quorate/ai-jobs.lock"
APPDATA = "/srv/appdata/ai"
APP_FILES = ("router.py", "mcp.py")
HERE = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------------------------------- choices
def ai_choices(ctx: Any) -> dict:
    if getattr(ctx, "module_id", None) == "ai":
        return dict(ctx.config)
    return ctx.module_config("ai")


def models_choices(ctx: Any) -> dict:
    if getattr(ctx, "module_id", None) == "ai-models":
        return dict(ctx.config)
    return ctx.module_config("ai-models")


def links_allowed(ctx: Any) -> bool:
    value = models_choices(ctx).get("allow_links")
    return (not ctx.is_dod) if value is None else bool(value)


def hf_endpoint(ctx: Any) -> str:
    return (models_choices(ctx).get("hf_endpoint") or os.environ.get("QUORATE_HF_ENDPOINT") or hf.HF).rstrip("/")


def current_plan(ctx: Any, choices: dict | None = None, *, assume_safetensors: bool = False,
                 drivers: dict | None = None) -> dict:
    """The runtimes for this machine now. `drivers`: S7's runtime report when the caller has it already (else it is
    asked for)."""
    choices = ai_choices(ctx) if choices is None else choices
    items = store.models(ctx)
    has_st = assume_safetensors or any(m.get("format") == "safetensors" for m in items.values())
    found = runtimes.normalize_drivers(drivers) if isinstance(drivers, dict) else runtimes.drivers_status(ctx)
    return runtimes.plan(ctx.hardware, edition=ctx.edition, arch=ctx.arch, choices=choices, drivers=found,
                         has_safetensors=has_st)


# ---------------------------------------------------------------------------------------------------- runtimes
def assign(ctx: Any, plan: dict) -> set[str]:
    """Give every model the runtime of this machine for its format; the runtimes whose models changed."""
    items = store.models(ctx)
    touched: set[str] = set()
    changed = False
    for m in items.values():
        rt = runtimes.runtime_for(m.get("format", ""), plan, (m.get("hints") or {}).get("prefer"))
        state = m.get("state", "ready")
        new_state = "ready" if rt else "no-runtime"
        if state not in ("ready", "no-runtime"):
            new_state = state
        if rt != m.get("runtime") or new_state != state:
            touched |= {x for x in (rt, m.get("runtime")) if x}
            m["runtime"], m["state"] = rt, new_state
            m["served_as"] = served_as(m, rt)
            changed = True
    if changed:
        store.save_models(ctx, items)
    return touched


def served_as(model: dict, runtime: str | None) -> str:
    """The model's name inside its runtime: Lemonade lists a GGUF of its extra_models_dir as extra.<file name>."""
    if runtime == "lemonade":
        first = Path((model.get("files") or [{}])[0].get("path", model["name"])).name
        return "extra." + re.sub(r"(-\d{5}-of-\d{5})?\.gguf$", "", first, flags=re.I)
    if runtime == "npu":
        return model.get("served_as") or model["name"]
    return model["name"]


def model_path(model: dict, container_root: str) -> str:
    """The first file of a model as a runtime container sees it (container_root mounts /srv/ai/models/<sub>)."""
    first = (model.get("files") or [{}])[0].get("path", "")
    sub = first.split("/", 1)[1] if "/" in first else first
    return f"{container_root}/{sub}"


def lemonade_config(plan: dict, offline: bool) -> dict:
    return {"host": "0.0.0.0", "port": 13305, "broadcast": False, "offline": bool(offline),
            "extra_models_dir": "/models", "models_dir": "auto", "max_loaded_models": 3, "ctx_size": 32768,
            "log_level": "info", "llamacpp": {"backend": plan.get("backend") or "vulkan"}}


def llama_presets(items: dict[str, dict], runtime: str, default: str | None) -> str:
    lines = ["; Made by Quorate Setup (ai module): one section per model, written again when models change.",
             "[*]", "jinja = true", ""]
    for name, m in sorted(items.items()):
        if m.get("runtime") != runtime or m.get("state") != "ready":
            continue
        lines.append(f"[{name}]")
        lines.append(f"model = {model_path(m, '/models/gguf')}")
        if m.get("mmproj"):
            lines.append(f"mmproj = /models/gguf/{m['mmproj'].split('/', 1)[1]}")
        if m.get("kind") == "embedding":
            lines.append("embeddings = true")
        if m.get("ctx"):
            lines.append(f"c = {int(m['ctx'])}")
        for k, v in sorted(((m.get("hints") or {}).get("args") or {}).items()):
            if re.match(r"^[a-z][a-z0-9-]{0,40}$", k) and re.match(r"^[A-Za-z0-9._:/-]{0,80}$", str(v)):
                lines.append(f"{k} = {v}")
        if name == default:
            lines.append("load-on-startup = true")
        lines.append("")
    return "\n".join(lines)


def vllm_env(ctx: Any, items: dict[str, dict], plan: dict, runtime: str) -> dict[str, str]:
    choices = ai_choices(ctx)
    mine = [m for m in items.values() if m.get("runtime") == runtime and m.get("state") == "ready"]
    active = next((m for m in mine if m["name"] == choices.get("vllm_model")), mine[0] if mine else None)
    env = {"VLLM_MODEL": "/models/none", "VLLM_NAME": "none"}
    if runtime == "vllm":
        env["COMPOSE_PROFILES"] = plan.get("vllm_image") or "upstream"
    if active:
        hw = ctx.hardware
        total = float(hw.get("gpu_memory_gb") or hw.get("memory_gb") or 1)
        need = catalogue.need_gb(int(active.get("size") or 0), active.get("kind", "chat")) + 6
        env.update(VLLM_MODEL=f"/models/{active['name']}", VLLM_NAME=active["name"],
                   VLLM_GPU_UTIL=f"{min(0.9, max(0.2, need / total)):.2f}",
                   VLLM_MAX_LEN=str(min(int(active.get("ctx") or 32768), 131072)))
    return env


def router_tools(ctx: Any, choices: dict) -> dict[str, str]:
    tools = {"files": TOOLS["files"]}
    if not ctx.is_dod and choices.get("web_search", True):
        tools["web"] = TOOLS["web"]
    cipher = ctx.provider("cipher")
    url = None
    try:
        if cipher is not None:
            url = cipher.mcp_url(ctx) if hasattr(cipher, "mcp_url") else (cipher.get("mcp_url") if isinstance(cipher, dict) else None)
    except Exception:  # noqa: BLE001 - CIPHER's provider is another area's
        url = None
    if url:
        tools["cipher"] = url
    return tools


WORKERS_TLS_DIR = f"{store.ROUTER_DIR}/config/workers"      # the router's /config/workers


def workers(ctx: Any) -> list[dict]:
    """The AI worker devices that are online (S7's ai-devices provider), as the router reaches them: their endpoint
    https://w<id>.workers.<domain>:<port>/v1 at their LAN address, over mutual TLS with the router's certificate.
    Their models are served through this endpoint like the local ones."""
    provider = ctx.provider("ai-devices")
    if provider is None:
        return []
    try:
        found = provider.workers(ctx) if hasattr(provider, "workers") else []
    except Exception:  # noqa: BLE001 - another area's provider must not break the AI setup
        return []
    out = []
    for w in found or []:
        if not isinstance(w, dict):
            continue
        if w.get("base_url"):                                # an already router-shaped entry
            if w.get("ok", True):
                out.append(w)
            continue
        if not (w.get("online") and w.get("endpoint") and w.get("address")):
            continue
        models = [m for m in w.get("models") or [] if isinstance(m, (str, dict))]
        out.append({"id": w.get("id"), "name": w.get("name"), "base_url": w["endpoint"], "connect": w["address"],
                    "tls": "workers", "models": models})
    if out:
        copy_worker_tls(ctx, provider)
    return out


def copy_worker_tls(ctx: Any, provider: Any) -> bool:
    """The workers' CA certificate and the router's client certificate and key, where the router container reads
    them (/config/workers, owned by the stack's user; the key 0640). Only these three: never the CA's own key."""
    try:
        files = provider.client_tls(ctx) if hasattr(provider, "client_tls") else None
    except Exception:  # noqa: BLE001
        files = None
    if not files or not all(ctx.exists(files.get(k) or "/nonexistent") for k in ("ca", "cert", "key")):
        return False
    uid, gid = owner_ids(ctx)
    ctx.mkdir(WORKERS_TLS_DIR, 0o750, owner=(uid, gid))
    changed = False
    for key, name, mode in (("ca", "ca.crt", 0o644), ("cert", "router.crt", 0o644), ("key", "router.key", 0o640)):
        text = ctx.read_file(files[key]) or ""
        if ctx.write_file(f"{WORKERS_TLS_DIR}/{name}", text, mode, backup=False):
            ctx.chown(f"{WORKERS_TLS_DIR}/{name}", uid, gid)
            changed = True
    return changed


def runtime_keys(ctx: Any) -> dict[str, str]:
    """The keys the runtimes require (made by their stacks' secrets): the router sends them on."""
    out = {}
    for rid, (stack, env) in {"lemonade": ("ai-lemonade", "lemonade_api_key"), "llamacpp": ("ai-llamacpp", "llama_api_key"),
                              "llamacpp-cuda": ("ai-llamacpp-cuda", "llama_api_key"),
                              "vllm": ("ai-vllm", "vllm_api_key"), "vllm-rocm": ("ai-vllm-rocm", "vllm_api_key")}.items():
        value = ctx.secrets.get(f"stacks.{stack}.{env}")
        if value:
            out[rid] = value
    name = (runtimes.drivers_status(ctx).get("npu") or {}).get("key_secret")
    npu = ctx.secrets.get(name) if name else None
    if npu:
        out["npu"] = npu
    return out


def upstreams(ctx: Any, plan: dict) -> dict[str, str]:
    out = {r["id"]: runtimes.RUNTIMES[r["id"]]["internal"] for r in plan["runtimes"]}
    npu = (runtimes.drivers_status(ctx).get("npu") or {}).get("endpoint")
    if "npu" in out and npu:
        out["npu"] = npu.rstrip("/")
    return out


def owner_ids(ctx: Any) -> tuple[int, int]:
    try:
        return ctx.stacks.owner()
    except SetupError:
        return 1000, 13000


def write_configs(ctx: Any, plan: dict, choices: dict | None = None) -> set[str]:
    """Every runtime's config and the router's; the runtimes whose config changed."""
    choices = ai_choices(ctx) if choices is None else choices
    assign(ctx, plan)
    items = store.models(ctx)
    default = choices.get("default_model")
    changed: set[str] = set()
    ids = {r["id"] for r in plan["runtimes"]}
    uid, gid = owner_ids(ctx)
    offline = ctx.is_dod or not links_allowed(ctx)
    if "lemonade" in ids:
        for sub in ("config", "cache"):
            ctx.mkdir(f"{APPDATA}/lemonade/{sub}", 0o750, owner=(LEMONADE_UID, LEMONADE_UID))
        ctx.mkdir(f"{store.RUNTIMES_DIR}/lemonade/llama", 0o755, owner=(LEMONADE_UID, LEMONADE_UID))
        conf = f"{APPDATA}/lemonade/config/config.json"
        current = ctx.read_json(conf, {}) or {}
        wanted = {**current, **lemonade_config(plan, offline)}
        if wanted != current:
            ctx.write_json(conf, wanted, mode=0o640)
            ctx.chown(conf, LEMONADE_UID, LEMONADE_UID)
            changed.add("lemonade")
    for rid in ("llamacpp", "llamacpp-cuda"):
        if rid in ids:
            ctx.mkdir(f"{APPDATA}/llamacpp", 0o755)
            if ctx.write_file(f"{APPDATA}/llamacpp/presets.ini", llama_presets(items, rid, default), 0o644,
                              backup=False):
                changed.add(rid)
    routes = store.router_config(items, store.agents(ctx), plan, upstreams=upstreams(ctx, plan),
                                 tools=router_tools(ctx, choices), default=default,
                                 embedding=choices.get("embedding_model"), workers=workers(ctx),
                                 api_keys=runtime_keys(ctx), tool_keys={t: mcp_key(ctx) for t in TOOLS})
    ctx.mkdir(f"{store.ROUTER_DIR}/config", 0o750, owner=(uid, gid))
    ctx.mkdir(f"{store.ROUTER_DIR}/state", 0o750, owner=(uid, gid))
    for name, data in (("routes.json", routes), ("keys.json", store.router_keys(ctx))):
        path = f"{store.ROUTER_DIR}/config/{name}"
        if ctx.write_json(path, data, mode=0o640):
            ctx.chown(path, uid, gid)
    return changed


def install_app(ctx: Any) -> bool:
    """The router and the MCP servers' code, from this package to /srv/stacks/ai/app (the containers mount it)."""
    changed = False
    ctx.mkdir("/srv/stacks/ai/app", 0o755)
    for name in APP_FILES:
        changed |= ctx.write_file(f"/srv/stacks/ai/app/{name}", (HERE / name).read_text(), 0o644, backup=False)
    return changed


def stack_env(ctx: Any, runtime: str, plan: dict) -> dict[str, str]:
    env: dict[str, str] = {}
    if runtime in ("lemonade", "vllm-rocm"):
        env["VIDEO_GID"] = str(ctx.users.gid("video") or 39)
        env["RENDER_GID"] = str(ctx.users.gid("render") or 105)
    if runtime in ("vllm", "vllm-rocm"):
        env.update(vllm_env(ctx, store.models(ctx), plan, runtime))
    return env


def sync(ctx: Any, *, start: bool = True, restart: set[str] | None = None) -> dict:
    """Bring the runtimes and the router in line with the models (after an import, a download or a removal)."""
    plan = current_plan(ctx)
    touched = assign(ctx, plan) | set(restart or ())
    changed = write_configs(ctx, plan) | touched
    if not start or not ai_enabled(ctx):
        return plan
    for r in plan["runtimes"]:
        rid, stack = r["id"], r["stack"]
        if not stack:
            continue
        if not ctx.stacks.is_installed(stack):
            ctx.stacks.install(stack, env=stack_env(ctx, rid, plan))
            ctx.stacks.up(stack)
        elif rid in changed:
            if rid in ("vllm", "vllm-rocm"):
                ctx.stacks.update_env(stack, stack_env(ctx, rid, plan))
                ctx.stacks.up(stack)
            else:
                ctx.run(["docker", "restart", runtimes.RUNTIMES[rid]["container"]], check=False, timeout=180)
    return plan


def ai_enabled(ctx: Any) -> bool:
    state = ctx.store.state("ai")
    return bool(state.get("enabled", True)) and bool(state.get("applied_at"))


# ---------------------------------------------------------------------------------------------------- jobs
def enqueue(ctx: Any, kind: str, title: str, payload: dict, *, wait: bool = False) -> dict:
    jobs = store.Jobs(ctx)
    job = jobs.create(kind, title, payload, getattr(ctx, "user", None))
    background = not wait and not ctx.dry_run and bool(ctx.which("systemd-run"))
    if background:
        proc = ctx.run(["systemd-run", f"--unit=quorate-ai-job-{job['id']}", "--collect", "--quiet",
                        "--property=Nice=10", "--property=IOSchedulingClass=idle",
                        f"--setenv=QUORATE_AI_JOB={job['id']}", f"{paths.LIBEXEC}/quorate-setup", "action",
                        "ai-models", "run_job"], check=False, timeout=60)
        if proc.returncode != 0:
            jobs.update(job, f"! Could not start it in the background ({(proc.stderr or '').strip()[:200]})",
                        state="failed", error="Could not start the job.", finished_at=store.stamp())
        return store.Jobs.public(jobs.get(job["id"]) or job)
    if not wait and ctx.dry_run:
        jobs.update(job, "· Dry run: the job waits (run_job runs it)")
        return store.Jobs.public(jobs.get(job["id"]) or job)
    run_job(ctx, job["id"])
    return store.Jobs.public(jobs.get(job["id"]) or job)


class Progress:
    """Writes a job's progress at most every 0.75 s (the page polls it)."""

    def __init__(self, ctx: Any, job: dict, total: int) -> None:
        self.ctx, self.job, self.total = ctx, job, max(int(total), 0)
        self.done = 0
        self._last = 0.0
        self.jobs = store.Jobs(ctx)
        self.jobs.update(job, total_bytes=self.total)

    def add(self, n: int) -> None:
        self.set(self.done + n)

    def set(self, n: int) -> None:
        self.done = n
        t = time.monotonic()
        if t - self._last >= 0.75 or (self.total and n >= self.total):
            self._last = t
            self.jobs.update(self.job, done_bytes=self.done,
                             progress=round(self.done / self.total, 4) if self.total else 0.0)

    def say(self, text: str) -> None:
        self.jobs.update(self.job, text)

    def cancelled(self) -> bool:
        if time.monotonic() - getattr(self, "_cancel_checked", 0) < 1:
            return bool(self.job.get("cancel"))
        self._cancel_checked = time.monotonic()
        fresh = self.jobs.get(self.job["id"]) or {}
        self.job["cancel"] = bool(fresh.get("cancel"))
        return self.job["cancel"]


def run_job(ctx: Any, job_id: str) -> dict:
    jobs = store.Jobs(ctx)
    job = jobs.get(job_id)
    if not job:
        raise SetupError("There is no such job.")
    lock_path = ctx.path(JOB_LOCK)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w") as lock:
        if job.get("state") == "queued":
            jobs.update(job, "» Waiting for the job before it to finish") if _locked(lock) else None
        fcntl.flock(lock, fcntl.LOCK_EX)
        job = jobs.get(job_id) or job
        if job.get("cancel"):
            return jobs.update(job, "» Cancelled before it started", state="cancelled", finished_at=store.stamp())
        if job.get("state") not in ("queued",):
            return job
        jobs.update(job, f"» {job['title']}", state="running", started_at=store.stamp())
        if job.get("user"):
            ctx.user = job["user"]
        try:
            if job["kind"] == "pack":
                result = import_pack(ctx, job, job["payload"]["path"])
            elif job["kind"] == "hf":
                result = download_specs(ctx, job, [job["payload"]["spec"]])
            elif job["kind"] == "starter":
                result = download_specs(ctx, job, job["payload"]["specs"], starter=True)
            else:
                raise SetupError(f"Unknown job kind {job['kind']!r}.")
            try:
                sync(ctx)
            except SetupError as exc:
                jobs.update(job, f"! The model is in, but the model server did not restart: {exc}")
            message = result.get("message") or "Done."
            jobs.update(job, f"» {message}", state="done", progress=1.0, result=result, finished_at=store.stamp())
        except (hf.Cancelled, pack.PackError, hf.HfError, SetupError, OSError) as exc:
            cancelled = isinstance(exc, hf.Cancelled) or job.get("cancel") or str(exc) == "Cancelled."
            text = "Cancelled; what was downloaded so far is kept to resume." if cancelled else str(exc)
            jobs.update(job, f"! {text}", state="cancelled" if cancelled else "failed", error=text,
                        finished_at=store.stamp())
        finally:
            secret = job.get("payload", {}).get("token_secret")
            if secret and secret.startswith("ai.job."):
                ctx.secrets.delete(secret)
    return jobs.get(job_id) or job


def _locked(fh: Any) -> bool:
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fh, fcntl.LOCK_UN)
        return False
    except OSError:
        return True


def free_bytes(ctx: Any, folder: str) -> int:
    path = ctx.path(folder)
    while not path.exists() and path != path.parent:
        path = path.parent
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return 0


def need_space(ctx: Any, folder: str, size: int) -> None:
    free = free_bytes(ctx, folder)
    margin = 2 * 1000 ** 3
    if free and size + margin > free:
        raise SetupError(f"Not enough space in {folder}: {size / 1000 ** 3:.1f} GB needed, "
                         f"{free / 1000 ** 3:.1f} GB free. Remove a model or add storage first.")


# ---------------------------------------------------------------------------------------------------- packs
def pack_policy(ctx: Any) -> str:
    """"required" (only packs signed by a trusted publisher; the DOD default) or "checked" (a signature is checked
    when there is one; an unsigned pack needs the administrator's explicit yes for that one import)."""
    return models_choices(ctx).get("signatures") or ("required" if ctx.is_dod else "checked")


def on_image(ctx: Any, manifest: str | Path) -> bool:
    """The pack the offline installer copied to /var/lib/quorate/ai-pack (root-only; it came on the install media the
    administrator chose, so it is trusted like the media's own packages)."""
    return str(manifest).startswith(str(ctx.path(store.PACK_ON_IMAGE)).rstrip("/") + "/")


UNSIGNED = ("This pack is not signed by a publisher this server trusts. Import it only if you know where the drive "
            "came from: confirm it on the AI page (or add the publisher's key).")
REQUIRED = ("This server only imports signed packs from a trusted publisher (Setup > AI models). Nothing was "
            "imported.")


def pack_gate(ctx: Any, manifest: str | Path, sig: dict, confirmed: bool) -> str:
    """Whether a pack with this signature may be imported now: "signed", "installer" or "confirmed"; else PackError
    (R1-001: unsigned packs are refused on DOD by default, and need an explicit yes on consumer editions)."""
    if sig["state"] == "invalid":
        raise pack.PackError("The pack's signature does not match a trusted key: nothing was imported.")
    if sig["state"] == "valid":
        return "signed"
    if on_image(ctx, manifest):
        return "installer"
    if pack_policy(ctx) == "required":
        raise pack.PackError(REQUIRED)
    if not confirmed:
        raise pack.PackError(UNSIGNED)
    return "confirmed"


def import_pack(ctx: Any, job: dict, manifest_path: str) -> dict:
    manifest = Path(manifest_path)
    if not manifest.is_absolute():
        raise SetupError("The pack's path must be absolute.")
    real = ctx.path(manifest_path) if ctx.dry_run and not manifest.exists() else manifest
    doc = pack.load(real)
    folder = real.parent
    p = Progress(ctx, job, 0)
    p.say(f"» Pack {doc.get('title') or doc['id']} ({doc['id']} {doc.get('version') or ''})".rstrip())
    sig = pack.verify_signature(ctx, real, ctx.path(store.TRUSTED_KEYS))
    p.say(("· " if sig["state"] == "valid" else "! ") + sig["detail"])
    trust = pack_gate(ctx, real, sig, bool((job.get("payload") or {}).get("confirmed_unsigned")))
    if trust == "confirmed":
        p.say(f"! Not signed: imported because {ctx.user or 'the administrator'} confirmed it")
    elif trust == "installer":
        p.say("· From the installer's media")
    for im in doc.get("images", []):                     # R1-002: refuse before anything is copied
        why = image_problem(ctx, doc, str(im.get("ref", "")), sig["state"] == "valid")
        if why:
            raise pack.PackError(f"Image {why}. Nothing was imported.")
    plan = current_plan(ctx, assume_safetensors=True)
    hw = ctx.hardware
    todo, skipped = [], []
    for m in doc.get("models", []):
        if m.get("profiles") and hw.get("profile") not in m["profiles"]:
            skipped.append({"name": m["name"], "why": f"for {', '.join(m['profiles'])} machines only"})
            continue
        rt = runtimes.runtime_for(m["format"], plan, (m.get("runtime") or {}).get("prefer"))
        if rt is None:
            skipped.append({"name": m["name"], "why": f"no {m['format']} model server on this machine"})
            continue
        files = pack.model_files(m)
        online = [f for f in files if str(f["source"]).startswith("hf://")]
        if online and not links_allowed(ctx):
            skipped.append({"name": m["name"], "why": "it downloads from Hugging Face, and links are off here"})
            continue
        todo.append((m, files))
    for s in skipped:
        p.say(f"! Skipped {s['name']}: {s['why']}")
    local_total = sum(int(f["size"]) for _, fs in todo for f in fs if not str(f["source"]).startswith("hf://"))
    extra_total = sum(int(x["size"]) for key in ("runtimes", "images") for x in doc.get(key, []))
    need_space(ctx, store.MODELS_DIR, local_total)
    p.total = local_total + extra_total + sum(int(f["size"]) for _, fs in todo for f in fs
                                              if str(f["source"]).startswith("hf://"))
    store.Jobs(ctx).update(job, total_bytes=p.total)
    added = []
    source = f"usb:{doc['id']}@{doc.get('version') or '-'}"
    for m, files in todo:
        name = m["name"]
        existing = store.models(ctx).get(name)
        if existing and existing.get("sha256") == files[0]["sha256"]:
            p.say(f"· {name} is already here (same SHA-256)")
            p.add(sum(int(f["size"]) for f in files))
            continue
        if existing:
            name = store.free_name(ctx, name)
        p.say(f"» Copying {name} ({sum(int(f['size']) for f in files) / 1000 ** 3:.1f} GB), checking every byte")
        dest_dir = store.model_dir(m["format"], name)
        ctx.mkdir(dest_dir, 0o755)
        rel_files = []
        for f in files:
            rel = f"{dest_dir}/{f['path']}"
            dest = pack.safe_dest(ctx.path(dest_dir), f["path"])         # R1-001: never outside the model's folder
            if str(f["source"]).startswith("hf://"):
                spec = hf.parse_link(str(f["source"]).split("@")[0])
                rev = str(f["source"]).rsplit("@", 1)[1] if "@" in str(f["source"]).split("/")[-1] else spec["revision"]
                hub = hf.Hub(hf_endpoint(ctx), ctx.secrets.get("ai.hf-token"))
                hub.download(hub.url(spec["repo"], rev, spec["path"] or f["path"]), dest, int(f["size"]),
                             f["sha256"], progress=lambda d, t, base=p.done: p.set(base + d), cancelled=p.cancelled)
            else:
                pack.copy_verified(folder / f["source"], dest, f["sha256"], int(f["size"]), progress=p.add,
                                   cancelled=p.cancelled, root=ctx.path(dest_dir))
            rel_files.append({"path": rel[len(store.MODELS_DIR) + 1:], "sha256": f["sha256"], "size": int(f["size"])})
        hints = dict(m.get("runtime") or {})
        record = {"name": name, "title": m.get("title") or name, "kind": m.get("kind", "chat"), "format": m["format"],
                  "quant": m.get("quant") or (quant.quant_of(files[0]["path"]) if m["format"] == "gguf" else None),
                  "files": rel_files, "size": sum(f["size"] for f in rel_files), "sha256": rel_files[0]["sha256"],
                  "source": source, "source_detail": str(real), "license": m.get("license"),
                  "ctx": hints.get("ctx") or (32768 if m.get("kind", "chat") == "chat" else 8192),
                  "hints": {k: hints[k] for k in ("prefer", "args") if k in hints}, "added_by": ctx.user,
                  "verified": "sha256", "signature": sig["state"], "trust": trust, "pack": doc["id"]}
        store.register(ctx, record)
        store.provenance(ctx, {"action": "import", "who": ctx.user, "model": name, "source": source,
                               "manifest": str(real), "pack": doc["id"], "pack_version": doc.get("version"),
                               "publisher": doc.get("publisher"), "signature": sig["state"], "signed_with": sig.get("key"),
                               "trust": trust, "files": rel_files, "job": job["id"]})
        added.append(name)
        p.say(f"· {name}: checked and in place")
    if doc.get("models") and any(m.get("default") for m in doc["models"]):
        first = next(m["name"] for m in doc["models"] if m.get("default"))
        if first in added:
            _set_choice(ctx, "default_model", first)
    agents_added = import_agents(ctx, doc, folder, p)
    extras = import_extras(ctx, doc, folder, p, signed=sig["state"] == "valid")
    message = f"Imported {len(added)} model{'s' if len(added) != 1 else ''}" + (
        f" and {len(agents_added)} agent{'s' if len(agents_added) != 1 else ''}" if agents_added else "") + "."
    if skipped:
        message += f" Skipped {len(skipped)}."
    return {"message": message, "models": added, "agents": agents_added, "skipped": skipped, "signature": sig,
            **extras}


def _set_choice(ctx: Any, key: str, value: Any) -> None:
    """Change one of the ai module's saved choices outside an apply (the default model, the vLLM model)."""
    ctx.store.config("ai")[key] = value
    ctx.store.save()


def import_agents(ctx: Any, doc: dict, folder: Path, p: Progress) -> list[str]:
    items = store.agents(ctx)
    added = []
    for a in doc.get("agents", []):
        knowledge = []
        for k in a.get("knowledge") or []:
            if not pack.NAME.match(str(a.get("id", ""))):
                raise pack.PackError(f"Agent {a.get('id')!r}: not a usable id.")
            agent_dir = f"{store.KNOWLEDGE_DIR}/{a['id']}"
            ctx.mkdir(store.KNOWLEDGE_DIR, 0o755)
            ctx.mkdir(agent_dir, 0o755)
            sub = k.get("path") or pack.default_dest(k)
            rel = f"{agent_dir}/{sub}"
            pack.copy_verified(folder / k["source"], pack.safe_dest(ctx.path(agent_dir), sub), k["sha256"],
                               int(k["size"]), progress=p.add, root=ctx.path(agent_dir))
            knowledge.append({"path": rel, "sha256": k["sha256"]})
        items[a["id"]] = {"id": a["id"], "name": a["name"], "model": a.get("model") or "",
                          "description": a.get("description") or "", "instructions": a.get("instructions") or "",
                          "tools": [t for t in a.get("tools") or [] if isinstance(t, str)], "knowledge": knowledge,
                          "builtin": False, "pack": doc["id"]}
        added.append(a["id"])
        p.say(f"· Agent {a['name']} ({a['id']})")
    if added:
        store.save_agents(ctx, items)
    return added


def _safe_members(tar: tarfile.TarFile) -> list[tarfile.TarInfo]:
    """Every entry, or PackError: only files, folders and links that stay inside the target folder."""
    out = []
    for m in tar.getmembers():
        parts = m.name.split("/")
        if m.name.startswith("/") or ".." in parts or "\\" in m.name:
            raise pack.PackError(f"The runtime archive has an unsafe entry: {m.name}")
        if m.issym() or m.islnk():
            target = os.path.normpath(os.path.join(os.path.dirname(m.name), m.linkname))
            if m.linkname.startswith("/") or target == ".." or target.startswith("../"):
                raise pack.PackError(f"The runtime archive has an unsafe link: {m.name}")
        if not (m.isfile() or m.isdir() or m.issym() or m.islnk()):
            raise pack.PackError(f"The runtime archive has a device or special file: {m.name}")
        m.mode &= 0o755
        out.append(m)
    return out


def _extract(tar: tarfile.TarFile, target: Path) -> None:
    members = _safe_members(tar)
    if hasattr(tarfile, "data_filter"):                 # Python 3.12+ (and the 3.9 security backports)
        tar.extractall(target, members=members, filter="data")
    else:
        tar.extractall(target, members=members)


# ---------------------------------------------------------------------------------------------------- pack images
PACK_NAMESPACE = "quorate-pack"


def image_name(ref: str) -> str:
    """name:tag without a digest, Docker Hub's default prefixes and :latest made explicit."""
    name = str(ref).split("@", 1)[0].strip()
    for prefix in ("docker.io/library/", "index.docker.io/library/", "docker.io/", "index.docker.io/"):
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    if name.startswith("library/"):
        name = name[len("library/"):]
    last = name.rsplit("/", 1)[-1]
    return name if ":" in last else name + ":latest"


def archive_names(path: Path) -> list[str]:
    """Every image name a `docker save` / OCI archive would get from `docker load` (manifest.json RepoTags, the
    legacy `repositories` file, index.json's name annotations), read without loading it. PackError when it is not
    such an archive."""
    import tarfile
    names: list[str] = []
    try:
        with tarfile.open(path) as tar:
            for member in tar:
                if member.name.lstrip("./") not in ("manifest.json", "repositories", "index.json"):
                    continue
                if not member.isfile() or member.size > 4 * 1024 * 1024:
                    raise pack.PackError(f"{path.name}: {member.name} is not a usable image description.")
                fh = tar.extractfile(member)
                data = json.loads(fh.read().decode("utf-8")) if fh else None
                key = member.name.lstrip("./")
                if key == "manifest.json" and isinstance(data, list):
                    for entry in data:
                        names += [str(t) for t in (entry or {}).get("RepoTags") or []]
                elif key == "repositories" and isinstance(data, dict):
                    for repo, tags in data.items():
                        names += [f"{repo}:{tag}" for tag in (tags or {})]
                elif key == "index.json" and isinstance(data, dict):
                    for m in data.get("manifests") or []:
                        ann = (m or {}).get("annotations") or {}
                        for k in ("io.containerd.image.name", "org.opencontainers.image.ref.name"):
                            v = ann.get(k)
                            if v and (k == "io.containerd.image.name" or "/" in v or ":" in v):
                                names.append(str(v))
    except (tarfile.TarError, OSError, ValueError, UnicodeDecodeError) as exc:
        raise pack.PackError(f"{path.name} is not a container image archive (docker save): {exc}") from None
    return list(dict.fromkeys(names))


def stack_image_owners(ctx: Any) -> dict[str, set[str]]:
    """{image name: the Quorate stacks that use it} from every stack template on this machine."""
    from quorate.stacks import discover, stack_images
    out: dict[str, set[str]] = {}
    try:
        found = discover(ctx.stack_sources)
    except OSError:
        found = {}
    for sid, st in found.items():
        for ref in stack_images(Path(st.folder) / "compose.yaml"):
            out.setdefault(image_name(ref), set()).add(sid)
    return out


def image_problem(ctx: Any, doc: dict, ref: str, signed: bool) -> str | None:
    """Why a pack may not load an image as `ref` (None when it may), R1-002:
      * quorate-pack/<pack id>/...: the pack's own names, always (nothing of Quorate's runs them);
      * an image of an AI model-server stack (vLLM, llama.cpp, Lemonade; what packs bring for offline machines):
        only from a pack signed by a trusted publisher, and only when no other Quorate stack uses that image;
      * anything else (Dockge, Portainer, Watchtower, Keycloak, the router's image, any other name): never."""
    name = image_name(ref)
    if name.startswith(f"{PACK_NAMESPACE}/{doc['id']}/"):
        return None
    owners = stack_image_owners(ctx).get(name, set())
    if owners and owners <= set(runtimes.STACKS):
        return None if signed else (f"{ref} is a model server's image: only a pack signed by a trusted publisher "
                                    "may bring it")
    if owners:
        return f"{ref} is the image of Quorate's {', '.join(sorted(owners))} stack: a pack cannot replace it"
    return f"{ref}: a pack's own images are named {PACK_NAMESPACE}/{doc['id']}/<name>:<tag>"


def load_pack_image(ctx: Any, doc: dict, im: dict, src: Path, signed: bool) -> str:
    """docker load one checked archive, only under its manifest name (R1-002); the name, or PackError."""
    ref = str(im["ref"])
    why = image_problem(ctx, doc, ref, signed)
    if why:
        raise pack.PackError(f"Image {why}. Nothing was loaded from {im['source']}.")
    wanted = image_name(ref)
    found = archive_names(src)
    other = [n for n in found if image_name(n) != wanted]
    if other:
        raise pack.PackError(f"{im['source']} would load as {', '.join(other[:3])}, not {ref}: refused, nothing was "
                             "loaded.")
    proc = ctx.run(["docker", "load", "-i", str(src)], check=False, timeout=3600)
    if proc.returncode != 0:
        raise pack.PackError(f"Docker could not load {ref}: {(proc.stderr or proc.stdout).strip()[-200:]}")
    loaded = re.findall(r"^Loaded image: (\S+)\s*$", proc.stdout or "", re.M)
    ids = re.findall(r"^Loaded image ID: (sha256:[0-9a-f]{64})\s*$", proc.stdout or "", re.M)
    stray = [n for n in loaded if image_name(n) != wanted]
    if stray:                                  # what the archive check missed: take those names off again
        for name in stray:
            ctx.run(["docker", "rmi", "--no-prune", name], check=False, timeout=120)
        raise pack.PackError(f"{im['source']} loaded as {', '.join(stray[:3])}, not {ref}: those names were "
                             "removed again and the import stopped.")
    if not loaded and ids:                     # an archive without names: name it ourselves
        ctx.run(["docker", "tag", ids[0], ref.split("@", 1)[0]], check=False, timeout=60)
    return ref


def import_extras(ctx: Any, doc: dict, folder: Path, p: Progress, signed: bool = False) -> dict:
    """Lemonade's llama.cpp builds, container images and driver packages a pack carries."""
    out: dict[str, list] = {"runtimes": [], "images": [], "drivers": []}
    for r in doc.get("runtimes", []):
        src = folder / r["source"]
        got = pack.sha256_file(src, progress=p.add)
        if got != r["sha256"]:
            raise pack.PackError(f"{r['source']}: the SHA-256 does not match the manifest.")
        target = ctx.path(f"{store.RUNTIMES_DIR}/lemonade/llama")
        target.mkdir(parents=True, exist_ok=True)
        with tarfile.open(src) as tar:
            _extract(tar, target)
        ctx.chown(str(target), LEMONADE_UID, LEMONADE_UID)
        out["runtimes"].append(r.get("name") or r["source"])
        p.say(f"· Lemonade's llama.cpp build {r.get('name') or r['source']}")
    arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(ctx.arch, ctx.arch)
    for im in doc.get("images", []):
        if im.get("arch") and im["arch"] not in (ctx.arch, arch):
            continue
        src = folder / im["source"]
        got = pack.sha256_file(src, progress=p.add)
        if got != im["sha256"]:
            raise pack.PackError(f"{im['source']}: the SHA-256 does not match the manifest.")
        out["images"].append(load_pack_image(ctx, doc, im, src, signed))
        p.say(f"· Image {im['ref']}")
    if doc.get("drivers"):
        provider = ctx.provider("ai-drivers")
        if provider is not None and hasattr(provider, "import_drivers"):
            out["drivers"] = list(provider.import_drivers(ctx, doc["drivers"], str(folder)) or [])
            p.say(f"· {len(out['drivers'])} driver package(s) handed to the drivers module")
        else:
            p.say(f"! The pack has {len(doc['drivers'])} driver package(s); the AI drivers module installs them "
                  "(not on this server yet)")
    return out


# ---------------------------------------------------------------------------------------------------- Hugging Face
def classify(repo: str, info: dict) -> str:
    low = repo.lower()
    if "rerank" in low:
        return "rerank"
    if info.get("pipeline") in ("feature-extraction", "sentence-similarity") or "embed" in low:
        return "embedding"
    return "chat"


def hf_plan(ctx: Any, link: str, *, quant_wanted: str | None = None, token: str | None = None) -> dict:
    """What `link` would bring to this machine (no download)."""
    if not links_allowed(ctx):
        raise SetupError("Hugging Face links are off on this server" + (" (air gap)" if ctx.is_dod else "") +
                         ". Bring models on a USB AI pack, or turn links on in Setup > AI models.")
    spec = hf.parse_link(link)
    hub = hf.Hub(hf_endpoint(ctx), token or ctx.secrets.get("ai.hf-token"))
    info = hub.info(spec["repo"], spec["revision"])
    revision = info.get("sha") or spec["revision"]
    files = hub.files(spec["repo"], revision)
    kind = classify(spec["repo"], info)
    plan = current_plan(ctx)
    could = current_plan(ctx, assume_safetensors=True)
    budget = plan["budget_gb"]
    has_gguf = any(f["path"].lower().endswith(".gguf") for f in files)
    has_st = any(f["path"].endswith(".safetensors") for f in files)
    warnings = []
    if spec["path"] and spec["path"].lower().endswith(".gguf"):
        q = quant.quant_of(spec["path"])
        group = quant.gguf_groups(files).get(q or "unknown") or [f for f in files if f["path"] == spec["path"]]
        if not any(f["path"] == spec["path"] for f in group):
            group = [f for f in files if f["path"] == spec["path"]]
        if not group:
            raise SetupError(f"{spec['path']} is not in {spec['repo']}.")
        size = sum(f["size"] for f in group)
        need = catalogue.need_gb(size, kind)
        pick = {"ok": True, "quant": q, "files": group, "size": size, "need_gb": need, "fits": need <= budget,
                "options": [], "why": "The file the link names."}
        fmt = "gguf"
    elif has_gguf and not (spec["path"] or "").endswith(".safetensors"):
        pick = quant.pick_gguf(files, budget, want=quant_wanted or spec["quant"], kind=kind)
        fmt = "gguf"
    elif has_st:
        fmt = "safetensors"
        pick = quant.pick_safetensors(files, budget, kind=kind)
    else:
        raise SetupError("This repository has no GGUF or safetensors model files.")
    runtime = runtimes.runtime_for(fmt, plan) or runtimes.runtime_for(fmt, could)
    if fmt == "safetensors" and runtime is None:
        pick["ok"] = False
        pick["why"] = ("This is a safetensors model, which needs vLLM, and this machine has no vLLM it can run. "
                       "Look for a GGUF version of it (search the model's name with GGUF on Hugging Face).")
    if fmt == "safetensors" and runtime and runtime not in [r["id"] for r in plan["runtimes"]]:
        warnings.append(f"{runtimes.RUNTIMES[runtime]['title']} will be set up for it (about "
                        f"{runtimes.RUNTIMES[runtime]['image_gb']:.0f} GB to download once).")
    if info.get("gated") and not (token or ctx.secrets.get("ai.hf-token")):
        warnings.append("This model is gated: add your Hugging Face token below and accept its licence on its page.")
    lic = info.get("license")
    if lic and lic not in ("apache-2.0", "mit", "bsd-3-clause", "bsd-2-clause", "cc-by-4.0", "openrail"):
        warnings.append(f"Licence: {lic}. Read it before you use the model for work.")
    name = store.free_name(ctx, quant.model_name(spec["repo"]))
    mmproj = quant.mmproj_for(files) if fmt == "gguf" and (info.get("pipeline") == "image-text-to-text") else None
    out_files = [{"path": f["path"], "size": f["size"], "sha256": f.get("sha256")} for f in pick.get("files") or []]
    return {"ok": bool(pick.get("ok")), "repo": spec["repo"], "revision": revision, "license": lic,
            "gated": bool(info.get("gated")), "kind": kind, "format": fmt, "quant": pick.get("quant"),
            "files": out_files, "size": pick.get("size"), "need_gb": pick.get("need_gb"), "fits": pick.get("fits"),
            "budget_gb": budget, "runtime": runtime, "runtime_title": runtimes.RUNTIMES[runtime]["title"] if runtime else None,
            "options": pick.get("options") or [], "why": pick.get("why"), "name": name, "warnings": warnings,
            "mmproj": {"path": mmproj["path"], "size": mmproj["size"], "sha256": mmproj.get("sha256")} if mmproj else None,
            "pipeline": info.get("pipeline"), "link": link}


def spec_from_plan(result: dict, title: str | None = None, ctx_tokens: int | None = None) -> dict:
    return {"repo": result["repo"], "revision": result["revision"], "name": result["name"],
            "title": title or result["repo"].split("/")[-1], "format": result["format"], "kind": result["kind"],
            "quant": result.get("quant"), "files": result["files"], "mmproj": result.get("mmproj"),
            "license": result.get("license"), "ctx": ctx_tokens or (32768 if result["kind"] == "chat" else 8192),
            "source_url": f"https://huggingface.co/{result['repo']}"}


def spec_from_catalogue(entry: dict, files: list[dict] | None = None) -> dict:
    return {"repo": entry["repo"], "revision": entry["revision"], "name": entry["name"], "title": entry["title"],
            "format": entry["format"], "kind": entry["kind"], "quant": entry.get("quant"),
            "files": files if files is not None else ([{"path": entry["file"], "size": entry["size"],
                                                         "sha256": entry["sha256"]}] if entry.get("file") else []),
            "mmproj": None, "license": entry.get("license"), "ctx": entry.get("ctx"),
            "source_url": f"https://huggingface.co/{entry['repo']}", "catalogue": entry["id"]}


def download_specs(ctx: Any, job: dict, specs: list[dict], *, starter: bool = False) -> dict:
    if not links_allowed(ctx):
        raise SetupError("Hugging Face links are off on this server.")
    token = None
    secret = job.get("payload", {}).get("token_secret")
    if secret:
        token = ctx.secrets.get(secret)
    hub = hf.Hub(hf_endpoint(ctx), token or ctx.secrets.get("ai.hf-token"))
    resolved = []
    for spec in specs:
        if not spec.get("files"):                       # a catalogue safetensors entry: list it now
            files = hub.files(spec["repo"], spec["revision"])
            pick = quant.pick_safetensors(files, 10 ** 6, kind=spec.get("kind", "chat"))
            spec = dict(spec, files=[{"path": f["path"], "size": f["size"], "sha256": f.get("sha256")}
                                     for f in pick.get("files") or []])
        resolved.append(spec)
    total = sum(int(f["size"]) for s in resolved for f in s["files"] + ([s["mmproj"]] if s.get("mmproj") else []))
    need_space(ctx, store.MODELS_DIR, total)
    p = Progress(ctx, job, total)
    added = []
    for spec in resolved:
        name = spec["name"]
        if not pack.NAME.match(str(name)) or spec.get("format") not in pack.FORMATS:
            raise SetupError(f"{name!r} is not a usable model name or format.")
        have = store.models(ctx).get(name)
        if have and have.get("source", "").startswith(f"hf://{spec['repo']}") and have.get("state") == "ready":
            p.say(f"· {name} is already here")
            p.add(sum(int(f["size"]) for f in spec["files"]))
            continue
        if have:
            name = store.free_name(ctx, name)
        size = sum(int(f["size"]) for f in spec["files"])
        p.say(f"» Downloading {spec['title']} ({size / 1000 ** 3:.1f} GB{', ' + spec['quant'] if spec.get('quant') else ''})")
        dest_dir = store.model_dir(spec["format"], name)
        ctx.mkdir(dest_dir, 0o755)
        rel_files = []
        items = list(spec["files"]) + ([spec["mmproj"]] if spec.get("mmproj") else [])
        for f in items:
            base = p.done
            sub = str(f["path"]) if spec["format"] == "safetensors" else str(f["path"]).rsplit("/", 1)[-1]
            dest = f"{dest_dir}/{sub}"
            target = pack.safe_dest(ctx.path(dest_dir), sub)       # R1-001: the hub's file names are checked too
            got = hub.download(hub.url(spec["repo"], spec["revision"], f["path"]), target, int(f["size"]),
                               f.get("sha256"), progress=lambda d, t, base=base: p.set(base + d), cancelled=p.cancelled)
            p.set(base + int(f["size"]))
            rel_files.append({"path": dest[len(store.MODELS_DIR) + 1:], "sha256": got, "size": int(f["size"]),
                              "checked": "sha256" if f.get("sha256") else "size"})
        mm = rel_files.pop() if spec.get("mmproj") else None
        record = {"name": name, "title": spec.get("title") or name, "kind": spec.get("kind", "chat"),
                  "format": spec["format"], "quant": spec.get("quant"), "files": rel_files,
                  "mmproj": mm["path"] if mm else None, "size": sum(f["size"] for f in rel_files),
                  "sha256": rel_files[0]["sha256"] if rel_files else None,
                  "source": f"hf://{spec['repo']}@{spec['revision']}", "source_url": spec.get("source_url"),
                  "license": spec.get("license"), "ctx": spec.get("ctx"), "added_by": ctx.user, "verified": "sha256",
                  "catalogue": spec.get("catalogue")}
        store.register(ctx, record)
        store.provenance(ctx, {"action": "download", "who": ctx.user, "model": name, "source": record["source"],
                               "url": spec.get("source_url"), "files": rel_files, "job": job["id"],
                               "license": spec.get("license")})
        added.append(name)
        p.say(f"· {name}: SHA-256 checked, in place")
    if starter and added:
        chat = [n for n in added if store.models(ctx)[n].get("kind") == "chat"]
        if chat and not ai_choices(ctx).get("default_model"):
            _set_choice(ctx, "default_model", chat[0])
    return {"message": f"Downloaded {len(added)} model{'s' if len(added) != 1 else ''}.", "models": added}


def starter_specs(ctx: Any, plan: dict) -> list[dict]:
    ids = catalogue.starter(ctx.hardware.get("profile") or "cpu", plan["budget_gb"], plan)
    out = []
    for cid in ids:
        e = catalogue.entry(cid)
        if e and runtimes.runtime_for(e["format"], plan):
            out.append(spec_from_catalogue(e))
    return out


def friendly(actions: dict) -> dict:
    """Actions that answer {"ok": false, "message"} for the problems a person can fix (the Control Center shows the
    message; a non-zero exit would only show "failed")."""
    def wrap(fn):
        def call(ctx, payload):
            try:
                return fn(ctx, payload)
            except (SetupError, hf.HfError, pack.PackError) as exc:
                return {"ok": False, "message": str(exc)}
        call.__name__ = getattr(fn, "__name__", "action")
        return call
    return {name: wrap(fn) for name, fn in actions.items()}


def json_dump(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=True)
