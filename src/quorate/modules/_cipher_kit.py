"""CIPHER inside Quorate: the parts of the cipher module that need no Module class (the file name starts with "_", so
the engine does not load it as a module). docs/decisions/cipher.md says why each thing is done this way.

  Kit.open(path)                a CIPHER kit (the release zip, or an unpacked CIPHER folder): its version, checked
  kit.install(target)           a fresh /srv/cipher from the kit (refused when the folder holds anything else)
  env_put(text, key, value)     CIPHER's .env, one setting changed the way CIPHER's own kit_env_put does it
  user_compose(...)             docker-compose.user.yml: what Quorate adds to CIPHER without changing CIPHER's files
  Redactor                      every line of CIPHER's output passes it: no setup code or password reaches a log
  CAPTURE_SCRIPT / capture_*    a capture-station account in CIPHER (run inside cipher-api, stdin only)

CIPHER (SEVA Innovations) is proprietary: nothing of it is copied into this repository. Its scripts run from the
installed kit, unchanged.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import time
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

# ----------------------------------------------------------------------------------------------------- places
CIPHER_DIR = "/srv/cipher"                         # the installed kit (its folder name is CIPHER's compose project)
KIT_DIR = "/usr/share/quorate/cipher"              # the kit the quorate-cipher package brings (CIPHER-<ver>.zip)
STATE_FILE = "/var/lib/quorate/cipher.json"        # non-secret state (0600): versions, GPU the images were built for
UPDATE_REQUEST = "/var/lib/quorate/cipher-update.json"
UPDATE_LOG = "/var/log/quorate/cipher-update.log"  # CIPHER's update output, every line redacted (0600)
UPDATE_LOCK = "/run/quorate/cipher-update.lock"
UPDATE_UNIT = "quorate-cipher-update"
START_SCRIPT = "scripts/linux-amd64.sh"            # CIPHER's Linux start script (also arm64 NVIDIA: DGX Spark, GB10)
USER_COMPOSE = "docker-compose.user.yml"           # CIPHER's own hook for local compose additions (never replaced)
HTTP_BIND = "127.0.0.1:8190"                       # cipher-proxy on loopback only (blueprint 3.5: CIPHER 8190-8199)
UPSTREAM = "http://127.0.0.1:8190"
ROUTE = "cipher"                                   # https://cipher.<domain> through the Quorate gateway
WEBRTC_PORT = 8189                                 # MediaMTX advertises it to browsers; it cannot move
GOPRO_PORT = 1935
QUORATE_MARK = "# Made by Quorate Setup (the cipher module)"
HEAL_LABEL = "com.quorate.heal"                    # Quorate Heal leaves containers with this label to their owner

REQUIRED = ("VERSION", "docker-compose.yml", ".env.example", START_SCRIPT, "scripts/kit-lib.sh",
            "scripts/gen-secrets.sh")
VERSION_RE = re.compile(r"^[0-9]+(\.[0-9]+){1,3}([-+][0-9A-Za-z.-]+)?$")
# What CIPHER's own update never copies (kit-lib.sh KIT_UPDATE_SKIP_TOP): secrets, data, local state.
SKIP_TOP = {".env", "local_recordings", "backups", "certs", "ai-state", "cipher-hf-cache", "llm-models", "llm-import",
            ".cipher-built-gpu", ".cipher-built-version", ".cipher-update", ".cipher-kit-files", ".git", "tmp",
            "temp", "PASSWORDS.txt", "logs", "local-changes", ".cipher-env-defaults", ".cipher-images",
            USER_COMPOSE}
SKIP_ANY = {".git", "__pycache__", "node_modules", ".pytest_cache", ".mypy_cache", ".ruff_cache", "__MACOSX"}
# The containers CIPHER's docker-compose.yml names (container_name), for docker inspect.
CONTAINERS = ("cipher-db", "cipher-redis", "cipher-ingest", "cipher-mediamtx", "cipher-ollama", "cipher-api",
              "cipher-worker", "cipher-worker-audio", "cipher-frontend", "cipher-proxy")
MUST_BE_UP = ("cipher-db", "cipher-api", "cipher-proxy")
ENV_VALUE = re.compile(r"^[A-Za-z0-9!%*+,./:;=?@^_~-]*$")      # CIPHER's kit_env_put takes nothing else


class KitError(Exception):
    """A kit that cannot be used, in plain words."""


def version_tuple(text: str) -> tuple:
    """"0.20.1" -> (0, 20, 1, 0); suffixes ignored (CIPHER's kit_version_cmp)."""
    core = re.split(r"[-+]", text or "", maxsplit=1)[0]
    parts = []
    for p in core.split(".")[:4]:
        m = re.match(r"\d+", p)
        parts.append(int(m.group(0)) if m else 0)
    return tuple(parts + [0] * (4 - len(parts)))


def newer(a: str | None, b: str | None) -> bool:
    """Is version a newer than b? (no b: yes)"""
    if not a:
        return False
    if not b:
        return True
    return version_tuple(a) > version_tuple(b)


def read_version(text: str | None) -> str | None:
    line = (text or "").replace("﻿", "").strip().splitlines()[:1]
    value = line[0].strip() if line else ""
    return value if VERSION_RE.match(value) else None


# --------------------------------------------------------------------------------------------------- the kit
class Kit:
    """A CIPHER kit: the release zip (CIPHER-<version>.zip, one CIPHER/ folder inside) or an unpacked folder."""

    def __init__(self, path: Path, kind: str, prefix: str, version: str) -> None:
        self.path = Path(path)
        self.kind = kind            # "zip" | "dir"
        self.prefix = prefix        # the kit's folder inside the zip ("CIPHER/"), or "" for a folder
        self.version = version

    def __repr__(self) -> str:
        return f"<CIPHER kit {self.version} {self.path}>"

    @classmethod
    def open(cls, path: str | Path) -> Kit:
        p = Path(path)
        if p.is_dir():
            root = find_kit_root(p)
            if root is None:
                raise KitError(f"{p} is not a CIPHER kit: no folder in it has {', '.join(REQUIRED[:4])}.")
            version = read_version((root / "VERSION").read_text(errors="replace"))
            if not version:
                raise KitError(f"The VERSION file in {root} holds no version number.")
            return cls(root, "dir", "", version)
        if not p.is_file():
            raise KitError(f"There is no file or folder {p}.")
        try:
            zf = zipfile.ZipFile(p)
        except (zipfile.BadZipFile, OSError) as exc:
            raise KitError(f"{p.name} is not a zip file CIPHER can come from ({exc}).") from exc
        with zf:
            names = zf.namelist()
            for name in names:
                if not safe_member(name):
                    raise KitError(f"{p.name} holds a file outside its folder ({name!r}); it is not used.")
            prefix = zip_prefix(names)
            if prefix is None:
                raise KitError(f"{p.name} is not a CIPHER kit: it has no folder with {', '.join(REQUIRED[:4])}.")
            try:
                version = read_version(zf.read(prefix + "VERSION").decode("utf-8", "replace"))
            except KeyError:
                version = None
            if not version:
                raise KitError(f"The VERSION file in {p.name} holds no version number.")
        return cls(p, "zip", prefix, version)

    def files(self) -> list[str]:
        """The kit's files, relative to its folder (what an install copies)."""
        out = []
        if self.kind == "zip":
            with zipfile.ZipFile(self.path) as zf:
                for info in zf.infolist():
                    rel = info.filename[len(self.prefix):]
                    if info.filename.startswith(self.prefix) and rel and not info.is_dir() and wanted(rel):
                        out.append(rel)
        else:
            for f in sorted(self.path.rglob("*")):
                rel = f.relative_to(self.path).as_posix()
                if f.is_file() and not f.is_symlink() and wanted(rel):
                    out.append(rel)
        return out

    def install(self, target: Path) -> int:
        """Copy the kit into `target` (a new or empty folder); the number of files. Unix modes of the zip are
        kept; scripts run with bash/sh anyway."""
        target = Path(target)
        if target.exists() and any(target.iterdir()):
            raise KitError(f"{target} is not empty, so CIPHER is not put there (nothing in it was changed).")
        staging = target.parent / f".{target.name}-new-{os.getpid()}"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, mode=0o750)
        count = 0
        try:
            if self.kind == "zip":
                with zipfile.ZipFile(self.path) as zf:
                    for info in zf.infolist():
                        rel = info.filename[len(self.prefix):]
                        if not info.filename.startswith(self.prefix) or not rel or info.is_dir() or not wanted(rel):
                            continue
                        mode = (info.external_attr >> 16) & 0o777
                        if stat.S_ISLNK(info.external_attr >> 16):
                            continue                                    # never a link out of the folder
                        dest = staging / rel
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        with zf.open(info) as src, open(dest, "wb") as out:
                            shutil.copyfileobj(src, out)
                        os.chmod(dest, (mode or 0o644) & 0o755 | 0o600)
                        count += 1
            else:
                for rel in self.files():
                    dest = staging / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(self.path / rel, dest)
                    count += 1
            if target.exists():
                target.rmdir()
            staging.rename(target)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        os.chmod(target, 0o750)
        return count


def safe_member(name: str) -> bool:
    p = PurePosixPath(name)
    return not (p.is_absolute() or ".." in p.parts or name.startswith("\\") or ":" in (p.parts[0] if p.parts else ""))


def zip_prefix(names: Iterable[str]) -> str | None:
    """The folder in a kit zip that is the kit ("" when the zip holds the kit's files at its top)."""
    names = set(names)
    candidates = sorted({n[: -len("VERSION")] for n in names if n == "VERSION" or n.endswith("/VERSION")},
                        key=lambda x: (x.count("/"), x))
    for prefix in candidates:
        if prefix.count("/") > 3:
            continue
        if all(prefix + r in names for r in REQUIRED):
            return prefix
    return None


def find_kit_root(folder: Path, depth: int = 3) -> Path | None:
    """The CIPHER kit in a folder: the folder itself, or the one kit folder up to three levels below."""
    level = [Path(folder)]
    for _ in range(depth + 1):
        found = [d for d in level if all((d / r).is_file() for r in REQUIRED)]
        if len(found) == 1:
            return found[0]
        if found:
            return None
        level = [c for d in level for c in sorted(d.iterdir()) if c.is_dir() and not c.is_symlink()
                 and c.name not in SKIP_ANY | {".cipher-update"}][:200]
        if not level:
            break
    return None


def wanted(rel: str) -> bool:
    parts = rel.split("/")
    if parts[0] in SKIP_TOP or (parts[0].startswith(".env") and parts[0] != ".env.example"):
        return False
    return not any(p in SKIP_ANY for p in parts)


def is_installed(folder: Path) -> bool:
    folder = Path(folder)
    return all((folder / r).is_file() for r in ("VERSION", "docker-compose.yml", START_SCRIPT))


def packaged_kits(kit_dir: Path) -> list[Path]:
    """The kits the quorate-cipher package installed, newest version first."""
    try:
        files = [p for p in Path(kit_dir).iterdir() if p.name.startswith("CIPHER") and (p.suffix == ".zip" or p.is_dir())]
    except OSError:
        return []
    def key(p: Path) -> tuple:
        m = re.search(r"(\d+(?:\.\d+){1,3})", p.name)
        return version_tuple(m.group(1)) if m else (0, 0, 0, 0)
    return sorted(files, key=key, reverse=True)


# ------------------------------------------------------------------------------------------------- its .env
def env_get(text: str, key: str) -> str:
    """The value of the last active KEY= line (CIPHER's kit_env_get: CR, quotes and a trailing comment dropped)."""
    value = ""
    for line in (text or "").replace("﻿", "").splitlines():
        m = re.match(rf"^\s*{re.escape(key)}\s*=\s*(.*)$", line.rstrip("\r"))
        if m:
            v = m.group(1).strip()
            if v[:1] in ("'", '"') and v[-1:] == v[:1] and len(v) >= 2:
                v = v[1:-1]
            else:
                v = re.sub(r"\s+#.*$", "", v)
            value = v
    return value


def env_put(text: str, key: str, value: str) -> str:
    """KEY=VALUE: every active line of KEY replaced, else its first commented line (# KEY=...), else added at the
    end - what CIPHER's kit_env_put does, so CIPHER reads the same value. Only plain values (no spaces, quotes, $, #
    or line breaks), as CIPHER requires."""
    if not ENV_VALUE.match(value):
        raise ValueError(f"{key}: not a value CIPHER's .env can hold")
    lines = (text or "").splitlines()
    active = [i for i, l in enumerate(lines) if re.match(rf"^\s*{re.escape(key)}\s*=", l)]
    if active:
        lines[active[0]] = f"{key}={value}"
        for i in reversed(active[1:]):
            del lines[i]
    else:
        commented = next((i for i, l in enumerate(lines) if re.match(rf"^#\s*{re.escape(key)}\s*=", l)), None)
        if commented is not None:
            lines[commented] = f"{key}={value}"
        else:
            lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


def env_apply(text: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        text = env_put(text, key, value)
    return text


# --------------------------------------------------------------------------------- docker-compose.user.yml
def compose_services(compose_text: str) -> list[str]:
    """The service names of a compose file (top-level `services:`; two-space indented names)."""
    out, inside = [], False
    for line in (compose_text or "").splitlines():
        if re.match(r"^services:\s*$", line):
            inside = True
            continue
        if inside and re.match(r"^\S", line) and not line.startswith("#"):
            inside = False
        m = re.match(r"^  ([A-Za-z0-9][A-Za-z0-9_.-]*):\s*(#.*)?$", line) if inside else None
        if m:
            out.append(m.group(1))
    return out


AI_CLIENTS = ("cipher-api", "cipher-worker", "cipher-worker-audio")    # what calls LEMONADE_URL (CIPHER's compose)
AI_NETWORK = "quorate"


def user_compose(services: list[str], *, live_video: bool, ai_network: bool = False) -> str:
    """docker-compose.user.yml (CIPHER merges it last, and its updates never replace it): a label on every CIPHER
    container, so Quorate Heal leaves them to CIPHER's own self-repair; with live video off, MediaMTX's WebRTC port
    on loopback only (the GoPro port follows GOPRO_RTMP_BIND in .env); with ai_network, the containers that call
    Lemonade also join Quorate's Docker network, where Quorate's Lemonade Server answers (http://ai-lemonade:13305)."""
    out = [f"{QUORATE_MARK}: written again on every Apply - do not edit it here.",
           "# CIPHER merges this file last (scripts/linux-amd64.sh) and its updates never replace it. Remove the first",
           "# line to keep your own version (then Quorate leaves the file alone and says so).",
           "services:"]
    for name in services:
        out += [f"  {name}:", "    labels:", f"      {HEAL_LABEL}: cipher", "      com.quorate.module: cipher"]
        if ai_network and name in AI_CLIENTS:
            out += ["    networks:", "      default: {}", f"      {AI_NETWORK}: {{}}"]
        if name == "mediamtx" and not live_video:
            out += ["    # Live video over WebRTC is off: its port answers on this machine only.",
                    "    ports: !override",
                    '      - "${GOPRO_RTMP_BIND:-127.0.0.1}:${GOPRO_RTMP_PORT:-1935}:1935"',
                    f'      - "127.0.0.1:{WEBRTC_PORT}:{WEBRTC_PORT}/udp"',
                    f'      - "127.0.0.1:{WEBRTC_PORT}:{WEBRTC_PORT}/tcp"']
    if ai_network and any(n in AI_CLIENTS for n in services):
        out += ["networks:", f"  {AI_NETWORK}:", "    external: true"]
    return "\n".join(out) + "\n"


def is_quorate_file(text: str | None) -> bool:
    return bool(text) and text.startswith(QUORATE_MARK)


# --------------------------------------------------------------------------------------------- the hardware
def nvidia_usable(exists, docker_info: str) -> bool:
    """Can Docker hand an NVIDIA GPU to containers here? (the NVIDIA runtime, or an NVIDIA CDI spec)"""
    if "nvidia" in (docker_info or "").lower():
        return True
    return any(exists(p) for p in ("/etc/cdi/nvidia.yaml", "/etc/cdi/nvidia.json", "/var/run/cdi/nvidia.yaml",
                                   "/var/run/cdi/nvidia.json"))


def gpu_mode(profile: str, want: str, nvidia_ok: bool) -> str:
    """CIPHER_GPU: nvidia on an NVIDIA machine whose Docker can use the GPU, else cpu. AMD machines run CIPHER's
    containers on the processor: CIPHER's AMD acceleration is Lemonade Server on the host (Quorate's AI module),
    reached through LEMONADE_URL - CIPHER_GPU=amd would only make CIPHER try to install Lemonade by itself."""
    if want == "cpu":
        return "cpu"
    if profile in ("nvidia", "nvidia-gb10") and nvidia_ok:
        return "nvidia"
    return "cpu"


def lemonade_url(info: Any) -> str | None:
    """LEMONADE_URL for CIPHER's containers from what Quorate's AI module says about its Lemonade Server, or None
    when it has none. The containers reach the host as host.docker.internal (docker-compose.yml extra_hosts)."""
    if not isinstance(info, dict):
        return None
    url = info.get("lemonade_url") or (info.get("url") if str(info.get("engine", "")).lower() == "lemonade" else None)
    if not url or not isinstance(url, str):
        return None
    m = re.match(r"^(https?)://([^/:]+|\[[0-9a-fA-F:]+\])(?::(\d+))?(/.*)?$", url.strip())
    if not m:
        return None
    scheme, host, port = m.group(1), m.group(2), m.group(3)
    if host in ("127.0.0.1", "localhost", "0.0.0.0", "[::1]"):
        host = "host.docker.internal"
    return f"{scheme}://{host}" + (f":{port}" if port else "")


# ------------------------------------------------------------------------------------------- no secret leaks
PASSPHRASE = re.compile(r"\b[A-Za-z0-9]{4}(?:-[A-Za-z0-9]{4}){3}\b")
LONG_HEX = re.compile(r"\b[0-9a-fA-F]{32,}\b")
LABELLED = re.compile(r"(?i)\b(password|setup code|secret|token|api[_ ]?key)(\s*[:=]\s*)(\S+)")
HIDDEN = "(hidden: shown in the Control Center)"


class Redactor:
    """Every line of CIPHER's output goes through this before anyone sees or logs it: the setup code, passwords
    (XXXX-XXXX-XXXX-XXXX), long hex secrets and labelled values are replaced. Known values (read from the kit's
    .env) are replaced wherever they appear."""

    def __init__(self, known: Iterable[str] = ()) -> None:
        self.known = sorted({k for k in known if k and len(k) >= 6}, key=len, reverse=True)

    def add(self, *values: str) -> None:
        self.known = sorted(set(self.known) | {v for v in values if v and len(v) >= 6}, key=len, reverse=True)

    def __call__(self, line: str) -> str:
        for value in self.known:
            if value in line:
                line = line.replace(value, HIDDEN)
        line = PASSPHRASE.sub(HIDDEN, line)
        line = LONG_HEX.sub("(hidden)", line)

        def label(m: re.Match) -> str:
            v = m.group(3)
            if v.startswith("(hidden") or v.lower() in ("not", "none", "-", "is", "was", "the", "and", "in"):
                return m.group(0)
            return m.group(1) + m.group(2) + HIDDEN
        return LABELLED.sub(label, line)


def known_secrets(env_text: str) -> list[str]:
    """The values in CIPHER's .env that must never be shown in a log."""
    keys = ("CIPHER_SETUP_CODE", "INITIAL_ADMIN_PASSWORD", "POSTGRES_PASSWORD", "JWT_SECRET", "INGEST_SHARED_SECRET",
            "MEDIAMTX_SERVICE_PASSWORD", "LLM_API_KEY", "LEMONADE_API_KEY", "CAPTION_FEED_TOKEN")
    return [v for v in (env_get(env_text, k) for k in keys) if v and v not in ("change-me", "cipher", "changeme")]


# ------------------------------------------------------------------------------------ capture-station accounts
CAPTURE_PREFIX = "capture-"
USERNAME = re.compile(r"^[a-z0-9](?:[a-z0-9._@+-]{0,62}[a-z0-9])$")      # CIPHER's api/schemas/users.py rule
LEAST_ROLE = "operator"    # the least of CIPHER's roles that may start and stop a recording (api/deps.py)


def capture_username(name: str) -> str:
    """A CIPHER account name for a capture station: "Room 2 camera" -> "capture-room-2-camera"."""
    slug = re.sub(r"[^a-z0-9._@+-]+", "-", (name or "").strip().lower()).strip("-._@+")
    if not slug:
        raise ValueError("Give the capture station a name (letters or digits).")
    user = slug if slug.startswith(CAPTURE_PREFIX) else CAPTURE_PREFIX + slug
    user = user[:64].rstrip("-._@+")
    if not USERNAME.match(user):
        raise ValueError(f"{name!r} does not make a usable CIPHER account name.")
    return user


# Runs inside the cipher-api container (python3 - , the script on stdin, nothing secret on any command line). It uses
# CIPHER's own code the way api/cli.py reset-password and api/routers/users.py create_user do. CIPHER has no command
# for this yet (docs/decisions/cipher.md, "What CIPHER should add"); the password comes back on stdout only.
CAPTURE_SCRIPT = r'''
import json, sys
from types import SimpleNamespace
ARGS = json.loads(__ARGS__)
real = sys.stdout
sys.stdout = sys.stderr
res = {"ok": False, "code": "error", "error": "nothing done"}
try:
    from api.database import SessionLocal
    from api.models import User, UserRole
    from api.schemas.users import normalize_username
    from api.services import audit, login_throttle
    actor = SimpleNamespace(username="quorate", user_id=None)
    name = normalize_username(ARGS["username"])
    with SessionLocal() as db:
        row = db.query(User).filter(User.username == name).first()
        if ARGS["do"] == "add":
            from api.cli import new_passphrase
            from api.services.passwords import hash_password
            if row is not None:
                res = {"ok": False, "code": "exists", "username": name}
            else:
                role = UserRole(ARGS["role"])
                password = new_passphrase()
                row = User(username=name, password_hash=hash_password(password), role=role, is_active=True)
                db.add(row)
                db.commit()
                db.refresh(row)
                login_throttle.clear_user(db, row.username)
                res = {"ok": True, "username": name, "role": role.value, "id": str(row.id), "password": password}
        elif ARGS["do"] == "remove":
            from api.deps import bump_token_version
            if row is None:
                res = {"ok": True, "code": "gone", "username": name}
            else:
                row.is_active = False
                bump_token_version(db, row.id)
                db.commit()
                res = {"ok": True, "username": name, "id": str(row.id), "code": "switched-off"}
    if res.get("ok") and res.get("id"):
        what = "user.create" if ARGS["do"] == "add" else "user.update"
        detail = {"username": name, "via": "Quorate Control Center (capture station login)"}
        if ARGS["do"] == "add":
            detail.update(role=res["role"], expires_at=None, restricted_recordings=False)
        else:
            detail.update(fields=["is_active"], revoked=True)
        audit.record(what, target_type="user", target_id=res["id"], detail=detail, actor=actor)
except Exception as exc:
    res = {"ok": False, "code": "error", "error": "%s: %s" % (type(exc).__name__, exc)}
real.write("QUORATE-RESULT " + json.dumps(res) + "\n")
real.flush()
'''


def capture_script(do: str, username: str, role: str = LEAST_ROLE) -> str:
    args = json.dumps({"do": do, "username": username, "role": role})
    return CAPTURE_SCRIPT.replace("__ARGS__", json.dumps(args))


def capture_result(stdout: str) -> dict:
    for line in reversed((stdout or "").splitlines()):
        if line.startswith("QUORATE-RESULT "):
            try:
                data = json.loads(line[len("QUORATE-RESULT "):])
            except ValueError:
                break
            if isinstance(data, dict):
                return data
    return {"ok": False, "code": "error", "error": "CIPHER did not answer"}


# -------------------------------------------------------------------------------------------- update output
def append_log(path: Path, line: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a") as fh:
        fh.write(f"{time.strftime('%H:%M:%S')} {line}\n")


def read_log(path: Path, offset: int = 0, limit: int = 400) -> tuple[list[str], int]:
    """(lines from line `offset` on, the next offset)."""
    try:
        lines = Path(path).read_text(errors="replace").splitlines()
    except OSError:
        return [], 0
    offset = max(0, min(int(offset or 0), len(lines)))
    chunk = lines[offset:offset + limit]
    return chunk, offset + len(chunk)
