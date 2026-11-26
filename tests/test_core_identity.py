"""The identity registry (blueprint 3.8): OIDC client requests, the provider plug-in point, the groups."""
from __future__ import annotations

import json
import stat

import pytest

from coretools import server
from quorate import identity
from quorate.errors import SetupError


def test_groups_per_edition():
    assert identity.groups(False) == ["quorate-admins", "quorate-users", "media", "family", "guests"]
    assert identity.groups(True) == ["quorate-admins", "quorate-users", "cipher-operators", "cipher-analysts",
                                     "cui-users", "auditors"]


def test_a_request_is_recorded_without_its_secret(tmp_path):
    ctx = server(tmp_path)
    client = ctx.identity.oidc_client("jellyfin", ["/sso/OID/redirect/quorate", "https://other.example/cb"],
                                      name="Jellyfin", module="stacks")
    assert client.redirect_uris == ["https://jellyfin.quorate.home.arpa/sso/OID/redirect/quorate",
                                    "https://other.example/cb"]
    assert client.issuer is None and not client.ready and len(client.secret()) == 64
    ctx.identity.commit()
    path = tmp_path / "etc/quorate/oidc-clients.json"
    data = json.loads(path.read_text())
    assert data["clients"]["jellyfin"]["secret"] == "oidc.jellyfin"
    assert client.secret() not in path.read_text() and stat.S_IMODE(path.stat().st_mode) == 0o600
    again = ctx.identity.oidc_client("jellyfin", ["/sso/OID/redirect/quorate", "https://other.example/cb"],
                                     name="Jellyfin", module="stacks")
    assert again.secret() == client.secret()


def test_public_clients_and_bad_ids(tmp_path):
    ctx = server(tmp_path)
    client = ctx.identity.oidc_client("spa", ["/cb"], public=True)
    assert not ctx.secrets.exists("oidc.spa") and client.public
    with pytest.raises(SetupError):
        ctx.identity.oidc_client("Bad Id", ["/cb"])


def test_the_provider_gets_every_client_and_removals(tmp_path):
    calls = []

    class Provider:
        def issuer(self, ctx):
            return f"https://{ctx.fqdn('id')}"

        def provision(self, ctx, clients):
            calls.append(("provision", sorted(c.client_id for c in clients)))

        def remove(self, ctx, client_id):
            calls.append(("remove", client_id))

    ctx = server(tmp_path)
    ctx.provide("identity", Provider())
    a = ctx.identity.oidc_client("a", ["/cb"])
    ctx.identity.oidc_client("b", ["/cb"])
    assert a.ready and a.issuer == "https://id.quorate.home.arpa"
    ctx.identity.commit()
    assert ctx.identity.remove("a") and not ctx.secrets.exists("oidc.a")
    ctx.identity.commit()
    assert calls == [("provision", ["a", "b"]), ("remove", "a"), ("provision", ["b"])]
