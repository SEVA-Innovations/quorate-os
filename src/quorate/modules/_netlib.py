"""Pure helpers for S1's modules (network, firewall, remote-access): no files, no commands, so the tests can check
every rule and every config file Quorate writes. The engine skips files starting with "_" (not a setup module).

  firewall   plan_firewall() -> the zones, policies and ipsets for firewalld; zone_xml() & co. write them;
             guard_nft() the small nftables table that keeps app ports off the LAN; firewall_controls() the
             NIST SP 800-171 mapping
  dns        dns_records() from /etc/quorate/routes.json; unbound_conf() (DOD); adguard_rewrites() (consumer)
  dhcp       dnsmasq_conf() (DHCP only: dnsmasq answers no DNS)
  vpn        parse_wireguard() (a commercial VPN's WireGuard file), libreswan_conf() (IPsec for CUI),
             headscale_config()
  devices    merge_devices() for the remote-access list_devices action (blueprint 3.9a)
"""

from __future__ import annotations

import ipaddress
import json
import re
from typing import Any, Iterable
from xml.sax.saxutils import escape, quoteattr

# --------------------------------------------------------------------------------------------- names and ranges
ZONE_LAN = "quorate-lan"          # the home / site network (consumer home profile; DOD parent LAN with an enclave)
ZONE_CUI = "quorate-cui"          # DOD: the network CUI users are on (the LAN, or the enclave VLAN)
ZONE_ADMIN = "quorate-admin"      # sources: the administrators' networks (Cockpit, SSH)
ZONE_REMOTE = "quorate-remote"    # tailscale0: Tailscale / Headscale devices
ZONE_VPN = "quorate-vpn"          # sources: the IPsec address pool (remote CUI access)
ZONE_WAN = "quorate-wan"          # router mode: the internet side
ZONE_VPNOUT = "quorate-vpnout"    # the commercial VPN tunnel (VPN egress)
QUORATE_ZONES = (ZONE_LAN, ZONE_CUI, ZONE_ADMIN, ZONE_REMOTE, ZONE_VPN, ZONE_WAN, ZONE_VPNOUT)
POLICY_LAN_WAN = "quorate-lan-wan"
POLICY_EGRESS = "quorate-egress"
POLICY_VPN_CUI = "quorate-vpn-cui"
POLICY_VPN_OUT = "quorate-vpn-out"
POLICY_KILL = "quorate-killsw"
POLICY_VPN_DEV = "quorate-vpn-dev"
POLICY_KILLHOST = "quorate-killhost"
QUORATE_POLICIES = (POLICY_LAN_WAN, POLICY_EGRESS, POLICY_VPN_CUI, POLICY_VPN_OUT, POLICY_KILL, POLICY_VPN_DEV,
                    POLICY_KILLHOST)
IPSET_EGRESS4, IPSET_EGRESS6 = "quorate-egress4", "quorate-egress6"
IPSET_VPNDEV = "quorate-vpndev"
SERVICE_PLEX = "plex"              # firewalld ships it (Fedora 45 and EL 10 checked)
MANAGEMENT = ("ssh", "cockpit")
OVERLAY_IF = "tailscale0"
VPN_TABLE = 51820                 # routing table of the VPN egress (WireGuard's own port number, easy to recognise)
VPN_CON = "quorate-vpn"           # NetworkManager connection of the VPN egress

# Services Quorate itself would write to /etc/firewalld/services (none needed: firewalld ships plex, stun, ipsec).
OWN_SERVICES: dict = {}
# What the host-network stacks need on the LAN (bridge-published ports never reach firewalld's zones).
HOST_NETWORK_NEEDS = {"media": [SERVICE_PLEX], "network": ["dns"]}
LEGACY_SERVICE = "quorate"        # Quorate 1's open-everything service: replaced by per-module rules

PORT = re.compile(r"^(\d{1,5})(-(\d{1,5}))?(/(tcp|udp|sctp))?$")
SERVICE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
IFNAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,14}$")


def split_item(item: str | int) -> tuple[str, str | None]:
    """("service", name) or ("port", "8443/tcp") for what a module asks for; ValueError when it is neither."""
    value = str(item).strip()
    m = PORT.match(value)
    if m:
        lo = int(m.group(1))
        hi = int(m.group(3)) if m.group(3) else lo
        if not (0 < lo <= hi <= 65535):
            raise ValueError(f"bad port range {value!r}")
        return "port", f"{m.group(1)}{m.group(2) or ''}/{m.group(5) or 'tcp'}"
    if SERVICE.match(value):
        return "service", value
    raise ValueError(f"{value!r} is neither a firewalld service nor a port")


def network_of(cidr: str | None) -> str | None:
    if not cidr:
        return None
    try:
        return str(ipaddress.ip_interface(cidr).network)
    except ValueError:
        return None


def contains(networks: Iterable[str], address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    for net in networks:
        try:
            if ip in ipaddress.ip_network(net, strict=False):
                return True
        except ValueError:
            continue
    return False


# --------------------------------------------------------------------------------------------- firewalld XML
def _x(tag: str, **attrs: Any) -> str:
    inner = " ".join(f"{k.replace('_', '-')}={quoteattr(str(v))}" for k, v in attrs.items() if v is not None)
    return f"<{tag}{' ' + inner if inner else ''}/>"


def _ports(items: Iterable[str]) -> list[str]:
    out = []
    for p in items:
        port, _, proto = p.partition("/")
        out.append("  " + _x("port", port=port, protocol=proto or "tcp"))
    return out


def _head(kind: str, attrs: dict, short: str, description: str) -> list[str]:
    attr = " ".join(f"{k}={quoteattr(str(v))}" for k, v in attrs.items() if v is not None)
    return ['<?xml version="1.0" encoding="utf-8"?>',
            "<!-- Made by Quorate Setup (firewall module). Written again on every Apply: change it in the Control "
            "Center. -->",
            f"<{kind}{' ' + attr if attr else ''}>",
            f"  <short>{escape(short)}</short>",
            f"  <description>{escape(description)}</description>"]


def rich_rule_xml(rule: dict) -> list[str]:
    """{"family": "ipv4", "source"|"destination": addr or {"ipset": name}, "service"|"port", "log": prefix,
    "action": "accept"|"reject"|"drop"} as firewalld rich rule XML."""
    lines = [f"  <rule{' family=' + quoteattr(rule['family']) if rule.get('family') else ''}>"]
    for side in ("source", "destination"):
        value = rule.get(side)
        if isinstance(value, dict) and value.get("ipset"):
            lines.append("    " + _x(side, ipset=value["ipset"]))
        elif value:
            lines.append("    " + _x(side, address=value))
    if rule.get("service"):
        lines.append("    " + _x("service", name=rule["service"]))
    if rule.get("port"):
        port, _, proto = rule["port"].partition("/")
        lines.append("    " + _x("port", port=port, protocol=proto or "tcp"))
    if rule.get("log"):
        lines.append(f"    <log prefix={quoteattr(rule['log'])} level=\"info\"/>")
    action = rule.get("action", "accept")
    lines.append(f"    <{action}/>" if action != "reject" else "    <reject/>")
    lines.append("  </rule>")
    return lines


def zone_xml(zone: dict) -> str:
    out = _head("zone", {"target": zone.get("target", "default")}, zone.get("short", zone["name"]),
                zone.get("description", ""))
    out += ["  " + _x("interface", name=i) for i in zone.get("interfaces", [])]
    out += ["  " + _x("source", address=s) for s in zone.get("sources", [])]
    out += ["  " + _x("service", name=s) for s in zone.get("services", [])]
    out += _ports(zone.get("ports", []))
    if zone.get("masquerade"):
        out.append("  <masquerade/>")
    if zone.get("forward"):
        out.append("  <forward/>")
    for rule in zone.get("rules", []):
        out += rich_rule_xml(rule)
    out.append("</zone>")
    return "\n".join(out) + "\n"


def policy_xml(policy: dict) -> str:
    out = _head("policy", {"target": policy.get("target", "CONTINUE"), "priority": policy.get("priority", -1)},
                policy.get("short", policy["name"]), policy.get("description", ""))
    out += ["  " + _x("ingress-zone", name=z) for z in policy.get("ingress", [])]
    out += ["  " + _x("egress-zone", name=z) for z in policy.get("egress", [])]
    out += ["  " + _x("service", name=s) for s in policy.get("services", [])]
    out += _ports(policy.get("ports", []))
    if policy.get("masquerade"):
        out.append("  <masquerade/>")
    for rule in policy.get("rules", []):
        out += rich_rule_xml(rule)
    out.append("</policy>")
    return "\n".join(out) + "\n"


def ipset_xml(ipset: dict) -> str:
    out = _head("ipset", {"type": ipset.get("type", "hash:net")}, ipset.get("short", ipset["name"]),
                ipset.get("description", ""))
    out.append("  " + _x("option", name="family", value=ipset.get("family", "inet")))
    out += [f"  <entry>{escape(e)}</entry>" for e in ipset.get("entries", [])]
    out.append("</ipset>")
    return "\n".join(out) + "\n"


def service_xml(name: str, spec: dict) -> str:
    out = _head("service", {}, spec["short"], spec["description"])
    out += _ports(f"{p}/{proto}" for p, proto in spec["ports"])
    out.append("</service>")
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------------------------- the firewall plan
def _uniq(items: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(i for i in items if i))


def plan_firewall(*, dod: bool, choices: dict, lan: dict, needs: list[dict], remote: dict | None = None,
                  router: dict | None = None, vpn_out: dict | None = None, enclave: dict | None = None,
                  firewalld_version: tuple = (2, 3, 0), interfaces: Iterable[str] = ()) -> dict:
    """Every zone, policy and ipset Quorate wants, for the edition and the choices.

    needs: [{"item": "https" | "8443/tcp", "scope": "lan" | "cui" | "all", "by": module}] - what the modules use.
    lan: {"interface", "network", "address"} of the default route. remote: {"overlay": bool, "ipsec_pool": cidr,
    "overlay_admin_only": bool, "stun": bool}. router: {"wan", "lan", "lan_network", "ipv6"}. vpn_out: {"iface",
    "server", "devices": [ip], "endpoint": "ip:port", "kill_switch"}. enclave: {"iface", "network"} (DOD VLAN).
    interfaces: other wired/wireless interfaces that exist (they join the LAN zone in consumer editions)."""
    remote = remote or {}
    management = choices.get("management", "lan")
    admin_nets = [n for n in (choices.get("admin_subnets") or []) if network_of(n)]
    admin_nets = _uniq(network_of(n) for n in admin_nets)
    restricted = management == "subnet" and bool(admin_nets)
    zones: dict[str, dict] = {}
    policies: dict[str, dict] = {}
    ipsets: dict[str, dict] = {}
    notes: list[str] = []
    services: list[str] = []          # what the LAN/CUI zone allows (besides management)
    ports: list[str] = []
    everywhere: list[str] = []        # also on the WAN side (router mode) and the remote zone
    for need in needs:
        try:
            kind, value = split_item(need["item"])
        except ValueError:
            notes.append(f"ignored {need.get('item')!r} from {need.get('by', '?')}: not a service or a port")
            continue
        if kind == "service" and value == LEGACY_SERVICE:
            notes.append("Quorate 1's 'quorate' service (every app port) is replaced by per-app rules")
            continue
        (services if kind == "service" else ports).append(value)
        if need.get("scope") == "all":
            everywhere.append(value)
    services, ports, everywhere = _uniq(services), _uniq(ports), _uniq(everywhere)
    mgmt = [] if restricted else list(MANAGEMENT)

    lan_if = (router or {}).get("lan") or lan.get("interface")
    lan_ifaces = _uniq([lan_if] + ([] if dod or router else [i for i in interfaces if i != lan_if]))
    lan_ifaces = [i for i in lan_ifaces if i and IFNAME.match(i) and i != OVERLAY_IF
                  and i != (router or {}).get("wan") and i != (enclave or {}).get("iface")]
    if dod:
        target = "DROP"
        main = ZONE_CUI
        cui_ifaces = [enclave["iface"]] if enclave else lan_ifaces
        zones[ZONE_CUI] = {
            "name": ZONE_CUI, "target": target, "short": "Quorate CUI network",
            "description": "Default-deny: only the services listed here answer (NIST SP 800-171 3.13.1, 3.13.6). "
                           + ("The CUI enclave VLAN." if enclave else "The site network."),
            "interfaces": cui_ifaces, "services": _uniq(services + mgmt), "ports": ports}
        if enclave:
            lan_extra = [s for s in (choices.get("lan_services") or []) if SERVICE.match(str(s))]
            zones[ZONE_LAN] = {
                "name": ZONE_LAN, "target": "DROP", "short": "Quorate site network (outside the CUI enclave)",
                "description": "The untagged site network next to the CUI enclave: no CUI services here.",
                "interfaces": lan_ifaces, "services": _uniq(lan_extra + mgmt + ["dhcpv6-client"]), "ports": []}
    else:
        target = "default"
        main = ZONE_LAN
        zones[ZONE_LAN] = {
            "name": ZONE_LAN, "target": target, "short": "Quorate home network",
            "description": "Your home network: the gateway (https://<app>." + (lan.get("domain") or "") + "), the "
                           "Control Center and what the apps you chose need. Everything else is refused.",
            "interfaces": lan_ifaces, "services": _uniq(services + mgmt + ["mdns", "dhcpv6-client"]),
            "ports": ports}
    if restricted:
        base = zones[main]
        zones[ZONE_ADMIN] = {
            "name": ZONE_ADMIN, "target": "DROP" if dod else "default", "short": "Quorate administrators",
            "description": "Only these networks reach the Control Center (Cockpit) and SSH (NIST SP 800-171 3.13.3).",
            "sources": admin_nets, "services": _uniq(base["services"] + list(MANAGEMENT)), "ports": base["ports"]}
    if remote.get("overlay"):
        if dod or remote.get("overlay_admin_only"):
            rservices = list(MANAGEMENT)          # WireGuard is not FIPS-approved: administration only, no CUI
            desc = "Tailscale / Headscale devices: administration only (WireGuard is not FIPS-approved, no CUI)."
        else:
            rservices = _uniq([s for s in services if s not in ("dhcp", "mdns")] + list(MANAGEMENT))
            desc = "Your Tailscale / Headscale devices: the same apps as at home."
        zones[ZONE_REMOTE] = {"name": ZONE_REMOTE, "target": "DROP" if dod else "default",
                              "short": "Quorate remote devices", "description": desc, "interfaces": [OVERLAY_IF],
                              "services": rservices, "ports": [] if dod else ports}
    if remote.get("ipsec_pool") and network_of(remote["ipsec_pool"]):
        pool = network_of(remote["ipsec_pool"])
        zones[ZONE_VPN] = {"name": ZONE_VPN, "target": "DROP", "short": "Quorate IPsec devices",
                           "description": "Remote devices on IPsec (FIPS): the same services as the CUI network.",
                           "sources": [pool], "services": _uniq(services + (["ssh", "cockpit"]
                                                                            if choices.get("vpn_admin") else [])),
                           "ports": ports}
        # 3.13.7: everything the device sends comes through the tunnel (the IPsec side refuses narrower traffic
        # selectors); here it may only go to the CUI network, never back out to the internet.
        policies[POLICY_VPN_CUI] = {"name": POLICY_VPN_CUI, "target": "ACCEPT", "priority": -20,
                                    "short": "IPsec devices to the CUI network",
                                    "description": "Remote CUI users reach the CUI network through the tunnel.",
                                    "ingress": [ZONE_VPN], "egress": [main]}
        policies[POLICY_VPN_OUT] = {"name": POLICY_VPN_OUT, "target": "REJECT", "priority": -19,
                                    "short": "No split tunnelling",
                                    "description": "Tunnelled traffic may not leave for other networks or the "
                                                   "internet (NIST SP 800-171 3.13.7).",
                                    "ingress": [ZONE_VPN], "egress": ["ANY"]}
    if remote.get("stun"):
        everywhere.append("stun")
        for name in (main, ZONE_REMOTE):
            if name in zones and "stun" not in zones[name]["services"]:
                zones[name]["services"].append("stun")
    if router:
        zones[ZONE_WAN] = {
            "name": ZONE_WAN, "target": "DROP", "short": "Quorate internet side",
            "description": "Router mode: the internet. Nothing is answered here except what you forward.",
            "interfaces": [router["wan"]], "services": ["dhcpv6-client"] + [x for x in everywhere if not PORT.match(x)],
            "ports": [x for x in everywhere if PORT.match(x)], "masquerade": True}
        for svc in ("dhcp", "dns"):
            if svc not in zones[main]["services"]:
                zones[main]["services"].append(svc)
        policies[POLICY_LAN_WAN] = {"name": POLICY_LAN_WAN, "target": "ACCEPT", "priority": -10,
                                    "short": "Home network to the internet",
                                    "description": "Router mode: devices on the home network reach the internet "
                                                   "(address translation on the internet side).",
                                    "ingress": [main] + ([ZONE_REMOTE] if ZONE_REMOTE in zones and not dod else []),
                                    "egress": [ZONE_WAN]}
    if vpn_out and vpn_out.get("iface"):
        zones[ZONE_VPNOUT] = {"name": ZONE_VPNOUT, "target": "DROP", "short": "Quorate VPN service",
                              "description": "The tunnel to your VPN service: nothing comes in through it.",
                              "interfaces": [vpn_out["iface"]], "services": [], "ports": [], "masquerade": True}
        devices = [d for d in vpn_out.get("devices") or [] if contains(["0.0.0.0/0", "::/0"], d)]
        if devices:
            ipsets[IPSET_VPNDEV] = {"name": IPSET_VPNDEV, "type": "hash:ip", "family": "inet",
                                    "short": "Devices that use the VPN", "entries": devices,
                                    "description": "Their internet traffic goes through the VPN service."}
            # The chosen devices may use the tunnel (nobody else may); routing sends them there (table 51820).
            policies[POLICY_VPN_DEV] = {
                "name": POLICY_VPN_DEV, "target": "CONTINUE", "priority": -30,
                "short": "Chosen devices through the VPN",
                "description": "The chosen devices may use the VPN tunnel.",
                "ingress": [main], "egress": [ZONE_VPNOUT],
                "rules": [{"family": "ipv4", "source": {"ipset": IPSET_VPNDEV}, "action": "accept"}]}
            if vpn_out.get("kill_switch") and router:
                # Without router mode the LAN-to-LAN hairpin is refused anyway (no intra-zone forwarding).
                policies[POLICY_KILL] = {
                    "name": POLICY_KILL, "target": "CONTINUE", "priority": -29, "short": "VPN kill switch (devices)",
                    "description": "If the VPN is down, the chosen devices do not fall back to the open internet.",
                    "ingress": [main], "egress": [ZONE_WAN],
                    "rules": [{"family": "ipv4", "source": {"ipset": IPSET_VPNDEV}, "action": "reject"}]}
        endpoints = [a for a in vpn_out.get("endpoint_addresses") or [] if contains(["0.0.0.0/0", "::/0"], a)]
        if vpn_out.get("server") and vpn_out.get("kill_switch") and endpoints:
            port = str(vpn_out.get("endpoint_port") or 51820)
            exits = [ZONE_WAN if router else main]
            rules = [{"family": "ipv6" if ":" in a else "ipv4", "destination": a, "port": f"{port}/udp",
                      "action": "accept"} for a in endpoints]
            for net in _uniq([lan.get("network"), (router or {}).get("lan_network")]):
                if network_of(net):
                    rules.append({"family": "ipv6" if ":" in net else "ipv4", "destination": network_of(net),
                                  "action": "accept"})
            rules.append({"family": "ipv4", "service": "dhcp", "action": "accept"})
            rules.append({"family": "ipv6", "service": "dhcpv6-client", "action": "accept"})
            policies[POLICY_KILLHOST] = {
                "name": POLICY_KILLHOST, "target": "REJECT", "priority": -28, "short": "VPN kill switch (this server)",
                "description": "This server reaches the internet only through the VPN tunnel; the home network "
                               "and the VPN server itself stay reachable.",
                "ingress": ["HOST"], "egress": exits, "rules": rules}
    if dod and choices.get("egress") == "allowlist":
        v4 = [e for e in choices.get("egress_resolved") or [] if ":" not in e]
        v6 = [e for e in choices.get("egress_resolved") or [] if ":" in e]
        ipsets[IPSET_EGRESS4] = {"name": IPSET_EGRESS4, "type": "hash:net", "family": "inet", "entries": v4,
                                 "short": "Update servers (IPv4)",
                                 "description": "Where this server may connect: its update sources, resolved daily."}
        ipsets[IPSET_EGRESS6] = {"name": IPSET_EGRESS6, "type": "hash:net", "family": "inet6", "entries": v6,
                                 "short": "Update servers (IPv6)",
                                 "description": "Where this server may connect: its update sources, resolved daily."}
        rules = [{"family": "ipv4", "destination": {"ipset": IPSET_EGRESS4}, "action": "accept"},
                 {"family": "ipv6", "destination": {"ipset": IPSET_EGRESS6}, "action": "accept"}]
        for net in _uniq([lan.get("network"), (enclave or {}).get("network")] + admin_nets
                         + list(choices.get("egress_local") or [])):
            if network_of(net):
                rules.append({"family": "ipv6" if ":" in net else "ipv4", "destination": network_of(net),
                              "action": "accept"})
        for resolver in choices.get("egress_dns") or []:
            fam = "ipv6" if ":" in resolver else "ipv4"
            rules.append({"family": fam, "destination": resolver, "service": "dns", "action": "accept"})
        for ntp in choices.get("egress_ntp") or []:
            fam = "ipv6" if ":" in ntp else "ipv4"
            rules.append({"family": fam, "destination": ntp, "service": "ntp", "action": "accept"})
        rules.append({"family": "ipv4", "service": "dhcp", "action": "accept"})
        rules.append({"family": "ipv6", "service": "dhcpv6-client", "action": "accept"})
        # Refused connections are logged by firewalld's LogDenied (a catch-all rich rule is not allowed).
        policies[POLICY_EGRESS] = {
            "name": POLICY_EGRESS, "target": "REJECT", "priority": -40, "short": "Outgoing allow-list",
            "description": "This server may only connect to its update sources, its own networks, DNS and time "
                           "servers (NIST SP 800-171 3.1.20, 3.13.6).",
            "ingress": ["HOST"], "egress": ["ANY"], "rules": rules}
    log_denied = choices.get("log_denied") or ("unicast" if dod else "off")
    strict = None
    if firewalld_version >= (2, 3, 0):
        strict = bool(dod)
    guard: dict = {"mode": None, "tcp": []}
    if dod and strict is None:
        guard = {"mode": "all", "tcp": []}        # firewalld < 2.3 (EL 9): no StrictForwardPorts, same effect here
    elif not dod and choices.get("gateway_only"):
        guard = {"mode": "routed", "tcp": sorted(set(int(p) for p in choices.get("guard_ports") or []))}
    default_zone = "drop" if dod else main
    return {"zones": zones, "policies": policies, "ipsets": ipsets, "default_zone": default_zone,
            "main_zone": main, "log_denied": log_denied, "strict_forward_ports": strict, "guard": guard,
            "restricted": restricted, "admin_subnets": admin_nets, "notes": notes,
            "own_services": sorted(s for s in OWN_SERVICES if any(s in z.get("services", []) for z in zones.values()))}


def zone_for(plan: dict, address: str, interface: str | None) -> str:
    """Which zone a packet from `address` arriving on `interface` lands in (sources win over interfaces)."""
    for name, zone in plan["zones"].items():
        if zone.get("sources") and contains(zone["sources"], address):
            return name
    for name, zone in plan["zones"].items():
        if interface and interface in zone.get("interfaces", []):
            return name
    return plan["default_zone"]


def allows(plan: dict, zone: str, service: str) -> bool:
    z = plan["zones"].get(zone)
    if z is None:
        return zone in ("trusted",)          # built-in drop/block/public: no Cockpit in "drop"
    return service in z.get("services", []) or z.get("target") == "ACCEPT"


def lockout(plan: dict, peers: list) -> list[str]:
    """The administrator connections that would be cut off under this plan: peers are (address, interface,
    "cockpit" | "ssh"); the answer lists "address (Control Center)" / "address (SSH)"."""
    out = []
    for peer in peers:
        addr, iface = peer[0], peer[1]
        service = peer[2] if len(peer) > 2 else "cockpit"
        if not allows(plan, zone_for(plan, addr, iface), service):
            out.append(f"{addr} ({'SSH' if service == 'ssh' else 'Control Center'})")
    return out


def guard_nft(guard: dict) -> str | None:
    """The nftables table that keeps Docker-published app ports off the LAN (they bypass firewalld's zones).
    mode "routed": only the listed TCP ports (apps that have an https://<app> name); "all": every published port
    (DOD on firewalld < 2.3, which has no StrictForwardPorts). Traffic from containers and this machine passes."""
    mode = guard.get("mode")
    if not mode or (mode == "routed" and not guard.get("tcp")):
        return None
    lines = ["#!/usr/sbin/nft -f",
             "# Made by Quorate Setup (firewall module): published container ports that the gateway serves are not",
             "# reachable from other machines; open them as https://<app>.<domain> instead. Written on every Apply.",
             "table inet quorate_guard",
             "delete table inet quorate_guard",
             "table inet quorate_guard {"]
    if mode == "routed":
        ports = ", ".join(str(p) for p in guard["tcp"])
        lines += [f"    set app_ports {{ type inet_service; elements = {{ {ports} }} }}",
                  "    chain forward {",
                  "        type filter hook forward priority filter - 10; policy accept;",
                  '        iifname { "lo", "docker0" } accept',
                  '        iifname "br-*" accept',
                  "        meta l4proto tcp ct status dnat ct original proto-dst @app_ports counter "
                  "reject with tcp reset",
                  "    }"]
    else:
        lines += ["    chain forward {",
                  "        type filter hook forward priority filter - 10; policy accept;",
                  '        iifname { "lo", "docker0" } accept',
                  '        iifname "br-*" accept',
                  "        ct status dnat counter drop",
                  "    }"]
    lines.append("}")
    return "\n".join(lines) + "\n"


def firewall_controls(plan: dict | None, choices: dict, facts: dict) -> list[dict]:
    """NIST SP 800-171 r2 controls this module helps with, each {"id", "state": met|partial|not_met, "evidence"}.
    facts: {"enabled", "firewalld_running", "nist", "enclave", "egress_entries"}."""
    def c(cid: str, state: str, evidence: str) -> dict:
        return {"id": cid, "state": state, "evidence": evidence}

    if not facts.get("enabled") or plan is None:
        return [c("3.13.1", "not_met", "Quorate's firewall set-up is off; firewalld keeps the installer's zones."),
                c("3.13.6", "not_met", "No default-deny allow list is managed by Quorate."),
                c("3.4.7", "not_met", "Ports are not limited to what the chosen services need.")]
    running = facts.get("firewalld_running", True)
    nist = facts.get("nist", True)
    main = plan["zones"].get(plan["main_zone"], {})
    allowed = ", ".join(main.get("services", []) + main.get("ports", [])) or "nothing"
    zones = "; ".join(f"{n}: {', '.join(z.get('interfaces', []) + z.get('sources', [])) or '-'} "
                      f"({z.get('target')})" for n, z in plan["zones"].items())
    out = []
    state = "met" if running and nist and plan["default_zone"] == "drop" else ("partial" if running else "not_met")
    out.append(c("3.13.1", state, f"firewalld {'running' if running else 'NOT running'}; default zone "
                 f"{plan['default_zone']}; zones {zones}."))
    deny = all(z.get("target") in ("DROP", "%%REJECT%%") for z in plan["zones"].values() if z["name"] != ZONE_VPNOUT)
    out.append(c("3.13.6", "met" if running and deny and nist else "partial",
                 f"Inbound default-deny (zone targets DROP), permitted by exception: {allowed}."
                 + (" Outgoing connections limited to an allow list." if plan["policies"].get(POLICY_EGRESS) else
                    " Outgoing connections are not limited.")))
    out.append(c("3.4.7", "met" if running else "partial",
                 f"Only the services of enabled Quorate modules are open: {allowed}."))
    if plan["restricted"]:
        out.append(c("3.13.3", "met", "Cockpit and SSH answer only from the administrator networks "
                     f"{', '.join(plan['admin_subnets'])} (zone {ZONE_ADMIN})."))
    else:
        out.append(c("3.13.3", "not_met", "Cockpit and SSH answer from the whole site network: set administrator "
                     "networks to separate management."))
    log = plan.get("log_denied", "off")
    out.append(c("3.14.6", "partial" if log != "off" else "not_met",
                 f"Denied packets are logged (firewalld LogDenied={log}) to the system journal; reviewing them is "
                 "the organisation's." if log != "off" else "Denied packets are not logged."))
    out.append(c("3.3.1", "partial" if log != "off" else "not_met",
                 "Firewall denials are recorded in the journal (kernel log); retention is set by the audit "
                 "settings (compliance)." if log != "off" else "Firewall denials are not recorded."))
    if plan["policies"].get(POLICY_EGRESS):
        n = facts.get("egress_entries", 0)
        out.append(c("3.1.20", "met" if n else "partial",
                     f"This server connects out only to {n} update address{'es' if n != 1 else ''} "
                     f"({', '.join(choices.get('egress_allow') or []) or 'none listed'}), its own networks, DNS and "
                     "NTP; containers are not covered by this list." if n else
                     "The outgoing allow list is on but empty: nothing outside the site is reachable."))
    else:
        out.append(c("3.1.20", "not_met", "Outgoing connections to external systems are not limited."))
    if facts.get("enclave"):
        out.append(c("3.1.3", "partial", f"CUI services answer only on the enclave VLAN {facts['enclave']} "
                     f"({ZONE_CUI}); the untagged network gets none. Who may join the VLAN is the organisation's."))
    else:
        out.append(c("3.1.3", "partial", "CUI services answer only in the CUI zone; no separate enclave VLAN."))
    return out


# --------------------------------------------------------------------------------------------- DNS
def routes_of(doc: Any) -> list[dict]:
    if not isinstance(doc, dict):
        return []
    return [r for r in doc.get("routes") or [] if isinstance(r, dict) and r.get("host")]


def dns_records(routes_doc: Any, address: str | None, *, hostname: str, domain: str,
                extra: Iterable[dict] = ()) -> list[dict]:
    """A record for every gateway route (and the domain itself, this server's own name) pointing at `address`,
    plus the person's own records [{"name", "address"}]. [{"name", "address", "source"}], sorted by name."""
    out: dict[str, dict] = {}
    if address:
        for name, source in ((domain, "server"), (f"{hostname}.{domain}", "server")):
            out[name] = {"name": name, "address": address, "source": source}
        for route in routes_of(routes_doc):
            host = str(route["host"]).lower().rstrip(".")
            if host == domain or host.endswith("." + domain) or any(
                    host.endswith("." + d) for d in (routes_doc.get("domains") or [])):
                out[host] = {"name": host, "address": address, "source": route.get("module") or "gateway"}
    for rec in extra:
        name = str(rec.get("name") or "").strip().lower().rstrip(".")
        try:
            addr = str(ipaddress.ip_address(str(rec.get("address") or "").strip()))
        except ValueError:
            continue
        if not name:
            continue
        if "." not in name:
            name = f"{name}.{domain}"
        out[name] = {"name": name, "address": addr, "source": "you"}
    return [out[k] for k in sorted(out)]


def _rr(name: str, address: str) -> str:
    return f"{name}. {'AAAA' if ':' in address else 'A'} {address}"


def unbound_conf(records: list[dict], *, domain: str, listen: list[str], access: list[str],
                 forwarders: list[str], dnssec: bool, tls_forward: bool = False) -> str:
    """/etc/unbound/conf.d/quorate.conf: answers the app names on the LAN, forwards the rest. Uses the system
    OpenSSL (FIPS provider in FIPS mode) for DNSSEC and DNS over TLS."""
    lines = ["# Made by Quorate Setup (network module): the site's DNS answers for the app names. Written again on",
             "# every Apply and whenever /etc/quorate/routes.json changes.", "server:"]
    for addr in _uniq(listen):
        lines.append(f"    interface: {addr}")
    lines.append("    port: 53")
    lines.append("    access-control: 127.0.0.0/8 allow")
    lines.append("    access-control: ::1/128 allow")
    for net in _uniq(access):
        lines.append(f"    access-control: {net} allow")
    lines += ["    hide-identity: yes", "    hide-version: yes", "    qname-minimisation: yes",
              "    harden-glue: yes", "    harden-dnssec-stripped: yes", "    use-caps-for-id: no",
              f"    private-domain: \"{domain}\"",
              f"    domain-insecure: \"{domain}\"",
              f"    local-zone: \"{domain}.\" static"]
    if not dnssec:
        lines.append("    module-config: \"iterator\"")
    for rec in records:
        if rec["name"] == domain or rec["name"].endswith("." + domain):
            lines.append(f"    local-data: \"{_rr(rec['name'], rec['address'])}\"")
            lines.append(f"    local-data-ptr: \"{rec['address']} {rec['name']}\"")
    others = [r for r in records if not (r["name"] == domain or r["name"].endswith("." + domain))]
    for rec in others:
        lines.append(f"    local-zone: \"{rec['name']}.\" redirect")
        lines.append(f"    local-data: \"{_rr(rec['name'], rec['address'])}\"")
    if tls_forward:
        lines.append("    tls-cert-bundle: /etc/pki/tls/certs/ca-bundle.crt")
    if forwarders:
        lines += ["", "forward-zone:", '    name: "."']
        if tls_forward:
            lines.append("    forward-tls-upstream: yes")
        for f in _uniq(forwarders):
            lines.append(f"    forward-addr: {f}{'@853' if tls_forward else ''}")
    return "\n".join(lines) + "\n"


def adguard_rewrites(records: list[dict]) -> list[dict]:
    return [{"domain": r["name"], "answer": r["address"]} for r in records]


def headscale_records(records: list[dict], address: str | None) -> list[dict]:
    """Headscale's extra_records file: the app names answer with this server's tailnet address."""
    if not address:
        return []
    return [{"name": r["name"], "type": "AAAA" if ":" in address else "A", "value": address}
            for r in records if r.get("source") != "you"]


# --------------------------------------------------------------------------------------------- DHCP (dnsmasq)
def dhcp_range(text: str, network: str) -> tuple[str, str]:
    """'192.168.1.100-192.168.1.199' (or '100-199' inside the network) -> both ends, checked to be inside it."""
    net = ipaddress.ip_network(network, strict=False)
    raw = (text or "").replace(" ", "")
    if not raw:
        hosts = list(net.hosts()) if net.num_addresses <= 65536 else []
        if len(hosts) < 20:
            raise ValueError("the network is too small for a DHCP range")
        start = hosts[len(hosts) // 2]
        end = hosts[min(len(hosts) - 2, len(hosts) // 2 + 99)]
        return str(start), str(end)
    lo, sep, hi = raw.partition("-")
    if not sep:
        raise ValueError("write the range as first-last, e.g. 192.168.1.100-192.168.1.199")

    def full(part: str) -> ipaddress.IPv4Address:
        if part.isdigit() and isinstance(net, ipaddress.IPv4Network):
            base = int(net.network_address)
            return ipaddress.IPv4Address((base & ~0xFF) | int(part)) if int(part) < 256 else ipaddress.IPv4Address(0)
        return ipaddress.ip_address(part)  # type: ignore[return-value]

    a, b = full(lo), full(hi)
    if a not in net or b not in net or int(a) > int(b):
        raise ValueError(f"the range must be inside {net} and go up")
    return str(a), str(b)


MAC = re.compile(r"^([0-9a-f]{2}[:-]){5}[0-9a-f]{2}$", re.I)


def dnsmasq_conf(*, interface: str, start: str, end: str, network: str, router: str, dns: str, domain: str,
                 reservations: list[dict], lease_hours: int = 12, ra: bool = False) -> str:
    """/etc/quorate/dhcp/dnsmasq.conf for quorate-dhcp.service: DHCP only (port=0: AdGuard Home or unbound answer
    DNS), on one interface, with the reservations."""
    net = ipaddress.ip_network(network, strict=False)
    lines = ["# Made by Quorate Setup (network module): this server hands out addresses on " + interface + ".",
             "# Written again on every Apply; change the range and reservations in the Control Center.",
             "port=0", f"interface={interface}", "bind-dynamic", "except-interface=lo", "dhcp-authoritative",
             "dhcp-leasefile=/var/lib/dnsmasq/quorate.leases", "log-dhcp",
             f"dhcp-range={start},{end},{net.netmask},{int(lease_hours)}h",
             f"dhcp-option=option:router,{router}", f"dhcp-option=option:dns-server,{dns}",
             f"dhcp-option=option:domain-name,{domain}", f"domain={domain}"]
    if ra:
        lines += ["enable-ra", f"dhcp-range=::,constructor:{interface},ra-stateless,ra-names"]
    for res in reservations:
        mac = str(res.get("mac") or "").lower().replace("-", ":")
        if not MAC.match(mac):
            continue
        try:
            addr = ipaddress.ip_address(str(res.get("address") or ""))
        except ValueError:
            continue
        if addr not in net:
            continue
        name = re.sub(r"[^a-z0-9-]", "-", str(res.get("name") or "").lower()).strip("-")[:63]
        lines.append(f"dhcp-host={mac},{addr}" + (f",{name}" if name else ""))
    return "\n".join(lines) + "\n"


def parse_leases(text: str) -> list[dict]:
    """dnsmasq lease file lines: '<expiry> <mac> <ip> <hostname> <client-id>'."""
    out = []
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) >= 4 and MAC.match(parts[1]):
            out.append({"expires": int(parts[0]) if parts[0].isdigit() else 0, "mac": parts[1].lower(),
                        "address": parts[2], "name": "" if parts[3] == "*" else parts[3]})
    return out


# --------------------------------------------------------------------------------------------- VPN egress
def parse_wireguard(text: str) -> dict:
    """What a WireGuard file (from a VPN service) says, without its keys: {"address": [...], "dns": [...],
    "endpoint", "allowed_ips": [...], "full_tunnel"}. ValueError with plain words when it is not usable."""
    section = None
    seen: dict[str, dict[str, str]] = {"interface": {}, "peer": {}}
    peers = 0
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            if section == "peer":
                peers += 1
            if section not in seen:
                raise ValueError(f"unknown section [{line[1:-1]}]")
            continue
        if "=" not in line or section is None:
            raise ValueError("this is not a WireGuard configuration file")
        key, value = (x.strip() for x in line.split("=", 1))
        seen[section][key.lower()] = value
    iface, peer = seen["interface"], seen["peer"]
    if "privatekey" not in iface:
        raise ValueError("the file has no PrivateKey (download the full WireGuard file from your VPN service)")
    if peers != 1:
        raise ValueError("the file must have exactly one [Peer] (one VPN server)")
    if "publickey" not in peer or "endpoint" not in peer:
        raise ValueError("the [Peer] needs a PublicKey and an Endpoint")
    key = re.compile(r"^[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]=$")
    if not key.match(iface["privatekey"]) or not key.match(peer["publickey"]):
        raise ValueError("a key in the file is not a WireGuard key")
    addresses = [a.strip() for a in iface.get("address", "").split(",") if a.strip()]
    for a in addresses:
        try:
            ipaddress.ip_interface(a)
        except ValueError:
            raise ValueError(f"Address {a!r} is not an address") from None
    if not addresses:
        raise ValueError("the [Interface] needs an Address")
    allowed = [a.strip() for a in peer.get("allowedips", "").split(",") if a.strip()]
    endpoint = peer["endpoint"]
    if not re.match(r"^(\[[0-9a-fA-F:]+\]|[A-Za-z0-9.-]+):\d{1,5}$", endpoint):
        raise ValueError("Endpoint must be host:port")
    return {"address": addresses, "dns": [d.strip() for d in iface.get("dns", "").split(",") if d.strip()],
            "endpoint": endpoint, "allowed_ips": allowed,
            "full_tunnel": any(a in ("0.0.0.0/0", "::/0") for a in allowed)}


# --------------------------------------------------------------------------------------------- IPsec (libreswan)
IKE_FIPS = "aes256-sha2_384;dh20,aes128-sha2_256;dh19"     # AES + SHA-2 + ECP-384/256: FIPS-approved
ESP_FIPS = "aes256_gcm16,aes128_gcm16"


def libreswan_conf(*, server_id: str, server_cert: str, pool: str, dns: list[str], domain: str,
                   cui_networks: list[str], listen: str | None = None) -> str:
    """/etc/ipsec.d/quorate.conf: IKEv2 road warriors with certificates from this server's CA, FIPS-approved
    algorithms only, every device's traffic through the tunnel (no split tunnelling, 3.13.7)."""
    net = ipaddress.ip_network(pool, strict=False)
    hosts = list(net.hosts())
    lines = ["# Made by Quorate Setup (remote-access module): remote access for CUI over IPsec (IKEv2, FIPS).",
             "# Written again on every Apply. Devices get certificates from this server's CA (Devices page).",
             "conn quorate-rw",
             "    ikev2=insist",
             "    keyexchange=ikev2",
             f"    left={listen or '%defaultroute'}",
             f"    leftid=@{server_id}",
             f"    leftcert={server_cert}",
             "    leftsendcert=always",
             # 3.13.7: offer only "everything" and refuse narrower selectors from the device.
             "    leftsubnet=0.0.0.0/0",
             "    narrowing=no",
             "    right=%any",
             "    rightid=%fromcert",
             "    rightca=%same",
             f"    rightaddresspool={hosts[9] if len(hosts) > 20 else hosts[0]}-{hosts[-1]}",
             "    authby=ecdsa",
             "    leftauth=ecdsa",
             "    rightauth=ecdsa",
             f"    modecfgdns={','.join(dns)}" if dns else "    # no DNS server to hand out",
             f"    modecfgdomains={domain}",
             f"    ike={IKE_FIPS}",
             f"    esp={ESP_FIPS}",
             "    pfs=yes",
             "    ikelifetime=8h",
             "    salifetime=1h",
             "    dpddelay=30s",
             "    dpdtimeout=120s",
             "    dpdaction=clear",
             "    fragmentation=yes",
             "    mobike=yes",
             "    auto=add",
             "    rekey=no"]
    return "\n".join(l for l in lines if l) + "\n" + (
        "# CUI networks reachable through the tunnel: " + ", ".join(cui_networks) + "\n" if cui_networks else "")


def ipsec_profile_sswan(*, name: str, server: str, server_id: str, p12_b64: str, remote_id: str) -> str:
    """A strongSwan app profile (Android) for one device. Contains its PKCS#12 (protected by a one-time password)."""
    return json.dumps({"uuid": "", "name": f"Quorate ({name})", "type": "ikev2-cert",
                       "remote": {"addr": server, "id": server_id, "cert": None},
                       "local": {"id": remote_id, "p12": p12_b64},
                       "ike-proposal": "aes256-sha384-ecp384", "esp-proposal": "aes256gcm16",
                       "split-tunneling": {"block-ipv4": False, "block-ipv6": True}}, indent=2) + "\n"


def ipsec_profile_apple(*, name: str, server: str, server_id: str, p12_b64: str, remote_id: str,
                        uid: str) -> str:
    """An Apple configuration profile (iPhone, iPad, Mac): IKEv2 with the device certificate, everything through
    the tunnel, FIPS-approved algorithms."""
    def esc(v: str) -> str:
        return escape(v)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>PayloadDisplayName</key><string>Quorate VPN ({esc(name)})</string>
  <key>PayloadIdentifier</key><string>quorate.vpn.{esc(uid)}</string>
  <key>PayloadUUID</key><string>{esc(uid)}</string>
  <key>PayloadType</key><string>Configuration</string><key>PayloadVersion</key><integer>1</integer>
  <key>PayloadContent</key><array>
    <dict>
      <key>PayloadType</key><string>com.apple.security.pkcs12</string>
      <key>PayloadIdentifier</key><string>quorate.vpn.{esc(uid)}.cert</string>
      <key>PayloadUUID</key><string>{esc(uid)}-c</string><key>PayloadVersion</key><integer>1</integer>
      <key>PayloadContent</key><data>{p12_b64}</data>
    </dict>
    <dict>
      <key>PayloadType</key><string>com.apple.vpn.managed</string>
      <key>PayloadIdentifier</key><string>quorate.vpn.{esc(uid)}.vpn</string>
      <key>PayloadUUID</key><string>{esc(uid)}-v</string><key>PayloadVersion</key><integer>1</integer>
      <key>UserDefinedName</key><string>Quorate</string><key>VPNType</key><string>IKEv2</string>
      <key>IKEv2</key><dict>
        <key>RemoteAddress</key><string>{esc(server)}</string>
        <key>RemoteIdentifier</key><string>{esc(server_id)}</string>
        <key>LocalIdentifier</key><string>{esc(remote_id)}</string>
        <key>AuthenticationMethod</key><string>Certificate</string>
        <key>CertificateType</key><string>ECDSA384</string>
        <key>PayloadCertificateUUID</key><string>{esc(uid)}-c</string>
        <key>ExtendedAuthEnabled</key><integer>0</integer>
        <key>IncludeAllNetworks</key><integer>1</integer>
        <key>EnablePFS</key><integer>1</integer>
        <key>IKESecurityAssociationParameters</key><dict>
          <key>EncryptionAlgorithm</key><string>AES-256-GCM</string><key>IntegrityAlgorithm</key><string>SHA2-384</string>
          <key>DiffieHellmanGroup</key><integer>20</integer></dict>
        <key>ChildSecurityAssociationParameters</key><dict>
          <key>EncryptionAlgorithm</key><string>AES-256-GCM</string><key>IntegrityAlgorithm</key><string>SHA2-384</string>
          <key>DiffieHellmanGroup</key><integer>20</integer></dict>
      </dict>
    </dict>
  </array>
</dict></plist>
"""


def parse_trafficstatus(text: str) -> list[dict]:
    """`ipsec trafficstatus` lines: '006 #3: "quorate-rw"[1] 203.0.113.7, type=ESP, ..., id='CN=...',
    lease=10.250.0.10/32'."""
    out = []
    for line in (text or "").splitlines():
        m = re.search(r'"([^"]+)"(?:\[\d+\])?\s+([0-9a-fA-F.:]+).*?id=\'([^\']*)\'(?:.*?lease=([0-9a-fA-F.:]+))?',
                      line)
        if m:
            out.append({"conn": m.group(1), "peer": m.group(2), "id": m.group(3), "lease": m.group(4) or ""})
    return out


# --------------------------------------------------------------------------------------------- Headscale
def headscale_config(*, server_url: str, listen_port: int, base_domain: str, nameservers: list[str],
                     split: dict[str, list[str]], derp: str, derp_ipv4: str | None, oidc: dict | None,
                     records_path: str = "/var/lib/headscale/extra-records.json") -> str:
    """/srv/appdata/headscale/config/config.yaml (JSON is valid YAML: no YAML library needed on the server).
    derp: "public" (Tailscale's relays) | "embedded" (this server relays, STUN on 3478/udp) | "both"."""
    cfg: dict[str, Any] = {
        "server_url": server_url,
        "listen_addr": f"0.0.0.0:{listen_port}",
        "metrics_listen_addr": "",
        "grpc_listen_addr": "127.0.0.1:50443",
        "grpc_allow_insecure": False,
        "trusted_proxies": ["127.0.0.1/32", "::1/128", "172.16.0.0/12"],
        "noise": {"private_key_path": "/var/lib/headscale/noise_private.key"},
        "prefixes": {"v4": "100.64.0.0/10", "v6": "fd7a:115c:a1e0::/48", "allocation": "sequential"},
        "derp": {
            "server": {"enabled": derp in ("embedded", "both"), "region_id": 999, "region_code": "quorate",
                       "region_name": "Quorate (this server)", "verify_clients": True,
                       "stun_listen_addr": "0.0.0.0:3478",
                       "private_key_path": "/var/lib/headscale/derp_server_private.key",
                       "automatically_add_embedded_derp_region": True},
            "urls": ["https://controlplane.tailscale.com/derpmap/default"] if derp in ("public", "both") else [],
            "paths": [], "auto_update_enabled": derp in ("public", "both"), "update_frequency": "3h"},
        "disable_check_updates": True,
        "node": {"expiry": 0, "ephemeral": {"inactivity_timeout": "30m"}},
        "database": {"type": "sqlite", "sqlite": {"path": "/var/lib/headscale/db.sqlite", "write_ahead_log": True}},
        "tls_cert_path": "", "tls_key_path": "",
        "log": {"level": "info", "format": "text"},
        "policy": {"mode": "database", "path": ""},
        "dns": {"magic_dns": True, "base_domain": base_domain, "override_local_dns": True,
                "nameservers": {"global": nameservers, "split": split}, "search_domains": [],
                "extra_records_path": records_path},
        "unix_socket": "/var/run/headscale/headscale.sock",
        "unix_socket_permission": "0770",
        "logtail": {"enabled": False},
        "taildrop": {"enabled": True},
    }
    if derp_ipv4 and derp in ("embedded", "both"):
        cfg["derp"]["server"]["ipv4"] = derp_ipv4
    if oidc:
        cfg["oidc"] = {"only_start_if_oidc_is_available": False, "issuer": oidc["issuer"],
                       "client_id": oidc["client_id"], "client_secret_path": oidc["secret_path"],
                       "scope": ["openid", "profile", "email", "groups"], "email_verified_required": False,
                       "pkce": {"enabled": True, "method": "S256"}}
    return ("# Made by Quorate Setup (remote-access module). Written again on every Apply: change it in the "
            "Control Center.\n" + json.dumps(cfg, indent=2) + "\n")


def _js(text: str) -> Any:
    try:
        return json.loads(text or "null")
    except ValueError:
        return None


def parse_headscale_nodes(text: str) -> list[dict]:
    """`headscale nodes list -o json` (snake_case or camelCase field names) -> [{id, name, user, addresses,
    online, last_seen}]."""
    data = _js(text)
    if isinstance(data, dict):
        data = data.get("nodes") or []
    out = []
    for n in data or []:
        if not isinstance(n, dict):
            continue
        user = n.get("user") or {}
        out.append({"id": str(n.get("id", "")),
                    "name": n.get("given_name") or n.get("givenName") or n.get("name") or "",
                    "hostname": n.get("name") or "",
                    "user": user.get("name") if isinstance(user, dict) else str(user or ""),
                    "addresses": n.get("ip_addresses") or n.get("ipAddresses") or [],
                    "online": bool(n.get("online")),
                    "last_seen": _ts(n.get("last_seen") or n.get("lastSeen")),
                    "key_id": str((n.get("pre_auth_key") or n.get("preAuthKey") or {}).get("id", ""))})
    return out


def _ts(value: Any) -> str | None:
    if isinstance(value, dict) and "seconds" in value:
        import time
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(value["seconds"])))
    return str(value) if value else None


# --------------------------------------------------------------------------------------------- devices
KINDS = ("phone", "laptop", "tv", "server", "other")


def guess_kind(os_name: str, hostname: str = "") -> str:
    text = f"{os_name} {hostname}".lower()
    if any(k in text for k in ("ios", "iphone", "android", "pixel", "galaxy")):
        return "phone"
    if any(k in text for k in ("tvos", "appletv", "shield", "tv")):
        return "tv"
    if any(k in text for k in ("macos", "windows", "laptop", "macbook", "thinkpad")):
        return "laptop"
    if "linux" in text:
        return "server"
    return "other"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def tailscale_devices(doc: Any, registry: list[dict]) -> list[dict]:
    """The tailnet's other devices from `tailscale status --json` (Peer), owners from its User map."""
    if not isinstance(doc, dict):
        return []
    users = {str(k): v for k, v in (doc.get("User") or {}).items()}
    out = []
    for peer in (doc.get("Peer") or {}).values():
        host = peer.get("HostName") or (peer.get("DNSName") or "").split(".")[0]
        reg = next((r for r in registry if r.get("via") == "tailscale" and slug(r.get("name", "")) == slug(host)),
                   None)
        user = users.get(str(peer.get("UserID")), {})
        out.append({"id": f"ts:{peer.get('ID') or peer.get('PublicKey', '')[:16]}",
                    "name": (reg or {}).get("name") or host,
                    "owner": (reg or {}).get("owner") or (user.get("LoginName") or "").split("@")[0],
                    "kind": (reg or {}).get("kind") or guess_kind(peer.get("OS", ""), host),
                    "address": (peer.get("TailscaleIPs") or [""])[0], "online": bool(peer.get("Online")),
                    "last_seen": peer.get("LastSeen") if not peer.get("Online") else None, "via": "tailscale"})
    return out


def merge_devices(*, registry: list[dict], tailscale: list[dict], headscale: list[dict], ipsec: list[dict],
                  leases: list[dict], reservations: list[dict], now: float) -> list[dict]:
    """Every device, blueprint 3.9a: {id, name, owner, kind, address, online, last_seen, via}."""
    out: list[dict] = list(tailscale)
    hs_by_key = {n["key_id"]: n for n in headscale if n.get("key_id")}
    claimed: set[str] = set()
    for reg in registry:
        via = reg.get("via")
        if via == "headscale":
            node = hs_by_key.get(str(reg.get("key_id") or "")) or next(
                (n for n in headscale if n["id"] == str(reg.get("node_id") or "")), None)
            if node:
                claimed.add(node["id"])
            out.append({"id": f"hs:{node['id']}" if node else reg["id"], "name": reg.get("name", ""),
                        "owner": reg.get("owner", ""), "kind": reg.get("kind", "other"),
                        "address": (node or {}).get("addresses", [""])[0] if node and node.get("addresses") else "",
                        "online": bool(node and node["online"]),
                        "last_seen": (node or {}).get("last_seen"), "via": "headscale",
                        **({} if node else {"pending": True, "expires_at": reg.get("expires_at")})})
        elif via == "ipsec":
            live = next((t for t in ipsec if reg.get("remote_id") and reg["remote_id"] in t.get("id", "")), None)
            out.append({"id": reg["id"], "name": reg.get("name", ""), "owner": reg.get("owner", ""),
                        "kind": reg.get("kind", "other"), "address": (live or {}).get("lease") or "",
                        "online": live is not None, "last_seen": reg.get("last_seen"), "via": "ipsec",
                        **({"revoked": True} if reg.get("revoked") else {})})
        elif via == "tailscale" and not any(d["via"] == "tailscale" and slug(d["name"]) == slug(reg.get("name", ""))
                                            for d in tailscale):
            out.append({"id": reg["id"], "name": reg.get("name", ""), "owner": reg.get("owner", ""),
                        "kind": reg.get("kind", "other"), "address": "", "online": False, "last_seen": None,
                        "via": "tailscale", "pending": True})
    for node in headscale:
        if node["id"] in claimed:
            continue
        out.append({"id": f"hs:{node['id']}", "name": node["name"], "owner": node.get("user", ""),
                    "kind": guess_kind("", node.get("hostname", "")),
                    "address": (node.get("addresses") or [""])[0], "online": node["online"],
                    "last_seen": node.get("last_seen"), "via": "headscale"})
    by_mac = {lease["mac"]: lease for lease in leases}
    for res in reservations:
        mac = str(res.get("mac") or "").lower().replace("-", ":")
        lease = by_mac.pop(mac, None)
        out.append({"id": f"lan:{mac}", "name": res.get("name") or mac, "owner": res.get("owner", ""),
                    "kind": res.get("kind") or "other", "address": res.get("address", ""),
                    "online": bool(lease and lease["expires"] > now), "last_seen": None, "via": "lan"})
    for mac, lease in by_mac.items():
        if lease["expires"] and lease["expires"] < now:
            continue
        out.append({"id": f"lan:{mac}", "name": lease["name"] or mac, "owner": "", "kind": "other",
                    "address": lease["address"], "online": True, "last_seen": None, "via": "lan"})
    return out
