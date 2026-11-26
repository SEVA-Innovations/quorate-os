"""The firewall module (S1): firewalld zones per edition and per enabled module, the app-port guard, the NIST SP
800-171 profile and its control mapping, the lock-out check and the confirm-or-undo timer. Dry run only."""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET

import pytest

from netcommon import CHECKPOINT, action, apply, cmds, net_server, services_of, set_peers, zone
from quorate.modules import _netlib as nl
from quorate.modules.firewall import Firewall, FirewallProvider, set_conf

FULL = dict(storage={"apps_disk": "APPS1", "media": [{"uuid": "MEDIA1", "name": "Movies"}]},
            share={"enabled": True, "password": "share-pass-1"},
            stacks={"media": True, "arr": True, "games": False})


def plan(**kw):
    base = dict(dod=False, choices={}, lan={"interface": "eno1", "network": "192.168.1.0/24",
                                           "address": "192.168.1.10", "domain": "quorate.home.arpa"},
                needs=[{"item": "https", "scope": "lan", "by": "gateway"}])
    base.update(kw)
    return nl.plan_firewall(**base)


# ------------------------------------------------------------------------------------------------ pure plans
def test_consumer_home_zone_has_only_what_is_needed():
    p = plan(needs=[{"item": i, "scope": "lan", "by": "x"} for i in ("http", "https", "samba", "quorate", "8443/tcp")])
    lan = p["zones"][nl.ZONE_LAN]
    assert p["default_zone"] == nl.ZONE_LAN and lan["interfaces"] == ["eno1"] and lan["target"] == "default"
    assert {"http", "https", "samba", "ssh", "cockpit", "mdns"} <= set(lan["services"])
    assert "quorate" not in lan["services"] and lan["ports"] == ["8443/tcp"]
    assert any("replaced by per-app rules" in n for n in p["notes"])
    assert p["strict_forward_ports"] is False and p["log_denied"] == "off"


def test_dod_profile_is_default_deny_with_logging():
    p = plan(dod=True, choices={"log_denied": "unicast"}, firewalld_version=(2, 4, 3))
    cui = p["zones"][nl.ZONE_CUI]
    assert p["default_zone"] == "drop" and cui["target"] == "DROP" and cui["interfaces"] == ["eno1"]
    assert "mdns" not in cui["services"] and {"https", "ssh", "cockpit"} <= set(cui["services"])
    assert p["log_denied"] == "unicast" and p["strict_forward_ports"] is True and p["guard"]["mode"] is None
    el9 = plan(dod=True, firewalld_version=(1, 3, 4))                 # no StrictForwardPorts: the nft guard instead
    assert el9["strict_forward_ports"] is None and el9["guard"]["mode"] == "all"
    assert "ct status dnat counter drop" in nl.guard_nft(el9["guard"])


def test_admin_subnet_moves_management_out_of_the_cui_zone():
    p = plan(dod=True, choices={"management": "subnet", "admin_subnets": ["10.9.0.5/24"]})
    assert p["restricted"] and p["admin_subnets"] == ["10.9.0.0/24"]
    assert not {"ssh", "cockpit"} & set(p["zones"][nl.ZONE_CUI]["services"])
    admin = p["zones"][nl.ZONE_ADMIN]
    assert admin["sources"] == ["10.9.0.0/24"] and {"ssh", "cockpit", "https"} <= set(admin["services"])
    assert nl.lockout(p, [("10.9.0.20", "eno1", "cockpit")]) == []
    assert nl.lockout(p, [("192.168.1.23", "eno1", "cockpit"), ("192.168.1.24", "eno1", "ssh")]) == \
        ["192.168.1.23 (Control Center)", "192.168.1.24 (SSH)"]
    assert nl.lockout(p, [("192.168.1.23", "enp9s0", "cockpit")]) == ["192.168.1.23 (Control Center)"]


def test_overlay_is_admin_only_in_dod_and_like_home_in_consumer():
    dod = plan(dod=True, remote={"overlay": True, "overlay_admin_only": True})
    assert dod["zones"][nl.ZONE_REMOTE]["services"] == ["ssh", "cockpit"]      # WireGuard: never CUI
    home = plan(remote={"overlay": True}, needs=[{"item": "https", "scope": "lan"}, {"item": "samba", "scope": "lan"}])
    assert {"https", "samba", "ssh", "cockpit"} <= set(home["zones"][nl.ZONE_REMOTE]["services"])
    assert home["zones"][nl.ZONE_REMOTE]["interfaces"] == ["tailscale0"]


def test_ipsec_pool_gets_no_split_tunnel_policies():
    p = plan(dod=True, remote={"ipsec_pool": "10.250.0.0/24"}, needs=[{"item": "ipsec", "scope": "all"},
                                                                    {"item": "https", "scope": "lan"}])
    assert p["zones"][nl.ZONE_VPN]["sources"] == ["10.250.0.0/24"]
    assert not {"ssh", "cockpit"} & set(p["zones"][nl.ZONE_VPN]["services"])
    cui, out = p["policies"][nl.POLICY_VPN_CUI], p["policies"][nl.POLICY_VPN_OUT]
    assert cui["target"] == "ACCEPT" and cui["egress"] == [nl.ZONE_CUI] and cui["priority"] < out["priority"]
    assert out["target"] == "REJECT" and out["egress"] == ["ANY"] and out["ingress"] == [nl.ZONE_VPN]


def test_router_mode_masquerades_and_forwards_home_to_internet():
    p = plan(router={"wan": "eno1", "lan": "enp2s0", "lan_network": "192.168.50.0/24", "ipv6": False},
             needs=[{"item": "https", "scope": "lan"}, {"item": "stun", "scope": "all"}])
    wan, lan = p["zones"][nl.ZONE_WAN], p["zones"][nl.ZONE_LAN]
    assert wan["interfaces"] == ["eno1"] and wan["masquerade"] and wan["target"] == "DROP"
    assert "stun" in wan["services"] and "https" not in wan["services"]
    assert lan["interfaces"] == ["enp2s0"] and {"dhcp", "dns"} <= set(lan["services"])
    pol = p["policies"][nl.POLICY_LAN_WAN]
    assert pol["ingress"] == [nl.ZONE_LAN] and pol["egress"] == [nl.ZONE_WAN] and pol["target"] == "ACCEPT"


def test_vpn_egress_kill_switches():
    p = plan(router={"wan": "eno1", "lan": "enp2s0", "lan_network": "192.168.50.0/24"},
             vpn_out={"iface": "quorate-vpn", "server": True, "devices": ["192.168.50.20"], "kill_switch": True,
                      "endpoint_addresses": ["203.0.113.9"], "endpoint_port": 51820})
    assert p["zones"][nl.ZONE_VPNOUT]["interfaces"] == ["quorate-vpn"] and p["zones"][nl.ZONE_VPNOUT]["masquerade"]
    assert p["ipsets"][nl.IPSET_VPNDEV]["entries"] == ["192.168.50.20"]
    dev, kill, host = (p["policies"][n] for n in (nl.POLICY_VPN_DEV, nl.POLICY_KILL, nl.POLICY_KILLHOST))
    assert dev["egress"] == [nl.ZONE_VPNOUT] and dev["rules"][0]["source"] == {"ipset": nl.IPSET_VPNDEV}
    assert kill["egress"] == [nl.ZONE_WAN] and kill["rules"][0]["action"] == "reject"
    assert host["ingress"] == ["HOST"] and host["egress"] == [nl.ZONE_WAN] and host["target"] == "REJECT"
    assert {"family": "ipv4", "destination": "203.0.113.9", "port": "51820/udp", "action": "accept"} in host["rules"]


def test_egress_allow_list_is_a_host_policy():
    p = plan(dod=True, choices={"egress": "allowlist", "egress_resolved": ["198.51.100.7/32", "2001:db8::7/128"],
                                "egress_dns": ["192.168.1.1"], "log_denied": "unicast"})
    pol = p["policies"][nl.POLICY_EGRESS]
    assert pol["ingress"] == ["HOST"] and pol["egress"] == ["ANY"] and pol["target"] == "REJECT"
    assert p["ipsets"][nl.IPSET_EGRESS4]["entries"] == ["198.51.100.7/32"]
    assert p["ipsets"][nl.IPSET_EGRESS6]["entries"] == ["2001:db8::7/128"]
    kinds = [(r.get("destination"), r.get("service"), r["action"]) for r in pol["rules"]]
    assert ({"ipset": nl.IPSET_EGRESS4}, None, "accept") in kinds and ("192.168.1.1", "dns", "accept") in kinds
    assert ("192.168.1.0/24", None, "accept") in kinds and all(r["action"] == "accept" for r in pol["rules"])


def test_xml_is_firewalld_shaped():
    p = plan(dod=True, choices={"management": "subnet", "admin_subnets": ["10.9.0.0/24"], "egress": "allowlist",
                                "egress_resolved": ["198.51.100.7/32"]}, remote={"ipsec_pool": "10.250.0.0/24"})
    for z in p["zones"].values():
        el = ET.fromstring(nl.zone_xml(z))
        assert el.tag == "zone" and el.get("target") in ("default", "DROP", "ACCEPT", "%%REJECT%%")
        assert el.find("short").text
    for pol in p["policies"].values():
        el = ET.fromstring(nl.policy_xml(pol))
        assert el.tag == "policy" and el.find("ingress-zone") is not None and int(el.get("priority")) < 0
    egress = ET.fromstring(nl.policy_xml(p["policies"][nl.POLICY_EGRESS]))
    assert egress.find("rule/destination").get("ipset") == nl.IPSET_EGRESS4
    ipset = ET.fromstring(nl.ipset_xml(p["ipsets"][nl.IPSET_EGRESS4]))
    assert ipset.get("type") == "hash:net" and ipset.find("entry").text == "198.51.100.7/32"


def test_guard_blocks_only_routed_app_ports():
    text = nl.guard_nft({"mode": "routed", "tcp": [5001, 8989]})
    assert "elements = { 5001, 8989 }" in text and "ct original proto-dst @app_ports" in text
    assert 'iifname "br-*" accept' in text and "delete table inet quorate_guard" in text
    assert nl.guard_nft({"mode": "routed", "tcp": []}) is None and nl.guard_nft({"mode": None}) is None


def test_set_conf_replaces_or_adds():
    text = "# c\nDefaultZone=public\n#LogDenied=off\n"
    out = set_conf(set_conf(set_conf(text, "DefaultZone", "drop"), "LogDenied", "all"), "StrictForwardPorts", "yes")
    assert out == "# c\nDefaultZone=drop\nLogDenied=all\nStrictForwardPorts=yes\n"


# ------------------------------------------------------------------------------------------------ whole applies
def test_consumer_apply_writes_zones_and_closes_app_ports(tmp_path):
    ctx = net_server(tmp_path)
    assert apply(ctx, **FULL, firewall={"enabled": True, "gateway_only": True}), "\n".join(ctx.lines)
    lan = zone(tmp_path, nl.ZONE_LAN)
    assert lan.find("interface").get("name") == "eno1"
    assert {"http", "https", "samba", "ssh", "cockpit", "mdns", "dns", "plex"} <= services_of(lan)
    assert "quorate" not in services_of(lan)
    conf = (tmp_path / "etc/firewalld/firewalld.conf").read_text()
    assert "DefaultZone=quorate-lan" in conf and "StrictForwardPorts=no" in conf
    guard = (tmp_path / "etc/quorate/firewall/guard.nft").read_text()
    ports = json.loads(json.dumps(guard.split("elements = { ")[1].split(" }")[0].split(", ")))
    assert "8989" in ports and "5001" in ports and "8096" not in ports      # Sonarr, Dockge closed; Jellyfin kept
    assert "32400" not in ports                                             # Plex: host network, its own zone rule
    c = cmds(ctx)
    assert "firewall-cmd --check-config" in c and "systemctl enable quorate-firewall-guard.service" in c
    assert "nmcli connection modify Wired connection 1 connection.zone quorate-lan" in c
    reqs = json.loads((tmp_path / "etc/quorate/firewall-requests.json").read_text())["requests"]
    assert reqs["gateway"] == ["http", "https"] and reqs["share"] == ["samba"]
    assert any(line.startswith("» Firewall: quorate-lan") for line in ctx.lines)
    assert not (tmp_path / "var/lib/quorate/pending/firewall.json").exists()   # nothing narrowed: no timer


def test_provider_records_requests_and_ignores_quorate1(tmp_path):
    ctx = net_server(tmp_path)
    assert apply(ctx, **FULL, firewall={"enabled": True}), "\n".join(ctx.lines)
    ctx2 = net_server(tmp_path, mounted=True)
    from quorate.engine import Engine
    eng = Engine(ctx2)
    assert isinstance(ctx2.firewall, FirewallProvider)
    ctx2.gateway.begin("files")
    ctx2.firewall.allow("2049/tcp")
    ctx2.firewall.allow("quorate")
    reqs = json.loads((tmp_path / "etc/quorate/firewall-requests.json").read_text())["requests"]
    assert reqs["files"] == ["2049/tcp"]
    c = cmds(ctx2)
    assert "firewall-cmd --zone=quorate-lan --permanent --add-port=2049/tcp" in c
    assert not any("add-service=quorate" in x for x in c)
    with pytest.raises(Exception):
        ctx2.firewall.allow("not a service!")
    assert eng.by_id["firewall"]


def test_switching_the_firewall_off_goes_back_to_public(tmp_path):
    ctx = net_server(tmp_path)
    assert apply(ctx, **FULL, firewall={"enabled": True, "gateway_only": True})
    ctx2 = net_server(tmp_path, mounted=True)
    assert apply(ctx2, firewall={"enabled": False}), "\n".join(ctx2.lines)
    assert not list((tmp_path / "etc/firewalld/zones").glob("quorate-*.xml"))
    assert "DefaultZone=public" in (tmp_path / "etc/firewalld/firewalld.conf").read_text()
    assert not (tmp_path / "etc/quorate/firewall/guard.nft").exists()
    c = cmds(ctx2)
    assert "firewall-cmd --zone=public --permanent --add-service=quorate" in c     # Quorate 1 behaviour is back
    assert "nmcli connection modify Wired connection 1 connection.zone " in c


def test_dod_apply_nist_profile_and_controls(tmp_path):
    ctx = net_server(tmp_path, "dod-server", base="el", firewalld="2.4.3", peers=["192.168.1.23:9090"])
    assert apply(ctx, stacks={}, firewall={"enabled": True}), "\n".join(ctx.lines)
    cui = zone(tmp_path, nl.ZONE_CUI)
    assert cui.get("target") == "DROP" and {"https", "ssh", "cockpit"} <= services_of(cui)
    conf = (tmp_path / "etc/firewalld/firewalld.conf").read_text()
    assert "DefaultZone=drop" in conf and "LogDenied=unicast" in conf and "StrictForwardPorts=yes" in conf
    assert not (tmp_path / "var/lib/quorate/pending/firewall.json").exists()     # the browser was checked: no timer
    status = Firewall().status(ctx.scoped("firewall"))
    controls = {c["id"]: c for c in status["controls"]}
    assert {"3.13.1", "3.13.6", "3.4.7", "3.13.3", "3.14.6", "3.3.1", "3.1.20", "3.1.3"} <= set(controls)
    assert all(c["state"] in ("met", "partial", "not_met") and c["evidence"] for c in controls.values())
    assert controls["3.13.6"]["state"] == "met" and controls["3.13.3"]["state"] == "not_met"


def test_dod_without_a_visible_session_arms_the_undo_timer(tmp_path):
    ctx = net_server(tmp_path, "dod-server", base="el", firewalld="2.4.3")
    assert apply(ctx, stacks={}, firewall={"enabled": True}), "\n".join(ctx.lines)
    pending = json.loads((tmp_path / "var/lib/quorate/pending/firewall.json").read_text())
    assert pending["deadline"] > 0 and "/etc/firewalld/firewalld.conf" in pending["files"]
    assert any(c.startswith("systemd-run --unit=quorate-revert-firewall --on-active=120s") and
               c.endswith("quorate-setup action firewall revert") for c in cmds(ctx))
    assert any("press Keep within 2 minutes" in line for line in ctx.lines)
    out = action(ctx, "firewall", "confirm")
    assert out["ok"] and not (tmp_path / "var/lib/quorate/pending/firewall.json").exists()


def test_admin_subnet_refuses_to_lock_out_the_browser(tmp_path):
    ctx = net_server(tmp_path, "dod-server", base="el", peers=["192.168.1.23:9090"])
    assert not apply(ctx, stacks={}, firewall={"enabled": True, "management": "subnet",
                                               "admin_subnets": ["10.9.0.0/24"]})
    assert any("This would cut off 192.168.1.23 (Control Center)" in line for line in ctx.lines)
    assert not (tmp_path / "etc/firewalld/zones/quorate-admin.xml").exists()


def test_admin_subnet_change_is_undone_unless_kept(tmp_path):
    ctx = net_server(tmp_path, "dod-server", base="el", peers=["192.168.1.23:9090"])
    conf = tmp_path / "etc/firewalld/firewalld.conf"
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text("DefaultZone=public\nLogDenied=off\n")
    assert apply(ctx, stacks={}, firewall={"enabled": True, "management": "subnet",
                                           "admin_subnets": ["192.168.1.0/24"]}), "\n".join(ctx.lines)
    admin = zone(tmp_path, nl.ZONE_ADMIN)
    assert admin.find("source").get("address") == "192.168.1.0/24" and "cockpit" in services_of(admin)
    assert "cockpit" not in services_of(zone(tmp_path, nl.ZONE_CUI))
    assert (tmp_path / "var/lib/quorate/pending/firewall.json").exists()
    out = action(ctx, "firewall", "revert")                     # what the timer runs
    assert out["ok"] and conf.read_text() == "DefaultZone=public\nLogDenied=off\n"
    assert not list((tmp_path / "etc/firewalld/zones").glob("quorate-*.xml"))   # made during the change: gone
    assert "firewall-cmd --reload" in cmds(ctx)


def test_enclave_vlan_and_egress_allow_list(tmp_path):
    ctx = net_server(tmp_path, "dod-server", base="el", peers=["192.168.1.23:9090"])
    ctx.runner.on("getent", "ahosts", "repo.almalinux.org",
                  stdout="198.51.100.7    STREAM repo.almalinux.org\n2001:db8::7  STREAM repo.almalinux.org\n")
    ctx.runner.on("nmcli", "-t", "-f", "NAME", "connection", "show", "quorate-cui", rc=10)
    assert apply(ctx, stacks={}, firewall={
        "enabled": True, "enclave": True, "enclave_parent": "eno1", "enclave_vlan": 30,
        "enclave_address": "10.30.0.10/24", "egress": "allowlist", "egress_allow": ["repo.almalinux.org"],
        "egress_dns": ["192.168.1.1"]}), "\n".join(ctx.lines)
    assert zone(tmp_path, nl.ZONE_CUI).find("interface").get("name") == "eno1.30"
    lan = zone(tmp_path, nl.ZONE_LAN)
    assert lan.find("interface").get("name") == "eno1" and "https" not in services_of(lan)
    assert any(c.startswith("nmcli connection add type vlan con-name quorate-cui ifname eno1.30 dev eno1 id 30")
               for c in cmds(ctx))
    ipset = ET.fromstring((tmp_path / "etc/firewalld/ipsets/quorate-egress4.xml").read_text())
    assert [e.text for e in ipset.findall("entry")] == ["198.51.100.7/32"]
    assert (tmp_path / "etc/firewalld/policies/quorate-egress.xml").exists()
    assert (tmp_path / "var/lib/quorate/pending/firewall.json").exists()       # a VLAN appeared: undo unless kept
    status = Firewall().status(ctx.scoped("firewall"))
    controls = {c["id"]: c for c in status["controls"]}
    assert controls["3.1.20"]["state"] == "met" and "eno1.30" in controls["3.1.3"]["detail"]


def test_check_config_failure_keeps_the_old_rules(tmp_path):
    ctx = net_server(tmp_path)
    ctx.runner.on("firewall-cmd", "--check-config", rc=1, stderr="Error: INVALID_ZONE: quorate-lan")
    assert not apply(ctx, **FULL, firewall={"enabled": True})
    assert any("firewalld refused the new rules, so the old ones stay" in line for line in ctx.lines)
    assert not list((tmp_path / "etc/firewalld/zones").glob("quorate-*.xml"))


def test_schema_per_edition(tmp_path):
    from quorate.engine import Engine
    for edition, base in (("consumer-server", "fedora"), ("dod-server", "el")):
        ctx = net_server(tmp_path / edition, edition, base=base)
        s = Engine(ctx).schema()
        fw = next(m for m in s["modules"] if m["id"] == "firewall")
        keys = {f["key"] for f in fw["fields"]}
        assert fw["group"] == "Security" and fw["optional"] and fw["default_enabled"]
        assert ("gateway_only" in keys) is (edition == "consumer-server")
        assert ({"egress", "enclave", "enclave_vlan"} <= keys) is (edition == "dod-server")
        assert {"management", "admin_subnets", "open_ports"} <= keys


def test_checkpoint_is_used_for_the_vlan(tmp_path):
    ctx = net_server(tmp_path, "dod-server", base="el", peers=["192.168.1.23:9090"])
    ctx.runner.on("nmcli", "-t", "-f", "NAME", "connection", "show", "quorate-cui", rc=10)
    assert apply(ctx, stacks={}, firewall={"enabled": True, "enclave": True, "enclave_parent": "eno1",
                                           "enclave_vlan": 30, "enclave_address": "10.30.0.10/24"})
    state = json.loads((tmp_path / "var/lib/quorate/pending/firewall.json").read_text())
    assert state["checkpoint"] == CHECKPOINT
    set_peers(ctx, [])
    assert action(ctx, "firewall", "revert")["ok"]
    assert f"busctl call org.freedesktop.NetworkManager /org/freedesktop/NetworkManager " \
           f"org.freedesktop.NetworkManager CheckpointRollback o {CHECKPOINT}" in cmds(ctx)
