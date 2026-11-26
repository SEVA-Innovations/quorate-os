#!/usr/bin/python3
"""Write tests/ui/network-samples.json: what S1's pages read, for the jsdom tests and the screenshots.

The `status` parts (modules.network, .firewall, .remote-access) come from the real modules in a dry run (a small
home server, and a DOD server with administrator networks, an outgoing allow list and IPsec), so the pages are tested
against what `quorate-setup status` really returns. Devices, people and enrolment results are samples (no real
names, keys or addresses).  Run:  python3 tests/ui/network_samples.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from netcommon import net_server, request  # noqa: E402
from quorate.engine import Engine  # noqa: E402

OUT = HERE / "network-samples.json"
ROUTES = ["homepage", "dockge", "dozzle", "portainer", "jellyfin", "plex", "seerr", "sonarr", "radarr", "adguard",
          "uptime", "chat", "auth", "headscale"]


def statuses(edition: str) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="s1-samples-"))
    dod = edition.startswith("dod")
    ctx = net_server(tmp, edition, base="el" if dod else "fedora", firewalld="2.4.3" if dod else "2.5.2",
                     peers=["192.168.1.23:9090"], real=("openssl",) if dod else ())
    ctx.runner.on("systemctl", "is-active", stdout="active\n")
    if dod:                                         # FIPS mode, as the DOD installer sets it
        (tmp / "proc/sys/crypto").mkdir(parents=True, exist_ok=True)
        (tmp / "proc/sys/crypto/fips_enabled").write_text("1\n")
    ctx.runner.on("getent", "ahosts", "repo.almalinux.org", stdout="198.51.100.7 STREAM repo.almalinux.org\n")
    ctx.runner.on("tailscale", "status", stdout=json.dumps({"BackendState": "Running", "Self": {
        "TailscaleIPs": ["100.101.12.7"], "DNSName": "quorate.tail1a2b.ts.net."}}))
    ctx.runner.on("docker", "ps", stdout="")
    if dod:
        mods = {"stacks": {}, "network": {"enabled": True, "forwarders": ["192.168.1.1"]},
                "firewall": {"enabled": True, "management": "subnet", "admin_subnets": ["192.168.1.0/24"],
                             "egress": "allowlist", "egress_allow": ["repo.almalinux.org"],
                             "egress_dns": ["192.168.1.1"]},
                "remote-access": {"enabled": True, "ipsec": True, "ipsec_public": "vpn.example.mil"}}
    else:
        mods = {"stacks": {"media": True, "arr": True}, "firewall": {"enabled": True, "gateway_only": True},
                "network": {"dhcp_server": True, "dhcp_range": "100-199", "reservations": [
                    {"name": "Lounge TV", "mac": "aa:bb:cc:00:00:01", "address": "192.168.1.50", "owner": "aroha"}]}}
    Engine(ctx).apply(request(**mods))
    domain = ctx.domain
    routes = json.loads((tmp / "etc/quorate/routes.json").read_text())
    have = {r["host"] for r in routes["routes"]}
    for name in ROUTES:
        host = f"{name}.{domain}"
        if host not in have and (not dod or name in ("homepage", "dozzle", "uptime", "chat", "auth")):
            routes["routes"].append({"host": host, "name": name, "module": "ai" if name == "chat" else
                                     "identity" if name == "auth" else "stacks", "upstream": "http://127.0.0.1:1"})
    (tmp / "etc/quorate/routes.json").write_text(json.dumps(routes))
    status = Engine(ctx).status()
    out = {k: status["modules"][k] for k in ("network", "firewall", "remote-access")}
    out["network"]["dns"]["running"] = True                 # the containers run on a real server
    out["state"] = {k: {"enabled": status["state"][k]["enabled"]} for k in ("network", "firewall", "remote-access")}
    if not dod:
        out["remote-access"]["tailscale"] = {"installed": True, "state": "Running", "auth_url": "",
                                             "ips": ["100.101.12.7"], "name": "quorate.tail1a2b.ts.net"}
        out["remote-access"]["devices"] = 6
        out["network"]["vpn"].update(imported=True, endpoint="nz87.vpn.example.net:51820")
    else:
        out["remote-access"]["devices"] = 3
    return out


def main() -> None:
    consumer, dod = statuses("consumer-server"), statuses("dod-server")
    samples = {
        "consumer": {
            "status": consumer,
            "people": [{"username": "jim", "name": "Jim"}, {"username": "aroha", "name": "Aroha"},
                       {"username": "mia", "name": "Mia"}],
            "devices": [
                {"id": "ts:n1", "name": "Jim's iPhone", "owner": "jim", "kind": "phone", "address": "100.101.12.9",
                 "online": True, "last_seen": None, "via": "tailscale"},
                {"id": "ts:n2", "name": "Work laptop", "owner": "jim", "kind": "laptop", "address": "100.101.12.11",
                 "online": False, "last_seen": "2026-11-25T21:04:00Z", "via": "tailscale"},
                {"id": "ts:n3", "name": "Aroha's Pixel", "owner": "aroha", "kind": "phone",
                 "address": "100.101.12.14", "online": True, "last_seen": None, "via": "tailscale"},
                {"id": "lan:aa:bb:cc:00:00:01", "name": "Lounge TV", "owner": "aroha", "kind": "tv",
                 "address": "192.168.1.50", "online": True, "last_seen": None, "via": "lan"},
                {"id": "tailscale-mia-ipad-1a2b", "name": "Mia's iPad", "owner": "mia", "kind": "phone", "address": "",
                 "online": False, "last_seen": None, "via": "tailscale", "pending": True},
                {"id": "ts:n5", "name": "Bach", "owner": "mia", "kind": "laptop", "address": "100.101.12.20",
                 "online": False, "last_seen": "2026-11-12T08:30:00Z", "via": "tailscale"}],
            "methods": ["tailscale"],
            "enroll": {"ok": True, "message": "Install Tailscale on the device, open it and sign in with the account "
                       "this server uses. The device shows up here once it is in.",
                       "url": "https://tailscale.com/download", "qr": "https://tailscale.com/download",
                       "qr_label": "Scan on the device", "values": {"expires_at": None}},
        },
        "dod": {
            "status": dod,
            "people": [{"username": "j.rivera", "name": "J. Rivera"}, {"username": "s.patel", "name": "S. Patel"}],
            "devices": [
                {"id": "ipsec-j-rivera-field-laptop-0a1b", "name": "Field laptop", "owner": "j.rivera",
                 "kind": "laptop", "address": "10.250.0.10", "online": True, "last_seen": None, "via": "ipsec"},
                {"id": "ipsec-j-rivera-phone-77c2", "name": "Duty phone", "owner": "j.rivera", "kind": "phone",
                 "address": "", "online": False, "last_seen": "2026-11-25T14:10:00Z", "via": "ipsec"},
                {"id": "ipsec-s-patel-analyst-ws-19f0", "name": "Analyst workstation", "owner": "s.patel",
                 "kind": "laptop", "address": "10.250.0.11", "online": True, "last_seen": None, "via": "ipsec"}],
            "methods": ["ipsec"],
            "enroll": {"ok": True, "message": "Install this server's certificate first (the code), then the profile "
                       "for the device: iPhone/iPad/Mac the .mobileconfig, Android the .sswan (strongSwan app), "
                       "others the .p12. The password opens the profile once.",
                       "url": "http://192.168.1.10/quorate-ca.crt", "qr": "http://192.168.1.10/quorate-ca.crt",
                       "qr_label": "Trust this server first", "secret": "kR3-v9Qm-7TzP", "secret_label":
                       "Profile password", "values": {"expires_at": "2027-12-28T10:00:00Z", "files": [
                           {"name": "field-tablet.p12", "path": "/var/lib/quorate/devices/x/field-tablet.p12"},
                           {"name": "field-tablet.sswan", "path": "/var/lib/quorate/devices/x/field-tablet.sswan"},
                           {"name": "field-tablet.mobileconfig",
                            "path": "/var/lib/quorate/devices/x/field-tablet.mobileconfig"}]}},
        },
    }
    OUT.write_text(json.dumps(samples, indent=1, sort_keys=True) + "\n")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
