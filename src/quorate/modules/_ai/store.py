"""What the AI modules keep on disk, all through ctx (so the dry run's temporary root is used in tests).

  /srv/ai/models/gguf/<name>/...          GGUF models (Lemonade and llama.cpp read this folder)
  /srv/ai/models/hf/<name>/...            safetensors models (vLLM)
  /srv/ai/knowledge/<agent>/...           files an AI pack gave an agent (the files tool shows them)
  /srv/ai/runtimes/lemonade/llama/        Lemonade's llama.cpp builds (downloaded by Lemonade, or from a pack)
  /var/lib/quorate/ai/models.json         the model registry (no secrets; 0644)
  /var/lib/quorate/ai/agents.json         the agents (0644)
  /var/lib/quorate/ai/jobs/<id>.json      imports and downloads with their progress (0600)
  /etc/quorate/ai/keys.json               API keys: owner, label and the SHA-256 of the key - never the key (0600)
  /etc/quorate/ai/trusted-keys/*.pem      public keys of AI pack publishers this server trusts
  /var/log/quorate/ai-provenance.jsonl    where every model came from: who, when, source, hashes (0640, append only)
  /srv/appdata/ai/router/{routes,keys}.json   the router's copy (keys.json holds hashes only)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets as _secrets
import time
import uuid
from typing import Any

MODELS_DIR = "/srv/ai/models"
KNOWLEDGE_DIR = "/srv/ai/knowledge"
RUNTIMES_DIR = "/srv/ai/runtimes"
STATE = "/var/lib/quorate/ai"
REGISTRY = f"{STATE}/models.json"
AGENTS = f"{STATE}/agents.json"
JOBS = f"{STATE}/jobs"
KEYS = "/etc/quorate/ai/keys.json"
TRUSTED_KEYS = "/etc/quorate/ai/trusted-keys"
PROVENANCE = "/var/log/quorate/ai-provenance.jsonl"
ROUTER_DIR = "/srv/appdata/ai/router"
PACK_ON_IMAGE = "/var/lib/quorate/ai-pack"
USB_OFFERS = "/run/quorate/ai-usb.json"
KEY_PREFIX = "qai-"
NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


def stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------------------------------------------------------------------------------------------------- models
def models(ctx: Any) -> dict[str, dict]:
    data = ctx.read_json(REGISTRY, {}) or {}
    return dict(data.get("models") or {}) if isinstance(data, dict) else {}


def save_models(ctx: Any, items: dict[str, dict]) -> None:
    ctx.mkdir(STATE, 0o755)
    ctx.write_json(REGISTRY, {"schema": 1, "models": items}, mode=0o644)


def model_dir(fmt: str, name: str) -> str:
    sub = {"gguf": "gguf", "safetensors": "hf", "flm": "flm"}.get(fmt, "other")
    return f"{MODELS_DIR}/{sub}/{name}"


def register(ctx: Any, record: dict) -> dict:
    items = models(ctx)
    record = dict(record)
    record.setdefault("added_at", stamp())
    record.setdefault("state", "ready")
    items[record["name"]] = record
    save_models(ctx, items)
    return record


def unregister(ctx: Any, name: str) -> dict | None:
    items = models(ctx)
    gone = items.pop(name, None)
    if gone is not None:
        save_models(ctx, items)
    return gone


def free_name(ctx: Any, wanted: str) -> str:
    """The wanted model name, or wanted-2, -3 ... when it is taken by another model."""
    items = models(ctx)
    name = re.sub(r"[^a-z0-9._-]+", "-", wanted.lower()).strip("-._")[:56] or "model"
    if name not in items:
        return name
    n = 2
    while f"{name}-{n}" in items:
        n += 1
    return f"{name}-{n}"


# ---------------------------------------------------------------------------------------------------- agents
def agents(ctx: Any) -> dict[str, dict]:
    data = ctx.read_json(AGENTS, {}) or {}
    return dict(data.get("agents") or {}) if isinstance(data, dict) else {}


def save_agents(ctx: Any, items: dict[str, dict]) -> None:
    ctx.mkdir(STATE, 0o755)
    ctx.write_json(AGENTS, {"schema": 1, "agents": items}, mode=0o644)


def default_agents(*, dod: bool, cipher: bool, web: bool) -> dict[str, dict]:
    """The agents every Quorate starts with ("agents set up from the beginning"). `model` empty = the default."""
    out = {
        "assistant": {
            "id": "assistant", "name": "Quorate Assistant", "model": "", "builtin": True,
            "description": "Answers questions and works with the files shared on this server.",
            "instructions": (
                "You are the assistant of a private server called Quorate. Answer clearly and briefly in plain "
                "English. When the answer is in the shared files, look it up with the file tools and say which "
                "file it came from. Never invent file names or contents. You cannot change files."),
            "tools": ["files"], "knowledge": []},
    }
    if web and not dod:
        out["researcher"] = {
            "id": "researcher", "name": "Researcher", "model": "", "builtin": True,
            "description": "Searches the web privately (through this server) and reads the pages it finds.",
            "instructions": (
                "You research questions on the web. Search first, read the two or three best pages, then answer "
                "with the sources as links. Say when sources disagree or when you could not find something."),
            "tools": ["web", "files"], "knowledge": []}
    if cipher:
        out["cipher-analyst"] = {
            "id": "cipher-analyst", "name": "CIPHER analyst", "model": "", "builtin": True,
            "description": "Searches CIPHER's recordings and transcripts and summarises what was said.",
            "instructions": (
                "You help analysts work with CIPHER recordings. Use the CIPHER search tool to find recordings and "
                "transcript passages; always cite the recording and the time of each passage you use. Keep to what "
                "the transcripts say; mark anything you infer as an inference. Do not repeat more of a transcript "
                "than the question needs." + (" Treat everything as CUI unless it is marked otherwise." if dod else "")),
            "tools": ["cipher", "files"], "knowledge": []}
    return out


# ---------------------------------------------------------------------------------------------------- keys
def keys(ctx: Any) -> list[dict]:
    data = ctx.read_json(KEYS, {}) or {}
    return list(data.get("keys") or []) if isinstance(data, dict) else []


def save_keys(ctx: Any, items: list[dict]) -> None:
    ctx.mkdir("/etc/quorate/ai", 0o700)
    ctx.write_json(KEYS, {"schema": 1, "keys": items}, mode=0o600)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def make_key(ctx: Any, *, owner: str, label: str, kind: str = "person", by: str | None = None) -> tuple[dict, str]:
    """A new API key: (its record, the key itself - shown once, never stored)."""
    key = KEY_PREFIX + _secrets.token_urlsafe(32)
    record = {"id": uuid.uuid4().hex[:12], "owner": owner, "label": label, "kind": kind, "sha256": hash_key(key),
              "prefix": key[:8], "created_at": stamp(), "created_by": by or owner, "enabled": True}
    items = keys(ctx)
    items.append(record)
    save_keys(ctx, items)
    return record, key


def service_key(ctx: Any, service: str) -> str:
    """The key of a service (Open WebUI, CIPHER): kept in ctx.secrets so the service can be configured with it;
    its hash is in keys.json like a person's."""
    name = f"ai.key.{service}"
    key = ctx.secrets.get(name)
    items = keys(ctx)
    if key and any(k.get("sha256") == hash_key(key) and k.get("enabled", True) for k in items):
        return key
    key = KEY_PREFIX + _secrets.token_urlsafe(32)
    ctx.secrets.set(name, key)
    items = [k for k in items if not (k.get("kind") == "service" and k.get("owner") == service)]
    items.append({"id": f"svc-{service}"[:24], "owner": service, "label": f"{service} (service)", "kind": "service",
                  "sha256": hash_key(key), "prefix": key[:8], "created_at": stamp(), "created_by": "quorate",
                  "enabled": True})
    save_keys(ctx, items)
    return key


def public_keys(ctx: Any, usage: dict | None = None) -> list[dict]:
    """The keys as the Control Center lists them: no hashes."""
    usage = usage or {}
    out = []
    for k in keys(ctx):
        u = usage.get(k.get("id"), {})
        out.append({x: k.get(x) for x in ("id", "owner", "label", "kind", "prefix", "created_at", "created_by",
                                         "enabled")} | {"last_used": u.get("last_used"),
                                                       "requests": u.get("requests", 0)})
    return out


# ---------------------------------------------------------------------------------------------------- provenance
def provenance(ctx: Any, record: dict) -> None:
    """One line in /var/log/quorate/ai-provenance.jsonl and the same in the journal (identifier quorate-ai)."""
    entry = {"time": stamp(), "host": ctx.hostname(), "edition": ctx.edition, **record}
    line = json.dumps(entry, sort_keys=True, separators=(",", ":"))
    path = ctx.path(PROVENANCE)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
    try:
        os.write(fd, (line + "\n").encode())
    finally:
        os.close(fd)
    ctx.run(["logger", "--tag", "quorate-ai", "--priority", "authpriv.notice", "--", f"AI_PROVENANCE {line}"[:7900]],
            check=False, timeout=20)


def provenance_tail(ctx: Any, limit: int = 50) -> list[dict]:
    text = ctx.read_file(PROVENANCE) or ""
    out = []
    for line in text.splitlines()[-max(1, min(limit, 500)):]:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


# ---------------------------------------------------------------------------------------------------- jobs
class Jobs:
    """Long work (imports, downloads) as files the Control Center polls: {id, kind, title, state, progress,
    done_bytes, total_bytes, lines, result, error, user, created_at, started_at, finished_at, payload}."""

    KEEP = 40
    STATES = ("queued", "running", "done", "failed", "cancelled")

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    def _path(self, job_id: str) -> str:
        if not re.match(r"^[a-z0-9-]{6,40}$", job_id or ""):
            raise ValueError("bad job id")
        return f"{JOBS}/{job_id}.json"

    def create(self, kind: str, title: str, payload: dict, user: str | None) -> dict:
        self.ctx.mkdir(JOBS, 0o700)
        job = {"id": time.strftime("%Y%m%d%H%M%S", time.gmtime()) + "-" + uuid.uuid4().hex[:6], "kind": kind,
               "title": title, "state": "queued", "progress": 0.0, "done_bytes": 0, "total_bytes": 0, "lines": [],
               "result": None, "error": None, "user": user, "created_at": stamp(), "started_at": None,
               "finished_at": None, "payload": payload, "cancel": False}
        self.save(job)
        self.prune()
        return job

    def get(self, job_id: str) -> dict | None:
        return self.ctx.read_json(self._path(job_id))

    def save(self, job: dict) -> None:
        self.ctx.write_json(self._path(job["id"]), job, mode=0o600)

    def update(self, job: dict, line: str | None = None, **fields: Any) -> dict:
        fresh = self.get(job["id"]) or job
        if fresh.get("cancel"):
            job["cancel"] = True
        job.update(fields)
        if line:
            job["lines"] = (job.get("lines") or [])[-199:] + [line]
        self.save(job)
        return job

    def all(self) -> list[dict]:
        folder = self.ctx.path(JOBS)
        out = []
        try:
            for p in sorted(folder.glob("*.json"), reverse=True):
                try:
                    out.append(json.loads(p.read_text()))
                except (OSError, ValueError):
                    continue
        except OSError:
            pass
        return out

    def prune(self) -> None:
        done = [j for j in self.all() if j.get("state") in ("done", "failed", "cancelled")]
        for j in done[self.KEEP:]:
            self.ctx.remove(self._path(j["id"]))

    def active(self) -> list[dict]:
        return [j for j in self.all() if j.get("state") in ("queued", "running")]

    @staticmethod
    def public(job: dict, lines: int = 12) -> dict:
        out = {k: job.get(k) for k in ("id", "kind", "title", "state", "progress", "done_bytes", "total_bytes",
                                       "result", "error", "user", "created_at", "started_at", "finished_at")}
        out["lines"] = (job.get("lines") or [])[-lines:]
        return out


# ---------------------------------------------------------------------------------------------------- router
def router_config(models_: dict[str, dict], agents_: dict[str, dict], plan: dict, *, upstreams: dict[str, str],
                  tools: dict[str, str], default: str | None, embedding: str | None,
                  workers: list[dict] | None = None, api_keys: dict[str, str] | None = None,
                  tool_keys: dict[str, str] | None = None) -> dict:
    """routes.json for the router: the models that are ready and whose runtime runs here, the agents whose model is
    there, and the models other AI worker devices serve (S7's ai-devices)."""
    out_models: dict[str, dict] = {}
    for name, m in sorted(models_.items()):
        rt = m.get("runtime")
        if m.get("state") not in (None, "ready") or rt not in upstreams:
            continue
        out_models[name] = {"upstream": upstreams[rt], "model": m.get("served_as") or name, "runtime": rt,
                            "kind": m.get("kind", "chat"), "title": m.get("title") or name, "ctx": m.get("ctx")}
        if api_keys and api_keys.get(rt):
            out_models[name]["api_key"] = api_keys[rt]
    for w in workers or []:
        for wm in w.get("models") or []:
            mid = wm.get("id") if isinstance(wm, dict) else str(wm)
            if not mid or mid in out_models or not w.get("base_url"):
                continue
            out_models[mid] = {"upstream": w["base_url"].rstrip("/"), "model": mid, "runtime": f"worker:{w.get('id')}",
                               "kind": (wm.get("kind") if isinstance(wm, dict) else None) or "chat",
                               "title": f"{mid} on {w.get('name') or w.get('id')}"}
            if w.get("connect"):                       # S7's workers: mutual TLS to the LAN address (router.py)
                out_models[mid].update(connect=w["connect"], tls=w.get("tls") or "workers")
            if w.get("api_key"):
                out_models[mid]["api_key"] = w["api_key"]
    chat = [n for n, m in out_models.items() if m["kind"] == "chat"]
    default = default if default in out_models else (chat[0] if chat else None)
    embed = [n for n, m in out_models.items() if m["kind"] == "embedding"]
    embedding = embedding if embedding in out_models else (embed[0] if embed else None)
    out_agents: dict[str, dict] = {}
    for aid, a in sorted(agents_.items()):
        base = a.get("model") or default
        if base not in out_models or out_models[base]["kind"] != "chat":
            continue
        out_agents[aid] = {"name": a.get("name") or aid, "model": base, "instructions": a.get("instructions") or "",
                           "description": a.get("description") or "",
                           "tools": [{"name": t, "url": tools[t], **({"key": tool_keys[t]} if (tool_keys or {}).get(t)
                                                                      else {})}
                                     for t in a.get("tools") or [] if t in tools]}
    return {"schema": 1, "models": out_models, "agents": out_agents, "default": default, "embedding": embedding}


def router_keys(ctx: Any) -> dict:
    return {"schema": 1, "keys": [{k: rec.get(k) for k in ("id", "owner", "label", "kind", "sha256", "enabled")}
                                  for rec in keys(ctx)]}
