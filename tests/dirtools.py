"""Shared set-up for the directory tests (tests/test_directory_*.py, S8): a dry-run server with the gateway and
Accounts applied (S2's in-memory Keycloak), an in-memory FreeIPA, and FakeRunner answers for the tools the directory
module runs (ipa-client-install writes /etc/ipa/default.conf, authselect drops features as FreeIPA's client does,
realm discover answers like realmd)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from coretools import request, server as core_server
from s2tools import act
from quorate.engine import Engine
from quorate.modules._keycloak import MemoryKeycloak
from quorate.modules import directory as d
from quorate.modules._ipa import MemoryIPA

HTTPD_CONF = """ServerRoot "/etc/httpd"
Listen 80
Include conf.modules.d/*.conf
User apache
Group apache
IncludeOptional conf.d/*.conf
"""
SSL_CONF = """Listen 443 https
SSLPassPhraseDialog exec:/usr/libexec/httpd-ssl-pass-dialog
<VirtualHost _default_:443>
ErrorLog logs/ssl_error_log
SSLEngine on
SSLCertificateFile /etc/pki/tls/certs/localhost.crt
SSLCertificateKeyFile /etc/pki/tls/private/localhost.key
</VirtualHost>
"""
NGINX_MAIN = """user nginx;
worker_processes auto;
error_log /var/log/nginx/error.log notice;
pid /run/nginx.pid;

# Load dynamic modules. See /usr/share/doc/nginx/README.dynamic.
include /usr/share/nginx/modules/*.conf;

events {
    worker_connections 1024;
}

http {
    include             /etc/nginx/mime.types;
    include /etc/nginx/conf.d/*.conf;
}
"""
DISCOVER_IPA = """corp.example.test
  type: kerberos
  realm-name: CORP.EXAMPLE.TEST
  domain-name: corp.example.test
  configured: no
  server-software: ipa
  client-software: sssd
  required-package: ipa-client
  required-package: oddjob
  required-package: oddjob-mkhomedir
  required-package: sssd
"""
DISCOVER_AD = """ad.example.test
  type: kerberos
  realm-name: AD.EXAMPLE.TEST
  domain-name: ad.example.test
  configured: no
  server-software: active-directory
  client-software: sssd
  required-package: oddjob
  required-package: oddjob-mkhomedir
  required-package: sssd
  required-package: adcli
  required-package: samba-common-tools
"""
DISCOVER_VERBOSE = (" * Resolving: _ldap._tcp.corp.example.test\n * Performing LDAP DSE lookup on: 10.9.8.5\n"
                    " * Successfully discovered: corp.example.test\n")
FEATURES = "sssd with-smartcard with-faillock with-pwhistory with-mkhomedir"


def ca_cert(path: Path, subject: str) -> None:
    """A real self-signed CA certificate where FreeIPA puts its own (/etc/ipa/ca.crt)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-keyout", "/dev/null", "-out",
                    str(path), "-subj", subject, "-days", "7300"], check=True, capture_output=True)


def box(tmp_path: Path, edition: str = "dod-server", *, identity: bool = True, server: str = "ipa1.corp.example.test",
        realm: str = "CORP.EXAMPLE.TEST"):
    """(ctx, keycloak fake, FreeIPA fake)."""
    ctx = core_server(tmp_path, edition, real=("openssl",))
    kc = MemoryKeycloak()
    ctx.http_transport = kc
    modules = {"gateway": {"enabled": True}, "identity": {"enabled": identity}}
    assert Engine(ctx).apply(request(**modules), only=["gateway", "identity"]), "\n".join(ctx.lines)
    mem = MemoryIPA(realm=realm, server=server)
    ctx.ipa_transport = mem
    root = tmp_path
    (root / "etc/httpd/conf").mkdir(parents=True, exist_ok=True)
    (root / "etc/httpd/conf.d").mkdir(parents=True, exist_ok=True)
    (root / "etc/httpd/conf/httpd.conf").write_text(HTTPD_CONF)
    (root / "etc/httpd/conf.d/ssl.conf").write_text(SSL_CONF)
    (root / "etc/nginx").mkdir(parents=True, exist_ok=True)
    (root / "etc/nginx/nginx.conf").write_text(NGINX_MAIN)
    (root / "etc/hosts").write_text("127.0.0.1 localhost\n")
    features = {"now": FEATURES}

    def client_install(cmd, stdin):
        args = cmd[4:]
        dom = args[args.index("--domain") + 1]
        rlm = args[args.index("--realm") + 1]
        host = args[args.index("--hostname") + 1]
        srv = args[args.index("--server") + 1] if "--server" in args else server
        (root / "etc/ipa").mkdir(parents=True, exist_ok=True)
        (root / "etc/ipa/default.conf").write_text(
            f"[global]\nbasedn = dc={',dc='.join(rlm.lower().split('.'))}\nrealm = {rlm}\ndomain = {dom}\n"
            f"server = {srv}\nhost = {host}\nxmlrpc_uri = https://{srv}/ipa/xml\nenable_ra = True\n")
        ca_cert(root / "etc/ipa/ca.crt", f"/O={rlm}/CN=Certificate Authority")
        features["now"] = "sssd with-mkhomedir with-sudo"        # what FreeIPA's client does to authselect
        return 0, "Client configuration complete.\n", ""

    def server_install(cmd, stdin):
        args = cmd[4:]
        (root / "etc/ipa").mkdir(parents=True, exist_ok=True)
        rlm = args[args.index("--realm") + 1]
        host = args[args.index("--hostname") + 1]
        (root / "etc/ipa/default.conf").write_text(
            f"[global]\nbasedn = dc={',dc='.join(rlm.lower().split('.'))}\nrealm = {rlm}\n"
            f"domain = {args[args.index('--domain') + 1]}\nserver = {host}\nhost = {host}\n")
        ca_cert(root / "etc/ipa/ca.crt", f"/O={rlm}/CN=Certificate Authority")
        mem.state["servers"] = [host]
        features["now"] = "sssd with-mkhomedir with-sudo"
        return 0, "The ipa-server-install command was successful\n", ""

    def realm_join(cmd, stdin):
        features["now"] = "sssd with-mkhomedir"
        return 0, " * Successfully enrolled machine in realm\n", ""

    def enable_feature(cmd, stdin):
        features["now"] += " " + cmd[-1]
        return 0, "", ""

    run = ctx.runner
    runner = [d.python(), "-I", d.RUNNER.as_posix()]
    run.on(*runner, "ipa-client-install", reply=client_install)
    run.on(*runner, "ipa-server-install", reply=server_install)
    run.on("realm", "join", reply=realm_join)
    run.on("authselect", "current", "--raw", reply=lambda c, i: (0, features["now"] + "\n", ""))
    run.on("authselect", "enable-feature", reply=enable_feature)
    run.on("realm", "discover", reply=lambda c, i: (0, DISCOVER_AD if "ad." in c[-1] else DISCOVER_IPA,
                                                    DISCOVER_VERBOSE))
    run.on("getent", "ahostsv4", stdout="10.9.8.5 STREAM ipa1.corp.example.test\n")
    ctx.features = features
    return ctx, kc, mem


def join(ctx, **choices) -> bool:
    body = {"enabled": True, "mode": "join-ipa", "domain": "corp.example.test", "principal": "admin",
            "password": "Admin-Pass-1234", **choices}
    return Engine(ctx).apply(request(directory=body), only=["directory"])


def state(ctx) -> dict:
    return json.loads(ctx.path(d.STATE).read_text()) if ctx.path(d.STATE).exists() else {}


def secrets_in_argv(ctx, *values: str) -> list[str]:
    """Commands whose words contain any of these values (must be none)."""
    return [" ".join(c.cmd) for c in ctx.runner.calls if any(v and v in w for v in values for w in c.cmd)]


__all__ = ["box", "join", "state", "secrets_in_argv", "act", "request", "Engine", "MemoryIPA", "d"]
