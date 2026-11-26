"""Quorate Heal - puts things right by itself. Run by quorate-heal.timer every 2 minutes (as root).

  Docker down or not answering two runs running ............ restart Docker
  A container unhealthy two runs running ..................... restart it (at most 3 times an hour each)
  A container that should run has exited with an error ...... start it (at most 3 times an hour each)
  tailscaled not running / not answering three runs .......... restart tailscaled (never when it waits for a sign-in
                                                               or was switched off with 'tailscale down')
  The gateway unreachable five runs running .................. restart NetworkManager (at most once in 30 minutes)
  A drive from Quorate Setup that is not mounted ............. mount it (it was unplugged or slow to appear)
  A disk over 95 % full ...................................... say so in the log (nothing is deleted)
  A module's health check names a failed systemd unit ........ restart it (at most 3 times an hour each)

Every run writes /run/quorate/summary.json (0644, no secrets, blueprint 3.8a) for the desktop widgets and the login
screen; `quorate-heal --summary-only` writes it without healing anything (at start-up).

The hard hangs are for the watchdog: systemd pats the hardware watchdog every 30 s and the board resets when it stops,
and the kernel restarts 10 s after a panic. Everything it does is written to /var/log/quorate/heal.log.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from typing import Any

from quorate import paths

STATE = f"{paths.STATE_DIR}/heal.json"
LOG = f"{paths.LOG_DIR}/heal.log"
FSTAB = "/etc/fstab"
LOG_MAX = 1_000_000
CONTAINER_LIMIT = 3            # restarts per container per hour
UNIT_LIMIT = 3                 # restarts per unit per hour
NETWORK_GAP = 30 * 60          # seconds between NetworkManager restarts
SPACE_PATHS = ("/", "/srv", "/var/lib/docker")
MAINTAIN_EVERY = 24 * 3600     # the modules' maintain() (certificate renewal and the like)


def allowed(history: list[float], limit: int, window: float, now: float) -> tuple[bool, list[float]]:
    """Rate limit: (may act now, the history to keep)."""
    recent = [t for t in history if now - t < window]
    return len(recent) < limit, recent


def decide_containers(rows: list[dict], state: dict, now: float) -> list[tuple[str, str]]:
    """Which containers to restart, and why. rows: docker ps -a JSON lines."""
    unhealthy_before = set(state.get("unhealthy", []))
    unhealthy_now, actions = set(), []
    history = state.setdefault("container_restarts", {})
    for row in rows:
        name = row.get("Names", "")
        status = row.get("Status", "")
        labels = row.get("Labels", "")
        if "com.docker.compose.project=" not in labels:      # only the stacks; leave hand-made containers alone
            continue
        reason = None
        if "(unhealthy)" in status:
            unhealthy_now.add(name)
            if name in unhealthy_before:
                reason = "unhealthy for 4 minutes"
        elif row.get("State") == "exited":
            m = re.search(r"Exited \((\d+)\)", status)
            if m and m.group(1) not in ("0", "137", "143") and "com.docker.compose.oneoff=False" in labels:
                reason = f"exited with error {m.group(1)}"
        if reason:
            may, history[name] = allowed(history.get(name, []), CONTAINER_LIMIT, 3600, now)
            if may:
                actions.append((name, reason))
                history[name].append(now)
            elif len(history[name]) == CONTAINER_LIMIT and name not in state.get("gave_up", []):
                state.setdefault("gave_up", []).append(name)
                actions.append((name, "GAVE UP"))
    state["unhealthy"] = sorted(unhealthy_now)
    for name in list(history):
        if not history[name]:
            del history[name]
    state["gave_up"] = [n for n in state.get("gave_up", []) if n in history]
    return actions


def quorate_mounts(fstab_text: str) -> list[str]:
    inside, out = False, []
    for line in fstab_text.splitlines():
        if line.startswith("# BEGIN quorate"):
            inside = True
        elif line.startswith("# END quorate"):
            inside = False
        elif inside and line.strip() and not line.startswith("#"):
            parts = line.split()
            if len(parts) >= 3 and parts[2] != "tmpfs":
                out.append(parts[1])
    return out


def overall(services: list[dict]) -> str:
    """ok (all fine), degraded (something is wrong), failing (Docker, so every app, is down)."""
    if any(not s["ok"] and s.get("critical") for s in services):
        return "failing"
    return "ok" if all(s["ok"] for s in services) else "degraded"


class Heal:
    def __init__(self, ctx: Any, now: float | None = None, act: bool = True) -> None:
        self.ctx = ctx
        self.now = time.time() if now is None else now
        self.act = act
        self.state: dict = ctx.read_json(STATE, {}) or {}
        self.services: list[dict] = []

    # -------------------------------------------------------------------------------------------- helpers
    def log(self, text: str) -> None:
        path = self.ctx.path(LOG)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > LOG_MAX:
                path.replace(path.with_suffix(".log.1"))
            with path.open("a") as fh:
                fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {text}\n")
        except OSError:
            pass
        self.ctx._out(text)

    def sh(self, cmd: list[str], timeout: float = 30) -> Any:
        return self.ctx.run(cmd, check=False, timeout=timeout)

    def service(self, name: str, ok: bool, detail: str = "", **extra: Any) -> None:
        self.services.append({"name": name, "ok": bool(ok), "detail": detail, **extra})

    # -------------------------------------------------------------------------------------------- checks
    def check_docker(self) -> bool:
        """True when Docker answers (so the container checks can run)."""
        if not self.ctx.unit_enabled("docker"):
            return False
        proc = self.sh(["docker", "info", "--format", "{{.ServerVersion}}"], 20)
        ok = self.ctx.unit_active("docker") and proc.returncode == 0
        state = self.state
        misses = 0 if ok else state.get("docker_misses", 0) + 1
        state["docker_misses"] = misses
        self.service("Docker", ok, "" if ok else "not answering", critical=True)
        if misses >= 2 and self.act:
            may, state["docker_restarts"] = allowed(state.get("docker_restarts", []), 3, 3600, self.now)
            if may:
                self.log("Docker is not answering: restarting it")
                self.sh(["systemctl", "restart", "docker"], 180)
                state["docker_restarts"].append(self.now)
                state["docker_misses"] = 0
            elif misses == 2:
                self.log("Docker is still not answering after 3 restarts this hour: leaving it "
                         "(see 'journalctl -u docker')")
        return ok

    def check_containers(self) -> None:
        proc = self.sh(["docker", "ps", "-a", "--format", "{{json .}}"], 30)
        if proc.returncode != 0:
            return
        rows = []
        for line in (proc.stdout or "").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
        from quorate import adapters        # S6: on the DGX OS layer an existing CIPHER keeps its own self-repair
        policy = adapters.heal_policy(self.ctx)
        rows = [r for r in rows if not policy.leave_alone(r)]
        stacks = [r for r in rows if "com.docker.compose.project=" in (r.get("Labels") or "")]
        running = sum(1 for r in stacks if r.get("State") == "running")
        # A container labelled com.quorate.heal=<module> is that module's to heal (CIPHER: its own self-repair, and
        # never during an update); its module's health() reports it.
        rows = [r for r in rows if not own_healer(r)]
        stacks = [r for r in stacks if not own_healer(r)]
        bad = [r.get("Names", "") for r in stacks if "(unhealthy)" in (r.get("Status") or "")
               or (r.get("State") == "exited" and not re.search(r"Exited \((0|137|143)\)", r.get("Status") or ""))]
        self.service("Apps", not bad, f"{running} running" + (f"; not well: {', '.join(sorted(bad))}" if bad else ""),
                     running=running, failing=sorted(bad))
        if not self.act:
            return
        for name, reason in decide_containers(rows, self.state, self.now):
            if reason == "GAVE UP":
                self.log(f"{name}: restarted {CONTAINER_LIMIT} times this hour and still failing - leaving it "
                         f"(logs in Dozzle)")
                continue
            self.log(f"{name}: {reason} - restarting it")
            self.sh(["docker", "restart", "-t", "30", name], 120)

    def check_tailscale(self) -> None:
        if not self.ctx.unit_enabled("tailscaled"):
            return
        proc = self.sh(["tailscale", "status", "--json", "--peers=false"], 15)
        backend = ""
        if proc.returncode in (0, 1):
            try:
                backend = json.loads(proc.stdout or "{}").get("BackendState", "")
            except ValueError:
                backend = ""
        # NeedsLogin / NeedsMachineAuth wait for a person; Stopped means someone ran 'tailscale down'.
        fine = backend in ("Running", "NeedsLogin", "NeedsMachineAuth", "Stopped")
        alive = fine and self.ctx.unit_active("tailscaled")
        misses = 0 if alive else self.state.get("tailscale_misses", 0) + 1
        self.state["tailscale_misses"] = misses
        self.service("Tailscale", alive, backend or "no reply")
        if misses >= 3 and self.act:
            self.log(f"tailscaled not answering ({backend or 'no reply'}): restarting it")
            self.sh(["systemctl", "restart", "tailscaled"], 60)
            self.state["tailscale_misses"] = 0

    def default_gateway(self) -> str | None:
        proc = self.sh(["ip", "-j", "route", "show", "default"], 10)
        try:
            routes = json.loads(proc.stdout or "[]")
        except ValueError:
            routes = []
        return routes[0].get("gateway") if routes else None

    def check_network(self) -> None:
        gw = self.default_gateway()
        reachable = False
        if gw:
            reachable = self.sh(["ping", "-c", "2", "-W", "2", gw], 10).returncode == 0
        misses = 0 if reachable else self.state.get("network_misses", 0) + 1
        self.state["network_misses"] = misses
        self.service("Network", reachable, f"gateway {gw}" if gw else "no default route")
        from quorate import adapters        # S6: never on a shared DGX OS machine
        if misses >= 5 and self.now - self.state.get("network_restart", 0) > NETWORK_GAP and self.act \
                and adapters.heal_policy(self.ctx).restart_network:
            self.log(f"The network gateway ({gw or 'none'}) has not answered for 10 minutes: restarting NetworkManager")
            self.sh(["systemctl", "restart", "NetworkManager"], 90)
            self.state["network_restart"] = self.now
            self.state["network_misses"] = 0

    def check_mounts(self) -> None:
        text = self.ctx.read_file(FSTAB)
        if text is None:
            return
        missing = []
        for target in quorate_mounts(text):
            if self.sh(["findmnt", "-n", target], 10).returncode == 0:
                continue
            if self.act and self.sh(["mount", target], 60).returncode == 0:
                # Apps see it again at once: they bind /mnt/media with rslave, so new mounts reach them.
                self.log(f"{target} was not mounted: mounted it again")
            else:
                missing.append(target)
        if quorate_mounts(text):
            self.service("Drives", not missing, f"not mounted: {', '.join(missing)}" if missing else "")

    def check_space(self) -> None:
        full = []
        for path in SPACE_PATHS:
            try:
                usage = shutil.disk_usage(self.ctx.path(path))
            except OSError:
                continue
            pct = usage.used * 100 / usage.total if usage.total else 0
            key = f"space_warned:{path}"
            if pct >= 95:
                full.append(f"{path} {pct:.0f} %")
                if self.now - self.state.get(key, 0) > 6 * 3600:
                    self.log(f"{path} is {pct:.0f} % full - free some space (Cockpit > Storage; "
                             f"'docker system prune' clears old images)")
                    self.state[key] = self.now
        self.service("Disk space", not full, "nearly full: " + ", ".join(full) if full else "")

    def check_modules(self, engine: Any) -> dict:
        """The modules' health checks; restarts the failed units they name (rate limited)."""
        results = engine.health()
        history = self.state.setdefault("unit_restarts", {})
        for module_id, result in results.items():
            for svc in result.get("services") or []:
                self.service(svc.get("name") or module_id, bool(svc.get("ok", True)), svc.get("detail", ""),
                             module=module_id)
                unit = svc.get("unit")
                if svc.get("ok", True) or not unit or not self.act or svc.get("restart") is False:
                    continue
                may, history[unit] = allowed(history.get(unit, []), UNIT_LIMIT, 3600, self.now)
                if may:
                    self.log(f"{unit} ({engine.by_id[module_id].title}) is not running: restarting it")
                    self.sh(["systemctl", "restart", unit], 120)
                    history[unit].append(self.now)
            if not result.get("services"):
                self.service(engine.by_id[module_id].title, bool(result.get("ok")), result.get("detail", ""),
                             module=module_id)
        for unit in [u for u, h in history.items() if not h]:
            del history[unit]
        return results

    def maintain(self, engine: Any) -> None:
        """The modules' daily upkeep, unless a setup is running (then the next run does it)."""
        from quorate.engine import Lock
        from quorate.errors import SetupError
        try:
            with Lock(self.ctx):
                self.state["maintained"] = self.now
                for problem in engine.maintain():
                    self.log(problem)
        except SetupError:
            return
        except Exception as exc:  # noqa: BLE001
            self.log(f"heal upkeep failed: {exc!r}")

    # -------------------------------------------------------------------------------------------- the run
    def run(self, engine: Any = None) -> dict:
        steps = [lambda: self.check_docker() and self.check_containers(), self.check_tailscale,
                 self.check_network, self.check_mounts, self.check_space]
        for step in steps:
            try:
                step()
            except Exception as exc:  # noqa: BLE001 - one broken check must not stop the others
                self.log(f"heal check failed: {exc!r}")
        modules: dict = {}
        if engine is None:
            try:
                from quorate.engine import Engine
                engine = Engine(self.ctx)
            except Exception as exc:  # noqa: BLE001
                self.log(f"heal could not read the setup modules: {exc!r}")
        if engine is not None:
            try:
                modules = self.check_modules(engine)
            except Exception as exc:  # noqa: BLE001
                self.log(f"heal module checks failed: {exc!r}")
            if self.act and self.now - self.state.get("maintained", 0) > MAINTAIN_EVERY:
                self.maintain(engine)
        if self.act:
            self.ctx.mkdir(paths.STATE_DIR)
            self.ctx.write_json(STATE, self.state, mode=0o600)
        summary = self.summary(modules)
        write_summary(self.ctx, summary)
        return summary

    def summary(self, modules: dict) -> dict:
        from quorate import __version__
        ctx = self.ctx
        public = {mid: r["public"] for mid, r in modules.items() if isinstance(r.get("public"), dict)}
        level = None
        raw = (ctx.read_file(paths.CLASSIFICATION_FILE) or "").strip()
        if raw:
            try:
                level = str(json.loads(raw).get("level") or "").strip().upper() or None
            except (ValueError, AttributeError):
                level = raw.upper()   # tolerate a plain one-line file
        return {
            "schema": 1,
            "quorate": __version__,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.now)),
            "edition": ctx.edition,
            "edition_name": ctx.platform.edition_name,
            "is_dod": ctx.is_dod,
            "hostname": ctx.hostname(),
            "domain": ctx.domain,
            "setup_done": ctx.exists(f"{paths.STATE_DIR}/setup-done"),
            "health": overall(self.services),
            "services": [{k: v for k, v in s.items() if k in ("name", "ok", "detail", "module")}
                         for s in self.services],
            "modules": {mid: {"ok": bool(r.get("ok")), "detail": r.get("detail", "")} for mid, r in modules.items()},
            "updates": public.get("updates"),
            "ai": public.get("ai"),
            "classification": level if level in ("UNCLASSIFIED", "CUI") else None,
            "urls": public_urls(public),
            "public": {k: v for k, v in public.items() if k not in ("updates", "ai")},
        }


HEAL_LABEL = "com.quorate.heal"


def own_healer(row: dict) -> str | None:
    """The module named by a container's com.quorate.heal label (docker ps's "Labels": "a=b,c=d"), else None."""
    for item in str(row.get("Labels") or "").split(","):
        key, _, value = item.partition("=")
        if key.strip() == HEAL_LABEL:
            return value.strip() or "module"
    return None


def public_urls(public: dict) -> dict:
    """Every module's public `urls` ({name: url}) in one map (summary["urls"]; U3's desktop places read
    files_webdav / files_smb). A name two modules use keeps the first module's (by id)."""
    out: dict[str, str] = {}
    for _mid, pub in sorted(public.items()):
        urls = pub.get("urls") if isinstance(pub, dict) else None
        if isinstance(urls, dict):
            for name, url in urls.items():
                if isinstance(url, str) and url and name not in out:
                    out[str(name)] = url
    return out


def write_summary(ctx: Any, summary: dict) -> None:
    """/run/quorate/summary.json, 0644, atomically (readers never see half a file)."""
    ctx.mkdir(paths.RUN_DIR, 0o755)
    ctx.write_json(paths.SUMMARY_JSON, summary, mode=0o644)


def main(argv: list[str], ctx: Any = None) -> int:
    from quorate.context import Context
    if ctx is None:
        ctx = Context(log=None)
    act = "--summary-only" not in argv
    Heal(ctx, act=act).run()
    return 0
