"""Quorate AI packs: a folder (on a USB drive, or on the offline installer) with `quorate-ai-pack.json` and the files
it lists. docs/ai/quorate-ai-pack.md describes the format; docs/ai/quorate-ai-pack.schema.json is its JSON Schema
(this module checks the same rules with the standard library, since jsonschema is not on the target).

  find_packs([mount points])      manifest paths (the drive's top folder, or one folder down)
  load(path)                      the manifest, checked (PackError with every problem)
  summary(doc, folder)            what the Control Center shows before an import
  verify_signature(ctx, manifest, keys_dir)
                                  quorate-ai-pack.json.sig: a detached ECDSA (P-256/P-384) or RSA (>= 3072) signature
                                  over the manifest's bytes, checked with `openssl dgst -sha384 -verify` against the
                                  trusted public keys; the manifest lists the SHA-256 of every file, so the signature
                                  covers them all. FIPS-approved algorithms only, through the system OpenSSL.
  copy_verified(src, dest, sha256, size, root=folder)
                                  copy and hash in one pass; the file gets its name only when the hash matches
  dest_problem(path) / safe_dest(root, path)
                                  every destination a manifest (or the hub's file list) names: a plain relative path
                                  that stays inside the model's (or agent's) folder, with no link or device on the way
                                  (R1-001: the import runs as root)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Callable

MANIFEST = "quorate-ai-pack.json"
SIGNATURE = MANIFEST + ".sig"
FORMAT = "quorate-ai-pack/1"
NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
HF_SOURCE = re.compile(r"^hf://[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*(/[^\s]+)?(@[A-Za-z0-9._-]+)?$")
KINDS = ("chat", "embedding", "rerank", "vision", "speech", "other")
FORMATS = ("gguf", "safetensors", "flm")
RUNTIME_IDS = ("lemonade", "llamacpp", "llamacpp-cuda", "vllm", "vllm-rocm", "npu")
TOOLS = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


class PackError(Exception):
    def __init__(self, message: str, problems: list[str] | None = None) -> None:
        super().__init__(message)
        self.problems = problems or []


# ---------------------------------------------------------------------------------------------------- finding
def find_packs(roots: list[str | Path], depth: int = 2) -> list[Path]:
    """Manifests at the top of each root, or up to `depth - 1` folders down (hidden folders skipped)."""
    found: list[Path] = []
    for root in roots:
        root = Path(root)
        if not root.is_dir():
            continue
        level = [root]
        for _ in range(depth):
            nxt = []
            for folder in level:
                candidate = folder / MANIFEST
                if candidate.is_file() and candidate not in found:
                    found.append(candidate)
                    continue
                try:
                    nxt += sorted(p for p in folder.iterdir() if p.is_dir() and not p.name.startswith((".", "$")))
                except OSError:
                    continue
            level = nxt[:200]
    return found


# ---------------------------------------------------------------------------------------------------- checking
def _safe_rel(path: Any) -> bool:
    if not isinstance(path, str) or not path or path.startswith("/") or "\\" in path or "\x00" in path:
        return False
    return ".." not in path.split("/")


DEST_PART = re.compile(r"^[A-Za-z0-9_+@=-][A-Za-z0-9._+@=-]{0,199}$")


def dest_problem(path: Any) -> str | None:
    """Why `path` cannot be a file's place inside a model's or an agent's folder (None when it can): relative, only
    plain names (letters, digits, . _ - + @ =; no leading dot), no '..', no backslash, NUL or control characters,
    at most 8 folders deep."""
    if not isinstance(path, str) or not path:
        return "is empty"
    if path.startswith("/"):
        return "must not be absolute"
    if "\\" in path or any(ord(c) < 32 or ord(c) == 127 for c in path):
        return "must not contain a backslash or control characters"
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return "must not contain '..', '.' or empty parts"
    if len(parts) > 8 or len(path) > 1024:
        return "is too deep or too long"
    if not all(DEST_PART.match(p) for p in parts):
        return "may only use letters, digits and . _ - + @ = (and not start with a dot)"
    return None


def safe_dest(root: str | Path, rel: str) -> Path:
    """root/rel, or PackError: rel passes dest_problem, nothing between root and the file is a symbolic link or
    anything but a folder, the file itself is absent or a regular file, and the resolved path is inside root."""
    why = dest_problem(rel)
    if why:
        raise PackError(f"The destination {rel!r} {why}: nothing was installed from this file.")
    root = Path(root)
    if root.is_symlink() or (root.exists() and not root.is_dir()):
        raise PackError(f"{root} is not a folder Quorate made: nothing was installed.")
    here = root
    parts = rel.split("/")
    for i, part in enumerate(parts):
        here = here / part
        last = i == len(parts) - 1
        if here.is_symlink():
            raise PackError(f"{rel}: {here.name} is a symbolic link, so the file could end up outside "
                            f"{root.name}: nothing was installed from this file.")
        if here.exists() and not (here.is_file() if last else here.is_dir()):
            raise PackError(f"{rel}: {here.name} is not a {'regular file' if last else 'folder'} (a device, socket "
                            "or something else is in the way): nothing was installed from this file.")
    try:
        inside = os.path.realpath(here).startswith(os.path.realpath(root).rstrip("/") + "/")
    except OSError:
        inside = False
    if not inside:
        raise PackError(f"{rel} leaves its folder: nothing was installed from this file.")
    return here


def _file_problems(where: str, f: dict, allow_hf: bool = True) -> list[str]:
    out = []
    src = f.get("source")
    if not isinstance(src, str):
        return [f"{where}: source is missing"]
    if src.startswith("hf://"):
        if not allow_hf or not HF_SOURCE.match(src):
            out.append(f"{where}: {src!r} is not a usable hf:// source")
    elif not _safe_rel(src):
        out.append(f"{where}: source must be a path inside the pack (no '..', not absolute)")
    if not SHA256.match(str(f.get("sha256", ""))):
        out.append(f"{where}: sha256 must be 64 lower-case hex digits")
    if not isinstance(f.get("size"), int) or isinstance(f.get("size"), bool) or f["size"] < 0:
        out.append(f"{where}: size must be a whole number of bytes")
    return out


def default_dest(f: dict) -> str:
    """Where a file goes in its folder when the manifest gives no `path`: the source's last part (before @rev)."""
    return str(f.get("source", "")).split("@")[0].rstrip("/").rsplit("/", 1)[-1]


def _dest_problems(where: str, f: dict) -> list[str]:
    """The destination of a model file or a knowledge file (its `path`, else the source's last part)."""
    dest = f.get("path") if f.get("path") is not None else default_dest(f)
    why = dest_problem(dest)
    return [f"{where}: path {why} (it must stay inside the model's or agent's folder)"] if why else []


def problems(doc: Any) -> list[str]:
    """Every problem with a manifest (empty when it is fine)."""
    if not isinstance(doc, dict):
        return ["the manifest must be a JSON object"]
    out: list[str] = []
    if doc.get("format") != FORMAT:
        out.append(f"format must be {FORMAT!r}")
    if not NAME.match(str(doc.get("id", ""))):
        out.append("id: lower-case letters, digits, '.', '_' and '-'")
    if not isinstance(doc.get("title", ""), str):
        out.append("title must be text")
    names: set[str] = set()
    models = doc.get("models", [])
    if not isinstance(models, list):
        out.append("models must be a list")
        models = []
    for i, m in enumerate(models):
        where = f"models[{i}]"
        if not isinstance(m, dict):
            out.append(f"{where} must be an object")
            continue
        name = m.get("name", "")
        if not NAME.match(str(name)):
            out.append(f"{where}: name: lower-case letters, digits, '.', '_' and '-'")
        elif name in names:
            out.append(f"{where}: the name {name} is used twice")
        names.add(str(name))
        if m.get("format") not in FORMATS:
            out.append(f"{where}: format is one of {', '.join(FORMATS)}")
        if m.get("kind", "chat") not in KINDS:
            out.append(f"{where}: kind is one of {', '.join(KINDS)}")
        files = m.get("files")
        if files is not None:
            if not isinstance(files, list) or not files:
                out.append(f"{where}: files must be a non-empty list")
            else:
                for j, f in enumerate(files):
                    if not isinstance(f, dict):
                        out.append(f"{where}.files[{j}] must be an object")
                        continue
                    out += _file_problems(f"{where}.files[{j}]", f)
                    out += _dest_problems(f"{where}.files[{j}]", f)
        else:
            out += _file_problems(where, m)
            out += _dest_problems(where, m)
        hints = m.get("runtime") or {}
        if not isinstance(hints, dict):
            out.append(f"{where}: runtime must be an object")
        else:
            bad = [r for r in hints.get("prefer") or [] if r not in RUNTIME_IDS]
            if bad:
                out.append(f"{where}: runtime.prefer: unknown runtime {', '.join(map(str, bad))}")
            if "ctx" in hints and (not isinstance(hints["ctx"], int) or hints["ctx"] < 512):
                out.append(f"{where}: runtime.ctx must be a number of tokens (512 or more)")
            args = hints.get("args") or {}
            if not isinstance(args, dict) or any(not re.match(r"^[a-z][a-z0-9-]{0,40}$", str(k)) for k in args):
                out.append(f"{where}: runtime.args must map option names (like n-gpu-layers) to values")
    agents = doc.get("agents", [])
    if not isinstance(agents, list):
        out.append("agents must be a list")
        agents = []
    for i, a in enumerate(agents):
        where = f"agents[{i}]"
        if not isinstance(a, dict):
            out.append(f"{where} must be an object")
            continue
        if not NAME.match(str(a.get("id", ""))):
            out.append(f"{where}: id: lower-case letters, digits, '.', '_' and '-'")
        if not isinstance(a.get("name"), str) or not a.get("name"):
            out.append(f"{where}: name is needed")
        if not isinstance(a.get("instructions", ""), str):
            out.append(f"{where}: instructions must be text")
        if not all(isinstance(t, str) and TOOLS.match(t) for t in a.get("tools") or []):
            out.append(f"{where}: tools are names like files, web, cipher")
        for j, k in enumerate(a.get("knowledge") or []):
            if not isinstance(k, dict):
                out.append(f"{where}.knowledge[{j}] must be an object")
            else:
                out += _file_problems(f"{where}.knowledge[{j}]", k, allow_hf=False)
                out += _dest_problems(f"{where}.knowledge[{j}]", k)
    for key in ("runtimes", "images", "drivers"):
        items = doc.get(key, [])
        if not isinstance(items, list):
            out.append(f"{key} must be a list")
            continue
        for i, f in enumerate(items):
            if not isinstance(f, dict):
                out.append(f"{key}[{i}] must be an object")
                continue
            out += _file_problems(f"{key}[{i}]", f, allow_hf=False)
            if key == "images" and not re.match(r"^[a-z0-9][a-z0-9._/-]*(:[A-Za-z0-9._-]+)?(@sha256:[0-9a-f]{64})?$",
                                                str(f.get("ref", ""))):
                out.append(f"images[{i}]: ref must be an image name with its tag")
            if key == "runtimes" and f.get("target") not in ("lemonade",):
                out.append(f"runtimes[{i}]: target is 'lemonade' (Lemonade's llama.cpp builds)")
    if not models and not agents and not doc.get("drivers"):
        out.append("the pack has no models, agents or drivers")
    return out


def load(path: str | Path) -> dict:
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise PackError(f"The pack's manifest cannot be read ({exc.strerror or exc}).") from None
    if len(raw) > 4 * 1024 * 1024:
        raise PackError("The manifest is larger than 4 MB; that is not a Quorate AI pack.")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise PackError(f"The manifest is not valid JSON ({exc}).") from None
    found = problems(doc)
    if found:
        raise PackError("The manifest has problems: " + "; ".join(found[:5]) + ("; ..." if len(found) > 5 else ""),
                        found)
    return doc


def model_files(model: dict) -> list[dict]:
    """[{source, sha256, size, path}] of a model (one file, or its `files`); `path` is its name in the model folder."""
    if model.get("files"):
        out = []
        for f in model["files"]:
            out.append({**f, "path": f.get("path") or default_dest(f)})
        return out
    return [{"source": model["source"], "sha256": model["sha256"], "size": model["size"],
             "path": model.get("path") or default_dest(model)}]


def summary(doc: dict, folder: Path) -> dict:
    models = []
    total = 0
    missing = []
    for m in doc.get("models", []):
        files = model_files(m)
        size = sum(int(f["size"]) for f in files)
        total += size
        local = [f for f in files if not str(f["source"]).startswith("hf://")]
        gone = [f["source"] for f in local if not (folder / f["source"]).is_file()]
        missing += gone
        models.append({"name": m["name"], "title": m.get("title") or m["name"], "kind": m.get("kind", "chat"),
                       "format": m["format"], "size": size, "quant": m.get("quant"), "license": m.get("license"),
                       "online": len(local) < len(files), "missing": len(gone)})
    extra = sum(int(f.get("size") or 0) for key in ("runtimes", "images", "drivers") for f in doc.get(key, []))
    return {"id": doc["id"], "title": doc.get("title") or doc["id"], "version": doc.get("version"),
            "publisher": doc.get("publisher"), "created": doc.get("created"), "models": models,
            "agents": [{"id": a["id"], "name": a["name"], "model": a.get("model")} for a in doc.get("agents", [])],
            "runtimes": len(doc.get("runtimes", [])), "images": len(doc.get("images", [])),
            "drivers": len(doc.get("drivers", [])), "size": total + extra, "missing": missing[:10],
            "signed": (folder / SIGNATURE).is_file()}


# ---------------------------------------------------------------------------------------------------- signatures
def key_id(pem: Path) -> str | None:
    """sha256:<hex> of a public key's DER form (the base64 body of its PEM file), the id the Control Center shows."""
    import base64
    try:
        text = Path(pem).read_text()
    except OSError:
        return None
    m = re.search(r"-----BEGIN PUBLIC KEY-----(.*?)-----END PUBLIC KEY-----", text, re.S)
    if not m:
        return None
    try:
        der = base64.b64decode("".join(m.group(1).split()), validate=True)
    except ValueError:
        return None
    return "sha256:" + hashlib.sha256(der).hexdigest()


def trusted_keys(keys_dir: Path) -> list[Path]:
    try:
        return sorted(p for p in Path(keys_dir).glob("*.pem") if p.is_file())
    except OSError:
        return []


def verify_signature(ctx: Any, manifest: Path, keys_dir: Path) -> dict:
    """{"state": "valid" | "invalid" | "unsigned" | "untrusted", "key": file name of the key, "detail"}.

    valid: a trusted key verifies it. invalid: keys are configured and none verifies it (refuse the pack).
    untrusted: signed, but no trusted key is configured. unsigned: no .sig file."""
    sig = Path(manifest).with_name(SIGNATURE)
    if not sig.is_file():
        return {"state": "unsigned", "key": None, "detail": "The pack is not signed."}
    keys = trusted_keys(keys_dir)
    if not keys:
        return {"state": "untrusted", "key": None,
                "detail": "The pack is signed, but this server has no trusted publisher key to check it with."}
    for pem in keys:
        for digest in ("-sha384", "-sha256"):
            proc = ctx.run(["openssl", "dgst", digest, "-verify", str(pem), "-signature", str(sig), str(manifest)],
                           check=False, timeout=60)
            if proc.returncode == 0 and "Verified OK" in (proc.stdout or ""):
                return {"state": "valid", "key": pem.name, "digest": digest[1:],
                        "detail": f"Signed with the trusted key {pem.stem}."}
    return {"state": "invalid", "key": None,
            "detail": "The signature does not match any trusted key: the pack may have been changed."}


# ---------------------------------------------------------------------------------------------------- files
def sha256_file(path: Path, progress: Callable[[int], None] | None = None, chunk: int = 4 << 20) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            digest.update(block)
            if progress:
                progress(len(block))
    return digest.hexdigest()


def copy_verified(src: Path, dest: Path, sha256: str, size: int, *, progress: Callable[[int], None] | None = None,
                  cancelled: Callable[[], bool] | None = None, chunk: int = 4 << 20, mode: int = 0o644,
                  root: str | Path | None = None) -> str:
    """Copy src to dest while hashing; dest appears only when size and SHA-256 match (else PackError). With `root`,
    dest must be a safe place inside it (safe_dest); the copy is written without following links (O_NOFOLLOW)."""
    src, dest = Path(src), Path(dest)
    if root is not None:
        try:
            rel = str(dest.relative_to(root))
        except ValueError:
            raise PackError(f"{dest.name} would be written outside {Path(root).name}: nothing was installed.") \
                from None
        dest = safe_dest(root, rel)
    if src.is_symlink() or not src.is_file():
        raise PackError(f"{src.name} is not on the drive (or is not a regular file).")
    actual = src.stat().st_size
    if actual != size:
        raise PackError(f"{src.name} is {actual} bytes, but the manifest says {size}: the copy on the drive is "
                        "incomplete or different.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if root is not None:
        dest = safe_dest(root, rel)                      # again, now that its folders exist
    if dest.is_file() and not dest.is_symlink() and dest.stat().st_size == size and sha256_file(dest) == sha256:
        if progress:
            progress(size)
        return sha256
    part = dest.with_name(dest.name + ".part")
    if part.is_symlink():
        part.unlink()
    digest = hashlib.sha256()
    try:
        fd = os.open(str(part), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), mode)
        with src.open("rb") as fin, os.fdopen(fd, "wb") as fout:
            os.fchmod(fout.fileno(), mode)
            for block in iter(lambda: fin.read(chunk), b""):
                if cancelled and cancelled():
                    raise PackError("Cancelled.")
                fout.write(block)
                digest.update(block)
                if progress:
                    progress(len(block))
            fout.flush()
            os.fsync(fout.fileno())
    except BaseException:
        try:
            part.unlink()
        except OSError:
            pass
        raise
    got = digest.hexdigest()
    if got != sha256:
        part.unlink()
        raise PackError(f"{src.name}: the SHA-256 does not match the manifest ({got[:12]}... instead of "
                        f"{sha256[:12]}...). Nothing was installed from this file.")
    os.replace(part, dest)
    return got
