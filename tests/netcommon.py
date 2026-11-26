"""Shared set-up for S1's tests (tests/test_network_*.py): a dry-run server with NetworkManager, firewalld, ss and
NetworkManager checkpoints answered by the fake runner. Nothing on this machine is touched."""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

from coretools import ROOT, request, server  # noqa: F401  (re-exported)
from quorate.engine import Engine

NMCLI_STATUS = ("eno1:ethernet:connected:Wired connection 1\n"
                "enp2s0:ethernet:disconnected:--\n"
                "lo:loopback:connected (externally):lo\n")
IP_ADDR = [{"ifname": "lo", "link_type": "loopback", "address": "00:00:00:00:00:00",
            "addr_info": [{"family": "inet", "local": "127.0.0.1", "prefixlen": 8, "scope": "host"}]},
           {"ifname": "eno1", "link_type": "ether", "address": "a8:a1:59:00:00:01", "operstate": "UP",
            "addr_info": [{"family": "inet", "local": "192.168.1.10", "prefixlen": 24, "scope": "global"}]},
           {"ifname": "enp2s0", "link_type": "ether", "address": "a8:a1:59:00:00:02", "operstate": "DOWN",
            "addr_info": []}]
CHECKPOINT = "/org/freedesktop/NetworkManager/Checkpoint/7"


def net_server(tmp_path: Path, edition: str = "consumer-server", *, firewalld: str = "2.5.2",
               peers: list[str] | None = None, **kw):
    """coretools.server plus the network answers. peers: "192.168.1.23:9090" style Cockpit/SSH connections."""
    ctx = server(tmp_path, edition, **kw)
    fake = ctx.runner
    fake.on("nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status", stdout=NMCLI_STATUS)
    fake.on("nmcli", "-g", "GENERAL.CONNECTION", "device", "show", "eno1", stdout="Wired connection 1\n")
    fake.on("nmcli", "-g", "GENERAL.CONNECTION", "device", "show", "enp2s0", stdout="--\n")
    fake.on("ip", "-j", "addr", "show", stdout=json.dumps(IP_ADDR))
    fake.on("ip", "-j", "route", "get", reply=lambda cmd, _in: (0, json.dumps(
        [{"dst": cmd[-1], "dev": "eno1" if cmd[-1].startswith("192.168.1.") else "tailscale0"}]), ""))
    fake.on("firewall-cmd", "--version", stdout=firewalld + "\n")
    fake.on("busctl", "call", stdout=f'o "{CHECKPOINT}"\n')
    fake.on("systemctl", "is-active", "firewalld", stdout="active\n")
    set_peers(ctx, peers or [])
    (tmp_path / "etc/resolv.conf").write_text("nameserver 192.168.1.1\n")
    return ctx


def set_peers(ctx, peers: list[str]) -> None:
    lines = "".join(f"0      0      [::ffff:192.168.1.10]:{p.rsplit(':', 1)[1]}      [::ffff:{p.rsplit(':', 1)[0]}]:51234\n"
                    for p in peers)
    ctx.runner.on("ss", "-Htn", stdout=lines)


def apply(ctx, only: list[str] | None = None, **modules) -> bool:
    ok = Engine(ctx).apply(request(**modules), only)
    return ok


def engine(ctx) -> Engine:
    return Engine(ctx)


def action(ctx, module: str, name: str, payload: dict | None = None) -> dict:
    return Engine(ctx).action(module, name, payload or {})


def xml(path: Path) -> ET.Element:
    return ET.fromstring(path.read_text())


def zone(tmp_path: Path, name: str) -> ET.Element:
    return xml(tmp_path / f"etc/firewalld/zones/{name}.xml")


def services_of(el: ET.Element) -> set[str]:
    return {s.get("name") for s in el.findall("service")}


def cmds(ctx) -> list[str]:
    return ctx.runner.commands
