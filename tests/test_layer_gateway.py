"""The gateway and the firewall on the DGX OS layer: ports from /etc/quorate/layer.json (port 80 left to CIPHER,
8443 when 443 is taken, CIPHER behind the gateway as the default upstream), the same nginx config as before on the
other bases, and ufw instead of firewalld (rules only when ufw is already on)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

import layertools as lt
from quorate import adapters, gateway as gw
from quorate.context import Context
from quorate.engine import Engine
from quorate.ufw import UfwFirewall, ufw_port

ROUTES = [{"host": "jellyfin.home.example", "name": "jellyfin", "upstream": "http://127.0.0.1:8096",
           "module": "stacks", "title": "Jellyfin", "websocket": True, "max_body": "0", "timeout": 3600,
           "tls_verify": False}]
CERTS = {"home.example": ("/c.crt", "/c.key")}


def layer_ctx(tmp_path, gateway: dict | None, ufw_active: bool = False, edition: str = "consumer-server"):
    lt.dgx_root(tmp_path)
    if gateway is not None:
        lt.write(tmp_path, "etc/quorate/layer.json", json.dumps({"state": "installed", "gateway": gateway}))
    machine = lt.Machine(tmp_path, ufw_active=ufw_active)
    return Context.dry(tmp_path, edition=edition, base="ubuntu-layer", arch="aarch64", runner=machine.runner)


def test_defaults_render_exactly_as_before():
    a = gw.render_nginx(ROUTES, certs=CERTS, ca_cert="/ca.crt", fips=False)
    b = gw.render_nginx(ROUTES, certs=CERTS, ca_cert="/ca.crt", fips=False, http_port=80, https_port=443,
                        default_upstream=None)
    assert a == b and "listen 80 default_server;" in a and "return 301 https://$host$request_uri;" in a


def test_port_80_left_to_cipher():
    text = gw.render_nginx(ROUTES, certs=CERTS, ca_cert="/ca.crt", fips=False, http_port=None)
    assert "listen 80" not in text and "listen [::]:80" not in text
    default = text.split("# Names this gateway does not know.")[1].split("\n}\n")[0]
    assert "location = /quorate-ca.crt" in default and "return 404;" in default


def test_another_https_port():
    text = gw.render_nginx(ROUTES, certs=CERTS, ca_cert="/ca.crt", fips=True, https_port=8443)
    assert "listen 8443 ssl default_server;" in text and "listen 443" not in text
    assert "return 301 https://$host:8443$request_uri;" in text


def test_cipher_as_the_default_upstream():
    text = gw.render_nginx(ROUTES, certs=CERTS, ca_cert="/ca.crt", fips=False,
                           default_upstream="http://127.0.0.1:8190")
    port80 = text.split("server {", 1)[1].split("\n}\n")[0]
    assert "proxy_pass http://127.0.0.1:8190;" in port80 and "return 301" not in port80   # old bookmarks keep working
    assert "server_name *.home.example home.example;" in text                            # app names still go to HTTPS
    default = text.split("# Names this gateway does not know.")[1].split("\n}\n")[0]
    assert "proxy_pass http://127.0.0.1:8190;" in default and "return 404" not in default
    assert "proxy_pass http://127.0.0.1:8096;" in text


@pytest.mark.skipif(shutil.which("nginx") is None, reason="nginx is not installed here")
@pytest.mark.parametrize("kw", [{"http_port": None}, {"https_port": 8443},
                                {"default_upstream": "http://127.0.0.1:8190"}])
def test_nginx_accepts_the_layer_configs(tmp_path, kw):
    key, crt = tmp_path / "k.pem", tmp_path / "c.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                    "-keyout", str(key), "-out", str(crt), "-days", "1", "-subj", "/CN=*.home.example"],
                   check=True, capture_output=True)
    version = subprocess.run(["nginx", "-v"], capture_output=True, text=True)
    conf = gw.render_nginx(ROUTES, certs={"home.example": (str(crt), str(key))}, ca_cert=str(crt), fips=False,
                           http2_on=gw.nginx_has_http2_directive(version.stderr + version.stdout),
                           ipv6=os.path.exists("/proc/net/if_inet6"), **kw)
    main = tmp_path / "nginx.conf"
    main.write_text(f"pid {tmp_path}/nginx.pid;\nerror_log {tmp_path}/error.log;\nevents {{}}\n"
                    f"http {{\naccess_log off;\ninclude {tmp_path}/quorate.conf;\n}}\n")
    (tmp_path / "quorate.conf").write_text(conf)
    proc = subprocess.run(["nginx", "-t", "-c", str(main), "-p", str(tmp_path)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_listen_comes_from_layer_json(tmp_path):
    ctx = layer_ctx(tmp_path, {"http_port": None, "https_port": 8443, "default_upstream": None})
    assert adapters.gateway_listen(ctx) == {"http_port": None, "https_port": 8443}
    assert ctx.gateway.ca_url("192.168.1.42") == "https://192.168.1.42:8443/quorate-ca.crt"


def test_only_a_loopback_upstream_is_taken(tmp_path):
    ctx = layer_ctx(tmp_path, {"http_port": 80, "https_port": 443, "default_upstream": "http://10.0.0.9:80"})
    assert "default_upstream" not in adapters.gateway_listen(ctx)


def test_other_bases_ignore_layer_json(tmp_path):
    lt.write(tmp_path, "etc/quorate/layer.json", json.dumps({"gateway": {"http_port": None}}))
    ctx = Context.dry(tmp_path, base="fedora")
    assert adapters.gateway_listen(ctx) == {} and ctx.gateway.ca_url("10.0.0.2") == "http://10.0.0.2/quorate-ca.crt"


def test_gateway_module_on_the_layer_leaves_port_80_alone(tmp_path):
    ctx = layer_ctx(tmp_path, {"http_port": None, "https_port": 443}, ufw_active=True)
    assert Engine(ctx).apply({"modules": {"gateway": {"enabled": True}}}, only=["gateway"])
    conf = (tmp_path / "etc/nginx/conf.d/quorate.conf").read_text()
    assert "listen 80" not in conf and "listen 443 ssl http2 default_server;" in conf        # nginx 1.24 on noble
    assert "/etc/ssl/certs/ca-certificates.crt" in conf or "proxy_ssl_trusted_certificate" not in conf
    ufw = [c for c in ctx.runner.commands if c.startswith("ufw ") and "status" not in c]
    assert ufw == ["ufw allow 443/tcp comment Quorate"]                     # http has no port on this machine
    assert not ctx.runner.ran("firewall-cmd")


def test_ufw_inactive_changes_nothing(tmp_path):
    ctx = layer_ctx(tmp_path, {"http_port": 80, "https_port": 443})
    fw = ctx.firewall
    fw.allow("https")
    fw.allow("samba")
    fw.add_interface("tailscale0")
    fw.masquerade()
    assert [c for c in ctx.runner.commands if c.startswith("ufw")] == ["ufw status"]


def test_ufw_active_rules(tmp_path):
    ctx = layer_ctx(tmp_path, {"http_port": 80, "https_port": 8443}, ufw_active=True)
    fw: UfwFirewall = ctx.firewall
    fw.allow("https")
    fw.allow("cockpit")
    fw.allow("2456-2457/udp")
    fw.allow(25565)
    fw.remove("http")
    fw.add_interface("tailscale0")
    cmds = [c for c in ctx.runner.commands if c.startswith("ufw") and c != "ufw status"]
    assert cmds == ["ufw allow 8443/tcp comment Quorate", "ufw allow 9090/tcp comment Quorate",
                    "ufw allow 2456:2457/udp comment Quorate", "ufw allow 25565/tcp comment Quorate",
                    "ufw delete allow 80/tcp", "ufw allow in on tailscale0 comment Quorate"]
    fw.masquerade()
    assert any("masquerade" in line for line in ctx.lines)


def test_quorate_service_ports_come_from_its_xml(tmp_path):
    ctx = layer_ctx(tmp_path, None)
    ports = ctx.firewall.ports("quorate")
    assert "32400/tcp" in ports and "25500:25600/tcp" in ports and "2456:2457/udp" in ports
    with pytest.raises(Exception):
        ctx.firewall.ports("no-such-service")
    assert ufw_port("53/udp") == "53/udp" and ufw_port("8080") == "8080/tcp"
