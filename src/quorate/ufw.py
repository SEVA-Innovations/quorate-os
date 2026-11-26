"""The firewall on the Quorate layer (base ubuntu-layer, DGX OS / Ubuntu 24.04): ufw, Ubuntu's own firewall.

Same methods as quorate.context.Firewall (firewalld), so modules call ctx.firewall.allow("https") either way. Why
ufw and not firewalld on DGX OS (docs/decisions/gb10.md): ufw is already on every Ubuntu 24.04 / DGX OS machine and
is what NVIDIA's and Ubuntu's documentation use; firewalld next to it fights over the same nftables rules; and
switching a firewall ON on a shared machine that runs other things (CIPHER, DGX Dashboard, the ConnectX-7 cluster
links) can lock people and services out. So:

  * ufw active   -> rules are added/removed (`ufw allow 443/tcp comment Quorate`), as firewalld would.
  * ufw inactive -> nothing is changed (there is no firewall to open). Quorate never switches ufw on by itself; the
                    Network page (S1) may offer it, explained, with a way back.

firewalld service names are turned into ports: a small built-in table, the service XML files when they exist
(/usr/lib/firewalld/services, /etc/firewalld/services, Quorate's own in /usr/share/quorate/firewalld), and for
"http"/"https" the ports the layer's gateway really uses (/etc/quorate/layer.json, e.g. 8443 when CIPHER keeps 443).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

from quorate.errors import SetupError

COMMENT = "Quorate"
SERVICES: dict[str, list[str]] = {
    "http": ["80/tcp"], "https": ["443/tcp"], "cockpit": ["9090/tcp"], "ssh": ["22/tcp"], "mdns": ["5353/udp"],
    "dns": ["53/tcp", "53/udp"], "samba": ["139/tcp", "445/tcp", "137/udp", "138/udp"],
    "samba-client": ["137/udp", "138/udp"], "wireguard": ["51820/udp"], "ipsec": ["500/udp", "4500/udp"],
    "dhcp": ["67/udp"], "ntp": ["123/udp"], "plex": ["32400/tcp"], "stun": ["3478/udp"], "nfs": ["2049/tcp"],
}
SERVICE_DIRS = ("/etc/firewalld/services", "/usr/lib/firewalld/services", "/usr/share/quorate/firewalld")
PORT = re.compile(r"^(\d{1,5})(?:-(\d{1,5}))?(?:/(tcp|udp))?$")


def ufw_port(spec: str) -> str:
    """'2456-2457/udp' -> '2456:2457/udp' (ufw writes ranges with ':' and needs the protocol for them)."""
    m = PORT.match(spec)
    if not m:
        raise SetupError(f"Bad firewall port {spec!r} (a bug in Quorate)")
    low, high, proto = m.group(1), m.group(2), m.group(3) or "tcp"
    return f"{low}:{high}/{proto}" if high else f"{low}/{proto}"


class UfwFirewall:
    """ctx.firewall on ubuntu-layer. A module that owns the firewall (S1) may still replace it with
    ctx.provide("firewall", obj)."""

    backend = "ufw"

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self._active: bool | None = None

    # ------------------------------------------------------------------------------------------ state
    def available(self) -> bool:
        return self.ctx.which("ufw") is not None

    def active(self) -> bool:
        if self._active is None:
            if not self.available():
                self._active = False
            else:
                out = self.ctx.run(["ufw", "status"], check=False, timeout=30).stdout or ""
                self._active = out.strip().lower().startswith("status: active")
        return self._active

    def default_zone(self) -> str:
        return "ufw"

    # ------------------------------------------------------------------------------------------ names -> ports
    def _gateway_ports(self) -> dict[str, int | None]:
        data = self.ctx.read_json("/etc/quorate/layer.json", {}) or {}
        gw = data.get("gateway") if isinstance(data, dict) else None
        gw = gw if isinstance(gw, dict) else {}
        return {"http": gw.get("http_port", 80), "https": gw.get("https_port", 443)}

    def _service_xml(self, name: str) -> list[str] | None:
        for folder in SERVICE_DIRS:
            text = self.ctx.read_file(f"{folder}/{name}.xml")
            if not text:
                continue
            try:
                tree = ET.fromstring(text)
            except ET.ParseError:
                continue
            ports = [f"{p.get('port')}/{p.get('protocol', 'tcp')}" for p in tree.findall("port") if p.get("port")]
            if ports:
                return ports
        return None

    def ports(self, service_or_port: str | int) -> list[str]:
        """The ufw port specs for a firewalld service name or a port ('443', '2456-2457/udp')."""
        value = str(service_or_port)
        if PORT.match(value):
            return [ufw_port(value)]
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", value):
            raise SetupError(f"Bad firewall service {value!r} (a bug in Quorate)")
        if value in ("http", "https"):
            port = self._gateway_ports()[value]
            return [f"{int(port)}/tcp"] if port else []
        found = self._service_xml(value) or SERVICES.get(value)
        if found is None:
            raise SetupError(f"The firewall service {value!r} is not known on this system (ufw).")
        return [ufw_port(p) for p in found]

    # ------------------------------------------------------------------------------------------ the methods
    def _ufw(self, args: list[str]) -> None:
        self.ctx.run(["ufw", *args], check=False, timeout=60)

    def allow(self, service_or_port: str | int, zone: str | None = None) -> None:
        ports = self.ports(service_or_port)
        if not self.active():
            return
        for spec in ports:
            self._ufw(["allow", spec, "comment", COMMENT])

    def remove(self, service_or_port: str | int, zone: str | None = None) -> None:
        ports = self.ports(service_or_port)
        if not self.active():
            return
        for spec in ports:
            self._ufw(["delete", "allow", spec])

    def add_interface(self, interface: str, zone: str = "trusted") -> None:
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,15}", interface or ""):
            raise SetupError(f"Bad interface name {interface!r} (a bug in Quorate)")
        if self.active():
            self._ufw(["allow", "in", "on", interface, "comment", COMMENT])

    def masquerade(self, zone: str | None = None, on: bool = True) -> None:
        if on and self.active():
            self.ctx.warn("Sharing this machine's internet connection (masquerade) is not set up by Quorate on DGX OS "
                          "while ufw is on: add it to /etc/ufw/before.rules yourself, or leave ufw off.")
