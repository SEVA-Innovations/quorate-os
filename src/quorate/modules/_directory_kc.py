"""Keycloak's LDAP user federation for the directory module (S8): web sign-in (Accounts, S2) uses the directory's
people and groups. Read only: FreeIPA (or AD) stays the place where people are made, so Kerberos keys, password
policy and lockout are the directory's; Keycloak checks passwords with an LDAP bind and reads group membership.

    rep = ldap_component("ipa", realm_id="quorate", url="ldaps://quorate.quorate.internal", ...)
    ensure_federation(kc, rep, group_mapper("ipa", ...))

FederationMemory adds Keycloak's /components and /user-storage endpoints to S2's MemoryKeycloak (dry runs, tests),
so S2's fake needs no change.
"""

from __future__ import annotations

import json
import re
import urllib.parse
import uuid
from typing import Any

PROVIDER_TYPE = "org.keycloak.storage.UserStorageProvider"
MAPPER_TYPE = "org.keycloak.storage.ldap.mappers.LDAPStorageMapper"
NAME = "quorate-directory"
MAPPER = "quorate-groups"


def _cfg(values: dict) -> dict:
    """Keycloak's component config: every value a list of strings."""
    return {k: [str(v).lower() if isinstance(v, bool) else str(v)] for k, v in values.items()}


def ldap_component(kind: str, *, realm_id: str, url: str, base: str, bind_dn: str, bind_password: str,
                   users_filter: str, users_dn: str | None = None) -> dict:
    """The LDAP user storage provider. kind "ipa" (389 Directory Server: vendor rhds) or "ad"."""
    ipa = kind == "ipa"
    config = {
        "enabled": True, "priority": 0, "vendor": "rhds" if ipa else "ad", "editMode": "READ_ONLY",
        "importEnabled": True, "syncRegistrations": False, "trustEmail": True,
        "usernameLDAPAttribute": "uid" if ipa else "sAMAccountName", "rdnLDAPAttribute": "uid" if ipa else "cn",
        "uuidLDAPAttribute": "ipaUniqueID" if ipa else "objectGUID",
        "userObjectClasses": "inetOrgPerson, organizationalPerson" if ipa else "person, organizationalPerson, user",
        "connectionUrl": url, "usersDn": users_dn or (f"cn=users,cn=accounts,{base}" if ipa else base),
        "authType": "simple", "bindDn": bind_dn, "bindCredential": bind_password, "startTls": False,
        "searchScope": 1 if ipa else 2, "customUserSearchFilter": users_filter, "useTruststoreSpi": "always",
        "connectionPooling": True, "connectionTimeout": 10000, "readTimeout": 20000, "pagination": True,
        "allowKerberosAuthentication": False, "useKerberosForPasswordAuthentication": False,
        "krbPrincipalAttribute": "krbPrincipalName" if ipa else "userPrincipalName",
        "batchSizeForSync": 1000, "fullSyncPeriod": 86400, "changedSyncPeriod": 900, "cachePolicy": "DEFAULT",
        "validatePasswordPolicy": False, "usePasswordModifyExtendedOp": False,
    }
    return {"name": NAME, "providerId": "ldap", "providerType": PROVIDER_TYPE, "parentId": realm_id,
            "config": _cfg(config)}


def group_mapper(kind: str, *, groups_dn: str, names: list[str]) -> dict:
    """Groups of blueprint 3.8 only (the directory may hold many more): read from LDAP, membership by member DN."""
    ipa = kind == "ipa"
    flt = "(|" + "".join(f"(cn={n})" for n in names) + ")" if names else ""
    config = {
        "groups.dn": groups_dn, "group.name.ldap.attribute": "cn",
        "group.object.classes": "groupOfNames" if ipa else "group", "preserve.group.inheritance": False,
        "ignore.missing.groups": True, "membership.ldap.attribute": "member", "membership.attribute.type": "DN",
        "membership.user.ldap.attribute": "uid" if ipa else "sAMAccountName", "groups.ldap.filter": flt,
        "mode": "READ_ONLY", "user.roles.retrieve.strategy": "LOAD_GROUPS_BY_MEMBER_ATTRIBUTE",
        "memberof.ldap.attribute": "memberOf", "drop.non.existing.groups.during.sync": False, "groups.path": "/",
    }
    return {"name": MAPPER, "providerId": "group-ldap-mapper", "providerType": MAPPER_TYPE, "config": _cfg(config)}


def find(kc: Any, name: str, ptype: str, parent: str | None = None) -> dict | None:
    rows = kc.call("GET", f"{kc.r}/components", query={"type": ptype, "name": name}) or []
    return next((c for c in rows if c.get("name") == name and (parent is None or c.get("parentId") == parent)), None)


def ensure_federation(kc: Any, rep: dict, mapper: dict) -> dict:
    """Make or update the provider and its group mapper, then sync people and groups. {"id", "mapper", "sync"}."""
    have = find(kc, rep["name"], PROVIDER_TYPE)
    if have is None:
        cid = kc.call("POST", f"{kc.r}/components", rep)
    else:
        cid = have["id"]
        kc.call("PUT", f"{kc.r}/components/{cid}", {**have, **rep, "id": cid})
    mrep = {**mapper, "parentId": cid}
    mhave = find(kc, mapper["name"], MAPPER_TYPE, cid)
    if mhave is None:
        mid = kc.call("POST", f"{kc.r}/components", mrep)
    else:
        mid = mhave["id"]
        kc.call("PUT", f"{kc.r}/components/{mid}", {**mhave, **mrep, "id": mid})
    sync = kc.call("POST", f"{kc.r}/user-storage/{cid}/sync", query={"action": "triggerFullSync"}) or {}
    kc.call("POST", f"{kc.r}/user-storage/{cid}/mappers/{mid}/sync", query={"direction": "fedToKeycloak"})
    return {"id": cid, "mapper": mid, "sync": sync if isinstance(sync, dict) else {}}


def remove_federation(kc: Any) -> bool:
    have = find(kc, NAME, PROVIDER_TYPE)
    if have is None:
        return False
    kc.call("DELETE", f"{kc.r}/components/{have['id']}")    # Keycloak removes its mappers and imported users too
    return True


# ============================================================================================ in memory
class FederationMemory:
    """S2's MemoryKeycloak with Keycloak's component and user-storage endpoints (kept in its state, so the dry-run
    file keeps them too). Everything else goes to the wrapped fake."""

    PATH = re.compile(r"^/admin/realms/([^/]+)/(components|user-storage)(/.*)?$")

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.calls: list[tuple[str, str, Any]] = []

    @property
    def state(self) -> dict:
        return self.inner.state

    def components(self, realm: str) -> dict:
        return self.inner.state.setdefault("components", {}).setdefault(realm, {})

    def __call__(self, method: str, url: str, headers: dict, body: bytes | None, timeout: float):
        parsed = urllib.parse.urlsplit(url)
        m = self.PATH.match(urllib.parse.unquote(parsed.path))
        if not m:
            return self.inner(method, url, headers, body, timeout)
        if not str(headers.get("Authorization", "")).startswith("Bearer "):
            return 401, {}, b""
        realm, head, rest = m.group(1), m.group(2), [p for p in (m.group(3) or "").split("/") if p]
        query = dict(urllib.parse.parse_qsl(parsed.query))
        data = json.loads(body) if body else None
        self.calls.append((method, f"{head}/{'/'.join(rest)}", data))
        comps = self.components(realm)
        status, out, location = 404, {"error": "not found"}, None
        if head == "components" and not rest:
            if method == "GET":
                rows = [dict(c) for c in comps.values()
                        if (not query.get("type") or c.get("providerType") == query["type"])
                        and (not query.get("name") or c.get("name") == query["name"])
                        and (not query.get("parent") or c.get("parentId") == query["parent"])]
                status, out = 200, [self._masked(c) for c in rows]
            elif method == "POST":
                if any(c.get("name") == data.get("name") and c.get("parentId") == data.get("parentId")
                       for c in comps.values()):
                    status, out = 409, {"errorMessage": "Component exists"}
                else:
                    cid = str(uuid.uuid4())
                    comps[cid] = {**data, "id": cid}
                    status, out, location = 201, None, cid
        elif head == "components" and len(rest) == 1 and rest[0] in comps:
            if method == "GET":
                status, out = 200, self._masked(comps[rest[0]])
            elif method == "PUT":
                cfg = dict(data.get("config") or {})
                if cfg.get("bindCredential") == ["**********"]:
                    cfg["bindCredential"] = comps[rest[0]]["config"].get("bindCredential")
                comps[rest[0]] = {**data, "config": cfg, "id": rest[0]}
                status, out = 204, None
            elif method == "DELETE":
                for cid in [c for c, v in comps.items() if v.get("parentId") == rest[0]] + [rest[0]]:
                    comps.pop(cid, None)
                status, out = 204, None
        elif head == "user-storage" and rest and rest[0] in comps and method == "POST":
            status, out = 200, ({"ignored": False, "added": 0, "updated": 0, "removed": 0, "failed": 0}
                                if rest[-1] == "sync" else None)
        if method != "GET":
            self.inner.save()
        headers_out = {"Location": f"{url.split('?')[0]}/{location}"} if location else {}
        return status, headers_out, (json.dumps(out).encode() if out is not None else b"")

    @staticmethod
    def _masked(c: dict) -> dict:
        c = json.loads(json.dumps(c))
        if "bindCredential" in (c.get("config") or {}):
            c["config"]["bindCredential"] = ["**********"]
        return c

    def save(self) -> None:
        self.inner.save()

    def realm(self, name: str) -> dict:
        return self.inner.realm(name)
