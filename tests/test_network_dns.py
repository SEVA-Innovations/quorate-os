"""DNS for the LAN (S1): a record for every gateway route in /etc/quorate/routes.json, AdGuard Home on consumer
editions (behind the gateway, set up through its API, password only on stdin), unbound on DOD editions."""
from __future__ import annotations

import json

from netcommon import action, apply, cmds, net_server
from quorate.modules import _netlib as nl
from quorate.modules.network import ADGUARD_SECRET, Network, curl_config

ROUTES = {"domain": "quorate.home.arpa", "domains": ["quorate.home.arpa"], "routes": [
    {"host": "jellyfin.quorate.home.arpa", "module": "stacks"}, {"host": "adguard.quorate.home.arpa",
                                                                 "module": "network"},
    {"host": "chat.quorate.home.arpa", "module": "ai"}, {"host": "evil.example.com", "module": "x"}]}


def test_a_record_for_every_route():
    recs = nl.dns_records(ROUTES, "192.168.1.10", hostname="quorate", domain="quorate.home.arpa",
                          extra=[{"name": "printer", "address": "192.168.1.40"}, {"name": "bad", "address": "x"}])
    names = {r["name"]: r for r in recs}
    assert set(names) == {"quorate.home.arpa", "quorate.quorate.home.arpa", "jellyfin.quorate.home.arpa",
                          "adguard.quorate.home.arpa", "chat.quorate.home.arpa", "printer.quorate.home.arpa"}
    assert names["chat.quorate.home.arpa"] == {"name": "chat.quorate.home.arpa", "address": "192.168.1.10",
                                               "source": "ai"}
    assert names["printer.quorate.home.arpa"]["address"] == "192.168.1.40"
    assert nl.dns_records(ROUTES, None, hostname="q", domain="quorate.home.arpa") == []


def test_unbound_conf():
    recs = nl.dns_records(ROUTES, "10.0.0.5", hostname="q", domain="quorate.home.arpa")
    text = nl.unbound_conf(recs, domain="quorate.home.arpa", listen=["127.0.0.1", "10.0.0.5"],
                           access=["10.0.0.0/24"], forwarders=["10.0.0.1"], dnssec=True)
    assert 'local-zone: "quorate.home.arpa." static' in text
    assert 'local-data: "jellyfin.quorate.home.arpa. A 10.0.0.5"' in text
    assert 'local-data-ptr: "10.0.0.5 jellyfin.quorate.home.arpa"' in text
    assert "interface: 10.0.0.5" in text and "access-control: 10.0.0.0/24 allow" in text
    assert "forward-zone:" in text and "forward-addr: 10.0.0.1" in text and "module-config" not in text
    off = nl.unbound_conf(recs, domain="quorate.home.arpa", listen=[], access=[], forwarders=[], dnssec=False,
                          tls_forward=True)
    assert 'module-config: "iterator"' in off and "forward-zone" not in off


def test_curl_config_keeps_the_password_off_the_command_line():
    cfg = curl_config("http://127.0.0.1:3080/control/rewrite/add", auth=("admin", 'p"w\\x'), method="POST",
                      data={"domain": "a", "answer": "b"})
    assert 'user = "admin:p\\"w\\\\x"' in cfg and "request = POST" in cfg
    assert 'data = "{\\"domain\\": \\"a\\", \\"answer\\": \\"b\\"}"' in cfg


def test_consumer_dns_is_adguard_behind_the_gateway(tmp_path):
    ctx = net_server(tmp_path)
    assert apply(ctx, stacks={}), "\n".join(ctx.lines)           # the network module is on by default
    c = cmds(ctx)
    assert (tmp_path / "srv/stacks/network/compose.yaml").is_file()
    compose = (tmp_path / "srv/stacks/network/compose.yaml").read_text()
    assert "127.0.0.1:3080" in compose and "adguardhome:v1.0.0" in compose
    assert "DNSStubListener=no" in (tmp_path / "etc/systemd/resolved.conf.d/91-quorate-dns.conf").read_text()
    password = ctx.secrets.get(ADGUARD_SECRET)
    assert password and len(password) >= 20
    assert not any(password in x for x in c)                         # never on a command line
    configure = [call for call in ctx.runner.find("curl", "-K", "-") if "install/configure" in (call.input or "")]
    assert configure and password in configure[0].input
    routes = json.loads((tmp_path / "etc/quorate/routes.json").read_text())
    assert any(r["host"] == "adguard.quorate.home.arpa" and r["upstream"] == "http://127.0.0.1:3080"
               for r in routes["routes"])
    assert "systemctl enable --now quorate-dns-sync.path" in c
    unit = (tmp_path / "etc/systemd/system/quorate-dns-sync.path").read_text()
    assert "PathChanged=/etc/quorate/routes.json" in unit
    setup = json.loads((tmp_path / "etc/quorate/setup.json").read_text())
    assert password not in json.dumps(setup)


def test_sync_adds_new_routes_and_removes_only_its_own(tmp_path):
    ctx = net_server(tmp_path)
    assert apply(ctx, stacks={})
    ctx.secrets.set(ADGUARD_SECRET, "x" * 24)
    (tmp_path / "etc/quorate/routes.json").write_text(json.dumps(ROUTES))
    have = [{"domain": "old.quorate.home.arpa", "answer": "192.168.1.10"},       # ours, gone from the routes
            {"domain": "nas.example.org", "answer": "192.168.1.10"},             # the person's: left alone
            {"domain": "jellyfin.quorate.home.arpa", "answer": "192.168.1.10"}]
    ctx.runner.on("curl", "-K", "-", reply=lambda cmd, inp: (0, json.dumps(have) if "rewrite/list" in inp else "{}",
                                                            ""))
    out = action(ctx, "network", "sync_dns")
    assert out["ok"] and out["values"]["records"] == 5
    sent = [call.input for call in ctx.runner.find("curl", "-K", "-")]
    adds = [s for s in sent if "rewrite/add" in s]
    deletes = [s for s in sent if "rewrite/delete" in s]
    assert any("chat.quorate.home.arpa" in s for s in adds) and not any("jellyfin" in s for s in adds)
    assert any("old.quorate.home.arpa" in s for s in deletes) and not any("nas.example.org" in s for s in deletes)
    status = Network().status(ctx.scoped("network"))
    assert status["dns"]["enabled"] and len(status["dns"]["records"]) == 5


def test_dod_dns_is_unbound(tmp_path):
    ctx = net_server(tmp_path, "dod-server", base="el", firewalld="2.4.3", peers=["192.168.1.23:9090"])
    assert apply(ctx, stacks={}, network={"enabled": True, "forwarders": ["192.168.1.1"]}), "\n".join(ctx.lines)
    text = (tmp_path / "etc/unbound/conf.d/quorate.conf").read_text()
    assert 'local-zone: "quorate.internal." static' in text and "interface: 192.168.1.10" in text
    assert "forward-addr: 192.168.1.1" in text and "access-control: 192.168.1.0/24 allow" in text
    c = cmds(ctx)
    assert "unbound-checkconf" in c and "systemctl enable --now unbound" in c
    assert not (tmp_path / "srv/stacks/network").exists()            # no AdGuard Home in DOD editions
    assert "dns" in {s.get("name") for s in __import__("netcommon").zone(tmp_path, nl.ZONE_CUI).findall("service")}
    # routes appear: the sync (path unit) writes them
    (tmp_path / "etc/quorate/routes.json").write_text(json.dumps(
        {"domain": "quorate.internal", "domains": ["quorate.internal"],
         "routes": [{"host": "cipher.quorate.internal", "module": "cipher"}]}))
    assert action(ctx, "network", "sync_dns")["ok"]
    assert 'local-data: "cipher.quorate.internal. A 192.168.1.10"' in \
        (tmp_path / "etc/unbound/conf.d/quorate.conf").read_text()


def test_unbound_refusing_its_settings_is_said(tmp_path):
    ctx = net_server(tmp_path, "dod-server", base="el", peers=["192.168.1.23:9090"])
    ctx.runner.on("unbound-checkconf", rc=1, stderr="syntax error")
    assert not apply(ctx, stacks={}, network={"enabled": True})
    assert any("unbound refused its settings" in line for line in ctx.lines)
    assert not (tmp_path / "etc/unbound/conf.d/quorate.conf").exists()


def test_dns_off_stops_adguard(tmp_path):
    ctx = net_server(tmp_path)
    assert apply(ctx, stacks={})
    ctx2 = net_server(tmp_path, mounted=True)
    assert apply(ctx2, network={"dns": False}), "\n".join(ctx2.lines)
    assert any("/srv/stacks/network" in c and c.endswith(" down") for c in cmds(ctx2))
    assert not (tmp_path / "etc/systemd/resolved.conf.d/91-quorate-dns.conf").exists()
    assert not (tmp_path / "etc/systemd/system/quorate-dns-sync.path").exists()


def test_headscale_records_use_the_tailnet_address():
    recs = nl.dns_records(ROUTES, "192.168.1.10", hostname="q", domain="quorate.home.arpa",
                          extra=[{"name": "printer", "address": "192.168.1.40"}])
    out = nl.headscale_records(recs, "100.64.0.1")
    assert {"name": "jellyfin.quorate.home.arpa", "type": "A", "value": "100.64.0.1"} in out
    assert not any(r["name"].startswith("printer") for r in out)
