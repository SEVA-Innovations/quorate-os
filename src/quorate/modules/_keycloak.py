"""Keycloak's admin REST API: the calls Quorate's identity, vault and logins modules need (standard library only),
and MemoryKeycloak, the same API in memory for dry runs and tests (docs/decisions/identity.md).

    kc = Keycloak("http://127.0.0.1:8950", "quorate-setup", secret)          # a master-realm service client
    kc.ensure_realm(settings); kc.ensure_groups(["quorate-admins", ...]); kc.ensure_client({...})
    uid = kc.create_user({...}); kc.reset_password(uid, "...", temporary=True)

A transport is any callable (method, url, headers, body, timeout) -> (status, headers, body); the default one is
urllib without proxies (Keycloak is on this machine's loopback address). Nothing secret is ever logged.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Callable

from quorate.errors import SetupError

REALM = "quorate"
Transport = Callable[[str, str, dict, "bytes | None", float], "tuple[int, dict, bytes]"]


class KeycloakError(SetupError):
    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


class Unreachable(KeycloakError):
    pass


def urllib_transport(method: str, url: str, headers: dict, body: bytes | None, timeout: float):
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read() or b""
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise Unreachable(f"single sign-on (Keycloak) does not answer at {url.split('/admin')[0].split('/realms')[0]}: "
                          f"{getattr(exc, 'reason', exc)}") from None


def _id_from(headers: dict) -> str | None:
    loc = next((v for k, v in headers.items() if k.lower() == "location"), "") or ""
    return loc.rstrip("/").rsplit("/", 1)[-1] or None


class Keycloak:
    """A small client for Keycloak's admin API, signed in as a service client of the master realm."""

    def __init__(self, base: str, client_id: str, secret: str, *, transport: Transport | None = None,
                 realm: str = REALM, timeout: float = 20) -> None:
        self.base = base.rstrip("/")
        self.client_id = client_id
        self._secret = secret
        self.transport = transport or urllib_transport
        self.realm = realm
        self.timeout = timeout
        self._token: str | None = None
        self._expires = 0.0

    # ------------------------------------------------------------------------------------------ plumbing
    def _send(self, method: str, url: str, headers: dict, body: bytes | None):
        return self.transport(method, url, headers, body, self.timeout)

    def token(self, force: bool = False) -> str:
        if self._token and not force and time.time() < self._expires:
            return self._token
        form = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": self.client_id,
                                       "client_secret": self._secret}).encode()
        status, _, body = self._send("POST", f"{self.base}/realms/master/protocol/openid-connect/token",
                                     {"Content-Type": "application/x-www-form-urlencoded"}, form)
        if status != 200:
            raise KeycloakError("Quorate could not sign in to single sign-on (Keycloak) with its own service "
                                f"account (HTTP {status}).", status)
        data = json.loads(body or b"{}")
        self._token = data["access_token"]
        self._expires = time.time() + max(10, int(data.get("expires_in", 60)) - 15)
        return self._token

    def call(self, method: str, path: str, body: Any = None, *, query: dict | None = None,
             ok: tuple = (200, 201, 204), missing_ok: bool = False) -> Any:
        """An admin API call: path under /admin/realms (e.g. "/quorate/users"). JSON in and out; a 201 gives the
        new object's id; a 404 with missing_ok gives None."""
        url = f"{self.base}/admin/realms{path}"
        if query:
            url += "?" + urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})
        data = None if body is None else json.dumps(body).encode()
        for attempt in (0, 1):
            headers = {"Authorization": f"Bearer {self.token(force=attempt == 1)}", "Accept": "application/json"}
            if data is not None:
                headers["Content-Type"] = "application/json"
            status, rheaders, rbody = self._send(method, url, headers, data)
            if status != 401:
                break
        if status == 404 and missing_ok:
            return None
        if status not in ok:
            detail = ""
            try:
                parsed = json.loads(rbody or b"{}")
                detail = parsed.get("errorMessage") or parsed.get("error_description") or parsed.get("error") or ""
            except (ValueError, AttributeError):
                detail = (rbody or b"").decode(errors="replace")[:160]
            raise KeycloakError(f"single sign-on refused {method} {path.split('?')[0]} (HTTP {status}"
                                f"{': ' + str(detail) if detail else ''})", status)
        if status == 201:
            return _id_from(rheaders) or True
        if not rbody:
            return None
        try:
            return json.loads(rbody)
        except ValueError:
            return rbody.decode(errors="replace")

    def ready(self) -> bool:
        try:
            status, _, _ = self._send("GET", f"{self.base}/realms/master/.well-known/openid-configuration", {}, None)
        except Unreachable:
            return False
        return status == 200

    @property
    def r(self) -> str:
        return f"/{self.realm}"

    # ------------------------------------------------------------------------------------------ realm
    def get_realm(self) -> dict | None:
        return self.call("GET", self.r, missing_ok=True)

    def ensure_realm(self, settings: dict) -> bool:
        """Make the realm, or bring the keys Quorate manages to these values. True when it was made."""
        current = self.get_realm()
        if current is None:
            self.call("POST", "", {"realm": self.realm, "enabled": True, **settings})
            return True
        if any(current.get(k) != v for k, v in settings.items()):
            self.call("PUT", self.r, {**{k: current.get(k) for k in ("id", "realm")}, **settings})
        return False

    def user_profile(self) -> dict:
        return self.call("GET", f"{self.r}/users/profile") or {}

    def relax_user_profile(self) -> bool:
        """Email, first and last name optional (children have no email; the setup makes one) and Quorate's own
        attributes (quorate_kind ...) kept by admins only. True when it changed."""
        profile = self.user_profile()
        changed = False
        for attr in profile.get("attributes", []):
            if attr.get("name") in ("email", "firstName", "lastName") and "required" in attr:
                del attr["required"]
                changed = True
        if profile.get("unmanagedAttributePolicy") != "ADMIN_EDIT":
            profile["unmanagedAttributePolicy"] = "ADMIN_EDIT"
            changed = True
        if changed:
            self.call("PUT", f"{self.r}/users/profile", profile)
        return changed

    # ------------------------------------------------------------------------------------------ groups
    def groups(self) -> dict[str, str]:
        """{name: id} of the realm's top-level groups."""
        rows = self.call("GET", f"{self.r}/groups", query={"max": 1000, "briefRepresentation": "true"}) or []
        return {g["name"]: g["id"] for g in rows}

    def ensure_groups(self, names: list[str]) -> dict[str, str]:
        have = self.groups()
        for name in names:
            if name not in have:
                have[name] = self.call("POST", f"{self.r}/groups", {"name": name})
        return have

    def ensure_groups_scope(self) -> str:
        """A client scope "groups" that puts the person's group names in the tokens (claim "groups"), given to
        every client by default."""
        scopes = self.call("GET", f"{self.r}/client-scopes") or []
        found = next((s for s in scopes if s.get("name") == "groups"), None)
        if found:
            scope_id = found["id"]
        else:
            scope_id = self.call("POST", f"{self.r}/client-scopes", {
                "name": "groups", "protocol": "openid-connect", "description": "Group names (Quorate)",
                "attributes": {"include.in.token.scope": "true", "display.on.consent.screen": "false"},
                "protocolMappers": [{
                    "name": "groups", "protocol": "openid-connect", "protocolMapper": "oidc-group-membership-mapper",
                    "config": {"full.path": "false", "id.token.claim": "true", "access.token.claim": "true",
                               "userinfo.token.claim": "true", "introspection.token.claim": "true",
                               "claim.name": "groups"}}]})
        defaults = self.call("GET", f"{self.r}/default-default-client-scopes") or []
        if not any(s.get("id") == scope_id for s in defaults):
            self.call("PUT", f"{self.r}/default-default-client-scopes/{scope_id}")
        return scope_id

    def grant_realm_admin(self, group_id: str) -> None:
        """Members of the group may manage this realm in Keycloak's own admin console."""
        mgmt = self.call("GET", f"{self.r}/clients", query={"clientId": "realm-management"}) or []
        if not mgmt:
            return
        cid = mgmt[0]["id"]
        have = self.call("GET", f"{self.r}/groups/{group_id}/role-mappings/clients/{cid}") or []
        if any(r.get("name") == "realm-admin" for r in have):
            return
        role = self.call("GET", f"{self.r}/clients/{cid}/roles/realm-admin")
        self.call("POST", f"{self.r}/groups/{group_id}/role-mappings/clients/{cid}", [role])

    # ------------------------------------------------------------------------------------------ clients
    def find_client(self, client_id: str, realm: str | None = None) -> dict | None:
        rows = self.call("GET", f"/{realm or self.realm}/clients", query={"clientId": client_id}) or []
        return next((c for c in rows if c.get("clientId") == client_id), None)

    def clients(self) -> list[dict]:
        return self.call("GET", f"{self.r}/clients", query={"max": 1000}) or []

    def ensure_client(self, rep: dict, realm: str | None = None) -> str:
        """Create or update a client (by clientId); its internal id."""
        realm = realm or self.realm
        found = self.find_client(rep["clientId"], realm)
        if found is None:
            return self.call("POST", f"/{realm}/clients", rep)
        merged = {**found, **rep, "attributes": {**(found.get("attributes") or {}), **(rep.get("attributes") or {})}}
        if merged != found:
            self.call("PUT", f"/{realm}/clients/{found['id']}", merged)
        return found["id"]

    def delete_client(self, client_id: str, realm: str | None = None) -> bool:
        found = self.find_client(client_id, realm)
        if found is None:
            return False
        self.call("DELETE", f"/{realm or self.realm}/clients/{found['id']}")
        return True

    def service_account_user(self, client_uuid: str, realm: str | None = None) -> dict:
        return self.call("GET", f"/{realm or self.realm}/clients/{client_uuid}/service-account-user")

    def ensure_master_admin_client(self, client_id: str, secret: str) -> str:
        """A permanent service client in the master realm with the realm role "admin" (Quorate's own access)."""
        cid = self.ensure_client({"clientId": client_id, "name": "Quorate Setup", "enabled": True,
                                  "publicClient": False, "secret": secret, "serviceAccountsEnabled": True,
                                  "standardFlowEnabled": False, "directAccessGrantsEnabled": False,
                                  "implicitFlowEnabled": False, "protocol": "openid-connect",
                                  "attributes": {"quorate.managed": "true"}}, realm="master")
        user = self.service_account_user(cid, realm="master")
        mapped = self.call("GET", f"/master/users/{user['id']}/role-mappings/realm") or []
        if not any(r.get("name") == "admin" for r in mapped):
            role = self.call("GET", "/master/roles/admin")
            self.call("POST", f"/master/users/{user['id']}/role-mappings/realm", [role])
        return cid

    # ------------------------------------------------------------------------------------------ users
    def users(self, q: str | None = None) -> list[dict]:
        return self.call("GET", f"{self.r}/users", query={"max": 2000, "briefRepresentation": "false", "q": q}) or []

    def find_user(self, username: str) -> dict | None:
        rows = self.call("GET", f"{self.r}/users", query={"username": username, "exact": "true",
                                                           "briefRepresentation": "false"}) or []
        return next((u for u in rows if u.get("username") == username.lower()), None)

    def create_user(self, rep: dict) -> str:
        return self.call("POST", f"{self.r}/users", rep)

    def update_user(self, user_id: str, rep: dict) -> None:
        self.call("PUT", f"{self.r}/users/{user_id}", rep)

    def delete_user(self, user_id: str) -> None:
        self.call("DELETE", f"{self.r}/users/{user_id}")

    def reset_password(self, user_id: str, password: str, temporary: bool = True) -> None:
        self.call("PUT", f"{self.r}/users/{user_id}/reset-password",
                  {"type": "password", "value": password, "temporary": bool(temporary)})

    def user_groups(self, user_id: str) -> dict[str, str]:
        rows = self.call("GET", f"{self.r}/users/{user_id}/groups", query={"max": 1000}) or []
        return {g["name"]: g["id"] for g in rows}

    def join(self, user_id: str, group_id: str) -> None:
        self.call("PUT", f"{self.r}/users/{user_id}/groups/{group_id}")

    def leave(self, user_id: str, group_id: str) -> None:
        self.call("DELETE", f"{self.r}/users/{user_id}/groups/{group_id}")

    def group_members(self, group_id: str) -> list[dict]:
        return self.call("GET", f"{self.r}/groups/{group_id}/members", query={"max": 2000}) or []

    def logout(self, user_id: str) -> None:
        self.call("POST", f"{self.r}/users/{user_id}/logout")

    def unlock(self, user_id: str) -> None:
        self.call("DELETE", f"{self.r}/attack-detection/brute-force/users/{user_id}", ok=(200, 204, 404))

    def execute_actions_email(self, user_id: str, actions: list[str], lifespan: int = 259200) -> None:
        self.call("PUT", f"{self.r}/users/{user_id}/execute-actions-email", actions,
                  query={"lifespan": lifespan})

    def credentials(self, user_id: str) -> list[dict]:
        return self.call("GET", f"{self.r}/users/{user_id}/credentials") or []

    # ------------------------------------------------------------------------------------------ smart cards
    def ensure_x509_flow(self, config: dict, alias: str = "quorate-browser") -> None:
        """A browser flow where a smart card certificate (X.509) signs the person in, the password form as the
        alternative; made the realm's browser flow."""
        flows = self.call("GET", f"{self.r}/authentication/flows") or []
        if not any(f.get("alias") == alias for f in flows):
            self.call("POST", f"{self.r}/authentication/flows/browser/copy", {"newName": alias})
        execs = self.call("GET", f"{self.r}/authentication/flows/{urllib.parse.quote(alias)}/executions") or []
        x509 = next((e for e in execs if e.get("providerId") == "auth-x509-client-username-form"), None)
        if x509 is None:
            # top level, an alternative to the "forms" sub-flow: added last, then raised once so the card is
            # tried after the session cookie and before the password form (checked on Keycloak 26.8)
            self.call("POST", f"{self.r}/authentication/flows/{urllib.parse.quote(alias)}/executions/execution",
                      {"provider": "auth-x509-client-username-form"})
            execs = self.call("GET", f"{self.r}/authentication/flows/{urllib.parse.quote(alias)}/executions") or []
            x509 = next(e for e in execs if e.get("providerId") == "auth-x509-client-username-form")
            self.call("POST", f"{self.r}/authentication/executions/{x509['id']}/raise-priority", ok=(200, 204))
        if x509.get("requirement") != "ALTERNATIVE":
            self.call("PUT", f"{self.r}/authentication/flows/{urllib.parse.quote(alias)}/executions",
                      {**x509, "requirement": "ALTERNATIVE"})
        if not x509.get("authenticationConfig"):
            self.call("POST", f"{self.r}/authentication/executions/{x509['id']}/config",
                      {"alias": "quorate-smartcard", "config": config})
        else:
            current = self.call("GET", f"{self.r}/authentication/config/{x509['authenticationConfig']}") or {}
            if current.get("config") != config:
                self.call("PUT", f"{self.r}/authentication/config/{x509['authenticationConfig']}",
                          {**current, "config": config})
        realm = self.get_realm() or {}
        if realm.get("browserFlow") != alias:
            self.call("PUT", self.r, {"realm": self.realm, "browserFlow": alias})

    def reset_browser_flow(self) -> None:
        realm = self.get_realm() or {}
        if realm.get("browserFlow") not in (None, "browser"):
            self.call("PUT", self.r, {"realm": self.realm, "browserFlow": "browser"})


# ============================================================================================ in memory
class MemoryKeycloak:
    """The part of Keycloak's API that Keycloak (above) uses, in memory: a transport for dry runs and tests.
    With `path`, the state is kept in that JSON file between commands (quorate-setup --dry-run)."""

    def __init__(self, path: Any = None, secrets: dict | None = None) -> None:
        self.path = path
        self.lock = threading.Lock()
        self.calls: list[tuple[str, str]] = []
        self.fail: dict[str, int] = {}          # "POST /quorate/users": 409 (tests)
        self.down = False                       # raise Unreachable (tests)
        self.state = {"realms": {"master": self._realm("master")}, "service": dict(secrets or {})}
        if path is not None:
            try:
                with open(path) as fh:
                    self.state = json.load(fh)
            except (OSError, ValueError):
                pass

    # ------------------------------------------------------------------------------------------ state
    @staticmethod
    def _realm(name: str, **extra: Any) -> dict:
        clients = [{"id": str(uuid.uuid4()), "clientId": "realm-management", "roles": ["realm-admin"]},
                   {"id": str(uuid.uuid4()), "clientId": "account-console"}]
        return {"rep": {"id": name, "realm": name, "enabled": True, "browserFlow": "browser", **extra},
                "groups": {}, "users": {}, "clients": {c["id"]: c for c in clients}, "scopes": {},
                "default_scopes": [], "profile": {"attributes": [
                    {"name": "username"}, {"name": "email", "required": {"roles": ["user"]}},
                    {"name": "firstName", "required": {"roles": ["user"]}},
                    {"name": "lastName", "required": {"roles": ["user"]}}]},
                "flows": {"browser": [{"id": "e-cookie", "providerId": "auth-cookie", "level": 0},
                                      {"id": "e-forms", "displayName": "browser forms", "level": 0,
                                       "authenticationFlow": True},
                                      {"id": "e-pw", "providerId": "auth-username-password-form", "level": 1}]},
                "configs": {}, "role_maps": {}, "user_roles": {}}

    def save(self) -> None:
        if self.path is None:
            return
        import os
        tmp = f"{self.path}.new"
        with open(tmp, "w") as fh:
            json.dump(self.state, fh, indent=1, sort_keys=True)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def realm(self, name: str) -> dict:
        return self.state["realms"][name]

    def add_service_client(self, client_id: str, secret: str) -> None:
        """What KC_BOOTSTRAP_ADMIN_CLIENT_* does on the very first start (an empty database): a master-realm
        service client. Later starts do nothing."""
        if self.state.get("bootstrapped"):
            return
        self.state["bootstrapped"] = True
        clients = self.realm("master")["clients"]
        if not any(c["clientId"] == client_id for c in clients.values()):
            cid = str(uuid.uuid4())
            clients[cid] = {"id": cid, "clientId": client_id, "secret": secret, "serviceAccountsEnabled": True}
        self.save()

    def _service_ok(self, client_id: str, secret: str) -> bool:
        if self.state.get("service", {}).get(client_id) == secret:
            return True
        return any(c["clientId"] == client_id and c.get("secret") == secret and c.get("serviceAccountsEnabled")
                   for c in self.realm("master")["clients"].values())

    def _service_known(self, client_id: str) -> bool:
        return client_id in self.state.get("service", {}) or any(
            c["clientId"] == client_id and c.get("serviceAccountsEnabled") for c in self.realm("master")["clients"].values())

    # ------------------------------------------------------------------------------------------ transport
    def __call__(self, method: str, url: str, headers: dict, body: bytes | None, timeout: float):
        if self.down:
            raise Unreachable("single sign-on (Keycloak) does not answer (test)")
        with self.lock:
            parsed = urllib.parse.urlsplit(url)
            query = dict(urllib.parse.parse_qsl(parsed.query))
            path = urllib.parse.unquote(parsed.path)
            data = None
            if body:
                try:
                    data = json.loads(body)
                except ValueError:
                    data = dict(urllib.parse.parse_qsl(body.decode()))
            key = f"{method} {path.replace('/admin/realms', '')}"
            self.calls.append((method, path))
            for pattern, code in self.fail.items():
                if re.fullmatch(pattern, key):
                    return code, {}, json.dumps({"errorMessage": "forced by the test"}).encode()
            if path.endswith("/.well-known/openid-configuration"):
                return 200, {}, b"{}"
            if path == "/realms/master/protocol/openid-connect/token":
                if not self._service_ok(data.get("client_id"), data.get("client_secret")):
                    return 401, {}, b'{"error": "unauthorized_client"}'
                return 200, {}, json.dumps({"access_token": "t-" + data["client_id"], "expires_in": 300}).encode()
            auth = headers.get("Authorization", "")
            if not auth.startswith("Bearer t-") or not self._service_known(auth[9:]):
                return 401, {}, b""
            try:
                status, out, location = self.route(method, path[len("/admin/realms"):], query, data)
            except KeyError:
                status, out, location = 404, {"error": "not found"}, None
            if method != "GET":
                self.save()
            rheaders = {"Location": f"{url.split('?')[0]}/{location}"} if location else {}
            return status, rheaders, (json.dumps(out).encode() if out is not None else b"")

    def route(self, method: str, path: str, q: dict, data: Any):   # noqa: C901 - one table of the API
        parts = [p for p in path.split("/") if p]
        if not parts:
            if method == "POST":
                if data["realm"] in self.state["realms"]:
                    return 409, {"errorMessage": "Conflict detected"}, None
                self.state["realms"][data["realm"]] = self._realm(data["realm"])
                self.state["realms"][data["realm"]]["rep"].update(data)
                return 201, None, data["realm"]
        name, rest = parts[0], parts[1:]
        if name not in self.state["realms"]:
            return 404, {"error": "Realm not found."}, None
        realm = self.realm(name)
        if not rest:
            if method == "GET":
                return 200, realm["rep"], None
            if method == "PUT":
                realm["rep"].update({k: v for k, v in data.items() if k not in ("id",)})
                return 204, None, None
        head = rest[0]
        if head == "users" and len(rest) >= 2 and rest[1] == "profile":
            if method == "GET":
                return 200, realm["profile"], None
            realm["profile"] = data
            return 200, data, None
        if head == "groups":
            return self._groups(method, realm, rest[1:], q, data)
        if head == "users":
            return self._users(method, realm, rest[1:], q, data)
        if head == "clients":
            return self._clients(method, realm, rest[1:], q, data)
        if head == "client-scopes":
            if method == "GET":
                return 200, list(realm["scopes"].values()), None
            sid = str(uuid.uuid4())
            realm["scopes"][sid] = {**data, "id": sid}
            return 201, None, sid
        if head == "default-default-client-scopes":
            if method == "GET":
                return 200, [{"id": s, "name": realm["scopes"].get(s, {}).get("name")}
                             for s in realm["default_scopes"]], None
            realm["default_scopes"].append(rest[1])
            return 204, None, None
        if head == "roles" and method == "GET":
            return 200, {"id": f"role-{rest[1]}", "name": rest[1]}, None
        if head == "attack-detection":
            return 204, None, None
        if head == "authentication":
            return self._auth(method, realm, rest[1:], q, data)
        return 404, {"error": "not found"}, None

    def _groups(self, method, realm, rest, q, data):
        groups = realm["groups"]
        if not rest:
            if method == "GET":
                return 200, [{"id": gid, "name": g["name"]} for gid, g in groups.items()], None
            if any(g["name"] == data["name"] for g in groups.values()):
                return 409, {"errorMessage": "Top level group named '%s' already exists." % data["name"]}, None
            gid = str(uuid.uuid4())
            groups[gid] = {"name": data["name"], "members": []}
            return 201, None, gid
        gid = rest[0]
        group = groups[gid]
        if rest[1:2] == ["members"]:
            return 200, [self._user_rep(realm, uid) for uid in group["members"] if uid in realm["users"]], None
        if rest[1:3] == ["role-mappings", "clients"]:
            maps = realm["role_maps"].setdefault(gid, [])
            if method == "GET":
                return 200, maps, None
            maps.extend(data)
            return 204, None, None
        return 404, None, None

    @staticmethod
    def _user_rep(realm, uid):
        user = dict(realm["users"][uid])
        user.pop("_password", None)
        user.pop("_temporary", None)
        return user

    def _users(self, method, realm, rest, q, data):
        users = realm["users"]
        if not rest:
            if method == "GET":
                rows = [self._user_rep(realm, uid) for uid in users]
                if q.get("username"):
                    rows = [u for u in rows if u["username"] == q["username"].lower()]
                if q.get("q"):
                    k, _, v = q["q"].partition(":")
                    rows = [u for u in rows if v in (u.get("attributes") or {}).get(k, [])]
                return 200, sorted(rows, key=lambda u: u["username"]), None
            username = data["username"].lower()
            if any(u["username"] == username for u in users.values()):
                return 409, {"errorMessage": "User exists with same username"}, None
            if data.get("email") and any(u.get("email") == data["email"] for u in users.values()):
                return 409, {"errorMessage": "User exists with same email"}, None
            uid = str(uuid.uuid4())
            groups = [gid for gid, g in realm["groups"].items() if g["name"] in (data.get("groups") or [])]
            users[uid] = {**{k: v for k, v in data.items() if k not in ("groups", "credentials")}, "id": uid,
                          "username": username, "createdTimestamp": int(time.time() * 1000),
                          "requiredActions": list(data.get("requiredActions") or [])}
            for gid in groups:
                realm["groups"][gid]["members"].append(uid)
            return 201, None, uid
        uid = rest[0]
        user = users[uid]
        sub = rest[1:]
        if not sub:
            if method == "GET":
                return 200, self._user_rep(realm, uid), None
            if method == "PUT":
                user.update({k: v for k, v in data.items() if k not in ("id", "username")})
                return 204, None, None
            if method == "DELETE":
                del users[uid]
                for g in realm["groups"].values():
                    if uid in g["members"]:
                        g["members"].remove(uid)
                return 204, None, None
        if sub == ["reset-password"]:
            policy = realm["rep"].get("passwordPolicy") or ""
            m = re.search(r"length\((\d+)\)", policy)
            if m and len(data["value"]) < int(m.group(1)):
                return 400, {"error": "invalidPasswordMinLengthMessage"}, None
            user["_password"], user["_temporary"] = data["value"], data["temporary"]
            if data["temporary"] and "UPDATE_PASSWORD" not in user["requiredActions"]:
                user["requiredActions"].append("UPDATE_PASSWORD")
            return 204, None, None
        if sub == ["credentials"]:
            return 200, ([{"type": "password", "temporary": user.get("_temporary")}] if "_password" in user
                         else []), None
        if sub == ["groups"]:
            return 200, [{"id": gid, "name": g["name"]} for gid, g in realm["groups"].items()
                         if uid in g["members"]], None
        if len(sub) == 2 and sub[0] == "groups":
            members = realm["groups"][sub[1]]["members"]
            if method == "PUT" and uid not in members:
                members.append(uid)
            if method == "DELETE" and uid in members:
                members.remove(uid)
            return 204, None, None
        if sub == ["logout"]:
            return 204, None, None
        if sub == ["execute-actions-email"]:
            if not realm["rep"].get("smtpServer", {}).get("host"):
                return 500, {"errorMessage": "Failed to send execute actions email"}, None
            user.setdefault("_emails", []).append(data)
            return 204, None, None
        if sub[:2] == ["role-mappings", "realm"]:
            maps = realm["user_roles"].setdefault(uid, [])
            if method == "GET":
                return 200, maps, None
            maps.extend(data)
            return 204, None, None
        return 404, None, None

    def _clients(self, method, realm, rest, q, data):
        clients = realm["clients"]
        if not rest:
            if method == "GET":
                rows = list(clients.values())
                if q.get("clientId"):
                    rows = [c for c in rows if c["clientId"] == q["clientId"]]
                return 200, rows, None
            if any(c["clientId"] == data["clientId"] for c in clients.values()):
                return 409, {"errorMessage": "Client already exists"}, None
            cid = str(uuid.uuid4())
            clients[cid] = {**data, "id": cid, "_scopes": list(realm["default_scopes"])}
            if data.get("serviceAccountsEnabled"):
                sid = str(uuid.uuid4())
                realm["users"][sid] = {"id": sid, "username": f"service-account-{data['clientId']}",
                                       "serviceAccountClientId": data["clientId"], "requiredActions": []}
                clients[cid]["_service_user"] = sid
            return 201, None, cid
        cid = rest[0]
        client = clients[cid]
        sub = rest[1:]
        if not sub:
            if method == "GET":
                return 200, client, None
            if method == "PUT":
                client.update(data)
                return 204, None, None
            if method == "DELETE":
                sid = client.get("_service_user")
                del clients[cid]
                if sid:
                    realm["users"].pop(sid, None)
                return 204, None, None
        if sub[:1] == ["default-client-scopes"]:
            scopes = client.setdefault("_scopes", [])
            if method == "GET":
                return 200, [{"id": s, "name": realm["scopes"].get(s, {}).get("name")} for s in scopes], None
            if sub[1] not in scopes:
                scopes.append(sub[1])
            return 204, None, None
        if sub == ["service-account-user"]:
            return 200, self._user_rep(realm, client["_service_user"]), None
        if sub[:1] == ["roles"]:
            return 200, {"id": f"role-{sub[1]}", "name": sub[1]}, None
        return 404, None, None

    def _auth(self, method, realm, rest, q, data):
        flows = realm["flows"]
        if rest == ["flows"]:
            return 200, [{"alias": a} for a in flows], None
        if rest[:1] == ["flows"] and rest[-1] == "copy":
            flows[data["newName"]] = json.loads(json.dumps(flows[rest[1]]))
            for e in flows[data["newName"]]:
                e["id"] = f"{data['newName']}-{e['id']}"
                if e.get("authenticationFlow"):
                    e["displayName"] = f"{data['newName']} forms"
            return 201, None, data["newName"]
        if rest[:1] == ["flows"] and rest[-1] == "executions":
            alias = rest[1]
            if method == "GET":
                return 200, flows[alias], None
            for e in flows[alias]:
                if e["id"] == data["id"]:
                    e.update(data)
            return 204, None, None
        if rest[:1] == ["flows"] and rest[-2:] == ["executions", "execution"]:
            flows[rest[1]].append({"id": f"x-{uuid.uuid4()}", "providerId": data["provider"], "level": 0,
                                   "requirement": "DISABLED"})
            return 201, None, None
        if rest[:1] == ["executions"] and rest[-1] == "raise-priority":
            return 204, None, None
        if rest[:1] == ["executions"] and rest[-1] == "config":
            cfg = str(uuid.uuid4())
            realm["configs"][cfg] = {**data, "id": cfg}
            for ex in flows.values():
                for e in ex:
                    if e["id"] == rest[1]:
                        e["authenticationConfig"] = cfg
            return 201, None, cfg
        if rest[:1] == ["config"]:
            if method == "GET":
                return 200, realm["configs"][rest[1]], None
            realm["configs"][rest[1]] = data
            return 204, None, None
        return 404, None, None
