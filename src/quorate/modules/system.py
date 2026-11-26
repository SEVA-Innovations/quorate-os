"""This server: its name, its time zone, the group that owns the apps' files, the console greeting."""

from __future__ import annotations

import re

from quorate import paths
from quorate.module import Module, SetupError
from quorate.net import lan
from quorate.schema import field, info
from quorate.util import safe_name

MEDIA_GID = 13000
MEDIA_GROUP = "media"
ISSUE = "/etc/issue.d/quorate.issue"
TIMEZONE = re.compile(r"^[A-Za-z0-9_+/-]{1,64}$")


def timezone(ctx) -> str:
    out = ctx.run(["timedatectl", "show", "-p", "Timezone", "--value"], check=False).stdout or ""
    return out.strip() or "UTC"


def issue_text(ctx) -> str:
    r"""The console greeting (/etc/issue.d). agetty fills in \S{PRETTY_NAME} and \4 (the IPv4 address)."""
    lines = [r"\S{PRETTY_NAME} - \n", "", r"  Control Center:  https://\4:9090   (sign in as the administrator)"]
    if ctx.is_dod:
        lines.append(f"  Apps:            https://homepage.{ctx.domain}")
    else:
        lines.append(r"  Homepage:        http://\4:3000")
    return "\n".join(lines) + "\n\n"


class System(Module):
    id = "system"
    title = "This server"
    summary = "Its name on the network and its time zone."
    group = "Basics"
    order = 10

    def schema(self, ctx):
        zones = [z for z in (ctx.run(["timedatectl", "list-timezones"], check=False).stdout or "").split() if z]
        tz = {"type": "select", "options": [{"value": z, "label": z.replace("_", " ")} for z in zones]} if zones \
            else {"type": "text", "pattern": TIMEZONE.pattern, "error": "Time zone: write it as Region/City"}
        return {"fields": [
            field("hostname", "hostname", "Server name", default=ctx.hostname(), required=True, max_length=63,
                  pattern=r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?",
                  error="Server name: letters, digits and '-' (no dots)",
                  help="How this server shows up on your network, e.g. quorate."),
            {"key": "timezone", "label": "Time zone", "default": timezone(ctx), **tz},
            info(f"Files the apps make belong to the administrator and the group {MEDIA_GROUP} (gid {MEDIA_GID})."),
        ]}

    def status(self, ctx):
        return {"hostname": ctx.hostname(), "timezone": timezone(ctx), "lan": lan(ctx), "os": ctx.platform.os_name,
                "heal_log": heal_log(ctx)}

    def apply(self, ctx, choices):
        user = ctx.users.user(ctx.user or "")
        if user is None:
            raise SetupError(f"There is no account {ctx.user!r} on this server.")
        if user["uid"] < 1000:
            raise SetupError("Sign in to Cockpit as the administrator made in the installer, not as root.")
        hostname = safe_name(choices.get("hostname") or "", underscore=False, limit=63) or ctx.hostname()
        if hostname != ctx.hostname():
            ctx.run(["hostnamectl", "set-hostname", hostname])
            ctx.say(f"This server is now called {hostname}")
        tz = choices.get("timezone")
        if tz and TIMEZONE.match(tz) and tz != timezone(ctx):
            ctx.run(["timedatectl", "set-timezone", tz], check=False)
            ctx.say(f"Time zone: {tz}")
        gid = ctx.users.gid(MEDIA_GROUP)
        if gid is None:
            ctx.run(["groupadd", "-g", str(MEDIA_GID), MEDIA_GROUP])
            gid = MEDIA_GID
        if ctx.is_dod:
            # R1-010: the docker group is root without sudo, its re-authentication or its audit trail. On DOD nobody
            # is in it: Quorate's own work runs as root through the Control Center's superuser (sudo), and the
            # administrator uses `sudo docker` (audited: compliance watches the Docker socket and binaries)
            ctx.run(["usermod", "-aG", MEDIA_GROUP, user["name"]], check=False)
            for name in ctx.users.members("docker"):
                ctx.run(["gpasswd", "--delete", name, "docker"], check=False)
                ctx.say(f"{name} is no longer in the docker group (DOD: Docker only through sudo, audited)")
        else:
            ctx.run(["usermod", "-aG", f"{MEDIA_GROUP},docker", user["name"]], check=False)
        ctx.say(f"Files are owned by {user['name']} and the group {MEDIA_GROUP} ({user['uid']}:{gid}); every app "
                f"runs as that pair")
        for folder in (paths.STATE_DIR, paths.LOG_DIR, paths.ETC):
            ctx.mkdir(folder)
        ctx.write_file(ISSUE, issue_text(ctx), backup=False)
        ctx.config["hostname"] = hostname


def heal_log(ctx, limit: int = 15) -> list[str]:
    text = ctx.read_file(f"{paths.LOG_DIR}/heal.log") or ""
    return text.splitlines()[-limit:][::-1]
