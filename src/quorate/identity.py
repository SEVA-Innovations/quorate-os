"""The identity hooks (blueprint 3.8): how an app asks for single sign-on. A1 keeps the registry; S2's identity
module provides the real thing by registering a provider.

An app (a module, or a stack through the "oidc" key of its stack.json) asks:

    client = ctx.identity.oidc_client("jellyfin", ["/sso/OID/redirect/quorate"], name="Jellyfin", route="jellyfin")
    client.client_id        "jellyfin"
    client.redirect_uris    ["https://jellyfin.quorate.home.arpa/sso/OID/redirect/quorate"]
    client.secret()         made now, kept in ctx.secrets as "oidc.jellyfin" (so the app can be configured at once)
    client.issuer           the provider's issuer URL, or None when there is no identity provider (then the app
                            keeps its own logins)

The request is recorded in /etc/quorate/oidc-clients.json (no secrets in it). At the end of every apply the
registry hands all recorded clients to the provider (provision), which creates or updates them in the identity
server. The provider is any object with:

    issuer(ctx) -> str
    provision(ctx, clients: list[OIDCClient]) -> None       # idempotent
    remove(ctx, client_id) -> None                          # optional

and a module registers it while it is enabled:   def providers(self, ctx): return {"identity": MyProvider()}
"""

from __future__ import annotations

import re
import time
from typing import Any, Iterable

from quorate import paths
from quorate.errors import SetupError

GROUPS_ALL = ("quorate-admins", "quorate-users")
GROUPS_CONSUMER = ("media", "family", "guests")
GROUPS_DOD = ("cipher-operators", "cipher-analysts", "cui-users", "auditors")
CLIENT_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
DEFAULT_SCOPES = ("openid", "profile", "email", "groups")


def groups(is_dod: bool) -> list[str]:
    """The groups every Quorate of this kind has (S2 makes them)."""
    return list(GROUPS_ALL) + list(GROUPS_DOD if is_dod else GROUPS_CONSUMER)


class OIDCClient:
    def __init__(self, registry: IdentityRegistry, client_id: str, data: dict) -> None:
        self._registry = registry
        self.client_id = client_id
        self.name = data.get("name") or client_id
        self.redirect_uris = list(data.get("redirect_uris") or [])
        self.scopes = list(data.get("scopes") or DEFAULT_SCOPES)
        self.public = bool(data.get("public"))
        self.module = data.get("module")
        self.route = data.get("route")
        self.secret_name = data.get("secret") or f"oidc.{client_id}"

    def secret(self) -> str:
        return self._registry.ctx.secrets.get_or_create(self.secret_name, 32)

    @property
    def issuer(self) -> str | None:
        provider = self._registry.provider
        return provider.issuer(self._registry.ctx) if provider else None

    @property
    def ready(self) -> bool:
        return self._registry.provider is not None

    def as_dict(self) -> dict:
        """JSON-safe, without the secret (its name only)."""
        return {"client_id": self.client_id, "name": self.name, "redirect_uris": self.redirect_uris,
                "scopes": self.scopes, "public": self.public, "module": self.module, "route": self.route,
                "secret": self.secret_name}


class IdentityRegistry:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self._data: dict | None = None
        self._dirty = False

    @property
    def provider(self) -> Any:
        return self.ctx.provider("identity")

    @property
    def data(self) -> dict:
        if self._data is None:
            raw = self.ctx.read_json(paths.OIDC_JSON, {})
            self._data = raw if isinstance(raw, dict) else {}
            self._data.setdefault("clients", {})
        return self._data

    def groups(self) -> list[str]:
        return groups(self.ctx.is_dod)

    def oidc_client(self, client_id: str, redirect_uris: Iterable[str], *, name: str | None = None,
                    route: str | None = None, scopes: Iterable[str] = DEFAULT_SCOPES, public: bool = False,
                    module: str | None = None) -> OIDCClient:
        """Ask for an OIDC client (see the module docstring). Redirect paths ("/callback") are made absolute on
        https://<route>.<domain>; full URLs are kept."""
        if not CLIENT_ID.match(client_id or ""):
            raise SetupError(f"Bad OIDC client id {client_id!r} (a bug in Quorate)")
        base = f"https://{self.ctx.fqdn(route or client_id)}"
        uris = []
        for uri in redirect_uris:
            uri = str(uri)
            uris.append(uri if re.match(r"^https?://", uri) else base + ("" if uri.startswith("/") else "/") + uri)
        entry = {"name": name or client_id, "redirect_uris": uris, "scopes": list(scopes), "public": bool(public),
                 "module": module or self.ctx.module_id, "route": route or client_id, "secret": f"oidc.{client_id}"}
        old = self.data["clients"].get(client_id) or {}
        if {k: old.get(k) for k in entry} != entry:
            entry["requested_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            self.data["clients"][client_id] = {**old, **entry}
            self._dirty = True
        client = OIDCClient(self, client_id, self.data["clients"][client_id])
        if not public:
            client.secret()
        return client

    def clients(self) -> list[OIDCClient]:
        return [OIDCClient(self, cid, data) for cid, data in sorted(self.data["clients"].items())]

    def get(self, client_id: str) -> OIDCClient | None:
        data = self.data["clients"].get(client_id)
        return OIDCClient(self, client_id, data) if data else None

    def remove(self, client_id: str) -> bool:
        if client_id not in self.data["clients"]:
            return False
        del self.data["clients"][client_id]
        self._dirty = True
        provider = self.provider
        if provider is not None and hasattr(provider, "remove"):
            provider.remove(self.ctx, client_id)
        self.ctx.secrets.delete(f"oidc.{client_id}")
        return True

    def commit(self) -> None:
        """Save the registry; hand every client to the provider when there is one."""
        if self._dirty or not self.ctx.exists(paths.OIDC_JSON):
            self.ctx.mkdir(paths.ETC)
            self.ctx.write_json(paths.OIDC_JSON, self.data, mode=0o600)
            self._dirty = False
        provider = self.provider
        if provider is not None and self.data["clients"]:
            provider.provision(self.ctx, self.clients())
