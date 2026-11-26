"""quorate-setup: the command the Control Center runs as root (blueprint 3.4). Secrets only on stdin.

  quorate-setup status                         JSON: version, edition, base, arch, hardware, done, modules, state ...
  quorate-setup schema                         JSON: {"modules": [schema, ...]} for this edition
  quorate-setup apply [--only id,id] < {"user": "...", "modules": {id: choices}}
                                               streamed lines: "» step", "! problem", "· detail"; last DONE or FAILED
  quorate-setup apply --detach [--only id,id] < request
                                               the same, but the setup runs as its own systemd unit: closing the
                                               browser does not stop it (quorate.detach)
  quorate-setup apply --follow [--offset N]    the lines of the background setup from line N on, until DONE/FAILED
  quorate-setup action MODULE NAME < payload   one JSON object (exit 1 with {"error": ...} when it fails)
  quorate-setup tailscale-login < {}           JSON {"state", "auth_url"} (Quorate 1; the remote-access module)
  quorate-setup nvidia-install                 streamed, DONE or FAILED (Quorate 1; the gpu module)
  quorate-setup stack up|down NAME             streamed (Quorate 1)

Options (before the command): --dry-run (nothing on the system is read or changed: a temporary root and a fake
runner; for UI work), --root DIR (with --dry-run: use DIR), --edition ID (with --dry-run).
A Quorate 1 apply request (flat keys, from the Quorate 1 page) is still understood.
"""

from __future__ import annotations

import json
import sys
from typing import Any, TextIO

from quorate import detach, legacy
from quorate.context import Context
from quorate.engine import Engine, Lock, dumps
from quorate.errors import SetupError


def _read_json(stdin: TextIO) -> dict:
    text = stdin.read() if stdin is not None and not stdin.isatty() else ""
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise SetupError(f"The input is not JSON ({exc}).") from exc
    if not isinstance(data, dict):
        raise SetupError("The input must be a JSON object.")
    return data


def parse_options(argv: list[str]) -> tuple[dict, list[str]]:
    opts: dict[str, Any] = {"dry_run": False, "root": None, "edition": None}
    rest = list(argv)
    while rest and rest[0].startswith("--"):
        flag = rest.pop(0)
        if flag == "--dry-run":
            opts["dry_run"] = True
        elif flag in ("--root", "--edition") and rest:
            opts[flag[2:]] = rest.pop(0)
        elif flag in ("-h", "--help"):
            rest = []
            break
        else:
            raise SetupError(f"Unknown option {flag}")
    return opts, rest


def make_context(opts: dict, out: Any) -> Context:
    """The real context, or with --dry-run a dry one (--root DIR keeps its state between calls)."""
    if opts["dry_run"]:
        ctx = Context.dry(opts["root"], **({"edition": opts["edition"]} if opts["edition"] else {}))
        ctx._out = out
        return ctx
    if opts["root"] or opts["edition"]:
        raise SetupError("--root and --edition only go with --dry-run.")
    return Context(out=out)


def status_json(engine: Engine) -> dict:
    ctx = engine.ctx
    status = engine.status()
    status["apply"] = detach.state(ctx)              # the background setup, if one ran (quorate-setup apply --detach)
    view = legacy.status_view({**status, "_config": {m.id: ctx.store.config(m.id) for m in engine.modules}})
    for key, value in view.items():
        status.setdefault(key, value)
    return status


def _say_on_stderr(text: str) -> None:
    """The error also on stderr: Cockpit's spawn (err: "message") puts stderr in the exception the Control Center
    gets; the JSON on stdout of a failed command does not reach it."""
    try:
        sys.stderr.write(text + "\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        pass


def apply_flags(rest: list[str]) -> dict:
    flags: dict[str, Any] = {"only": None, "detach": False, "follow": False, "offset": 0, "request_file": None}
    args = list(rest)
    while args:
        flag = args.pop(0)
        if flag == "--only" and args:
            flags["only"] = [x for x in args.pop(0).split(",") if x]
        elif flag in ("--detach", "--follow"):
            flags[flag[2:]] = True
        elif flag == "--offset" and args and args[0].isdigit():
            flags["offset"] = int(args.pop(0))
        elif flag == "--request-file" and args:
            flags["request_file"] = args.pop(0)
        else:
            raise SetupError(f"apply takes --only id,id, --detach, --follow [--offset N] (not {flag})")
    if flags["follow"] and (flags["detach"] or flags["only"]):
        raise SetupError("apply --follow only takes --offset")
    return flags


def apply_detached(ctx: Context, request: dict, only: list[str] | None, out: Any) -> int:
    """Start the setup in the background and follow it (a running one is followed instead of a second start)."""
    def inline(req: dict, only_: list[str] | None) -> bool:
        lines: list[str] = []
        saved = ctx._out
        ctx._out = lines.append
        try:
            with Lock(ctx):
                ok = Engine(ctx).apply(req, only_)
        finally:
            ctx._out = saved
        ctx.write_file(detach.OUTPUT, "\n".join(lines + ["DONE" if ok else "FAILED"]) + "\n", 0o600, backup=False)
        return ok
    try:
        detach.start(ctx, request, only, inline)
    except SetupError as exc:
        if not detach.running(ctx):
            raise
        out(f"» {exc}")
    return detach.follow(ctx, out, 0)


def main(argv: list[str], *, ctx: Context | None = None, stdin: TextIO | None = None,
         stdout: TextIO | None = None) -> int:
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout

    def out(line: str) -> None:
        stdout.write(line + "\n")
        stdout.flush()

    try:
        opts, args = parse_options(argv)
    except SetupError as exc:
        out(f"! {exc}")
        return 2
    if not args:
        out(__doc__.strip())
        return 2
    cmd, rest = args[0], args[1:]
    streamed = cmd in ("apply", "nvidia-install", "stack")
    try:
        if ctx is None:
            ctx = make_context(opts, out)
        else:
            ctx._out = out
        if cmd == "status":
            out(dumps(status_json(Engine(ctx))))
            return 0
        if cmd == "schema":
            out(dumps(Engine(ctx).schema()))
            return 0
        if cmd == "apply":
            flags = apply_flags(rest)
            if flags["follow"]:
                return detach.follow(ctx, out, flags["offset"])
            if flags["request_file"]:
                request = detach.take_request(ctx, flags["request_file"])
            else:
                request = _read_json(stdin)
            if legacy.is_quorate1(request):
                request = legacy.from_quorate1(request)
            only = flags["only"]
            if flags["detach"]:
                return apply_detached(ctx, request, only, out)
            with Lock(ctx):
                ok = Engine(ctx).apply(request, only)
            if flags["request_file"]:
                detach.finish(ctx, ok)
            out("DONE" if ok else "FAILED")
            return 0 if ok else 1
        if cmd == "action":
            if len(rest) != 2:
                raise SetupError("action needs a module and an action name")
            result = Engine(ctx).action(rest[0], rest[1], _read_json(stdin))
            out(dumps(result))
            return 0
        if cmd == "tailscale-login":
            out(dumps(Engine(ctx).action("remote-access", "login", _read_json(stdin))))
            return 0
        if cmd == "nvidia-install":
            engine = Engine(ctx)
            gpu = engine.module("gpu")
            rc = gpu.nvidia_install(engine.view(gpu))          # type: ignore[attr-defined]
            out("DONE" if rc == 0 else "FAILED")
            return rc
        if cmd == "stack" and len(rest) == 2 and rest[0] in ("up", "down"):
            ctx.stacks.get(rest[1])
            if rest[0] == "up":
                return ctx.stacks.up(rest[1])
            return ctx.stacks.down(rest[1])
    except SetupError as exc:
        if streamed:
            out(f"! {exc}")
            out("FAILED")
        else:
            out(dumps({"error": str(exc)}))
            _say_on_stderr(str(exc))
        return 1
    except Exception as exc:  # noqa: BLE001 - a bug: one plain line for the page, the traceback for the log
        import traceback
        if ctx is not None:
            for line in traceback.format_exception(type(exc), exc, exc.__traceback__):
                ctx.log(line.rstrip())
        text = f"Quorate Setup went wrong inside ({type(exc).__name__}: {exc}); the details are in " \
               "/var/log/quorate/setup.log"
        if streamed:
            out(f"! {text}")
            out("FAILED")
        else:
            out(dumps({"error": text}))
            _say_on_stderr(text)
        return 1
    out(__doc__.strip())
    return 2
