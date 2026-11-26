"""File services (S4): a folder per group and per person, in the browser and over WebDAV (the `files` stack:
SFTPGo behind the gateway at https://files.<domain>/, WebDAV at /dav/), and over SMB.

  Consumer editions: SMB group shares next to Quorate 1's media share (A1's `share` module keeps \\\\server\\media
  and its password; Filebrowser in the monitoring stack keeps the media drives in the browser). This module adds
  the group folders, and joins the share module's smb.conf with two include lines instead of replacing it.
  DOD editions: SMB 3.1.1 only, encryption and signing required, AES-GCM/CCM, no NTLM, every file operation
  audited. In FIPS mode Samba cannot authenticate with NTLM, so SMB works only on a domain member with Kerberos
  (Active Directory or IdM); without one, SMB stays off and the web/WebDAV service is the way in.

Decisions and sources: docs/decisions/files.md.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets as _secrets
import time

from quorate.module import Module, SetupError
from quorate.platform import ALL_EDITIONS
from quorate.schema import field, info, option, warning

ROOT = "/srv/files"
APPDATA = "/srv/appdata/files"
PROVISION = f"{APPDATA}/provision/provision.json"
ROUTER_CONF = f"{APPDATA}/router/default.conf"
LOG_DIR = "/var/log/quorate/files"
PASSWORDS = "/etc/quorate/files/passwords.json"      # PBKDF2-SHA512 hashes only, 0600
SMB_CONF = "/etc/samba/smb.conf"
SMB_GLOBAL = "/etc/samba/quorate-files-global.conf"
SMB_SHARES = "/etc/samba/quorate-files-shares.conf"
RSYSLOG = "/etc/rsyslog.d/61-quorate-files.conf"
AUDIT_RULES = "/etc/audit/rules.d/61-quorate-files.rules"
STACK = "files"
PBKDF2_ITERATIONS = 210_000
NAME = re.compile(r"^[a-z_][a-z0-9_.-]{0,31}$")
MARK = "# Made by Quorate Setup (Files). A copy of the previous file is next to it."
DEFAULT_GROUPS = {True: ["cui-users"], False: ["family"]}

ROUTER = """# Made by Quorate Setup (Files): one address for the browser and for WebDAV.
#   https://files.<domain>/       SFTPGo's web client (sign in with Quorate's identity service, or a file password)
#   https://files.<domain>/dav/   WebDAV (Dolphin, Windows, macOS, phones), with a file password
# The gateway (host nginx, FIPS TLS) is in front; this listens on loopback only.
server {
    listen 127.0.0.1:8750;
    server_tokens off;
    client_max_body_size 0;
    proxy_request_buffering off;
    proxy_buffering off;
    proxy_read_timeout 3600s;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $http_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
    location /dav/ {
        proxy_pass http://127.0.0.1:8752;
    }
    location = / {
        # A WebDAV client that opens https://files.<domain>/ is sent to the WebDAV folder.
        if ($request_method ~ ^(PROPFIND|PROPPATCH|MKCOL|COPY|MOVE|LOCK|UNLOCK)$) {
            rewrite ^ /dav/ last;
        }
        proxy_pass http://127.0.0.1:8751;
    }
    location / {
        proxy_pass http://127.0.0.1:8751;
    }
}
"""


def pbkdf2_hash(password: str, salt: str | None = None, iterations: int = PBKDF2_ITERATIONS) -> str:
    """SFTPGo's pre-hashed PBKDF2-SHA512 form ($pbkdf2-sha512$<iterations>$<salt>$<base64 key>), made with the
    system OpenSSL through hashlib (FIPS-approved: SP 800-132)."""
    salt = salt or _secrets.token_hex(16)
    key = hashlib.pbkdf2_hmac("sha512", password.encode(), salt.encode(), iterations, 64)
    return f"$pbkdf2-sha512${iterations}${salt}${base64.b64encode(key).decode()}"


def check_pbkdf2(password: str, stored: str) -> bool:
    parts = (stored or "").split("$")
    if len(parts) != 5 or parts[1] != "pbkdf2-sha512":
        return False
    return _secrets.compare_digest(pbkdf2_hash(password, parts[3], int(parts[2])), stored)


def provision(people: list, groups: list, dod: bool) -> dict:
    """SFTPGo's data (loaded at start: SFTPGO_LOADDATA_FROM, mode 0 = add and update): one virtual folder per
    group folder, one user per person with a home folder and their groups' folders. Passwords are hashes."""
    folders = [{"name": g, "mapped_path": f"{ROOT}/groups/{g}", "description": f"Group folder of {g}"}
               for g in groups]
    out_groups = [{"name": g, "description": f"Members of {g}",
                   "user_settings": {"permissions": {f"/{g}": ["*"]}},
                   "virtual_folders": [{"name": g, "virtual_path": f"/{g}"}]} for g in groups]
    users = []
    for p in people:
        user = {"username": p["username"], "status": 1 if p.get("state", "active") == "active" else 0,
                "home_dir": f"{ROOT}/home/{p['username']}", "permissions": {"/": ["*"]},
                "description": p.get("name") or "", "email": p.get("email") or "",
                "groups": [{"name": g, "type": 2} for g in p.get("groups", []) if g in groups],
                "filters": {"web_client": ["password-change-disabled", "password-reset-disabled"]
                            + (["shares-disabled"] if dod else []),
                            "denied_protocols": ["SSH", "FTP"]}}
        if p.get("password_hash"):
            user["password"] = p["password_hash"]
        users.append(user)
    return {"version": 17, "users": users, "groups": out_groups, "folders": folders}


def smb_global(dod: bool, hostname: str) -> str:
    lines = [MARK.replace(" A copy of the previous file is next to it.", ""),
             "# Included at the end of [global] in smb.conf.", f"   server string = {hostname} (Quorate)",
             "   map to guest = never", "   restrict anonymous = 2", "   load printers = no",
             "   disable spoolss = yes"]
    if dod:
        lines += ["# DOD: SMB 3.1.1 only, encryption and signing required, FIPS-approved ciphers, no NTLM (FIPS mode",
                  "# refuses it anyway: clients sign in with Kerberos).",
                  "   server min protocol = SMB3_11", "   client min protocol = SMB3_11",
                  "   server smb encrypt = required", "   server signing = mandatory",
                  "   server smb3 encryption algorithms = AES-256-GCM, AES-128-GCM, AES-256-CCM, AES-128-CCM",
                  "   server smb3 signing algorithms = AES-128-GMAC, AES-128-CMAC",
                  "   ntlm auth = disabled", "   kerberos encryption types = strong", "   disable netbios = yes",
                  "   smb ports = 445"]
    else:
        lines += ["   server min protocol = SMB2_10", "   server smb encrypt = desired"]
    return "\n".join(lines) + "\n"


AUDIT_OPS = "connect disconnect openat create_file renameat unlinkat mkdirat fchmod fchown fsetxattr"


def smb_shares(groups: list, dod: bool) -> str:
    lines = [MARK.replace(" A copy of the previous file is next to it.", ""),
             "# Included at the end of smb.conf: one share per group folder."]
    for g in groups:
        lines += ["", f"[{g}]", f"   comment = Group folder of {g}", f"   path = {ROOT}/groups/{g}",
                  f"   valid users = @{g}", f"   force group = {g}", "   read only = no", "   browseable = yes",
                  "   create mask = 0660", "   directory mask = 2770", "   inherit acls = yes"]
        if dod:
            lines += ["   vfs objects = full_audit", "   full_audit:prefix = %u|%I|%S",
                      f"   full_audit:success = {AUDIT_OPS}", f"   full_audit:failure = {AUDIT_OPS}",
                      "   full_audit:facility = LOCAL5", "   full_audit:priority = NOTICE", "   smb encrypt = required"]
        else:
            lines += ["   vfs objects = fruit streams_xattr", "   fruit:metadata = stream"]
    return "\n".join(lines) + "\n"


def with_includes(smb_conf: str) -> str:
    """smb.conf with Quorate's two include lines: the global one at the end of [global], the shares at the end."""
    lines = [line for line in (smb_conf or "").splitlines()
             if line.strip() not in (f"include = {SMB_GLOBAL}", f"include = {SMB_SHARES}")]
    if not any(re.match(r"^\s*\[global\]\s*$", line, re.I) for line in lines):
        lines = ["[global]"] + lines
    start = next(i for i, line in enumerate(lines) if re.match(r"^\s*\[global\]\s*$", line, re.I))
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"^\s*\[[^\]]+\]\s*$", lines[i])), len(lines))
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    lines.insert(end, f"   include = {SMB_GLOBAL}")
    while lines and not lines[-1].strip():
        lines.pop()
    lines += ["", f"include = {SMB_SHARES}"]
    return "\n".join(lines) + "\n"


BASE_SMB = """# Made by Quorate Setup (Files). A copy of the previous file is next to it.
[global]
   workgroup = WORKGROUP
   security = user
"""


class Files(Module):
    id = "files"
    title = "Files"
    summary = "A folder for each group and person: in the browser, over WebDAV and as Windows/Mac shares."
    group = "Storage"
    order = 55
    editions = ALL_EDITIONS
    requires = ("gateway",)
    optional = True
    default_enabled = False

    # ------------------------------------------------------------------------------------------------ helpers
    def groups(self, ctx) -> list:
        """The identity groups that can have a folder. Not "media" on consumer editions: its files are the media
        drives, already shared as \\\\server\\media by the File share module (one SMB share name each)."""
        return [g for g in ctx.identity.groups() if ctx.is_dod or g != "media"]

    def people(self, ctx, groups: list) -> list:
        """Who gets a folder: the identity service's people (S2's list_people), else the members of the group
        folders' Unix groups, plus the administrator. Hashes of file passwords are added."""
        found: dict = {}
        identity = None
        try:
            from quorate.engine import Engine
            engine = Engine(ctx)
            if "identity" in engine.by_id:
                identity = engine.action("identity", "list_people", {})
        except Exception as exc:  # noqa: BLE001 - the identity module may not be there (wave 2)
            ctx.log(f"files: identity list_people failed: {exc!r}")
        for p in ((identity or {}).get("values") or {}).get("people") or []:
            if isinstance(p, dict) and NAME.match(str(p.get("username") or "")):
                found[p["username"]] = {"username": p["username"], "name": p.get("name"), "email": p.get("email"),
                                        "groups": list(p.get("groups") or []), "state": p.get("state", "active")}
        if not found:
            for g in groups:
                for member in ctx.users.members(g):
                    if NAME.match(member):
                        found.setdefault(member, {"username": member, "groups": []})["groups"].append(g)
        admin = ctx.user or ctx.store.data.get("user")
        if admin and NAME.match(admin):
            entry = found.setdefault(admin, {"username": admin, "groups": []})
            entry["groups"] = sorted(set(entry["groups"]) | set(groups)) if not identity else entry["groups"]
        hashes = self.hashes(ctx)
        for p in found.values():
            if p["username"] in hashes:
                p["password_hash"] = hashes[p["username"]]["hash"]
        return [found[k] for k in sorted(found)]

    def hashes(self, ctx) -> dict:
        data = ctx.read_json(PASSWORDS, {}) or {}
        return data if isinstance(data, dict) else {}

    def joined(self, ctx) -> bool:
        """A Kerberos domain member (AD or IdM): a keytab and a realm; with S8's directory on, its answer (Samba is
        a member or not)."""
        directory = ctx.provider("directory")
        member = directory.samba_ready(ctx) if directory is not None else None
        if member is not None:
            return member
        if not ctx.exists("/etc/krb5.keytab"):
            return False
        out = ctx.run(["realm", "list", "--name-only"], check=False, timeout=20)
        return out.returncode == 0 and bool((out.stdout or "").strip())

    def smb_units(self, ctx) -> tuple:
        return ("smbd", "nmbd") if ctx.base == "ubuntu-layer" else ("smb", "nmb")

    def urls(self, ctx, c: dict) -> dict:
        out = {"files": f"https://{ctx.fqdn('files')}/", "files_webdav": f"webdavs://{ctx.fqdn('files')}/dav/"}
        if c.get("smb") and c.get("smb") != "off":
            out["files_smb"] = f"smb://{ctx.hostname()}.{ctx.domain}/" if ctx.is_dod else f"smb://{ctx.hostname()}/"
        return out

    # ------------------------------------------------------------------------------------------------- schema
    def schema(self, ctx):
        dod = ctx.is_dod
        groups = self.groups(ctx)
        smb_options = [option("off", "Off", help="Use the browser and WebDAV only"),
                       option("on", "On" if not dod else "On (domain member, Kerberos)",
                              help="Windows and Mac shares" if not dod else
                              "Needs this server joined to your Active Directory or IdM domain")]
        fields = [
            field("group_folders", "multiselect", "Group folders", default=[g for g in DEFAULT_GROUPS[dod]
                                                                            if g in groups],
                  options=[option(g, g) for g in groups],
                  help="Each group gets a shared folder only its members can open."),
            field("web", "toggle", "Files in the browser and over WebDAV", default=True, stack=True,
                  help=f"https://{ctx.fqdn('files')}/ for the browser; WebDAV at /dav/ for Dolphin, Windows and "
                       "phones."),
            field("smb", "select", "Windows and Mac shares (SMB)", default="off" if dod else "on",
                  options=smb_options),
        ]
        if dod:
            fields += [
                warning("In FIPS mode Samba cannot use NTLM passwords, so SMB works only when this server is a "
                        "domain member and people sign in with Kerberos (Cockpit > Overview > Domain, or "
                        "ipa-client-samba). SMB 3.1.1 with encryption required; every file operation is audited.",
                        key="smb_fips", level="info", when={"key": "smb", "equals": "on"}),
                field("audit_reads", "toggle", "Record every file opened, not only changes", default=True,
                      help="NIST SP 800-171 3.3.1. Busy shares make large audit logs."),
            ]
        else:
            fields.append(info("The media drives stay shared as \\\\server\\media (File share) and in Filebrowser; "
                               "group folders are added next to them.", key="split"))
        return {"fields": fields}

    # ------------------------------------------------------------------------------------------------- status
    def usage(self, ctx) -> dict:
        try:
            import os
            st = os.statvfs(ctx.path(ROOT)) if ctx.exists(ROOT) else None
        except OSError:
            st = None
        if not st:
            return {}
        return {"total": st.f_blocks * st.f_frsize, "free": st.f_bavail * st.f_frsize,
                "used": (st.f_blocks - st.f_bfree) * st.f_frsize}

    def status(self, ctx):
        c = ctx.config or {}
        groups = c.get("group_folders") or []
        smb_on = c.get("smb") == "on"
        states = ctx.stacks.states() if ctx.stacks.is_installed(STACK) else {}
        hashes = self.hashes(ctx)
        shares = [{"group": g, "path": f"{ROOT}/groups/{g}", "members": ctx.users.members(g),
                   "smb": f"\\\\{ctx.hostname()}\\{g}" if smb_on else None, "web": f"/{g}"} for g in groups]
        out = {"enabled": ctx.module_enabled(self.id), "shares": shares, "web": bool(c.get("web", True)),
               "web_running": bool(states.get(STACK, {}).get("running")), "smb": c.get("smb", "off"),
               "smb_running": smb_on and ctx.unit_active(self.smb_units(ctx)[0]),
               "joined": self.joined(ctx) if ctx.is_dod else None, "urls": self.urls(ctx, c),
               "file_passwords": sorted(hashes), "volume": self.usage(ctx),
               "media_share": ctx.module_enabled("share") if not ctx.is_dod else None,
               "filebrowser": bool(not ctx.is_dod and ctx.stacks.is_installed("monitoring")),
               "links": [{"name": "Files", "url": f"https://{ctx.fqdn('files')}/", "about": "Group folders"}]
               if c.get("web", True) and ctx.module_enabled(self.id) else []}
        if ctx.is_dod:
            out["controls"] = self.controls(ctx, c, out)
        return out

    def controls(self, ctx, c: dict, st: dict) -> list:
        """What the file services cover, for the compliance matrix (compliance.md: the controls contract)."""
        if not ctx.module_enabled(self.id):
            return []
        audited = bool(c.get("web", True)) or c.get("smb") == "on"
        smb = c.get("smb") == "on"
        return [
            {"id": "3.1.2", "state": "met", "title": "Group folders",
             "detail": "Each group folder opens only for its group's members (web, WebDAV and SMB).",
             "evidence": f"{ROOT}/groups; {PROVISION}"},
            {"id": "3.1.3", "state": "met", "title": "CUI folders by group",
             "detail": "CUI stays in the folders of the groups allowed to see it; public sharing links are off.",
             "evidence": PROVISION},
            {"id": "3.3.1", "state": "met" if audited else "partial", "title": "File access audit",
             "detail": "Every upload, download, rename and delete is logged with the person and address "
                       f"({LOG_DIR}); changes under {ROOT} are also in the audit log"
                       + ("; SMB operations are audited (full_audit)." if smb else "."),
             "evidence": f"{LOG_DIR}; {AUDIT_RULES}"},
            {"id": "3.5.10", "state": "met", "title": "File passwords stored hashed",
             "detail": "File (WebDAV) passwords are stored only as PBKDF2-HMAC-SHA512 hashes.",
             "evidence": PASSWORDS},
            {"id": "3.13.8", "state": "met", "title": "Files over the network",
             "detail": "Files travel over TLS (the gateway)" + (" and SMB 3.1.1 with encryption required."
                                                               if smb else "."),
             "evidence": f"https://{ctx.fqdn('files')}/" + (f"; {SMB_GLOBAL}" if smb else "")},
            {"id": "3.8.2", "state": "met", "title": "CUI on the file server",
             "detail": "Only members of a folder's group (and administrators) can read it.", "evidence": ROOT},
        ]

    def health(self, ctx):
        c = ctx.config or {}
        services = []
        if c.get("web", True):
            st = ctx.stacks.states().get(STACK, {})
            ok = bool(st.get("running")) and st.get("running") == st.get("containers")
            services.append({"name": "Files (web, WebDAV)", "ok": ok, "detail": "" if ok else "not running"})
        if c.get("smb") == "on":
            unit = self.smb_units(ctx)[0]
            ok = ctx.unit_active(unit)
            services.append({"name": "File shares (SMB)", "ok": ok, "unit": f"{unit}.service"})
        return {"ok": all(s["ok"] for s in services), "detail": "", "services": services,
                "public": {"urls": self.urls(ctx, c), "shares": len(c.get("group_folders") or [])}}

    # -------------------------------------------------------------------------------------------------- apply
    def apply(self, ctx, choices):
        dod = ctx.is_dod
        groups = [g for g in choices.get("group_folders") or [] if NAME.match(g) and g in self.groups(ctx)]
        uid, gid = ctx.stacks.owner()
        self.make_folders(ctx, groups, uid, gid)
        people = self.people(ctx, groups)
        for p in people:
            ctx.mkdir(f"{ROOT}/home/{p['username']}", 0o2770, owner=(uid, gid))
        if choices.get("web", True):
            self.apply_web(ctx, groups, people, dod)
        elif ctx.stacks.is_installed(STACK):
            ctx.stacks.down(STACK)
            ctx.say("Files in the browser are off (the files stay)")
        self.apply_smb(ctx, choices, groups, dod)
        if dod:
            self.apply_audit(ctx, choices)
        ctx.config["urls"] = self.urls(ctx, choices)
        ctx.say(f"Files: {len(groups)} group folders, {len(people)} people" +
                (f"; https://{ctx.fqdn('files')}/" if choices.get("web", True) else ""))

    def make_folders(self, ctx, groups: list, uid: int, gid: int) -> None:
        ctx.mkdir(ROOT, 0o755)
        ctx.mkdir(f"{ROOT}/groups", 0o755)
        ctx.mkdir(f"{ROOT}/home", 0o751)
        for g in groups:
            if ctx.users.gid(g) is None:
                ctx.run(["groupadd", "-r", g], check=False)
            path = f"{ROOT}/groups/{g}"
            ctx.mkdir(path, 0o2770)
            ctx.run(["chgrp", g, ctx.path(path).as_posix()], check=False)
            # the file service runs as the administrator's uid: it gets rwx through ACLs, as do new files
            ctx.run(["setfacl", "-m", f"u:{uid}:rwx,d:u:{uid}:rwx,g:{g}:rwx,d:g:{g}:rwx,o::---,d:o::---",
                     ctx.path(path).as_posix()], check=False)
        if ctx.which("semanage"):
            ctx.run(["semanage", "fcontext", "-a", "-t", "public_content_rw_t", f"{ROOT}(/.*)?"], check=False,
                    timeout=300)
            ctx.run(["restorecon", "-R", ctx.path(ROOT).as_posix()], check=False, timeout=600)
        ctx.mkdir(LOG_DIR, 0o750, owner=(uid, gid))

    def apply_web(self, ctx, groups: list, people: list, dod: bool) -> None:
        uid, gid = ctx.stacks.owner()
        ctx.mkdir(f"{APPDATA}/router", 0o755)
        ctx.write_file(ROUTER_CONF, ROUTER, 0o644)
        ctx.mkdir(f"{APPDATA}/provision", 0o700, owner=(uid, gid))
        ctx.mkdir(f"{APPDATA}/sftpgo", 0o700, owner=(uid, gid))
        changed = ctx.write_json(PROVISION, provision(people, groups, dod), mode=0o600)
        ctx.chown(PROVISION, uid, gid)
        env = {"FILES_GODEBUG": "fips140=on" if dod else "", "FILES_IDLE_MINUTES":
               str((ctx.module_config("compliance") or {}).get("idle_minutes", 15) if dod else 15),
               "FILES_SHARES": "false" if dod else "true"}
        ctx.stacks.install(STACK, env=env)
        if ctx.stacks.up(STACK) != 0:
            raise SetupError("The file service did not start; its log is in Dozzle (files-sftpgo).")
        if changed:
            ctx.run(["docker", "restart", "files-sftpgo"], check=False, timeout=120)
        client = ctx.identity.get("files")
        if client is not None and client.ready:
            ctx.detail("Web sign-in: Quorate's identity service (single sign-on)")
        else:
            ctx.detail("Web sign-in: file passwords until the identity service is set up")

    def apply_smb(self, ctx, c: dict, groups: list, dod: bool) -> None:
        smb, nmb = self.smb_units(ctx)
        if c.get("smb") != "on":
            ctx.remove(SMB_SHARES, backup=True)
            if ctx.exists(SMB_GLOBAL):
                ctx.remove(SMB_GLOBAL, backup=True)
                conf = ctx.read_file(SMB_CONF) or ""
                kept = "\n".join(line for line in conf.splitlines()
                                 if line.strip() not in (f"include = {SMB_GLOBAL}", f"include = {SMB_SHARES}"))
                ctx.write_file(SMB_CONF, kept.rstrip("\n") + "\n")
                if not ctx.module_enabled("share"):
                    ctx.systemctl("disable", "--now", smb, nmb)
                else:
                    ctx.systemctl("reload", smb)
            return
        directory = ctx.provider("directory")
        if dod and directory is not None:
            directory.prepare_samba(ctx)        # S8: Samba joins the directory (ipa-client-samba), or plain words
        if dod and not self.joined(ctx):
            raise SetupError("SMB in FIPS mode needs Kerberos: join this server to your Active Directory or IdM "
                             "domain first (Cockpit > Overview > Domain, or ipa-client-samba), then turn SMB on. The "
                             "browser and WebDAV work without it.")
        ctx.write_file(SMB_GLOBAL, smb_global(dod, ctx.hostname()))
        ctx.write_file(SMB_SHARES, smb_shares(groups, dod))
        conf = ctx.read_file(SMB_CONF)
        if not conf or (not dod and not ctx.module_enabled("share") and "Quorate" not in conf):
            conf = conf if conf and "security" in conf else BASE_SMB
        ctx.write_file(SMB_CONF, with_includes(conf))
        test = ctx.run(["testparm", "-s"], check=False)
        if test.returncode != 0:
            raise SetupError("Samba refused the settings (testparm): "
                             + ((test.stderr or "").strip().splitlines() or ["no detail"])[-1])
        if dod and "security = ADS" not in (test.stdout or "") and "security = ads" not in (test.stdout or ""):
            if "ROLE_DOMAIN_MEMBER" not in (test.stdout or "") + (test.stderr or ""):
                raise SetupError("Samba is not set up as a domain member (security = ADS): join with "
                                 "realm join --membership-software=samba, or ipa-client-samba, then apply again.")
        if ctx.which("setsebool"):
            ctx.run(["setsebool", "-P", "smbd_anon_write", "1"], check=False, timeout=300)
        ctx.firewall.allow("samba")
        ctx.systemctl("enable", "--now", smb)
        ctx.systemctl("reload", smb)
        if not dod:
            ctx.systemctl("enable", "--now", nmb)
        ctx.say("SMB shares: " + ", ".join(f"\\\\{ctx.hostname()}\\{g}" for g in groups)
                + (" (SMB 3.1.1, encrypted, Kerberos)" if dod else ""))

    def apply_audit(self, ctx, c: dict) -> None:
        perm = "rwa" if c.get("audit_reads", True) else "wa"
        rules = (f"{MARK}\n# NIST SP 800-171 3.3.1: changes (and, if chosen, reads) under {ROOT}, whoever makes "
                 f"them.\n-w {ROOT}/ -p {perm} -k quorate-files\n-w {LOG_DIR}/ -p wa -k quorate-files-log\n")
        ctx.write_file(AUDIT_RULES, rules, 0o600)
        ctx.write_file(RSYSLOG, f"{MARK}\n# Samba's full_audit records (facility local5) into their own file.\n"
                                f"local5.*    {LOG_DIR}/smb-audit.log\n& stop\n")
        if ctx.exists("/etc/audit/rules.d/99-quorate-finalize.rules"):
            ctx.detail("The audit rules are locked: the file audit rules take effect after the next restart")
        else:
            ctx.run(["augenrules", "--load"], check=False, timeout=120)
        ctx.run(["systemctl", "try-restart", "rsyslog"], check=False)

    def disable(self, ctx):
        if ctx.stacks.is_installed(STACK):
            ctx.stacks.down(STACK)
        self.apply_smb(ctx, {"smb": "off"}, [], ctx.is_dod)
        ctx.say(f"Files off; everything in {ROOT} stays")

    # ------------------------------------------------------------------------------------------------ actions
    def actions(self):
        return {"file_password": self.file_password, "list_shares": self.list_shares, "usage": self.a_usage,
                "remove_file_password": self.remove_file_password}

    def file_password(self, ctx, payload):
        """Make a file password for one person (WebDAV, and SMB on consumer editions): shown once."""
        username = str(payload.get("username") or "").strip()
        if not NAME.match(username):
            raise SetupError("Which person? (their user name)")
        password = _secrets.token_urlsafe(18)
        data = self.hashes(ctx)
        data[username] = {"hash": pbkdf2_hash(password), "made_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                          "made_by": ctx.user}
        ctx.mkdir("/etc/quorate/files", 0o700)
        ctx.write_json(PASSWORDS, data, mode=0o600)
        if not ctx.is_dod and ctx.users.user(username) is not None:
            ctx.run(["smbpasswd", "-a", "-s", username], input=f"{password}\n{password}\n", check=False)
            ctx.run(["smbpasswd", "-e", username], check=False)
        c = ctx.config or {}
        if ctx.stacks.is_installed(STACK):
            groups = c.get("group_folders") or []
            people = self.people(ctx, groups)
            ctx.write_json(PROVISION, provision(people, groups, ctx.is_dod), mode=0o600)
            ctx.run(["docker", "restart", "files-sftpgo"], check=False, timeout=120)
        return {"ok": True, "message": f"File password for {username}: use it in Dolphin, Windows or a phone with "
                                       f"the address {self.urls(ctx, c)['files_webdav']}. It is shown only now.",
                "secret": password, "secret_label": f"File password for {username}"}

    def remove_file_password(self, ctx, payload):
        username = str(payload.get("username") or "")
        data = self.hashes(ctx)
        if data.pop(username, None) is None:
            return {"ok": False, "message": f"{username} has no file password."}
        ctx.write_json(PASSWORDS, data, mode=0o600)
        return {"ok": True, "message": f"{username}'s file password is removed (applies at the next Apply)."}

    def list_shares(self, ctx, payload):
        st = self.status(ctx)
        return {"ok": True, "values": {"shares": st["shares"], "urls": st["urls"]}}

    def a_usage(self, ctx, payload):
        c = ctx.config or {}
        out = {}
        for g in c.get("group_folders") or []:
            proc = ctx.run(["du", "-sb", ctx.path(f"{ROOT}/groups/{g}").as_posix()], check=False, timeout=30)
            m = re.match(r"^(\d+)", proc.stdout or "")
            out[g] = int(m.group(1)) if m else None
        return {"ok": True, "values": {"usage": out, "volume": self.usage(ctx)}}
