"""Stack discovery and installation (blueprint 3.5)."""
from __future__ import annotations

import json
import re

import pytest
import yaml

from coretools import ROOT, server
from quorate import stacks
from quorate.context import Context
from quorate.errors import SetupError
from quorate.platform import ALL_EDITIONS, CONSUMER

SRC = ROOT / "src/stacks"
KNOWN = stacks.discover(SRC)
CONSUMER_ONLY = {"media", "arr", "games", "game-servers"}
EVERYWHERE = {"core", "monitoring", "network"}


@pytest.mark.parametrize("folder", sorted(p.parent for p in SRC.glob("*/compose.yaml")), ids=lambda p: p.name)
def test_every_stack_json_is_valid(folder):
    data = json.loads((folder / "stack.json").read_text())
    assert stacks.check_stack(data, folder) == []


def test_editions_of_the_existing_stacks():
    for stack_id in CONSUMER_ONLY:
        assert set(KNOWN[stack_id].editions) == CONSUMER, stack_id
    for stack_id in EVERYWHERE:
        assert set(KNOWN[stack_id].editions) == ALL_EDITIONS, stack_id
    assert KNOWN["core"].required and not KNOWN["game-servers"].default_for("consumer-server")
    assert KNOWN["network"].default_for("consumer-server") and not KNOWN["network"].default_for("dod-server")


def test_filtering_by_edition_and_arch(tmp_path):
    dod = Context.dry(tmp_path / "d", edition="dod-server")
    # wave 2 adds DOD stacks (identity, files, ai, cipher ...): the core ones are there and no consumer-only one is
    assert (EVERYWHERE | {"cipher"}) <= set(dod.stacks.all()) and not CONSUMER_ONLY & set(dod.stacks.all())
    arm = Context.dry(tmp_path / "a", arch="aarch64")
    assert "game-servers" not in arm.stacks.all() and "media" in arm.stacks.all()   # Valheim/Palworld: x86_64 only
    with pytest.raises(SetupError, match="no 'media' stack"):
        dod.stacks.get("media")


def test_services_routes_and_containers_are_consistent():
    routes, containers = [], []
    for stack in KNOWN.values():
        doc = yaml.safe_load(stacks.switch_markers(stack.compose.read_text(), gpu=True, dri=True))
        names = set(doc["services"])
        for svc in stack.services:
            assert svc.get("container") in names, (stack.id, svc["name"])
            if svc.get("route"):
                routes.append(svc["route"])
                assert svc.get("port"), svc
        containers += list(names)
    assert len(routes) == len(set(routes)) and len(containers) == len(set(containers))


def test_core_and_monitoring_are_pinned_and_bind_loopback_on_dod():
    """The stacks A1 owns: no :latest, and every port is ${QUORATE_BIND}-prefixed (127.0.0.1 in DOD editions)."""
    for stack_id in ("core", "monitoring"):
        text = KNOWN[stack_id].compose.read_text()
        assert not [i for i in stacks.stack_images(KNOWN[stack_id].compose) if i.endswith(":latest") or ":" not in i]
        for svc in yaml.safe_load(text)["services"].values():
            for port in svc.get("ports", []):
                # Dockge: loopback until it has the administrator Quorate makes, then QUORATE_BIND (R1-011)
                assert port.startswith(("${QUORATE_BIND:-0.0.0.0}:", "${DOCKGE_BIND:-127.0.0.1}:")), port


def test_the_game_servers_are_not_on_the_offline_image():
    assert [s.id for s in KNOWN.values() if not s.offline] == ["game-servers"]


def test_env_order_existing_secrets_settings(tmp_path):
    ctx = server(tmp_path)
    games = ctx.stacks.get("games")
    env = ctx.stacks.env_for(games, {"ROMM_DB_PASSWORD": "from-quorate-1", "CUSTOM": "kept", "PUID": "5"})
    assert env["ROMM_DB_PASSWORD"] == "from-quorate-1"                  # a running database keeps its password ...
    assert ctx.secrets.get("stacks.games.romm_db_password") == "from-quorate-1"     # ... and the store learns it
    assert env["CUSTOM"] == "kept" and env["PUID"] == "1000" and env["PGID"] == "13000"
    assert env["ROMM_LIBRARY"] == "/srv/romm/library" and len(env["ROMM_SECRET"]) == 64
    assert env["QUORATE_BIND"] == "0.0.0.0" and env["QUORATE_DOMAIN"] == "quorate.home.arpa"
    for bad in ("/etc/roms", "/srv/../etc", "relative"):
        with pytest.raises(SetupError, match="ROM library"):
            ctx.stacks.env_for(games, {}, {"rom_library": bad})


def test_toggles_and_generated_passwords(tmp_path):
    ctx = server(tmp_path)
    gs = ctx.stacks.get("game-servers")
    first = ctx.stacks.env_for(gs, {})
    assert first["MINECRAFT_EULA"] == "FALSE" and len(first["VALHEIM_PASSWORD"]) >= 9 and first["PALWORLD_PASSWORD"] == ""
    accepted = ctx.stacks.env_for(gs, first, {"minecraft_eula": True})
    assert accepted["MINECRAFT_EULA"] == "TRUE" and accepted["VALHEIM_PASSWORD"] == first["VALHEIM_PASSWORD"]
    later = ctx.stacks.env_for(gs, accepted, {})                          # not given: the toggle stays as it was
    assert later["MINECRAFT_EULA"] == "TRUE"
    with pytest.raises(SetupError, match="5 or more"):
        ctx.stacks.env_for(gs, {}, {"valheim_password": "abc"})
    mine = ctx.stacks.env_for(gs, {}, {"valheim_password": "my-own-pass"})
    assert mine["VALHEIM_PASSWORD"] == "my-own-pass"


def test_install_keeps_the_persons_compose_edits(tmp_path):
    ctx = server(tmp_path)
    ctx.stacks.install("media")
    compose = tmp_path / "srv/stacks/media/compose.yaml"
    assert "#gpu " in compose.read_text()
    compose.write_text(compose.read_text().replace("nodeName: quorate", "nodeName: mine"))
    (tmp_path / "proc/driver/nvidia").mkdir(parents=True)
    (tmp_path / "proc/driver/nvidia/version").write_text("NVRM\n")
    ctx.stacks.install("media")
    text = compose.read_text()
    assert "nodeName: mine" in text and "#gpu " not in text and "driver: nvidia" in text
    assert list(compose.parent.glob("compose.yaml.quorate-*.bak"))


def test_install_registers_routes_and_oidc_clients(tmp_path):
    ctx = server(tmp_path)
    data = json.loads((SRC / "core/stack.json").read_text())
    data["services"][1]["oidc"] = {"client": "dockge", "redirect": ["/auth/callback"],
                                   "env": {"secret": "DOCKGE_OIDC_SECRET", "issuer": "DOCKGE_ISSUER",
                                           "client_id": "DOCKGE_CLIENT", "enabled": "DOCKGE_SSO"}}
    src = tmp_path / "stacks-src/core"
    src.mkdir(parents=True)
    (src / "stack.json").write_text(json.dumps(data))
    (src / "compose.yaml").write_text((SRC / "core/compose.yaml").read_text())
    ctx = server(tmp_path, stack_sources=tmp_path / "stacks-src")
    ctx.gateway.begin("stacks")
    ctx.stacks.install("core")
    hosts = {r["host"]: r for r in ctx.gateway.routes()}
    assert hosts["portainer.quorate.home.arpa"]["upstream"] == "https://127.0.0.1:9443"
    assert hosts["homepage.quorate.home.arpa"]["module"] == "stacks"
    client = ctx.identity.get("dockge")
    assert client.redirect_uris == ["https://dockge.quorate.home.arpa/auth/callback"]
    env = stacks.read_env(tmp_path / "srv/stacks/core/.env")
    assert env["DOCKGE_OIDC_SECRET"] == client.secret() and env["DOCKGE_CLIENT"] == "dockge"
    assert env["DOCKGE_ISSUER"] == "" and env["DOCKGE_SSO"] == "false"            # no identity provider yet


def test_up_loads_offline_images_first(tmp_path):
    ctx = server(tmp_path)
    ctx.stacks.install("monitoring")
    images = tmp_path / "var/lib/quorate/images"
    images.mkdir(parents=True)
    (images / "a.tar.zst").write_text("x")
    (images / "index.json").write_text(json.dumps({"images": {"louislam/uptime-kuma:2": {"file": "a.tar.zst"}}}))
    assert ctx.stacks.up("monitoring") == 0
    cmds = ctx.runner.commands
    load = next(i for i, c in enumerate(cmds) if c.startswith("/usr/libexec/quorate/quorate-images load"))
    up = next(i for i, c in enumerate(cmds) if c.startswith("docker compose") and " up " in c)
    assert load < up and cmds[load].endswith("louislam/uptime-kuma:2")


def test_an_online_start_names_the_registries_and_what_a_failed_download_needs(tmp_path):
    """No offline images (online install images, the Master): the first start downloads them; the log says from
    where, and on DOD a failed start names the hosts an egress allow-list must hold (M5, wave 4)."""
    assert stacks.image_registry("louislam/uptime-kuma:2") == "docker.io"
    assert stacks.image_registry("ghcr.io/gethomepage/homepage:v2") == "ghcr.io"
    assert stacks.registry_hosts(["postgres:17", "quay.io/keycloak/keycloak:26"])[:4] == [
        "registry-1.docker.io", "auth.docker.io", "production.cloudflare.docker.com", "quay.io"]
    ctx = server(tmp_path / "c")
    ctx.stacks.install("monitoring")
    assert ctx.stacks.up("monitoring") == 0
    assert any("images are downloaded from docker.io" in line and "needs the internet" in line for line in ctx.lines)
    ctx = server(tmp_path / "d", "dod-server", base="el")
    ctx.stacks.install("monitoring")
    ctx.runner.on("docker", "compose", rc=1)
    assert ctx.stacks.up("monitoring") == 1
    assert any("registry-1.docker.io" in line and "egress allow-list" in line for line in ctx.lines)


def test_states_count_containers_per_project(tmp_path):
    ctx = server(tmp_path)
    rows = [{"Names": "plex", "State": "running", "Status": "Up", "Labels": "com.docker.compose.project=media,x=y"},
            {"Names": "tdarr", "State": "running", "Status": "Up (unhealthy)",
             "Labels": "com.docker.compose.project=media"},
            {"Names": "valheim", "State": "exited", "Status": "Exited (1)",
             "Labels": "com.docker.compose.project=game-servers"}]
    states = ctx.stacks.states(rows)
    assert states["media"] == {"made": False, "containers": 2, "running": 2, "unhealthy": 1}
    assert states["games"]["containers"] == 0 and states["game-servers"]["running"] == 0


def test_update_env_refuses_unsafe_values(tmp_path):
    ctx = server(tmp_path)
    ctx.stacks.install("core")
    assert ctx.stacks.update_env("core", {"WATCHTOWER_MONITOR_ONLY": "true"})
    assert not ctx.stacks.update_env("core", {"WATCHTOWER_MONITOR_ONLY": "true"})
    with pytest.raises(SetupError):
        ctx.stacks.update_env("core", {"X": "it's"})


def test_check_stack_finds_mistakes(tmp_path):
    folder = tmp_path / "bad"
    folder.mkdir()
    problems = stacks.check_stack({"id": "other", "editions": ["windows"], "gpu": "maybe",
                                   "secrets": {"lower": 1}, "services": [{"name": "X", "route": "Bad Route"}]}, folder)
    text = " ".join(problems)
    for word in ("folder name", "editions", "gpu", "upper-case", "route", "compose.yaml"):
        assert word in text, word


def test_the_override_joins_the_shared_network():
    assert "name: quorate" in stacks.OVERRIDE and re.search(r"external: true", stacks.OVERRIDE)
    assert stacks.StackManager._joins_network((SRC / "core/compose.yaml").read_text())
    assert not stacks.StackManager._joins_network((SRC / "network/compose.yaml").read_text())
    assert stacks.StackManager._joins_network((SRC / "media/compose.yaml").read_text())    # Plex is host, others not
