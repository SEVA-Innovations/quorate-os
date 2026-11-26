"""Directory: one directory of people and groups for every computer (S8, Jim's decision of 26 Nov).

Three ways:
  join-ipa   join an existing FreeIPA / Red Hat IdM domain (ipa-client-install, unattended; the administrator's
             password or a one-time enrolment password comes on stdin and is used once)
  join-ad    join Active Directory through realmd/SSSD (consumer editions: AD's Kerberos keys are AES-SHA1, which
             FIPS 140-3 mode refuses, so DOD editions cannot join AD directly)
  host-ipa   run a FreeIPA server on this machine (the RPMs from the base OS, FIPS-capable): its web server moves
             to loopback ports and the gateway's nginx answers port 443 with a small SNI router that passes
             FreeIPA's own names through untouched (TLS end to end) and keeps every other name for the gateway

When a directory is on: SSSD gives this machine (and the DOD Desktop's sign-in, with smart cards) the directory's
accounts, sudo rules and home folders; Keycloak (Accounts) federates it read-only, so web sign-in uses the same
accounts and the groups of blueprint 3.8; the People page adds and changes people in the directory (FreeIPA,
when Quorate may); Files can run Samba as a domain member (Kerberos only, so SMB works in FIPS mode).

Decisions and sources: docs/decisions/directory.md.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

from quorate import identity as registry
from quorate.module import Module, SetupError
from quorate.modules import _directory_conf as conf
from quorate.modules import _directory_kc as fed
from quorate.modules._ipa import (IPA, IPAError, MemoryIPA, Ticket, Unreachable, curl_transport, first)
from quorate.schema import field, info, option, warning

STATE_DIR = "/var/lib/quorate/directory"
STATE = f"{STATE_DIR}/state.json"
DRY_IPA = f"{STATE_DIR}/dry-run-ipa.json"
ETC = "/etc/quorate/directory"
KEYTAB = f"{ETC}/quorate.keytab"
FRONT = f"{ETC}/front.json"
IPA_DEFAULT = "/etc/ipa/default.conf"
IPA_CA = "/etc/ipa/ca.crt"
SSSD_SNIPPET = "/etc/sssd/conf.d/60-quorate-directory.conf"
SSSD_CONF = "/etc/sssd/sssd.conf"
STREAM_DIR = "/etc/nginx/quorate-stream.d"
STREAM_CONF = f"{STREAM_DIR}/directory.conf"
NGINX_MAIN = "/etc/nginx/nginx.conf"
HTTPD_DROPIN = "/etc/systemd/system/httpd.service.d/60-quorate-ports.conf"
UNBOUND_SNIPPET = "/etc/unbound/conf.d/quorate-directory.conf"
SAMBA_SNIPPET = "/etc/samba/quorate-directory.conf"
KC_TRUST = "/srv/appdata/keycloak/truststores/directory-ca.pem"
ACCOUNTS_LOG = "/var/log/quorate/accounts.log"
RUNNER = Path(__file__).with_name("_directory_run.py")
DM_SECRET = "directory.dm-password"
ADMIN_SECRET = "directory.admin-password"
BIND_SECRET = "directory.sso-bind"
ROLE = "Quorate people managers"
PRIVILEGES = ["User Administrators", "Group Administrators", "Modify Group membership",
              "Certificate Identity Mapping Administrators"]
MODES = ("join-ipa", "join-ad", "host-ipa")
CERTMAP_RULE = "quorate-smartcard"
SUDO_RULE = "quorate-admins-sudo"
HBAC_RULE = "quorate-people"
GROUP_HELP = {"quorate-admins": "Quorate administrators", "quorate-users": "Every Quorate person",
              "media": "Media apps", "family": "Family apps and files", "guests": "Guests",
              "cipher-operators": "CIPHER capture", "cipher-analysts": "CIPHER analysis", "cui-users": "May handle CUI",
              "auditors": "Read audit records"}
AD_FIPS = ("Active Directory's Kerberos keys are AES with SHA-1 (RFC 3962); FIPS 140-3 mode allows only the "
           "SHA-2 kinds, so a DOD machine in FIPS mode cannot join AD directly. Join a FreeIPA / IdM domain "
           "instead, or run FreeIPA here.")
DOD_PWPOLICY = {"krbminpwdlife": 24, "krbmaxpwdlife": 60, "krbpwdhistorylength": 5, "krbpwdmindiffchars": 4,
                "krbpwdminlength": 15, "krbpwdmaxfailure": 3, "krbpwdfailurecountinterval": 900,
                "krbpwdlockoutduration": 900}
CONSUMER_PWPOLICY = {"krbpwdminlength": 10, "krbpwdmaxfailure": 10, "krbpwdlockoutduration": 600}


# ============================================================================================== helpers
def python() -> str:
    return "/usr/bin/python3" if Path("/usr/bin/python3").exists() else sys.executable


def read_state(ctx) -> dict:
    data = ctx.read_json(STATE, {}) or {}
    return data if isinstance(data, dict) else {}


def write_state(ctx, data: dict) -> None:
    ctx.mkdir(STATE_DIR, 0o750)
    ctx.write_json(STATE, {**data, "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")}, mode=0o640)


def ipa_default(ctx) -> dict:
    """/etc/ipa/default.conf ([global] server, realm, domain, basedn, host) after enrolment."""
    out = {}
    for line in (ctx.read_file(IPA_DEFAULT) or "").splitlines():
        if "=" in line and not line.lstrip().startswith(("#", "[")):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def transport(ctx, server: str, ccache: str):
    """The IPA transport: tests set ctx.ipa_transport (a MemoryIPA, or "curl" to go through ctx.run); a dry run keeps
    a MemoryIPA in a JSON file under the dry-run root; a real run is curl with Kerberos."""
    given = getattr(ctx, "ipa_transport", None)
    if given == "curl" or (given is None and not ctx.dry_run):
        return curl_transport(ctx, server, ccache)
    if given is not None:
        return given
    ctx.mkdir(STATE_DIR, 0o750)
    return MemoryIPA(ctx.path(DRY_IPA).as_posix(), realm=read_state(ctx).get("realm") or "QUORATE.INTERNAL",
                     server=server)


def lan_address(ctx) -> str | None:
    from quorate.net import lan
    return lan(ctx).get("address")


def audit(ctx, what: str, who: str, **extra) -> None:
    line = json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "by": ctx.user or "", "action": what,
                       "person": who, "where": "directory", **extra}, sort_keys=True)
    try:
        log = ctx.path(ACCOUNTS_LOG)
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a") as fh:
            fh.write(line + "\n")
        log.chmod(0o600)
    except OSError:
        pass
    ctx.run(["logger", "-t", "quorate-accounts", line], check=False, timeout=10)


class Undo:
    """What to put back if a step fails (mode switching and rollback): callables run newest first."""

    def __init__(self, ctx) -> None:
        self.ctx = ctx
        self.steps: list[tuple[str, object]] = []

    def add(self, what: str, fn) -> None:
        self.steps.append((what, fn))

    def keep_file(self, path: str) -> None:
        before = self.ctx.read_file(path)

        def back(path=path, before=before):
            if before is None:
                self.ctx.remove(path)
            else:
                self.ctx.write_file(path, before, backup=False)
        self.add(f"put {path} back", back)

    def run(self) -> None:
        for what, fn in reversed(self.steps):
            try:
                fn()
                self.ctx.detail(f"Undone: {what}")
            except Exception as exc:  # noqa: BLE001 - undo as much as possible
                self.ctx.log(f"directory: undo {what} failed: {exc!r}")
        self.steps.clear()


# ============================================================================================== providers
class Front:
    """The "gateway-front" provider while FreeIPA runs here: render_nginx(front=plan) moves the gateway's HTTPS
    servers to 127.0.0.1:8982 behind the SNI router (docs/decisions/directory.md, section 3)."""

    def plan(self, ctx) -> dict | None:
        data = ctx.read_json(FRONT, None)
        return data if isinstance(data, dict) and data.get("passthrough") else None

    def write(self, ctx, plan: dict) -> bool:
        """The stream config and its include, before the gateway runs nginx -t (both go back if it fails). True
        when a file changed."""
        ctx.mkdir(STREAM_DIR, 0o755)
        changed = ctx.write_file(STREAM_CONF, conf.nginx_stream(plan["passthrough"],
                                                                 ipv6=ctx.exists("/proc/net/if_inet6")), 0o644)
        main = ctx.read_file(NGINX_MAIN)
        if main is not None:
            changed = ctx.write_file(NGINX_MAIN, conf.nginx_main_with_include(main), 0o644) or changed
        return changed

    def remove(self, ctx) -> None:
        ctx.remove(STREAM_CONF, backup=True)


class DirectoryProvider:
    """The "directory" provider: identity's people actions, the files module's Samba member, the DOD Desktop."""

    def state(self, ctx) -> dict:
        return read_state(ctx)

    def active(self, ctx) -> bool:
        st = read_state(ctx)
        return st.get("mode") in MODES and bool(st.get("joined_at"))

    def kind(self, ctx) -> str:
        return "ad" if read_state(ctx).get("mode") == "join-ad" else "ipa"

    def writable(self, ctx) -> bool:
        st = read_state(ctx)
        return self.active(ctx) and st.get("mode") in ("join-ipa", "host-ipa") and bool(st.get("writable")) \
            and (ctx.exists(KEYTAB) or ctx.dry_run)

    # ------------------------------------------------------------------------------------------ Kerberos/IPA
    def session(self, ctx):
        st = read_state(ctx)
        return Ticket(ctx, st.get("principal") or "", keytab=KEYTAB), st.get("server") or ""

    def call(self, ctx, fn):
        ticket, server = self.session(ctx)
        with ticket as cc:
            return fn(IPA(transport(ctx, server, cc)))

    # ------------------------------------------------------------------------------------------ people
    def _row(self, u: dict, groups: list[str]) -> dict:
        uid = first(u, "uid")
        name = first(u, "cn") or " ".join(x for x in (first(u, "givenname"), first(u, "sn")) if x) or uid
        member = u.get("memberof_group") or []
        expires = first(u, "krbpasswordexpiration", "")
        expires = str(expires.get("__datetime__", "") if isinstance(expires, dict) else expires or "")
        state = "disabled" if u.get("nsaccountlock") in (True, "TRUE", ["TRUE"]) else (
            "invited" if expires and expires[:14] <= time.strftime("%Y%m%d%H%M%S", time.gmtime()) else "active")
        return {"username": uid, "name": name, "email": first(u, "mail"), "groups": sorted(g for g in member
                                                                                           if g in groups),
                "devices": 0, "state": state, "os_account": True, "second_step": "", "source": "directory",
                "created_at": ""}

    def list_people(self, ctx) -> list[dict]:
        groups = registry.groups(ctx.is_dod)
        rows = self.call(ctx, lambda ipa: ipa.users("quorate-users"))
        return [self._row(u, groups) for u in rows]

    def has_person(self, ctx, username: str) -> bool:
        if not self.writable(ctx):
            return False
        return bool(self.call(ctx, lambda ipa: ipa.user(username)))

    def merge_people(self, ctx, local: list[dict]) -> list[dict]:
        """Directory people first; Keycloak's own (made before the directory, or the administrator) marked local."""
        try:
            mine = self.list_people(ctx)
        except SetupError as exc:
            ctx.log(f"directory: list_people failed: {exc}")
            return [{**p, "source": "local"} for p in local]
        names = {p["username"] for p in mine}
        return mine + [{**p, "source": "local"} for p in local if p["username"] not in names]

    def _groups(self, ctx, groups) -> list[str]:
        allowed = registry.groups(ctx.is_dod)
        groups = list(dict.fromkeys(str(g) for g in (groups or [])))
        bad = [g for g in groups if g not in allowed]
        if bad:
            raise SetupError(f"Unknown group: {', '.join(bad)} (this server has {', '.join(allowed)}).")
        return groups if "quorate-users" in groups else groups + ["quorate-users"]

    def _result(self, ctx, uid: str, name: str, password: str, verb: str) -> dict:
        from quorate.modules.identity import account_url, identity_ok
        url = account_url(ctx) if identity_ok(ctx) else f"https://{read_state(ctx).get('server')}/ipa/ui"
        return {"ok": True, "message": f"{name} was {verb} in the directory. They sign in with {uid} and this "
                                       "one-time password, then choose their own: in the apps, and on every computer "
                                       "in the directory.",
                "secret": password, "secret_label": f"One-time password for {uid}", "url": url,
                "url_label": "Sign-in page", "qr": url, "qr_label": f"Scan to sign in as {uid}"}

    def add_person(self, ctx, payload: dict) -> dict:
        from quorate.modules import _idhelpers as h
        uid = h.check_username(payload.get("username", ""))
        name = h.clean_name(payload.get("name") or uid)
        email = str(payload.get("email") or "").strip().lower()
        if email and ("@" not in email or " " in email):
            raise SetupError("Email: that is not an email address.")
        groups = self._groups(ctx, payload.get("groups") or [])
        password = h.one_time_password()
        parts = name.rsplit(" ", 1) if " " in name else [name, ""]

        def go(ipa):
            if ipa.user(uid):
                raise SetupError(f"There is already someone called {uid} in the directory.")
            ipa.add_user(uid, parts[0], parts[1], email, password)
            for g in groups:
                ipa.ensure_group(g, GROUP_HELP.get(g, g))
                ipa.add_member(g, users=[uid])
            return ipa.user(uid)
        user = self.call(ctx, go)
        audit(ctx, "add_person", uid, groups=groups)
        result = self._result(ctx, uid, name, password, "added")
        result["values"] = {"person": self._row(user or {"uid": [uid], "memberof_group": groups},
                                                registry.groups(ctx.is_dod))}
        self.sync_federation(ctx)
        return result

    def reset_person(self, ctx, payload: dict) -> dict:
        from quorate.modules._idhelpers import one_time_password
        uid = str(payload.get("username") or "")
        password = one_time_password()

        def go(ipa):
            user = ipa.user(uid)
            if not user:
                raise SetupError(f"There is nobody called {uid!r} in the directory.")
            ipa.set_password(uid, password)
            ipa.unlock(uid)
            return ipa.user(uid)
        user = self.call(ctx, go)
        audit(ctx, "reset_person", uid)
        result = self._result(ctx, uid, first(user, "cn") or uid, password, "given a new start")
        result["values"] = {"person": self._row(user, registry.groups(ctx.is_dod))}
        return result

    def _admins(self, ipa) -> list[str]:
        return [first(u, "uid") for u in ipa.users("quorate-admins") if not u.get("nsaccountlock")]

    def set_groups(self, ctx, payload: dict) -> dict:
        uid = str(payload.get("username") or "")
        groups = self._groups(ctx, payload.get("groups") or [])
        known = registry.groups(ctx.is_dod)

        def go(ipa):
            user = ipa.user(uid)
            if not user:
                raise SetupError(f"There is nobody called {uid!r} in the directory.")
            have = [g for g in user.get("memberof_group") or [] if g in known]
            if "quorate-admins" in have and "quorate-admins" not in groups and self._admins(ipa) == [uid]:
                raise SetupError("This is the last administrator: make someone else an administrator first.")
            for g in groups:
                if g not in have:
                    ipa.ensure_group(g, GROUP_HELP.get(g, g))
                    ipa.add_member(g, users=[uid])
            for g in have:
                if g not in groups:
                    ipa.remove_member(g, [uid])
            return ipa.user(uid)
        user = self.call(ctx, go)
        audit(ctx, "set_groups", uid, groups=groups)
        return {"ok": True, "message": f"{uid} is now in: {', '.join(groups)} (in the directory: every computer and "
                                       "app follows).",
                "values": {"person": self._row(user, known)}}

    def remove_person(self, ctx, payload: dict) -> dict:
        uid = str(payload.get("username") or "")
        if uid == (ctx.user or ""):
            raise SetupError("You cannot remove yourself while you are signed in to the Control Center.")

        def go(ipa):
            if not ipa.user(uid):
                raise SetupError(f"There is nobody called {uid!r} in the directory.")
            if self._admins(ipa) == [uid]:
                raise SetupError("This is the last administrator: make someone else an administrator first.")
            ipa.delete_user(uid)
        self.call(ctx, go)
        audit(ctx, "remove_person", uid)
        return {"ok": True, "message": f"{uid} was removed from the directory: they cannot sign in to any app or "
                                       "computer any more. Their files stay."}

    def sync_federation(self, ctx) -> None:
        """Keycloak imports a new directory person at their first sign-in; a sync now shows them at once."""
        st = read_state(ctx)
        fid = (st.get("federation") or {}).get("id")
        if not fid:
            return
        try:
            kc = keycloak(ctx)
            if kc is not None:
                kc.call("POST", f"{kc.r}/user-storage/{fid}/sync", query={"action": "triggerChangedUsersSync"})
        except SetupError as exc:
            ctx.log(f"directory: federation sync: {exc}")

    # ------------------------------------------------------------------------------------------ Samba
    def samba_ready(self, ctx) -> bool | None:
        """None: no directory (the files module checks by itself); True/False: Samba is / is not a member."""
        if not self.active(ctx):
            return None
        return bool(read_state(ctx).get("samba"))

    def prepare_samba(self, ctx) -> None:
        """Make Samba a domain member with Kerberos (Files turns SMB on in a DOD edition). Plain words when it
        cannot be done here."""
        st = read_state(ctx)
        if not self.active(ctx) or st.get("samba"):
            return
        if st["mode"] == "host-ipa":
            raise SetupError("This server is the directory's own server: FreeIPA does not allow Samba as a domain "
                             "member on its servers (ipa-client-samba refuses), so SMB needs another machine that "
                             "joins the directory. The browser and WebDAV work here.")
        if st["mode"] == "join-ad":
            raise SetupError("Samba was not set up as a member when this server joined Active Directory: join again "
                             "with \"Windows shares use the domain's accounts\" on.")
        proc = ctx.run(["ipa-client-samba", "--unattended"], check=False, timeout=900)
        if proc.returncode != 0:
            tail = ((proc.stderr or proc.stdout or "").strip().splitlines() or ["no detail"])[-1]
            if "trust controller" in tail or "ipa-adtrust-install" in tail:
                raise SetupError("Your IdM servers are not ready for Samba members yet: an IdM administrator runs "
                                 "ipa-adtrust-install on one IdM server once, then Apply again.")
            raise SetupError(f"Samba could not join the directory (ipa-client-samba: {tail}).")
        st["samba"] = True
        write_state(ctx, st)
        ctx.say("Samba is a member of the directory (Kerberos, its own key in /etc/samba/samba.keytab)")


def keycloak(ctx):
    """Keycloak signed in as Quorate's admin client, with the federation endpoints in dry runs and tests (None
    while Accounts is not set up)."""
    from quorate.modules import identity as idm
    from quorate.modules._keycloak import Keycloak, MemoryKeycloak
    if not idm.identity_ok(ctx):
        return None
    secret = ctx.secrets.get(idm.ADMIN_SECRET)
    if not secret:
        return None
    tr = idm.transport_for(ctx)
    if isinstance(tr, MemoryKeycloak):             # S2's fake, with the federation endpoints added (one per fake)
        if not isinstance(getattr(tr, "federation", None), fed.FederationMemory):
            tr.federation = fed.FederationMemory(tr)
        tr = tr.federation
    return Keycloak(idm.BASE, idm.ADMIN_CLIENT, secret, transport=tr)


# ============================================================================================== the module
class Directory(Module):
    id = "directory"
    title = "Directory"
    summary = ("One directory of people and groups for every computer: join FreeIPA or Active Directory, or run "
               "FreeIPA on this server.")
    group = "People"
    order = 42
    requires = ("gateway",)
    optional = True
    default_enabled = False

    # ------------------------------------------------------------------------------------------ schema
    def schema(self, ctx):
        dod = ctx.is_dod
        st = read_state(ctx)
        fqdn = f"{ctx.hostname()}.{ctx.domain}"
        modes = [
            option("join-ipa", "Join a FreeIPA / IdM domain", icon="link", **({"badge": "Recommended"} if dod else {}),
                   help="Your organisation already runs FreeIPA or Red Hat IdM: this server and its desktops use its "
                        "accounts, groups, sudo rules and smart card mappings."),
            option("join-ad", "Join Active Directory", icon="network", disabled=dod,
                   help=("Not in FIPS mode: " + AD_FIPS) if dod else
                   "Windows domain accounts sign in here (realmd and SSSD)."),
            option("host-ipa", "Run FreeIPA on this server", icon="server",
                   help=f"This server becomes the directory ({ctx.domain}, Kerberos realm "
                        f"{conf.realm_of(ctx.domain)}): other Linux machines and DOD desktops join it."),
        ]
        joining = {"key": "mode", "in": ["join-ipa", "join-ad"]}
        fields = [
            field("mode", "select", "How this server gets its directory", default="join-ipa", options=modes,
                  style="cards"),
            field("domain", "hostname", "Domain", when=joining, required=True, placeholder="corp.example.com",
                  help="The directory's DNS domain. Quorate finds its servers in DNS (Find the domain)."),
            {"key": "discover", "type": "action", "action": "discover", "label": "Find the domain",
             "button": "Find the domain", "payload_keys": ["domain"], "icon": "search", "when": joining},
            field("server", "hostname", "Server (optional)", when=joining, width="half",
                  help="Leave it empty to use the servers DNS names."),
            field("host_name", "hostname", "This server's name in the domain", when=joining, width="half",
                  placeholder=f"{ctx.hostname()}.corp.example.com",
                  help="Empty: this server's name under the domain."),
            field("enrol", "select", "How this server is allowed in", default="password",
                  when={"key": "mode", "equals": "join-ipa"},
                  options=[option("password", "An administrator signs in once",
                                  help="Their password is used for this join only, never kept. Quorate gets its own "
                                       "limited key to add and change people."),
                           option("otp", "A one-time enrolment password",
                                  help="Your IdM administrator made it with: ipa host-add <name> --random. Quorate "
                                       "cannot change people then.")]),
            field("principal", "text", "Administrator", default="admin", width="half",
                  when=[joining, {"not": {"key": "enrol", "equals": "otp"}}]),
            field("password", "password", "Their password", width="half",
                  when=[joining, {"not": {"key": "enrol", "equals": "otp"}}],
                  help="Used once for the join, then forgotten."),
            field("otp", "password", "One-time enrolment password", when=[{"key": "mode", "equals": "join-ipa"},
                                                                          {"key": "enrol", "equals": "otp"}]),
            field("computer_ou", "text", "Computer folder (OU, optional)", when={"key": "mode", "equals": "join-ad"},
                  placeholder="OU=Servers"),
            field("samba_member", "toggle", "Windows shares use the domain's accounts (Samba member)", default=False,
                  when={"key": "mode", "equals": "join-ad"},
                  help="Files' SMB shares then sign people in with the domain (Kerberos)."),
            field("manage_people", "toggle", "Quorate adds and changes people in the directory", default=True,
                  when=[{"key": "mode", "equals": "join-ipa"}, {"not": {"key": "enrol", "equals": "otp"}}],
                  help="A role in the directory that may add people and set their groups and passwords (not the "
                       "administrator's own rights)."),
            info(f"FreeIPA here: the directory {ctx.domain}, Kerberos realm {conf.realm_of(ctx.domain)}, server "
                 f"{fqdn}. Its own certificate authority signs its certificates; the gateway keeps Quorate's.",
                 key="host_info", when={"key": "mode", "equals": "host-ipa"}),
            {"key": "admin_password", "type": "secret_reveal", "action": "admin_password",
             "label": "The directory's admin password", "when": {"key": "mode", "equals": "host-ipa"},
             "help": "For FreeIPA's own web console (admin). Shown once; asking again shows it again."},
            field("hbac", "toggle", "Only Quorate people may sign in to the directory's computers",
                  default=dod, when={"key": "mode", "equals": "host-ipa"},
                  help="Host-based access control: members of quorate-users (and the admins group) only."),
            field("admin_sudo", "toggle", "Administrators may use sudo on the directory's computers", default=True,
                  when={"key": "mode", "equals": "host-ipa"}),
            field("smartcard", "toggle", "Smart cards (CAC / PIV) sign in directory accounts", default=dod,
                  help="A certificate mapping rule: a card signs in as the person its certificate is mapped to "
                       "(map cards on the Directory page)."),
            field("homedirs", "toggle", "Make home folders at the first sign-in", default=True),
            field("federate", "toggle", "Web sign-in (Accounts) uses directory accounts", default=True,
                  help="Keycloak reads the directory (read only): the same user name and password in every app."),
            field("bind_dn", "text", "Directory account single sign-on reads with (optional)", monospace=True,
                  when=[{"key": "federate", "truthy": True},
                        {"any": [{"key": "mode", "equals": "join-ad"}, {"key": "enrol", "equals": "otp"}]}],
                  help="Only needed when Quorate cannot make its own (AD, or a one-time enrolment password)."),
            field("bind_password", "password", "Its password", has_value=ctx.secrets.exists(BIND_SECRET),
                  when=[{"key": "federate", "truthy": True},
                        {"any": [{"key": "mode", "equals": "join-ad"}, {"key": "enrol", "equals": "otp"}]}]),
        ]
        if st.get("mode") == "host-ipa":
            fields.append(warning("This server holds the directory. Choosing another way removes it, with every "
                                  "account in it.", key="remove_warning", level="danger",
                                  when={"not": {"key": "mode", "equals": "host-ipa"}}))
            fields.append(field("confirm_remove", "toggle", "Yes, remove the directory from this server",
                                default=False, save=False, when={"not": {"key": "mode", "equals": "host-ipa"}}))
        if ctx.base == "ubuntu-layer":
            fields.insert(0, warning("The directory is not offered on the Quorate layer for DGX OS.", key="layer"))
        return {"fields": fields}

    # ------------------------------------------------------------------------------------------ status
    def status(self, ctx):
        st = read_state(ctx)
        c = ctx.config or {}
        mode = st.get("mode") if st.get("joined_at") else None
        out = {"mode": mode, "chosen": c.get("mode"), "state": "on" if mode else "off",
               "kind": "ad" if mode == "join-ad" else ("ipa" if mode else None),
               "domain": st.get("domain"), "realm": st.get("realm"), "server": st.get("server"),
               "servers": st.get("servers") or [], "fqdn": st.get("fqdn"), "people": st.get("people", 0),
               "groups": st.get("groups", 0), "replicas": st.get("servers") or [], "writable": bool(st.get("writable")),
               "federation": st.get("federation") or {}, "samba": bool(st.get("samba")),
               "smartcard": bool(c.get("smartcard")), "ca": st.get("ca") or {}, "dns_records": st.get("dns_records")
               or [], "dns_served": bool(st.get("dns_served")), "joined_at": st.get("joined_at"),
               "updated_at": st.get("updated_at"), "fips": bool(ctx.is_dod), "ad_allowed": not ctx.is_dod,
               "front": bool(Front().plan(ctx)), "changes": self.changes(ctx, {**c, "mode": c.get("mode") or mode}),
               "warnings": st.get("warnings") or [],
               "links": [{"name": "FreeIPA console", "url": f"https://{st['server']}/ipa/ui",
                          "about": "The directory's own web console (admin)"}] if mode in ("host-ipa", "join-ipa")
               and st.get("server") else []}
        if ctx.is_dod:
            out["controls"] = self.controls(ctx, st, c)
        return out

    def changes(self, ctx, c: dict) -> list[dict]:
        """"What this changes", in plain words, for the form, the page and the review (no secrets)."""
        mode = c.get("mode") or "join-ipa"
        dom = (c.get("domain") or "").lower() if mode != "host-ipa" else ctx.domain
        out = []
        if mode == "host-ipa":
            out += [{"icon": "server", "title": "FreeIPA runs on this server",
                     "detail": f"Directory, Kerberos (realm {conf.realm_of(ctx.domain)}) and its own certificate "
                               "authority, from the base system's packages. About 2 GB of memory."},
                    {"icon": "waypoints", "title": "Port 443 is shared",
                     "detail": f"FreeIPA's names ({ctx.hostname()}.{ctx.domain}, ipa-ca.{ctx.domain}) go straight to "
                               "its own web server; every app keeps its address through the gateway."},
                    {"icon": "globe", "title": "DNS names for the directory",
                     "detail": "Kerberos and LDAP records (SRV) next to the app names, or a list to add to your DNS."},
                    {"icon": "ethernet-port", "title": "New ports on the network",
                     "detail": "Kerberos 88 and 464, LDAP 389 and 636 for the computers that join."}]
        else:
            what = "Active Directory" if mode == "join-ad" else "FreeIPA / IdM"
            out.append({"icon": "link", "title": f"This server joins {dom or 'the domain'} ({what})",
                        "detail": "Its own machine account and key (/etc/krb5.keytab); time must agree with the "
                                  "domain's within 5 minutes."})
        out.append({"icon": "users-round", "title": "Directory accounts sign in here",
                    "detail": "SSSD adds the directory's people next to the local accounts (those keep working)"
                              + (", with home folders made at the first sign-in" if c.get("homedirs", True) else "")
                              + "; sudo rules come from the directory."})
        if c.get("federate", True):
            out.append({"icon": "key-round", "title": "Web sign-in uses the directory",
                        "detail": "Accounts (Keycloak) reads the directory: the same user name and password in every "
                                  "app; groups map by name (quorate-admins, quorate-users, ...)."})
        if mode != "join-ad" and (mode == "host-ipa" or (c.get("manage_people", True) and c.get("enrol") != "otp")):
            out.append({"icon": "user-plus", "title": "People are added in the directory",
                        "detail": "The People page adds people, groups and one-time passwords in FreeIPA."})
        if c.get("smartcard"):
            out.append({"icon": "id-card", "title": "Smart cards sign in directory accounts",
                        "detail": "A certificate mapping rule; the card authorities stay in "
                                  "/etc/sssd/pki/sssd_auth_ca_db.pem (DOD Desktop: Smart card)."})
        out.append({"icon": "file-text", "title": "Files Quorate writes",
                    "detail": f"{SSSD_SNIPPET}; authselect keeps its smart card, faillock and history features"
                              + (f"; {STREAM_CONF} and FreeIPA's httpd on 127.0.0.1:{conf.IPA_HTTPS}"
                                 if mode == "host-ipa" else "") + ". Everything is undone when it is switched off."})
        return out

    def controls(self, ctx, st: dict, c: dict) -> list[dict]:
        """What the directory enforces, for the compliance matrix (S4's contract); nothing while it is off."""
        from quorate.controls import control
        mode = st.get("mode") if st.get("joined_at") else None
        if not mode:
            return []
        hosted = mode == "host-ipa"
        pw = st.get("pwpolicy") or {}
        strong = int(pw.get("krbpwdminlength") or 0) >= 15 and int(pw.get("krbpwdmindiffchars") or 0) >= 4
        history = int(pw.get("krbpwdhistorylength") or 0) >= 5
        lockout = 0 < int(pw.get("krbpwdmaxfailure") or 0) <= 3
        ev = "Directory page; " + (f"FreeIPA {st.get('server')}" if mode != "join-ad" else f"AD {st.get('domain')}")
        rows = [
            control("3.5.1", "met", "Every person has one directory account (a unique user name and ID); this "
                    "machine has its own account and key in the directory.", ev + "; /etc/krb5.keytab"),
            control("3.5.2", "met", "Directory accounts sign in with Kerberos or an encrypted LDAP bind (or a smart "
                    "card mapped by the directory) before any access.", SSSD_SNIPPET),
            control("3.5.4", "met", "Kerberos tickets and TLS: sign-ins cannot be replayed.", "/etc/krb5.conf"),
            control("3.5.9", "met" if mode != "join-ad" else "partial",
                    "A password an administrator sets is expired at once: it must be changed at the first sign-in."
                    if mode != "join-ad" else "Temporary passwords follow your AD settings (\"User must change "
                    "password at next logon\").", ev),
            control("3.5.10", "met", "The directory keeps only Kerberos keys (AES) and salted hashes; passwords "
                    "travel encrypted (Kerberos, LDAPS).", ev),
        ]
        if mode != "join-ad":
            rows += [
                control("3.5.7", "met" if strong else "partial",
                        "Directory password policy: at least 15 characters from 4 kinds." if strong else
                        f"The directory's policy asks for {pw.get('krbpwdminlength', '?')} characters from "
                        f"{pw.get('krbpwdmindiffchars', '?')} kinds (15 and 4 meet 3.5.7 as Quorate reads it).",
                        "ipa pwpolicy-show global_policy"),
                control("3.5.8", "met" if history else "partial",
                        f"The last {pw.get('krbpwdhistorylength', 0)} passwords cannot be used again.",
                        "ipa pwpolicy-show global_policy"),
                control("3.1.8", "met" if lockout else "partial",
                        f"{pw.get('krbpwdmaxfailure', '?')} wrong passwords lock a directory account for "
                        f"{int(pw.get('krbpwdlockoutduration') or 0) // 60} minutes.", "ipa pwpolicy-show"),
            ]
        if hosted:
            rows.append(control("3.1.1", "met" if c.get("hbac") else "partial",
                                "Only members of quorate-users (and the directory's admins) may sign in to its "
                                "computers (HBAC rule quorate-people; allow_all is off)." if c.get("hbac") else
                                "Every directory account may sign in to every computer in it (allow_all): turn on "
                                "\"Only Quorate people may sign in\".", "ipa hbacrule-show quorate-people"))
            if c.get("admin_sudo", True):
                rows.append(control("3.1.5", "partial", "sudo on the directory's computers only for quorate-admins; "
                                    "who is an administrator is the organisation's decision.",
                                    "ipa sudorule-show quorate-admins-sudo"))
        rows.append(control("3.1.2", "partial", "Groups (quorate-admins, cui-users, ...) decide what each person may "
                            "use in the apps and on the computers.", ev))
        if c.get("smartcard"):
            rows.append(control("3.5.3", "partial", "Smart cards sign directory accounts in on DOD desktops; MFA for "
                                "every network sign-in also needs Accounts' second step (or cards required).",
                                "certificate mapping rule quorate-smartcard"))
        return rows

    # ------------------------------------------------------------------------------------------ apply
    def apply(self, ctx, choices):
        if ctx.base == "ubuntu-layer":
            raise SetupError("The directory is not offered on the Quorate layer for DGX OS.")
        mode = choices.get("mode") or "join-ipa"
        if mode not in MODES:
            raise SetupError(f"Unknown way to get a directory: {mode}.")
        if mode == "join-ad" and ctx.is_dod:
            raise SetupError(AD_FIPS)
        st = read_state(ctx)
        if st.get("mode") and st.get("joined_at") and not self._same(ctx, st, mode, choices):
            if st["mode"] == "host-ipa" and not choices.get("confirm_remove"):
                raise SetupError("This server holds the directory: tick \"Yes, remove the directory from this "
                                 "server\" to switch (every account in it is deleted), or keep running it here.")
            ctx.say(f"Leaving {st.get('domain')} first")
            self.leave(ctx, st)
            st = {}
        undo = Undo(ctx)
        try:
            if mode == "host-ipa":
                st = self.host(ctx, choices, st, undo)
            elif mode == "join-ipa":
                st = self.join_ipa(ctx, choices, st, undo)
            else:
                st = self.join_ad(ctx, choices, st, undo)
            self.local(ctx, st, choices, undo)
        except SetupError:
            ctx.warn("The directory was not set up; what was changed is put back")
            undo.run()
            if ctx.exists(STATE) and not read_state(ctx).get("joined_at"):
                ctx.remove(STATE)
            raise
        st["warnings"] = []
        write_state(ctx, st)
        self.after(ctx, st, choices)
        write_state(ctx, st)
        ctx.config["mode"] = mode
        where = "running here" if mode == "host-ipa" else f"joined ({st.get('server') or st.get('domain')})"
        ctx.say(f"Directory {st['domain']} {where}: {st.get('people', 0)} people, "
                f"{'people are managed here' if st.get('writable') else 'people are managed in the directory'}")

    def _same(self, ctx, st: dict, mode: str, c: dict) -> bool:
        if st.get("mode") != mode:
            return False
        if mode == "host-ipa":
            return True
        return (c.get("domain") or "").lower().rstrip(".") == (st.get("domain") or "")

    # --- join FreeIPA -----------------------------------------------------------------------------------
    def join_ipa(self, ctx, c: dict, st: dict, undo: Undo) -> dict:
        domain = (c.get("domain") or "").lower().rstrip(".")
        if not domain:
            raise SetupError("Domain: which FreeIPA / IdM domain should this server join?")
        realm = conf.realm_of(domain)
        fqdn = (c.get("host_name") or f"{ctx.hostname()}.{domain}").lower()
        if st.get("joined_at") and ctx.exists(IPA_DEFAULT):
            ctx.detail(f"Already in {domain}")
            return st
        self.need(ctx, "ipa-client-install", "ipa-client" if ctx.base == "el" else "freeipa-client")
        otp = c.get("enrol") == "otp"
        secret = c.get("otp") if otp else c.get("password")
        if not secret:
            raise SetupError("Type the one-time enrolment password." if otp else
                             "Type the administrator's password (it is used for this join only, not kept).")
        before = self.authselect(ctx)
        cmd = [python(), "-I", RUNNER.as_posix(), "ipa-client-install", "--unattended", "--domain", domain,
               "--realm", realm, "--hostname", fqdn, "--no-ntp"]
        if c.get("server"):
            cmd += ["--server", c["server"].lower()]
        if c.get("homedirs", True):
            cmd.append("--mkhomedir")
        if ctx.is_dod:
            cmd.append("--no-sshd")         # sshd's settings are the compliance module's (STIG)
        if not otp:
            cmd += ["--principal", c.get("principal") or "admin"]
        undo.keep_file(SSSD_CONF)
        undo.add("leave the domain again", lambda: ctx.run(["ipa-client-install", "--uninstall", "--unattended"],
                                                           check=False, timeout=900))
        ctx.say(f"Joining {domain} (FreeIPA / IdM) as {fqdn}")
        rc = ctx.stream(cmd, input=json.dumps({"options": {"--password": secret}}))
        if rc != 0:
            raise SetupError(f"This server could not join {domain}: ipa-client-install stopped (its log: "
                             "/var/log/ipaclient-install.log). Check the domain, the password and that this server "
                             "can reach the directory's servers (DNS, ports 88, 389, 443, 464).")
        self.restore_authselect(ctx, before)
        found = ipa_default(ctx)
        st = {"mode": "join-ipa", "domain": domain, "realm": found.get("realm") or realm,
              "server": found.get("server") or c.get("server") or f"ipa.{domain}", "fqdn": found.get("host") or fqdn,
              "basedn": found.get("basedn") or conf.suffix_of(realm), "joined_at": time.strftime("%Y-%m-%d %H:%M"),
              "writable": False, "authselect_before": before, "ca": self.ca_info(ctx)}
        if not otp and c.get("manage_people", True):
            with Ticket(ctx, f"{c.get('principal') or 'admin'}@{st['realm']}", password=secret) as cc:
                self.manager(ctx, st, cc)
                if c.get("federate", True):
                    self.sysaccount(ctx, st, cc)
        return st

    # --- join AD ----------------------------------------------------------------------------------------
    def join_ad(self, ctx, c: dict, st: dict, undo: Undo) -> dict:
        domain = (c.get("domain") or "").lower().rstrip(".")
        if not domain:
            raise SetupError("Domain: which Active Directory domain should this server join?")
        if st.get("joined_at"):
            return st
        self.need(ctx, "realm", "realmd")
        if not c.get("password"):
            raise SetupError("Type the domain administrator's password (it is used for this join only, not kept).")
        before = self.authselect(ctx)
        cmd = ["realm", "join", "--verbose", "--client-software=sssd",
               f"--membership-software={'samba' if c.get('samba_member') else 'adcli'}",
               "--user", c.get("principal") or "Administrator"]
        if c.get("computer_ou"):
            cmd.append(f"--computer-ou={c['computer_ou']}")
        if c.get("server"):
            cmd.append(c["server"])
        else:
            cmd.append(domain)
        undo.keep_file(SSSD_CONF)
        undo.add("leave the domain again", lambda: ctx.run(["realm", "leave", "--verbose", domain], check=False,
                                                           timeout=300))
        ctx.say(f"Joining {domain} (Active Directory)")
        rc = ctx.stream(cmd, input=f"{c['password']}\n")
        if rc != 0:
            raise SetupError(f"This server could not join {domain} (realm join stopped). Check the domain, the user "
                             "and password, and that this server can reach a domain controller (DNS, ports 88, 389, "
                             "445, 464).")
        self.restore_authselect(ctx, before)
        return {"mode": "join-ad", "domain": domain, "realm": conf.realm_of(domain), "server": c.get("server") or "",
                "fqdn": f"{ctx.hostname()}.{domain}", "basedn": conf.suffix_of(domain),
                "joined_at": time.strftime("%Y-%m-%d %H:%M"), "writable": False, "authselect_before": before,
                "samba": bool(c.get("samba_member"))}

    # --- host FreeIPA -----------------------------------------------------------------------------------
    def host(self, ctx, c: dict, st: dict, undo: Undo) -> dict:
        domain = ctx.domain
        realm = conf.realm_of(domain)
        fqdn = f"{ctx.hostname()}.{domain}"
        address = lan_address(ctx)
        if st.get("joined_at") and ctx.exists(IPA_DEFAULT):
            self.httpd_ports(ctx, undo)
            self.front_on(ctx, fqdn, domain, undo)
            return st
        self.need(ctx, "ipa-server-install", "ipa-server" if ctx.base == "el" else "freeipa-server")
        if not address:
            raise SetupError("FreeIPA needs this server's network address, and none was found: connect it to the "
                             "network (a fixed address is best), then Apply again.")
        if not ctx.is_dod:
            busy = [s for s in ("arr", "games") if ctx.stacks.is_installed(s)]
            if busy:
                raise SetupError("FreeIPA's certificate service needs ports 8080 and 8443, which qBittorrent / "
                                 "Crafty use here. Turn those apps off first, or join an existing directory.")
        mem = float((ctx.hardware or {}).get("memory_gb") or 0)
        if mem and mem < 4:
            raise SetupError(f"FreeIPA needs at least 4 GB of memory; this server has {mem:.0f} GB.")
        before = self.authselect(ctx)
        self.httpd_ports(ctx, undo)
        self.front_on(ctx, fqdn, domain, undo)
        undo.keep_file("/etc/hosts")
        ctx.write_file("/etc/hosts", conf.hosts_with(ctx.read_file("/etc/hosts") or "", address, fqdn))
        admin = ctx.secrets.get_or_create(ADMIN_SECRET, 18, "urlsafe")
        dm = ctx.secrets.get_or_create(DM_SECRET, 24, "urlsafe")
        cmd = [python(), "-I", RUNNER.as_posix(), "ipa-server-install", "--unattended", "--hostname", fqdn,
               "--domain", domain, "--realm", realm, "--ip-address", address, "--no-host-dns", "--no-ntp"]
        if c.get("homedirs", True):
            cmd.append("--mkhomedir")
        if ctx.is_dod:
            cmd.append("--no-sshd")
        undo.keep_file(SSSD_CONF)
        undo.add("remove FreeIPA again", lambda: ctx.run(["ipa-server-install", "--uninstall", "--unattended"],
                                                         check=False, timeout=1800))
        ctx.say(f"Installing FreeIPA ({realm}) on this server: this takes 10 to 20 minutes")
        rc = ctx.stream(cmd, input=json.dumps({"options": {"--admin-password": admin, "--ds-password": dm}}))
        if rc != 0:
            raise SetupError("FreeIPA did not install (its log: /var/log/ipaserver-install.log); everything it "
                             "changed is being put back.")
        self.restore_authselect(ctx, before)
        st = {"mode": "host-ipa", "domain": domain, "realm": realm, "server": fqdn, "fqdn": fqdn,
              "basedn": conf.suffix_of(realm), "joined_at": time.strftime("%Y-%m-%d %H:%M"), "writable": False,
              "authselect_before": before, "servers": [fqdn], "address": address, "ca": self.ca_info(ctx)}
        with Ticket(ctx, f"admin@{realm}", password=admin) as cc:
            ipa = IPA(transport(ctx, fqdn, cc))
            ipa.set_pwpolicy(**(DOD_PWPOLICY if ctx.is_dod else CONSUMER_PWPOLICY))
            for g in registry.groups(ctx.is_dod):
                ipa.ensure_group(g, GROUP_HELP.get(g, g))
            self.manager(ctx, st, cc)
            self.sysaccount(ctx, st, cc)
        ctx.say("FreeIPA is running here; its web console is https://" + fqdn + "/ipa/ui (user admin)")
        return st

    def httpd_ports(self, ctx, undo: Undo) -> None:
        """FreeIPA's httpd on 127.0.0.1:8980/8981 (before ipa-server-install starts it), SELinux labels for the
        ports, and a drop-in that keeps them after updates."""
        http, ssl = ctx.read_file(conf.HTTPD_CONF), ctx.read_file(conf.SSL_CONF)
        if http is None or ssl is None:
            raise SetupError("httpd and mod_ssl are missing (FreeIPA's packages bring them): install "
                             + ("ipa-server" if ctx.base == "el" else "freeipa-server") + " first.")
        new_http, new_ssl = conf.httpd_ports(http, ssl)
        for path, old, new in ((conf.HTTPD_CONF, http, new_http), (conf.SSL_CONF, ssl, new_ssl)):
            if old != new:
                undo.keep_file(path)
                ctx.write_file(path, new, 0o644)
        undo.keep_file(HTTPD_DROPIN)
        if ctx.write_file(HTTPD_DROPIN, conf.httpd_dropin(python(), (Path(__file__).with_name(
                "_directory_conf.py")).as_posix()), 0o644, backup=False):
            ctx.systemctl("daemon-reload")
        if ctx.which("semanage"):
            for port in conf.PORTS:
                if ctx.run(["semanage", "port", "-a", "-t", "http_port_t", "-p", "tcp", str(port)], check=False,
                           timeout=300).returncode != 0:
                    ctx.run(["semanage", "port", "-m", "-t", "http_port_t", "-p", "tcp", str(port)], check=False,
                            timeout=300)
        ctx.detail(f"FreeIPA's web server: 127.0.0.1:{conf.IPA_HTTP} and :{conf.IPA_HTTPS} (the gateway keeps "
                   "80 and 443)")

    def front_on(self, ctx, fqdn: str, domain: str, undo: Undo) -> None:
        """The SNI front: front.json, the provider, and the gateway written now (FreeIPA's installer already talks
        to https://<its name>/ while it runs)."""
        if ctx.which("nginx") and not ctx.exists("/usr/share/nginx/modules/mod-stream.conf") and not ctx.dry_run:
            raise SetupError("nginx's stream module is missing: install nginx-mod-stream (it is on the DOD image).")
        plan = conf.front_plan(fqdn, domain)
        undo.keep_file(FRONT)
        undo.keep_file(STREAM_CONF)
        undo.keep_file(NGINX_MAIN)
        undo.add("give port 443 back to the gateway", lambda: self._gateway_commit(ctx))
        ctx.mkdir(ETC, 0o755)
        ctx.write_json(FRONT, plan, mode=0o644)
        ctx.provide("gateway-front", Front())
        self._gateway_commit(ctx)
        ctx.detail("Port 443: FreeIPA's names pass through to it; the apps stay behind the gateway")

    def _gateway_commit(self, ctx) -> None:
        """The gateway written now; nginx restarted (not reloaded) because port 443 moves between nginx's http and
        stream parts."""
        if not ctx.exists(FRONT):
            ctx.unprovide("gateway-front")
        ctx.gateway.commit()
        if ctx.unit_active("nginx"):
            ctx.systemctl("restart", "nginx")

    # --- shared pieces ------------------------------------------------------------------------------------
    def need(self, ctx, program: str, package: str) -> None:
        if ctx.which(program):
            return
        if not ctx.is_dod:
            ctx.say(f"Installing {package}")
            if ctx.stream(["dnf", "-y", "install", package]) == 0 and ctx.which(program):
                return
        raise SetupError(f"{program} is not installed (package {package}; the DOD image carries it).")

    def authselect(self, ctx) -> list[str]:
        proc = ctx.run(["authselect", "current", "--raw"], check=False, timeout=30)
        return conf.parse_authselect(proc.stdout or "")[1] if proc.returncode == 0 else []

    def restore_authselect(self, ctx, before: list[str]) -> None:
        """FreeIPA's client runs `authselect select sssd with-mkhomedir with-sudo --force`: the features other
        areas chose (smart card, faillock, password history) come back."""
        now = self.authselect(ctx)
        for feature in conf.authselect_restore(before, now):
            ctx.run(["authselect", "enable-feature", feature], check=False, timeout=60)
            ctx.detail(f"authselect: {feature} kept")

    def ca_info(self, ctx) -> dict:
        if not ctx.exists(IPA_CA) or not ctx.which("openssl"):
            return {}
        proc = ctx.run(["openssl", "x509", "-in", ctx.path(IPA_CA).as_posix(), "-noout", "-subject", "-enddate",
                        "-fingerprint", "-sha256", "-nameopt", "RFC2253"], check=False)
        out = {}
        for line in (proc.stdout or "").splitlines():
            k, _, v = line.partition("=")
            k = k.strip().lower()
            if k == "subject":
                out["subject"] = v.strip()
            elif k == "notafter":
                out["expires"] = v.strip()
            elif "fingerprint" in k:
                out["sha256"] = v.strip()
        return out

    def manager(self, ctx, st: dict, ccache: str) -> None:
        """Quorate's own service principal quorate/<fqdn> with the role "Quorate people managers" and a keytab
        (0600): routine work never needs the admin password."""
        principal = f"quorate/{st['fqdn']}@{st['realm']}"
        ipa = IPA(transport(ctx, st["server"], ccache))
        for g in registry.groups(ctx.is_dod):
            ipa.ensure_group(g, GROUP_HELP.get(g, g))
        ipa.ensure_manager(ROLE, principal, PRIVILEGES)
        ctx.mkdir(ETC, 0o755)
        if not ctx.exists(KEYTAB):
            proc = ctx.run(["ipa-getkeytab", "-s", st["server"], "-p", principal, "-k", ctx.path(KEYTAB).as_posix()],
                           check=False, timeout=120, env={"PATH": "/usr/sbin:/usr/bin", "KRB5CCNAME": ccache})
            if proc.returncode != 0:
                ctx.warn("Quorate could not get its own key for the directory: people are managed in FreeIPA's own "
                         "console until the next Apply.")
                return
        try:
            ctx.path(KEYTAB).chmod(0o600)
        except OSError:
            pass
        st["principal"] = principal
        st["writable"] = True

    def sysaccount(self, ctx, st: dict, ccache: str) -> None:
        """The system account single sign-on binds with (read only), its password made here and kept root-only."""
        dn = f"uid=quorate-sso,cn=sysaccounts,cn=etc,{st['basedn']}"
        password = ctx.secrets.get_or_create(BIND_SECRET, 24, "urlsafe")
        env = {"PATH": "/usr/sbin:/usr/bin", "KRB5CCNAME": ccache}
        url = f"ldaps://{st['server']}"
        proc = ctx.run(["ldapmodify", "-Q", "-Y", "GSSAPI", "-H", url], input=conf.sysaccount_ldif(dn, password),
                       check=False, timeout=60, env=env)
        if proc.returncode == 68:          # already there: set its password again
            proc = ctx.run(["ldapmodify", "-Q", "-Y", "GSSAPI", "-H", url],
                           input=conf.sysaccount_ldif(dn, password, modify=True), check=False, timeout=60, env=env)
        if proc.returncode != 0:
            ctx.warn("The account single sign-on reads the directory with could not be made: web sign-in keeps its "
                     "own accounts for now.")
            return
        st["bind_dn"] = dn

    def local(self, ctx, st: dict, c: dict, undo: Undo) -> None:
        kind = "ad" if st["mode"] == "join-ad" else "ipa"
        undo.keep_file(SSSD_SNIPPET)
        ctx.mkdir("/etc/sssd/conf.d", 0o711)
        owner = (0, ctx.users.gid("sssd")) if ctx.users.gid("sssd") is not None else None
        changed = ctx.write_file(SSSD_SNIPPET, conf.sssd_snippet(kind, st["domain"], smartcard=bool(c.get("smartcard")),
                                                                  homedirs=bool(c.get("homedirs", True))),
                                 0o640 if owner else 0o600, owner=owner)
        check = ctx.run(["sssctl", "config-check"], check=False, timeout=60)
        if check.returncode != 0:
            raise SetupError("SSSD refused the directory settings (sssctl config-check): "
                             + ((check.stdout or check.stderr or "").strip().splitlines() or ["no detail"])[-1])
        if changed:
            ctx.systemctl("restart", "sssd")
        if c.get("homedirs", True):
            ctx.systemctl("enable", "--now", "oddjobd")

    def after(self, ctx, st: dict, c: dict) -> None:
        """What may fail without undoing the join (it is said, and the next Apply tries again)."""
        warnings = st.setdefault("warnings", [])
        if st["mode"] == "host-ipa":
            self.dns(ctx, st)
            for svc in ("kerberos", "kpasswd", "ldap", "ldaps"):
                ctx.firewall.allow(svc)
        if st.get("writable"):
            try:
                self.provider().call(ctx, lambda ipa: self.directory_rules(ctx, ipa, st, c))
            except SetupError as exc:
                warnings.append(f"Directory rules: {exc}")
                ctx.warn(f"The directory's rules wait for the next Apply ({exc})")
        if c.get("federate", True):
            try:
                self.federate(ctx, st, c)
            except SetupError as exc:
                warnings.append(f"Web sign-in: {exc}")
                ctx.warn(f"Web sign-in keeps its own accounts for now ({exc})")
        elif st.get("federation"):
            self.unfederate(ctx, st)
        self.counts(ctx, st)

    def directory_rules(self, ctx, ipa: IPA, st: dict, c: dict) -> None:
        if c.get("smartcard"):
            ipa.ensure_certmaprule(CERTMAP_RULE, conf.SMARTCARD_MATCHRULE, conf.SMARTCARD_IPA_MAPRULE)
        if st["mode"] != "host-ipa":
            return
        if c.get("admin_sudo", True):
            ipa.ensure_sudo_for(SUDO_RULE, "quorate-admins")
        if c.get("hbac"):
            ipa.ensure_hbac(HBAC_RULE, ["quorate-users", "admins"])
            ipa.hbac_disable("allow_all")
        st["pwpolicy"] = {k: first(ipa.pwpolicy(), k) for k in DOD_PWPOLICY}

    def counts(self, ctx, st: dict) -> None:
        if not st.get("writable"):
            return
        try:
            def go(ipa):
                st["people"] = len(ipa.users("quorate-users"))
                st["groups"] = len([g for g in ipa.groups() if first(g, "cn") in registry.groups(ctx.is_dod)])
                st["servers"] = ipa.servers() or st.get("servers") or []
                if not st.get("pwpolicy"):
                    st["pwpolicy"] = {k: first(ipa.pwpolicy(), k) for k in DOD_PWPOLICY}
            self.provider().call(ctx, go)
        except SetupError as exc:
            ctx.log(f"directory: counts: {exc}")

    def dns(self, ctx, st: dict) -> None:
        """Kerberos/LDAP records in Quorate's DNS (unbound on DOD, AdGuard on consumer), else listed on the page."""
        records = conf.dns_records(domain=st["domain"], realm=st["realm"], fqdn=st["fqdn"], address=st.get("address"))
        st["dns_records"] = records
        st["dns_served"] = False
        net = ctx.module_config("network") if ctx.module_enabled("network") else {}
        if not net or not net.get("dns", True):
            ctx.detail("DNS: add the directory's records to your DNS (listed on the Directory page)")
            return
        if ctx.is_dod and ctx.which("unbound"):
            if ctx.write_file(UNBOUND_SNIPPET, conf.unbound_snippet(records), 0o644, backup=False):
                if ctx.run(["unbound-checkconf"], check=False, timeout=60).returncode != 0:
                    ctx.remove(UNBOUND_SNIPPET)
                    raise SetupError("unbound refused the directory's records")
                ctx.systemctl("reload-or-restart", "unbound")
            st["dns_served"] = True
        elif not ctx.is_dod:
            st["dns_served"] = self.adguard(ctx, records)

    def adguard(self, ctx, records: list[dict]) -> bool:
        from quorate.modules.network import ADGUARD_API, ADGUARD_SECRET, curl_config
        password = ctx.secrets.get(ADGUARD_SECRET)
        if not password:
            return False
        auth = ("admin", password)
        proc = ctx.run(["curl", "-K", "-"], input=curl_config(f"{ADGUARD_API}/control/filtering/status", auth=auth),
                       check=False, timeout=30)
        try:
            have = json.loads(proc.stdout or "{}").get("user_rules") or []
        except (ValueError, AttributeError):
            return False
        rules = conf.adguard_rules(records, have)
        if rules != have:
            ctx.run(["curl", "-K", "-"], input=curl_config(f"{ADGUARD_API}/control/filtering/set_rules", auth=auth,
                                                           method="POST", data={"rules": rules}), check=False)
        return True

    def federate(self, ctx, st: dict, c: dict) -> None:
        kc = keycloak(ctx)
        if kc is None:
            return
        kind = "ad" if st["mode"] == "join-ad" else "ipa"
        bind_dn = st.get("bind_dn") or c.get("bind_dn")
        if c.get("bind_password"):
            ctx.secrets.set(BIND_SECRET, c["bind_password"])
        password = ctx.secrets.get(BIND_SECRET)
        if not bind_dn or not password:
            raise SetupError("no account to read the directory with: give one in Setup > Directory")
        base = st.get("basedn") or conf.suffix_of(st["realm"])
        groups_dn = f"cn=groups,cn=accounts,{base}" if kind == "ipa" else base
        users_filter = (f"(memberOf=cn=quorate-users,{groups_dn})" if kind == "ipa"
                        else f"(memberOf=CN=quorate-users,CN=Users,{base})")
        server = st.get("server") or st["domain"]
        rep = fed.ldap_component(kind, realm_id=(kc.get_realm() or {}).get("id") or "quorate",
                                 url=f"ldaps://{server}", base=base, bind_dn=bind_dn, bind_password=password,
                                 users_filter=users_filter)
        self.keycloak_trust(ctx, st)
        result = fed.ensure_federation(kc, rep, fed.group_mapper(kind, groups_dn=groups_dn,
                                                                names=registry.groups(ctx.is_dod)))
        st["federation"] = {"id": result["id"], "mapper": result["mapper"], "url": f"ldaps://{server}",
                            "synced_at": time.strftime("%Y-%m-%d %H:%M")}
        ctx.say("Web sign-in (Accounts) reads the directory: people sign in to the apps with their directory account")

    def keycloak_trust(self, ctx, st: dict) -> None:
        """Keycloak trusts the directory's CA for LDAPS and finds its server by name (the container's extra_hosts)."""
        pem = ctx.read_file(IPA_CA)
        changed = False
        if pem and "BEGIN CERTIFICATE" in pem:
            ctx.mkdir(str(Path(KC_TRUST).parent), 0o755)
            changed = ctx.write_file(KC_TRUST, pem, 0o644, backup=False)
        server = st.get("server") or ""
        address = "host-gateway" if st["mode"] == "host-ipa" else self.resolve(ctx, server)
        env_changed = False
        if server and address and ctx.stacks.is_installed("identity"):
            env_changed = ctx.stacks.update_env("identity", {"QUORATE_DIRECTORY_HOST": server,
                                                             "QUORATE_DIRECTORY_ADDRESS": address})
        if env_changed:
            ctx.stacks.up("identity")
        elif changed:
            ctx.run(["docker", "restart", "keycloak"], check=False, timeout=180)

    def resolve(self, ctx, name: str) -> str | None:
        proc = ctx.run(["getent", "ahostsv4", name], check=False, timeout=20)
        words = (proc.stdout or "").split()
        return words[0] if proc.returncode == 0 and words else None

    def unfederate(self, ctx, st: dict) -> None:
        try:
            kc = keycloak(ctx)
            if kc is not None and fed.remove_federation(kc):
                ctx.say("Web sign-in no longer reads the directory")
        except SetupError as exc:
            ctx.warn(f"Web sign-in still reads the directory ({exc})")
        st["federation"] = {}
        ctx.remove(KC_TRUST)

    # ------------------------------------------------------------------------------------------ leave / off
    def leave(self, ctx, st: dict) -> None:
        mode = st.get("mode")
        if st.get("federation"):
            self.unfederate(ctx, st)
        if mode == "join-ipa":
            ctx.stream(["ipa-client-install", "--uninstall", "--unattended"])
        elif mode == "join-ad":
            ctx.stream(["realm", "leave", "--verbose", st.get("domain") or ""])
        elif mode == "host-ipa":
            ctx.say("Removing FreeIPA from this server (every account in it goes)")
            ctx.stream(["ipa-server-install", "--uninstall", "--unattended"])
            ctx.remove(FRONT)
            ctx.remove(STREAM_CONF, backup=True)
            self._gateway_commit(ctx)
            ctx.remove(HTTPD_DROPIN)
            ctx.remove(UNBOUND_SNIPPET)
            ctx.write_file("/etc/hosts", conf.hosts_with(ctx.read_file("/etc/hosts") or "", None, st.get("fqdn") or ""))
            for svc in ("kerberos", "kpasswd", "ldap", "ldaps"):
                ctx.firewall.remove(svc)
            for secret in (ADMIN_SECRET, DM_SECRET):
                ctx.secrets.delete(secret)
        self.restore_authselect(ctx, st.get("authselect_before") or [])
        ctx.remove(SSSD_SNIPPET, backup=True)
        ctx.remove(SAMBA_SNIPPET)
        ctx.remove(KEYTAB)
        ctx.secrets.delete(BIND_SECRET)
        ctx.remove(STATE)
        ctx.systemctl("try-restart", "sssd")

    def disable(self, ctx):
        st = read_state(ctx)
        if st.get("mode") == "host-ipa" and st.get("joined_at"):
            raise SetupError("This server holds the directory: remove it on the Directory page first (Remove the "
                             "directory), which deletes every account in it.")
        if st.get("joined_at"):
            self.leave(ctx, st)
            ctx.say(f"Directory off: this server left {st.get('domain')}; local accounts and Accounts' own people "
                    "keep working")

    # ------------------------------------------------------------------------------------------ heal
    def health(self, ctx):
        st = read_state(ctx)
        if not st.get("joined_at"):
            return None
        services = []
        sssd = ctx.unit_active("sssd")
        services.append({"name": "Directory accounts (SSSD)", "ok": sssd, "unit": "sssd.service"})
        online = None
        if sssd and st.get("mode") != "host-ipa":
            proc = ctx.run(["sssctl", "domain-status", st.get("domain") or "", "-o"], check=False, timeout=10)
            m = re.search(r"Online status:\s*(\w+)", proc.stdout or "")
            online = bool(m and m.group(1) == "Online")
            services.append({"name": f"Directory {st.get('domain')} reachable", "ok": bool(online),
                             "detail": "" if online else "offline: cached sign-ins only"})
        if st.get("mode") == "host-ipa":
            proc = ctx.run(["ipactl", "status"], check=False, timeout=30)
            for line in (proc.stdout or "").splitlines():
                m = re.match(r"^\s*(.+?) Service: (\w+)", line)
                if m:
                    services.append({"name": f"FreeIPA {m.group(1)}", "ok": m.group(2) == "RUNNING"})
            if not any(s["name"].startswith("FreeIPA") for s in services):
                services.append({"name": "FreeIPA", "ok": proc.returncode == 0, "unit": "ipa.service"})
            services.append({"name": "Port 443 shared (SNI front)", "ok": ctx.exists(STREAM_CONF) and
                             ctx.unit_active("nginx")})
        ok = all(s["ok"] for s in services if s["name"] != f"Directory {st.get('domain')} reachable")
        return {"ok": ok, "detail": "" if online is not False else "the directory is offline (cached sign-ins work)",
                "services": services, "public": {"mode": st.get("mode"), "domain": st.get("domain"),
                                                 "people": st.get("people", 0)}}

    def maintain(self, ctx):
        st = read_state(ctx)
        if not st.get("joined_at"):
            return
        if st.get("mode") == "host-ipa":
            http, ssl = ctx.read_file(conf.HTTPD_CONF), ctx.read_file(conf.SSL_CONF)
            if http is not None and ssl is not None and not conf.httpd_ports_ok(http, ssl):
                new_http, new_ssl = conf.httpd_ports(http, ssl)
                ctx.write_file(conf.HTTPD_CONF, new_http)
                ctx.write_file(conf.SSL_CONF, new_ssl)
                ctx.systemctl("try-restart", "httpd")
                ctx.say("FreeIPA's web server was put back on its loopback ports")
        self.counts(ctx, st)
        write_state(ctx, st)

    def providers(self, ctx):
        out = {"directory": DirectoryProvider()}
        if Front().plan(ctx):
            out["gateway-front"] = Front()
        return out

    @staticmethod
    def provider() -> DirectoryProvider:
        return DirectoryProvider()

    # ------------------------------------------------------------------------------------------ actions
    def actions(self):
        from quorate.modules._idhelpers import quiet_actions
        return quiet_actions({"discover": self.discover, "preview": self.preview, "admin_password": self.a_admin,
                              "remove_server": self.remove_server, "map_card": self.map_card,
                              "people_summary": self.people_summary, "trust_card_cas": self.trust_card_cas})

    def discover(self, ctx, payload):
        """realm discover <domain>: what kind of directory it is (IdM or AD), its realm and the packages it needs."""
        domain = str(payload.get("domain") or "").strip().lower().rstrip(".")
        if not re.match(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$", domain) or "." not in domain:
            raise SetupError("Domain: write it like corp.example.com.")
        proc = ctx.run(["realm", "discover", "--verbose", domain], check=False, timeout=60)
        found = parse_discover(proc.stdout or "", proc.stderr or "")
        if proc.returncode != 0 or not found.get("realm"):
            return {"ok": False, "message": f"No FreeIPA or Active Directory domain answers for {domain}: check the "
                                            "name and that this server uses DNS servers that know it.",
                    "values": {"discovered": {"domain": domain, "found": False}}}
        kind = "ad" if found.get("software") == "active-directory" else "ipa"
        found.update(domain=domain, found=True, kind=kind,
                     mode="join-ad" if kind == "ad" else "join-ipa",
                     allowed=not (kind == "ad" and ctx.is_dod))
        label = "Active Directory" if kind == "ad" else "FreeIPA / IdM"
        message = f"{domain}: {label}, Kerberos realm {found['realm']}" + (
            f", {len(found['servers'])} server(s) found" if found.get("servers") else "")
        if kind == "ad" and ctx.is_dod:
            message += ". " + AD_FIPS
        return {"ok": True, "message": message, "values": {"discovered": found, "mode": found["mode"]}}

    def preview(self, ctx, payload):
        return {"ok": True, "values": {"changes": self.changes(ctx, payload or {})}}

    def a_admin(self, ctx, payload):
        if read_state(ctx).get("mode") != "host-ipa":
            raise SetupError("FreeIPA does not run on this server.")
        secret = ctx.secrets.get(ADMIN_SECRET)
        if not secret:
            raise SetupError("The directory's admin password is not on this server.")
        audit(ctx, "show_admin_password", "admin")
        return {"ok": True, "secret": secret, "secret_label": "FreeIPA admin password",
                "message": f"FreeIPA's console: https://{read_state(ctx).get('server')}/ipa/ui (user admin). Change "
                           "it there if you like; Quorate uses its own key, not this password."}

    def remove_server(self, ctx, payload):
        st = read_state(ctx)
        if st.get("mode") != "host-ipa":
            raise SetupError("FreeIPA does not run on this server.")
        if payload.get("confirm") != st.get("domain"):
            raise SetupError(f"To remove the directory, type its name ({st.get('domain')}) to confirm.")
        self.leave(ctx, st)
        state = ctx.store.state(self.id)
        state.update(enabled=False, ok=True, error=None)
        ctx.store.save()
        audit(ctx, "remove_directory", st.get("domain") or "")
        return {"ok": True, "message": f"The directory {st.get('domain')} is removed from this server; the gateway "
                                       "has port 443 to itself again."}

    def map_card(self, ctx, payload):
        """A smart card's certificate (PEM) to a directory person: issuer and subject as FreeIPA certmapdata."""
        prov = self.provider()
        if not prov.writable(ctx):
            raise SetupError("Map cards in your directory's own console (Quorate may not change people there).")
        uid = str(payload.get("username") or "")
        pem = str(payload.get("certificate") or "")
        if "BEGIN CERTIFICATE" not in pem:
            raise SetupError("Paste the card's certificate (PEM, from quorate-smartcard or the card's reader).")
        tmp = f"{STATE_DIR}/card-{int(time.time())}.pem"
        ctx.mkdir(STATE_DIR, 0o750)
        ctx.write_file(tmp, pem, 0o600, backup=False)
        proc = ctx.run(["openssl", "x509", "-in", ctx.path(tmp).as_posix(), "-noout", "-issuer", "-subject",
                        "-nameopt", "RFC2253"], check=False)
        ctx.remove(tmp)
        names = {}
        for line in (proc.stdout or "").splitlines():
            k, _, v = line.partition("=")
            names[k.strip().lower()] = v.strip()
        if proc.returncode != 0 or not names.get("subject"):
            raise SetupError("That is not a certificate Quorate can read.")
        prov.call(ctx, lambda ipa: ipa.add_certmapdata(uid, names["issuer"], names["subject"]))
        audit(ctx, "map_card", uid, subject=names["subject"])
        return {"ok": True, "message": f"{uid}'s card signs them in on every computer in the directory ("
                                       f"{names['subject']}).", "values": {"subject": names["subject"],
                                                                         "issuer": names["issuer"]}}

    def trust_card_cas(self, ctx, payload):
        """The smart card authorities this machine trusts (U3's import-ca file) into FreeIPA, so every computer
        that joins trusts them too (ipa-cacert-manage install, then ipa-certupdate)."""
        st = read_state(ctx)
        if st.get("mode") != "host-ipa":
            raise SetupError("Only the directory's own server can add trusted authorities; ask your IdM admins.")
        src = "/etc/sssd/pki/sssd_auth_ca_db.pem"
        text = ctx.read_file(src) or ""
        certs = re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", text, re.S)
        if not certs:
            raise SetupError(f"There are no smart card authorities in {src} yet (DOD Desktop: Smart card > import).")
        admin = ctx.secrets.get(ADMIN_SECRET) or ""
        done = 0
        with Ticket(ctx, f"admin@{st['realm']}", password=admin) as cc:
            env = {"PATH": "/usr/sbin:/usr/bin", "KRB5CCNAME": cc}
            for i, pem in enumerate(certs):
                tmp = f"{STATE_DIR}/ca-{i}.pem"
                ctx.write_file(tmp, pem + "\n", 0o600, backup=False)
                if ctx.run(["ipa-cacert-manage", "install", ctx.path(tmp).as_posix(), "-t", "C,,"], check=False,
                           timeout=120, env=env).returncode == 0:
                    done += 1
                ctx.remove(tmp)
            ctx.run(["ipa-certupdate"], check=False, timeout=300, env=env)
        return {"ok": True, "message": f"{done} of {len(certs)} smart card authorities are trusted by the directory; "
                                       "joined computers pick them up with ipa-certupdate (Quorate runs it here)."}

    def people_summary(self, ctx, payload):
        prov = self.provider()
        if not prov.writable(ctx):
            st = read_state(ctx)
            return {"ok": True, "values": {"people": [], "writable": False, "people_count": st.get("people", 0)}}
        return {"ok": True, "values": {"people": prov.list_people(ctx), "writable": True}}


def parse_discover(out: str, err: str = "") -> dict:
    """`realm discover --verbose` output: {realm, software, client, packages, servers, configured}."""
    found: dict = {"packages": [], "servers": []}
    for line in (out or "").splitlines():
        m = re.match(r"^\s+([a-z-]+):\s*(.+)$", line)
        if not m:
            continue
        key, value = m.group(1), m.group(2).strip()
        if key == "realm-name":
            found["realm"] = value
        elif key == "server-software":
            found["software"] = value
        elif key == "client-software":
            found["client"] = value
        elif key == "required-package":
            found["packages"].append(value)
        elif key == "configured":
            found["configured"] = value
    for line in (err or "").splitlines() + (out or "").splitlines():
        m = re.search(r"Performing LDAP DSE lookup on: (\S+)", line)
        if m and m.group(1) not in found["servers"]:
            found["servers"].append(m.group(1))
    return found
