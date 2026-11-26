"""Small shared pieces: a context with an optional root prefix and dry-run, atomic writes, a command runner."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from typing import Iterable, List, Optional, Sequence


class HelperError(Exception):
    """A problem explained in plain words; the CLI prints it and exits 1."""


class Result:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = ""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr

    @property
    def ok(self) -> bool:
        return self.returncode == 0


class Context:
    """Where and how to act.

    root     prefix for every absolute path (tests use a temporary folder; "/" on a real system)
    dry_run  print what would change, change nothing, run no command that changes the system
    runner   callable(argv, input=None) -> Result; tests pass a fake that records calls
    """

    def __init__(self, root: str = "/", dry_run: bool = False, runner=None, out=None, now=None):
        self.root = root or "/"
        self.dry_run = dry_run
        self.out = out or sys.stdout
        self.commands: List[List[str]] = []
        self.writes: List[str] = []
        self._runner = runner
        self._now = now

    # paths -------------------------------------------------------------------------------------------------
    def path(self, p: str) -> str:
        if self.root in ("", "/"):
            return p
        return os.path.join(self.root, p.lstrip("/"))

    def exists(self, p: str) -> bool:
        return os.path.exists(self.path(p))

    def read(self, p: str, default: Optional[str] = None) -> Optional[str]:
        try:
            with open(self.path(p), "r", encoding="utf-8") as f:
                return f.read()
        except (FileNotFoundError, NotADirectoryError):
            return default

    def read_json(self, p: str, default=None):
        text = self.read(p)
        if text is None:
            return default
        try:
            return json.loads(text)
        except ValueError:
            return default

    def now(self) -> float:
        return self._now if self._now is not None else time.time()

    # output ------------------------------------------------------------------------------------------------
    def say(self, msg: str) -> None:
        print(msg, file=self.out)

    # changes -----------------------------------------------------------------------------------------------
    def write(self, p: str, content: str, mode: int = 0o644, backup: bool = False) -> bool:
        """Write `content` to `p` atomically. Returns True if the file changed. Honors dry_run."""
        target = self.path(p)
        old = self.read(p)
        if old == content and _mode_of(target) == mode:
            return False
        self.writes.append(p)
        if self.dry_run:
            self.say("would write %s (%d bytes, mode %o)" % (p, len(content.encode("utf-8")), mode))
            return True
        d = os.path.dirname(target)
        os.makedirs(d, exist_ok=True)
        if backup and old is not None and not os.path.exists(target + ".quorate-orig"):
            with open(target + ".quorate-orig", "w", encoding="utf-8") as f:
                f.write(old)
        fd, tmp = tempfile.mkstemp(prefix=".quorate-", dir=d)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(content)
            os.chmod(tmp, mode)
            os.replace(tmp, target)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return True

    def remove(self, p: str) -> bool:
        target = self.path(p)
        if not os.path.lexists(target):
            return False
        self.writes.append(p)
        if self.dry_run:
            self.say("would remove %s" % p)
            return True
        os.unlink(target)
        return True

    def run(self, argv: Sequence[str], input: Optional[str] = None, changes: bool = True) -> Result:
        """Run a command. With dry_run, commands that change the system are only printed."""
        argv = list(argv)
        self.commands.append(argv)
        if self.dry_run and changes:
            self.say("would run: " + " ".join(shlex.quote(a) for a in argv))
            return Result(0, "", "")
        if self._runner is not None:
            return self._runner(argv, input)
        try:
            p = subprocess.run(argv, input=input, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               universal_newlines=True, check=False)
        except FileNotFoundError:
            return Result(127, "", "%s: command not found" % argv[0])
        return Result(p.returncode, p.stdout, p.stderr)


def _mode_of(path: str) -> Optional[int]:
    try:
        return os.stat(path).st_mode & 0o7777
    except OSError:
        return None


def dump_json(obj) -> str:
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def which(names: Iterable[str], ctx: Context, dirs=("/usr/bin", "/usr/sbin", "/bin", "/sbin")) -> Optional[str]:
    for n in names:
        for d in dirs:
            if ctx.exists(os.path.join(d, n)):
                return os.path.join(d, n)
    return None


def ini_quote(value: str) -> str:
    """Quote a string for a QSettings INI file (SDDM's theme.conf.user): one line, Qt escapes."""
    out = []
    for ch in value:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            continue
        elif ord(ch) < 0x20:
            continue
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'
