"""The machine the layer works on: files under a root, commands through a runner, and a plan mode (--dry-run)
that reads everything for real but changes nothing (every change it would make is listed instead).

Tests give a temporary root and quorate.runner.FakeRunner; nothing on the real machine is read or changed then.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import ssl
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Sequence

from quorate.runner import Runner, completed

MARKERS = ("» ", "! ", "· ")


def stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def http_status(url: str, timeout: float = 8.0, host_header: str | None = None) -> int | None:
    """The HTTP status of a GET (never through a proxy: the address is this machine's own); None when nothing
    answers. HTTPS is not verified (loopback, self-signed)."""
    handlers: list[Any] = [urllib.request.ProxyHandler({})]
    if url.startswith("https://"):
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        handlers.append(urllib.request.HTTPSHandler(context=context))
    opener = urllib.request.build_opener(*handlers)
    request = urllib.request.Request(url, headers={"Host": host_header} if host_header else {})
    try:
        with opener.open(request, timeout=timeout) as resp:
            return int(resp.status)
    except urllib.error.HTTPError as exc:
        return int(exc.code)
    except (urllib.error.URLError, OSError, ValueError):
        return None


def parse_ss(text: str) -> dict[int, list[dict]]:
    """`ss -Hltnp` -> {port: [{"addr", "process"}]} (process empty without root)."""
    out: dict[int, list[dict]] = {}
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        local = next((p for p in parts if re.search(r":\d+$", p) and not p.endswith(":*")), None)
        if local is None:
            continue
        addr, _, port = local.rpartition(":")
        m = re.search(r'users:\(\("([^"]+)"', line)
        out.setdefault(int(port), []).append({"addr": addr.strip("[]") or "*", "process": m.group(1) if m else ""})
    return out


class Host:
    def __init__(self, root: str | Path = "/", runner: Any = None, *, dry_run: bool = False,
                 out: Callable[[str], None] | None = None, http: Callable[..., int | None] | None = None,
                 euid: int | None = None, sleep: Callable[[float], None] | None = None) -> None:
        self.root = Path(root)
        self.runner = runner or Runner()
        self.dry_run = dry_run
        self.lines: list[str] = []
        self.planned: list[str] = []            # what --dry-run would have done
        self._out = out or (lambda line: print(line, flush=True))
        self.http = http or http_status
        self.euid = os.geteuid() if euid is None else euid
        self.sleep = sleep or time.sleep

    # ------------------------------------------------------------------------------------------ output
    def _emit(self, line: str) -> None:
        self.lines.append(line)
        self._out(line)

    def say(self, text: str) -> None:
        self._emit(text if text.startswith(MARKERS) else f"» {text}")

    def warn(self, text: str) -> None:
        self._emit(text if text.startswith("! ") else f"! {text}")

    def detail(self, text: str) -> None:
        self._emit(text if text.startswith("· ") else f"· {text}")

    def plan(self, text: str) -> None:
        self.planned.append(text)
        self._emit(f"· would {text}")

    # ------------------------------------------------------------------------------------------ files
    def path(self, path: str | Path) -> Path:
        path = Path(path)
        if not path.is_absolute():
            raise ValueError(f"needs an absolute path, not {path}")
        return path if str(self.root) == "/" else self.root / str(path).lstrip("/")

    def exists(self, path: str | Path) -> bool:
        return self.path(path).exists() or self.path(path).is_symlink()

    def read_file(self, path: str | Path, default: str | None = None) -> str | None:
        try:
            return self.path(path).read_text(errors="replace")
        except OSError:
            return default

    def read_bytes(self, path: str | Path) -> bytes | None:
        try:
            return self.path(path).read_bytes()
        except OSError:
            return None

    def read_json(self, path: str | Path, default: Any = None) -> Any:
        text = self.read_file(path)
        if text is None:
            return default
        try:
            return json.loads(text)
        except ValueError:
            return default

    def write_file(self, path: str | Path, data: str | bytes, mode: int = 0o644, *, backup: bool = True,
                   owner: tuple[int, int] | None = None, what: str | None = None) -> str | None:
        """Write (atomically, mode from the start) when different. Returns the backup's path when a different file
        was replaced and kept, else None. In plan mode: says what would change."""
        real = self.path(path)
        raw = data.encode() if isinstance(data, str) else data
        old = self.read_bytes(path)
        if old == raw:
            return None
        if self.dry_run:
            self.plan(f"write {path}" + (f" ({what})" if what else ""))
            return None
        kept = None
        if old is not None and backup:
            kept = f"{path}.quorate-{stamp()}.bak"
            shutil.copy2(real, self.path(kept))
        real.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=f".{real.name}.", suffix=".quorate-new", dir=str(real.parent))
        try:
            os.fchmod(fd, mode)
            with os.fdopen(fd, "wb") as fh:
                fh.write(raw)
            if owner and self.euid == 0 and str(self.root) == "/":
                os.chown(tmp, *owner)
            os.replace(tmp, real)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return kept

    def write_json(self, path: str | Path, data: Any, mode: int = 0o644) -> None:
        self.write_file(path, json.dumps(data, indent=2, sort_keys=True) + "\n", mode, backup=False)

    def mkdir(self, path: str | Path, mode: int = 0o755) -> None:
        real = self.path(path)
        if real.is_dir():
            return
        if self.dry_run:
            self.plan(f"make the folder {path}")
            return
        real.mkdir(parents=True, exist_ok=True)
        os.chmod(real, mode)

    def remove(self, path: str | Path) -> bool:
        real = self.path(path)
        if not (real.is_file() or real.is_symlink()):
            return False
        if self.dry_run:
            self.plan(f"remove {path}")
            return True
        real.unlink()
        return True

    def prune(self, folder: str | Path) -> None:
        """Remove empty folders under (and including) folder."""
        real = self.path(folder)
        if not real.is_dir() or self.dry_run:
            return
        for sub in sorted((p for p in real.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
            if not any(sub.iterdir()):
                sub.rmdir()
        if not any(real.iterdir()):
            real.rmdir()

    def symlink(self, target: str, path: str | Path) -> None:
        real = self.path(path)
        if real.is_symlink() and os.readlink(real) == target:
            return
        if self.dry_run:
            self.plan(f"link {path} -> {target}")
            return
        real.parent.mkdir(parents=True, exist_ok=True)
        if real.is_symlink() or real.exists():
            real.unlink()
        os.symlink(target, real)

    def copy(self, source: str | Path, dest: str | Path, mode: int | None = None) -> None:
        src = self.path(source)
        data = src.read_bytes()
        self.write_file(dest, data, mode if mode is not None else (src.stat().st_mode & 0o777), backup=True)

    def owner_of(self, path: str | Path) -> tuple[int, int] | None:
        try:
            st = self.path(path).stat()
        except OSError:
            return None
        return st.st_uid, st.st_gid

    def user_name(self, uid: int) -> str | None:
        for line in (self.read_file("/etc/passwd") or "").splitlines():
            parts = line.split(":")
            if len(parts) >= 3 and parts[2] == str(uid):
                return parts[0]
        return None

    # ------------------------------------------------------------------------------------------ commands
    def which(self, name: str) -> str | None:
        return self.runner.which(name)

    def run(self, cmd: Sequence[str], *, change: bool = False, check: bool = False, input: str | None = None,
            timeout: float | None = 600, env: dict | None = None, cwd: str | None = None) -> Any:
        """Run a command. change=True: it changes the system, so plan mode only lists it."""
        cmd = [str(c) for c in cmd]
        if change and self.dry_run:
            self.plan(f"run {shlex.join(cmd)}")
            return completed(cmd, 0, "", "")
        full_env = None
        if env:
            full_env = dict(os.environ)
            full_env.update(env)
        try:
            proc = self.runner.run(cmd, input=input, timeout=timeout, env=full_env, cwd=cwd)
        except subprocess.TimeoutExpired:
            proc = completed(cmd, 124, "", f"{cmd[0]} took longer than {timeout} s")
        if check and proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
            raise LayerError(f"{' '.join(cmd[:3])} failed: {' / '.join(tail) or f'exit {proc.returncode}'}")
        return proc

    def stream(self, cmd: Sequence[str], *, prefix: str = "· ", change: bool = True, env: dict | None = None,
               cwd: str | None = None) -> int:
        cmd = [str(c) for c in cmd]
        if change and self.dry_run:
            self.plan(f"run {shlex.join(cmd)}")
            return 0
        full_env = None
        if env:
            full_env = dict(os.environ)
            full_env.update(env)
        return self.runner.stream(cmd, lambda line: self._emit(prefix + line), env=full_env, cwd=cwd)

    def systemctl(self, *args: str, change: bool = True) -> Any:
        return self.run(["systemctl", *args], change=change, timeout=300)

    def unit_active(self, unit: str) -> bool:
        return (self.run(["systemctl", "is-active", unit], timeout=20).stdout or "").strip() == "active"

    def unit_enabled(self, unit: str) -> bool:
        return (self.run(["systemctl", "is-enabled", unit], timeout=20).stdout or "").strip() == "enabled"

    def listening(self) -> dict[int, list[dict]]:
        return parse_ss(self.run(["ss", "-Hltnp"], timeout=20).stdout or "")


class LayerError(Exception):
    """A problem in plain words: the layer stops and says it."""
