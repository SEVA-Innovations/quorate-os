"""Remote access and devices (S1): the action contracts of blueprint 3.9a (list_devices, enroll_device,
remove_device), Tailscale, Headscale and IPsec for CUI (certificates from this server's CA, made with the real
openssl in a temporary root), the trust-this-server QR, and the NIST SP 800-171 evidence."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from netcommon import action, apply, cmds, net_server
from quorate.modules import _netlib as nl
from quorate.modules.remote_access import IPSEC_CONF, RemoteAccess

DEVICE_KEYS = {"id", "name", "owner", "kind", "address", "online", "last_seen", "via"}
TS_STATUS = {"BackendState": "Running", "Self": {"TailscaleIPs": ["100.101.12.7"], "DNSName": "quorate.tail1.ts.net."},
             "User": {"11": {"LoginName": "jim@example.com", "DisplayName": "Jim"}},
             "Peer": {"k1": {"ID": "n123", "HostName": "Jims-iPhone", "DNSName": "jims-iphone.tail1.ts.net.",
                             "OS": "iOS", "UserID": 11, "TailscaleIPs": ["100.101.12.9"], "Online": True,
                             "LastSeen": "2026-11-26T03:00:00Z"},
                      "k2": {"ID": "n124", "HostName": "living-room", "OS": "linux", "UserID": 11,
                             "TailscaleIPs": ["100.101.12.10"], "Online": False, "LastSeen": "2026-11-20T03:00:00Z"}}}
openssl = pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")


def hs_fake(ctx, nodes=None):
    users = []

    def reply(cmd, _in):
        args = cmd[4:]
        if args[:2] == ["users", "list"]:
            return 0, json.dumps(users), ""
        if args[:2] == ["users", "create"]:
            users.append({"id": len(users) + 1, "name": args[2]})
            return 0, json.dumps(users[-1]), ""
        if args[:2] == ["preauthkeys", "create"]:
            return 0, json.dumps({"id": "42", "key": "hskey-auth-0123456789abcdef", "expiration":
                                  "2026-11-27T03:00:00Z", "user": {"id": args[3]}}), ""
        if args[:2] == ["nodes", "list"]:
            return 0, json.dumps(nodes or []), ""
        return 0, "{}", ""
    ctx.runner.on("docker", "exec", "headscale", "headscale", reply=reply)
    return users


# ------------------------------------------------------------------------------------------------ Tailscale
def test_tailscale_devices_and_enrolment(tmp_path):
    ctx = net_server(tmp_path)
    ctx.runner.on("tailscale", "status", stdout=json.dumps(TS_STATUS))
    assert apply(ctx, stacks={}), "\n".join(ctx.lines)
    out = action(ctx, "remote-access", "enroll_device", {"owner": "aroha", "name": "Living room", "kind": "tv"})
    assert out["ok"] and out["qr"] == out["url"] == "https://tailscale.com/download" and "message" in out
    assert "expires_at" in out["values"] and "secret" not in out
    devices = action(ctx, "remote-access", "list_devices")["values"]["devices"]
    assert all(DEVICE_KEYS <= set(d) for d in devices)
    phone = next(d for d in devices if d["name"] == "Jims-iPhone")
    assert phone == {"id": "ts:n123", "name": "Jims-iPhone", "owner": "jim", "kind": "phone",
                     "address": "100.101.12.9", "online": True, "last_seen": None, "via": "tailscale"}
    tv = next(d for d in devices if d["id"] == "ts:n124")            # matched to the enrolment by its name
    assert tv["owner"] == "aroha" and tv["kind"] == "tv" and tv["name"] == "Living room" and not tv["online"]
    gone = action(ctx, "remote-access", "remove_device", {"id": "ts:n123"})
    assert gone["ok"] and "admin console" in gone["message"]


def test_connect_gives_a_qr_and_login_keeps_quorate1(tmp_path):
    ctx = net_server(tmp_path)
    ctx.runner.on("tailscale", "status", stdout=json.dumps({"BackendState": "NeedsLogin",
                                                            "AuthURL": "https://login.tailscale.com/a/1f2e"}))
    out = action(ctx, "remote-access", "connect", {"ssh": False})
    assert out["qr"] == out["url"] == "https://login.tailscale.com/a/1f2e" and out["values"]["auth_url"]
    assert action(ctx, "remote-access", "login", {}) == {"state": "NeedsLogin",
                                                         "auth_url": "https://login.tailscale.com/a/1f2e"}


def test_tailscale0_goes_in_the_remote_zone(tmp_path):
    ctx = net_server(tmp_path)
    assert apply(ctx, stacks={}), "\n".join(ctx.lines)
    remote = (tmp_path / "etc/firewalld/zones/quorate-remote.xml").read_text()
    assert '<interface name="tailscale0"/>' in remote and '<service name="https"/>' in remote
    assert not any("--zone=trusted" in c for c in cmds(ctx))      # not Quorate 1's trusted zone any more


def test_trust_qr_points_at_the_ca(tmp_path):
    ctx = net_server(tmp_path)
    out = action(ctx, "remote-access", "trust")
    assert out["qr"] == out["url"] == "http://192.168.1.10/quorate-ca.crt" and out["values"]["ca_url"]


# ------------------------------------------------------------------------------------------------ Headscale
def test_headscale_setup_enrol_list_remove(tmp_path):
    ctx = net_server(tmp_path)
    hs_fake(ctx)
    # without Accounts (identity off; it is on by default since S2): Headscale keeps its own keys, no OIDC
    ok = apply(ctx, stacks={}, identity={"enabled": False},
               **{"remote-access": {"provider": "headscale", "relay": "embedded", "derp_ipv4": "203.0.113.5"}})
    assert ok, "\n".join(ctx.lines)
    cfg = json.loads((tmp_path / "srv/appdata/headscale/config/config.yaml").read_text().split("\n", 1)[1])
    assert cfg["server_url"] == "https://headscale.quorate.home.arpa" and cfg["listen_addr"] == "0.0.0.0:8700"
    assert cfg["derp"]["server"]["enabled"] and cfg["derp"]["urls"] == [] and cfg["derp"]["server"]["ipv4"] == \
        "203.0.113.5"
    assert cfg["dns"]["nameservers"]["split"] == {"quorate.home.arpa": ["192.168.1.10"]} and "oidc" not in cfg
    routes = json.loads((tmp_path / "etc/quorate/routes.json").read_text())["routes"]
    assert any(r["host"] == "headscale.quorate.home.arpa" and r["upstream"] == "http://127.0.0.1:8700" for r in routes)
    oidc = json.loads((tmp_path / "etc/quorate/oidc-clients.json").read_text())["clients"]
    assert oidc["headscale"]["redirect_uris"] == ["https://headscale.quorate.home.arpa/oidc/callback"]
    assert "stun" in (tmp_path / "etc/firewalld/zones/quorate-lan.xml").read_text()
    out = action(ctx, "remote-access", "enroll_device", {"owner": "jim", "name": "Jim's laptop", "kind": "laptop"})
    assert out["ok"] and out["secret"] == "hskey-auth-0123456789abcdef" and out["qr"] == out["url"]
    assert out["values"]["expires_at"] == "2026-11-27T03:00:00Z" and "--login-server" in out["message"]
    registry = (tmp_path / "etc/quorate/devices.json").read_text()
    assert "hskey" not in registry                                     # the key is shown once, never kept
    nodes = [{"id": 9, "name": "jims-laptop", "given_name": "jims-laptop", "user": {"id": 1, "name": "jim"},
              "ip_addresses": ["100.64.0.2"], "online": True, "last_seen": {"seconds": 1795000000},
              "pre_auth_key": {"id": 42}},
             {"id": 10, "name": "unknown", "user": {"name": "aroha"}, "ip_addresses": ["100.64.0.3"], "online": False}]
    hs_fake(ctx, nodes)
    devices = action(ctx, "remote-access", "list_devices")["values"]["devices"]
    laptop = next(d for d in devices if d["id"] == "hs:9")
    assert laptop["name"] == "Jim's laptop" and laptop["owner"] == "jim" and laptop["online"] and \
        laptop["kind"] == "laptop" and laptop["address"] == "100.64.0.2"
    assert next(d for d in devices if d["id"] == "hs:10")["owner"] == "aroha"
    assert all(DEVICE_KEYS <= set(d) for d in devices)
    out = action(ctx, "remote-access", "remove_device", {"id": "hs:9"})
    assert out["ok"] and "docker exec headscale headscale nodes delete --identifier 9 --force -o json" in cmds(ctx)


def test_headscale_oidc_when_identity_is_there(tmp_path):
    ctx = net_server(tmp_path)
    hs_fake(ctx)

    class Provider:
        def issuer(self, _ctx):
            return "https://auth.quorate.home.arpa/application/o/quorate/"

        def provision(self, _ctx, _clients):
            pass
    ctx.provide("identity", Provider())
    assert apply(ctx, stacks={}, **{"remote-access": {"provider": "headscale"}}), "\n".join(ctx.lines)
    cfg = json.loads((tmp_path / "srv/appdata/headscale/config/config.yaml").read_text().split("\n", 1)[1])
    assert cfg["oidc"]["issuer"].startswith("https://auth.") and cfg["oidc"]["client_id"] == "headscale"
    assert cfg["oidc"]["client_secret_path"] == "/etc/headscale/oidc_client_secret"
    secret = (tmp_path / "srv/appdata/headscale/config/oidc_client_secret")
    assert oct(secret.stat().st_mode & 0o777) == "0o600" and secret.read_text().strip() == \
        ctx.secrets.get("oidc.headscale")


# ------------------------------------------------------------------------------------------------ DOD / IPsec
def test_dod_is_off_by_default_and_warns_about_wireguard(tmp_path):
    from quorate.engine import Engine
    ctx = net_server(tmp_path, "dod-server", base="el")
    s = next(m for m in Engine(ctx).schema()["modules"] if m["id"] == "remote-access")
    assert s["default_enabled"] is False and s["enabled"] is False
    warn = next(f for f in s["fields"] if f["key"] == "fips_warning")
    assert "not FIPS-approved" in warn["label"] and warn["when"] == {"key": "overlay", "in": ["tailscale", "headscale"]}
    assert next(f for f in s["fields"] if f["key"] == "overlay")["default"] == "none"


def test_libreswan_conf_is_fips_and_full_tunnel():
    text = nl.libreswan_conf(server_id="vpn.quorate.internal", server_cert="quorate-vpn", pool="10.250.0.0/24",
                             dns=["192.168.1.10"], domain="quorate.internal", cui_networks=["192.168.1.0/24"])
    assert "leftsubnet=0.0.0.0/0" in text and "narrowing=no" in text and "ikev2=insist" in text
    assert "rightaddresspool=10.250.0.10-10.250.0.254" in text and "authby=ecdsa" in text
    lowered = text.lower()
    for weak in ("chacha", "curve25519", "x25519", "sha1", "modp1024", "3des", "md5", "psk"):
        assert weak not in lowered, weak


@openssl
def test_ipsec_certificates_from_the_ca(tmp_path):
    ctx = net_server(tmp_path, "dod-server", base="el", firewalld="2.4.3", peers=["192.168.1.23:9090"],
                     real=("openssl",))
    assert apply(ctx, stacks={}), "\n".join(ctx.lines)                # the gateway makes the CA
    ok = apply(ctx, **{"remote-access": {"enabled": True, "ipsec": True, "ipsec_public": "203.0.113.20"}})
    assert ok, "\n".join(ctx.lines)
    conf = (tmp_path / IPSEC_CONF.lstrip("/")).read_text()
    assert "leftid=@vpn.quorate.internal" in conf and "leftcert=quorate-vpn" in conf
    ca = tmp_path / "etc/pki/quorate/quorate-ca.crt"
    server = tmp_path / "etc/pki/quorate/ipsec/server.crt"
    run = lambda *a: subprocess.run(["openssl", *a], capture_output=True, text=True)   # noqa: E731
    assert run("verify", "-CAfile", str(ca), str(server)).returncode == 0
    text = run("x509", "-in", str(server), "-noout", "-text").stdout
    assert "DNS:vpn.quorate.internal" in text and "IP Address:203.0.113.20" in text and "prime256v1" in text
    assert not (tmp_path / "etc/pki/quorate/ipsec/server.key").exists()       # the key lives in libreswan's NSS
    vpn = (tmp_path / "etc/firewalld/zones/quorate-vpn.xml").read_text()
    assert '<source address="10.250.0.0/24"/>' in vpn
    assert (tmp_path / "etc/firewalld/policies/quorate-vpn-out.xml").exists()
    assert '<service name="ipsec"/>' in (tmp_path / "etc/firewalld/zones/quorate-cui.xml").read_text()
    # a device
    out = action(ctx, "remote-access", "enroll_device", {"owner": "j.rivera", "name": "Field laptop",
                                                          "kind": "laptop"})
    assert out["ok"] and out["secret"] and out["qr"] == out["url"] == "http://192.168.1.10/quorate-ca.crt"
    files = {f["name"]: tmp_path / f["path"].lstrip("/") for f in out["values"]["files"]}
    assert set(files) == {"field-laptop.p12", "field-laptop.sswan", "field-laptop.mobileconfig"}
    dev_crt = next((tmp_path / "var/lib/quorate/devices").glob("*/device.crt"))
    assert run("verify", "-CAfile", str(ca), str(dev_crt)).returncode == 0     # inside the CA's name constraints
    assert "field-laptop.j-rivera.devices.quorate.internal" in run("x509", "-in", str(dev_crt), "-noout",
                                                                    "-ext", "subjectAltName").stdout
    p12 = run("pkcs12", "-in", str(files["field-laptop.p12"]), "-nokeys", "-passin", f"pass:{out['secret']}")
    assert p12.returncode == 0 and "BEGIN CERTIFICATE" in p12.stdout
    assert out["secret"] not in json.dumps(RemoteAccess().status(ctx.scoped("remote-access")))
    devices = action(ctx, "remote-access", "list_devices")["values"]["devices"]
    assert [d["via"] for d in devices] == ["ipsec"] and DEVICE_KEYS <= set(devices[0])
    assert out["secret"] not in json.dumps(devices)
    serial = json.loads((tmp_path / "etc/quorate/devices.json").read_text())["devices"][0]["serial"]
    gone = action(ctx, "remote-access", "remove_device", {"id": devices[0]["id"]})
    assert gone["ok"] and "revoked" in gone["message"]
    crl = run("crl", "-in", str(tmp_path / "etc/pki/quorate/ipsec/devices.crl"), "-noout", "-text").stdout
    assert f"Serial Number: {serial}" in crl.replace(" ", "").replace("SerialNumber:", "Serial Number: ")
    assert not files["field-laptop.p12"].exists() and json.loads(
        (tmp_path / "etc/quorate/devices.json").read_text())["devices"] == []
    controls = {c["id"]: c for c in RemoteAccess().status(ctx.scoped("remote-access"))["controls"]}
    assert controls["3.13.7"]["state"] == "met" and controls["3.1.13"]["state"] == "met"
    assert {"3.1.12", "3.1.14", "3.13.8", "3.13.11", "3.13.15", "3.5.2"} <= set(controls)


def test_ipsec_without_a_ca_is_explained(tmp_path):
    ctx = net_server(tmp_path, "dod-server", base="el", peers=["192.168.1.23:9090"])
    ctx.runner.missing.add("nginx")
    assert not apply(ctx, stacks={}, **{"remote-access": {"enabled": True, "ipsec_public": "203.0.113.20"}})
    assert any("certificate authority is not made yet" in line for line in ctx.lines)


# ------------------------------------------------------------------------------------------------ contracts
@pytest.mark.parametrize("payload,words", [({"owner": "jim", "name": "", "kind": "phone"}, "short name"),
                                           ({"owner": "jim", "name": "x", "kind": "toaster"}, "Kind must be"),
                                           ({"owner": "jim", "name": "x", "kind": "phone", "via": "ipsec"},
                                            "not set up")])
def test_enroll_refuses_in_plain_words(tmp_path, payload, words):
    ctx = net_server(tmp_path)
    assert apply(ctx, stacks={})
    out = action(ctx, "remote-access", "enroll_device", payload)
    assert out["ok"] is False and words in out["message"]


def test_remove_unknown_and_lan_devices(tmp_path):
    ctx = net_server(tmp_path)
    assert action(ctx, "remote-access", "remove_device", {"id": "nope"})["ok"] is False
    assert "DHCP" in action(ctx, "remote-access", "remove_device", {"id": "lan:aa:bb"})["message"]


def test_lan_devices_from_reservations_and_leases(tmp_path):
    now = 1_800_000_000
    out = nl.merge_devices(registry=[], tailscale=[], headscale=[], ipsec=[],
                           leases=[{"mac": "aa:bb:cc:dd:ee:01", "address": "192.168.1.50", "name": "tv",
                                    "expires": now + 60},
                                   {"mac": "aa:bb:cc:dd:ee:09", "address": "192.168.1.99", "name": "",
                                    "expires": now + 60}],
                           reservations=[{"name": "Lounge TV", "mac": "AA-BB-CC-DD-EE-01", "address": "192.168.1.50",
                                          "owner": "aroha"}], now=now)
    assert out[0] == {"id": "lan:aa:bb:cc:dd:ee:01", "name": "Lounge TV", "owner": "aroha", "kind": "other",
                      "address": "192.168.1.50", "online": True, "last_seen": None, "via": "lan"}
    assert out[1]["id"] == "lan:aa:bb:cc:dd:ee:09" and out[1]["name"] == "aa:bb:cc:dd:ee:09"


def test_trafficstatus_parsing():
    line = ("006 #4: \"quorate-rw\"[2] 203.0.113.7, type=ESP, add_time=1795000000, inBytes=100, outBytes=200, "
            "maxBytes=2^63B, id='CN=field-laptop.j-rivera.devices.quorate.internal, O=Quorate', "
            "lease=10.250.0.10/32\n")
    assert nl.parse_trafficstatus(line) == [{"conn": "quorate-rw", "peer": "203.0.113.7", "id":
                                             "CN=field-laptop.j-rivera.devices.quorate.internal, O=Quorate",
                                             "lease": "10.250.0.10"}]
