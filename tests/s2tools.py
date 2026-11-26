"""Shared set-up for the identity tests (tests/test_identity_*.py, S2): a dry-run server whose Keycloak and
Vaultwarden are the in-memory ones (the same API, nothing pulled or run), and quick ways to apply and call actions."""
from __future__ import annotations

from pathlib import Path

from coretools import request, server
from quorate.engine import Engine
from quorate.modules._bitwarden import MemoryVaultwarden
from quorate.modules._keycloak import MemoryKeycloak


def box(tmp_path: Path, edition: str = "consumer-server", *, apply: bool = True, identity: dict | None = None,
        vault: bool = False, real: tuple = ("openssl",), **kw):
    """(ctx, keycloak fake). With apply: the gateway and Accounts set up (and the vault when asked)."""
    ctx = server(tmp_path, edition, real=real, **kw)
    kc = MemoryKeycloak()
    ctx.http_transport = kc
    ctx.vault_transport = MemoryVaultwarden(admin_token=ctx.secrets.get_or_create("vault.admin-token", 32, "urlsafe"))
    if apply:
        modules = {"gateway": {"enabled": True}, "identity": {"enabled": True, **(identity or {})}}
        if vault:
            modules["vault"] = {"enabled": True}
        else:
            modules["vault"] = {"enabled": False}
        assert Engine(ctx).apply(request(**modules)), "\n".join(ctx.lines)
    return ctx, kc


def act(ctx, module: str, name: str, payload: dict | None = None) -> dict:
    return Engine(ctx).action(module, name, payload or {})


def realm(kc: MemoryKeycloak) -> dict:
    return kc.realm("quorate")


def kc_user(kc: MemoryKeycloak, username: str) -> dict:
    return next(u for u in realm(kc)["users"].values() if u["username"] == username)


def kc_groups_of(kc: MemoryKeycloak, username: str) -> set[str]:
    uid = kc_user(kc, username)["id"]
    return {g["name"] for g in realm(kc)["groups"].values() if uid in g["members"]}


def kc_client(kc: MemoryKeycloak, client_id: str) -> dict | None:
    return next((c for c in realm(kc)["clients"].values() if c["clientId"] == client_id), None)


__all__ = ["box", "act", "realm", "kc_user", "kc_groups_of", "kc_client", "request", "server", "Engine"]
