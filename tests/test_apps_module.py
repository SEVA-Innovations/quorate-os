"""The apps module (S5) and its stacks: media, arr, games, game-servers - pinned images, a gateway route and an icon
for every web app, single sign-on where the app has it, GPU transcoding per machine, the move from the stacks module
(choices still sent under "stacks" are taken over, never saved there), Homepage, status for the Control Center."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from coretools import request, server
from quorate import stacks
from quorate.engine import Engine
from quorate.modules.apps import encoding_xml, transcoder

ROOT = Path(__file__).resolve().parents[1]
MINE = ("media", "arr", "games", "game-servers")
KNOWN = stacks.discover(ROOT / "src/stacks")
# The tags checked on their registries on 2026-11-26 (docs/decisions/apps.md lists where).
PINNED = {
    "lscr.io/linuxserver/plex:1.43.5", "lscr.io/linuxserver/jellyfin:version-12.4ubu2604", "seerr/seerr:v3.5.2",
    "ghcr.io/haveagitgat/tdarr:3.10.00", "lscr.io/linuxserver/sonarr:4.0.20", "lscr.io/linuxserver/radarr:7.0.3",
    "lscr.io/linuxserver/prowlarr:3.1.0", "lscr.io/linuxserver/bazarr:1.6.2", "lscr.io/linuxserver/qbittorrent:5.3.1",
    "lscr.io/linuxserver/sabnzbd:5.1.3", "rommapp/romm:5.4.1", "mariadb:11.8",
    "registry.gitlab.com/crafty-controller/crafty-4:4.11.1", "lloesche/valheim-server:sha-0ab6cdcc16dd",
    "thijsvanloef/palworld-server-docker:v2.8.1", "itzg/minecraft-server:2026.11.1",
}


# ------------------------------------------------------------------------------------------------- the stacks
def test_the_apps_module_owns_its_stacks_and_nothing_is_on_latest():
    images = set()
    for sid in MINE:
        assert KNOWN[sid].module == "apps", sid
        found = KNOWN[sid].images()
        assert not [i for i in found if i.endswith(":latest") or ":" not in i.rsplit("/", 1)[-1]], sid
        images |= set(found)
    assert images == PINNED


def test_every_web_app_has_a_route_and_an_icon_and_the_ports_stay_reachable():
    for sid in MINE:
        for svc in KNOWN[sid].services:
            assert svc.get("icon"), svc["name"]
            if svc.get("port"):
                assert svc.get("route"), svc["name"]
            else:
                assert sid == "game-servers", svc["name"]          # UDP / Minecraft: no web page to route
    for sid in ("media", "arr", "games"):
        text = KNOWN[sid].compose.read_text()
        doc = yaml.safe_load(stacks.switch_markers(text, gpu=False, dri=False))
        for name, svc in doc["services"].items():
            for port in svc.get("ports", []):
                web = any(f":{p}:" in port for p in (8096, 5055, 8265, 8989, 7878, 9696, 6767, 8080, 8081, 8084, 8443))
                if web:
                    assert port.startswith("${QUORATE_BIND:-0.0.0.0}:"), (name, port)


def test_single_sign_on_where_the_app_supports_it():
    oidc = {svc["name"]: svc["oidc"] for sid in MINE for svc in KNOWN[sid].services if svc.get("oidc")}
    assert set(oidc) == {"Jellyfin", "RomM"}                          # docs/decisions/apps.md: why only these
    assert oidc["RomM"]["redirect"] == ["/api/oauth/openid"] and oidc["RomM"]["env"]["enabled"] == "ROMM_OIDC_ENABLED"
    games = KNOWN["games"].compose.read_text()
    for var in ("OIDC_ENABLED: ${ROMM_OIDC_ENABLED:-false}", "OIDC_CLIENT_SECRET: ${ROMM_OIDC_SECRET:-}",
                "OIDC_REDIRECT_URI: https://romm.${QUORATE_DOMAIN}/api/oauth/openid", "OIDC_ROLE_ADMIN: quorate-admins"):
        assert var in games


def test_gpu_lines_exist_for_every_transcoder():
    text = KNOWN["media"].compose.read_text()
    on = yaml.safe_load(stacks.switch_markers(text, gpu=True, dri=True))["services"]
    for app in ("plex", "jellyfin", "tdarr"):
        assert on[app]["devices"] == ["/dev/dri:/dev/dri"]
        caps = on[app]["deploy"]["resources"]["reservations"]["devices"][0]["capabilities"]
        assert "video" in caps
    assert KNOWN["media"].gpu == "optional"


@pytest.mark.parametrize("hw,kind", [
    ({"profile": "amd-halo", "dri": True}, "vaapi"), ({"profile": "amd", "dri": False}, "vaapi"),
    ({"profile": "cpu", "dri": True}, "vaapi"), ({"profile": "nvidia", "nvidia_driver": True, "dri": True}, "nvenc"),
    ({"profile": "nvidia", "nvidia_driver": False}, None), ({"profile": "cpu"}, None),
])
def test_the_transcoder_per_hardware_profile(hw, kind):
    assert transcoder(hw) == kind


def test_jellyfins_encoding_settings_parse():
    import xml.etree.ElementTree as ET
    vaapi = ET.fromstring(encoding_xml("vaapi"))
    assert vaapi.findtext("HardwareAccelerationType") == "vaapi" and vaapi.findtext("VaapiDevice") == "/dev/dri/renderD128"
    assert ET.fromstring(encoding_xml("nvenc")).findtext("HardwareAccelerationType") == "nvenc"


# ------------------------------------------------------------------------------------------------- the module
HALO = {"profile": "amd-halo", "machine": "Ryzen AI Max+ 395", "memory_gb": 128.0, "unified_memory": True,
        "gfx": "gfx1151", "npu": True, "dri": True, "kfd": True, "nvidia_driver": False, "gpus": [],
        "cpu_model": "AMD Ryzen AI Max+ 395", "arch": "x86_64", "gpu_memory_gb": None}


def test_the_wizard_shows_the_apps_in_their_own_module(tmp_path):
    schema = {m["id"]: m for m in Engine(server(tmp_path)).schema()["modules"]}
    keys = [f["key"] for f in schema["apps"]["fields"]]
    assert keys[:2] == ["media", "media.plex_claim"] and "games.rom_library" in keys and "transcoding" in keys
    assert schema["apps"]["group"] == "Apps" and schema["apps"]["optional"] is False
    assert not {"media", "arr", "games"} & {f["key"] for f in schema["stacks"]["fields"]}
    gs = next(f for f in schema["apps"]["fields"] if f["key"] == "game-servers")
    assert gs["default"] is False
    dod = {m["id"] for m in Engine(server(tmp_path / "d", "dod-server", base="el")).schema()["modules"]}
    assert "apps" not in dod


def test_apps_install_with_gpu_transcoding_on_a_halo_machine(tmp_path):
    ctx = server(tmp_path, hardware=HALO)
    assert Engine(ctx).apply(request(apps={"media": True, "arr": False, "games": True})), "\n".join(ctx.lines)
    installed = {p.parent.name for p in (tmp_path / "srv/stacks").glob("*/compose.yaml")}
    assert {"core", "monitoring", "media", "games"} <= installed and "arr" not in installed
    xml = (tmp_path / "srv/appdata/jellyfin/encoding.xml").read_text()
    assert "<HardwareAccelerationType>vaapi</HardwareAccelerationType>" in xml
    assert any("Jellyfin: https://jellyfin.quorate.home.arpa" in line for line in ctx.lines)
    hosts = {r["host"] for r in json.loads((tmp_path / "etc/quorate/routes.json").read_text())["routes"]}
    assert {"plex.quorate.home.arpa", "jellyfin.quorate.home.arpa", "romm.quorate.home.arpa",
            "crafty.quorate.home.arpa"} <= hosts and "sonarr.quorate.home.arpa" not in hosts
    oidc = json.loads((tmp_path / "etc/quorate/oidc-clients.json").read_text())
    assert {"jellyfin", "romm"} <= set(oidc.get("clients", oidc))
    env = (tmp_path / "srv/stacks/games/.env").read_text()
    # Accounts (S2's identity module) is on by default and applies first (order 40): RomM signs in through it
    assert "ROMM_OIDC_ENABLED=true" in env and "ROMM_OIDC_SECRET=" in env
    assert "ROMM_OIDC_ISSUER=https://auth.quorate.home.arpa/realms/quorate" in env
    services = (tmp_path / "srv/appdata/homepage/services.yaml").read_text()
    assert "Jellyfin" in services and "RomM" in services and "Sonarr" not in services
    saved = json.loads((tmp_path / "etc/quorate/setup.json").read_text())["modules"]
    assert saved["apps"]["media"] is True and saved["stacks"]["media"] is True      # mirrored for Quorate 1's view


def test_transcoding_off_keeps_jellyfin_on_the_processor(tmp_path):
    ctx = server(tmp_path, hardware=HALO)
    assert Engine(ctx).apply(request(apps={"media": True, "transcoding": "off"}))
    assert not (tmp_path / "srv/appdata/jellyfin/encoding.xml").exists()


def test_jellyfins_own_settings_are_never_overwritten(tmp_path):
    ctx = server(tmp_path, hardware=HALO)
    (tmp_path / "srv/appdata/jellyfin").mkdir(parents=True)
    (tmp_path / "srv/appdata/jellyfin/encoding.xml").write_text("<EncodingOptions>mine</EncodingOptions>")
    assert Engine(ctx).apply(request(apps={"media": True}))
    assert "mine" in (tmp_path / "srv/appdata/jellyfin/encoding.xml").read_text()


def test_choices_sent_under_stacks_are_taken_over_and_no_secret_is_saved_there(tmp_path):
    ctx = server(tmp_path)
    req = request(stacks={"media": True, "arr": False, "media.plex_claim": "claim-AbCdEf123456",
                          "game-servers": True, "game-servers.valheim_password": "valheim-secret"})
    assert Engine(ctx).apply(req), "\n".join(ctx.lines)
    assert (tmp_path / "srv/stacks/media").is_dir() and (tmp_path / "srv/stacks/game-servers").is_dir()
    assert "PLEX_CLAIM=claim-AbCdEf123456" in (tmp_path / "srv/stacks/media/.env").read_text()
    text = (tmp_path / "etc/quorate/setup.json").read_text()
    assert "claim-AbCdEf" not in text and "valheim-secret" not in text
    saved = json.loads(text)["modules"]
    assert "media.plex_claim" not in saved["stacks"] and saved["apps"]["game-servers"] is True
    # later: the new way (apps) wins over what is mirrored under stacks
    ctx2 = server(tmp_path, mounted=True)
    assert Engine(ctx2).apply(request(apps={"game-servers": False}))
    assert any("/srv/stacks/game-servers" in c and c.endswith(" down") for c in ctx2.runner.commands)
    ctx3 = server(tmp_path, mounted=True)
    assert Engine(ctx3).apply({"user": "admin"})                              # nothing sent: nothing changes
    assert not any("game-servers" in c and " up " in f" {c} " for c in ctx3.runner.commands)
    assert json.loads((tmp_path / "etc/quorate/setup.json").read_text())["modules"]["apps"]["game-servers"] is False


def test_homepage_is_left_alone_once_someone_edited_it(tmp_path):
    ctx = server(tmp_path)
    assert Engine(ctx).apply(request(apps={"media": False, "arr": False, "games": False}))
    page = tmp_path / "srv/appdata/homepage/services.yaml"
    page.write_text(page.read_text() + "- Mine:\n    - Router:\n        href: http://192.168.1.1\n")
    ctx2 = server(tmp_path, mounted=True)
    assert Engine(ctx2).apply(request(apps={"media": True}))
    assert "Router" in page.read_text() and "Plex" not in page.read_text()


def test_status_for_the_control_center(tmp_path):
    ctx = server(tmp_path)
    assert Engine(ctx).apply(request(apps={"media": True, "arr": False, "games": False}))
    rows = [{"Names": "plex", "State": "running", "Status": "Up", "Labels": "com.docker.compose.project=media"},
            {"Names": "jellyfin", "State": "exited", "Status": "Exited (1)", "Labels": "com.docker.compose.project=media"}]
    ctx.runner.on("docker", "ps", stdout="".join(json.dumps(r) + "\n" for r in rows))
    st = Engine(ctx).status()["modules"]["apps"]
    by = {s["id"]: s for s in st["stacks"]}
    assert by["media"]["state"] == "partly running" and by["arr"]["state"] == "off"
    plex = next(s for s in by["media"]["services"] if s["name"] == "Plex")
    assert plex["url"] == "https://plex.quorate.home.arpa/web" and plex["lan_url"].endswith(":32400/web")
    assert plex["settings_url"] == "https://plex.quorate.home.arpa/web/index.html#!/settings"
    jf = next(s for s in by["media"]["services"] if s["name"] == "Jellyfin")
    assert jf["sso"] is True and jf["settings_url"] == "https://jellyfin.quorate.home.arpa/web/#/dashboard"
    assert st["transcoding"]["choice"] == "auto"
    h = Engine(ctx).health()["apps"]
    assert h["ok"] is False and "media" in h["detail"]


def test_restart_action(tmp_path):
    from quorate.errors import SetupError
    ctx = server(tmp_path)
    assert Engine(ctx).apply(request(apps={"media": True}))
    out = Engine(ctx).action("apps", "restart", {"stack": "media"})
    assert out["message"] == "Media restarted." and any(c.endswith(" restart") for c in ctx.runner.commands)
    with pytest.raises(SetupError, match="no installed app stack"):
        Engine(ctx).action("apps", "restart", {"stack": "core"})


def test_the_fragments_put_the_images_on_the_offline_images():
    frag = yaml.safe_load((ROOT / "editions/fragments/apps.yaml").read_text())
    assert frag["stacks"] == {"consumer": ["media", "arr", "games"]} and frag["owner"] == "S5"
    server_frag = yaml.safe_load((ROOT / "editions/fragments/server.yaml").read_text())
    assert not set(server_frag["stacks"].get("consumer", [])) & {"media", "arr", "games"}   # (network: S1's now)
    cipher = yaml.safe_load((ROOT / "editions/fragments/cipher.yaml").read_text())
    assert cipher["packages"] == {"dod": ["quorate-cipher"]} and cipher["stacks"] == {"dod": ["cipher"]}
    text = (ROOT / "src/stacks/media/compose.yaml").read_text()
    assert not re.search(r"image:.*:latest", text)


def test_romm_keeps_its_own_sign_in_without_accounts(tmp_path):
    ctx = server(tmp_path, hardware=HALO)
    assert Engine(ctx).apply(request(identity={"enabled": False}, apps={"media": False, "games": True}))
    env = (tmp_path / "srv/stacks/games/.env").read_text()
    assert "ROMM_OIDC_ENABLED=false" in env and "ROMM_OIDC_SECRET=" in env    # no identity provider


def test_crafty_leaves_25565_to_the_minecraft_server_when_both_are_on(tmp_path):
    ctx = server(tmp_path, hardware=HALO)
    assert Engine(ctx).apply(request(apps={"media": False, "games": True}))
    assert "CRAFTY_PORTS=25500-25600" in (tmp_path / "srv/stacks/games/.env").read_text()     # Quorate 1's range
    assert Engine(ctx).apply(request(apps={"games": True, "game-servers": True, "game-servers.minecraft_eula": True}))
    assert "CRAFTY_PORTS=25566-25600" in (tmp_path / "srv/stacks/games/.env").read_text()
