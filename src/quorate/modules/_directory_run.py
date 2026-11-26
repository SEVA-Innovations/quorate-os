#!/usr/bin/python3 -I
"""Run a FreeIPA installer with its passwords read from stdin, never from a command line (S8).

FreeIPA's installers take passwords only as options (ipa-client-install --password, ipa-server-install
--admin-password / --ds-password). Quorate never puts a secret on a command line, where every local user can read it
in /proc/<pid>/cmdline. So the directory module runs

    /usr/bin/python3 -I /usr/lib/quorate/python/quorate/modules/_directory_run.py ipa-client-install --unattended ...

with {"options": {"--password": "..."}} on stdin. This process adds the passwords to its own sys.argv (a Python
list; the kernel's copy of the command line, which /proc shows, keeps the original words) and runs the installed
tool in this same process with runpy, exactly as its own script would. The installer then hands the password to
kinit through a pipe (ipaclient/install/client.py: kinit_password). One FreeIPA path is not covered: enrolment with a
one-time password, where ipa-client-install itself starts `ipa-join -w <one-time password>` (client.py, ipa-join.c);
that password is single-use and spent by that call (docs/decisions/directory.md).

Standard library only. Nothing is logged: the installers' own logs mask the password options (nolog).
"""

from __future__ import annotations

import json
import os
import runpy
import sys

TOOLS = {
    "ipa-client-install": ("/usr/sbin/ipa-client-install", {"--password"}),
    "ipa-server-install": ("/usr/sbin/ipa-server-install", {"--admin-password", "--ds-password"}),
    "ipa-replica-install": ("/usr/sbin/ipa-replica-install", {"--admin-password", "--password"}),
}


def build_argv(tool: str, args: list[str], secrets: dict) -> list[str]:
    """The argv the tool sees in this process. Raises ValueError for an unknown tool or a non-password option."""
    if tool not in TOOLS:
        raise ValueError(f"not a FreeIPA installer Quorate runs: {tool}")
    path, allowed = TOOLS[tool]
    extra = []
    for option, value in (secrets or {}).items():
        if option not in allowed:
            raise ValueError(f"{option} is not a password option of {tool}")
        if not isinstance(value, str) or not value or "\n" in value:
            raise ValueError(f"{option}: empty or multi-line value")
        extra.append(f"{option}={value}")
    for word in args:
        if any(word.startswith(opt) for opt in allowed):
            raise ValueError(f"{word.split('=')[0]} must come on stdin, not on the command line")
    return [path] + list(args) + extra


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: _directory_run.py <ipa-client-install|ipa-server-install|ipa-replica-install> [options] "
              "< {\"options\": {\"--password\": \"...\"}}", file=sys.stderr)
        return 2
    try:
        data = json.loads(sys.stdin.read() or "{}")
        new_argv = build_argv(argv[1], argv[2:], data.get("options") or {})
    except (ValueError, AttributeError) as exc:
        print(f"quorate: {exc}", file=sys.stderr)
        return 2
    sys.stdin.close()
    sys.stdin = open(os.devnull)          # the installer must never wait for input (--unattended)
    sys.argv = new_argv
    try:
        runpy.run_path(new_argv[0], run_name="__main__")
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else (0 if code is None else 1)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
