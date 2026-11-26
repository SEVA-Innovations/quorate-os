"""Changes that could cut this server off its network, with a way back (like a screen-resolution change on a desktop):

    safe = SafeChange(ctx, "network")
    safe.begin(files=[...], reason="New fixed address 192.168.1.20", timeout=180)   # before changing anything
    ... change NetworkManager / firewalld / the DHCP server ...
    # The Control Center shows "Keep these settings?" with a countdown and calls `action network confirm`.
    # Nobody confirms in time (the browser lost the server): a systemd timer runs `action network revert`.

begin() keeps a copy of every file it is given (or notes that it was not there), asks NetworkManager for a checkpoint
(NetworkManager rolls its own part back by itself a minute after our timer, even if Quorate cannot run), and starts
the timer. confirm() stops the timer and drops the copies; revert() puts the files back, rolls NetworkManager back,
reloads firewalld and restarts the units it was told about. A second begin() while one is pending keeps the first
copies (the state before the first change is the one that is known to work).

R1-004 (the undo must never fire in the middle of a setup, nor take another module's work with it):
  * begin() during an engine apply marks the change "after_setup": the countdown the person sees starts when the
    whole apply is over (engine -> arm_waiting()), so the wizard's "Keep?" comes with the full time;
  * the timer's action (`revert`, through revert_when_idle) takes the setup lock: while an apply runs it postpones
    itself by a minute (and keeps NetworkManager's checkpoint a minute behind), so it never runs beside an apply;
    if the apply died, the lock is free and the undo runs;
  * end() (the module calls it when its own change is written) records what the change left; the undo puts back or
    removes only files that are still as this change left them. A file another module wrote afterwards in the same
    apply (the firewall module's zones) is left alone, and said so.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import re
import time
from typing import Any, Iterable

from quorate import paths
from quorate.errors import SetupError

PENDING_DIR = f"{paths.STATE_DIR}/pending"
NM = ("org.freedesktop.NetworkManager", "/org/freedesktop/NetworkManager", "org.freedesktop.NetworkManager")
# DELETE_NEW_CONNECTIONS | DISCONNECT_NEW_DEVICES | ALLOW_OVERLAPPING (another module may hold one too)
NM_FLAGS = 0x02 | 0x04 | 0x08
NM_GRACE = 60          # NetworkManager's own rollback comes this long after Quorate's timer
POSTPONE = 60          # while an apply runs, the undo looks again this much later


def _name(path: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", path.strip("/"))


class SafeChange:
    def __init__(self, ctx: Any, module_id: str) -> None:
        self.ctx = ctx
        self.module = module_id

    # ------------------------------------------------------------------------------------------------ state
    @property
    def state_path(self) -> str:
        return f"{PENDING_DIR}/{self.module}.json"

    @property
    def unit(self) -> str:
        return f"quorate-revert-{self.module}"

    def state(self) -> dict | None:
        data = self.ctx.read_json(self.state_path)
        return data if isinstance(data, dict) else None

    def pending(self, now: float | None = None) -> dict | None:
        """{"reason", "deadline", "seconds_left", "action": "confirm"} while a change waits to be kept."""
        data = self.state()
        if not data:
            return None
        now = time.time() if now is None else now
        if data.get("after_setup"):                 # the countdown starts when the setup that made it has finished
            timeout = int(data.get("timeout") or 0)
            return {"reason": data.get("reason", ""), "deadline": int(now + timeout), "seconds_left": timeout,
                    "action": "confirm", "revert_action": "revert", "module": self.module,
                    "reach": data.get("reach") or [], "after_setup": True}
        left = max(0, int(data.get("deadline", 0) - now))
        return {"reason": data.get("reason", ""), "deadline": int(data.get("deadline", 0)), "seconds_left": left,
                "action": "confirm", "revert_action": "revert", "module": self.module,
                "reach": data.get("reach") or []}

    # ------------------------------------------------------------------------------------------------ begin
    def begin(self, files: Iterable[str], *, reason: str, timeout: int = 120, nm: bool = True,
              restart: Iterable[str] = (), firewalld: bool = True, reach: Iterable[str] = (),
              globs: Iterable[str] = (), now: float | None = None) -> dict:
        """files: copied now and put back on revert. globs: files matching them that appear during the change are
        removed on revert (the ones there now are copied too)."""
        ctx = self.ctx
        now = time.time() if now is None else now
        data = self.state()
        folder = f"{PENDING_DIR}/{self.module}"
        if data is None:
            ctx.mkdir(PENDING_DIR, 0o700)
            ctx.mkdir(folder, 0o700)
            data = {"module": self.module, "created": int(now), "files": {}, "checkpoint": None, "restart": [],
                    "firewalld": False,
                    # the module's saved choices before this change: they are put back with the files on an undo
                    "config_before": dict(getattr(ctx, "previous", None) or {})}
        globs = list(globs)
        files = list(files) + self._matching(globs)
        data["globs"] = list(dict.fromkeys(list(data.get("globs") or []) + globs))
        for path in files:
            if path in data["files"]:
                continue                  # the first copy is the one that worked
            text = ctx.read_file(path)
            if text is None:
                data["files"][path] = None
            else:
                stored = f"{folder}/{_name(path)}"
                mode = ctx.path(path).stat().st_mode & 0o7777
                ctx.write_file(stored, text, 0o600, backup=False)
                data["files"][path] = {"copy": stored, "mode": mode}
        data["restart"] = list(dict.fromkeys(list(data.get("restart") or []) + list(restart)))
        data["firewalld"] = bool(data.get("firewalld") or firewalld)
        data["reason"] = reason
        data["reach"] = list(reach)
        data["deadline"] = int(now + timeout)
        data["timeout"] = int(timeout)
        data["after"] = None                       # end() records what this change left
        data["after_setup"] = bool(getattr(ctx, "applying", False))
        if nm and not data.get("checkpoint") and ctx.which("busctl"):
            proc = ctx.run(["busctl", "call", *NM, "CheckpointCreate", "aoub", "0", str(timeout + NM_GRACE),
                            str(NM_FLAGS)], check=False, timeout=30)
            m = re.search(r'o\s+"([^"]+)"', proc.stdout or "")
            if m:
                data["checkpoint"] = m.group(1)
            else:
                ctx.warn("NetworkManager made no checkpoint, so only Quorate's own timer can undo the change.")
        ctx.write_json(self.state_path, data, mode=0o600)
        # during an apply this is the fallback: it finds the setup lock taken and postpones itself until the apply
        # is over (arm_waiting then starts the full countdown); if the apply dies, it undoes the change
        if not self._start_timer(timeout):
            self._drop()
            raise SetupError("Could not start the safety timer that undoes this change, so nothing was changed.")
        return self.pending(now) or {}

    def end(self) -> None:
        """This module's own change is written: record what it left (each covered file's SHA-256, or None when it
        is not there), so the undo touches only files nobody changed since."""
        data = self.state()
        if not data:
            return
        paths_ = list(data.get("files") or {}) + self._matching(data.get("globs") or [])
        data["after"] = {p: self._digest(p) for p in dict.fromkeys(paths_)}
        self.ctx.write_json(self.state_path, data, mode=0o600)

    def _digest(self, path: str) -> str | None:
        try:
            return hashlib.sha256(self.ctx.path(path).read_bytes()).hexdigest()
        except OSError:
            return None

    def _ours(self, data: dict, path: str) -> bool:
        """Is `path` still as this change left it (always, when end() was not reached: nothing else ran since)?"""
        after = data.get("after")
        if after is None:
            return True
        if path not in after:
            return False                           # made after this change, by another module
        return self._digest(path) == after[path]

    def _start_timer(self, seconds: int) -> bool:
        ctx = self.ctx
        ctx.run(["systemctl", "stop", f"{self.unit}.timer"], check=False, timeout=30)
        proc = ctx.run(["systemd-run", f"--unit={self.unit}", f"--on-active={int(seconds)}s",
                        "--timer-property=AccuracySec=1s", f"--description=Quorate: undo the {self.module} change "
                        "unless it is kept", f"{paths.LIBEXEC}/quorate-setup", "action", self.module, "revert"],
                       check=False, timeout=30)
        return proc.returncode == 0

    def _nm_timeout(self, data: dict, seconds: int) -> None:
        """NetworkManager's own rollback, `seconds` from now (it comes after Quorate's timer)."""
        if data.get("checkpoint") and self.ctx.which("busctl"):
            self.ctx.run(["busctl", "call", *NM, "CheckpointAdjustRollbackTimeout", "ou", data["checkpoint"],
                          str(int(seconds))], check=False, timeout=30)

    def arm(self, now: float | None = None) -> dict | None:
        """The setup that made the change is over: start the full countdown now."""
        data = self.state()
        if not data or not data.get("after_setup"):
            return self.pending(now)
        now = time.time() if now is None else now
        timeout = int(data.get("timeout") or 120)
        data["after_setup"] = False
        data["deadline"] = int(now + timeout)
        self.ctx.write_json(self.state_path, data, mode=0o600)
        self._nm_timeout(data, timeout + NM_GRACE)
        if not self._start_timer(timeout):
            self.ctx.warn(f"{self.module}: the undo timer did not start again; keep or undo the change on the "
                          "Network page.")
        return self.pending(now)

    def _matching(self, globs: Iterable[str]) -> list[str]:
        out = []
        for pattern in globs:
            folder, _, name = pattern.rpartition("/")
            try:
                for p in sorted(self.ctx.path(folder).glob(name)):
                    out.append(f"{folder}/{p.name}")
            except OSError:
                pass
        return out

    # ------------------------------------------------------------------------------------------------ the end
    def _drop(self) -> None:
        data = self.state() or {}
        for entry in (data.get("files") or {}).values():
            if entry:
                self.ctx.remove(entry["copy"])
        self.ctx.remove(self.state_path)
        try:
            self.ctx.path(f"{PENDING_DIR}/{self.module}").rmdir()
        except OSError:
            pass

    def confirm(self) -> dict:
        data = self.state()
        if not data:
            return {"ok": True, "message": "Nothing is waiting to be kept."}
        ctx = self.ctx
        ctx.run(["systemctl", "stop", f"{self.unit}.timer", f"{self.unit}.service"], check=False, timeout=30)
        if data.get("checkpoint"):
            ctx.run(["busctl", "call", *NM, "CheckpointDestroy", "o", data["checkpoint"]], check=False, timeout=30)
        self._drop()
        return {"ok": True, "message": "Kept. The new settings stay."}

    def revert(self) -> dict:
        """Put everything back as it was before begin() (only what this change left as it left it)."""
        data = self.state()
        if not data:
            return {"ok": True, "message": "Nothing to undo."}
        ctx = self.ctx
        ctx.run(["systemctl", "stop", f"{self.unit}.timer"], check=False, timeout=30)
        kept: list[str] = []
        for path in self._matching(data.get("globs") or []):
            if path not in (data.get("files") or {}):
                if self._ours(data, path):
                    ctx.remove(path)              # made during the change
                elif data.get("after") is not None and path in data["after"]:
                    kept.append(path)             # made by the change, changed by another module since
        for path, entry in (data.get("files") or {}).items():
            if not self._ours(data, path):
                kept.append(path)                 # another module wrote it after this change: theirs now
                continue
            if entry is None:
                ctx.remove(path)
            else:
                text = ctx.read_file(entry["copy"])
                if text is not None:
                    ctx.write_file(path, text, int(entry.get("mode") or 0o644), backup=False)
        if kept:
            ctx.log(f"{self.module}: undo left alone what another part of the setup wrote since: {', '.join(kept)}")
        if data.get("checkpoint"):
            ctx.run(["busctl", "call", *NM, "CheckpointRollback", "o", data["checkpoint"]], check=False, timeout=60)
        if data.get("firewalld") and ctx.which("firewall-cmd"):
            ctx.run(["firewall-cmd", "--reload"], check=False, timeout=120)
        if data.get("restart"):
            ctx.run(["systemctl", "daemon-reload"], check=False, timeout=60)
        for unit in data.get("restart") or []:
            # a unit Quorate made during the change is gone again: stop it; one that was there: restart it
            if ctx.exists(f"/etc/systemd/system/{unit}") or not unit.startswith("quorate-"):
                ctx.run(["systemctl", "try-restart", unit], check=False, timeout=120)
            else:
                ctx.run(["systemctl", "disable", "--now", unit], check=False, timeout=120)
        self._drop()
        ctx.log(f"{self.module}: the change '{data.get('reason', '')}' was not kept in time and was undone")
        return {"ok": True, "message": "Undone: the settings from before are back.", "left_alone": kept}

    def revert_when_idle(self, postpone: int = POSTPONE) -> dict:
        """The undo timer's (and the Undo button's) way in: never beside a running apply (R1-004). While the setup
        lock is taken, look again `postpone` seconds later (NetworkManager's checkpoint follows); else undo with the
        lock held and record in the module's state that its saved choices are not in effect any more."""
        data = self.state()
        if not data:
            return {"ok": True, "message": "Nothing to undo."}
        lock = _try_setup_lock(self.ctx)
        if lock is None:
            self._nm_timeout(data, postpone + NM_GRACE)
            self._start_timer(postpone)
            return {"ok": True, "postponed": True,
                    "message": "A setup is running: the change is undone when it has finished (unless it is kept)."}
        try:
            out = self.revert()
            ctx = self.ctx
            # the saved choices follow the machine again (the Control Center shows what is in effect), and the part
            # says it was not kept, so a setup that "finished" does not hide it
            if "config_before" in data:
                ctx.store.data.setdefault("modules", {})[self.module] = dict(data.get("config_before") or {})
            state = ctx.store.state(self.module)
            state.update(ok=False, undone_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                         error=f"Not kept: \"{data.get('reason', 'the change')}\" was undone and the settings from "
                               "before are back. Apply this part again to change them.")
            ctx.store.save()
            if self.module != "firewall":
                # the firewall follows the restored choices (router-mode zones go, its own zones stay)
                provider = getattr(ctx, "firewall", None)
                if hasattr(provider, "refresh"):
                    try:
                        provider.refresh({self.module: dict(data.get("config_before") or {})})
                    except SetupError as exc:
                        ctx.log(f"{self.module}: after the undo the firewall could not follow: {exc}")
            return out
        finally:
            _release(lock)


def _try_setup_lock(ctx: Any) -> Any:
    """The setup lock (/run/quorate/setup.lock) when nobody holds it, else None."""
    path = ctx.path(paths.SETUP_LOCK)
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def _release(fh: Any) -> None:
    try:
        fcntl.flock(fh, fcntl.LOCK_UN)
    finally:
        fh.close()


def arm_waiting(ctx: Any) -> list[dict]:
    """Every change begun during the apply that just ended: start its countdown now (the engine calls this)."""
    out = []
    folder = ctx.path(PENDING_DIR)
    try:
        names = sorted(p.stem for p in folder.glob("*.json"))
    except OSError:
        return out
    for name in names:
        try:
            data = json.loads((folder / f"{name}.json").read_text())
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("after_setup"):
            got = SafeChange(ctx, name).arm()
            if got:
                out.append(got)
    return out
