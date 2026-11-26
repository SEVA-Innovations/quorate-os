"""FreeIPA's JSON-RPC API for the directory module (S8): the calls Quorate needs, standard library only, and
MemoryIPA, the same API in memory for dry runs and tests.

    with Ticket(ctx, "quorate/quorate.corp.example@CORP.EXAMPLE", keytab=KEYTAB) as ccache:
        ipa = IPA(curl_transport(ctx, "ipa1.corp.example", ccache))
        ipa.add_user("alice", "Alice", "Liddell", "alice@corp.example", password=one_time_password())

The real transport is curl with Kerberos (--negotiate) against https://<server>/ipa/json; the request body (which
holds any password) goes to curl on stdin, never on its command line. The Kerberos ticket lives in a ccache file of
its own under /run/quorate/directory (0700) and is destroyed after each task. Nothing secret is logged.
"""

from __future__ import annotations

import copy
import json
import secrets as _secrets
import threading
import time
from typing import Any, Callable

from quorate.errors import SetupError

RUN_DIR = "/run/quorate/directory"
IPA_CA = "/etc/ipa/ca.crt"
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"}
NOT_FOUND = 4001
DUPLICATE = 4002
EMPTY_MOD = 4202          # "no modifications to be performed"
Transport = Callable[[dict], dict]


class IPAError(SetupError):
    def __init__(self, message: str, code: int = 0, name: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.name = name


class Unreachable(IPAError):
    pass


# ---------------------------------------------------------------------------------------------- Kerberos
class Ticket:
    """A Kerberos ticket for one task: kinit with a keytab, or with a password given on stdin; kdestroy after."""

    def __init__(self, ctx: Any, principal: str, *, keytab: str | None = None, password: str | None = None) -> None:
        if not keytab and not password:
            raise SetupError("Kerberos: a keytab or a password is needed (a bug in Quorate)")
        self.ctx, self.principal, self.keytab, self.password = ctx, principal, keytab, password
        self.ccache = ""

    def __enter__(self) -> str:
        ctx = self.ctx
        ctx.mkdir(RUN_DIR, 0o700)
        self.ccache = f"FILE:{ctx.path(RUN_DIR).as_posix()}/cc-{_secrets.token_hex(6)}"
        env = {**ENV, "KRB5CCNAME": self.ccache}
        if self.keytab:
            proc = ctx.run(["kinit", "-k", "-t", ctx.path(self.keytab).as_posix(), self.principal], check=False,
                           env=env, timeout=60)
        else:
            proc = ctx.run(["kinit", self.principal], input=f"{self.password}\n", check=False, env=env, timeout=60)
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-1:] or ["no answer"]
            raise IPAError(f"The directory did not accept the sign-in for {self.principal} ({tail[0]}).")
        return self.ccache

    def __exit__(self, *exc: Any) -> None:
        if self.ccache:
            self.ctx.run(["kdestroy", "-c", self.ccache], check=False, env={**ENV, "KRB5CCNAME": self.ccache},
                         timeout=30)


def curl_transport(ctx: Any, server: str, ccache: str, cacert: str = IPA_CA) -> Transport:
    """JSON-RPC over HTTPS with the ticket in `ccache` (curl --negotiate). FreeIPA checks the Referer header."""
    url = f"https://{server}/ipa/json"

    def send(body: dict) -> dict:
        proc = ctx.run(["curl", "-sS", "--noproxy", "*", "--negotiate", "-u", ":", "--cacert", cacert,
                        "--max-time", "120", "-H", f"Referer: https://{server}/ipa",
                        "-H", "Content-Type: application/json", "-H", "Accept: application/json",
                        "--data-binary", "@-", url],
                       input=json.dumps(body), check=False, timeout=150, env={**ENV, "KRB5CCNAME": ccache})
        if proc.returncode != 0:
            tail = (proc.stderr or "").strip().splitlines()[-1:] or [f"curl exit {proc.returncode}"]
            raise Unreachable(f"The directory server {server} does not answer ({tail[0]}).")
        try:
            return json.loads(proc.stdout or "{}")
        except ValueError:
            raise Unreachable(f"The directory server {server} gave an answer Quorate does not understand "
                              "(is it a FreeIPA server?).") from None
    return send


# --------------------------------------------------------------------------------------------------- client
def first(entry: dict, key: str, default: Any = "") -> Any:
    value = (entry or {}).get(key, default)
    if isinstance(value, list):
        return value[0] if value else default
    return value


class IPA:
    """The FreeIPA calls Quorate makes. Methods raise IPAError (with FreeIPA's error code) on a refused call."""

    def __init__(self, transport: Transport) -> None:
        self.transport = transport

    def call(self, method: str, *args: Any, **options: Any) -> dict:
        reply = self.transport({"method": method, "params": [list(args), options], "id": 0})
        error = reply.get("error")
        if error:
            raise IPAError(f"The directory refused {method.replace('_', ' ')}: {error.get('message', '')}".rstrip(": "),
                           int(error.get("code") or 0), str(error.get("name") or ""))
        return reply.get("result") or {}

    def quiet(self, method: str, *args: Any, ok: tuple = (DUPLICATE, EMPTY_MOD), **options: Any) -> dict:
        """A call whose "already so" answers are fine (an existing group, nothing to change)."""
        try:
            return self.call(method, *args, **options)
        except IPAError as exc:
            if exc.code in ok:
                return {}
            raise

    # ------------------------------------------------------------------------------------------ people
    def users(self, group: str | None = None) -> list[dict]:
        opts: dict = {"sizelimit": 0, "all": True}
        if group:
            opts["in_group"] = group
        return self.call("user_find", **opts).get("result") or []

    def user(self, uid: str) -> dict | None:
        try:
            return self.call("user_show", uid, all=True).get("result")
        except IPAError as exc:
            if exc.code == NOT_FOUND:
                return None
            raise

    def add_user(self, uid: str, first_name: str, last_name: str, email: str, password: str) -> dict:
        """A new person. The password an administrator sets is expired at once: FreeIPA asks for a new one at the
        first sign-in (NIST SP 800-171 3.5.9)."""
        opts = {"givenname": first_name or uid, "sn": last_name or uid,
                "cn": " ".join(p for p in (first_name, last_name) if p) or uid, "userpassword": password}
        if email:
            opts["mail"] = email
        return self.call("user_add", uid, **opts).get("result") or {}

    def set_password(self, uid: str, password: str) -> None:
        self.call("passwd", uid, password)

    def unlock(self, uid: str) -> None:
        self.quiet("user_unlock", uid)
        self.quiet("user_enable", uid, ok=(DUPLICATE, EMPTY_MOD, 4203))

    def delete_user(self, uid: str) -> None:
        self.call("user_del", uid)

    def groups(self) -> list[dict]:
        return self.call("group_find", sizelimit=0, all=True).get("result") or []

    def ensure_group(self, name: str, description: str = "") -> None:
        self.quiet("group_add", name, description=description or name)

    def add_member(self, group: str, *, users: list[str] = (), services: list[str] = ()) -> None:
        opts: dict = {}
        if users:
            opts["user"] = list(users)
        if services:
            opts["service"] = list(services)
        self.call("group_add_member", group, **opts)

    def remove_member(self, group: str, users: list[str]) -> None:
        self.call("group_remove_member", group, user=list(users))

    # ------------------------------------------------------------------------------------------ the domain
    def servers(self) -> list[str]:
        return sorted(first(s, "cn") for s in self.call("server_find", sizelimit=0).get("result") or [])

    def pwpolicy(self) -> dict:
        return self.call("pwpolicy_show", all=True).get("result") or {}

    def set_pwpolicy(self, **values: Any) -> None:
        self.quiet("pwpolicy_mod", **values)

    def ensure_certmaprule(self, name: str, matchrule: str, maprule: str, priority: int = 10) -> None:
        try:
            self.call("certmaprule_add", name, ipacertmapmatchrule=matchrule, ipacertmapmaprule=maprule,
                      ipacertmappriority=priority, description="Smart cards (Quorate)")
        except IPAError as exc:
            if exc.code != DUPLICATE:
                raise
            self.quiet("certmaprule_mod", name, ipacertmapmatchrule=matchrule, ipacertmapmaprule=maprule)

    def add_certmapdata(self, uid: str, issuer: str, subject: str) -> None:
        self.quiet("user_add_certmapdata", uid, issuer=issuer, subject=subject)

    def ensure_sudo_for(self, rule: str, group: str) -> None:
        self.quiet("sudorule_add", rule, cmdcategory="all", hostcategory="all", ipasudorunasusercategory="all",
                   ipasudorunasgroupcategory="all", description=f"Members of {group} may use sudo (Quorate)")
        self.quiet("sudorule_add_user", rule, group=[group])

    def ensure_hbac(self, rule: str, groups: list[str]) -> None:
        self.quiet("hbacrule_add", rule, servicecategory="all", hostcategory="all",
                   description="Who may sign in to the directory's computers (Quorate)")
        self.quiet("hbacrule_add_user", rule, group=list(groups))

    def hbac_disable(self, rule: str) -> None:
        self.quiet("hbacrule_disable", rule, ok=(DUPLICATE, EMPTY_MOD, NOT_FOUND, 4203))

    def ensure_manager(self, role: str, service: str, privileges: list[str]) -> None:
        """Quorate's own service principal may add and change people (a role, never the admin password)."""
        self.quiet("service_add", service, force=True)
        self.quiet("role_add", role, description="Quorate adds and changes people here (Control Center)")
        self.quiet("role_add_privilege", role, privilege=list(privileges))
        self.quiet("role_add_member", role, service=[service])


# ============================================================================================ in memory
class MemoryIPA:
    """The part of FreeIPA's API that IPA (above) uses, in memory: a transport for dry runs and tests. With `path`
    the state is kept in that JSON file between commands (quorate-setup --dry-run)."""

    def __init__(self, path: Any = None, *, realm: str = "QUORATE.INTERNAL", server: str = "") -> None:
        self.path = path
        self.lock = threading.Lock()
        self.calls: list[tuple[str, list, dict]] = []
        self.fail: dict[str, tuple[int, str]] = {}      # "user_add": (4002, "already exists") (tests)
        self.down = False
        self.state: dict = {"realm": realm, "servers": [server] if server else [], "users": {},
                            "groups": {"admins": {"members": ["admin"], "services": []},
                                       "ipausers": {"members": ["admin"], "services": []}},
                            "pwpolicy": {"krbminpwdlife": ["1"], "krbmaxpwdlife": ["90"], "krbpwdminlength": ["8"],
                                         "krbpwdmindiffchars": ["0"], "krbpwdhistorylength": ["0"],
                                         "krbpwdmaxfailure": ["6"], "krbpwdfailurecountinterval": ["60"],
                                         "krbpwdlockoutduration": ["600"]},
                            "certmaprules": {}, "sudorules": {}, "hbacrules": {"allow_all": {"enabled": True,
                                                                                                "groups": []}},
                            "roles": {}, "services": [], "trustconfig": False}
        self.state["users"]["admin"] = {"uid": ["admin"], "givenname": ["Administrator"], "sn": ["Administrator"],
                                        "cn": ["Administrator"], "mail": [], "nsaccountlock": False,
                                        "uidnumber": ["1234000000"], "_password": None, "_expired": False}
        if path is not None:
            try:
                with open(path) as fh:
                    self.state = json.load(fh)
            except (OSError, ValueError):
                pass

    def save(self) -> None:
        if self.path is None:
            return
        import os
        tmp = f"{self.path}.new"
        with open(tmp, "w") as fh:
            json.dump(self.state, fh, indent=1, sort_keys=True)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    # the same in front of FakeRunner: ctx.runner.on("curl", reply=memory.curl_reply)
    def curl_reply(self, cmd: list, stdin: str | None):
        if self.down:
            return 7, "", "curl: (7) Failed to connect"
        return 0, json.dumps(self(json.loads(stdin or "{}"))), ""

    def __call__(self, body: dict) -> dict:
        if self.down:
            raise Unreachable("The directory server does not answer (test).")
        with self.lock:
            method = str(body.get("method", "")).split("/")[0]
            params = body.get("params") or [[], {}]
            args = list(params[0]) if params else []
            opts = dict(params[1]) if len(params) > 1 else {}
            self.calls.append((method, list(args), dict(opts)))
            if method in self.fail:
                code, message = self.fail[method]
                return {"result": None, "error": {"code": code, "message": message, "name": "Test"}, "id": 0}
            try:
                result = getattr(self, "m_" + method)(*args, **opts)
            except _Err as exc:
                return {"result": None, "error": {"code": exc.code, "message": exc.message, "name": exc.name},
                        "id": 0}
            except AttributeError:
                return {"result": None, "error": {"code": 900, "message": f"unknown command '{method}'",
                                                  "name": "CommandError"}, "id": 0}
            if not method.endswith(("_find", "_show")):
                self.save()
            return {"result": result, "error": None, "id": 0, "version": "4.13.4"}

    # ------------------------------------------------------------------------------------------ helpers
    def _user(self, uid: str) -> dict:
        if uid not in self.state["users"]:
            raise _Err(NOT_FOUND, f"{uid}: user not found", "NotFound")
        return self.state["users"][uid]

    def _rep(self, uid: str) -> dict:
        raw = self.state["users"][uid]
        u = {k: v for k, v in raw.items() if not k.startswith("_")}
        if raw.get("_expired"):            # an administrator set it: FreeIPA expires it at once
            u["krbpasswordexpiration"] = [{"__datetime__": raw.get("_set_at") or "20261126000000Z"}]
        u["memberof_group"] = sorted(g for g, d in self.state["groups"].items() if uid in d["members"])
        return copy.deepcopy(u)

    def password_of(self, uid: str) -> tuple[str | None, bool]:
        u = self.state["users"].get(uid) or {}
        return u.get("_password"), bool(u.get("_expired"))

    # ------------------------------------------------------------------------------------------ the API
    def m_ping(self, **_: Any) -> dict:
        return {"summary": "IPA server version 4.13.4. API version 2.257"}

    def m_user_find(self, *args: Any, in_group: str | None = None, **_: Any) -> dict:
        uids = sorted(self.state["users"])
        if in_group:
            uids = [u for u in uids if u in self.state["groups"].get(in_group, {}).get("members", [])]
        rows = [self._rep(u) for u in uids]
        return {"result": rows, "count": len(rows), "truncated": False}

    def m_user_show(self, uid: str, **_: Any) -> dict:
        self._user(uid)
        return {"result": self._rep(uid), "value": uid}

    def m_user_add(self, uid: str, **o: Any) -> dict:
        if uid in self.state["users"]:
            raise _Err(DUPLICATE, f'user with name "{uid}" already exists', "DuplicateEntry")
        number = 1234000001 + len(self.state["users"])
        self.state["users"][uid] = {"uid": [uid], "givenname": [o.get("givenname", uid)], "sn": [o.get("sn", uid)],
                                    "cn": [o.get("cn", uid)], "mail": [o["mail"]] if o.get("mail") else [],
                                    "nsaccountlock": False, "uidnumber": [str(number)],
                                    "_password": o.get("userpassword"), "_expired": bool(o.get("userpassword")),
                                    "_set_at": time.strftime("%Y%m%d%H%M%SZ", time.gmtime())}
        self.state["groups"]["ipausers"]["members"].append(uid)
        return {"result": self._rep(uid), "value": uid, "summary": f'Added user "{uid}"'}

    def m_passwd(self, uid: str, password: str, *_: Any, **__: Any) -> dict:
        u = self._user(uid)
        u["_password"], u["_expired"] = password, True
        u["_set_at"] = time.strftime("%Y%m%d%H%M%SZ", time.gmtime())
        return {"result": True, "value": uid}

    def m_user_unlock(self, uid: str, **_: Any) -> dict:
        self._user(uid)
        return {"result": True, "value": uid}

    def m_user_enable(self, uid: str, **_: Any) -> dict:
        u = self._user(uid)
        if not u.get("nsaccountlock"):
            raise _Err(4203, "This entry is already enabled", "AlreadyActive")
        u["nsaccountlock"] = False
        return {"result": True, "value": uid}

    def m_user_del(self, uid: str, **_: Any) -> dict:
        self._user(uid)
        del self.state["users"][uid]
        for g in self.state["groups"].values():
            if uid in g["members"]:
                g["members"].remove(uid)
        return {"result": {"failed": []}, "value": [uid]}

    def m_user_add_certmapdata(self, uid: str, **o: Any) -> dict:
        u = self._user(uid)
        u.setdefault("ipacertmapdata", []).append(f"X509:<I>{o.get('issuer')}<S>{o.get('subject')}")
        return {"result": self._rep(uid), "value": uid}

    def m_group_find(self, *args: Any, **_: Any) -> dict:
        rows = [{"cn": [g], "member_user": sorted(d["members"])} for g, d in sorted(self.state["groups"].items())]
        return {"result": rows, "count": len(rows), "truncated": False}

    def m_group_add(self, name: str, **o: Any) -> dict:
        if name in self.state["groups"]:
            raise _Err(DUPLICATE, f'group with name "{name}" already exists', "DuplicateEntry")
        self.state["groups"][name] = {"members": [], "services": [], "description": o.get("description", "")}
        return {"result": {"cn": [name]}, "value": name}

    def m_group_add_member(self, name: str, user: list | None = None, service: list | None = None, **_: Any) -> dict:
        g = self.state["groups"].get(name)
        if g is None:
            raise _Err(NOT_FOUND, f"{name}: group not found", "NotFound")
        failed = []
        for uid in user or []:
            if uid not in self.state["users"]:
                failed.append([uid, "no such entry"])
            elif uid not in g["members"]:
                g["members"].append(uid)
        for svc in service or []:
            if svc not in g["services"]:
                g["services"].append(svc)
        return {"result": {"cn": [name]}, "failed": {"member": {"user": failed, "group": []}},
                "completed": len(user or []) - len(failed)}

    def m_group_remove_member(self, name: str, user: list | None = None, **_: Any) -> dict:
        g = self.state["groups"].get(name)
        if g is None:
            raise _Err(NOT_FOUND, f"{name}: group not found", "NotFound")
        for uid in user or []:
            if uid in g["members"]:
                g["members"].remove(uid)
        return {"result": {"cn": [name]}, "failed": {"member": {"user": [], "group": []}}, "completed": 1}

    def m_server_find(self, **_: Any) -> dict:
        return {"result": [{"cn": [s]} for s in self.state["servers"]], "count": len(self.state["servers"])}

    def m_pwpolicy_show(self, *args: Any, **_: Any) -> dict:
        return {"result": copy.deepcopy(self.state["pwpolicy"])}

    def m_pwpolicy_mod(self, *args: Any, **o: Any) -> dict:
        new = {k: [str(v)] for k, v in o.items() if k.startswith("krb")}
        if all(self.state["pwpolicy"].get(k) == v for k, v in new.items()):
            raise _Err(EMPTY_MOD, "no modifications to be performed", "EmptyModlist")
        self.state["pwpolicy"].update(new)
        return {"result": copy.deepcopy(self.state["pwpolicy"])}

    def m_certmaprule_add(self, name: str, **o: Any) -> dict:
        if name in self.state["certmaprules"]:
            raise _Err(DUPLICATE, f'Certificate Identity Mapping Rule with name "{name}" already exists',
                       "DuplicateEntry")
        self.state["certmaprules"][name] = dict(o)
        return {"result": {"cn": [name]}, "value": name}

    def m_certmaprule_mod(self, name: str, **o: Any) -> dict:
        self.state["certmaprules"].setdefault(name, {}).update(o)
        return {"result": {"cn": [name]}, "value": name}

    def m_sudorule_add(self, name: str, **o: Any) -> dict:
        if name in self.state["sudorules"]:
            raise _Err(DUPLICATE, f'sudo rule with name "{name}" already exists', "DuplicateEntry")
        self.state["sudorules"][name] = {**o, "groups": []}
        return {"result": {"cn": [name]}, "value": name}

    def m_sudorule_add_user(self, name: str, group: list | None = None, **_: Any) -> dict:
        rule = self.state["sudorules"][name]
        rule["groups"] = sorted(set(rule["groups"]) | set(group or []))
        return {"result": {"cn": [name]}, "completed": 1}

    def m_hbacrule_add(self, name: str, **o: Any) -> dict:
        if name in self.state["hbacrules"]:
            raise _Err(DUPLICATE, f'HBAC rule with name "{name}" already exists', "DuplicateEntry")
        self.state["hbacrules"][name] = {**o, "enabled": True, "groups": []}
        return {"result": {"cn": [name]}, "value": name}

    def m_hbacrule_add_user(self, name: str, group: list | None = None, **_: Any) -> dict:
        rule = self.state["hbacrules"][name]
        rule["groups"] = sorted(set(rule["groups"]) | set(group or []))
        return {"result": {"cn": [name]}, "completed": 1}

    def m_hbacrule_disable(self, name: str, **_: Any) -> dict:
        rule = self.state["hbacrules"].get(name)
        if rule is None:
            raise _Err(NOT_FOUND, f"{name}: HBAC rule not found", "NotFound")
        if not rule["enabled"]:
            raise _Err(4203, "This entry is already disabled", "AlreadyInactive")
        rule["enabled"] = False
        return {"result": True, "value": name}

    def m_service_add(self, name: str, **_: Any) -> dict:
        if name in self.state["services"]:
            raise _Err(DUPLICATE, f'service with name "{name}" already exists', "DuplicateEntry")
        self.state["services"].append(name)
        return {"result": {"krbprincipalname": [name]}, "value": name}

    def m_role_add(self, name: str, **o: Any) -> dict:
        if name in self.state["roles"]:
            raise _Err(DUPLICATE, f'role with name "{name}" already exists', "DuplicateEntry")
        self.state["roles"][name] = {"privileges": [], "services": []}
        return {"result": {"cn": [name]}, "value": name}

    def m_role_add_privilege(self, name: str, privilege: list | None = None, **_: Any) -> dict:
        role = self.state["roles"][name]
        role["privileges"] = sorted(set(role["privileges"]) | set(privilege or []))
        return {"result": {"cn": [name]}, "completed": 1}

    def m_role_add_member(self, name: str, service: list | None = None, **_: Any) -> dict:
        role = self.state["roles"][name]
        role["services"] = sorted(set(role["services"]) | set(service or []))
        return {"result": {"cn": [name]}, "completed": 1}

    def m_trustconfig_show(self, **_: Any) -> dict:
        if not self.state.get("trustconfig"):
            raise _Err(NOT_FOUND, "trust configuration not found", "NotFound")
        return {"result": {"ipantflatname": [self.state["realm"].split(".")[0]]}}


class _Err(Exception):
    def __init__(self, code: int, message: str, name: str) -> None:
        super().__init__(message)
        self.code, self.message, self.name = code, message, name


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")
