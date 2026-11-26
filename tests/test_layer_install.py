"""quorate-layer install / status / uninstall on a fake DGX OS 7 machine (FakeRunner, temporary root): what it
installs, what it refuses, and that an existing CIPHER is not changed in any way with --keep-cipher-port (by
default the layer takes it over: tests/test_layer_cipher.py)."""
from __future__ import annotations

import json
import os

import pytest

import layertools as lt
from quorate_layer import apt, cli, layer
from quorate_layer.host import LayerError, parse_ss

READ_ONLY_DOCKER = ("docker version", "docker compose version", "docker info", "docker ps")


def machine(tmp_path, *, cipher=False, tls=False, nginx_site=True, **kw):
    lt.dgx_root(tmp_path)
    if cipher:
        lt.cipher_kit(tmp_path, tls=tls)
    if nginx_site:      # what Ubuntu's nginx package leaves (made here so the test sees it switched off)
        lt.write(tmp_path, "etc/nginx/sites-available/default", "server { listen 80 default_server; }\n")
        (tmp_path / "etc/nginx/sites-enabled").mkdir(parents=True, exist_ok=True)
        os.symlink("/etc/nginx/sites-available/default", tmp_path / "etc/nginx/sites-enabled/default")
    return lt.Machine(tmp_path, cipher=cipher, tls=tls, **kw)


def state(tmp_path) -> dict:
    return json.loads((tmp_path / "etc/quorate/layer.json").read_text())


def test_dry_run_changes_nothing(tmp_path):
    m = machine(tmp_path, cipher=True)
    before = lt.tree_hash(tmp_path)
    host = m.host(dry_run=True, euid=1000)                  # a dry run needs no root
    assert layer.install(host, "consumer-server") == 0
    assert lt.tree_hash(tmp_path) == before
    assert m.changing() == []
    assert any("would run apt-get install" in line for line in host.lines)
    # the adoption plan (the default since 26 Nov): what would move, with its backup and rollback
    assert any("it moves behind the gateway (127.0.0.1:8190)" in line for line in host.lines)
    assert any("CIPHER_HTTP_PORT=127.0.0.1:8190" in line for line in host.lines)
    kept = m.host(dry_run=True, euid=1000)
    assert layer.install(kept, "consumer-server", keep_cipher_port=True) == 0
    assert any("port 80 belongs to CIPHER" in line for line in kept.lines) and lt.tree_hash(tmp_path) == before


def test_install_consumer_with_keep_cipher_port_leaves_cipher_alone(tmp_path):
    m = machine(tmp_path, cipher=True)
    kit = tmp_path / lt.CIPHER_DIR.lstrip("/")
    before = lt.tree_hash(kit)
    daemon = (tmp_path / "etc/docker/daemon.json").read_bytes()
    host = m.host()
    assert layer.install(host, "consumer-server", yes=True, keep_cipher_port=True) == 0
    # CIPHER: not one byte in its folder, no container touched, its port kept.
    assert lt.tree_hash(kit) == before
    docker = [c for c in m.runner.commands if c.startswith("docker")]
    assert docker and all(c.startswith(READ_ONLY_DOCKER) for c in docker)
    assert not m.starts and not m.runner.ran("runuser") and not m.runner.ran("bash")
    st = state(tmp_path)
    assert st["state"] == "installed" and st["edition"] == "consumer-server"
    assert st["gateway"]["http_port"] is None and st["gateway"]["https_port"] == 443
    assert st["cipher"]["dir"] == lt.CIPHER_DIR and st["cipher"]["adopted"] is False and st["cipher"]["keep_port"]
    # Docker's settings are DGX OS's.
    assert (tmp_path / "etc/docker/daemon.json").read_bytes() == daemon
    # Packages: only the named ones, never an upgrade, no recommends, no removals, services held back meanwhile.
    installs = m.runner.find("apt-get", "install")
    assert len(installs) == 1
    cmd = installs[0].cmd
    assert "--no-install-recommends" in cmd and "--no-remove" in cmd and "tailscale" in cmd and "nginx" in cmd
    assert not any(c.startswith(("apt-get upgrade", "apt-get dist-upgrade", "apt-get full-upgrade", "apt upgrade"))
                   for c in m.runner.commands)
    assert m.policy_seen == [True] and not (tmp_path / "usr/sbin/policy-rc.d").exists()
    assert (tmp_path / "etc/apt/sources.list.d/tailscale.list").read_text().count("pkgs.tailscale.com/stable/ubuntu "
                                                                                  "noble main") == 1
    # Files.
    assert (tmp_path / "etc/quorate/edition").read_text() == "consumer-server\n"
    assert not (tmp_path / "etc/nginx/sites-enabled/default").exists()
    assert (tmp_path / "etc/nginx/sites-available/default").exists()
    css = (tmp_path / "etc/cockpit/branding/branding.css").read_text()
    assert 'content: "Quorate <b>Server</b>";' in css
    assert oct((tmp_path / "etc/quorate/secrets").stat().st_mode & 0o777) == "0o700"
    assert m.runner.ran("systemctl", "enable", "--now", "quorate-heal.timer")
    assert m.runner.ran("systemctl", "enable", "--now", "cockpit.socket")
    assert not m.runner.ran("ufw", "allow")                  # ufw is off and stays off
    assert not any("ufw enable" in c for c in m.runner.commands)
    assert not any("nginx" in c and "enable" in c for c in m.runner.commands)   # no port 80 grab
    assert any("https://192.168.1.42:9090" in line for line in host.lines)


def test_dod_edition_has_no_tailscale_and_says_what_fips_is_not(tmp_path):
    m = machine(tmp_path)
    host = m.host()
    assert layer.install(host, "dod-server", yes=True) == 0
    cmd = m.runner.find("apt-get", "install")[0].cmd
    assert "tailscale" not in cmd
    assert not (tmp_path / "etc/apt/sources.list.d/tailscale.list").exists()
    assert any("not in FIPS mode" in line for line in host.lines)
    assert 'content: "Quorate <b>DOD Server</b>";' in (tmp_path / "etc/cockpit/branding/branding.css").read_text()
    st = state(tmp_path)
    assert st["gateway"] == {"http_port": 80, "https_port": 443, "default_upstream": None, "why": ""}


def test_cipher_with_https_on_443_moves_the_gateway_to_8443(tmp_path):
    m = machine(tmp_path, cipher=True, tls=True)
    assert layer.install(m.host(), "consumer-server", yes=True, keep_cipher_port=True) == 0
    gw = state(tmp_path)["gateway"]
    assert gw["http_port"] is None and gw["https_port"] == 8443


def test_ufw_on_gets_quorate_rules(tmp_path):
    m = machine(tmp_path, cipher=True, ufw_active=True)
    assert layer.install(m.host(), "consumer-server", yes=True, keep_cipher_port=True) == 0
    rules = [c for c in m.runner.commands if c.startswith("ufw allow")]
    assert rules == ["ufw allow 9090/tcp comment Quorate", "ufw allow 443/tcp comment Quorate"]
    assert state(tmp_path)["ufw_rules"] == ["9090/tcp", "443/tcp"]


@pytest.mark.parametrize("line,why", [
    ("Inst nvidia-driver-580-open [580.95.05-0ubuntu1] (580.105.08-0ubuntu1 nvidia [arm64])", "DGX OS's own"),
    ("Inst linux-image-7.0.0-1030-nvidia (7.0.0-1030.31 Ubuntu:24.04/noble-updates [arm64])", "DGX OS's own"),
    ("Remv nvidia-container-toolkit [1.18.0-1]", "remove"),
    ("Remv libfoo1 [1.0]", "remove"),
])
def test_unsafe_apt_transactions_stop_before_anything_is_installed(tmp_path, line, why):
    m = machine(tmp_path)
    m.extra_sim.append(line)
    with pytest.raises(LayerError, match=why):
        layer.install(m.host(), "consumer-server", yes=True)
    assert not m.runner.ran("apt-get", "install")
    assert state(tmp_path)["state"] == "failed"


def test_protected_names():
    for name in ("linux-image-7.0.0-1026-nvidia", "linux-nvidia-hwe-24.04", "nvidia-driver-580-open", "libnvidia-gl-580",
                 "cuda-toolkit-13-0", "dgx-spark-mlnx-hotplug", "docker-ce", "containerd.io", "grub-efi-arm64",
                 "rdma-core", "nvidia-container-toolkit"):
        assert apt.PROTECTED.match(name), name
    for name in ("cockpit-ws", "nginx", "openssl", "tailscale", "libssl3t64", "lm-sensors", "nginx-common"):
        assert not apt.PROTECTED.match(name), name


def test_simulation_parser():
    sim = apt.parse_simulation(
        "NOTE: This is only a simulation!\nInst cockpit-ws (316-1 Ubuntu:24.04/noble [arm64])\n"
        "Inst libssl3t64 [3.0.13-0ubuntu3.1] (3.0.13-0ubuntu3.6 Ubuntu:24.04/noble-updates [arm64])\n"
        "Conf cockpit-ws (316-1 Ubuntu:24.04/noble [arm64])\nRemv libold [1.0]\n")
    assert [e["name"] for e in sim["install"]] == ["cockpit-ws"]
    assert sim["upgrade"] == [{"name": "libssl3t64", "old": "3.0.13-0ubuntu3.1", "new": "3.0.13-0ubuntu3.6"}]
    assert [e["name"] for e in sim["remove"]] == ["libold"]


@pytest.mark.parametrize("change,why", [
    ("not-ubuntu", "DGX OS 7 / Ubuntu 24.04"),
    ("no-docker", "Docker is not installed"),
    ("not-root", "Run it as root"),
    ("desktop", "consumer-server or dod-server"),
])
def test_refusals(tmp_path, change, why):
    m = machine(tmp_path, docker=change != "no-docker")
    if change == "not-ubuntu":
        lt.write(tmp_path, "etc/os-release", 'ID=fedora\nVERSION_ID=45\nPRETTY_NAME="Fedora Linux 45"\n')
    edition = "consumer-desktop" if change == "desktop" else "consumer-server"
    with pytest.raises(LayerError, match=why):
        layer.install(m.host(euid=1000 if change == "not-root" else 0), edition, yes=True)
    assert m.changing() == [] and not (tmp_path / "etc/quorate/layer.json").exists()


def test_without_yes_and_no_answer_nothing_changes(tmp_path):
    m = machine(tmp_path)
    with pytest.raises(LayerError, match="Nothing was changed"):
        layer.install(m.host(), "consumer-server", confirm=lambda q: False)
    assert m.changing() == []


def test_another_edition_needs_an_uninstall_first(tmp_path):
    m = machine(tmp_path)
    assert layer.install(m.host(), "consumer-server", yes=True) == 0
    with pytest.raises(LayerError, match="installed as consumer-server"):
        layer.install(m.host(), "dod-server", yes=True)


def test_a_second_install_repairs_without_reinstalling(tmp_path):
    m = machine(tmp_path, cipher=True)
    assert layer.install(m.host(), "consumer-server", yes=True) == 0
    first = (tmp_path / "etc/cockpit/branding/branding.css").read_bytes()
    count = len(m.runner.find("apt-get", "install"))
    assert layer.install(m.host(), "consumer-server", yes=True) == 0
    assert len(m.runner.find("apt-get", "install")) == count            # everything is there already
    assert (tmp_path / "etc/cockpit/branding/branding.css").read_bytes() == first
    assert not list((tmp_path / "etc/cockpit/branding").glob("*.bak"))
    assert state(tmp_path)["state"] == "installed"


def test_someone_elses_branding_file_is_kept(tmp_path):
    m = machine(tmp_path)
    lt.write(tmp_path, "etc/cockpit/branding/quorate-classification.css", "/* CUI, set by compliance */\n")
    assert layer.install(m.host(), "dod-server", yes=True) == 0
    assert (tmp_path / "etc/cockpit/branding/quorate-classification.css").read_text() == "/* CUI, set by compliance */\n"


def test_status(tmp_path, capsys):
    m = machine(tmp_path, cipher=True)
    assert layer.install(m.host(), "consumer-server", yes=True) == 0
    data = layer.status(m.host())
    assert data["layer"]["installed"] and data["layer"]["edition"] == "consumer-server"
    assert data["platform"]["dgx_os"] and data["cipher"]["found"] and data["cipher"]["answers"]
    assert data["hardware"]["profile"] == "nvidia-gb10"
    assert cli.main(["status", "--json"], host=m.host()) == 0
    assert json.loads(capsys.readouterr().out)["layer"]["state"] == "installed"


def test_uninstall_takes_back_what_install_did(tmp_path):
    m = machine(tmp_path, cipher=True, ufw_active=True)
    kit = tmp_path / lt.CIPHER_DIR.lstrip("/")
    before = lt.tree_hash(kit)
    assert layer.install(m.host(), "consumer-server", yes=True, keep_cipher_port=True) == 0
    assert layer.uninstall(m.host(), yes=True, remove_packages=True) == 0
    assert not (tmp_path / "etc/quorate/edition").exists()
    assert not list((tmp_path / "etc/cockpit/branding").glob("*"))
    assert os.readlink(tmp_path / "etc/nginx/sites-enabled/default") == "/etc/nginx/sites-available/default"
    assert not (tmp_path / "etc/sysctl.d/60-quorate-layer.conf").exists()
    assert not (tmp_path / "etc/apt/sources.list.d/tailscale.list").exists()
    assert m.runner.ran("systemctl", "disable", "--now", "quorate-heal.timer")
    assert m.runner.ran("ufw", "delete", "allow", "9090/tcp")
    removed = m.runner.find("apt-get", "remove")
    assert removed and "nginx" in removed[0].cmd and not any(apt.PROTECTED.match(p) for p in removed[0].cmd[3:])
    assert state(tmp_path)["state"] == "uninstalled"
    assert lt.tree_hash(kit) == before and not m.starts
    assert layer.uninstall(m.host(), yes=True) == 0          # twice: nothing to do


def test_cli_dry_run_and_bad_usage(tmp_path):
    m = machine(tmp_path)
    host = m.host(euid=1000)
    assert cli.main(["install", "--edition", "dod-server", "--dry-run"], host=host) == 0 and host.dry_run
    assert m.changing() == []
    assert cli.main(["install"], host=m.host()) == 2
    assert cli.main(["install", "--edition", "consumer-server"], host=m.host()) == 1     # no --yes, no terminal


def test_parse_ss():
    text = ('LISTEN 0 4096 0.0.0.0:80 0.0.0.0:* users:(("docker-proxy",pid=1,fd=4))\n'
            'LISTEN 0 4096 [::]:80 [::]:* users:(("docker-proxy",pid=2,fd=4))\n'
            'LISTEN 0 4096 127.0.0.53%lo:53 0.0.0.0:*\n'
            'LISTEN 0 511 *:9090 *:* users:(("systemd",pid=1,fd=50))\n')
    ports = parse_ss(text)
    assert [e["process"] for e in ports[80]] == ["docker-proxy", "docker-proxy"]
    assert ports[53][0]["process"] == "" and ports[9090][0]["process"] == "systemd"


def test_a_cipher_that_cannot_be_moved_now_stays_and_the_layer_installs(tmp_path):
    m = machine(tmp_path, cipher=True)
    m.http.clear()                                                        # CIPHER does not answer now
    before = lt.tree_hash(tmp_path / lt.CIPHER_DIR.lstrip("/"))
    host = m.host()
    assert layer.install(host, "consumer-server", yes=True) == 0          # by default: a warning, not a failure
    st = state(tmp_path)
    assert st["state"] == "installed" and st["cipher"]["adopted"] is False
    assert any("CIPHER stays on its own ports this time" in line for line in host.lines)
    assert lt.tree_hash(tmp_path / lt.CIPHER_DIR.lstrip("/")) == before and not m.starts
