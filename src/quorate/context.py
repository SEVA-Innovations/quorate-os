"""The context a module is given (blueprint 3.2): `ctx`.

Everything a module does to the system goes through ctx, so the same code runs for real and in a dry run:

  ctx.say("Made the media stack")      prints "» Made the media stack"   (a step)
  ctx.warn("The disk is not there")    prints "! The disk is not there"  (a problem, not fatal)
  ctx.detail("3 images loaded")        prints "· 3 images loaded"        (a detail)
  ctx.run(["systemctl", "restart", "smb"])           raises SetupError when it fails (check=False returns it)
  ctx.stream(["docker", "compose", "up", "-d"])      passes the output on as "· " lines, returns the exit code
  ctx.path("/etc/samba/smb.conf")      the path under ctx.root (a temporary folder in a dry run)
  ctx.write_file(path, text, mode)     writes when different, keeps <file>.quorate-<time>.bak, True if it changed
  ctx.secrets.get_or_create("share-password", 24)     root-only 0600 store in /etc/quorate/secrets
  ctx.config                           this module's saved choices (never passwords)
  ctx.stacks / ctx.gateway / ctx.firewall / ctx.identity     the shared services
  ctx.fqdn("jellyfin")                 "jellyfin.quorate.home.arpa"

Context.dry(tmp_path) makes one for tests: FakeRunner (records commands), temporary root, chosen edition.
"""

from __future__ import annotations

import copy
import grp
import json
import os
import pwd
import re
import secrets as _secrets
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Sequence

from quorate import paths
from quorate.errors import SetupError
from quorate.platform import DEFAULT_EDITION, Platform
from quorate.runner import FakeRunner, Runner

MARKERS = ("» ", "! ", "· ")


def stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


# ------------------------------------------------------------------------------------------------------- secrets
class Secrets:
    """Secrets made on this machine: one file per secret in /etc/quorate/secrets (0700), each 0600, root only.

    Names: lower-case letters, digits, '.', '_' and '-' (e.g. "stacks.games.romm_db_password"). Values are one
    line. Nothing here is ever printed, logged, put on a command line or into setup.json."""

    NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,119}$")

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx

    @property
    def directory(self) -> Path:
        return self.ctx.path(paths.SECRETS_DIR)

    def _file(self, name: str) -> Path:
        if not self.NAME.match(name or ""):
            raise SetupError(f"Bad secret name {name!r} (a bug in Quorate)")
        return self.directory / name

    def get(self, name: str) -> str | None:
        try:
            return self._file(name).read_text().rstrip("\n")
        except OSError:
            return None

    def exists(self, name: str) -> bool:
        return self._file(name).is_file()

    def set(self, name: str, value: str) -> None:
        if "\n" in value:
            raise SetupError("A secret must be one line.")
        if self.get(name) == value:
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        os.chmod(self.directory, 0o700)
        _atomic_write(self._file(name), value + "\n", 0o600)

    def get_or_create(self, name: str, nbytes: int = 24, kind: str = "hex") -> str:
        """The secret, made the first time (hex: 2*nbytes characters; urlsafe: about 1.3*nbytes)."""
        value = self.get(name)
        if value:
            return value
        value = _secrets.token_urlsafe(nbytes) if kind == "urlsafe" else _secrets.token_hex(nbytes)
        self.set(name, value)
        return value

    def delete(self, name: str) -> bool:
        try:
            self._file(name).unlink()
            return True
        except OSError:
            return False

    def names(self) -> list[str]:
        try:
            return sorted(p.name for p in self.directory.iterdir() if p.is_file())
        except OSError:
            return []


# --------------------------------------------------------------------------------------------- the saved choices
class Store:
    """/etc/quorate/setup.json: {"version", "user", "applied_at", "modules": {id: choices}, "state": {id: {...}}}.

    "modules" holds each module's choices without passwords; "state" is the engine's bookkeeping (enabled,
    applied_at, ok, error). A Quorate 1 file (flat keys) is read as the matching modules."""

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx
        self._data: dict | None = None

    @property
    def data(self) -> dict:
        if self._data is None:
            raw = self.ctx.read_json(paths.SETUP_JSON, {})
            if not isinstance(raw, dict):
                raw = {}
            if "modules" not in raw and raw:
                from quorate import legacy
                raw = legacy.migrate_config(raw)
            raw.setdefault("modules", {})
            raw.setdefault("state", {})
            self._data = raw
        return self._data

    def config(self, module_id: str) -> dict:
        return self.data["modules"].setdefault(module_id, {})

    def state(self, module_id: str) -> dict:
        return self.data["state"].setdefault(module_id, {})

    def save(self) -> None:
        from quorate import __version__
        self.data["version"] = __version__
        self.ctx.write_json(paths.SETUP_JSON, self.data, mode=0o600)


# ---------------------------------------------------------------------------------------------------- accounts
class Accounts:
    """User and group lookups (NSS for real; the dry-run root's etc/passwd and etc/group in a dry run)."""

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx

    def _table(self, name: str) -> list[list[str]]:
        text = self.ctx.read_file(f"/etc/{name}") or ""
        return [line.split(":") for line in text.splitlines() if line and not line.startswith("#")]

    def user(self, name: str) -> dict | None:
        """{"name", "uid", "gid", "home"} or None."""
        if not name:
            return None
        if self.ctx.dry_run:
            for row in self._table("passwd"):
                if row[0] == name and len(row) >= 6:
                    return {"name": name, "uid": int(row[2]), "gid": int(row[3]), "home": row[5]}
            return None
        try:
            info = pwd.getpwnam(name)
        except KeyError:
            return None
        return {"name": name, "uid": info.pw_uid, "gid": info.pw_gid, "home": info.pw_dir}

    def gid(self, group: str) -> int | None:
        if self.ctx.dry_run:
            for row in self._table("group"):
                if row[0] == group and len(row) >= 3:
                    return int(row[2])
            return None
        try:
            return grp.getgrnam(group).gr_gid
        except KeyError:
            return None

    def members(self, group: str) -> list[str]:
        if self.ctx.dry_run:
            for row in self._table("group"):
                if row[0] == group and len(row) >= 4:
                    return [m for m in row[3].split(",") if m]
            return []
        try:
            return list(grp.getgrnam(group).gr_mem)
        except KeyError:
            return []


# ---------------------------------------------------------------------------------------------------- firewall
class Firewall:
    """firewalld, permanent and at once. A module that owns the firewall (S1) can replace this with
    ctx.provide("firewall", obj) where obj has the same methods."""

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx

    def available(self) -> bool:
        return self.ctx.which("firewall-cmd") is not None

    def default_zone(self) -> str:
        out = self.ctx.run(["firewall-cmd", "--get-default-zone"], check=False).stdout.strip()
        return out or "public"

    def _both(self, args: list[str], zone: str | None) -> None:
        if not self.available():
            return
        zone = zone or self.default_zone()
        for permanent in (True, False):
            self.ctx.run(["firewall-cmd", f"--zone={zone}"] + (["--permanent"] if permanent else []) + args,
                         check=False)

    @staticmethod
    def _arg(service_or_port: str | int, add: bool) -> str:
        verb = "add" if add else "remove"
        value = str(service_or_port)
        if re.fullmatch(r"\d+(-\d+)?(/(tcp|udp))?", value):
            return f"--{verb}-port={value if '/' in value else value + '/tcp'}"
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", value):
            raise SetupError(f"Bad firewall service {value!r} (a bug in Quorate)")
        return f"--{verb}-service={value}"

    def allow(self, service_or_port: str | int, zone: str | None = None) -> None:
        """allow("https"), allow("samba"), allow(8443), allow("2456-2457/udp")."""
        self._both([self._arg(service_or_port, True)], zone)

    def remove(self, service_or_port: str | int, zone: str | None = None) -> None:
        self._both([self._arg(service_or_port, False)], zone)

    def add_interface(self, interface: str, zone: str = "trusted") -> None:
        self._both([f"--add-interface={interface}"], zone)

    def masquerade(self, zone: str | None = None, on: bool = True) -> None:
        self._both(["--add-masquerade" if on else "--remove-masquerade"], zone)


# ----------------------------------------------------------------------------------------------------- helpers
def _atomic_write(path: Path, text: str, mode: int) -> None:
    """Write a new file next to `path` with its final mode from the start, then rename it over."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".quorate-new", dir=str(path.parent))
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ----------------------------------------------------------------------------------------------------- context
class Context:
    """See the module docstring. One Context per command; ctx.scoped(module_id) gives a module its own view (its
    config) sharing everything else."""

    def __init__(self, *, root: str | Path = "/", runner: Runner | None = None, platform: Platform | None = None,
                 out: Callable[[str], None] | None = None, user: str | None = None,
                 stack_sources: str | Path | None = None, log: str | None = paths.SETUP_LOG) -> None:
        self.root = Path(root)
        self.runner = runner or Runner()
        self.dry_run = bool(getattr(self.runner, "dry_run", False))
        if platform is None:
            from quorate import platform as plat
            platform = plat.detect(self.root, self.runner)
        self.platform = platform
        self.user = user
        self.module_id: str | None = None
        self.lines: list[str] = []              # every line said, in order (tests read it)
        self._out = out or (lambda line: print(line, flush=True))
        self._log_path = log
        self.stack_sources = Path(stack_sources) if stack_sources else paths.stack_sources()
        self._providers: dict[str, Any] = {}
        self._shared: dict[str, Any] = {"current_module": None}     # shared by every scoped view
        self._previous: dict = {}
        self._config: dict | None = None
        self.store = Store(self)
        self.secrets = Secrets(self)
        self.users = Accounts(self)
        from quorate import adapters               # S6: ufw on the DGX OS layer (docs/decisions/gb10.md)
        self._firewall = adapters.firewall_for(self) or Firewall(self)
        from quorate.gateway import Gateway
        from quorate.identity import IdentityRegistry
        from quorate.stacks import StackManager
        self.stacks = StackManager(self)
        self.gateway = Gateway(self)
        self.identity = IdentityRegistry(self)

    # ------------------------------------------------------------------------------------------ construction
    @classmethod
    def dry(cls, root: str | Path | None = None, edition: str = DEFAULT_EDITION, *, base: str = "fedora",
            arch: str = "x86_64", user: str | None = "admin", runner: FakeRunner | None = None,
            hardware: dict | None = None, quiet: bool = True, **kw: Any) -> Context:
        """A dry-run context: FakeRunner, everything under `root` (a new temporary folder when None), an
        administrator "admin" (uid 1000) in etc/passwd. Nothing on the real system is read or changed."""
        root = Path(root) if root is not None else Path(tempfile.mkdtemp(prefix="quorate-dry-"))
        etc = root / "etc"
        etc.mkdir(parents=True, exist_ok=True)
        if not (etc / "passwd").exists():
            (etc / "passwd").write_text("root:x:0:0:root:/root:/bin/bash\n"
                                        "admin:x:1000:1000:Admin:/home/admin:/bin/bash\n")
        if not (etc / "group").exists():
            (etc / "group").write_text("root:x:0:\nwheel:x:10:admin\nadmin:x:1000:\ndocker:x:975:\n")
        if hardware is None:
            hardware = {"profile": "cpu", "machine": "Test machine", "arch": arch, "cpu_model": "Test CPU",
                        "memory_gb": 16.0, "unified_memory": False, "gpu_memory_gb": None, "gpus": [], "gfx": None,
                        "npu": False, "nvidia_driver": False, "kfd": False, "dri": False}
        platform = Platform(edition=edition, base=base, arch=arch,
                            os_release={"NAME": "Quorate", "PRETTY_NAME": "Quorate 2.0 (dry run)"},
                            hardware=hardware)
        out = (lambda line: None) if quiet else None
        return cls(root=root, runner=runner or FakeRunner(), platform=platform, user=user, out=out, **kw)

    def scoped(self, module_id: str | None) -> Context:
        """A view for one module: its own ctx.config; the store, secrets, services and output are shared."""
        view = copy.copy(self)
        view.module_id = module_id
        view._config = None
        return view

    # ------------------------------------------------------------------------------------------ the platform
    @property
    def edition(self) -> str:
        return self.platform.edition

    @property
    def base(self) -> str:
        return self.platform.base

    @property
    def arch(self) -> str:
        return self.platform.arch

    @property
    def is_dod(self) -> bool:
        return self.platform.is_dod

    @property
    def is_desktop(self) -> bool:
        return self.platform.is_desktop

    @property
    def hardware(self) -> dict:
        return self.platform.hardware

    # ------------------------------------------------------------------------------------------ config
    @property
    def config(self) -> dict:
        """This module's choices: the saved ones, or during apply the ones being applied (without passwords).
        A module may add non-secret values it wants to keep (they are saved when its apply succeeds)."""
        if self._config is not None:
            return self._config
        if not self.module_id:
            raise RuntimeError("ctx.config is only there for a module (ctx.scoped(module_id))")
        return self.store.config(self.module_id)

    @property
    def previous(self) -> dict:
        """During apply: the choices saved by the last apply (empty the first time)."""
        return self._previous

    def module_config(self, module_id: str) -> dict:
        """Another module's saved choices (read only, e.g. the gateway's domain)."""
        return dict(self.store.config(module_id))

    def module_enabled(self, module_id: str) -> bool:
        return bool(self.store.state(module_id).get("enabled"))

    # ------------------------------------------------------------------------------------------ providers
    def provide(self, kind: str, obj: Any) -> None:
        """Register a provider ("identity", "firewall", ...): see docs/decisions/core.md."""
        self._providers[kind] = obj

    def provider(self, kind: str) -> Any:
        return self._providers.get(kind)

    def unprovide(self, kind: str) -> None:
        """Take a provider away (its module was switched off)."""
        self._providers.pop(kind, None)

    @property
    def current_module(self) -> str | None:
        """The module whose apply, switch-off, action or upkeep is running now (None between them). Providers that
        other modules call (the firewall, the gateway) record each request under it."""
        return self._shared.get("current_module")

    def set_current_module(self, module_id: str | None) -> None:
        """The engine says which module runs now (see current_module)."""
        self._shared["current_module"] = module_id

    @property
    def applying(self) -> bool:
        """True while the engine applies modules (an undo timer a module arms then starts when the apply ends)."""
        return bool(self._shared.get("applying"))

    def set_applying(self, on: bool) -> None:
        self._shared["applying"] = bool(on)

    @property
    def firewall(self) -> Any:
        return self._providers.get("firewall") or self._firewall

    # ------------------------------------------------------------------------------------------ output
    def _emit(self, line: str) -> None:
        self.lines.append(line)
        self._out(line)
        self.log(line)

    def log(self, text: str) -> None:
        """Only to /var/log/quorate/setup.log (tracebacks and the like); never secrets."""
        if not self._log_path:
            return
        try:
            log = self.path(self._log_path)
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a") as fh:
                fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {text}\n")
        except OSError:
            pass

    def say(self, text: str) -> None:
        """A step: "» text" (the marker is added unless the text has one)."""
        self._emit(text if text.startswith(MARKERS) else f"» {text}")

    def warn(self, text: str) -> None:
        """A problem the person should know about: "! text"."""
        self._emit(text if text.startswith("! ") else f"! {text}")

    def detail(self, text: str) -> None:
        """A detail: "· text"."""
        self._emit(text if text.startswith("· ") else f"· {text}")

    # ------------------------------------------------------------------------------------------ commands
    def run(self, cmd: Sequence[str], *, check: bool = True, input: str | None = None, timeout: float | None = 600,
            env: dict | None = None, cwd: str | None = None) -> Any:
        """Run a command; the result has .returncode, .stdout, .stderr. check=True raises SetupError with the last
        lines of its output when it fails. Secrets go in `input` (stdin), never in cmd."""
        proc = self.runner.run(list(cmd), input=input, timeout=timeout, env=env, cwd=cwd)
        if check and proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
            said = " / ".join(detail) or f"exit {proc.returncode}"
            raise SetupError(f"{' '.join(list(cmd)[:3])} failed: {said}")
        return proc

    def stream(self, cmd: Sequence[str], *, prefix: str | None = "· ", env: dict | None = None,
               cwd: str | None = None, input: str | None = None) -> int:
        """Run and pass its output on line by line (the Control Center shows it as it comes); the exit code.
        prefix=None keeps lines that already start with a marker (a script that echoes "» ...") as they are."""
        def emit(line: str) -> None:
            if prefix is None:
                self._emit(line if line.startswith(MARKERS) else f"· {line}")
            else:
                self._emit(prefix + line)
        return self.runner.stream(list(cmd), emit, env=env, cwd=cwd, input=input)

    def which(self, name: str) -> str | None:
        return self.runner.which(name)

    def systemctl(self, *args: str, check: bool = False) -> Any:
        return self.run(["systemctl", *args], check=check, timeout=300)

    def unit_active(self, unit: str) -> bool:
        return self.run(["systemctl", "is-active", unit], check=False, timeout=20).stdout.strip() == "active"

    def unit_enabled(self, unit: str) -> bool:
        return self.run(["systemctl", "is-enabled", unit], check=False, timeout=20).stdout.strip() == "enabled"

    # ------------------------------------------------------------------------------------------ files
    def path(self, path: str | Path) -> Path:
        """`path` (absolute, as on the installed system) under ctx.root."""
        path = Path(path)
        if not path.is_absolute():
            raise ValueError(f"ctx.path needs an absolute path, not {path}")
        if str(self.root) == "/":
            return path
        return self.root / str(path).lstrip("/")

    def exists(self, path: str | Path) -> bool:
        return self.path(path).exists()

    def read_file(self, path: str | Path, default: str | None = None) -> str | None:
        try:
            return self.path(path).read_text(errors="replace")
        except OSError:
            return default

    def read_json(self, path: str | Path, default: Any = None) -> Any:
        text = self.read_file(path)
        if text is None:
            return default
        try:
            return json.loads(text)
        except ValueError:
            return default

    def backup(self, path: str | Path) -> Path | None:
        """Copy <file> to <file>.quorate-<time>.bak (when it exists); the copy's path."""
        real = self.path(path)
        if not real.is_file():
            return None
        target = real.with_name(f"{real.name}.quorate-{stamp()}.bak")
        if not target.exists():
            shutil.copy2(real, target)
        return target

    def write_file(self, path: str | Path, text: str, mode: int = 0o644, *, backup: bool = True,
                   owner: tuple[int, int] | None = None) -> bool:
        """Write when different (atomically, with its mode from the start); keeps a .bak of a file it replaces.
        True when the file changed."""
        real = self.path(path)
        if real.is_file():
            try:
                same = real.read_text(errors="replace") == text
            except OSError:
                same = False
            if same:
                if (real.stat().st_mode & 0o7777) != mode:
                    os.chmod(real, mode)
                return False
            if backup:
                self.backup(path)
        _atomic_write(real, text, mode)
        if owner:
            self.chown(path, *owner)
        return True

    def write_json(self, path: str | Path, data: Any, mode: int = 0o644, *, backup: bool = False) -> bool:
        return self.write_file(path, json.dumps(data, indent=2, sort_keys=True) + "\n", mode, backup=backup)

    def mkdir(self, path: str | Path, mode: int | None = None, owner: tuple[int, int] | None = None) -> Path:
        real = self.path(path)
        real.mkdir(parents=True, exist_ok=True)
        if mode is not None:
            os.chmod(real, mode)
        if owner:
            self.chown(path, *owner)
        return real

    def chown(self, path: str | Path, uid: int, gid: int) -> None:
        """Change the owner (only as root on the real system; recorded and skipped otherwise)."""
        if self.dry_run:
            from quorate.runner import Call
            self.runner.calls.append(Call(("chown", f"{uid}:{gid}", str(path)), None))
            return
        if os.geteuid() != 0:
            return
        os.chown(self.path(path), uid, gid)

    def remove(self, path: str | Path, *, backup: bool = False) -> bool:
        """Remove a file Quorate made (a drop-in, a config). True when there was one."""
        real = self.path(path)
        if not (real.is_file() or real.is_symlink()):
            return False
        if backup:
            self.backup(path)
        real.unlink()
        return True

    # ------------------------------------------------------------------------------------------ names
    @property
    def domain(self) -> str:
        return self.gateway.domain

    def fqdn(self, host: str) -> str:
        """The full name of an app: fqdn("jellyfin") -> "jellyfin.quorate.home.arpa". A name with a dot is kept."""
        host = (host or "").strip().lower().rstrip(".")
        return host if "." in host else f"{host}.{self.domain}"

    def hostname(self) -> str:
        """This server's own name, the first label only: a directory server or client (S8) sets the system name to
        its full name (quorate.corp.example), and Quorate's names are <hostname>.<domain>."""
        if self.dry_run:
            return ((self.read_file("/etc/hostname") or "quorate").strip() or "quorate").split(".")[0]
        import socket
        return socket.gethostname().split(".")[0]


def is_root() -> bool:
    return os.geteuid() == 0


def stderr(text: str) -> None:
    print(text, file=sys.stderr, flush=True)
