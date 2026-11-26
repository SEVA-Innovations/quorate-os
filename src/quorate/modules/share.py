"""The media drives as an SMB file share (\\\\<server>\\media) for Windows and Mac, with its own password."""

from __future__ import annotations

from quorate.module import Module, SetupError
from quorate.platform import CONSUMER
from quorate.schema import field, info

SMB_CONF = "/etc/samba/smb.conf"
MEDIA_ROOT = "/mnt/media"
MEDIA_GROUP = "media"


def smb_conf(user: str, hostname: str) -> str:
    return f"""# Made by Quorate Setup (Cockpit > Quorate). A copy of the previous file is next to it.
[global]
    workgroup = WORKGROUP
    server string = {hostname} (Quorate)
    netbios name = {hostname[:15]}
    security = user
    map to guest = never
    server min protocol = SMB2_10
    vfs objects = fruit streams_xattr
    fruit:metadata = stream
    load printers = no
    disable spoolss = yes

[media]
    comment = Media drives
    path = {MEDIA_ROOT}
    valid users = {user}
    force group = {MEDIA_GROUP}
    read only = no
    browseable = yes
    create mask = 0664
    directory mask = 2775
"""


class Share(Module):
    id = "share"
    title = "File share"
    summary = "The media drives as a shared folder for Windows and Mac computers."
    group = "Storage"
    order = 22
    editions = CONSUMER
    requires = ("storage",)
    optional = True
    default_enabled = False

    def units(self, ctx) -> tuple[str, str]:
        return ("smbd", "nmbd") if ctx.base == "ubuntu-layer" else ("smb", "nmb")

    def schema(self, ctx):
        return {"fields": [
            info(f"Shared as \\\\{ctx.hostname()}\\media, signed in as the administrator."),
            field("password", "password", "Password for the share", min_length=8,
                  help="Only for the share, not your login. Leave it empty to keep the one set before."),
        ]}

    def status(self, ctx):
        smb, _ = self.units(ctx)
        return {"running": ctx.unit_active(smb), "path": f"\\\\{ctx.hostname()}\\media",
                "user": ctx.store.data.get("user")}

    def apply(self, ctx, choices):
        user = ctx.user or ctx.store.data.get("user") or ""
        if ctx.users.user(user) is None:
            raise SetupError("The administrator account is not known (sign in to Cockpit as that account).")
        hostname = ctx.hostname()
        text = smb_conf(user, hostname)
        if ctx.module_enabled("files") or ctx.exists("/etc/samba/quorate-files-shares.conf"):
            # S4's file services add their [global] settings and group shares through two include lines; they must
            # survive this rewrite (or the group shares would vanish until Files is applied again).
            from quorate.modules.files import with_includes
            text = with_includes(text)
        ctx.write_file(SMB_CONF, text)
        password = choices.get("password") or ""
        if password:
            if len(password) < 8:
                raise SetupError("The file share password needs 8 or more characters.")
            ctx.run(["smbpasswd", "-a", "-s", user], input=f"{password}\n{password}\n")
            ctx.run(["smbpasswd", "-e", user], check=False)
        elif ctx.run(["pdbedit", "-L", "-u", user], check=False).returncode != 0:
            raise SetupError("Choose a password for the file share (it is only for the share, not your login).")
        if ctx.which("setsebool"):
            ctx.run(["setsebool", "-P", "samba_export_all_rw", "1"], check=False, timeout=300)
        ctx.firewall.allow("samba")
        smb, nmb = self.units(ctx)
        ctx.systemctl("enable", "--now", smb, nmb)
        ctx.systemctl("restart", smb)
        ctx.say(f"File share on: \\\\{hostname}\\media (user {user})")

    def disable(self, ctx):
        ctx.systemctl("disable", "--now", *self.units(ctx))
        ctx.firewall.remove("samba")
        ctx.say("File share off (its password stays, for when it is turned on again)")

    def health(self, ctx):
        smb, _ = self.units(ctx)
        ok = ctx.unit_active(smb)
        return {"ok": ok, "detail": "" if ok else "the file share is not running",
                "services": [{"name": "File share", "ok": ok, "unit": f"{smb}.service"}]}
