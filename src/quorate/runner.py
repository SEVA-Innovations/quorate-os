"""Running commands: the real Runner, and FakeRunner for dry runs and tests (records every command, answers from
rules, never touches the system)."""

from __future__ import annotations

import shutil
import subprocess
from typing import Any, Callable, Iterable, NamedTuple, Sequence


class Call(NamedTuple):
    cmd: tuple
    input: str | None


def completed(cmd: Sequence[str], rc: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(list(cmd), rc, stdout, stderr)


class Runner:
    """Runs commands for real. run() never raises: a missing program is exit 127, a timeout exit 124."""

    dry_run = False

    def run(self, cmd: Sequence[str], *, input: str | None = None, timeout: float | None = 600,
            env: dict | None = None, cwd: str | None = None) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(list(cmd), input=input, capture_output=True, text=True, timeout=timeout, env=env,
                                  cwd=cwd)
        except FileNotFoundError as exc:
            return completed(cmd, 127, "", str(exc))
        except subprocess.TimeoutExpired:
            return completed(cmd, 124, "", f"{cmd[0]}: no answer after {timeout:.0f} s")
        except OSError as exc:
            return completed(cmd, 126, "", str(exc))

    def stream(self, cmd: Sequence[str], on_line: Callable[[str], None], *, env: dict | None = None,
               cwd: str | None = None, input: str | None = None) -> int:
        """Run and hand each output line (stdout and stderr together) to on_line as it comes."""
        try:
            proc = subprocess.Popen(list(cmd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                                    text=True, bufsize=1, env=env, cwd=cwd)
        except OSError as exc:
            on_line(f"{cmd[0]}: {exc}")
            return 127
        if input is not None and proc.stdin is not None:
            proc.stdin.write(input)
            proc.stdin.close()
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip()
            if line:
                on_line(line[-300:])
        return proc.wait()

    def which(self, name: str) -> str | None:
        return shutil.which(name)


Reply = Any   # a (rc, stdout, stderr) tuple, a CompletedProcess, a str (stdout) or a callable(cmd, input) -> Reply


class FakeRunner(Runner):
    """A runner for dry runs: records every command and answers from rules; nothing runs.

        fake = FakeRunner()
        fake.on("lsblk", stdout=json.dumps(tree))       # every command starting with these words
        fake.on("systemctl", "is-active", "smb", stdout="active\\n")
        fake.on("mount", rc=32, stderr="wrong fs type")
        fake.missing.add("firewall-cmd")                 # which() says it is not installed
        ...
        assert fake.ran("smbpasswd", "-a")                # some command started with these words
        fake.commands                                     # every command as one string, in order

    The most recently added matching rule answers; without one a command succeeds with no output. Programs named
    in `real` (e.g. ("openssl",)) do run, for tests that want real certificates in a temporary root."""

    dry_run = True

    def __init__(self, real: Iterable[str] = ()) -> None:
        self.calls: list[Call] = []
        self.rules: list[tuple[tuple, Reply]] = []
        self.missing: set[str] = set()
        self.real = set(real)
        self._runner = Runner()

    def on(self, *prefix: str, stdout: str = "", stderr: str = "", rc: int = 0, reply: Reply = None) -> FakeRunner:
        self.rules.append((tuple(prefix), reply if reply is not None else (rc, stdout, stderr)))
        return self

    def _answer(self, cmd: Sequence[str], input: str | None) -> subprocess.CompletedProcess:
        self.calls.append(Call(tuple(cmd), input))
        if cmd and cmd[0] in self.real:
            return self._runner.run(cmd, input=input)
        for prefix, reply in reversed(self.rules):
            if tuple(cmd[:len(prefix)]) == prefix:
                if callable(reply):
                    reply = reply(list(cmd), input)
                if isinstance(reply, subprocess.CompletedProcess):
                    return reply
                if isinstance(reply, str):
                    return completed(cmd, 0, reply, "")
                rc, out, err = reply
                return completed(cmd, rc, out, err)
        return completed(cmd, 0, "", "")

    def run(self, cmd: Sequence[str], *, input: str | None = None, timeout: float | None = 600,
            env: dict | None = None, cwd: str | None = None) -> subprocess.CompletedProcess:
        return self._answer(cmd, input)

    def stream(self, cmd: Sequence[str], on_line: Callable[[str], None], *, env: dict | None = None,
               cwd: str | None = None, input: str | None = None) -> int:
        proc = self._answer(cmd, input)
        for line in (proc.stdout or "").splitlines():
            if line.strip():
                on_line(line.rstrip())
        return proc.returncode

    def which(self, name: str) -> str | None:
        if name in self.missing:
            return None
        if name in self.real:
            return shutil.which(name)
        return f"/usr/bin/{name}"

    # ---------------------------------------------------------------------------------------------- for asserts
    @property
    def commands(self) -> list[str]:
        return [" ".join(c.cmd) for c in self.calls]

    def ran(self, *prefix: str) -> bool:
        return any(c.cmd[:len(prefix)] == prefix for c in self.calls)

    def find(self, *prefix: str) -> list[Call]:
        return [c for c in self.calls if c.cmd[:len(prefix)] == prefix]
