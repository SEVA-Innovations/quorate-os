"""The gateway: routes, the nginx config, and the certificate authority (real openssl, in a temporary root)."""
from __future__ import annotations

import json
import shutil
import stat
import subprocess

import pytest

from coretools import server
from quorate import gateway as gw
from quorate.errors import SetupError

needs_openssl = pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl is not installed")


def openssl(*args: str) -> str:
    return subprocess.run(["openssl", *args], capture_output=True, text=True, check=True).stdout


# ------------------------------------------------------------------------------------------------- routes
def test_routes_belong_to_the_module_that_adds_them(tmp_path):
    ctx = server(tmp_path)
    g = ctx.gateway
    g.begin("stacks")
    g.add_route("jellyfin", "http://127.0.0.1:8096", title="Jellyfin")
    g.add_route("plex", "http://127.0.0.1:32400")
    g.begin("ai")
    g.add_route("chat", "http://127.0.0.1:8001")
    g.begin("stacks")                                         # applied again: only what it adds this time
    g.add_route("jellyfin", "http://127.0.0.1:8096")
    assert sorted(r["host"] for r in g.routes()) == ["chat.quorate.home.arpa", "jellyfin.quorate.home.arpa"]
    g.begin("ai")
    g.add_route("chat", "http://127.0.0.1:8002")
    g.rollback("ai")                                          # the module failed: its routes from before stay
    assert next(r for r in g.routes() if r["name"] == "chat")["upstream"] == "http://127.0.0.1:8001"
    with pytest.raises(SetupError, match="already used by stacks"):
        g.add_route("jellyfin", "http://127.0.0.1:1", module="other")
    g.commit()
    data = json.loads((tmp_path / "etc/quorate/routes.json").read_text())
    assert data["domain"] == "quorate.home.arpa" and data["ca_url"] == "http://192.168.1.10/quorate-ca.crt"
    assert [r["host"] for r in data["routes"]] == ["chat.quorate.home.arpa", "jellyfin.quorate.home.arpa"]
    assert stat.S_IMODE((tmp_path / "etc/quorate/routes.json").stat().st_mode) == 0o644


@pytest.mark.parametrize("host,upstream", [
    ("bad name", "http://127.0.0.1:1"), ("x;", "http://127.0.0.1:1"), ("ok", "http://127.0.0.1:1; evil"),
    ("ok", "ftp://127.0.0.1"), ("evil.example.com", "http://127.0.0.1:1"), ("ok", "http://127.0.0.1:1/a b"),
    ("ok", "http://127.0.0.1:1/$x"), ("a.b.quorate.home.arpa", "http://127.0.0.1:1"),
])
def test_nothing_unsafe_reaches_the_nginx_config(tmp_path, host, upstream):
    ctx = server(tmp_path)
    with pytest.raises(SetupError):
        ctx.gateway.add_route(host, upstream)


def test_fqdn_and_the_default_domains(tmp_path):
    assert server(tmp_path / "c").fqdn("jellyfin") == "jellyfin.quorate.home.arpa"
    assert server(tmp_path / "d", "dod-server").fqdn("cipher") == "cipher.quorate.internal"
    assert server(tmp_path / "c").fqdn("full.name.example") == "full.name.example"


def routes():
    return [{"host": "jellyfin.home.example", "name": "jellyfin", "upstream": "http://127.0.0.1:8096",
             "title": "Jellyfin", "module": "stacks"},
            {"host": "portainer.home.example", "name": "portainer", "upstream": "https://127.0.0.1:9443",
             "title": "Portainer", "module": "stacks", "websocket": True, "max_body": "100m"}]


def test_the_nginx_config_consumer():
    text = gw.render_nginx(routes(), certs={"home.example": ("/c.crt", "/c.key")}, ca_cert="/ca.crt", fips=False)
    assert text.count("server {") == 4                       # http, the default https, two routes
    assert "listen 80 default_server;" in text and "return 301 https://$host$request_uri;" in text
    assert "location = /quorate-ca.crt" in text and "alias /ca.crt;" in text
    assert "server_name jellyfin.home.example;" in text and "proxy_pass http://127.0.0.1:8096;" in text
    assert "proxy_ssl_verify off;" in text and "client_max_body_size 100m;" in text
    assert "ssl_protocols TLSv1.2 TLSv1.3;" in text and "http2 on;" in text and "listen [::]:443 ssl;" in text


def test_the_nginx_config_fips():
    text = gw.render_nginx(routes(), certs={"home.example": ("/c.crt", "/c.key")}, ca_cert="/ca.crt", fips=True,
                           http2_on=False, ipv6=False)
    assert "CHACHA20" not in text and "X25519" not in text and "TLSv1.1" not in text and "TLSv1 " not in text
    ciphers = [line.split()[1].rstrip(";") for line in text.splitlines() if line.strip().startswith("ssl_ciphers")]
    assert ciphers and all(set(c.split(":")) <= {"ECDHE-ECDSA-AES256-GCM-SHA384", "ECDHE-ECDSA-AES128-GCM-SHA256",
                                                 "ECDHE-RSA-AES256-GCM-SHA384", "ECDHE-RSA-AES128-GCM-SHA256"}
                           for c in ciphers)
    assert "ssl_ecdh_curve secp384r1:prime256v1;" in text
    assert "listen 443 ssl http2;" in text and "http2 on;" not in text and "[::]" not in text


@pytest.mark.parametrize("version,on", [("nginx version: nginx/1.24.0", False), ("nginx/1.25.1", True),
                                        ("nginx/1.28.0 (Fedora)", True), ("", True)])
def test_http2_directive_by_version(version, on):
    assert gw.nginx_has_http2_directive(version) is on


# ------------------------------------------------------------------------------------------------- the CA
@needs_openssl
def test_the_certificate_authority(tmp_path):
    ctx = server(tmp_path, real=("openssl",))
    assert ctx.gateway.ca.ensure(["quorate.home.arpa"], "quorate")
    root = tmp_path / "etc/pki/quorate/quorate-ca.crt"
    key = tmp_path / "etc/quorate/ca/quorate-ca.key"
    leaf = tmp_path / "etc/pki/quorate/tls/quorate.home.arpa.crt"
    assert stat.S_IMODE(key.stat().st_mode) == 0o600 and stat.S_IMODE((tmp_path / "etc/quorate/ca").stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "etc/pki/quorate/tls/quorate.home.arpa.key").stat().st_mode) == 0o600
    assert stat.S_IMODE(root.stat().st_mode) == 0o644
    text = openssl("x509", "-in", str(root), "-noout", "-text")
    assert "Public-Key: (384 bit)" in text and "ecdsa-with-SHA384" in text and "CA:TRUE, pathlen:0" in text
    assert "Permitted:" in text and "DNS:quorate.home.arpa" in text and "Quorate Root CA (quorate)" in text
    days = (gw.ROOT_DAYS - 1) * 86400
    assert subprocess.run(["openssl", "x509", "-in", str(root), "-noout", "-checkend", str(days)]).returncode == 0
    text = openssl("x509", "-in", str(leaf), "-noout", "-text")
    assert "Public-Key: (256 bit)" in text and "DNS:*.quorate.home.arpa, DNS:quorate.home.arpa" in text
    assert "TLS Web Server Authentication" in text and "CA:FALSE" in text
    assert subprocess.run(["openssl", "x509", "-in", str(leaf), "-noout", "-checkend", str(398 * 86400)],
                          capture_output=True).returncode != 0            # no more than 397 days
    assert "OK" in openssl("verify", "-CAfile", str(root), str(leaf))
    assert not list((tmp_path / "etc/quorate/ca").glob("*.cnf")) and not list((tmp_path / "etc/quorate/ca").glob("*.csr"))
    assert not ctx.gateway.ca.ensure(["quorate.home.arpa"], "quorate")       # nothing to do the second time
    info = ctx.gateway.ca.info()
    assert info["root"]["sha256"].count(":") == 31 and info["permitted"] == ["quorate.home.arpa"]


@needs_openssl
def test_a_leaf_near_its_end_is_renewed_and_a_new_domain_gets_a_new_root(tmp_path):
    ctx = server(tmp_path, real=("openssl",))
    ca = ctx.gateway.ca
    ca.ensure(["quorate.home.arpa"])
    fingerprint = ca.describe(gw.CA_CERT)["sha256"]
    assert ca.leaf_ok("quorate.home.arpa")
    old = gw.RENEW_DAYS
    try:
        gw.RENEW_DAYS = 400                      # every leaf is "about to end"
        assert not ca.leaf_ok("quorate.home.arpa")
        assert ca.ensure(["quorate.home.arpa"])
        assert ca.describe(gw.CA_CERT)["sha256"] == fingerprint      # the root stays: devices keep trusting it
    finally:
        gw.RENEW_DAYS = old
    ctx.lines.clear()
    assert ca.ensure(["home.example.org"])                           # outside the name constraints
    assert any("phones and laptops need its new certificate" in line for line in ctx.lines)
    assert ca.describe(gw.CA_CERT)["sha256"] != fingerprint
    assert list((tmp_path / "etc/quorate/ca").glob("quorate-ca.key.quorate-*.bak"))
    assert ca.leaf_ok("home.example.org")


@needs_openssl
@pytest.mark.skipif(shutil.which("nginx") is None, reason="nginx is not installed")
@pytest.mark.parametrize("fips", [False, True])
def test_nginx_accepts_the_config(tmp_path, fips):
    ctx = server(tmp_path, real=("openssl",))
    ctx.gateway.ca.ensure(["home.example"])
    crt, key = (str(ctx.path(p)) for p in ctx.gateway.ca.leaf_paths("home.example"))
    version = subprocess.run(["nginx", "-v"], capture_output=True, text=True).stderr
    import os
    conf = gw.render_nginx(routes(), certs={"home.example": (crt, key)}, ca_cert=str(ctx.path(gw.CA_CERT)),
                           fips=fips, http2_on=gw.nginx_has_http2_directive(version),
                           ipv6=os.path.exists("/proc/net/if_inet6"))
    (tmp_path / "quorate.conf").write_text(conf)
    (tmp_path / "nginx.conf").write_text(f"pid {tmp_path}/nginx.pid;\nevents {{}}\nhttp {{\n"
                                         f"    include {tmp_path}/quorate.conf;\n}}\n")
    proc = subprocess.run(["nginx", "-t", "-q", "-e", str(tmp_path / "error.log"), "-p", str(tmp_path), "-c",
                           str(tmp_path / "nginx.conf")], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_a_config_nginx_refuses_is_rolled_back(tmp_path):
    ctx = server(tmp_path)
    ctx.gateway.configure(enabled=True)
    conf = tmp_path / "etc/nginx/conf.d/quorate.conf"
    conf.parent.mkdir(parents=True)
    conf.write_text("# the old, working one\n")
    ctx.runner.on("nginx", "-t", rc=1, stderr="nginx: [emerg] something")
    ctx.gateway.begin("stacks")
    ctx.gateway.add_route("jellyfin", "http://127.0.0.1:8096")
    with pytest.raises(SetupError, match="did not pass nginx's own check"):
        ctx.gateway.commit()
    assert conf.read_text() == "# the old, working one\n"
    assert not ctx.runner.ran("systemctl", "reload", "nginx")


def test_without_nginx_only_the_routes_are_written(tmp_path):
    ctx = server(tmp_path)
    ctx.runner.missing.add("nginx")
    ctx.gateway.configure(enabled=True)
    ctx.gateway.commit()
    assert (tmp_path / "etc/quorate/routes.json").exists() and not (tmp_path / "etc/nginx").exists()
    assert any("nginx is not installed" in line for line in ctx.lines)
