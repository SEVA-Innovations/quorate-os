"""Whole setups in a dry run: every real module, a temporary root, a fake runner. Nothing on this machine changes."""
from __future__ import annotations

import json
import stat

import pytest

from coretools import request, server
from quorate.engine import Engine

FULL = dict(system={"hostname": "media-box", "timezone": "Europe/London"},
            storage={"apps_disk": "APPS1", "media": [{"uuid": "MEDIA1", "name": "Movies"}]},
            share={"enabled": True, "password": "share-pass-1"},
            stacks={"media": True, "arr": False, "games": True, "games.rom_library": "/mnt/media/movies/roms"},
            fans={"enabled": True})


def apply(ctx, **modules):
    return Engine(ctx).apply(request(**modules))


def test_consumer_server_full_setup(tmp_path):
    ctx = server(tmp_path)
    assert apply(ctx, **FULL), "\n".join(ctx.lines)
    fake, cmds = ctx.runner, ctx.runner.commands
    assert "hostnamectl set-hostname media-box" in cmds and "timedatectl set-timezone Europe/London" in cmds
    assert "groupadd -g 13000 media" in cmds
    fstab = (tmp_path / "etc/fstab").read_text()
    assert fstab.startswith("UUID=ROOT1 / xfs") and "UUID=APPS1  /srv  xfs" in fstab
    assert "/mnt/media/movies  ntfs3" in fstab and "/mnt/ramcache" in fstab
    assert list((tmp_path / "etc").glob("fstab.quorate-*.bak"))
    # Samba: the password only on stdin
    smb = fake.find("smbpasswd", "-a")
    assert smb and smb[0].input == "share-pass-1\nshare-pass-1\n" and "share-pass-1" not in " ".join(cmds)
    # stacks: core and the chosen ones up, the others not
    for stack in ("core", "monitoring", "network", "media", "games"):
        assert (tmp_path / f"srv/stacks/{stack}/compose.yaml").is_file(), stack
        assert any(f"/srv/stacks/{stack} -f" in c and c.endswith("up -d --remove-orphans --quiet-pull") for c in cmds)
    assert not (tmp_path / "srv/stacks/arr").exists() and not (tmp_path / "srv/stacks/game-servers").exists()
    env = (tmp_path / "srv/stacks/games/.env").read_text()
    assert "ROMM_LIBRARY=/mnt/media/movies/roms" in env and "ROMM_DB_PASSWORD=" in env
    assert stat.S_IMODE((tmp_path / "srv/stacks/games/.env").stat().st_mode) == 0o600
    assert (tmp_path / "mnt/media/movies/roms/roms").is_dir()
    assert "docker network create --label com.quorate.network=1 quorate" in cmds
    assert "external: true" in (tmp_path / "srv/stacks/core/compose.override.yaml").read_text()
    assert not (tmp_path / "srv/stacks/network/compose.override.yaml").exists()      # host networking only
    assert (tmp_path / "srv/appdata/homepage/services.yaml").is_file()
    assert "HOMEPAGE_ALLOWED_HOSTS=192.168.1.10:3000" in (tmp_path / "srv/stacks/core/.env").read_text()
    # gateway: routes.json for every routed app, nginx config, firewall
    routes = json.loads((tmp_path / "etc/quorate/routes.json").read_text())
    hosts = {r["host"] for r in routes["routes"]}
    assert {"homepage.quorate.home.arpa", "jellyfin.quorate.home.arpa", "romm.quorate.home.arpa"} <= hosts
    assert "sonarr.quorate.home.arpa" not in hosts
    assert "server_name jellyfin.quorate.home.arpa;" in (tmp_path / "etc/nginx/conf.d/quorate.conf").read_text()
    assert "nginx -t" in cmds and "setsebool -P httpd_can_network_connect 1" in cmds
    assert "firewall-cmd --zone=public --permanent --add-service=https" in cmds
    assert "firewall-cmd --zone=public --permanent --add-service=quorate" in cmds
    # fans: no fan headers in the dry root, so the BIOS keeps them (a warning, not a failure)
    assert any("fan curve could not be set" in line for line in ctx.lines)
    # updates: Fedora's dnf5-automatic, security only
    assert "upgrade_type = security" in (tmp_path / "etc/dnf/automatic.conf").read_text()
    assert "systemctl enable --now dnf5-automatic.timer" in cmds
    assert "WATCHTOWER_MONITOR_ONLY=false" in (tmp_path / "srv/stacks/core/.env").read_text()
    assert (tmp_path / "var/lib/quorate/setup-done").exists()
    assert ctx.lines[-1].startswith("» Gateway") or any("Gateway:" in line for line in ctx.lines)


def test_a_second_apply_changes_nothing_on_disk(tmp_path):
    ctx = server(tmp_path, real=("openssl",))
    assert apply(ctx, **FULL)
    snapshot = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file() and "log" not in p.parts
                and p.name not in ("setup.json", "setup.lock")}
    ctx2 = server(tmp_path, mounted=True, real=("openssl",))
    assert Engine(ctx2).apply({"user": "admin"}), "\n".join(ctx2.lines)     # the saved choices, applied again
    assert not any("Made" in line or "Mounted" in line or "Saved" in line for line in ctx2.lines), ctx2.lines
    after = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file() and "log" not in p.parts
             and p.name not in ("setup.json", "setup.lock")}
    assert set(after) == set(snapshot)                                # no new backups, no new files
    assert all(after[p] == snapshot[p] for p in snapshot)


def test_switching_things_off(tmp_path):
    ctx = server(tmp_path)
    assert apply(ctx, **FULL)
    ctx2 = server(tmp_path, mounted=True)
    assert apply(ctx2, share={"enabled": False}, stacks={"games": False}, gateway={"enabled": False}), \
        "\n".join(ctx2.lines)
    cmds = ctx2.runner.commands
    assert "systemctl disable --now smb nmb" in cmds
    assert any("/srv/stacks/games" in c and c.endswith(" down") for c in cmds)
    assert (tmp_path / "srv/stacks/games/compose.yaml").is_file()      # its files stay
    assert not (tmp_path / "etc/nginx/conf.d/quorate.conf").exists()
    assert list((tmp_path / "etc/nginx/conf.d").glob("quorate.conf.quorate-*.bak"))
    routes = json.loads((tmp_path / "etc/quorate/routes.json").read_text())
    assert routes["enabled"] is False and not any(r["host"].startswith("romm.") for r in routes["routes"])


def test_dod_server_setup(tmp_path):
    ctx = server(tmp_path, "dod-server", base="el")
    assert Engine(ctx).apply(request(stacks={}, **{"system": {"hostname": "cui-box"}})), "\n".join(ctx.lines)
    cmds = ctx.runner.commands
    installed = {p.parent.name for p in (tmp_path / "srv/stacks").glob("*/compose.yaml")}
    # no media, games or downloads; no AdGuard (wave 2 adds DOD stacks such as identity)
    assert {"core", "monitoring"} <= installed and not {"media", "arr", "games", "game-servers", "network"} & installed
    assert "QUORATE_BIND=127.0.0.1" in (tmp_path / "srv/stacks/core/.env").read_text()
    assert "WATCHTOWER_MONITOR_ONLY=true" in (tmp_path / "srv/stacks/core/.env").read_text()
    assert not any("add-service=quorate" in c for c in cmds)         # no Quorate 1 app ports on the network
    assert not any(c.startswith("tailscale") or "tailscaled" in c for c in cmds)     # off by default (not FIPS)
    nginx = (tmp_path / "etc/nginx/conf.d/quorate.conf").read_text()
    assert "CHACHA20" not in nginx and "X25519" not in nginx
    assert "ssl_conf_command Ciphersuites TLS_AES_256_GCM_SHA384:TLS_AES_128_GCM_SHA256;" in nginx
    assert "homepage.quorate.internal" in nginx
    assert "nodev,nosuid" in (tmp_path / "etc/fstab").read_text() or "BEGIN quorate" in \
        (tmp_path / "etc/fstab").read_text()
    assert "dnf-automatic.timer" in " ".join(cmds) and "[base]" in (tmp_path / "etc/dnf/automatic.conf").read_text()
    assert "https://homepage.quorate.internal" in (tmp_path / "etc/issue.d/quorate.issue").read_text()
    assert not (tmp_path / "etc/samba/smb.conf").exists()


@pytest.mark.parametrize("edition", ["consumer-desktop", "dod-desktop"])
def test_desktop_editions_set_up_too(tmp_path, edition):
    ctx = server(tmp_path, edition, base="el" if edition.startswith("dod") else "fedora")
    assert Engine(ctx).apply(request()), "\n".join(ctx.lines)


def test_a_missing_disk_is_said_in_plain_words(tmp_path):
    ctx = server(tmp_path)
    assert not apply(ctx, storage={"apps_disk": "GONE"})
    assert "! Drives: The disk chosen for apps is not there any more." in ctx.lines
    assert any(line.startswith("! Skipped Apps: Drives did not finish") for line in ctx.lines)


def test_ntfs_cannot_hold_the_apps(tmp_path):
    ctx = server(tmp_path)
    assert not apply(ctx, storage={"apps_disk": "MEDIA1"})
    assert any("need a Linux filesystem" in line for line in ctx.lines)


def test_not_root_and_unknown_users_are_refused(tmp_path):
    ctx = server(tmp_path)
    assert not Engine(ctx).apply({"user": "root", "modules": {}})
    assert any("not as root" in line for line in ctx.lines)
    ctx = server(tmp_path / "2")
    assert not Engine(ctx).apply({"user": "mallory", "modules": {}})
    assert any("There is no account 'mallory'" in line for line in ctx.lines)


def test_a_stack_that_does_not_start_is_reported(tmp_path):
    ctx = server(tmp_path)
    ctx.runner.on("docker", "compose", reply=lambda cmd, _in: (1, "", "pull failed") if "media" in " ".join(cmd)
                  and "up" in cmd else (0, "", ""))
    assert not apply(ctx, stacks={"media": True})
    assert "! Media and games: Set up, but these stacks did not start: media" in ctx.lines   # S5's apps module


def test_tailscale_login_action(tmp_path):
    ctx = server(tmp_path)
    ctx.runner.on("tailscale", "status", stdout=json.dumps({"BackendState": "NeedsLogin",
                                                            "AuthURL": "https://login.tailscale.com/a/x"}))
    out = Engine(ctx).action("remote-access", "login", {"ssh": True})
    assert out == {"state": "NeedsLogin", "auth_url": "https://login.tailscale.com/a/x"}
    assert any(c.startswith("systemd-run --unit=quorate-tailscale-up") and c.endswith("--ssh")
               for c in ctx.runner.commands)


def test_nvidia_install_on_each_base(tmp_path):
    from quorate.engine import Engine as E
    nvidia = {"profile": "nvidia", "machine": "Box", "gpus": [{"vendor": "nvidia", "name": "RTX", "id": "10de:2504",
                                                               "pci": "0000:01:00.0"}], "nvidia_driver": False}
    for base, marker in (("fedora", "rpmfusion"), ("el", "cuda-rhel")):
        ctx = server(tmp_path / base, "consumer-server", base=base, hardware=dict(nvidia))
        engine = E(ctx)
        assert engine.module("gpu").nvidia_install(engine.view(engine.module("gpu"))) == 0
        script = ctx.runner.find("bash", "-c")[0].cmd[2]
        assert marker in script and "nvidia-container-toolkit" in script
    ctx = server(tmp_path / "none")
    engine = E(ctx)
    assert engine.module("gpu").nvidia_install(engine.view(engine.module("gpu"))) == 1
    assert "! No NVIDIA GPU found in this server." in ctx.lines
