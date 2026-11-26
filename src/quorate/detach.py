"""A setup that keeps going when the browser closes (U5's request): `quorate-setup apply --detach` starts the apply
as its own systemd unit and follows its lines; `quorate-setup apply --follow [--offset N]` attaches again (after a
page reload, from another browser) and prints the lines from N on, until the last line, DONE or FAILED.

  /run/quorate/apply/request.json   the request while the unit starts (0600; read and deleted by the unit at once,
                                    because it can hold passwords)
  /run/quorate/apply/output.log     the streamed lines (0600: what the setup said; never secrets)
  /run/quorate/apply/state.json     {"unit", "started_at", "only", "user", "state": running|done|failed,
                                    "finished_at"} (0644: the Control Center's status shows it as status.apply)

In the dry run (--dry-run, the tests) there is no systemd: the apply runs inline into the same log, so following
it gives the same lines.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Callable

from quorate import paths
from quorate.errors import SetupError

APPLY_DIR = f"{paths.RUN_DIR}/apply"
REQUEST = f"{APPLY_DIR}/request.json"
OUTPUT = f"{APPLY_DIR}/output.log"
STATE = f"{APPLY_DIR}/state.json"
UNIT_PREFIX = "quorate-setup-apply"
LAST = ("DONE", "FAILED")
POLL = 0.5


def state(ctx: Any) -> dict:
    """The last detached apply (empty when there was none since the machine started)."""
    data = ctx.read_json(STATE, {}) or {}
    if data.get("state") == "running" and not ctx.dry_run and data.get("unit") and not _active(ctx, data["unit"]):
        data["state"] = "done" if _finished_line(ctx) == "DONE" else "failed"      # the unit ended
    return data


def _active(ctx: Any, unit: str) -> bool:
    res = ctx.run(["systemctl", "is-active", unit], check=False, timeout=20)
    return res.stdout.strip() in ("active", "activating", "reloading")


def _finished_line(ctx: Any) -> str | None:
    text = ctx.read_file(OUTPUT) or ""
    lines = [x for x in text.splitlines() if x.strip()]
    return lines[-1] if lines and lines[-1] in LAST else None


def running(ctx: Any) -> bool:
    return state(ctx).get("state") == "running" and _finished_line(ctx) is None


def start(ctx: Any, request: dict, only: list[str] | None, run_inline: Callable[[dict, list[str] | None], bool],
          setup_cmd: str = f"{paths.LIBEXEC}/quorate-setup") -> None:
    """Start the apply in its own unit (or inline in the dry run). Refuses while one is running."""
    if running(ctx):
        raise SetupError("Another setup is running; following it instead.")
    ctx.mkdir(paths.RUN_DIR, 0o755)
    ctx.mkdir(APPLY_DIR, 0o700)
    ctx.write_file(OUTPUT, "", 0o600, backup=False)
    unit = f"{UNIT_PREFIX}-{time.strftime('%Y%m%d-%H%M%S')}"
    info = {"unit": unit, "started_at": time.strftime("%Y-%m-%d %H:%M:%S"), "only": only or [],
            "user": request.get("user") or None, "state": "running"}
    ctx.write_json(STATE, info, mode=0o644)
    if ctx.dry_run:
        ok = run_inline(request, only)
        finish(ctx, ok)
        return
    ctx.write_file(REQUEST, json.dumps(request), 0o600, backup=False)
    log = ctx.path(OUTPUT)
    cmd = ["systemd-run", f"--unit={unit}", "--collect", "--quiet", "--property=Type=exec",
           f"--property=StandardOutput=append:{log}", f"--property=StandardError=append:{log}",
           setup_cmd, "apply", "--request-file", REQUEST] + (["--only", ",".join(only)] if only else [])
    res = ctx.run(cmd, check=False, timeout=60)
    if res.returncode != 0:
        ctx.remove(REQUEST)
        finish(ctx, False)
        raise SetupError("The setup could not be started in the background: "
                         + ((res.stderr or res.stdout or "").strip().splitlines() or ["systemd-run failed"])[-1])


def take_request(ctx: Any, path: str) -> dict:
    """The unit's side: read the request and delete the file at once (it may hold passwords)."""
    if path != REQUEST and os.path.realpath(path) != os.path.realpath(str(ctx.path(REQUEST))):
        raise SetupError(f"--request-file must be {REQUEST}")
    text = ctx.read_file(REQUEST)
    ctx.remove(REQUEST)
    if not text:
        raise SetupError("The setup's request was not there any more.")
    data = json.loads(text)
    if not isinstance(data, dict):
        raise SetupError("The request must be a JSON object.")
    return data


def finish(ctx: Any, ok: bool) -> None:
    data = ctx.read_json(STATE, {}) or {}
    data.update(state="done" if ok else "failed", finished_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    ctx.write_json(STATE, data, mode=0o644)


def follow(ctx: Any, out: Callable[[str], None], offset: int = 0, *, timeout: float | None = None,
           sleep: Callable[[float], None] = time.sleep) -> int:
    """Print the detached apply's lines from line `offset` on until DONE or FAILED; the exit code of the setup
    (0 DONE, 1 FAILED). A setup that stopped without its last line counts as FAILED."""
    info = ctx.read_json(STATE, {}) or {}
    if not info:
        out("! No setup has run in the background since this server started.")
        return 2
    seen = max(int(offset or 0), 0)
    waited = 0.0
    while True:
        lines = (ctx.read_file(OUTPUT) or "").splitlines()
        for line in lines[seen:]:
            out(line)
            seen += 1
            if line in LAST:
                return 0 if line == "DONE" else 1
        unit = info.get("unit")
        if ctx.dry_run or not unit or not _active(ctx, unit):
            if _finished_line(ctx) is None:          # one more read: the last lines may have come meanwhile
                lines = (ctx.read_file(OUTPUT) or "").splitlines()
                for line in lines[seen:]:
                    out(line)
                    seen += 1
                    if line in LAST:
                        return 0 if line == "DONE" else 1
                out(f"! The setup stopped before it finished; the details are in {paths.SETUP_LOG}")
                out("FAILED")
                return 1
        if timeout is not None and waited >= timeout:
            return 3
        sleep(POLL)
        waited += POLL
