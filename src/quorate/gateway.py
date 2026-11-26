"""The gateway (blueprint 3.7): host nginx on 80/443, one server block per route, and the internal certificate
authority that signs its certificates.

  ctx.gateway.add_route("jellyfin", "http://127.0.0.1:8096", title="Jellyfin")    -> jellyfin.<domain>
  ctx.fqdn("jellyfin")                                                            -> "jellyfin.quorate.home.arpa"

Routes are collected during an apply (each module's routes are replaced by the ones it adds this time) and written
at the end: /etc/quorate/routes.json (S1's DNS serves a record for each), then /etc/nginx/conf.d/quorate.conf when
the gateway module is on. nginx -t must pass, or the previous file is put back. Host nginx cannot resolve container
names: an upstream is an address the host reaches, normally http://127.0.0.1:<port> (services bind loopback
ports from their block, blueprint 3.5).

The CA: ECDSA P-384 root (10 years, name-constrained to the gateway's domains, key in /etc/quorate/ca, 0700) and an
ECDSA P-256 wildcard certificate per domain (397 days, renewed 30 days before it ends). The root certificate is
served at http://<server>/quorate-ca.crt for phones and laptops. DOD editions use only FIPS-approved TLS settings.
"""

from __future__ import annotations

import re
import secrets as _secrets
import time
from typing import Any

from quorate import paths
from quorate.errors import SetupError

DEFAULT_DOMAIN = {False: "quorate.home.arpa", True: "quorate.internal"}
NGINX_CONF = "/etc/nginx/conf.d/quorate.conf"
NGINX_MAIN_CONF = "/etc/nginx/nginx.conf"
CA_KEY = f"{paths.CA_DIR}/quorate-ca.key"
CA_META = f"{paths.CA_DIR}/ca.json"
CA_CERT = f"{paths.PKI_DIR}/quorate-ca.crt"
TLS_DIR = f"{paths.PKI_DIR}/tls"
ROOT_DAYS = 3650
LEAF_DAYS = 397
RENEW_DAYS = 30
LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
HOST = re.compile(r"^(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")
UPSTREAM = re.compile(r"^(https?)://(\[[0-9a-f:]+\]|[a-z0-9.-]+)(:\d{1,5})?(/[A-Za-z0-9._~/%-]*)?$")
LOOPBACK = {"127.0.0.1", "localhost", "[::1]"}
SIZE = re.compile(r"^\d+[kmg]?$")

TLS_CONSUMER = {   # Mozilla "intermediate" (TLS 1.2 + 1.3)
    "protocols": "TLSv1.2 TLSv1.3",
    "ciphers": "ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256:ECDHE-ECDSA-AES256-GCM-SHA384:"
               "ECDHE-RSA-AES256-GCM-SHA384:ECDHE-ECDSA-CHACHA20-POLY1305:ECDHE-RSA-CHACHA20-POLY1305",
    "curves": "X25519:prime256v1:secp384r1",
    "tls13": None,
    "prefer_server": "off",
}
TLS_FIPS = {       # FIPS 140-approved only: TLS 1.2/1.3, ECDHE with AES-GCM, NIST curves, no ChaCha20 / X25519
    "protocols": "TLSv1.2 TLSv1.3",
    "ciphers": "ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-ECDSA-AES128-GCM-SHA256:"
               "ECDHE-RSA-AES256-GCM-SHA384:ECDHE-RSA-AES128-GCM-SHA256",
    "curves": "secp384r1:prime256v1",
    "tls13": "TLS_AES_256_GCM_SHA384:TLS_AES_128_GCM_SHA256",
    "prefer_server": "on",
}


def default_domain(is_dod: bool) -> str:
    return DEFAULT_DOMAIN[bool(is_dod)]


def covers(permitted: list[str], domain: str) -> bool:
    return any(domain == p or domain.endswith("." + p) for p in permitted)


# ------------------------------------------------------------------------------------------------------- nginx
def _proxy_lines(up: str, route: dict, ca_bundle: str, extra: list[str] | None = None) -> list[str]:
    """The `location / { proxy_pass ... }` block of a route (also the default upstream's). extra: lines added
    inside the block (S2's sign-in in front of an app)."""
    out = ["    location / {",
           f"        proxy_pass {up};",
           "        proxy_http_version 1.1;",
           "        proxy_set_header Host $host;",
           "        proxy_set_header X-Real-IP $remote_addr;",
           "        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
           f"        proxy_set_header X-Forwarded-Proto {route.get('forwarded_proto', 'https')};",
           "        proxy_set_header X-Forwarded-Host $host;",
           f"        proxy_read_timeout {int(route.get('timeout', 3600))}s;",
           f"        proxy_send_timeout {int(route.get('timeout', 3600))}s;",
           "        proxy_buffering off;"]
    if route.get("websocket", True):
        out += ["        proxy_set_header Upgrade $http_upgrade;",
                "        proxy_set_header Connection $quorate_connection_upgrade;"]
    if up.startswith("https://"):
        if route.get("tls_verify", False):
            out += ["        proxy_ssl_verify on;", f"        proxy_ssl_trusted_certificate {ca_bundle};"]
        else:
            out += ["        # The app's own self-signed certificate, on this machine's loopback address.",
                    "        proxy_ssl_verify off;"]
        out.append("        proxy_ssl_server_name on;")
    out += list(extra or [])
    out.append("    }")
    return out


def _ca_location(ca_cert: str) -> list[str]:
    return ["    # The root certificate of this server's own certificate authority, for phones and laptops.",
            "    location = /quorate-ca.crt {",
            f"        alias {ca_cert};",
            "        default_type application/x-x509-ca-cert;",
            "    }"]


def render_nginx(routes: list[dict], *, certs: dict[str, tuple[str, str]], ca_cert: str, fips: bool,
                 http2_on: bool = True, ipv6: bool = True, ca_bundle: str = "/etc/pki/tls/certs/ca-bundle.crt",
                 http_port: int | None = 80, https_port: int = 443, default_upstream: str | None = None,
                 auth: Any = None, front: dict | None = None) -> str:
    """The nginx config for these routes. certs: {domain: (certificate, key)} — a route uses its domain's
    wildcard certificate. Pure: no files, no commands.

    http_port, https_port and default_upstream are for the Quorate layer on DGX OS (S6, quorate.adapters.gateway_listen):
    http_port=None leaves port 80 to something else (an existing CIPHER) and serves the CA certificate on the HTTPS port
    instead; https_port another port when 443 is taken; default_upstream answers for names the gateway does not know
    (the bare address too), on both ports, without a redirect, so an existing CIPHER moved behind the gateway keeps its
    old address. The defaults give exactly the config of the other bases.

    auth (S2's identity module, the "gateway-auth" provider): server_lines(route) and location_lines(route) give
    extra nginx lines for a route's server block and its "location /" (sign-in in front of an app).

    front (S8's directory module, the "gateway-front" provider, while FreeIPA runs on this machine): port 443 belongs
    to an SNI router (nginx stream, docs/decisions/directory.md); the HTTPS servers listen on front["internal"]
    (127.0.0.1:8982) with the PROXY protocol, and front["http_names"] get a port-80 server to FreeIPA's httpd."""
    tls = TLS_FIPS if fips else TLS_CONSUMER
    out = ["# Made by Quorate Setup (the gateway). It is written again on every Apply: change routes in the Control",
           "# Center. Routes: /etc/quorate/routes.json." + (" TLS: FIPS-approved settings only." if fips else ""),
           "",
           "map $http_upgrade $quorate_connection_upgrade {",
           "    default upgrade;",
           "    ''      close;",
           "}"]
    https_suffix = "" if https_port == 443 else f":{https_port}"
    default_route = {"websocket": True, "timeout": 3600}
    if http_port:
        out += ["", "server {", f"    listen {http_port} default_server;"]
        if ipv6:
            out.append(f"    listen [::]:{http_port} default_server;")
        out += _ca_location(ca_cert)
        if default_upstream:
            out += ["    client_max_body_size 0;",
                    *_proxy_lines(default_upstream, dict(default_route, forwarded_proto="http"), ca_bundle)]
        else:
            out += ["    location / {",
                    f"        return 301 https://$host{https_suffix}$request_uri;",
                    "    }"]
        out.append("}")
        if front and front.get("http_names"):
            out += ["", "# FreeIPA (Directory): plain HTTP for its CA certificate, OCSP and CRL; the rest it redirects.",
                    "server {", f"    listen {http_port};"] + ([f"    listen [::]:{http_port};"] if ipv6 else []) + [
                    f"    server_name {' '.join(front['http_names'])};", *_ca_location(ca_cert),
                    *_proxy_lines(front["http_upstream"], dict(default_route, forwarded_proto="http",
                                                               websocket=False), ca_bundle), "}"]
        if default_upstream and certs:
            names = " ".join(f"*.{d} {d}" for d in sorted(certs))
            out += ["", "# The app names go to HTTPS.", "server {", f"    listen {http_port};"]
            if ipv6:
                out.append(f"    listen [::]:{http_port};")
            out += [f"    server_name {names};", "    location / {",
                    f"        return 301 https://$host{https_suffix}$request_uri;", "    }", "}"]

    def listen443(default: bool) -> list[str]:
        flag = " default_server" if default else ""
        h2 = "" if http2_on else " http2"
        if front:      # behind the SNI front: loopback only, the client's address from the PROXY protocol
            lines = [f"    listen {front['internal']} ssl proxy_protocol{h2}{flag};",
                     "    set_real_ip_from 127.0.0.1;", "    real_ip_header proxy_protocol;"]
        else:
            lines = [f"    listen {https_port} ssl{h2}{flag};"]
        if ipv6 and not front:
            lines.append(f"    listen [::]:{https_port} ssl{h2}{flag};")
        if http2_on:
            lines.append("    http2 on;")
        return lines

    def tls_lines(domain: str) -> list[str]:
        crt, key = certs[domain]
        lines = [f"    ssl_certificate {crt};",
                 f"    ssl_certificate_key {key};",
                 f"    ssl_protocols {tls['protocols']};",
                 f"    ssl_ciphers {tls['ciphers']};",
                 f"    ssl_ecdh_curve {tls['curves']};",
                 f"    ssl_prefer_server_ciphers {tls['prefer_server']};",
                 "    ssl_session_cache shared:quorate:10m;",
                 "    ssl_session_timeout 1d;",
                 "    ssl_session_tickets off;"]
        if tls["tls13"]:
            lines.append(f"    ssl_conf_command Ciphersuites {tls['tls13']};")
        return lines

    if certs:
        first = sorted(certs)[0]
        out += ["", "# Names this gateway does not know.", "server {", *listen443(True), *tls_lines(first)]
        if default_upstream:
            out += _ca_location(ca_cert) + ["    client_max_body_size 0;",
                                            *_proxy_lines(default_upstream, default_route, ca_bundle)]
        elif not http_port:
            out += _ca_location(ca_cert) + ["    location / {", "        return 404;", "    }"]
        else:
            out.append("    return 404;")
        out.append("}")
    for route in sorted(routes, key=lambda r: r["host"]):
        domain = route_domain(route["host"], list(certs))
        if domain is None:
            continue
        out += ["", f"# {route.get('title') or route['name']} (from {route.get('module') or 'setup'})", "server {",
                *listen443(False), f"    server_name {route['host']};", *tls_lines(domain),
                f"    client_max_body_size {route.get('max_body', '0')};",
                *(auth.server_lines(route) if auth else []),
                *_proxy_lines(route["upstream"], route, ca_bundle,
                              extra=auth.location_lines(route) if auth else None), "}"]
    return "\n".join(out) + "\n"


def route_domain(host: str, domains: list[str]) -> str | None:
    """The longest configured domain the host is directly under (one label), or None."""
    for domain in sorted(domains, key=len, reverse=True):
        if host.endswith("." + domain) and LABEL.match(host[: -len(domain) - 1]):
            return domain
    return None


def nginx_has_http2_directive(version_text: str) -> bool:
    """`http2 on;` exists from nginx 1.25.1; older ones take `listen ... http2`."""
    m = re.search(r"nginx/(\d+)\.(\d+)\.(\d+)", version_text or "")
    if not m:
        return True
    return tuple(int(x) for x in m.groups()) >= (1, 25, 1)


# ---------------------------------------------------------------------------------------------- certificates
class CertificateAuthority:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    # paths as the system sees them (the commands get the real ones under ctx.root)
    def p(self, path: str) -> str:
        return str(self.ctx.path(path))

    def leaf_paths(self, domain: str) -> tuple[str, str]:
        return f"{TLS_DIR}/{domain}.crt", f"{TLS_DIR}/{domain}.key"

    def _openssl(self, *args: str) -> Any:
        return self.ctx.run(["openssl", *args], check=False, timeout=60)

    def _config(self, name: str, text: str) -> str:
        path = f"{paths.CA_DIR}/{name}.cnf"
        self.ctx.write_file(path, text, 0o600, backup=False)
        return self.p(path)

    def meta(self) -> dict:
        data = self.ctx.read_json(CA_META, {})
        return data if isinstance(data, dict) else {}

    def ensure(self, domains: list[str], hostname: str = "quorate") -> bool:
        """The root (made again only when a domain is outside its name constraints) and a valid leaf for every
        domain. True when something new was made."""
        ctx = self.ctx
        if ctx.which("openssl") is None:
            raise SetupError("openssl is not installed, so the gateway cannot make its certificates.")
        ctx.mkdir(paths.CA_DIR, 0o700)
        ctx.mkdir(paths.PKI_DIR, 0o755)
        ctx.mkdir(TLS_DIR, 0o700)
        meta = self.meta()
        made = False
        root_ok = ctx.exists(CA_KEY) and ctx.exists(CA_CERT)
        if root_ok and not all(covers(meta.get("permitted", []), d) for d in domains):
            ctx.warn("The server's certificate authority is made again for the new name: phones and laptops need "
                     "its new certificate (http://<server>/quorate-ca.crt) once more.")
            for path in (CA_KEY, CA_CERT):
                ctx.backup(path)
            root_ok = False
        if not root_ok:
            self._make_root(sorted(set(domains)), hostname)
            meta = {"permitted": sorted(set(domains)), "created": time.strftime("%Y-%m-%d"), "leaves": {}}
            made = True
            ctx.say("Made this server's certificate authority (ECDSA P-384, 10 years)")
        for domain in domains:
            if not self.leaf_ok(domain, meta):
                self._make_leaf(domain)
                meta.setdefault("leaves", {})[domain] = {"issued": time.strftime("%Y-%m-%d"),
                                                         "names": [f"*.{domain}", domain]}
                made = True
                ctx.say(f"Made the certificate for *.{domain} (ECDSA P-256, {LEAF_DAYS} days)")
        if made:
            ctx.write_json(CA_META, meta, mode=0o600)
        return made

    def _make_root(self, domains: list[str], hostname: str) -> None:
        cn = re.sub(r"[^A-Za-z0-9 ()._-]", "", f"Quorate Root CA ({hostname})")[:60]
        permitted = ", ".join(f"permitted;DNS:{d}" for d in domains)
        cnf = self._config("root", "[req]\ndistinguished_name = dn\nprompt = no\n[dn]\nO = Quorate\n"
                                   f"CN = {cn}\n[v3_ca]\nbasicConstraints = critical, CA:TRUE, pathlen:0\n"
                                   "keyUsage = critical, keyCertSign, cRLSign\nsubjectKeyIdentifier = hash\n"
                                   f"nameConstraints = critical, {permitted}\n")
        key, crt = self.p(CA_KEY), self.p(CA_CERT)
        steps = [
            ["genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-384", "-pkeyopt",
             "ec_param_enc:named_curve", "-out", key],
            ["req", "-x509", "-new", "-key", key, "-sha384", "-days", str(ROOT_DAYS), "-config", cnf, "-extensions",
             "v3_ca", "-set_serial", "0x" + _secrets.token_hex(16), "-out", crt],
        ]
        self._steps(steps, "the certificate authority")
        self.ctx.remove(f"{paths.CA_DIR}/root.cnf")
        self._chmod(CA_KEY, 0o600)
        self._chmod(CA_CERT, 0o644)

    def _make_leaf(self, domain: str) -> None:
        crt, key = (self.p(x) for x in self.leaf_paths(domain))
        csr = self.p(f"{paths.CA_DIR}/{domain}.csr")
        cnf = self._config(f"leaf-{domain}", "[req]\ndistinguished_name = dn\nprompt = no\n[dn]\nO = Quorate\n"
                                             f"CN = *.{domain}\n[v3_leaf]\nbasicConstraints = critical, CA:FALSE\n"
                                             "keyUsage = critical, digitalSignature\nextendedKeyUsage = serverAuth\n"
                                             f"subjectAltName = DNS:*.{domain}, DNS:{domain}\n"
                                             "subjectKeyIdentifier = hash\nauthorityKeyIdentifier = keyid:always\n")
        steps = [
            ["genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-pkeyopt",
             "ec_param_enc:named_curve", "-out", key],
            ["req", "-new", "-key", key, "-config", cnf, "-out", csr],
            ["x509", "-req", "-in", csr, "-CA", self.p(CA_CERT), "-CAkey", self.p(CA_KEY), "-set_serial",
             "0x" + _secrets.token_hex(16), "-days", str(LEAF_DAYS), "-sha384", "-extfile", cnf, "-extensions",
             "v3_leaf", "-out", crt],
        ]
        self._steps(steps, f"the certificate for {domain}")
        self.ctx.remove(f"{paths.CA_DIR}/leaf-{domain}.cnf")
        self.ctx.remove(f"{paths.CA_DIR}/{domain}.csr")
        self._chmod(self.leaf_paths(domain)[1], 0o600)
        self._chmod(self.leaf_paths(domain)[0], 0o644)

    def _steps(self, steps: list[list[str]], what: str) -> None:
        for args in steps:
            proc = self._openssl(*args)
            if proc.returncode != 0:
                tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-2:]
                raise SetupError(f"Could not make {what} (openssl {args[0]}: {' / '.join(tail) or proc.returncode})")

    def _chmod(self, path: str, mode: int) -> None:
        import os
        real = self.ctx.path(path)
        if real.exists():
            os.chmod(real, mode)

    def leaf_ok(self, domain: str, meta: dict | None = None) -> bool:
        """The leaf exists, is signed by the current root, names the domain and has more than RENEW_DAYS left."""
        meta = self.meta() if meta is None else meta
        crt, key = self.leaf_paths(domain)
        if not (self.ctx.exists(crt) and self.ctx.exists(key)):
            return False
        if f"*.{domain}" not in (meta.get("leaves", {}).get(domain, {}).get("names") or []):
            return False
        if self._openssl("verify", "-CAfile", self.p(CA_CERT), self.p(crt)).returncode != 0:
            return False
        return self._openssl("x509", "-in", self.p(crt), "-noout", "-checkend",
                             str(RENEW_DAYS * 86400)).returncode == 0

    def describe(self, path: str) -> dict:
        """{"subject", "not_after", "sha256"} of a certificate (empty when there is none)."""
        if not self.ctx.exists(path):
            return {}
        proc = self._openssl("x509", "-in", self.p(path), "-noout", "-subject", "-enddate", "-fingerprint", "-sha256")
        out: dict = {}
        for line in (proc.stdout or "").splitlines():
            key, _, value = line.partition("=")
            key = key.strip().lower()
            if key == "subject":
                out["subject"] = value.strip()
            elif key == "notafter":
                out["not_after"] = value.strip()
            elif "fingerprint" in key:
                out["sha256"] = value.strip()
        return out

    def info(self) -> dict:
        meta = self.meta()
        return {"root": self.describe(CA_CERT), "permitted": meta.get("permitted", []),
                "leaves": {d: self.describe(self.leaf_paths(d)[0]) for d in meta.get("leaves", {})}}


# ------------------------------------------------------------------------------------------------------ gateway
class Gateway:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self.ca = CertificateAuthority(ctx)
        self._routes: list[dict] | None = None
        self._owner: str | None = None
        self._snapshot: dict[str, list[dict]] = {}
        self._domain: str | None = None
        self._enabled: bool | None = None

    # -------------------------------------------------------------------------------------------- settings
    def configure(self, *, domain: str | None = None, enabled: bool | None = None) -> None:
        """The gateway module says what this apply uses (before its choices are saved)."""
        if domain:
            self._domain = domain
        if enabled is not None:
            self._enabled = enabled

    @property
    def domain(self) -> str:
        if self._domain:
            return self._domain
        saved = self.ctx.store.config("gateway").get("domain")
        return saved or default_domain(self.ctx.is_dod)

    @property
    def domains(self) -> list[str]:
        extra = self.ctx.store.config("gateway").get("extra_domains") or []
        return list(dict.fromkeys([self.domain] + [d for d in extra if d]))

    @property
    def enabled(self) -> bool:
        if self._enabled is not None:
            return self._enabled
        state = self.ctx.store.state("gateway")
        return bool(state.get("enabled") and state.get("applied_at"))

    def ca_url(self, address: str | None = None) -> str:
        from quorate import adapters
        from quorate.net import lan
        host = address or lan(self.ctx).get("address") or self.ctx.hostname()
        listen = adapters.gateway_listen(self.ctx)      # S6: the layer may leave port 80 to CIPHER
        if listen and not listen.get("http_port"):
            port = listen.get("https_port", 443)
            return f"https://{host}{'' if port == 443 else f':{port}'}/quorate-ca.crt"
        port = listen.get("http_port", 80) if listen else 80
        return f"http://{host}{'' if port == 80 else f':{port}'}/quorate-ca.crt"

    # -------------------------------------------------------------------------------------------- routes
    def routes(self) -> list[dict]:
        if self._routes is None:
            data = self.ctx.read_json(paths.ROUTES_JSON, {})
            routes = data.get("routes", []) if isinstance(data, dict) else []
            self._routes = [r for r in routes if isinstance(r, dict) and r.get("host")]
        return self._routes

    def add_route(self, host: str, upstream: str, *, title: str | None = None, websocket: bool = True,
                  max_body: str = "0", timeout: int = 3600, tls_verify: bool = False, module: str | None = None,
                  **extra: Any) -> dict:
        """Route https://<host>.<domain> (or a full name under one of the domains) to `upstream`. The route belongs
        to the module being applied: applying it again replaces its routes."""
        name = (host or "").strip().lower().rstrip(".")
        fqdn = self.ctx.fqdn(name)
        if not HOST.match(fqdn) or route_domain(fqdn, self.domains) is None:
            raise SetupError(f"{host!r} is not a name under {self.domain} (a bug in Quorate)")
        m = UPSTREAM.match(upstream or "")
        if not m:
            raise SetupError(f"{upstream!r} is not an address the gateway can forward to (a bug in Quorate)")
        if not SIZE.match(str(max_body)):
            raise SetupError(f"{max_body!r} is not a size (a bug in Quorate)")
        owner = module or self._owner or self.ctx.module_id or "setup"
        route = {"host": fqdn, "name": fqdn.split(".", 1)[0], "upstream": upstream, "module": owner,
                 "title": title or fqdn.split(".", 1)[0], "websocket": bool(websocket), "max_body": str(max_body),
                 "timeout": int(timeout), "tls_verify": bool(tls_verify) or m.group(2) not in LOOPBACK}
        route.update({k: v for k, v in extra.items() if isinstance(v, (str, int, bool)) and k not in route})
        routes = self.routes()
        clash = next((r for r in routes if r["host"] == fqdn), None)
        if clash and clash["module"] != owner:
            raise SetupError(f"{fqdn} is already used by {clash['module']}.")
        if clash:
            routes.remove(clash)
        routes.append(route)
        return route

    def remove_route(self, host: str) -> bool:
        fqdn = self.ctx.fqdn(host)
        before = len(self.routes())
        self._routes = [r for r in self.routes() if r["host"] != fqdn]
        return len(self._routes) != before

    # engine hooks: a module's routes are the ones it adds while it is applied
    def begin(self, module_id: str) -> None:
        self._owner = module_id
        self._snapshot[module_id] = [r for r in self.routes() if r.get("module") == module_id]
        self._routes = [r for r in self.routes() if r.get("module") != module_id]

    def rollback(self, module_id: str) -> None:
        mine = self._snapshot.pop(module_id, [])
        self._routes = [r for r in self.routes() if r.get("module") != module_id] + mine
        self._owner = None

    def drop(self, module_id: str) -> None:
        self._routes = [r for r in self.routes() if r.get("module") != module_id]

    # -------------------------------------------------------------------------------------------- writing
    def commit(self) -> None:
        """Write routes.json and (when the gateway is on) the certificates and the nginx config."""
        self._owner = None
        ctx = self.ctx
        routes = sorted(self.routes(), key=lambda r: r["host"])
        data = {"domain": self.domain, "domains": self.domains, "enabled": self.enabled, "routes": routes,
                "ca_url": self.ca_url()}
        ctx.mkdir(paths.ETC)
        ctx.write_json(paths.ROUTES_JSON, data, mode=0o644)
        if not self.enabled:
            return
        if ctx.which("nginx") is None:
            ctx.warn("nginx is not installed: the app names (https://<app>." + self.domain + ") wait until it is.")
            return
        renewed = self.ca.ensure(self.domains, ctx.hostname())
        version = ctx.run(["nginx", "-v"], check=False)
        certs = {d: tuple(self.ca.leaf_paths(d)) for d in self.domains}
        front_provider = ctx.provider("gateway-front")         # S8: FreeIPA on this machine shares port 443
        front = front_provider.plan(ctx) if front_provider else None
        from quorate import adapters
        ipv6 = ctx.exists("/proc/net/if_inet6")
        if not ipv6:
            self._ipv4_only_main_config()
        text = render_nginx(routes, certs=certs, ca_cert=CA_CERT, fips=ctx.is_dod,
                            http2_on=nginx_has_http2_directive((version.stderr or "") + (version.stdout or "")),
                            ipv6=ipv6,
                            ca_bundle=("/etc/ssl/certs/ca-certificates.crt" if ctx.base == "ubuntu-layer"
                                       else "/etc/pki/tls/certs/ca-bundle.crt"),
                            auth=ctx.provider("gateway-auth"), front=front,
                            **adapters.gateway_listen(ctx))       # S6: ports on the DGX OS layer
        before = ctx.read_file(NGINX_CONF)
        changed = ctx.write_file(NGINX_CONF, text, 0o644)
        if front and front_provider.write(ctx, front):          # the stream router, checked with the rest
            changed = True
        if changed:
            test = ctx.run(["nginx", "-t"], check=False, timeout=60)
            if test.returncode != 0:
                if front:
                    front_provider.remove(ctx)
                if before is None:
                    ctx.remove(NGINX_CONF)
                else:
                    ctx.write_file(NGINX_CONF, before, 0o644, backup=False)
                tail = (test.stderr or test.stdout or "").strip().splitlines()[-2:]
                raise SetupError(f"The gateway's nginx settings did not pass nginx's own check, so the previous ones "
                                 f"stay: {' / '.join(tail)}")
        if not ctx.unit_active("nginx"):
            ctx.systemctl("enable", "--now", "nginx")
        elif changed or renewed:
            ctx.systemctl("reload", "nginx")
        if changed:
            ctx.say(f"Gateway: {len(routes)} app name{'s' if len(routes) != 1 else ''} under {self.domain}")

    def _ipv4_only_main_config(self) -> None:
        """IPv6 is off in this kernel (ipv6.disable=1): the distribution's nginx.conf still has `listen [::]:80` in
        its default site, so nginx would not start at all. Those lines are turned into comments (with a backup)."""
        main = self.ctx.read_file(NGINX_MAIN_CONF)
        if not main or not re.search(r"^\s*listen\s+\[::\]", main, re.M):
            return
        fixed = re.sub(r"^(\s*)(listen\s+\[::\].*)$", r"\1# \2   # Quorate: IPv6 is off on this machine", main,
                       flags=re.M)
        self.ctx.write_file(NGINX_MAIN_CONF, fixed, 0o644)
        self.ctx.say("nginx: IPv6 is off on this machine, so its default site listens on IPv4 only")

    def remove_config(self) -> bool:
        """The gateway is switched off: its nginx file goes (with a copy); nginx stays installed."""
        if not self.ctx.exists(NGINX_CONF):
            return False
        self.ctx.remove(NGINX_CONF, backup=True)
        if self.ctx.unit_active("nginx"):
            self.ctx.systemctl("reload", "nginx")
        return True
