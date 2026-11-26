"""The files S1 writes, checked by the real programs (opt-in: QUORATE_NET_VALIDATE=1 and Docker with the images
s1-validate:fedora45 / s1-validate:el10, made from fedora:45 and almalinux:10 with firewalld, nftables, unbound,
dnsmasq, libreswan, NetworkManager installed; see docs/decisions/network.md). Nothing runs on this machine itself:
each check is a throw-away container with only the generated files mounted.

  firewall-offline-cmd --check-config   the zones, policies and ipsets of every profile
  nft -c -f                             the app-port guard
  unbound-checkconf                     the DOD resolver
  dnsmasq --test                        the DHCP server
  ipsec addconn --checkconfig           the IPsec road-warrior connection
  headscale configtest                  the Headscale config (image headscale/headscale:0.29.7)
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

import netcommon  # noqa: F401  (puts src/ on the path)
from quorate.modules import _netlib as nl

IMAGES = {"fedora": "s1-validate:fedora45", "el": "s1-validate:el10"}
HEADSCALE = "headscale/headscale:0.29.7"
pytestmark = pytest.mark.skipif(os.environ.get("QUORATE_NET_VALIDATE") != "1" or not shutil.which("docker"),
                                reason="opt-in: QUORATE_NET_VALIDATE=1 with Docker")
LAN = {"interface": "eth0", "network": "192.168.1.0/24", "address": "192.168.1.10", "domain": "quorate.home.arpa"}


def docker(image: str, folder: Path, script: str, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "run", "--rm", "--network", "none", *extra, "-v", f"{folder}:/in:ro", image,
                           "bash", "-c", script], capture_output=True, text=True, timeout=300)


def write_plan(folder: Path, plan: dict) -> None:
    for kind, items, render in (("zones", plan["zones"], nl.zone_xml), ("policies", plan["policies"], nl.policy_xml),
                                ("ipsets", plan["ipsets"], nl.ipset_xml)):
        (folder / kind).mkdir(parents=True, exist_ok=True)
        for name, item in items.items():
            (folder / kind / f"{name}.xml").write_text(render(item))


PLANS = {
    "consumer-home": dict(dod=False, choices={"gateway_only": True, "guard_ports": [5001, 8989]}, lan=LAN,
                          needs=[{"item": i, "scope": "lan"} for i in ("http", "https", "samba", "dns", "plex",
                                                                         "8443/tcp")],
                          remote={"overlay": True, "stun": True}),
    "consumer-router-vpn": dict(dod=False, choices={}, lan=LAN, needs=[{"item": "https", "scope": "lan"}],
                                router={"wan": "eth0", "lan": "eth1", "lan_network": "192.168.50.0/24"},
                                vpn_out={"iface": "quorate-vpn", "server": True, "devices": ["192.168.50.20"],
                                         "kill_switch": True, "endpoint_addresses": ["203.0.113.9"],
                                         "endpoint_port": 51820}),
    "dod-nist": dict(dod=True, choices={"management": "subnet", "admin_subnets": ["10.9.0.0/24"],
                                        "log_denied": "unicast", "egress": "allowlist",
                                        "egress_resolved": ["198.51.100.7/32", "2001:db8::7/128"],
                                        "egress_dns": ["192.168.1.1"]},
                     lan=LAN, needs=[{"item": i, "scope": "lan"} for i in ("http", "https", "samba", "dns")]
                     + [{"item": "ipsec", "scope": "all"}],
                     remote={"overlay": True, "overlay_admin_only": True, "ipsec_pool": "10.250.0.0/24"},
                     enclave={"iface": "eth0.30", "network": "10.30.0.0/24"}),
}


@pytest.mark.parametrize("base", ["fedora", "el"])
@pytest.mark.parametrize("name", sorted(PLANS))
def test_firewalld_accepts_every_profile(tmp_path, base, name):
    plan = nl.plan_firewall(**PLANS[name])
    write_plan(tmp_path, plan)
    script = ("set -e; for k in zones policies ipsets; do cp /in/$k/*.xml /etc/firewalld/$k/ 2>/dev/null || :; "
              f"done; sed -i 's/^DefaultZone=.*/DefaultZone={plan['default_zone']}/; "
              f"s/^LogDenied=.*/LogDenied={plan['log_denied']}/' /etc/firewalld/firewalld.conf; "
              "firewall-offline-cmd --check-config && echo CHECKED")
    out = docker(IMAGES[base], tmp_path, script)
    assert out.returncode == 0 and "CHECKED" in out.stdout, out.stdout + out.stderr


@pytest.mark.parametrize("guard", [{"mode": "routed", "tcp": [3000, 5001, 8989]}, {"mode": "all"}])
def test_nft_accepts_the_guard(tmp_path, guard):
    (tmp_path / "guard.nft").write_text(nl.guard_nft(guard))
    out = docker(IMAGES["el"], tmp_path, "nft -c -f /in/guard.nft && echo CHECKED", "--cap-add", "NET_ADMIN")
    assert out.returncode == 0 and "CHECKED" in out.stdout, out.stdout + out.stderr


def test_unbound_accepts_its_conf(tmp_path):
    routes = {"domains": ["quorate.internal"], "routes": [{"host": "cipher.quorate.internal", "module": "cipher"}]}
    recs = nl.dns_records(routes, "192.168.1.10", hostname="q", domain="quorate.internal",
                          extra=[{"name": "printer.site.example", "address": "192.168.1.40"}])
    for name, dnssec in (("a.conf", True), ("b.conf", False)):
        (tmp_path / name).write_text(nl.unbound_conf(recs, domain="quorate.internal", listen=["127.0.0.1"],
                                                     access=["192.168.1.0/24"], forwarders=["192.168.1.1"],
                                                     dnssec=dnssec))
    script = ("for f in a b; do cp /in/$f.conf /etc/unbound/conf.d/quorate.conf; unbound-checkconf || exit 1; "
              "done; echo CHECKED")
    out = docker(IMAGES["el"], tmp_path, script)
    assert out.returncode == 0 and "CHECKED" in out.stdout, out.stdout + out.stderr


def test_dnsmasq_accepts_the_dhcp_conf(tmp_path):
    (tmp_path / "d.conf").write_text(nl.dnsmasq_conf(
        interface="eth1", start="192.168.50.100", end="192.168.50.199", network="192.168.50.0/24",
        router="192.168.50.1", dns="192.168.50.1", domain="quorate.home.arpa",
        reservations=[{"name": "TV", "mac": "aa:bb:cc:dd:ee:01", "address": "192.168.50.20"}]))
    for base in ("fedora", "el"):
        out = docker(IMAGES[base], tmp_path, "dnsmasq --test --conf-file=/in/d.conf 2>&1")
        assert out.returncode == 0 and "syntax check OK" in out.stdout + out.stderr, out.stdout + out.stderr


def test_libreswan_accepts_the_connection(tmp_path):
    (tmp_path / "quorate.conf").write_text(nl.libreswan_conf(
        server_id="vpn.quorate.internal", server_cert="quorate-vpn", pool="10.250.0.0/24", dns=["192.168.1.10"],
        domain="quorate.internal", cui_networks=["192.168.1.0/24"]))
    script = ("cp /in/quorate.conf /etc/ipsec.d/quorate.conf && ipsec addconn --checkconfig --config "
              "/etc/ipsec.conf && echo CHECKED")
    out = docker(IMAGES["el"], tmp_path, script)
    assert out.returncode == 0 and "CHECKED" in out.stdout, out.stdout + out.stderr


def test_headscale_accepts_its_config(tmp_path):
    if subprocess.run(["docker", "image", "inspect", HEADSCALE], capture_output=True).returncode != 0:
        pytest.skip(f"{HEADSCALE} not pulled")
    (tmp_path / "config.yaml").write_text(nl.headscale_config(
        server_url="https://headscale.quorate.home.arpa", listen_port=8700, base_domain="tail.quorate.home.arpa",
        nameservers=["192.168.1.10"], split={"quorate.home.arpa": ["192.168.1.10"]}, derp="both",
        derp_ipv4="203.0.113.5", oidc=None))
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib/extra-records.json").write_text("[]\n")
    out = subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", f"{tmp_path}:/etc/headscale",
                          "-v", f"{tmp_path / 'lib'}:/var/lib/headscale", HEADSCALE, "configtest"],
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stdout + out.stderr
