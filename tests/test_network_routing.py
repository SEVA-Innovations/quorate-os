"""Addresses, router mode, the DHCP server and VPN egress (S1), with the confirm-or-undo safety net: a change that
could cut the server off waits for the browser to press Keep, and is undone by a timer (and NetworkManager's own
checkpoint) otherwise."""
from __future__ import annotations

import json

import pytest

from netcommon import CHECKPOINT, action, apply, cmds, engine, net_server
from quorate.modules import _netlib as nl
from quorate.modules._safechange import SafeChange
from quorate.modules.network import DHCP_CONF, Network

KEY = "yAnz5TF+lXXJte14tji3zlMNq+hd2rYUIgJBgB3fBmk="
PEER = "xTIBA5rboUvnH4htodjb6e697QjLERt1NAB4mZqp8Dg="
WG = f"""[Interface]
PrivateKey = {KEY}
Address = 10.5.0.2/32
DNS = 103.86.96.100

[Peer]
PublicKey = {PEER}
AllowedIPs = 0.0.0.0/0, ::/0
Endpoint = nz12.vpn.example.net:51820
"""


def pending(tmp_path):
    p = tmp_path / "var/lib/quorate/pending/network.json"
    return json.loads(p.read_text()) if p.exists() else None


# ------------------------------------------------------------------------------------------------ addressing
def test_keep_changes_nothing_and_arms_nothing(tmp_path):
    ctx = net_server(tmp_path)
    assert apply(ctx, stacks={})
    assert not any(c.startswith("nmcli connection modify Wired") and "ipv4.method" in c for c in cmds(ctx))
    assert pending(tmp_path) is None


def test_fixed_address_waits_for_keep(tmp_path):
    ctx = net_server(tmp_path)
    ok = apply(ctx, stacks={}, network={"mode": "static", "interface": "eno1", "address": "192.168.1.20/24",
                                        "gateway": "192.168.1.1", "dns_servers": ["192.168.1.1"]})
    assert ok, "\n".join(ctx.lines)
    c = cmds(ctx)
    assert "nmcli connection modify Wired connection 1 ipv4.method manual ipv4.addresses 192.168.1.20/24 " \
           "ipv4.gateway 192.168.1.1 ipv4.dns 192.168.1.1" in c
    assert any("CheckpointCreate aoub 0 240 14" in x for x in c)                # NetworkManager's own way back
    assert any(x.startswith("systemd-run --unit=quorate-revert-network --on-active=180s") for x in c)
    state = pending(tmp_path)
    assert state["checkpoint"] == CHECKPOINT and "Network: a new address" == state["reason"]
    assert state["reach"] == ["https://192.168.1.20:9090/cockpit/@localhost/quorate/index.html#/network"]
    assert any("open https://192.168.1.20:9090" in line for line in ctx.lines)
    status = Network().status(ctx.scoped("network"))
    assert status["pending"]["seconds_left"] > 0 and status["pending"]["action"] == "confirm"
    out = action(ctx, "network", "confirm")
    assert out["ok"] and pending(tmp_path) is None
    assert f"CheckpointDestroy o {CHECKPOINT}" in " ".join(cmds(ctx))
    assert "systemctl stop quorate-revert-network.timer quorate-revert-network.service" in cmds(ctx)


def test_the_same_address_again_is_not_armed_again(tmp_path):
    choices = {"mode": "static", "interface": "eno1", "address": "192.168.1.20/24", "gateway": "192.168.1.1"}
    ctx = net_server(tmp_path)
    assert apply(ctx, stacks={}, network=choices)
    action(ctx, "network", "confirm")
    ctx2 = net_server(tmp_path, mounted=True)
    assert apply(ctx2, network=choices)
    assert pending(tmp_path) is None


# ------------------------------------------------------------------------------------------------ router mode
ROUTER = {"router": True, "wan": "eno1", "lan_if": "enp2s0", "lan_address": "192.168.50.1/24", "ipv6": "off"}


def test_router_mode_needs_two_ports(tmp_path):
    ctx = net_server(tmp_path)
    ctx.runner.on("nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status",
                  stdout="eno1:ethernet:connected:Wired connection 1\n")
    assert not apply(ctx, stacks={}, network=ROUTER)
    assert any("Router mode needs two network ports; this server has 1 port" in line for line in ctx.lines)
    ctx = net_server(tmp_path / "2")
    assert not apply(ctx, stacks={}, network={**ROUTER, "lan_if": "eno1"})
    assert any("choose two different ports" in line for line in ctx.lines)


def test_router_mode_needs_the_firewall(tmp_path):
    ctx = net_server(tmp_path)
    assert apply(ctx, stacks={}, firewall={"enabled": False})
    assert not apply(ctx, network=ROUTER)
    assert any("Router mode needs the Firewall part on" in line for line in ctx.lines)


def test_router_mode_sets_up_nat_dhcp_and_waits_for_keep(tmp_path):
    ctx = net_server(tmp_path)
    assert apply(ctx, stacks={}, network=ROUTER), "\n".join(ctx.lines)
    c = cmds(ctx)
    assert "nmcli connection add type ethernet con-name quorate-lan ifname enp2s0" in c
    assert any(x.startswith("nmcli connection modify quorate-lan ipv4.method manual ipv4.addresses "
                            "192.168.50.1/24") and "ipv6.method disabled" in x and "connection.zone quorate-lan" in x
               for x in c)
    assert any(x.startswith("nmcli connection modify Wired connection 1 ipv4.method auto") and
               "connection.zone quorate-wan" in x for x in c)
    assert "net.ipv4.ip_forward = 1" in (tmp_path / "etc/sysctl.d/90-quorate-router.conf").read_text()
    dhcp = (tmp_path / DHCP_CONF.lstrip("/")).read_text()
    assert "interface=enp2s0" in dhcp and "port=0" in dhcp and "dhcp-option=option:router,192.168.50.1" in dhcp
    assert "dhcp-option=option:dns-server,192.168.50.1" in dhcp and "dhcp-range=192.168.50." in dhcp
    wan = (tmp_path / "etc/firewalld/zones/quorate-wan.xml").read_text()
    assert '<interface name="eno1"/>' in wan and "<masquerade/>" in wan
    assert (tmp_path / "etc/firewalld/policies/quorate-lan-wan.xml").exists()
    state = pending(tmp_path)
    assert state and state["reason"] == "Network: router mode" and state["checkpoint"] == CHECKPOINT
    assert state["files"]["/etc/sysctl.d/90-quorate-router.conf"] is None      # was not there: removed on undo
    assert "systemctl enable quorate-dhcp.service" in c


def test_router_mode_not_kept_is_undone(tmp_path):
    ctx = net_server(tmp_path)
    assert apply(ctx, stacks={}, network=ROUTER)
    out = action(ctx, "network", "revert")                       # what the timer runs after 3 minutes
    assert out["ok"] and "settings from before are back" in out["message"]
    c = cmds(ctx)
    assert f"CheckpointRollback o {CHECKPOINT}" in " ".join(c)
    assert not (tmp_path / "etc/sysctl.d/90-quorate-router.conf").exists()
    assert not (tmp_path / DHCP_CONF.lstrip("/")).exists()
    assert not (tmp_path / "etc/firewalld/zones/quorate-wan.xml").exists()    # made during the change
    assert not (tmp_path / "etc/firewalld/policies/quorate-lan-wan.xml").exists()
    assert "firewall-cmd --reload" in c and "systemctl disable --now quorate-dhcp.service" in c
    assert pending(tmp_path) is None


def test_a_failed_change_is_undone_at_once(tmp_path):
    ctx = net_server(tmp_path)
    assert apply(ctx, stacks={})                                 # first: a working set-up
    ctx.runner.on("firewall-cmd", "--check-config", rc=1, stderr="Error: INVALID_POLICY")
    ok = apply(ctx, network=ROUTER)
    assert not ok
    assert any("the settings from before are back" in line for line in ctx.lines)
    assert not (tmp_path / "etc/sysctl.d/90-quorate-router.conf").exists() and pending(tmp_path) is None


def test_safechange_keeps_the_first_copy(tmp_path):
    ctx = net_server(tmp_path)
    f = tmp_path / "etc/example.conf"
    f.write_text("one\n")
    safe = SafeChange(ctx.scoped("network"), "network")
    safe.begin(["/etc/example.conf"], reason="first", timeout=60, nm=False)
    f.write_text("two\n")
    safe.begin(["/etc/example.conf"], reason="second", timeout=60, nm=False)
    f.write_text("three\n")
    assert safe.pending()["reason"] == "second"
    safe.revert()
    assert f.read_text() == "one\n" and safe.pending() is None


def test_safechange_refuses_without_its_timer(tmp_path):
    ctx = net_server(tmp_path)
    ctx.runner.on("systemd-run", rc=1)
    from quorate.errors import SetupError
    with pytest.raises(SetupError, match="safety timer"):
        SafeChange(ctx.scoped("network"), "network").begin([], reason="x", nm=False)
    assert SafeChange(ctx, "network").pending() is None


# ------------------------------------------------------------------------------------------------ DHCP server
def test_dhcp_range_and_reservations():
    assert nl.dhcp_range("100-199", "192.168.1.0/24") == ("192.168.1.100", "192.168.1.199")
    assert nl.dhcp_range("", "192.168.1.0/24") == ("192.168.1.128", "192.168.1.227")
    for bad in ("192.168.2.1-192.168.2.9", "200-100", "nonsense"):
        with pytest.raises(ValueError):
            nl.dhcp_range(bad, "192.168.1.0/24")
    text = nl.dnsmasq_conf(interface="eno1", start="192.168.1.100", end="192.168.1.199", network="192.168.1.0/24",
                           router="192.168.1.1", dns="192.168.1.10", domain="quorate.home.arpa", reservations=[
                               {"name": "Living Room TV", "mac": "AA-BB-CC-DD-EE-01", "address": "192.168.1.50"},
                               {"name": "x", "mac": "bad", "address": "192.168.1.51"},
                               {"name": "y", "mac": "aa:bb:cc:dd:ee:02", "address": "10.0.0.1"}])
    assert "dhcp-host=aa:bb:cc:dd:ee:01,192.168.1.50,living-room-tv" in text
    assert text.count("dhcp-host=") == 1 and "port=0" in text and "dhcp-range=192.168.1.100,192.168.1.199" in text


def test_dhcp_server_without_router_mode(tmp_path):
    ctx = net_server(tmp_path)
    assert apply(ctx, stacks={}, network={"dhcp_server": True, "dhcp_range": "100-150", "reservations": [
        {"name": "printer", "mac": "aa:bb:cc:dd:ee:03", "address": "192.168.1.40", "owner": "jim"}]})
    text = (tmp_path / DHCP_CONF.lstrip("/")).read_text()
    assert "interface=eno1" in text and "dhcp-option=option:router,192.168.1.1" in text
    assert "dhcp-option=option:dns-server,192.168.1.10" in text and "dhcp-host=aa:bb:cc:dd:ee:03,192.168.1.40" in text
    unit = (tmp_path / "etc/systemd/system/quorate-dhcp.service").read_text()
    assert "--conf-file=/etc/quorate/dhcp/dnsmasq.conf" in unit
    assert "dhcp" in (tmp_path / "etc/firewalld/zones/quorate-lan.xml").read_text()
    assert pending(tmp_path) is None
    leases = nl.parse_leases("1999999999 aa:bb:cc:dd:ee:03 192.168.1.40 printer 01:aa\n0 bad line\n")
    assert leases == [{"expires": 1999999999, "mac": "aa:bb:cc:dd:ee:03", "address": "192.168.1.40",
                       "name": "printer"}]


# ------------------------------------------------------------------------------------------------ VPN egress
def test_wireguard_file_checks():
    info = nl.parse_wireguard(WG)
    assert info == {"address": ["10.5.0.2/32"], "dns": ["103.86.96.100"], "endpoint": "nz12.vpn.example.net:51820",
                    "allowed_ips": ["0.0.0.0/0", "::/0"], "full_tunnel": True}
    for text, words in ((WG.replace(f"PrivateKey = {KEY}\n", ""), "no PrivateKey"),
                        (WG + f"\n[Peer]\nPublicKey = {PEER}\nEndpoint = a:1\n", r"exactly one \[Peer\]"),
                        (WG.replace(PEER, "not-a-key"), "not a WireGuard key"),
                        ("hello", "not a WireGuard configuration file"),
                        (WG.replace("Endpoint = nz12.vpn.example.net:51820", "Endpoint = nowhere"), "Endpoint")):
        with pytest.raises(ValueError, match=words):
            nl.parse_wireguard(text)


def test_import_vpn_keeps_the_keys_in_networkmanager(tmp_path):
    ctx = net_server(tmp_path)
    assert apply(ctx, stacks={})
    seen = {}
    ctx.runner.on("nmcli", "connection", "import", reply=lambda cmd, _in: (
        seen.update(text=open(cmd[-1]).read()) or (0, "Connection 'quorate-vpn' successfully added.", "")))
    out = action(ctx, "network", "import_vpn", {"config": WG})
    assert out["ok"] and "nz12.vpn.example.net:51820" in out["message"] and KEY in seen["text"]
    assert not (tmp_path / "run/quorate/quorate-vpn.conf").exists()          # the copy with the key is gone
    assert KEY not in (tmp_path / "etc/quorate/setup.json").read_text()
    assert any(c.startswith("nmcli connection modify quorate-vpn connection.autoconnect no") for c in cmds(ctx))
    assert not action(ctx, "network", "import_vpn", {"config": "junk"})["ok"]
    dod = net_server(tmp_path / "dod", "dod-server", base="el")
    assert not action(dod, "network", "import_vpn", {"config": WG})["ok"]


def test_vpn_for_the_server_and_devices(tmp_path):
    ctx = net_server(tmp_path)
    assert apply(ctx, stacks={})
    store = ctx.store.config("network")
    store["vpn_endpoint"] = "nz12.vpn.example.net:51820"
    ctx.store.save()
    ctx.runner.on("nmcli", "-g", "connection.type", "connection", "show", "quorate-vpn", stdout="wireguard\n")
    ctx.runner.on("getent", "ahosts", "nz12.vpn.example.net", stdout="203.0.113.9 STREAM nz12.vpn.example.net\n")
    ok = apply(ctx, network={"vpn": True, "vpn_route": "both", "vpn_devices": ["192.168.1.60"],
                             "kill_switch": True})
    assert ok, "\n".join(ctx.lines)
    c = cmds(ctx)
    assert any(x.startswith("nmcli connection modify quorate-vpn connection.autoconnect yes") and
               "wireguard.ip4-auto-default-route yes" in x for x in c)
    assert any("ipv4.routing-rules priority 5000 from 192.168.1.60 table 51820" in x and
               "0.0.0.0/0 table=51820 type=blackhole" in x for x in c)
    assert "nmcli connection up quorate-vpn" in c
    host = (tmp_path / "etc/firewalld/policies/quorate-killhost.xml").read_text()
    assert 'address="203.0.113.9"' in host and 'port="51820"' in host and 'target="REJECT"' in host
    assert (tmp_path / "etc/firewalld/policies/quorate-vpn-dev.xml").exists()
    assert pending(tmp_path)["reason"] == "Network: the VPN for this server"
    status = Network().status(ctx.scoped("network"))
    assert status["vpn"]["enabled"] and status["vpn"]["endpoint"] == "nz12.vpn.example.net:51820"


def test_vpn_needs_an_imported_file(tmp_path):
    ctx = net_server(tmp_path)
    ctx.runner.on("nmcli", "-g", "connection.type", "connection", "show", "quorate-vpn", rc=10)
    assert not apply(ctx, stacks={}, network={"vpn": True})
    assert any("import your VPN service's WireGuard file" in line for line in ctx.lines)

def test_docker_and_tailscale_interfaces_are_not_ports(tmp_path):
    """A server with Docker and Tailscale: only the two Ethernet ports are offered (and counted) for router mode."""
    ctx = net_server(tmp_path)
    ctx.runner.on("nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status",
                  stdout="eno1:ethernet:connected:Wired connection 1\n"
                         "docker0:bridge:connected (externally):docker0\n"
                         "br-0202569b8f70:bridge:connected (externally):br-0202569b8f70\n"
                         "tailscale0:tun:unmanaged:\n"
                         "veth1a2b3c4:ethernet:unmanaged:\n"
                         "enp2s0:ethernet:connecting (getting IP configuration):Wired connection 2\n"
                         "br0:bridge:connected:br0\n")
    from quorate.modules.network import interfaces
    assert [p["name"] for p in interfaces(ctx)] == ["eno1", "enp2s0", "br0"]
    schema = {m["id"]: m for m in engine(ctx).schema()["modules"]}["network"]
    lan_if = next(f for f in schema["fields"] if f.get("key") == "lan_if")
    assert lan_if["default"] == "enp2s0"
    assert {o["value"] for o in lan_if["options"]} == {"eno1", "enp2s0", "br0"}


def test_router_mode_undoes_dockers_forward_drop(tmp_path):
    """Docker switched IP forwarding on before router mode existed, so it left iptables' FORWARD policy at DROP:
    devices got DHCP and DNS but no internet (Master r5 rehearsal, 30 Nov 2026)."""
    ctx = net_server(tmp_path)
    daemon = tmp_path / "etc/docker/daemon.json"
    daemon.parent.mkdir(parents=True, exist_ok=True)
    daemon.write_text('{"log-driver": "local", "live-restore": true}\n')
    ctx.runner.on("iptables", "-S", "FORWARD", stdout="-P FORWARD DROP\n-A FORWARD -j DOCKER-USER\n")
    ctx.runner.on("ip6tables", "-S", "FORWARD", stdout="-P FORWARD ACCEPT\n")
    assert apply(ctx, stacks={}, network=ROUTER), "\n".join(ctx.lines)
    c = cmds(ctx)
    assert "iptables -P FORWARD ACCEPT" in c and "ip6tables -P FORWARD ACCEPT" not in c
    d = json.loads(daemon.read_text())
    assert d["ip-forward-no-drop"] is True and d["live-restore"] is True and d["log-driver"] == "local"
    assert not any(x.startswith("systemctl restart docker") for x in c)     # read at Docker's next start


def test_router_mode_leaves_a_broken_daemon_json_alone(tmp_path):
    ctx = net_server(tmp_path)
    daemon = tmp_path / "etc/docker/daemon.json"
    daemon.parent.mkdir(parents=True, exist_ok=True)
    daemon.write_text("{not json\n")
    assert apply(ctx, stacks={}, network=ROUTER), "\n".join(ctx.lines)
    assert daemon.read_text() == "{not json\n"
    assert any("ip-forward-no-drop" in line for line in ctx.lines)
