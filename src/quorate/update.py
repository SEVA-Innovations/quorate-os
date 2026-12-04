"""Quorate updates (`quorate-update`): Quorate's packages come from the Quorate repository on GitHub (its `packages`
branch: one dnf repository per base and architecture, made by build/release-packages.sh with every release) or
from a Quorate stick, and dnf upgrades the machine with them.

  quorate-update [-y]                   fetch from the configured source, add the packages the edition gained,
                                        then `dnf upgrade` (Quorate, and the base's own updates when online)
  quorate-update --check [--quiet]      fetch only, and list the Quorate updates waiting (the daily timer does this)
  quorate-update --from media [DIR]     this once from a Quorate stick (the Master or an edition image): plug it in,
                                        or give the folder it is mounted at; nothing is downloaded from GitHub
  quorate-update --from github          this once from GitHub, whatever SOURCE says
  quorate-update --token                store a read-only GitHub token (the repository is private), asked for here
  quorate-update --source github|media|off
  quorate-update --status [--json]

After a fetch from GitHub, /etc/yum.repos.d/quorate-update.repo points at the fetched packages, so a plain
`sudo dnf upgrade` installs them too (quorate-update.timer fetches once a day; it never installs anything).
CIPHER's kit package is never taken from GitHub: CIPHER comes from a stick or the Control Center's kit upload.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Sequence

CONF = "/etc/quorate/update.conf"
TOKEN = "/etc/quorate/update-token"
STATE = "/var/lib/quorate/update"
TIMER = "quorate-update.timer"
REPO_FILE = "/etc/yum.repos.d/quorate-update.repo"
LOG = "/var/log/quorate/update.log"
EDITION_FILE = "/etc/quorate/edition"
REPO_ID = "quorate-update"
NEVER_FROM_GITHUB = ("quorate-cipher",)
DEFAULTS = {"SOURCE": "github", "REPOSITORY": "https://github.com/SEVA-Innovations/quorate-os.git",
            "BRANCH": "packages", "AUTO_CHECK": "yes"}
MEDIA_ROOTS = ("/run/media", "/media", "/mnt", "/run/install", "/run/quorate/update-media")

Runner = Callable[..., subprocess.CompletedProcess]


class UpdateError(Exception):
    pass


class Updater:
    def __init__(self, root: str = "/", run: Runner | None = None, out=sys.stdout, arch: str | None = None):
        self.root = Path(root)
        self._run = run or subprocess.run
        self.out = out
        self.arch = arch or os.environ.get("QUORATE_UPDATE_ARCH") or os.uname().machine

    # ---------------------------------------------------------------------------------------------- basics
    def p(self, path: str) -> Path:
        return self.root / path.lstrip("/")

    def say(self, text: str) -> None:
        print(text, file=self.out, flush=True)
        try:
            log = self.p(LOG)
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
        except OSError:
            pass

    def run(self, cmd: Sequence[str], env: dict | None = None, check: bool = False,
            capture: bool = True) -> subprocess.CompletedProcess:
        full_env = dict(os.environ, **(env or {}))
        return self._run(list(cmd), env=full_env, check=check, text=True,
                         capture_output=capture)

    def conf(self) -> dict[str, str]:
        values = dict(DEFAULTS)
        try:
            text = self.p(CONF).read_text()
        except OSError:
            return values
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if "=" in line:
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip().strip("'\"")
        return values

    def set_conf(self, key: str, value: str) -> None:
        path = self.p(CONF)
        lines = path.read_text().splitlines() if path.exists() else []
        done = False
        for i, line in enumerate(lines):
            if re.match(rf"\s*{re.escape(key)}\s*=", line):
                lines[i] = f"{key}={value}"
                done = True
        if not done:
            lines.append(f"{key}={value}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n")

    def os_release(self) -> dict[str, str]:
        for name in ("/etc/os-release", "/usr/lib/os-release"):
            try:
                text = self.p(name).read_text()
            except OSError:
                continue
            return {k: v.strip().strip('"') for k, _, v in (ln.partition("=") for ln in text.splitlines()) if k}
        return {}

    def platform(self) -> tuple[str, str]:
        """(base, family): ('fedora45', 'fedora') or ('el10', 'el'), from PLATFORM_ID (platform:f45, platform:el10)."""
        osr = self.os_release()
        m = re.match(r"platform:(f|el)(\d+)$", osr.get("PLATFORM_ID", ""))
        if m:
            return (f"fedora{m.group(2)}", "fedora") if m.group(1) == "f" else (f"el{m.group(2)}", "el")
        like = f"{osr.get('ID', '')} {osr.get('ID_LIKE', '')}".split()
        family = "el" if {"rhel", "centos"} & set(like) else "fedora"
        for macro in (("%rhel",) if family == "el" else ("%fedora",)):
            r = self.run(["rpm", "-E", macro])
            if r.returncode == 0 and r.stdout.strip().isdigit():
                return (f"{family if family == 'el' else 'fedora'}{r.stdout.strip()}", family)
        raise UpdateError("cannot tell this machine's base (no PLATFORM_ID in /etc/os-release)")

    def edition(self) -> str:
        try:
            return self.p(EDITION_FILE).read_text().strip()
        except OSError:
            return self.os_release().get("VARIANT_ID", "")

    def dnf5(self) -> bool:
        r = self.run(["dnf", "--version"])
        return "dnf5" in (r.stdout + r.stderr).lower()

    # ---------------------------------------------------------------------------------------------- GitHub
    def token(self) -> str:
        try:
            return self.p(TOKEN).read_text().strip()
        except OSError:
            return ""

    def store_token(self, token: str) -> None:
        token = token.strip()
        if not re.fullmatch(r"[A-Za-z0-9_\-]{20,255}", token):
            raise UpdateError("that does not look like a GitHub token (ghp_... or github_pat_...)")
        path = self.p(TOKEN)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(token + "\n")
        os.chmod(path, 0o600)

    def git_env(self) -> dict[str, str]:
        """The token as an HTTP header in git's environment (not on a command line other users can read)."""
        env = {"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/bin/true"}
        token = self.token()
        if token:
            basic = base64.b64encode(f"quorate:{token}".encode()).decode()
            env.update({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
                        "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}"})
        return env

    def fetch_github(self, conf: dict[str, str]) -> Path:
        """The packages branch, shallow, into /var/lib/quorate/update/packages; returns this machine's repository."""
        base, _ = self.platform()
        dest = self.p(STATE) / "packages"
        env = self.git_env()
        if not (dest / ".git").is_dir():
            dest.mkdir(parents=True, exist_ok=True)
            self.run(["git", "-C", str(dest), "init", "-q"], check=True)
        self.run(["git", "-C", str(dest), "remote", "remove", "origin"])
        self.run(["git", "-C", str(dest), "remote", "add", "origin", conf["REPOSITORY"]], check=True)
        r = self.run(["git", "-C", str(dest), "fetch", "-q", "--depth", "1", "origin", conf["BRANCH"]], env=env)
        if r.returncode != 0:
            err = (r.stderr or "").strip().splitlines()
            why = err[-1] if err else "git fetch failed"
            if not self.token() and re.search(r"not found|authentication|could not read|403|401", why, re.I):
                why += " - the repository is private: run `sudo quorate-update --token` with a read-only token"
            raise UpdateError(f"could not fetch {conf['REPOSITORY']} ({conf['BRANCH']}): {why}")
        self.run(["git", "-C", str(dest), "checkout", "-q", "-f", "FETCH_HEAD"], check=True)
        self.run(["git", "-C", str(dest), "clean", "-q", "-fdx"])
        head = self.run(["git", "-C", str(dest), "log", "-1", "--format=%h %s"]).stdout.strip()
        repo = dest / f"{base}-{self.arch}"
        if not (repo / "repodata" / "repomd.xml").is_file():
            raise UpdateError(f"the packages branch has no repository for {base}-{self.arch} ({head})")
        self.say(f"GitHub: {head}")
        return repo

    def write_repo_file(self, repo: Path) -> None:
        baseurl = "file://" + "/" + str(repo.relative_to(self.root)).lstrip("/") if self.root != Path("/") \
            else f"file://{repo}"
        text = (f"# Written by quorate-update: Quorate's packages fetched from GitHub ({STATE}/packages).\n"
                f"[{REPO_ID}]\nname=Quorate updates (GitHub)\nbaseurl={baseurl}\nenabled=1\ngpgcheck=0\n"
                f"repo_gpgcheck=0\nmetadata_expire=0\nskip_if_unavailable=1\n"
                f"excludepkgs={','.join(NEVER_FROM_GITHUB)}\n")
        path = self.p(REPO_FILE)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    # ---------------------------------------------------------------------------------------------- media
    def media_repo_candidates(self, top: Path, base: str, family: str) -> list[Path]:
        """Where a Quorate stick keeps this base's packages: the Master r5 (<arch>/<fedora|el>/quorate-repo),
        the Master r1-r4 (quorate-repo-<base tag>), an edition image (quorate-repo)."""
        found = [top / self.arch / family / "quorate-repo"]
        prefixes = ("fedora",) if family == "fedora" else ("almalinux", "rocky", "rhel", "el")
        found += sorted(d for d in top.glob("quorate-repo-*") if d.name[len("quorate-repo-"):].startswith(prefixes)
                        and (not d.name.endswith(("x86_64", "aarch64")) or d.name.endswith(self.arch)))
        found.append(top / "quorate-repo")
        return [d for d in found if (d / "repodata" / "repomd.xml").is_file()]

    def mounted(self) -> list[Path]:
        try:
            lines = self.p("/proc/mounts").read_text().splitlines()
        except OSError:
            return []
        points = []
        for line in lines:
            parts = line.split()
            if len(parts) > 1:
                mp = parts[1].replace("\\040", " ")
                if mp.startswith(MEDIA_ROOTS):
                    points.append(self.p(mp))
        return points

    def mount_stick(self) -> Path | None:
        """A Quorate stick that is plugged in but not mounted: mount it read-only by its label."""
        r = self.run(["blkid", "-o", "export", "-t", "TYPE=iso9660"])
        dev = label = None
        for block in (r.stdout or "").split("\n\n"):
            fields = dict(ln.split("=", 1) for ln in block.splitlines() if "=" in ln)
            if fields.get("LABEL", "").startswith("Quorate"):
                dev, label = fields.get("DEVNAME"), fields["LABEL"]
                break
        if not dev:
            return None
        mp = self.p("/run/quorate/update-media")
        mp.mkdir(parents=True, exist_ok=True)
        if self.run(["mount", "-o", "ro", dev, str(mp)]).returncode != 0:
            raise UpdateError(f"could not mount the Quorate stick {label} ({dev})")
        self.say(f"Mounted the Quorate stick {label} ({dev}) read-only at /run/quorate/update-media")
        return mp

    def find_media(self, where: str | None) -> tuple[Path, Path]:
        """(the stick's top folder, this base's repository on it)."""
        base, family = self.platform()
        tops = [self.p(where)] if where else self.mounted()
        if not where and not any(self.media_repo_candidates(t, base, family) for t in tops):
            mp = self.mount_stick()
            if mp:
                tops = [mp]
        for top in tops:
            repos = self.media_repo_candidates(top, base, family)
            if repos:
                return top, repos[0]
        raise UpdateError(f"no Quorate stick with packages for {base} {self.arch} found"
                          f"{' at ' + where if where else ' (plug it in, or give the folder it is mounted at)'}")

    # ---------------------------------------------------------------------------------------------- edition list
    def edition_packages(self, repo: Path, top: Path | None) -> list[str]:
        """What the edition installs: editions/<edition>.txt next to a GitHub repository, or the stick's
        kickstart %packages."""
        ed = self.edition()
        if not ed:
            return []
        listed = repo / "editions" / f"{ed}.txt"
        if listed.is_file():
            return [ln.strip() for ln in listed.read_text().splitlines() if ln.strip() and not ln.startswith("#")]
        if top is None:
            return []
        for ks in (repo.parent / "ks" / f"{ed}.ks", top / self.arch / repo.parent.name / "ks" / f"{ed}.ks",
                   top / "ks" / f"{ed}.ks"):
            if ks.is_file():
                return parse_ks_packages(ks.read_text())
        return []

    def missing(self, names: list[str]) -> list[str]:
        r = self.run(["rpm", "-qa", "--qf", "%{NAME}\\n"])
        have = set((r.stdout or "").split())
        return [n for n in names if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+\-]*", n) and n not in have]

    # ---------------------------------------------------------------------------------------------- dnf
    def dnf(self, args: list[str], one_off: Path | None, yes: bool) -> int:
        cmd = ["dnf"]
        if one_off is not None:
            cmd += [f"--repofrompath={REPO_ID}-once,file://{one_off}", f"--setopt={REPO_ID}-once.gpgcheck=0",
                    f"--setopt={REPO_ID}-once.priority=1"]
        cmd += ["--setopt=skip_if_unavailable=True"] + (["-y"] if yes else []) + args
        self.say("$ " + " ".join(cmd))
        return self.run(cmd, capture=False).returncode

    def check_updates(self, one_off: Path | None) -> list[str]:
        repo_opts = ([f"--repofrompath={REPO_ID}-once,file://{one_off}", f"--setopt={REPO_ID}-once.gpgcheck=0",
                      f"--repo={REPO_ID}-once"] if one_off else [f"--repo={REPO_ID}"])
        r = self.run(["dnf", "-q", "check-update", "--refresh"] + repo_opts)
        return [ln.split()[0] for ln in (r.stdout or "").splitlines()
                if ln.strip() and not ln.startswith((" ", "Obsoleting", "Last metadata")) and "." in ln.split()[0]]

    # ---------------------------------------------------------------------------------------------- commands
    def source_repo(self, source: str, media_dir: str | None) -> tuple[Path, Path | None, Path | None]:
        """(repository, the stick's top or None, one-off path for dnf or None)."""
        conf = self.conf()
        if source == "github":
            repo = self.fetch_github(conf)
            self.write_repo_file(repo)
            return repo, None, None
        if source == "media":
            top, repo = self.find_media(media_dir)
            self.say(f"Quorate stick: {repo}")
            return repo, top, repo
        raise UpdateError("updates are off (SOURCE=off in /etc/quorate/update.conf): "
                          "use --from github or --from media, or --source github")

    def update(self, source: str, media_dir: str | None, yes: bool, check_only: bool, quiet: bool) -> int:
        repo, top, one_off = self.source_repo(source, media_dir)
        waiting = self.check_updates(one_off)
        new = self.missing([n for n in self.edition_packages(repo, top)
                            if source != "github" or n not in NEVER_FROM_GITHUB])
        state = {"checked": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "source": source, "updates": waiting,
                 "new_packages": new}
        try:
            self.p(STATE).mkdir(parents=True, exist_ok=True)
            (self.p(STATE) / "last-check.json").write_text(json.dumps(state, indent=1) + "\n")
        except OSError:
            pass
        if check_only:
            if waiting or new or not quiet:
                self.say(f"Quorate updates waiting: {', '.join(waiting) if waiting else 'none'}")
                if new:
                    self.say(f"Packages the edition gained: {', '.join(new)}")
                if waiting or new:
                    self.say("Install them with `sudo quorate-update` (or `sudo dnf upgrade`).")
            return 0
        rc = 0
        if new:
            self.say(f"Adding what the {self.edition()} edition now includes: {', '.join(new)}")
            skip = ["--skip-unavailable"] if self.dnf5() else ["--setopt=strict=0"]
            rc = self.dnf(["install"] + skip + new, one_off, yes)
        rc = self.dnf(["upgrade", "--refresh"], one_off, yes) or rc
        self.ensure_timer()
        if rc == 0:
            self.say("Done. If the kernel or quorate-hardware was updated, restart the machine.")
        return rc

    def ensure_timer(self) -> None:
        """The daily check on, when AUTO_CHECK=yes. Installs from the Master r1-r5 have it off (80-quorate.preset
        did not name it, so the kickstart's `systemctl preset` disabled it), and an upgrade does not run the preset
        again: the first `quorate-update` on such a machine switches it on."""
        if self.conf().get("AUTO_CHECK", "yes") == "no":
            return
        proc = self.run(["systemctl", "is-enabled", TIMER])
        if (proc.stdout or "").strip() in ("enabled", "static", "alias", "indirect"):
            return
        if self.run(["systemctl", "enable", "--now", TIMER]).returncode == 0:
            self.say(f"Daily update check switched on ({TIMER}).")

    def status(self, as_json: bool) -> int:
        conf = self.conf()
        state = {}
        try:
            state = json.loads((self.p(STATE) / "last-check.json").read_text())
        except (OSError, ValueError):
            pass
        head = ""
        if (self.p(STATE) / "packages" / ".git").is_dir():
            head = self.run(["git", "-C", str(self.p(STATE) / "packages"), "log", "-1", "--format=%h %cs %s"]).stdout.strip()
        info = {"source": conf["SOURCE"], "repository": conf["REPOSITORY"], "branch": conf["BRANCH"],
                "token": bool(self.token()), "fetched": head, "last_check": state}
        if as_json:
            print(json.dumps(info, indent=1), file=self.out)
        else:
            print(f"Source: {info['source']}  ({info['repository']}, branch {info['branch']}; "
                  f"token {'stored' if info['token'] else 'not set'})", file=self.out)
            print(f"Fetched: {head or 'nothing yet'}", file=self.out)
            if state:
                print(f"Last check: {state.get('checked')} from {state.get('source')}: "
                      f"{len(state.get('updates', []))} update(s) waiting", file=self.out)
        return 0


def parse_ks_packages(text: str) -> list[str]:
    names, inside = [], False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("%packages"):
            inside = True
            continue
        if inside and s.startswith("%end"):
            break
        if inside and s and not s.startswith(("#", "-", "@", "%")):
            names.append(s.split()[0])
    return names


def main(argv: list[str] | None = None, updater: Updater | None = None) -> int:
    ap = argparse.ArgumentParser(prog="quorate-update", description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-y", "--yes", action="store_true", help="do not ask before installing")
    ap.add_argument("--check", action="store_true", help="fetch only, and list the updates waiting")
    ap.add_argument("--quiet", action="store_true", help="(with --check) say nothing when nothing is waiting")
    ap.add_argument("--from", dest="source", choices=("github", "media"), help="the source this once")
    ap.add_argument("media_dir", nargs="?", help="(with --from media) the folder the stick is mounted at")
    ap.add_argument("--token", action="store_true", help="store a read-only GitHub token")
    ap.add_argument("--source", dest="set_source", choices=("github", "media", "off"), help="change the source")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    u = updater or Updater()
    try:
        if args.status:
            return u.status(args.json)
        if os.geteuid() != 0 and updater is None:
            raise UpdateError("run it as root: sudo quorate-update")
        if args.token:
            u.store_token(os.environ.get("QUORATE_UPDATE_TOKEN") or getpass.getpass("GitHub token (read-only): "))
            u.say(f"Token stored in {TOKEN} (root only).")
            return 0
        if args.set_source:
            u.set_conf("SOURCE", args.set_source)
            u.say(f"Update source: {args.set_source}")
            return 0
        conf = u.conf()
        source = args.source or conf["SOURCE"]
        if args.check and not args.source and conf.get("AUTO_CHECK", "yes") == "no":
            return 0
        if args.check and source == "off":
            return 0
        return u.update(source, args.media_dir, args.yes, args.check, args.quiet)
    except UpdateError as exc:
        u.say(f"quorate-update: {exc}")
        # the daily check must not fail the timer for being offline or without a token
        return 0 if args.check and args.quiet else 1
