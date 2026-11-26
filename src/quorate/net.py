"""The network this machine is on (read only)."""

from __future__ import annotations

import ipaddress
import json
from typing import Any


def lan(ctx: Any) -> dict:
    """{"interface", "address", "network", "gateway"} of the default route (Nones when there is none)."""
    out: dict = {"interface": None, "address": None, "network": None, "gateway": None}
    try:
        routes = json.loads(ctx.run(["ip", "-j", "route", "show", "default"], check=False, timeout=10).stdout or "[]")
    except ValueError:
        routes = []
    if not routes:
        return out
    dev = routes[0].get("dev")
    out.update(interface=dev, gateway=routes[0].get("gateway"))
    if not dev:
        return out
    try:
        addrs = json.loads(ctx.run(["ip", "-j", "-4", "addr", "show", "dev", dev], check=False, timeout=10).stdout
                           or "[]")
    except ValueError:
        addrs = []
    for entry in addrs:
        for info in entry.get("addr_info", []):
            if info.get("family") == "inet" and info.get("scope") == "global":
                iface = ipaddress.ip_interface(f"{info['local']}/{info['prefixlen']}")
                out.update(address=str(iface.ip), network=str(iface.network))
                return out
    return out


def tailscale_status(ctx: Any) -> dict:
    """{"installed", "state", "auth_url", "ips", "name"} from `tailscale status --json`."""
    proc = ctx.run(["tailscale", "status", "--json"], check=False, timeout=15)
    try:
        doc = json.loads(proc.stdout or "{}")
    except ValueError:
        doc = {}
    me = doc.get("Self") or {}
    return {
        "installed": ctx.which("tailscale") is not None,
        "state": doc.get("BackendState") or ("Stopped" if proc.returncode else "Unknown"),
        "auth_url": doc.get("AuthURL") or "",
        "ips": me.get("TailscaleIPs") or [],
        "name": (me.get("DNSName") or "").rstrip("."),
    }
