"""The firewall (S1): firewalld zones with only what each enabled part of Quorate needs, instead of Quorate 1's
open-everything "quorate" service. App pages open through the gateway (https://<app>.<domain>), not on their own
ports. Consumer editions: a "home" profile. DOD editions: an optional NIST SP 800-171 / CMMC network profile
(default-deny inbound, an explicit allow list, logging of denied traffic, management limited to administrator
networks, an optional outgoing allow list, no split tunnelling for remote CUI access, a VLAN for a CUI enclave).

Other modules keep calling ctx.firewall.allow("samba") & co.: while this module is on it provides "firewall"
(FirewallProvider) and records each request, so the zones always hold what the enabled modules asked for.

Nothing here can lock the administrator out silently: before it changes anything the module checks that the browser
connections to Cockpit stay allowed (and refuses with plain words when they would not), and changes that narrow
management are undone after two minutes unless someone presses Keep (quorate.modules._safechange).
"""

from __future__ import annotations

import json
import re
from typing import Any

from quorate import paths
from quorate.context import Firewall as CoreFirewall
from quorate.controls import complete as complete_controls
from quorate.module import Module, SetupError
from quorate.modules import _netlib as nl
from quorate.modules._safechange import SafeChange
from quorate.net import lan
from quorate.schema import field, info, option, warning

FIREWALLD = "/etc/firewalld"
CONF = f"{FIREWALLD}/firewalld.conf"
REQUESTS = f"{paths.ETC}/firewall-requests.json"
GUARD_DIR = f"{paths.ETC}/firewall"
GUARD = f"{GUARD_DIR}/guard.nft"
GUARD_UNIT = "quorate-firewall-guard.service"
GUARD_UNIT_PATH = f"/etc/systemd/system/{GUARD_UNIT}"
CONFIRM_SECONDS = 120
PORT_PATTERN = r"\d{1,5}(-\d{1,5})?(/(tcp|udp))?"


def firewalld_version(ctx: Any) -> tuple:
    out = (ctx.run(["firewall-cmd", "--version"], check=False, timeout=20).stdout or "").strip()
    m = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", out)
    if m:
        return tuple(int(x or 0) for x in m.groups())
    if ctx.base == "el":
        major = str(ctx.platform.os_release.get("VERSION_ID", "10")).split(".")[0]
        return (1, 3, 0) if major == "9" else (2, 3, 0)
    return (2, 5, 0)


def set_conf(text: str, key: str, value: str) -> str:
    """firewalld.conf with KEY=value set (the line replaced, or added)."""
    lines = (text or "").splitlines()
    for i, line in enumerate(lines):
        if re.match(rf"^\s*#?\s*{key}\s*=", line):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


def admin_peers(ctx: Any) -> list[tuple[str, str | None, str]]:
    """Who is connected to Cockpit (9090) or SSH (22) right now - the administrator - as (address, interface it
    comes in on, "cockpit" | "ssh"). Loopback (an SSH tunnel) is never filtered and left out."""
    proc = ctx.run(["ss", "-Htn", "state", "established", "( sport = :9090 or sport = :22 )"], check=False,
                   timeout=15)
    found: list[tuple[str, str]] = []
    for line in (proc.stdout or "").splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        local, peer = parts[-2], parts[-1]
        service = "ssh" if local.endswith(":22") else "cockpit"
        host = peer.rsplit(":", 1)[0].strip("[]")
        host = host[7:] if host.startswith("::ffff:") else host
        if host and not host.startswith("127.") and host != "::1" and (host, service) not in found:
            found.append((host, service))
    out = []
    for host, service in found:
        dev = None
        try:
            routes = json.loads(ctx.run(["ip", "-j", "route", "get", host], check=False, timeout=10).stdout or "[]")
            dev = routes[0].get("dev") if routes else None
        except (ValueError, IndexError, AttributeError):
            pass
        out.append((host, dev, service))
    return out


def devices(ctx: Any) -> list[dict]:
    """Wired and wireless interfaces NetworkManager knows: [{"name", "type", "state", "connection"}]."""
    proc = ctx.run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"], check=False, timeout=15)
    out = []
    for line in (proc.stdout or "").splitlines():
        parts = re.split(r"(?<!\\):", line)
        if len(parts) >= 4 and parts[1] in ("ethernet", "wifi", "vlan", "bond", "bridge", "wireguard", "tun"):
            out.append({"name": parts[0], "type": parts[1], "state": parts[2],
                        "connection": parts[3].replace("\\:", ":")})
    return out


def resolve(ctx: Any, names: list[str]) -> list[str]:
    """Addresses for hostnames (CIDRs and addresses are kept): for the outgoing allow list."""
    out: list[str] = []
    for name in names:
        name = str(name).strip()
        if not name:
            continue
        if nl.network_of(name if "/" in name else f"{name}/{'128' if ':' in name else '32'}"):
            out.append(nl.network_of(name if "/" in name else f"{name}/{'128' if ':' in name else '32'}") or name)
            continue
        proc = ctx.run(["getent", "ahosts", name], check=False, timeout=20)
        for line in (proc.stdout or "").splitlines():
            addr = line.split()[0] if line.split() else ""
            net = nl.network_of(f"{addr}/{'128' if ':' in addr else '32'}")
            if net and net not in out:
                out.append(net)
    return out


def repo_hosts(ctx: Any) -> list[str]:
    """The hosts the package repositories download from (the default outgoing allow list: updates only)."""
    hosts: list[str] = []
    folder = ctx.path("/etc/yum.repos.d")
    try:
        files = sorted(folder.glob("*.repo"))
    except OSError:
        files = []
    for repo in files:
        text = repo.read_text(errors="replace")
        enabled_blocks = re.split(r"^\[", text, flags=re.M)
        for block in enabled_blocks:
            if re.search(r"^enabled\s*=\s*0", block, re.M):
                continue
            for m in re.finditer(r"^(?:baseurl|mirrorlist|metalink)\s*=\s*(\S+)", block, re.M):
                host = re.sub(r"^[a-z]+://", "", m.group(1)).split("/")[0].split(":")[0]
                if host and "$" not in host and host not in hosts:
                    hosts.append(host)
    return hosts


class FirewallProvider:
    """ctx.firewall while the module is on: the same methods as quorate.context.Firewall, but every request is
    recorded for the zones (and applied at once), and Quorate 1's 'quorate' service is not opened any more."""

    def __init__(self, module: Firewall, ctx: Any) -> None:
        self.module = module
        self.ctx = ctx

    def available(self) -> bool:
        return self.ctx.which("firewall-cmd") is not None

    def _on(self) -> bool:
        return bool(self.ctx.store.state("firewall").get("enabled"))

    def _plain(self) -> Any:
        """The firewall without this module: the base's own (ufw on the DGX OS layer, else firewalld as Quorate 1)."""
        return getattr(self.ctx, "_firewall", None) or CoreFirewall(self.ctx)

    def _owner(self) -> str:
        return getattr(self.ctx, "current_module", None) or getattr(self.ctx.gateway, "_owner", None) or "setup"

    def _requests(self) -> dict:
        data = self.ctx.read_json(REQUESTS, {})
        return data if isinstance(data, dict) and isinstance(data.get("requests"), dict) else {"requests": {}}

    def _save(self, data: dict) -> None:
        self.ctx.mkdir(paths.ETC)
        self.ctx.write_json(REQUESTS, data, mode=0o644)

    def _zones(self) -> list[str]:
        plan = self.module.last_plan(self.ctx)
        names = [plan["main_zone"]] if plan else []
        if plan and plan["restricted"]:
            names.append(nl.ZONE_ADMIN)
        if plan and nl.ZONE_VPN in plan["zones"]:
            names.append(nl.ZONE_VPN)
        return names

    def _run(self, args: list[str], zones: list[str]) -> None:
        if not self.available():
            return
        for zone in zones:
            for permanent in (True, False):
                self.ctx.run(["firewall-cmd", f"--zone={zone}"] + (["--permanent"] if permanent else []) + args,
                             check=False)

    def allow(self, service_or_port: Any, zone: str | None = None) -> None:
        value = str(service_or_port)
        try:
            kind, item = nl.split_item(value)
        except ValueError:
            raise SetupError(f"Bad firewall service {value!r} (a bug in Quorate)") from None
        if not self._on():
            return self._plain().allow(service_or_port, zone)
        if item == nl.LEGACY_SERVICE:
            return None                              # replaced by the per-app rules
        data = self._requests()
        mine = data["requests"].setdefault(self._owner(), [])
        if item not in mine:
            mine.append(item)
            self._save(data)
        arg = f"--add-{'port' if kind == 'port' else 'service'}={item}"
        self._run([arg], self._zones())

    def remove(self, service_or_port: Any, zone: str | None = None) -> None:
        if not self._on():
            return self._plain().remove(service_or_port, zone)
        value = str(service_or_port)
        try:
            kind, item = nl.split_item(value)
        except ValueError:
            return
        data = self._requests()
        owner = self._owner()
        if item in data["requests"].get(owner, []):
            data["requests"][owner].remove(item)
            self._save(data)
        still = any(item in items for items in data["requests"].values())
        if not still and item not in self.module.base_items(self.ctx):
            self._run([f"--remove-{'port' if kind == 'port' else 'service'}={item}"], self._zones())

    def add_interface(self, interface: str, zone: str = "trusted") -> None:
        if not self._on():
            return self._plain().add_interface(interface, zone)
        self.refresh()          # the module puts every interface in its zone (tailscale0: the remote zone)
        return None

    def masquerade(self, zone: str | None = None, on: bool = True) -> None:
        if not self._on():
            return self._plain().masquerade(zone, on)
        self.refresh()
        return None

    def commit(self) -> bool:
        """The end of every apply (the engine calls it after the gateway's): modules that come after the firewall
        (files 55, ai 60, cipher 65, apps 70) may have installed stacks or asked for ports since it was applied, also
        in an apply that does not include it (`--only apps`). When that changes the planned zone files or the
        app-port guard, they are written again. Nothing is armed: this only follows what enabled modules use."""
        state = self.ctx.store.state("firewall")
        if not (state.get("enabled") and state.get("ok") and state.get("applied_at")) or not self.available():
            return False
        view = self.ctx.scoped("firewall")
        plan = self.module.last_plan(view)
        if not plan:
            return False
        wanted = self.module.planned_files(plan)
        guard = nl.guard_nft(plan["guard"])
        if all((view.read_file(p) or "") == text for p, text in wanted.items()) and \
                (view.read_file(GUARD) or None) == guard:
            return False
        return self.refresh()

    def refresh(self, changed: dict | None = None) -> bool:
        """Another S1 module changed (router mode, remote access): write the zones again from the saved choices
        (`changed`: {module id: its new choices, or None when it was switched off}). False when the module is off."""
        if not self._on():
            return False
        choices = self.ctx.module_config("firewall")
        self.module.reconcile(self.ctx.scoped("firewall"), {**choices, "egress_resolved":
                                                             choices.get("egress_resolved") or []},
                              changed=changed or {}, confirm=False)
        return True


class Firewall(Module):
    id = "firewall"
    title = "Firewall"
    summary = "Only the services you use are reachable, and only from the networks you choose."
    group = "Security"
    order = 36
    optional = True
    default_enabled = True

    # ------------------------------------------------------------------------------------------------ the form
    def schema(self, ctx):
        if ctx.base == "ubuntu-layer":
            return {"default_enabled": False, "fields": [info(
                "On DGX OS Quorate adds its rules to ufw when ufw is on, and never switches it on (a shared machine "
                "keeps its own firewall).", key="layer")]}
        dod = ctx.is_dod
        net = lan(ctx)
        dns_on = bool(ctx.module_enabled("network") and ctx.module_config("network").get("dns", True))
        routed = self.routed_services(ctx)
        f: list[dict] = []
        if dod:
            f += [
                info("NIST SP 800-171 / CMMC Level 2 network profile: nothing reaches this server unless it is on "
                     "the allow list (the services of the parts you turned on). Quorate helps meet the controls and "
                     "shows the evidence; it does not make anyone CMMC certified.", key="about"),
                field("profile", "select", "Profile", default="nist", options=[
                    option("nist", "NIST SP 800-171 boundary", help="Deny by default, log what is denied, only "
                           "listed services. Recommended."),
                    option("basic", "Deny by default", help="The same allow list without logging.")]),
                field("log_denied", "select", "Log refused connections", default="unicast",
                      when={"key": "profile", "equals": "nist"}, options=[
                          option("unicast", "Connections to this server"), option("all", "Everything, also "
                                                                                          "broadcasts")]),
            ]
        else:
            f += [
                field("profile", "select", "Profile", default="home", options=[
                    option("home", "Home", help="Your network reaches the apps (by name), the Control Center, SSH, "
                           "the file share and what your apps need."),
                    option("strict", "Strict", help="Only the apps (by name) and the Control Center.")]),
                field("gateway_only", "toggle", "Open apps only by their names (https://<app>." + ctx.domain + ")",
                      default=dns_on, help="Their own ports (like :8989) stop answering other computers. Needs "
                      "the names to work on your devices: Network > DNS names."),
            ]
            if routed:
                f.append(field("lan_apps", "multiselect", "Apps that keep their own port too",
                               default=[s for s in ("jellyfin",) if s in [o["value"] for o in routed]],
                               options=routed, when={"key": "gateway_only", "truthy": True},
                               help="For TV apps and players that cannot use https names."))
        f += [
            field("management", "select", "Who can open the Control Center and SSH", default="lan", options=[
                option("lan", "Anyone on " + ("the site network" if dod else "your network")),
                option("subnet", "Only these networks", help="For example the administrators' VLAN.")]),
            field("admin_subnets", "list", "Administrator networks", item_type="cidr", required=True,
                  default=[net["network"]] if net.get("network") else [], add_label="Add a network",
                  when={"key": "management", "equals": "subnet"},
                  help="Quorate refuses a change that would cut off the browser you are using now."),
            field("open_ports", "list", "Extra ports to open", item_type="text", default=[],
                  pattern=PORT_PATTERN, error="Extra ports: write them like 8443/tcp or 27015/udp",
                  help="Only for something Quorate does not set up itself."),
        ]
        if dod:
            f += [
                field("egress", "select", "Outgoing connections", default="off", options=[
                    option("off", "Not limited"),
                    option("allowlist", "Only to the update sources", help="Plus this site's networks, DNS and "
                           "time servers (NIST SP 800-171 3.1.20).")]),
                field("egress_allow", "list", "Update sources", item_type="text", default=repo_hosts(ctx),
                      when={"key": "egress", "equals": "allowlist"}, add_label="Add a host or network",
                      help="Host names are looked up every day; networks like 10.1.0.0/16 also work."),
                field("egress_dns", "list", "DNS servers it may ask", item_type="ip", default=self.resolvers(ctx),
                      when={"key": "egress", "equals": "allowlist"}),
                field("enclave", "toggle", "Put CUI on its own VLAN (CUI enclave)", default=False,
                      help="CUI services answer only on the VLAN; the untagged network gets none."),
                field("enclave_parent", "select", "Network port for the VLAN", strict=False,
                      default=net.get("interface") or "",
                      options=[option(d["name"], d["name"]) for d in devices(ctx) if d["type"] == "ethernet"]
                      or [option(net.get("interface") or "eth0", net.get("interface") or "eth0")],
                      when={"key": "enclave", "truthy": True}),
                field("enclave_vlan", "number", "VLAN number", default=30, min=2, max=4094,
                      when={"key": "enclave", "truthy": True}),
                field("enclave_address", "cidr", "This server's address on the VLAN", required=True,
                      placeholder="10.30.0.10/24", when={"key": "enclave", "truthy": True}),
                field("vpn_admin", "toggle", "IPsec devices may also open the Control Center and SSH",
                      default=False),
            ]
        else:
            f.append(field("log_denied", "select", "Log refused connections", default="off", options=[
                option("off", "No"), option("unicast", "Yes")]))
        f.append(info("Changes that could cut you off are undone after two minutes unless you press Keep on the "
                      "Network page.", key="safety"))
        if not ctx.which("firewall-cmd"):
            f.append(warning("firewalld is not installed, so these settings wait until it is.", key="missing"))
        return {"fields": f}

    # ------------------------------------------------------------------------------------------------ inputs
    @staticmethod
    def resolvers(ctx: Any) -> list[str]:
        text = ctx.read_file("/run/systemd/resolve/resolv.conf") or ctx.read_file("/etc/resolv.conf") or ""
        out = []
        for m in re.finditer(r"^nameserver\s+(\S+)", text, re.M):
            if not m.group(1).startswith("127.") and m.group(1) not in out:
                out.append(m.group(1))
        return out

    @staticmethod
    def routed_services(ctx: Any) -> list[dict]:
        """Apps with an https name and their own published port (the ones the gateway-only rule closes)."""
        out = []
        for stack in ctx.stacks.all().values():
            host_net = "network_mode: host" in (stack.compose.read_text() if stack.compose.exists() else "")
            for svc in stack.services:
                if svc.get("route") and svc.get("port") and not host_net:
                    out.append(option(svc["route"], svc.get("name") or svc["route"], port=int(svc["port"]),
                                      stack=stack.id))
        return out

    def guard_ports(self, ctx: Any, choices: dict) -> list[int]:
        keep = set(choices.get("lan_apps") or [])
        ports = []
        for opt in self.routed_services(ctx):
            if opt["value"] in keep or not ctx.stacks.is_installed(opt["stack"]):
                continue
            ports.append(opt["port"])
        return sorted(set(ports))

    def configs(self, ctx: Any, changed: dict) -> dict:
        """The saved choices of the modules the plan depends on (None: switched off), with `changed` on top."""
        out = {}
        for mid in ("network", "remote-access", "gateway", "share", "stacks"):
            out[mid] = ctx.module_config(mid) if ctx.module_enabled(mid) else None
        for mid, value in changed.items():
            out[mid] = value
        return out

    def base_items(self, ctx: Any, configs: dict | None = None) -> list[str]:
        configs = configs if configs is not None else self.configs(ctx, {})
        items = []
        if configs.get("gateway") is not None:
            items += ["http", "https"]
        if configs.get("share") is not None:
            items.append("samba")
        net = configs.get("network")
        if net is not None:
            if net.get("dns", True):
                items.append("dns")
            if net.get("dhcp_server") or net.get("router"):
                items.append("dhcp")
        stacks = configs.get("stacks") or {}
        for stack_id, needs in nl.HOST_NETWORK_NEEDS.items():
            if stacks.get(stack_id) and ctx.stacks.is_installed(stack_id):
                items += needs
        return list(dict.fromkeys(items))

    def needs(self, ctx: Any, choices: dict, configs: dict) -> list[dict]:
        out = [{"item": i, "scope": "lan", "by": "quorate"} for i in self.base_items(ctx, configs)]
        ra = configs.get("remote-access")
        if ra is not None and ctx.is_dod and ra.get("ipsec", True):
            out.append({"item": "ipsec", "scope": "all", "by": "remote-access"})
        data = ctx.read_json(REQUESTS, {}) or {}
        for owner, items in (data.get("requests") or {}).items():
            if owner in configs:
                if configs[owner] is None:
                    continue                       # a module that is off no longer needs its ports
            elif owner in self.known_modules(ctx) and not ctx.module_enabled(owner):
                continue
            for item in items:
                out.append({"item": item, "scope": "lan", "by": owner})
        for item in choices.get("open_ports") or []:
            out.append({"item": item, "scope": "lan", "by": "you"})
        if choices.get("profile") == "strict" and not ctx.is_dod:
            out = [n for n in out if n["item"] in ("http", "https", "dns", "dhcp")]
        return out

    @staticmethod
    def known_modules(ctx: Any) -> set:
        return set(ctx.store.data.get("state", {}).keys())

    def plan(self, ctx: Any, choices: dict, changed: dict | None = None) -> dict:
        configs = self.configs(ctx, changed or {})
        net = lan(ctx)
        net["domain"] = ctx.domain
        ra = configs.get("remote-access")
        remote = {}
        if ra is not None:
            if ctx.is_dod:
                overlay = ra.get("overlay") or "none"
                ipsec_pool = ra.get("ipsec_pool") if ra.get("ipsec", True) else None
            else:
                overlay = ra.get("provider") or "tailscale"
                ipsec_pool = None
            remote = {"overlay": overlay in ("tailscale", "headscale"), "overlay_admin_only": ctx.is_dod,
                      "ipsec_pool": ipsec_pool,
                      "stun": overlay == "headscale" and ra.get("relay") in ("embedded", "both")}
        nw = configs.get("network") or {}
        router = None
        if nw.get("router") and nw.get("wan") and nw.get("lan_if"):
            router = {"wan": nw["wan"], "lan": nw["lan_if"], "lan_network": nl.network_of(nw.get("lan_address")),
                      "ipv6": nw.get("ipv6") == "pass"}
        vpn_out = None
        if not ctx.is_dod and nw.get("vpn") and nw.get("vpn_ready"):
            route = nw.get("vpn_route") or "server"
            vpn_out = {"iface": nl.VPN_CON, "server": route in ("server", "both"),
                       "devices": list(nw.get("vpn_devices") or []) if route in ("devices", "both") else [],
                       "endpoint_addresses": nw.get("vpn_endpoint_addresses") or [],
                       "endpoint_port": nw.get("vpn_endpoint_port"), "kill_switch": nw.get("kill_switch", True)}
        enclave = None
        if ctx.is_dod and choices.get("enclave") and choices.get("enclave_parent"):
            enclave = {"iface": self.vlan_ifname(choices), "network": nl.network_of(choices.get("enclave_address"))}
        resolved = choices.get("egress_resolved")
        if resolved is None and choices.get("egress") == "allowlist":
            resolved = resolve(ctx, list(choices.get("egress_allow") or []))
        choices = {**choices, "egress_resolved": resolved or [],
                   "guard_ports": self.guard_ports(ctx, choices) if not ctx.is_dod else [],
                   "log_denied": ("off" if ctx.is_dod and choices.get("profile") == "basic"
                                  else choices.get("log_denied"))}
        others = [d["name"] for d in devices(ctx) if d["type"] in ("ethernet", "wifi") and d["state"]
                  .startswith("connected")]
        return nl.plan_firewall(dod=ctx.is_dod, choices=choices, lan=net, needs=self.needs(ctx, choices, configs),
                                remote=remote, router=router, vpn_out=vpn_out, enclave=enclave,
                                firewalld_version=firewalld_version(ctx), interfaces=others)

    def last_plan(self, ctx: Any) -> dict | None:
        choices = ctx.module_config("firewall")
        try:
            return self.plan(ctx, {**choices, "egress_resolved": choices.get("egress_resolved") or []})
        except Exception:  # noqa: BLE001 - status must not break
            return None

    @staticmethod
    def vlan_ifname(choices: dict) -> str:
        name = f"{choices.get('enclave_parent')}.{int(choices.get('enclave_vlan') or 30)}"
        return name if len(name) <= 15 else f"cui.{int(choices.get('enclave_vlan') or 30)}"

    # ------------------------------------------------------------------------------------------------ files
    @staticmethod
    def file_of(kind: str, name: str) -> str:
        return f"{FIREWALLD}/{kind}/{name}.xml"

    def own_files(self, ctx: Any) -> list[str]:
        """Every firewalld file Quorate wrote (by its name prefix)."""
        out = []
        for kind in ("zones", "policies", "ipsets", "services"):
            folder = ctx.path(f"{FIREWALLD}/{kind}")
            try:
                for p in sorted(folder.glob("quorate-*.xml")):
                    out.append(f"{FIREWALLD}/{kind}/{p.name}")
            except OSError:
                pass
        return out

    def planned_files(self, plan: dict) -> dict[str, str]:
        files = {}
        for name, zone in plan["zones"].items():
            files[self.file_of("zones", name)] = nl.zone_xml(zone)
        for name, pol in plan["policies"].items():
            files[self.file_of("policies", name)] = nl.policy_xml(pol)
        for name, ipset in plan["ipsets"].items():
            files[self.file_of("ipsets", name)] = nl.ipset_xml(ipset)
        for name in plan["own_services"]:
            files[self.file_of("services", name)] = nl.service_xml(name, nl.OWN_SERVICES[name])
        return files

    # ------------------------------------------------------------------------------------------------ apply
    def apply(self, ctx, choices):
        if ctx.base == "ubuntu-layer":
            ctx.detail("DGX OS: Quorate's rules go into ufw while ufw is on; its zones are for Quorate's own installs")
            return
        if ctx.is_dod and choices.get("enclave") and not choices.get("enclave_address"):
            raise SetupError("This server's address on the VLAN: this is needed")
        first = not ctx.previous
        before = ctx.previous.get("_before") if ctx.previous else None
        if before is None:
            before = {"default_zone": self.current_default_zone(ctx)}
        ctx.config["_before"] = before
        self.reconcile(ctx, choices, changed={}, confirm=True, first=first)

    def current_default_zone(self, ctx: Any) -> str:
        text = ctx.read_file(CONF) or ""
        m = re.search(r"^\s*DefaultZone\s*=\s*(\S+)", text, re.M)
        zone = m.group(1) if m else "public"
        return zone if not zone.startswith("quorate-") else "public"

    def reconcile(self, ctx: Any, choices: dict, *, changed: dict, confirm: bool, first: bool = False) -> dict:
        """Make firewalld match the plan for these choices. Returns the plan."""
        if not ctx.which("firewall-cmd"):
            ctx.warn("firewalld is not installed: the firewall settings wait until it is.")
            return {}
        plan = self.plan(ctx, choices, changed)
        if choices.get("egress") == "allowlist":
            ctx.config["egress_resolved"] = plan["ipsets"].get(nl.IPSET_EGRESS4, {}).get("entries", []) + \
                plan["ipsets"].get(nl.IPSET_EGRESS6, {}).get("entries", [])
        for note in plan["notes"]:
            ctx.detail(note)
        peers = admin_peers(ctx)
        lost = nl.lockout(plan, peers)
        if lost:
            raise SetupError(f"This would cut off {', '.join(lost)} (the connection you are using now). Add that "
                             "network to the administrator networks, or connect from one of them, then apply again.")
        wanted = self.planned_files(plan)
        stale = [p for p in self.own_files(ctx) if p not in wanted]
        conf_text = ctx.read_file(CONF) or ""
        new_conf = set_conf(conf_text, "DefaultZone", plan["default_zone"])
        new_conf = set_conf(new_conf, "LogDenied", plan["log_denied"])
        if plan["strict_forward_ports"] is not None:
            new_conf = set_conf(new_conf, "StrictForwardPorts", "yes" if plan["strict_forward_ports"] else "no")
        guard = nl.guard_nft(plan["guard"])
        touched = list(wanted) + stale + [CONF, GUARD, GUARD_UNIT_PATH]
        changes = any((ctx.read_file(p) or "") != text for p, text in wanted.items()) or stale \
            or new_conf != conf_text or (ctx.read_file(GUARD) or None) != guard
        key = json.dumps({"admin": plan["admin_subnets"], "default": plan["default_zone"],
                          "zones": sorted((n, z.get("interfaces", []), z.get("sources", []))
                                          for n, z in plan["zones"].items())}, sort_keys=True)
        narrowed_before = (ctx.previous or {}).get("_narrowing_key")
        ctx.config["_narrowing_key"] = key
        # Undo by itself unless kept: when management is narrowed, a VLAN appears, or the connection in use could
        # not be checked (no browser or SSH session seen) while everything not listed starts being dropped.
        narrowing = plan["restricted"] or bool(choices.get("enclave")) or (
            ctx.is_dod and plan["default_zone"] == "drop" and not peers)
        safe = SafeChange(ctx, self.id)
        armed = False
        if confirm and changes and narrowing and (first or key != narrowed_before):
            safe.begin(touched, globs=[f"{FIREWALLD}/{k}/quorate-*.xml" for k in ("zones", "policies", "ipsets",
                                                                                     "services")],
                       reason="Firewall: Control Center and SSH only from "
                       + (", ".join(plan["admin_subnets"]) if plan["restricted"] else "the networks in its zones"),
                       timeout=CONFIRM_SECONDS, nm=bool(choices.get("enclave")), restart=[GUARD_UNIT])
            armed = True
        self.seed_requests(ctx)
        try:
            self.write(ctx, plan, wanted, stale, new_conf, guard, choices)
        except SetupError:
            if armed:
                safe.revert()
            raise
        if armed:
            safe.end()               # R1-004: what this change left, so its undo never takes later work with it
        zones = ", ".join(f"{n} ({len(z.get('services', []))} services)" for n, z in plan["zones"].items())
        ctx.say(f"Firewall: {zones}; everything else is refused" + (" and logged" if plan["log_denied"] != "off"
                                                                     else ""))
        if plan["guard"].get("tcp"):
            ctx.detail(f"App ports {', '.join(map(str, plan['guard']['tcp']))} answer only through the gateway")
        if armed:
            ctx.say(f"Keep the new firewall settings: open Network in the Control Center and press Keep within "
                    f"{CONFIRM_SECONDS // 60} minutes{' of the end of this setup' if ctx.applying else ''}, or they "
                    "are undone by themselves.")
        return plan

    def seed_requests(self, ctx: Any) -> None:
        """The record of what each module asked for, with what the enabled modules use, so the requests their next
        Apply makes are already there (nothing changes on disk when nothing changed)."""
        data = ctx.read_json(REQUESTS, {}) or {}
        reqs = data.get("requests") if isinstance(data.get("requests"), dict) else {}
        configs = self.configs(ctx, {})
        seed = {"gateway": ["http", "https"] if configs.get("gateway") is not None else [],
                "share": ["samba"] if configs.get("share") is not None else []}
        for owner, items in seed.items():
            for item in items:
                if item not in reqs.setdefault(owner, []):
                    reqs[owner].append(item)
        reqs = {k: v for k, v in reqs.items() if v}
        ctx.mkdir(paths.ETC)
        ctx.write_json(REQUESTS, {"requests": reqs}, mode=0o644)

    def write(self, ctx: Any, plan: dict, wanted: dict, stale: list[str], conf: str, guard: str | None,
              choices: dict) -> None:
        for kind in ("zones", "policies", "ipsets", "services"):
            ctx.mkdir(f"{FIREWALLD}/{kind}", 0o750)
        before = {p: ctx.read_file(p) for p in list(wanted) + stale + [CONF]}
        for path, text in wanted.items():
            ctx.write_file(path, text, 0o640, backup=False)
        for path in stale:
            ctx.remove(path)
        ctx.write_file(CONF, conf, 0o640)
        check = ctx.run(["firewall-cmd", "--check-config"], check=False, timeout=120)
        if check.returncode != 0:
            for path, text in before.items():
                if text is None:
                    ctx.remove(path)
                else:
                    ctx.write_file(path, text, 0o640, backup=False)
            tail = (check.stderr or check.stdout or "").strip().splitlines()[-2:]
            raise SetupError(f"firewalld refused the new rules, so the old ones stay: {' / '.join(tail)}")
        if ctx.is_dod and choices.get("enclave"):
            self.enclave(ctx, choices)
        self.bind_interfaces(ctx, plan)
        if ctx.unit_active("firewalld"):
            ctx.run(["firewall-cmd", "--reload"], check=False, timeout=120)
        else:
            ctx.systemctl("enable", "--now", "firewalld")
        for zone_name, zone in plan["zones"].items():
            for iface in zone.get("interfaces", []):
                ctx.run(["firewall-cmd", f"--zone={zone_name}", f"--change-interface={iface}"], check=False)
        self.write_guard(ctx, guard)

    def bind_interfaces(self, ctx: Any, plan: dict) -> None:
        """NetworkManager connections carry their zone (firewalld's own advice for NM-managed interfaces); a
        connection left in a Quorate zone that is gone goes back to the default zone."""
        zone_of = {i: n for n, z in plan["zones"].items() for i in z.get("interfaces", [])}
        for dev in devices(ctx):
            con = dev.get("connection")
            if not con or con == "--":
                continue
            want = zone_of.get(dev["name"])
            if want:
                ctx.run(["nmcli", "connection", "modify", con, "connection.zone", want], check=False)
                continue
            have = (ctx.run(["nmcli", "-g", "connection.zone", "connection", "show", con], check=False).stdout
                    or "").strip()
            if have.startswith("quorate-") and have not in plan["zones"]:
                ctx.run(["nmcli", "connection", "modify", con, "connection.zone", ""], check=False)

    def enclave(self, ctx: Any, choices: dict) -> None:
        name = "quorate-cui"
        parent = choices["enclave_parent"]
        vlan = int(choices.get("enclave_vlan") or 30)
        props = ["vlan.parent", parent, "vlan.id", str(vlan), "ipv4.method", "manual", "ipv4.addresses",
                 choices["enclave_address"], "ipv6.method", "disabled", "connection.zone", nl.ZONE_CUI,
                 "connection.autoconnect", "yes"]
        exists = ctx.run(["nmcli", "-t", "-f", "NAME", "connection", "show", name], check=False).returncode == 0
        if exists:
            ctx.run(["nmcli", "connection", "modify", name] + props, check=False)
        else:
            ctx.run(["nmcli", "connection", "add", "type", "vlan", "con-name", name, "ifname",
                     self.vlan_ifname(choices), "dev", parent, "id", str(vlan)] + props[4:], check=False)
        ctx.run(["nmcli", "connection", "up", name], check=False, timeout=60)
        ctx.say(f"CUI enclave: VLAN {vlan} on {parent} ({choices['enclave_address']})")

    def write_guard(self, ctx: Any, guard: str | None) -> None:
        if guard:
            ctx.mkdir(GUARD_DIR, 0o755)
            changed = ctx.write_file(GUARD, guard, 0o644, backup=False)
            unit = ("[Unit]\nDescription=Quorate: app ports answer only through the gateway (firewall module)\n"
                    "After=network-pre.target\nBefore=network-online.target docker.service\n\n"
                    "[Service]\nType=oneshot\nRemainAfterExit=yes\nExecStart=/usr/sbin/nft -f " + GUARD + "\n"
                    "ExecStop=/usr/sbin/nft delete table inet quorate_guard\n\n[Install]\nWantedBy=multi-user.target\n")
            if ctx.write_file(GUARD_UNIT_PATH, unit, 0o644, backup=False):
                ctx.systemctl("daemon-reload")
            ctx.systemctl("enable", GUARD_UNIT)
            if changed or not ctx.unit_active(GUARD_UNIT):
                ctx.systemctl("restart", GUARD_UNIT)
        elif ctx.exists(GUARD) or ctx.exists(GUARD_UNIT_PATH):
            ctx.systemctl("disable", "--now", GUARD_UNIT)
            ctx.remove(GUARD)
            ctx.remove(GUARD_UNIT_PATH)
            ctx.systemctl("daemon-reload")

    # ------------------------------------------------------------------------------------------------ off
    def disable(self, ctx):
        if not ctx.which("firewall-cmd"):
            return
        before = (ctx.previous or ctx.config or {}).get("_before") or {}
        zone = before.get("default_zone") or "public"
        plan = self.last_plan(ctx)
        for d in devices(ctx):
            con = d.get("connection")
            if con and con != "--" and plan and any(d["name"] in z.get("interfaces", [])
                                                    for z in plan["zones"].values()):
                ctx.run(["nmcli", "connection", "modify", con, "connection.zone", ""], check=False)
        for path in self.own_files(ctx):
            ctx.remove(path)
        text = ctx.read_file(CONF)
        if text is not None:
            ctx.write_file(CONF, set_conf(set_conf(text, "DefaultZone", zone), "LogDenied", "off"), 0o640)
        self.write_guard(ctx, None)
        ctx.remove(REQUESTS)
        ctx.run(["firewall-cmd", "--reload"], check=False, timeout=120)
        if ctx.is_dod and ctx.run(["nmcli", "-t", "-f", "NAME", "connection", "show", "quorate-cui"],
                                  check=False).returncode == 0:
            ctx.warn("The CUI enclave VLAN (quorate-cui) stays up; remove it in Cockpit > Networking if you "
                     "no longer want it.")
        core = CoreFirewall(ctx)
        for item in self.base_items(ctx) + ([] if ctx.is_dod else [nl.LEGACY_SERVICE]):
            core.allow(item, zone)          # what the modules asked for, as before this module (Quorate 1)
        ctx.say(f"Firewall: back to firewalld's {zone} zone (SSH and Cockpit open, as after the install)")

    # ------------------------------------------------------------------------------------------------ status
    def status(self, ctx):
        installed = ctx.which("firewall-cmd") is not None
        running = installed and ctx.unit_active("firewalld")
        choices = ctx.module_config(self.id)
        enabled = ctx.module_enabled(self.id)
        plan = self.last_plan(ctx) if installed and enabled else None
        out: dict = {"firewalld": {"installed": installed, "running": running,
                                   "version": ".".join(map(str, firewalld_version(ctx))) if installed else None},
                     "profile": choices.get("profile") or ("nist" if ctx.is_dod else "home"),
                     "pending": SafeChange(ctx, self.id).pending()}
        if plan:
            out.update({
                "default_zone": plan["default_zone"], "log_denied": plan["log_denied"],
                "strict_forward_ports": plan["strict_forward_ports"], "guard_ports": plan["guard"].get("tcp", []),
                "management": "subnet" if plan["restricted"] else "lan", "admin_subnets": plan["admin_subnets"],
                "zones": [{"name": n, "short": z.get("short"), "target": z.get("target"),
                           "interfaces": z.get("interfaces", []), "sources": z.get("sources", []),
                           "services": z.get("services", []), "ports": z.get("ports", [])}
                          for n, z in plan["zones"].items()],
                "policies": [{"name": n, "short": p.get("short"), "target": p.get("target"),
                              "ingress": p.get("ingress"), "egress": p.get("egress")}
                             for n, p in plan["policies"].items()],
                "egress": choices.get("egress", "off") if ctx.is_dod else "off",
                "notes": plan["notes"]})
        data = ctx.read_json(REQUESTS, {}) or {}
        out["requests"] = data.get("requests", {})
        if ctx.is_dod:
            out["controls"] = complete_controls(nl.firewall_controls(plan, choices, {
                "enabled": enabled, "firewalld_running": running, "nist": choices.get("profile", "nist") == "nist",
                "enclave": self.vlan_ifname(choices) if choices.get("enclave") else None,
                "egress_entries": len(choices.get("egress_resolved") or [])}),
                evidence=f"{FIREWALLD}/zones/quorate-*.xml; firewall-cmd --list-all-zones; Network > Firewall")
        return out

    def health(self, ctx):
        if not ctx.which("firewall-cmd"):
            return {"ok": False, "detail": "firewalld is not installed", "services": []}
        ok = ctx.unit_active("firewalld")
        services = [{"name": "Firewall (firewalld)", "ok": ok, "unit": "firewalld.service"}]
        if ctx.exists(GUARD):
            services.append({"name": "Firewall app-port guard", "ok": ctx.unit_active(GUARD_UNIT),
                             "unit": GUARD_UNIT})
        return {"ok": all(s["ok"] for s in services), "detail": "" if ok else "firewalld is not running",
                "services": services, "public": {"profile": ctx.config.get("profile")}}

    def maintain(self, ctx):
        """Once a day: the update sources' addresses change, so the outgoing allow list is looked up again."""
        choices = ctx.module_config(self.id)
        if not (ctx.is_dod and choices.get("egress") == "allowlist"):
            return
        fresh = resolve(ctx, list(choices.get("egress_allow") or []))
        if sorted(fresh) == sorted(choices.get("egress_resolved") or []):
            return
        for name, fam in ((nl.IPSET_EGRESS4, False), (nl.IPSET_EGRESS6, True)):
            entries = [e for e in fresh if (":" in e) == fam]
            ctx.write_file(self.file_of("ipsets", name), nl.ipset_xml(
                {"name": name, "type": "hash:net", "family": "inet6" if fam else "inet", "entries": entries,
                 "short": "Update servers", "description": "Where this server may connect, resolved daily."}),
                0o640, backup=False)
        ctx.store.config(self.id)["egress_resolved"] = fresh
        ctx.store.save()
        ctx.run(["firewall-cmd", "--reload"], check=False, timeout=120)

    # ------------------------------------------------------------------------------------------------ actions
    def actions(self):
        return {"confirm": self.confirm, "revert": self.revert, "preview": self.preview}

    def confirm(self, ctx, payload):
        return SafeChange(ctx, self.id).confirm()

    def revert(self, ctx, payload):
        return SafeChange(ctx, self.id).revert_when_idle()

    def preview(self, ctx, payload):
        """What the zones would be with these choices, and whether the browser in use keeps the Control Center."""
        choices = {**ctx.module_config(self.id), **{k: v for k, v in (payload or {}).items() if k != "enabled"}}
        plan = self.plan(ctx, choices)
        lost = nl.lockout(plan, admin_peers(ctx))
        return {"ok": not lost, "message": ("Your connection keeps the Control Center." if not lost else
                                            f"This would cut off {', '.join(lost)}."),
                "values": {"zones": list(plan["zones"]), "lockout": lost}}

    def providers(self, ctx):
        if ctx.base == "ubuntu-layer":
            return {}                    # DGX OS: ufw (quorate.ufw), only while it is on; never firewalld zones
        return {"firewall": FirewallProvider(self, ctx)}
