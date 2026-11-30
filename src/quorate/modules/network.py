"""Network (S1): how this server sits on the network, and the names of its apps.

* Address: keep what the installer set, automatic (DHCP) or a fixed address (NetworkManager, nmcli).
* DNS for the LAN with a record for every route in /etc/quorate/routes.json (<route>.<domain> -> this server):
  consumer editions use AdGuard Home (the `network` stack, its page only through the gateway); DOD editions use
  the base system's unbound (system OpenSSL, so its DNSSEC and DNS-over-TLS use the FIPS provider). A systemd path
  unit keeps the names in step whenever the gateway's routes change.
* Optional: a DHCP server (dnsmasq, DHCP only) with reservations; router mode (two network ports: internet side and
  home side, address translation, DHCP on the home side, IPv6 off or passed through); VPN egress for consumer
  editions (a commercial VPN's WireGuard file: this server and/or chosen devices go through it, with a kill switch).

Anything that can cut this server off (a new address, router mode, VPN egress for the server) waits for the
administrator's browser to confirm and is undone by itself otherwise (quorate.modules._safechange).
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import time
from typing import Any

from quorate import paths
from quorate.module import Module, SetupError
from quorate.modules import _netlib as nl
from quorate.modules._safechange import SafeChange
from quorate.net import lan
from quorate.schema import field, info, option, warning

DHCP_DIR = f"{paths.ETC}/dhcp"
DHCP_CONF = f"{DHCP_DIR}/dnsmasq.conf"
DHCP_UNIT = "quorate-dhcp.service"
DHCP_UNIT_PATH = f"/etc/systemd/system/{DHCP_UNIT}"
LEASES = "/var/lib/dnsmasq/quorate.leases"
UNBOUND_CONF = "/etc/unbound/conf.d/quorate.conf"
RESOLVED_DROPIN = "/etc/systemd/resolved.conf.d/91-quorate-dns.conf"
SYNC_PATH_UNIT = "quorate-dns-sync.path"
SYNC_SERVICE = "quorate-dns-sync.service"
ROUTER_SYSCTL = "/etc/sysctl.d/90-quorate-router.conf"
DOCKER_DAEMON = "/etc/docker/daemon.json"
ADGUARD_CONF = f"{paths.APPDATA}/adguardhome/conf/AdGuardHome.yaml"
ADGUARD_API = "http://127.0.0.1:3080"
ADGUARD_SECRET = "network.adguard-admin"
HEADSCALE_RECORDS = f"{paths.APPDATA}/headscale/extra-records.json"
VPN_IMPORT = f"{paths.RUN_DIR}/{nl.VPN_CON}.conf"
CONFIRM_SECONDS = 180
DEFAULT_ROUTER_LAN = "192.168.50.1/24"
FW_GLOBS = [f"/etc/firewalld/{k}/quorate-*.xml" for k in ("zones", "policies", "ipsets")]


# ----------------------------------------------------------------------------------------------- what is there
# Interfaces other software makes, never a port to the internet or to your devices: Docker's bridges (docker0,
# br-<12 hex> per Compose network) and veths, Tailscale, libvirt, Podman/CNI, VM taps. Without this, a server with
# Docker offered docker0 as the default "Port to your devices" in router mode (Master r5 rehearsal,
# 30 Nov 2026), and counted it as a second port.
VIRTUAL_PORT = re.compile(r"^(docker\d*|br-[0-9a-f]{12}|veth\S*|tailscale\d*|virbr\d+(-nic)?|vnet\d+|tap\d+|podman\d+|"
                          r"cni\d+|cni-podman\d+|flannel\S*|cali\S*)$")


def real_port(name: str, kind: str = "") -> bool:
    return bool(name) and name != "lo" and kind not in ("tun", "loopback") and not VIRTUAL_PORT.match(name)


def interfaces(ctx: Any) -> list[dict]:
    """[{"name", "type", "state", "connection", "mac", "addresses": ["192.168.1.10/24"]}] for real network ports
    (NetworkManager's view, addresses from `ip -j addr`; Docker's, Tailscale's and other software's interfaces left
    out: real_port)."""
    from quorate.modules.firewall import devices
    try:
        addrs = json.loads(ctx.run(["ip", "-j", "addr", "show"], check=False, timeout=10).stdout or "[]")
    except ValueError:
        addrs = []
    by_name = {a.get("ifname"): a for a in addrs if isinstance(a, dict)}
    out = []
    for dev in devices(ctx):
        if not real_port(dev["name"], dev.get("type", "")):
            continue
        a = by_name.get(dev["name"], {})
        out.append({**dev, "mac": a.get("address", ""),
                    "addresses": [f"{i['local']}/{i['prefixlen']}" for i in a.get("addr_info", [])
                                  if i.get("scope") == "global"]})
    if not out:
        for name, a in by_name.items():
            if a.get("link_type") == "ether" and real_port(str(name or "")):
                out.append({"name": name, "type": "ethernet", "state": a.get("operstate", "").lower(),
                            "connection": "", "mac": a.get("address", ""),
                            "addresses": [f"{i['local']}/{i['prefixlen']}" for i in a.get("addr_info", [])
                                          if i.get("scope") == "global"]})
    return out


def resolvers(ctx: Any) -> list[str]:
    from quorate.modules.firewall import Firewall
    return Firewall.resolvers(ctx)


def connection_of(ctx: Any, device: str) -> str | None:
    out = (ctx.run(["nmcli", "-g", "GENERAL.CONNECTION", "device", "show", device], check=False).stdout or "").strip()
    return out if out and out != "--" else None


def nm_get(ctx: Any, con: str, prop: str) -> str:
    return (ctx.run(["nmcli", "-g", prop, "connection", "show", con], check=False).stdout or "").strip()


def curl_config(url: str, *, auth: tuple[str, str] | None = None, method: str = "GET", data: Any = None,
                retry: int = 0) -> str:
    """A curl config for stdin (`curl -K -`): the password never appears on a command line."""
    def q(v: str) -> str:
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    lines = [f"url = {q(url)}", "silent", "show-error", "fail", "max-time = 20"]
    if retry:
        lines += [f"retry = {retry}", "retry-connrefused", "retry-delay = 1"]
    if auth:
        lines.append(f"user = {q(auth[0] + ':' + auth[1])}")
    if method != "GET":
        lines.append(f"request = {method}")
    if data is not None:
        lines += ['header = "Content-Type: application/json"', f"data = {q(json.dumps(data))}"]
    return "\n".join(lines) + "\n"


class Network(Module):
    id = "network"
    title = "Network"
    summary = "This server's address, names for its apps on your network and, if you want, routing."
    group = "Connect"
    order = 35
    optional = True
    default_enabled = True          # consumer: AdGuard Home and the app names, as Quorate 1 (DOD: off, see schema)

    # ------------------------------------------------------------------------------------------------ the form
    def schema(self, ctx):
        dod = ctx.is_dod
        net = lan(ctx)
        ports = interfaces(ctx)
        names = [option(p["name"], f"{p['name']} ({', '.join(p['addresses']) or p['state'] or 'no address'})")
                 for p in ports] or [option(net.get("interface") or "eth0", net.get("interface") or "eth0")]
        current = next((a for p in ports for a in p["addresses"] if p["name"] == net.get("interface")), None)
        if current is None and net.get("address") and net.get("network"):
            current = f"{net['address']}/{net['network'].split('/')[1]}"
        f: list[dict] = [
            field("mode", "select", "How this server gets its address", default="keep", options=[
                option("keep", "Leave it as it is", help="What the installer (or Cockpit) set."),
                option("dhcp", "Automatic (DHCP)", help="Your router gives it an address; reserve one there."),
                option("static", "Fixed address", help="Always the same address, set here.")]),
            field("interface", "select", "Network port", default=net.get("interface") or "", options=names,
                  strict=False, when={"key": "mode", "in": ["dhcp", "static"]}),
            field("address", "cidr", "Address", required=True, default=current or "", placeholder="192.168.1.10/24",
                  when={"key": "mode", "equals": "static"}, version=4),
            field("gateway", "ip", "Router", required=True, default=net.get("gateway") or "", version=4,
                  when={"key": "mode", "equals": "static"}),
            field("dns_servers", "list", "DNS servers this server asks", item_type="ip",
                  default=resolvers(ctx) or ([net["gateway"]] if net.get("gateway") else []),
                  when={"key": "mode", "equals": "static"}),
            field("dns", "toggle", "Answer for the app names on " + ("the site network" if dod else "your network"),
                  default=True, help=f"Every app gets <app>.{ctx.domain} on every device that uses this server "
                  "for DNS (tell your router to hand out this server as DNS, or turn on the DHCP server below)."),
        ]
        if dod:
            f += [field("forwarders", "list", "Site DNS servers for everything else", item_type="ip",
                        default=resolvers(ctx), when={"key": "dns", "truthy": True},
                        help="Empty: this server asks the internet's root servers itself (not in an air gap)."),
                  field("dnssec", "toggle", "Check DNSSEC signatures", default=True, when={"key": "dns", "truthy": True}),
                  info("DNS uses unbound from the base system, with the system OpenSSL in FIPS mode.", key="dns_fips",
                       when={"key": "dns", "truthy": True})]
        else:
            f += [field("adblock", "toggle", "Block ads and trackers for every device (AdGuard Home)", default=True,
                        when={"key": "dns", "truthy": True}),
                  field("upstream", "list", "Ask these DNS servers for everything else", item_type="text", default=[],
                        when={"key": "dns", "truthy": True},
                        help="Empty: AdGuard Home's encrypted defaults. Also https:// or tls:// addresses."),
                  {"key": "adguard_password", "type": "secret_reveal", "action": "adguard_password",
                   "label": "AdGuard Home password", "when": {"key": "dns", "truthy": True},
                   "help": f"For https://adguard.{ctx.domain} (user admin). Made on this server."}]
        f += [
            field("extra_records", "table", "Your own names", default=[], add_label="Add a name",
                  when={"key": "dns", "truthy": True}, help=f"For example printer -> 192.168.1.40 (printer."
                  f"{ctx.domain}).",
                  columns=[{"key": "name", "label": "Name", "type": "text", "pattern": r"[a-z0-9.-]{1,120}"},
                           {"key": "address", "label": "Address", "type": "ip"}]),
            field("dhcp_server", "toggle", "Hand out addresses (DHCP server)", default=False,
                  help="Only one DHCP server per network: turn your router's off first."),
            warning("Two DHCP servers on one network give devices wrong addresses. Turn off the router's DHCP "
                    "before you apply.", key="dhcp_warning", level="warning", when={"key": "dhcp_server",
                                                                                     "truthy": True}),
            field("dhcp_range", "text", "Addresses to hand out", default="", placeholder="192.168.1.100-192.168.1.199",
                  when={"key": "dhcp_server", "truthy": True}, help="Empty: 100 addresses in the upper half."),
            field("reservations", "table", "Fixed addresses for devices", default=[], add_label="Add a device",
                  when={"any": [{"key": "dhcp_server", "truthy": True}, {"key": "router", "truthy": True}]},
                  columns=[{"key": "name", "label": "Device", "type": "text"},
                           {"key": "mac", "label": "Hardware address", "type": "text",
                            "pattern": r"([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}"},
                           {"key": "address", "label": "Address", "type": "ip"},
                           {"key": "owner", "label": "Whose", "type": "text"}]),
            field("router", "toggle", "Make this server the router", default=False,
                  help="Needs two network ports: one to the internet (modem), one to your devices."),
            warning("Router mode changes how every device reaches the internet. Keep a cable to this server and "
                    "your old router nearby; if the Control Center does not come back within 3 minutes the old "
                    "settings return by themselves.", key="router_warning", level="danger",
                    when={"key": "router", "truthy": True}),
            field("wan", "select", "Port to the internet (modem)", options=names, strict=False,
                  default=net.get("interface") or "", when={"key": "router", "truthy": True}),
            field("lan_if", "select", "Port to your devices", options=names, strict=False,
                  default=next((p["name"] for p in ports if p["name"] != net.get("interface")), ""),
                  when={"key": "router", "truthy": True}),
            field("lan_address", "cidr", "This server's address for your devices", default=DEFAULT_ROUTER_LAN,
                  version=4, when={"key": "router", "truthy": True}),
            field("ipv6", "select", "IPv6 for your devices", default="off", when={"key": "router", "truthy": True},
                  options=[option("off", "Off", help="IPv4 only: nothing bypasses the firewall."),
                           option("pass", "From your provider", help="Prefix delegation and router "
                                  "advertisements by NetworkManager.")]),
        ]
        if not dod:
            f += [
                field("vpn", "toggle", "Send internet traffic through a VPN service", default=False,
                      help="Import your VPN's WireGuard file (NordVPN, Mullvad, Proton ...) on the Network page."),
                field("vpn_route", "select", "What goes through the VPN", default="server",
                      when={"key": "vpn", "truthy": True}, options=[
                          option("server", "This server", help="Downloads and apps use the VPN."),
                          option("devices", "Chosen devices", help="Devices that use this server as their router."),
                          option("both", "Both")]),
                field("vpn_devices", "list", "Devices (addresses)", item_type="ip", default=[],
                      when={"key": "vpn", "truthy": True},
                      help="Give them fixed addresses above; they use this server as their router."),
                field("kill_switch", "toggle", "Kill switch: no internet when the VPN is down", default=True,
                      when={"key": "vpn", "truthy": True}),
            ]
        f.append(info("A new address, router mode or VPN for this server must be kept on the Network page within "
                      "3 minutes of the end of the setup, or the old settings come back by themselves.", key="safety"))
        return {"default_enabled": not dod, "fields": f}

    # ------------------------------------------------------------------------------------------------ helpers
    @staticmethod
    def server_address(ctx: Any, choices: dict) -> str | None:
        if choices.get("router") and choices.get("lan_address"):
            return str(ipaddress.ip_interface(choices["lan_address"]).ip)
        if choices.get("mode") == "static" and choices.get("address"):
            return str(ipaddress.ip_interface(choices["address"]).ip)
        return lan(ctx).get("address")

    def records(self, ctx: Any, choices: dict) -> list[dict]:
        return nl.dns_records(ctx.read_json(paths.ROUTES_JSON, {}), self.server_address(ctx, choices),
                              hostname=ctx.hostname(), domain=ctx.domain, extra=choices.get("extra_records") or [])

    @staticmethod
    def firewall_on(ctx: Any) -> bool:
        state = ctx.store.state("firewall")
        return bool(state.get("enabled", True))

    def risky(self, ctx: Any, choices: dict, previous: dict) -> list[str]:
        """What in this apply could cut the server off (empty: nothing)."""
        why = []
        if choices.get("mode") in ("dhcp", "static"):
            keys = ("mode", "interface", "address", "gateway")
            if any(choices.get(k) != previous.get(k) for k in keys):
                why.append("a new address" if choices["mode"] == "static" else "automatic addressing")
        router_keys = ("router", "wan", "lan_if", "lan_address", "ipv6")
        if (choices.get("router") or previous.get("router")) and any(choices.get(k) != previous.get(k)
                                                                    for k in router_keys):
            why.append("router mode" if choices.get("router") else "leaving router mode")
        if not ctx.is_dod and choices.get("vpn") and choices.get("vpn_route") in ("server", "both") and \
                any(choices.get(k) != previous.get(k) for k in ("vpn", "vpn_route", "kill_switch")):
            why.append("the VPN for this server")
        return why

    # ------------------------------------------------------------------------------------------------ apply
    def apply(self, ctx, choices):
        previous = dict(ctx.previous or {})
        ports = {p["name"]: p for p in interfaces(ctx)}
        self.check(ctx, choices, ports)
        why = self.risky(ctx, choices, previous)
        safe = SafeChange(ctx, self.id)
        armed = False
        if why:
            new = self.server_address(ctx, choices)
            safe.begin([ROUTER_SYSCTL, DHCP_CONF, DHCP_UNIT_PATH, UNBOUND_CONF, "/etc/firewalld/firewalld.conf"],
                       globs=FW_GLOBS, reason="Network: " + ", ".join(why), timeout=CONFIRM_SECONDS, nm=True,
                       restart=[DHCP_UNIT, "unbound.service"],
                       reach=[f"https://{new}:9090/cockpit/@localhost/quorate/index.html#/network"] if new else [])
            armed = True
        try:
            self.addressing(ctx, choices, previous)
            self.router(ctx, choices, previous, ports)
            if not ctx.is_dod:
                self.vpn(ctx, choices, previous)
            self.dhcp(ctx, choices)
            self.dns(ctx, choices)
            ctx.config["server_address"] = self.server_address(ctx, choices)
            provider = ctx.firewall
            if hasattr(provider, "refresh"):
                provider.refresh({"network": dict(ctx.config)})
            elif choices.get("router") or choices.get("vpn"):
                ctx.warn("Router mode and the VPN need the Firewall part (Security) for address translation: turn "
                         "it on.")
        except SetupError:
            if armed:
                safe.revert()
                ctx.warn("Network: the change did not finish, so the settings from before are back.")
            raise
        if armed:
            safe.end()               # R1-004: the undo covers only what this module wrote, as it wrote it
            reach = self.server_address(ctx, choices)
            ctx.say(f"Keep these network settings: open https://{reach}:9090 (Quorate > Network) and press Keep "
                    f"within {CONFIRM_SECONDS // 60} minutes{' of the end of this setup' if ctx.applying else ''}, "
                    "or they are undone by themselves.")

    def check(self, ctx: Any, choices: dict, ports: dict) -> None:
        if choices.get("mode") in ("dhcp", "static") and choices.get("interface") and ports and \
                choices["interface"] not in ports:
            raise SetupError(f"Network port: {choices['interface']} is not there any more.")
        if choices.get("router"):
            wan, lan_if = choices.get("wan"), choices.get("lan_if")
            if len(ports) < 2:
                raise SetupError("Router mode needs two network ports; this server has "
                                 f"{len(ports) or 'no'} port{'s' if len(ports) != 1 else ''} NetworkManager can use.")
            if not wan or not lan_if or wan == lan_if:
                raise SetupError("Router mode: choose two different ports, one to the internet and one to your "
                                 "devices.")
            for name in (wan, lan_if):
                if ports and name not in ports:
                    raise SetupError(f"Router mode: {name} is not there any more.")
            if not self.firewall_on(ctx):
                raise SetupError("Router mode needs the Firewall part on (it translates addresses for your devices "
                                 "and keeps the internet out). Turn it on under Security.")
            if choices.get("mode") in ("dhcp", "static") and choices.get("interface") == lan_if:
                raise SetupError("The home-side port gets its address from router mode; set the address of the "
                                 "internet-side port, or leave it as it is.")
        if choices.get("dhcp_server") or choices.get("router"):
            net = self.dhcp_network(ctx, choices)
            if not net:
                raise SetupError("The DHCP server needs a fixed address on its network first (Fixed address, or "
                                 "router mode).")
            try:
                nl.dhcp_range(choices.get("dhcp_range") or "", net)
            except ValueError as exc:
                raise SetupError(f"Addresses to hand out: {exc}") from None
        if choices.get("vpn") and not ctx.is_dod:
            if not self.vpn_imported(ctx):
                raise SetupError("VPN: import your VPN service's WireGuard file on the Network page first.")
            if choices.get("vpn_route") in ("devices", "both") and not choices.get("vpn_devices"):
                raise SetupError("VPN: list the devices (their addresses) that go through it.")

    # ------------------------------------------------------------------------------------------------ address
    def addressing(self, ctx: Any, choices: dict, previous: dict) -> None:
        mode = choices.get("mode", "keep")
        if mode == "keep":
            return
        dev = choices.get("interface") or lan(ctx).get("interface")
        if not dev:
            raise SetupError("No network port with a connection was found.")
        con = connection_of(ctx, dev)
        if con is None:
            con = f"quorate-{dev}"
            ctx.run(["nmcli", "connection", "add", "type", "ethernet", "con-name", con, "ifname", dev])
        if mode == "static":
            props = ["ipv4.method", "manual", "ipv4.addresses", choices["address"], "ipv4.gateway",
                     choices["gateway"], "ipv4.dns", " ".join(choices.get("dns_servers") or [choices["gateway"]])]
        else:
            props = ["ipv4.method", "auto", "ipv4.addresses", "", "ipv4.gateway", "", "ipv4.dns", ""]
        same = all(nm_get(ctx, con, props[i]) == props[i + 1] for i in range(0, len(props), 2))
        if same:
            return
        ctx.run(["nmcli", "connection", "modify", con] + props)
        ctx.run(["nmcli", "device", "reapply", dev], check=False, timeout=60) if \
            ctx.run(["nmcli", "connection", "up", con], check=False, timeout=90).returncode else None
        ctx.say(f"Address: {choices['address'] + ' (fixed)' if mode == 'static' else 'automatic (DHCP)'} on {dev}")

    # ------------------------------------------------------------------------------------------------ router
    def router(self, ctx: Any, choices: dict, previous: dict, ports: dict) -> None:
        if not choices.get("router"):
            if previous.get("router"):
                if ctx.remove(ROUTER_SYSCTL):
                    ctx.run(["sysctl", "-w", "net.ipv4.ip_forward=0"], check=False)
                ctx.say(f"Router mode off: {previous.get('lan_if')} keeps {previous.get('lan_address')}; change it "
                        "in Cockpit > Networking if you want.")
            return
        wan, lan_if = choices["wan"], choices["lan_if"]
        v6 = choices.get("ipv6") == "pass"
        wan_con = connection_of(ctx, wan) or f"quorate-wan-{wan}"
        if not connection_of(ctx, wan):
            ctx.run(["nmcli", "connection", "add", "type", "ethernet", "con-name", wan_con, "ifname", wan])
        lan_con = connection_of(ctx, lan_if) or "quorate-lan"
        if not connection_of(ctx, lan_if):
            ctx.run(["nmcli", "connection", "add", "type", "ethernet", "con-name", lan_con, "ifname", lan_if])
        ctx.run(["nmcli", "connection", "modify", wan_con, "ipv4.method", "auto", "ipv6.method", "auto",
                 "ipv4.never-default", "no", "connection.zone", nl.ZONE_WAN, "connection.autoconnect", "yes"])
        ctx.run(["nmcli", "connection", "modify", lan_con, "ipv4.method", "manual", "ipv4.addresses",
                 choices["lan_address"], "ipv4.gateway", "", "ipv4.never-default", "yes", "ipv6.method",
                 "shared" if v6 else "disabled", "connection.zone", nl.ZONE_LAN, "connection.autoconnect", "yes"])
        text = ("# Made by Quorate Setup (network module): router mode, this server forwards for your devices.\n"
                f"net.ipv4.ip_forward = 1\nnet.ipv6.conf.all.forwarding = {1 if v6 else 0}\n")
        if ctx.write_file(ROUTER_SYSCTL, text, 0o644, backup=False):
            ctx.run(["sysctl", "-p", ROUTER_SYSCTL], check=False)
        self.docker_forwarding(ctx)
        for con in (lan_con, wan_con):
            ctx.run(["nmcli", "connection", "up", con], check=False, timeout=90)
        ctx.say(f"Router mode: internet on {wan}, your devices on {lan_if} ({choices['lan_address']}), "
                f"IPv6 {'from your provider' if v6 else 'off'}")

    def docker_forwarding(self, ctx: Any) -> None:
        """Docker (28+) sets the iptables FORWARD policy to DROP when it is the one that switched IP forwarding on,
        which is the case on every Quorate server: Docker starts before router mode exists. That drop sits beside
        firewalld's own forward chain, so devices got addresses and DNS from this server but no internet (Master r5
        rehearsal, 30 Nov 2026). firewalld's zones and policies decide what is forwarded, so: Docker is told not to
        set it again (ip-forward-no-drop, read at its next start; containers are not restarted for it) and the
        policy is set back to ACCEPT now."""
        if not ctx.path("/etc/docker").is_dir():
            return
        raw = ctx.read_file(DOCKER_DAEMON) or "{}"
        try:
            daemon = json.loads(raw) if raw.strip() else {}
        except ValueError:
            ctx.warn(f"{DOCKER_DAEMON} is not valid JSON; left as it is. Router mode needs Docker's "
                     '"ip-forward-no-drop": true there, or devices lose the internet when Docker restarts.')
            daemon = None
        if isinstance(daemon, dict) and daemon.get("ip-forward-no-drop") is not True:
            daemon["ip-forward-no-drop"] = True
            ctx.write_file(DOCKER_DAEMON, json.dumps(daemon, indent=2) + "\n", 0o644)
        for tool in ("iptables", "ip6tables"):
            proc = ctx.run([tool, "-S", "FORWARD"], check=False, timeout=15)
            if proc.returncode == 0 and "-P FORWARD DROP" in (proc.stdout or ""):
                ctx.run([tool, "-P", "FORWARD", "ACCEPT"], check=False, timeout=15)
                ctx.say(f"Router mode: Docker's FORWARD drop policy ({tool}) set back to ACCEPT; firewalld decides "
                        "what is forwarded")

    # ------------------------------------------------------------------------------------------------ VPN
    def vpn_imported(self, ctx: Any) -> bool:
        proc = ctx.run(["nmcli", "-g", "connection.type", "connection", "show", nl.VPN_CON], check=False)
        return proc.returncode == 0 and "wireguard" in (proc.stdout or "wireguard")

    def vpn(self, ctx: Any, choices: dict, previous: dict) -> None:
        stored = ctx.store.config(self.id)
        if not choices.get("vpn"):
            ctx.config["vpn_ready"] = False
            if previous.get("vpn"):
                ctx.run(["nmcli", "connection", "down", nl.VPN_CON], check=False)
                ctx.run(["nmcli", "connection", "modify", nl.VPN_CON, "connection.autoconnect", "no"], check=False)
                self.vpn_rules(ctx, [], previous)
                ctx.say("VPN off: traffic goes straight to the internet again (the VPN file is kept)")
            return
        route = choices.get("vpn_route") or "server"
        server = route in ("server", "both")
        endpoint = stored.get("vpn_endpoint") or choices.get("vpn_endpoint") or ""
        host, _, port = endpoint.rpartition(":")
        from quorate.modules.firewall import resolve
        addrs = [a.split("/")[0] for a in resolve(ctx, [host.strip("[]")])] if host else []
        ctx.config.update(vpn_ready=True, vpn_endpoint=endpoint, vpn_endpoint_port=int(port or 51820),
                          vpn_endpoint_addresses=addrs)
        props = ["connection.autoconnect", "yes", "connection.zone", nl.ZONE_VPNOUT]
        if server:
            props += ["ipv4.never-default", "no", "wireguard.ip4-auto-default-route", "yes", "ipv4.route-table", "0"]
        else:
            props += ["ipv4.never-default", "yes", "wireguard.ip4-auto-default-route", "no", "ipv4.route-table",
                      str(nl.VPN_TABLE)]
        ctx.run(["nmcli", "connection", "modify", nl.VPN_CON] + props)
        self.vpn_rules(ctx, list(choices.get("vpn_devices") or []) if route in ("devices", "both") else [], choices)
        if ctx.run(["nmcli", "connection", "up", nl.VPN_CON], check=False, timeout=60).returncode != 0:
            raise SetupError("The VPN did not connect: check the WireGuard file (it may have expired) or import a "
                             "new one.")
        ctx.say(f"VPN: {'this server' if server else ''}{' and ' if route == 'both' else ''}"
                f"{str(len(choices.get('vpn_devices') or [])) + ' device(s)' if route != 'server' else ''} through "
                f"{host or 'the VPN'}" + (", kill switch on" if choices.get("kill_switch", True) else ""))

    def vpn_rules(self, ctx: Any, devices: list[str], choices: dict) -> None:
        """Chosen devices use routing table 51820 (the VPN); on the home-side connection, which is always up, so a
        blackhole route there stops them when the VPN is down (the kill switch)."""
        dev = choices.get("lan_if") if choices.get("router") else (choices.get("interface") or lan(ctx).get("interface"))
        con = connection_of(ctx, dev) if dev else None
        if not con:
            return
        rules = ",".join(f"priority {5000 + i} from {ip} table {nl.VPN_TABLE}" for i, ip in enumerate(devices))
        routes = f"0.0.0.0/0 table={nl.VPN_TABLE} type=blackhole metric=4294967295" \
            if devices and choices.get("kill_switch", True) else ""
        have_rules = nm_get(ctx, con, "ipv4.routing-rules")
        have_routes = nm_get(ctx, con, "ipv4.routes")
        kept_routes = ",".join(r.strip() for r in have_routes.split(",") if r.strip() and
                               f"table={nl.VPN_TABLE}" not in r)
        kept_rules = ",".join(r.strip() for r in have_rules.split(",") if r.strip() and
                              f"table {nl.VPN_TABLE}" not in r)
        new_rules = ",".join(x for x in (kept_rules, rules) if x)
        new_routes = ",".join(x for x in (kept_routes, routes) if x)
        if new_rules != have_rules or new_routes != have_routes:
            ctx.run(["nmcli", "connection", "modify", con, "ipv4.routing-rules", new_rules, "ipv4.routes",
                     new_routes])
            ctx.run(["nmcli", "device", "reapply", dev], check=False, timeout=60)

    # ------------------------------------------------------------------------------------------------ DHCP
    def dhcp_network(self, ctx: Any, choices: dict) -> str | None:
        if choices.get("router") and choices.get("lan_address"):
            return nl.network_of(choices["lan_address"])
        if choices.get("mode") == "static" and choices.get("address"):
            return nl.network_of(choices["address"])
        return lan(ctx).get("network")

    def dhcp(self, ctx: Any, choices: dict) -> None:
        on = bool(choices.get("dhcp_server") or choices.get("router"))
        if not on:
            if ctx.exists(DHCP_CONF) or ctx.exists(DHCP_UNIT_PATH):
                ctx.systemctl("disable", "--now", DHCP_UNIT)
                ctx.remove(DHCP_UNIT_PATH)
                ctx.remove(DHCP_CONF)
                ctx.systemctl("daemon-reload")
                ctx.say("DHCP server off (turn your router's back on)")
            return
        network = self.dhcp_network(ctx, choices)
        start, end = nl.dhcp_range(choices.get("dhcp_range") or "", network)
        server = self.server_address(ctx, choices)
        router_ip = server if choices.get("router") else (choices.get("gateway") or lan(ctx).get("gateway") or server)
        iface = choices.get("lan_if") if choices.get("router") else (choices.get("interface") or
                                                                     lan(ctx).get("interface"))
        dns = server if choices.get("dns", True) else router_ip
        text = nl.dnsmasq_conf(interface=iface, start=start, end=end, network=network, router=router_ip, dns=dns,
                               domain=ctx.domain, reservations=choices.get("reservations") or [],
                               ra=False)
        ctx.mkdir(DHCP_DIR, 0o755)
        changed = ctx.write_file(DHCP_CONF, text, 0o644, backup=False)
        unit = ("[Unit]\nDescription=Quorate: DHCP server for your network (dnsmasq, DHCP only)\n"
                "After=network-online.target\nWants=network-online.target\n\n[Service]\n"
                f"ExecStart=/usr/sbin/dnsmasq --keep-in-foreground --conf-file={DHCP_CONF} --pid-file=\n"
                "Restart=on-failure\nRestartSec=5s\n\n[Install]\nWantedBy=multi-user.target\n")
        if ctx.write_file(DHCP_UNIT_PATH, unit, 0o644, backup=False):
            ctx.systemctl("daemon-reload")
            changed = True
        ctx.systemctl("enable", DHCP_UNIT)
        if changed or not ctx.unit_active(DHCP_UNIT):
            ctx.systemctl("restart", DHCP_UNIT)
            ctx.say(f"DHCP server on {iface}: {start} to {end}, {len(choices.get('reservations') or [])} fixed")

    # ------------------------------------------------------------------------------------------------ DNS
    def dns(self, ctx: Any, choices: dict) -> None:
        on = bool(choices.get("dns", True))
        if ctx.is_dod:
            self.unbound(ctx, choices, on)
        else:
            self.adguard(ctx, choices, on)
        self.sync_units(ctx, on)
        if on:
            self.sync_dns(ctx, {"choices": choices})

    def sync_units(self, ctx: Any, on: bool) -> None:
        path_unit = f"/etc/systemd/system/{SYNC_PATH_UNIT}"
        service = f"/etc/systemd/system/{SYNC_SERVICE}"
        if not on:
            if ctx.exists(path_unit):
                ctx.systemctl("disable", "--now", SYNC_PATH_UNIT)
                ctx.remove(path_unit)
                ctx.remove(service)
                ctx.systemctl("daemon-reload")
            return
        a = ctx.write_file(path_unit, "[Unit]\nDescription=Quorate: keep the app names in DNS in step with the "
                                      "gateway's routes\n\n[Path]\nPathChanged=" + paths.ROUTES_JSON + "\n\n"
                                      "[Install]\nWantedBy=multi-user.target\n", 0o644, backup=False)
        b = ctx.write_file(service, "[Unit]\nDescription=Quorate: update the app names in DNS\n\n[Service]\n"
                                    f"Type=oneshot\nExecStart={paths.LIBEXEC}/quorate-setup action network sync_dns\n"
                                    "StandardInput=null\n", 0o644, backup=False)
        if a or b:
            ctx.systemctl("daemon-reload")
        ctx.systemctl("enable", "--now", SYNC_PATH_UNIT)

    def unbound(self, ctx: Any, choices: dict, on: bool) -> None:
        if not on:
            if ctx.remove(UNBOUND_CONF):
                ctx.systemctl("disable", "--now", "unbound")
                ctx.firewall.remove("dns")
                ctx.say("DNS off: devices use the site's DNS servers again")
            return
        if not ctx.which("unbound"):
            raise SetupError("unbound is not installed, so this server cannot answer DNS (it is on the DOD image; "
                             "install the unbound package).")
        ctx.config["_dns_ready"] = True

    def unbound_text(self, ctx: Any, choices: dict, records: list[dict]) -> str:
        server = self.server_address(ctx, choices)
        listen = ["127.0.0.1"] + ([server] if server else [])
        access = [self.dhcp_network(ctx, choices) or ""]
        fw = ctx.module_config("firewall")
        if fw.get("enclave") and fw.get("enclave_address"):
            listen.append(str(ipaddress.ip_interface(fw["enclave_address"]).ip))
            access.append(nl.network_of(fw["enclave_address"]) or "")
        access += list(fw.get("admin_subnets") or [])
        ra = ctx.module_config("remote-access")
        if ra.get("ipsec_pool"):
            access.append(ra["ipsec_pool"])
        return nl.unbound_conf(records, domain=ctx.domain, listen=listen,
                               access=[a for a in access if nl.network_of(a)],
                               forwarders=list(choices.get("forwarders") or []),
                               dnssec=bool(choices.get("dnssec", True)))

    def adguard(self, ctx: Any, choices: dict, on: bool) -> None:
        if not on:
            if ctx.stacks.is_installed("network"):
                ctx.stacks.down("network")
                self.resolved_stub(ctx, False)
                ctx.say("DNS off: AdGuard Home stopped (its settings stay in /srv/appdata/adguardhome)")
            return
        ctx.stacks.install("network")
        self.resolved_stub(ctx, True)
        if ctx.stacks.up("network") != 0:
            raise SetupError("AdGuard Home did not start; its log is in Dozzle.")
        password = ctx.secrets.get_or_create(ADGUARD_SECRET, 18, "urlsafe")
        if not ctx.exists(ADGUARD_CONF):
            # Its own first-run set-up, through its API: it stores only a bcrypt hash of the password.
            body = {"web": {"ip": "127.0.0.1", "port": 3080}, "dns": {"ip": "0.0.0.0", "port": 53},
                    "username": "admin", "password": password}
            proc = ctx.run(["curl", "-K", "-"], input=curl_config(f"{ADGUARD_API}/control/install/configure",
                                                                  method="POST", data=body, retry=20),
                           check=False, timeout=90)
            if proc.returncode != 0:
                ctx.warn(f"AdGuard Home is still starting; finish its set-up at https://adguard.{ctx.domain} "
                         "(the names follow within minutes).")
                return
            ctx.say(f"AdGuard Home set up: https://adguard.{ctx.domain} (user admin; the password is on the "
                    "Network page)")
        auth = ("admin", password)
        ctx.run(["curl", "-K", "-"], input=curl_config(f"{ADGUARD_API}/control/filtering/config", auth=auth,
                                                       method="POST", data={"enabled": bool(choices.get(
                                                           "adblock", True)), "interval": 24}),
                check=False)
        if choices.get("upstream"):
            ctx.run(["curl", "-K", "-"], input=curl_config(f"{ADGUARD_API}/control/dns_config", auth=auth,
                                                           method="POST",
                                                           data={"upstream_dns": list(choices["upstream"])}),
                    check=False)

    def resolved_stub(self, ctx: Any, off: bool) -> None:
        """AdGuard Home answers on port 53: systemd-resolved's own listener steps aside (and back)."""
        resolv = ctx.path("/etc/resolv.conf")
        if off:
            changed = ctx.write_file(RESOLVED_DROPIN, "# Made by Quorate Setup (network module): AdGuard Home "
                                                      "answers DNS on port 53.\n[Resolve]\nDNSStubListener=no\n",
                                     0o644, backup=False)
            if resolv.is_symlink() and "stub-resolv" in os.readlink(resolv):
                resolv.unlink()
                resolv.symlink_to("/run/systemd/resolve/resolv.conf")
            if changed:
                ctx.systemctl("restart", "systemd-resolved")
        elif ctx.remove(RESOLVED_DROPIN):
            if resolv.is_symlink() and os.readlink(resolv) == "/run/systemd/resolve/resolv.conf":
                resolv.unlink()
                resolv.symlink_to("/run/systemd/resolve/stub-resolv.conf")
            ctx.systemctl("restart", "systemd-resolved")

    def sync_dns(self, ctx: Any, payload: dict) -> dict:
        """Make DNS answer for every route (called after each Apply and by quorate-dns-sync.path)."""
        choices = payload.get("choices") if isinstance(payload.get("choices"), dict) else \
            ctx.module_config(self.id)
        if not choices.get("dns", True):
            return {"ok": True, "message": "DNS is off."}
        records = self.records(ctx, choices)
        changed = False
        if ctx.is_dod:
            if ctx.which("unbound"):
                ctx.mkdir("/etc/unbound/conf.d", 0o755)
                if ctx.write_file(UNBOUND_CONF, self.unbound_text(ctx, choices, records), 0o644, backup=False):
                    check = ctx.run(["unbound-checkconf"], check=False, timeout=60)
                    if check.returncode != 0:
                        ctx.remove(UNBOUND_CONF)
                        tail = (check.stderr or check.stdout or "").strip().splitlines()[-1:]
                        raise SetupError(f"unbound refused its settings: {' '.join(tail)}")
                    changed = True
                if not ctx.unit_active("unbound"):
                    ctx.systemctl("enable", "--now", "unbound")
                elif changed:
                    ctx.systemctl("reload-or-restart", "unbound")
        else:
            changed = self.adguard_sync(ctx, records, self.server_address(ctx, choices))
        self.headscale_sync(ctx, records)
        if changed:
            ctx.say(f"DNS: {len(records)} name{'s' if len(records) != 1 else ''} under {ctx.domain} point at this "
                    "server")
        return {"ok": True, "message": f"{len(records)} names in DNS.", "values": {"records": len(records)}}

    def adguard_sync(self, ctx: Any, records: list[dict], server: str | None) -> bool:
        """AdGuard Home's DNS rewrites: one per name. Quorate's own are the ones under the domain that point at this
        server, and the person's own names: those that are not wanted any more go (others are left alone)."""
        password = ctx.secrets.get(ADGUARD_SECRET)
        if not password:
            return False
        auth = ("admin", password)
        proc = ctx.run(["curl", "-K", "-"], input=curl_config(f"{ADGUARD_API}/control/rewrite/list", auth=auth),
                       check=False, timeout=30)
        try:
            have = {(r.get("domain"), r.get("answer")) for r in json.loads(proc.stdout or "[]")}
        except (ValueError, AttributeError, TypeError):
            have = set()
        want = {(r["domain"], r["answer"]) for r in nl.adguard_rewrites(records)}
        domain = ctx.domain
        ours = {(d, a) for d, a in have if isinstance(d, str) and (d == domain or d.endswith("." + domain))
                and (a == server or (d, a) in want)}
        changed = False
        for name, answer in sorted(ours - want):
            ctx.run(["curl", "-K", "-"], input=curl_config(f"{ADGUARD_API}/control/rewrite/delete", auth=auth,
                                                           method="POST", data={"domain": name, "answer": answer}),
                    check=False)
            changed = True
        for name, answer in sorted(want - have):
            ctx.run(["curl", "-K", "-"], input=curl_config(f"{ADGUARD_API}/control/rewrite/add", auth=auth,
                                                           method="POST", data={"domain": name, "answer": answer}),
                    check=False)
            changed = True
        return changed

    def headscale_sync(self, ctx: Any, records: list[dict]) -> None:
        """Headscale's DNS records (when it runs): the app names answer with this server's tailnet address."""
        folder = ctx.path(HEADSCALE_RECORDS).parent
        if not folder.is_dir():
            return
        from quorate.net import tailscale_status
        ips = [ip for ip in tailscale_status(ctx).get("ips", []) if ":" not in ip]
        data = nl.headscale_records(records, ips[0] if ips else None)
        ctx.write_file(HEADSCALE_RECORDS, json.dumps(data, indent=2) + "\n", 0o644, backup=False)

    # ------------------------------------------------------------------------------------------------ off
    def disable(self, ctx):
        prev = dict(ctx.previous or ctx.config or {})
        if prev.get("vpn"):
            ctx.run(["nmcli", "connection", "down", nl.VPN_CON], check=False)
            ctx.run(["nmcli", "connection", "modify", nl.VPN_CON, "connection.autoconnect", "no"], check=False)
        self.dhcp(ctx, {"dhcp_server": False, "router": False})
        if ctx.remove(ROUTER_SYSCTL):
            ctx.run(["sysctl", "-w", "net.ipv4.ip_forward=0"], check=False)
        if ctx.is_dod:
            self.unbound(ctx, {}, False)
        else:
            self.adguard(ctx, {}, False)
        self.sync_units(ctx, False)
        provider = ctx.firewall
        if hasattr(provider, "refresh"):
            provider.refresh({"network": None})
        ctx.say("Network: the address stays as it is; DNS names, DHCP and routing are off")

    # ------------------------------------------------------------------------------------------------ status
    def status(self, ctx):
        choices = ctx.module_config(self.id)
        enabled = ctx.module_enabled(self.id)
        net = lan(ctx)
        leases = nl.parse_leases(ctx.read_file(LEASES) or "")
        now = time.time()
        pend = [p for p in (SafeChange(ctx, self.id).pending(), SafeChange(ctx, "firewall").pending()) if p]
        dns_on = enabled and bool(choices.get("dns", True))
        vpn_imported = (not ctx.is_dod) and self.vpn_imported(ctx) if enabled else False
        return {
            "interfaces": interfaces(ctx),
            "lan": net,
            "mode": choices.get("mode", "keep"),
            "address": choices.get("address") if choices.get("mode") == "static" else net.get("address"),
            "gateway": choices.get("gateway") if choices.get("mode") == "static" else net.get("gateway"),
            "resolvers": resolvers(ctx),
            "domain": ctx.domain,
            "dns": {"enabled": dns_on, "server": "unbound" if ctx.is_dod else "adguard",
                    "address": choices.get("server_address") or net.get("address"),
                    "records": self.records(ctx, choices) if dns_on else [],
                    "running": dns_on and (ctx.unit_active("unbound") if ctx.is_dod else
                                           bool(ctx.stacks.states().get("network", {}).get("running"))),
                    "url": None if ctx.is_dod else f"https://adguard.{ctx.domain}"},
            "dhcp": {"enabled": enabled and bool(choices.get("dhcp_server") or choices.get("router")),
                     "interface": choices.get("lan_if") if choices.get("router") else choices.get("interface"),
                     "range": choices.get("dhcp_range") or "",
                     "leases": sum(1 for x in leases if x["expires"] > now),
                     "reservations": len(choices.get("reservations") or [])},
            "router": {"enabled": enabled and bool(choices.get("router")), "wan": choices.get("wan"),
                       "lan": choices.get("lan_if"), "lan_address": choices.get("lan_address"),
                       "ipv6": choices.get("ipv6", "off")},
            "vpn": {"available": not ctx.is_dod, "imported": bool(vpn_imported),
                    "enabled": enabled and bool(choices.get("vpn")), "route": choices.get("vpn_route", "server"),
                    "endpoint": ctx.store.config(self.id).get("vpn_endpoint"), "kill_switch":
                        choices.get("kill_switch", True), "devices": choices.get("vpn_devices") or [],
                    "active": bool(vpn_imported) and ctx.unit_active("NetworkManager") and
                    nm_get(ctx, nl.VPN_CON, "GENERAL.STATE") == "activated"} if not ctx.is_dod else
            {"available": False},
            "pending": pend[0] if pend else None,
            "pendings": pend,
            "controls": [],
        }

    def health(self, ctx):
        choices = ctx.config
        services = []
        if choices.get("dns", True):
            if ctx.is_dod:
                services.append({"name": "DNS (unbound)", "ok": ctx.unit_active("unbound"), "unit": "unbound.service"})
            else:
                running = ctx.stacks.states().get("network", {}).get("running", 0)
                services.append({"name": "DNS (AdGuard Home)", "ok": bool(running)})
        if choices.get("dhcp_server") or choices.get("router"):
            services.append({"name": "DHCP server", "ok": ctx.unit_active(DHCP_UNIT), "unit": DHCP_UNIT})
        bad = [s["name"] for s in services if not s["ok"]]
        return {"ok": not bad, "detail": f"not running: {', '.join(bad)}" if bad else "", "services": services,
                "public": {"dns": bool(choices.get("dns", True)), "router": bool(choices.get("router"))}}

    def maintain(self, ctx):
        if ctx.config.get("dns", True):
            self.sync_dns(ctx, {})

    # ------------------------------------------------------------------------------------------------ actions
    def actions(self):
        return {"confirm": self.confirm, "revert": self.revert, "sync_dns": self.sync_dns,
                "import_vpn": self.import_vpn, "remove_vpn": self.remove_vpn,
                "adguard_password": self.adguard_password}

    def confirm(self, ctx, payload):
        """Keep the pending network (and firewall) change."""
        out = SafeChange(ctx, self.id).confirm()
        fw = SafeChange(ctx, "firewall")
        if fw.state():
            fw.confirm()
        return out

    def revert(self, ctx, payload):
        return SafeChange(ctx, self.id).revert_when_idle()

    def adguard_password(self, ctx, payload):
        if ctx.is_dod:
            return {"ok": False, "message": "DOD editions use unbound, which has no password."}
        return {"secret": ctx.secrets.get_or_create(ADGUARD_SECRET, 18, "urlsafe"),
                "secret_label": "AdGuard Home (user admin)",
                "message": f"Sign in at https://adguard.{ctx.domain} with the user admin."}

    def import_vpn(self, ctx, payload):
        """Import a VPN service's WireGuard file ({"config": text}, on stdin): a NetworkManager connection that
        stays off until VPN egress is applied. The keys stay in NetworkManager's root-only file."""
        if ctx.is_dod:
            return {"ok": False, "message": "VPN egress is not offered in DOD editions (WireGuard is not "
                                            "FIPS-approved)."}
        text = str(payload.get("config") or "")
        try:
            info_ = nl.parse_wireguard(text)
        except ValueError as exc:
            return {"ok": False, "message": f"That file cannot be used: {exc}."}
        ctx.mkdir(paths.RUN_DIR, 0o755)
        ctx.write_file(VPN_IMPORT, text if text.endswith("\n") else text + "\n", 0o600, backup=False)
        try:
            if self.vpn_imported(ctx):
                ctx.run(["nmcli", "connection", "delete", nl.VPN_CON], check=False)
            proc = ctx.run(["nmcli", "connection", "import", "type", "wireguard", "file", str(ctx.path(VPN_IMPORT))],
                           check=False, timeout=60)
        finally:
            ctx.remove(VPN_IMPORT)
        if proc.returncode != 0:
            return {"ok": False, "message": "NetworkManager could not import it: "
                                            + ((proc.stderr or proc.stdout or "").strip().splitlines() or ["?"])[-1]}
        ctx.run(["nmcli", "connection", "modify", nl.VPN_CON, "connection.autoconnect", "no", "connection.zone",
                 nl.ZONE_VPNOUT], check=False)
        ctx.run(["nmcli", "connection", "down", nl.VPN_CON], check=False)
        stored = ctx.store.config(self.id)
        stored["vpn_endpoint"] = info_["endpoint"]
        stored["vpn_address"] = info_["address"]
        ctx.store.save()
        note = "" if info_["full_tunnel"] else " Its AllowedIPs do not cover the whole internet, so only part of " \
                                               "the traffic would use it."
        return {"ok": True, "message": f"Imported the VPN to {info_['endpoint']}. Turn on 'Send internet traffic "
                                       f"through a VPN service' and apply.{note}",
                "values": {"vpn_endpoint": info_["endpoint"], "vpn_address": ", ".join(info_["address"])}}

    def remove_vpn(self, ctx, payload):
        if ctx.module_config(self.id).get("vpn"):
            return {"ok": False, "message": "Turn the VPN off and apply first."}
        ctx.run(["nmcli", "connection", "delete", nl.VPN_CON], check=False)
        stored = ctx.store.config(self.id)
        for key in ("vpn_endpoint", "vpn_address"):
            stored.pop(key, None)
        ctx.store.save()
        return {"ok": True, "message": "The VPN file is removed from this server."}
