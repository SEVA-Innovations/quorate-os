"""Updates: the system's security updates on a timer (dnf5-automatic on Fedora, dnf-automatic on EL), and what
Watchtower does with the app images (core stack). Consumer editions update both by themselves; DOD editions
install security updates but only report new app images (changes to the apps go through change control)."""

from __future__ import annotations

import re
import time

from quorate.module import Module, SetupError
from quorate.schema import field, info, option

CONF = "/etc/dnf/automatic.conf"
CACHE = "/var/lib/quorate/updates.json"
CHECK_EVERY = 6 * 3600
INSTALL_UNIT = "quorate-updates-install"
INSTALL_LOG = "/var/log/quorate/updates-install.log"
TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
BASES = {
    "fedora": {"package": "dnf5-plugin-automatic", "timer": "dnf5-automatic.timer"},
    "el": {"package": "dnf-automatic", "timer": "dnf-automatic.timer"},
}


def automatic_conf(mode: str, reboot: str, base: str) -> str:
    """/etc/dnf/automatic.conf. On Fedora (dnf5) it overrides the defaults in /usr/share/dnf5/dnf5-plugins; on EL
    (dnf4) it is the whole file, so it says everything dnf-automatic needs."""
    upgrade_type = "security" if mode == "security" else "default"
    apply_updates = "yes" if mode in ("security", "all") else "no"
    lines = ["# Made by Quorate Setup (Updates). A copy of the previous file is next to it.", "[commands]",
             f"upgrade_type = {upgrade_type}", "random_sleep = 0", "download_updates = yes",
             f"apply_updates = {apply_updates}", f"reboot = {reboot}", "", "[emitters]", "emit_via = stdio", ""]
    if base == "el":
        lines += ["[email]", "email_from = root@localhost", "email_to = root", "email_host = localhost", "",
                  "[base]", "debuglevel = 1", ""]
    return "\n".join(lines)


def timer_dropin(at: str) -> str:
    return ("# Made by Quorate Setup (Updates): when the system looks for updates.\n[Timer]\nOnCalendar=\n"
            f"OnCalendar=*-*-* {at}:00\nRandomizedDelaySec=20m\nPersistent=true\n")


def watchtower_env(policy: str) -> dict[str, str]:
    """auto: update the app images at 4 AM; notify: only look (the log says what is new); off: touch nothing
    (Watchtower only updates containers labelled for it, and none are)."""
    return {"WATCHTOWER_MONITOR_ONLY": "true" if policy == "notify" else "false",
            "WATCHTOWER_LABEL_ENABLE": "true" if policy == "off" else "false"}


def count_updates(text: str | None) -> int:
    return len([line for line in (text or "").splitlines()
                if re.match(r"^\S+\.\S+\s+\S+\s+\S+", line) and not line.startswith(("Obsoleting", "Last"))])


class Updates(Module):
    id = "updates"
    title = "Updates"
    summary = "Security updates for the system, and new versions of the apps."
    group = "Security"
    order = 90

    def schema(self, ctx):
        supported = ctx.base in BASES
        fields = []
        if supported:
            fields += [
                field("os", "select", "System updates", default="security", options=[
                    option("security", "Install security updates by themselves"),
                    option("all", "Install all updates by themselves"),
                    option("download", "Download them; I install them (Cockpit > Software updates)"),
                    option("off", "Do nothing; I look myself"),
                ]),
                field("time", "text", "When to look (24-hour time)", default="03:30", pattern=TIME.pattern,
                      error="When to look: write it as HH:MM, e.g. 03:30"),
                field("reboot", "select", "Restart after updates", default="never", options=[
                    option("never", "Never (Cockpit says when a restart is needed)"),
                    option("when-needed", "When an update needs it (the kernel, for instance)"),
                ]),
            ]
        else:
            fields.append(info("This system's own updates (DGX OS) stay as they are; Quorate does not change them."))
        fields.append(field("stacks", "select", "App updates", default="notify" if ctx.is_dod else "auto", options=[
            option("auto", "Update the apps by themselves at 4 AM"),
            option("notify", "Only check for new versions (the Watchtower log lists them)"),
            option("off", "Do not check"),
        ]))
        return {"fields": fields}

    def status(self, ctx):
        spec = BASES.get(ctx.base)
        cached = ctx.read_json(CACHE, {}) or {}
        return {"os": ctx.config.get("os"), "stacks": ctx.config.get("stacks"),
                "timer": ctx.unit_active(spec["timer"]) if spec else None,
                "time": ctx.config.get("time", "03:30") if spec else None,
                "pending": cached.get("pending"), "checked_at": cached.get("checked_at"),
                "reboot_needed": cached.get("reboot_needed"),
                "installing": bool(spec) and ctx.unit_active(INSTALL_UNIT),
                "actions": ["install", "check"] if spec else []}

    # ------------------------------------------------------------------------------------------ actions
    def actions(self):
        return {"check": self.check, "install": self.install}

    def check(self, ctx, payload):
        """Look for updates now (from the repositories, so it needs them reachable): {pending, checked_at}."""
        spec = BASES.get(ctx.base)
        if not spec:
            return {"ok": False, "message": "This system's own updates (DGX OS) are not Quorate's: use apt."}
        proc = ctx.run(["dnf", "-q", "check-update", "--refresh"], check=False, timeout=600)
        if proc.returncode not in (0, 100):
            return {"ok": False, "message": "The update repositories did not answer (no internet, or this server "
                                            "is offline): nothing was checked."}
        out = {"pending": count_updates(proc.stdout), "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "reboot_needed": self.reboot_needed(ctx)}
        ctx.write_json(CACHE, {**out, "at": time.time()}, mode=0o644)
        n = out["pending"]
        return {"ok": True, "message": "Everything is up to date." if not n else
                f"{n} update{'s are' if n != 1 else ' is'} waiting.", "values": out}

    def install(self, ctx, payload):
        """Install the updates now, in the background (it survives a closed browser); what is installed follows
        the System updates choice (security only, unless it is "all"). The log: /var/log/quorate/updates-install.log."""
        spec = BASES.get(ctx.base)
        if not spec:
            return {"ok": False, "message": "This system's own updates (DGX OS) are not Quorate's: use apt."}
        if ctx.unit_active(INSTALL_UNIT):
            return {"ok": True, "message": "Updates are being installed already.", "values": {"log": INSTALL_LOG}}
        security = (ctx.config.get("os") or "security") != "all" and not payload.get("all")
        cmd = ["dnf", "-y", "upgrade"] + (["--security"] if security else [])
        ctx.mkdir("/var/log/quorate", 0o750)
        log = str(ctx.path(INSTALL_LOG))
        res = ctx.run(["systemd-run", f"--unit={INSTALL_UNIT}", "--collect", "--quiet",
                       f"--property=StandardOutput=append:{log}", f"--property=StandardError=append:{log}", *cmd],
                      check=False, timeout=60)
        if res.returncode != 0:
            raise SetupError("The update could not be started: " + ((res.stderr or res.stdout or "").strip()
                                                                    .splitlines() or ["systemd-run failed"])[-1])
        ctx.write_json(CACHE, {**(ctx.read_json(CACHE, {}) or {}), "at": 0}, mode=0o644)   # check again next time
        return {"ok": True, "message": ("Installing the security updates" if security else "Installing all updates")
                + " in the background; the server keeps running. Restart it afterwards if System says so.",
                "values": {"unit": INSTALL_UNIT, "log": INSTALL_LOG, "security_only": security}}

    @staticmethod
    def reboot_needed(ctx) -> bool | None:
        proc = ctx.run(["dnf", "needs-restarting", "-r"], check=False, timeout=120)
        return {0: False, 1: True}.get(proc.returncode)

    def apply(self, ctx, choices):
        spec = BASES.get(ctx.base)
        if spec:
            mode = choices.get("os", "security")
            timer = spec["timer"]
            if mode == "off":
                ctx.systemctl("disable", "--now", timer)
                ctx.say("System updates: Quorate does not look for them (Cockpit > Software updates does)")
            else:
                if not ctx.run(["rpm", "-q", spec["package"]], check=False).returncode == 0:
                    proc = ctx.run(["dnf", "-y", "install", spec["package"]], check=False, timeout=900)
                    if proc.returncode != 0:
                        ctx.warn(f"{spec['package']} could not be installed (no internet or repository?); system "
                                 f"updates stay manual for now")
                        self._stacks(ctx, choices)
                        return
                ctx.write_file(CONF, automatic_conf(mode, choices.get("reboot", "never"), ctx.base))
                ctx.write_file(f"/etc/systemd/system/{timer}.d/quorate.conf", timer_dropin(choices.get("time",
                               "03:30")), backup=False)
                ctx.systemctl("daemon-reload")
                ctx.systemctl("enable", "--now", timer)
                words = {"security": "security updates are installed", "all": "all updates are installed",
                         "download": "updates are downloaded for you to install"}[mode]
                ctx.say(f"System updates: {words} at {choices.get('time', '03:30')}")
        self._stacks(ctx, choices)

    def _stacks(self, ctx, choices) -> None:
        policy = choices.get("stacks") or ("notify" if ctx.is_dod else "auto")
        if not ctx.stacks.is_installed("core"):
            return
        if ctx.stacks.update_env("core", watchtower_env(policy)):
            ctx.stacks.up("core")
        core = ctx.stacks.all().get("core")
        if core is not None and core.profiles and "docker-tools" not in getattr(core, "active_profiles", []):
            ctx.say("App updates: Watchtower is off with the Docker tools (Setup > Apps); new app versions come with "
                    "Quorate's updates")
            return
        words = {"auto": "updated by themselves at 4 AM", "notify": "checked for new versions only",
                 "off": "not checked"}[policy]
        ctx.say(f"App updates: {words}")

    def health(self, ctx):
        spec = BASES.get(ctx.base)
        if not spec:
            return None
        mode = ctx.config.get("os", "security")
        public = {"os": mode, "stacks": ctx.config.get("stacks"), **self.pending(ctx)}
        if mode == "off":
            return {"ok": True, "detail": "", "services": [], "public": public}
        ok = ctx.unit_active(spec["timer"])
        return {"ok": ok, "detail": "" if ok else "the update timer is not running",
                "services": [{"name": "Update timer", "ok": ok, "unit": spec["timer"]}], "public": public}

    def pending(self, ctx) -> dict:
        """{"pending": n, "checked_at": ...} from dnf's cache (no network), at most every 6 hours."""
        cached = ctx.read_json(CACHE, {}) or {}
        if time.time() - cached.get("at", 0) < CHECK_EVERY:
            return {k: cached.get(k) for k in ("pending", "checked_at", "reboot_needed")}
        proc = ctx.run(["dnf", "-q", "-C", "check-update"], check=False, timeout=120)
        pending = count_updates(proc.stdout) if proc.returncode in (0, 100) else None
        out = {"pending": pending, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "reboot_needed": self.reboot_needed(ctx)}
        ctx.write_json(CACHE, {**out, "at": time.time()}, mode=0o644)
        return out
