"""fapolicyd (the application allow-list, NIST SP 800-171 3.4.8) in "enforce" on the DOD editions (Jim, 26 Nov) while
Quorate's own programs, Docker and the containers keep running. Owner: I1 for the compliance module (S4's).

What runs is decided by fapolicyd's own rules (/etc/fapolicyd/rules.d, from the fapolicyd package): a program or
script may run when it is *trusted* (installed by an RPM: rpmdb, or listed in a trust file). Quorate adds:

  /etc/fapolicyd/rules.d/35-quorate.rules   before the package's 40-bad-elf .. 90-deny-execute:
      Docker's daemons and runtime (dockerd, containerd, containerd-shim-runc-v2, runc, docker-init/-proxy) may run
      what is inside the containers, and anything under Docker's and containerd's data folders may run.
      Trade-off (said in the report): the container images are not checked by fapolicyd; what runs in them is
      decided by the images Quorate pins and loads (offline images: checksums), by Docker's isolation and SELinux.
      Only root can write under /var/lib/docker and /var/lib/containerd.
      Folders other modules register (CIPHER's kit scripts, /srv/cipher/scripts: bash, sh and python scripts no
      RPM owns): the interpreters may run the scripts there. By path, not checksum, because CIPHER's own update
      replaces them while it runs; the folder is root's (Quorate copies the kit as root).
  /etc/fapolicyd/trust.d/quorate-allowed     what an administrator allowed with one click (action "allow"), by
      SHA-256: a changed file is blocked again.

Quorate's own programs (/usr/libexec/quorate, /usr/lib/quorate/python, the units) come from the quorate-os RPM and
are trusted through rpmdb; driver packs install RPMs too (dnf updates fapolicyd's database).

Blocked (or, in "watch", would-be-blocked) programs are read from the audit log (FANOTIFY records,
`ausearch -m FANOTIFY`), kept in /var/lib/quorate/compliance/fapolicyd-blocked.json and shown in status as
fapolicyd.blocked with the action "allow".
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

RULES = "/etc/fapolicyd/rules.d/35-quorate.rules"
TRUST_DIR = "/etc/fapolicyd/trust.d"
REGISTRY = "/etc/quorate/compliance/fapolicyd-trust.json"           # {name: [paths]} Quorate trusts by hash
BLOCKED = "/var/lib/quorate/compliance/fapolicyd-blocked.json"
ALLOWED_NAME = "allowed"
CONTAINER_RUNTIMES = ("/usr/bin/dockerd", "/usr/bin/containerd", "/usr/bin/containerd-shim-runc-v2",
                      "/usr/bin/runc", "/usr/bin/docker-init", "/usr/bin/docker-proxy")
CONTAINER_DATA = ("/var/lib/docker/", "/var/lib/containerd/")
NEVER_ALLOW = ("/tmp/", "/var/tmp/", "/dev/shm/", "/run/user/", "/proc/")    # world-writable: one click must not
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")


def rules_text(folders: dict[str, list[str]] | None = None) -> str:
    lines = ["# Made by Quorate Setup (Compliance): what fapolicyd lets run besides the trusted (RPM) programs.",
             "# Written again on every Apply. Docs: quorate/modules/_compliance_fapolicyd.py (the trade-off).",
             "# Docker's runtime starts the containers' programs; the images are checked by Quorate's pins and",
             "# checksums, isolated by Docker and SELinux, not by fapolicyd."]
    for exe in CONTAINER_RUNTIMES:
        lines.append(f"allow perm=any exe={exe} : all")
    for folder in CONTAINER_DATA:
        lines.append(f"allow perm=any all : dir={folder}")
    for name, paths in sorted((folders or {}).items()):
        for folder in paths:
            lines.append(f"# {name}: scripts Quorate put there and runs on the host")
            lines.append(f"allow perm=any all : dir={folder.rstrip('/')}/ ftype=%languages")
    return "\n".join(lines) + "\n"


def folders(ctx: Any) -> dict[str, list[str]]:
    data = ctx.read_json(REGISTRY, {}) or {}
    raw = data.get("folders") if isinstance(data.get("folders"), dict) else {}
    return {k: [str(p) for p in v if allowable(str(p).rstrip("/") + "/x") is None]
            for k, v in raw.items() if NAME.match(k) and isinstance(v, list)}


def allow_folder(ctx: Any, name: str, paths: list[str]) -> bool:
    """Let the interpreters run the scripts in these folders (path rules in 35-quorate.rules), for module `name`;
    the rules are written and loaded at once when fapolicyd is set up. True when the rules changed."""
    trust_file(name)                                     # checks the name
    data = ctx.read_json(REGISTRY, {}) or {}
    data.setdefault("folders", {})[name] = sorted({p.rstrip("/") for p in paths if p.startswith("/")})
    ctx.mkdir("/etc/quorate/compliance", 0o755)
    ctx.write_json(REGISTRY, data, mode=0o644)
    if not ctx.exists("/etc/fapolicyd/rules.d") and not ctx.exists(RULES):
        return False
    changed = ctx.write_file(RULES, rules_text(folders(ctx)), 0o644, backup=False)
    if changed and ctx.which("fagenrules"):
        ctx.run(["fagenrules", "--load"], check=False, timeout=120)
    return changed


def trust_file(name: str) -> str:
    if not NAME.match(name or ""):
        raise ValueError(f"bad trust file name {name!r}")
    return f"quorate-{name}"


def registry(ctx: Any) -> dict:
    """{name: [paths]} trusted by checksum (the "trust" part of the registry)."""
    data = ctx.read_json(REGISTRY, {}) or {}
    raw = data.get("trust") if isinstance(data.get("trust"), dict) else {}
    return {k: [str(p) for p in v] for k, v in raw.items() if isinstance(v, list) and NAME.match(k)}


def trust(ctx: Any, name: str, paths: list[str], *, update: bool = True) -> bool:
    """Trust these files/folders (by SHA-256, again: a changed file gets its new hash) in the trust file
    quorate-<name>, and remember them so every Compliance apply trusts them again. False without fapolicyd."""
    tf = trust_file(name)
    paths = [p for p in paths if p and ctx.exists(p)]
    data = ctx.read_json(REGISTRY, {}) or {}
    reg = data.setdefault("trust", {})
    reg[name] = sorted(set(paths) | (set(reg.get(name, [])) if name == ALLOWED_NAME else set()))
    ctx.mkdir("/etc/quorate/compliance", 0o755)
    ctx.write_json(REGISTRY, data, mode=0o644)
    if not ctx.which("fapolicyd-cli"):
        return False
    for path in paths:
        ctx.run(["fapolicyd-cli", "--file", "delete", path, "--trust-file", tf], check=False, timeout=120)
        ctx.run(["fapolicyd-cli", "--file", "add", path, "--trust-file", tf], check=False, timeout=300)
    if update:
        ctx.run(["fapolicyd-cli", "--update"], check=False, timeout=60)
    return True


def trust_all(ctx: Any) -> int:
    """Every registered path again (at each Compliance apply): what other modules asked for while fapolicyd was not
    set up yet, and files that changed since. Returns how many paths."""
    n = 0
    for name, paths in registry(ctx).items():
        trust(ctx, name, paths, update=False)
        n += len(paths)
    if n and ctx.which("fapolicyd-cli"):
        ctx.run(["fapolicyd-cli", "--update"], check=False, timeout=60)
    return n


# ------------------------------------------------------------------------------------------------ blocked
def parse_denials(text: str, permissive: bool = False) -> list[dict]:
    """`ausearch -m FANOTIFY -i` output -> [{path, exe, at}] for the decisions that denied. In permissive mode
    ("watch") fapolicyd answers allow but still audits what its deny rules match (the default rules audit nothing
    else), so those count as would-be blocked."""
    out = []
    wanted = ("deny", "2") + (("allow", "1") if permissive else ())
    for block in re.split(r"^-{4,}\s*$", text or "", flags=re.M):
        fan = re.search(r"type=FANOTIFY .*?resp=(\S+)", block)
        if not fan or fan.group(1) not in wanted:
            continue
        name = re.search(r"type=PATH .*?\bname=(\S+)", block)
        exe = re.search(r"type=SYSCALL .*?\bexe=(\S+)", block)
        when = re.search(r"msg=audit\(([^)]+)\)", block)
        if name:
            out.append({"path": name.group(1).strip('"'), "exe": exe.group(1).strip('"') if exe else "",
                        "at": when.group(1).rsplit(":", 1)[0] if when else ""})
    return out


def refresh_blocked(ctx: Any, since: str = "recent", permissive: bool = False) -> list[dict]:
    """Read the new denials from the audit log into the blocked list (newest first, at most 50, one row per path
    with a count); paths allowed since then drop out."""
    rows = {r["path"]: r for r in blocked(ctx)}
    if ctx.which("ausearch"):
        res = ctx.run(["ausearch", "-m", "FANOTIFY", "-ts", since, "-i"], check=False, timeout=60)
        for d in parse_denials(res.stdout or "", permissive):
            row = rows.get(d["path"]) or {"path": d["path"], "exe": d["exe"], "count": 0, "first": d["at"]}
            row.update(count=int(row.get("count") or 0) + 1, last=d["at"], exe=d["exe"] or row.get("exe", ""))
            rows[d["path"]] = row
    allowed = set(registry(ctx).get(ALLOWED_NAME, []))
    out = [r for r in rows.values() if r["path"] not in allowed and not any(
        r["path"].startswith(p.rstrip("/") + "/") for p in allowed)]
    out.sort(key=lambda r: str(r.get("last") or ""), reverse=True)
    out = out[:50]
    ctx.mkdir("/var/lib/quorate/compliance", 0o700)
    ctx.write_json(BLOCKED, {"updated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "blocked": out}, mode=0o600)
    return out


def blocked(ctx: Any) -> list[dict]:
    data = ctx.read_json(BLOCKED, {}) or {}
    return [r for r in data.get("blocked") or [] if isinstance(r, dict) and r.get("path")]


def allowable(path: str) -> str | None:
    """Why this path may not be allowed with one click (None: it may)."""
    if not path.startswith("/") or ".." in path.split("/") or "\n" in path:
        return "Give the full path of the program."
    if any(path.startswith(p) for p in NEVER_ALLOW):
        return "Programs in folders everyone can write to (like /tmp) are never allowed: move it somewhere safe first."
    return None


def public(ctx: Any, mode: str) -> dict:
    rows = blocked(ctx)
    return {"mode": mode, "rules": RULES, "blocked": [{**r, "action": "allow"} for r in rows],
            "allowed": registry(ctx).get(ALLOWED_NAME, []), "folders": folders(ctx)}


def dumps(data: Any) -> str:
    return json.dumps(data, sort_keys=True)
