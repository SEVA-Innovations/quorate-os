"""Remote access and devices (S1).

Consumer editions: Tailscale (the default: sign in with a QR code; subnet routes, exit node, Tailscale SSH) or
Headscale on this server (stack `headscale`: your own control server, no outside account; people sign in with their
Quorate login through OIDC when the identity part is on, devices join with one-time keys).

DOD editions: off by default. Remote access to CUI uses IPsec (libreswan, IKEv2, FIPS-approved algorithms only,
certificates from this server's CA, every device's traffic through the tunnel: no split tunnelling, NIST SP 800-171
3.13.7). Tailscale is offered only for administration that carries no CUI, with the warning that WireGuard is not
FIPS-approved (its devices reach only Cockpit and SSH: the firewall's remote zone).

Device actions (blueprint 3.9a): list_devices, enroll_device, remove_device; trust (the "trust this server's
certificate" QR), connect (sign this server in to Tailscale), device_files (an IPsec device's profiles).
"""

from __future__ import annotations

import base64
import json
import re
import secrets as _secrets
import time
from typing import Any

from quorate import paths
from quorate.controls import complete as complete_controls
from quorate.module import Module, SetupError
from quorate.modules import _netlib as nl
from quorate.net import lan, tailscale_status
from quorate.schema import field, info, option, warning

SYSCTL = "/etc/sysctl.d/90-quorate-tailscale.conf"
REGISTRY = f"{paths.ETC}/devices.json"
DEVICE_DIR = f"{paths.STATE_DIR}/devices"
HS_DIR = f"{paths.APPDATA}/headscale"
HS_CONFIG = f"{HS_DIR}/config/config.yaml"
HS_OIDC_SECRET = f"{HS_DIR}/config/oidc_client_secret"
HS_PORT = 8700
IPSEC_CONF = "/etc/ipsec.d/quorate.conf"
NSS_DIR = "/var/lib/ipsec/nss"
NSS_PWFILE = "/etc/ipsec.d/nsspassword"
CA_DIR = paths.CA_DIR
CA_KEY = f"{CA_DIR}/quorate-ca.key"
CA_CERT = f"{paths.PKI_DIR}/quorate-ca.crt"
IPSEC_DIR = f"{paths.PKI_DIR}/ipsec"
CRL_INDEX = f"{CA_DIR}/devices-index.txt"
CRL_NUMBER = f"{CA_DIR}/devices-crlnumber"
CRL = f"{IPSEC_DIR}/devices.crl"
SERVER_NICK = "quorate-vpn"
DEVICE_DAYS = 397
KEY_HOURS = 24
TAILSCALE_REPO = "/etc/yum.repos.d/tailscale.repo"
DOWNLOADS = {"phone": "https://tailscale.com/download", "laptop": "https://tailscale.com/download",
             "tv": "https://tailscale.com/download", "server": "https://tailscale.com/download/linux",
             "other": "https://tailscale.com/download"}


def now_iso(t: float | None = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if t is None else t))


class RemoteAccess(Module):
    id = "remote-access"
    title = "Remote access"
    summary = "Reach this server from your phone and laptop anywhere, privately. Nothing is opened to the internet."
    group = "Connect"
    order = 50
    optional = True
    default_enabled = True

    # ------------------------------------------------------------------------------------------------ the form
    def headscale_offered(self, ctx: Any) -> bool:
        return "headscale" in ctx.stacks.all()

    def schema(self, ctx):
        net = lan(ctx).get("network") or "no network found"
        ca = {"key": "trust", "type": "qr", "label": "Trust this server on your devices", "value": ctx.gateway.ca_url(),
              "help": "Scan on a phone, or open on a laptop, and install the certificate once: then every app and "
                      "this server's VPN open without warnings."}
        if ctx.is_dod:
            overlays = [option("none", "None", help="Recommended.")]
            overlays.append(option("tailscale", "Tailscale (WireGuard)", help="Administration only, never CUI."))
            if self.headscale_offered(ctx):
                overlays.append(option("headscale", "Headscale on this server", help="Administration only."))
            f = [
                field("ipsec", "toggle", "Remote CUI access over IPsec (FIPS)", default=True,
                      help="IKEv2 with FIPS-approved algorithms and a certificate per device from this server's CA."),
                field("ipsec_name", "hostname", "VPN name", default=f"vpn.{ctx.domain}", required=True,
                      when={"key": "ipsec", "truthy": True}, help="The name in this server's VPN certificate."),
                field("ipsec_public", "text", "Address devices connect to", default=lan(ctx).get("address") or "",
                      required=True, when={"key": "ipsec", "truthy": True},
                      help="From outside the site: your public address or name, forwarded to this server "
                           "(UDP 500 and 4500)."),
                field("ipsec_pool", "cidr", "Addresses for remote devices", default="10.250.0.0/24", version=4,
                      when={"key": "ipsec", "truthy": True}),
                info("No split tunnelling (NIST SP 800-171 3.13.7): a connected device sends everything through the "
                     "tunnel, and it may only reach the CUI network.", key="no_split",
                     when={"key": "ipsec", "truthy": True}),
                field("overlay", "select", "Also for administration (no CUI)", default="none", options=overlays),
                warning("WireGuard, and so Tailscale and Headscale, is not FIPS-approved. Use it only to administer "
                        "this server, never to reach or move CUI: its devices reach only the Control Center and SSH.",
                        key="fips_warning", when={"key": "overlay", "in": ["tailscale", "headscale"]}),
                field("ssh", "toggle", "Tailscale SSH", default=False, when={"key": "overlay", "equals": "tailscale"}),
                {"key": "connect", "type": "action", "action": "connect", "label": "Connect to Tailscale",
                 "icon": "link", "when": {"key": "overlay", "equals": "tailscale"}, "payload_keys": ["ssh"],
                 "help": "Shows a sign-in link; scan the code to sign in on your phone."},
                {"key": "login_qr", "type": "qr", "label": "Sign in", "value_from": "auth_url",
                 "when": {"key": "auth_url", "truthy": True}},
                ca,
            ]
            return {"default_enabled": False, "summary": "Reach this server from outside the site. IPsec is "
                    "FIPS-approved: use it for CUI.", "fields": f}
        providers = [option("tailscale", "Tailscale", help="Easiest: sign in with your Tailscale account.",
                            icon="waypoints")]
        if self.headscale_offered(ctx):
            providers.append(option("headscale", "Headscale on this server", help="Self-hosted: no outside "
                                    "account; people sign in with their Quorate login.", icon="server"))
        f = [
            field("provider", "select", "Service", default="tailscale", options=providers),
            field("routes", "toggle", f"Share your home network ({net}) with your devices", default=True,
                  help="Reach the printer and the rest of home through this server."),
            field("exit_node", "toggle", "Let your devices use this server's internet connection (exit node)",
                  default=False),
            field("ssh", "toggle", "Tailscale SSH", default=False),
            {"key": "connect", "type": "action", "action": "connect", "label": "Connect to Tailscale", "icon": "link",
             "when": {"key": "provider", "equals": "tailscale"}, "payload_keys": ["ssh"],
             "help": "Shows a sign-in link; scan the code to sign in on your phone."},
            {"key": "login_qr", "type": "qr", "label": "Sign in on your phone", "value_from": "auth_url",
             "when": {"key": "auth_url", "truthy": True}, "help": "The link works for a few minutes."},
            info("Approve the shared network or exit node for this machine in the Tailscale admin console.",
                 key="approve", when={"key": "provider", "equals": "tailscale"}),
        ]
        if self.headscale_offered(ctx):
            f += [
                field("headscale_url", "text", "Headscale address", default=f"https://headscale.{ctx.domain}",
                      pattern=r"https://[a-z0-9.-]+(:\d+)?", error="Headscale address: https://<name>",
                      when={"key": "provider", "equals": "headscale"},
                      help="Devices away from home need this name to reach this server: forward port 443 to it and "
                           "use a name you own, or keep it for home and Tailscale-style relays."),
                field("relay", "select", "Relays (when devices cannot reach each other directly)", default="public",
                      when={"key": "provider", "equals": "headscale"}, options=[
                          option("public", "Tailscale's relays", help="Work everywhere; they see only encrypted "
                                 "traffic."),
                          option("embedded", "This server", help="Nothing outside; needs UDP 3478 and the "
                                 "Headscale address reachable from the internet."),
                          option("both", "Both")]),
                field("derp_ipv4", "ip", "This server's public IPv4 address (for its relay)", version=4,
                      when={"key": "relay", "in": ["embedded", "both"]}),
                field("server_joins", "toggle", "This server joins its own network", default=True,
                      when={"key": "provider", "equals": "headscale"},
                      help="For the shared home network, the exit node and the app names on your devices."),
                info("Devices trust Headscale's address once they have this server's certificate (below). Phones: "
                     "in the Tailscale app choose 'Use an alternate server' (Android) or set the coordination server "
                     "in Settings (iPhone), then sign in.", key="headscale_help",
                     when={"key": "provider", "equals": "headscale"}),
            ]
        f.append(ca)
        return {"default_enabled": True, "fields": f}

    # ------------------------------------------------------------------------------------------------ helpers
    @staticmethod
    def method(ctx: Any, choices: dict) -> str:
        """tailscale | headscale (consumer); ipsec, plus the overlay, in DOD."""
        if ctx.is_dod:
            return "ipsec" if choices.get("ipsec", True) else (choices.get("overlay") or "none")
        return choices.get("provider") or "tailscale"

    @staticmethod
    def overlay(ctx: Any, choices: dict) -> str:
        if ctx.is_dod:
            return choices.get("overlay") or "none"
        return choices.get("provider") or "tailscale"

    def registry(self, ctx: Any) -> list[dict]:
        data = ctx.read_json(REGISTRY, {}) or {}
        return [d for d in data.get("devices", []) if isinstance(d, dict) and d.get("id")]

    def save_registry(self, ctx: Any, devices: list[dict]) -> None:
        ctx.mkdir(paths.ETC)
        ctx.write_json(REGISTRY, {"devices": devices}, mode=0o640)

    def hs(self, ctx: Any, *args: str) -> Any:
        """The headscale command inside its container, JSON output."""
        return ctx.run(["docker", "exec", "headscale", "headscale", *args, "-o", "json"], check=False, timeout=60)

    def firewall_refresh(self, ctx: Any, config: dict | None, previous: dict | None = None) -> bool:
        """Quorate's firewall writes its zones again (True); without it, Quorate 1's way: tailscale0 in the trusted
        zone at home (DOD: public, which has only SSH and Cockpit) and the IPsec service opened."""
        provider = ctx.firewall
        if hasattr(provider, "refresh") and provider.refresh({self.id: config}):
            return True
        if config is not None and self.overlay(ctx, config) in ("tailscale", "headscale"):
            ctx.firewall.add_interface(nl.OVERLAY_IF, zone="public" if ctx.is_dod else "trusted")
            if not ctx.is_dod and config.get("exit_node"):
                ctx.firewall.masquerade()
        if config is not None and ctx.is_dod and config.get("ipsec", True):
            ctx.firewall.allow("ipsec")
        if config is None and previous and not ctx.is_dod and previous.get("exit_node"):
            ctx.firewall.masquerade(on=False)
        return False

    # ------------------------------------------------------------------------------------------------ apply
    def apply(self, ctx, choices):
        overlay = self.overlay(ctx, choices)
        if ctx.is_dod and choices.get("ipsec", True):
            self.ipsec(ctx, choices)
        elif ctx.is_dod and ctx.exists(IPSEC_CONF):
            self.ipsec_off(ctx)
        if overlay == "headscale":
            self.headscale(ctx, choices)
        elif ctx.stacks.is_installed("headscale"):
            ctx.stacks.down("headscale")
            ctx.say("Headscale stopped (its database stays in /srv/appdata/headscale)")
        if overlay in ("tailscale", "headscale"):
            self.tailscale(ctx, choices, overlay)
        elif ctx.is_dod and ctx.which("tailscale") and ctx.unit_enabled("tailscaled"):
            self.tailscale_off(ctx)
        self.firewall_refresh(ctx, dict(ctx.config))

    # Tailscale ---------------------------------------------------------------------------------------------
    def ensure_tailscale(self, ctx: Any) -> None:
        if ctx.which("tailscale"):
            return
        if ctx.base != "el":
            raise SetupError("Tailscale is not installed (it comes with the consumer image).")
        # DOD images do not carry it (not FIPS-approved): download it only when the administrator chose it.
        ctx.write_file(TAILSCALE_REPO, "[tailscale-stable]\nname=Tailscale stable\n"
                                       "baseurl=https://pkgs.tailscale.com/stable/rhel/$releasever/$basearch\n"
                                       "enabled=1\ntype=rpm\nrepo_gpgcheck=1\ngpgcheck=1\n"
                                       "gpgkey=https://pkgs.tailscale.com/stable/rhel/$releasever/repo.gpg\n",
                       0o644, backup=False)
        if ctx.stream(["dnf", "-y", "install", "tailscale"]) != 0:
            raise SetupError("Tailscale is not on this server and could not be downloaded (no internet?).")

    def tailscale(self, ctx: Any, choices: dict, overlay: str) -> None:
        self.ensure_tailscale(ctx)
        hostname = ctx.hostname()
        ctx.systemctl("enable", "--now", "tailscaled")
        net = lan(ctx)
        routes = bool(choices.get("routes")) and not ctx.is_dod
        exit_node = bool(choices.get("exit_node")) and not ctx.is_dod
        prefs = ["--accept-dns=false", f"--hostname={hostname}",
                 f"--advertise-routes={net['network'] if routes and net['network'] else ''}",
                 f"--advertise-exit-node={'true' if exit_node else 'false'}",
                 f"--ssh={'true' if choices.get('ssh') else 'false'}"]
        forward = routes or exit_node
        ctx.write_file(SYSCTL, "# Made by Quorate Setup: this server routes for the tailnet (subnet router / exit "
                               f"node).\nnet.ipv4.ip_forward = {1 if forward else 0}\n"
                               f"net.ipv6.conf.all.forwarding = {1 if forward else 0}\n", backup=False)
        ctx.run(["sysctl", "-p", SYSCTL], check=False)
        state = tailscale_status(ctx)
        if state["state"] == "Running":
            ctx.run(["tailscale", "set"] + prefs, check=False)
            ctx.say(f"Tailscale: {state['name'] or hostname} ({', '.join(state['ips'])})")
            if (routes or exit_node) and overlay == "tailscale":
                ctx.detail("Approve the routes / exit node for this machine in the Tailscale admin console "
                           "(Machines).")
            if (routes or exit_node) and overlay == "headscale":
                self.hs_approve(ctx, state)
        elif overlay == "headscale" and choices.get("server_joins", True):
            self.join_headscale(ctx, prefs)
        else:
            ctx.say("Tailscale: not signed in yet - use 'Connect to Tailscale' on this page.")

    def tailscale_off(self, ctx: Any) -> None:
        ctx.run(["tailscale", "down"], check=False, timeout=30)
        ctx.systemctl("disable", "--now", "tailscaled")
        if ctx.remove(SYSCTL):
            ctx.run(["sysctl", "-w", "net.ipv4.ip_forward=0"], check=False)

    # Headscale ---------------------------------------------------------------------------------------------
    def headscale(self, ctx: Any, choices: dict) -> None:
        url = choices.get("headscale_url") or f"https://headscale.{ctx.domain}"
        ctx.stacks.install("headscale")                 # also asks identity for the OIDC client (stack.json)
        client = ctx.identity.get("headscale")
        oidc = None
        if client is not None and client.ready and client.issuer:
            ctx.write_file(HS_OIDC_SECRET, client.secret() + "\n", 0o600, backup=False)
            oidc = {"issuer": client.issuer, "client_id": client.client_id,
                    "secret_path": "/etc/headscale/oidc_client_secret"}
        elif ctx.remove(HS_OIDC_SECRET):
            pass
        records = nl.dns_records(ctx.read_json(paths.ROUTES_JSON, {}), "0.0.0.0", hostname=ctx.hostname(),
                                 domain=ctx.domain)
        dns_server = ctx.module_config("network").get("server_address") or lan(ctx).get("address")
        text = nl.headscale_config(server_url=url, listen_port=HS_PORT, base_domain=f"tail.{ctx.domain}",
                                   nameservers=["1.1.1.1", "9.9.9.9"] if not dns_server else [dns_server],
                                   split={ctx.domain: [dns_server]} if dns_server else {},
                                   derp=choices.get("relay") or "public", derp_ipv4=choices.get("derp_ipv4"),
                                   oidc=oidc)
        for sub in ("config", "lib", "run"):
            ctx.mkdir(f"{HS_DIR}/{sub}", 0o750)
        changed = ctx.write_file(HS_CONFIG, text, 0o640, backup=False)
        if not ctx.exists(f"{HS_DIR}/lib/extra-records.json"):
            ctx.write_file(f"{HS_DIR}/lib/extra-records.json", json.dumps(nl.headscale_records(records, None))
                           + "\n", 0o644, backup=False)
        if ctx.stacks.up("headscale") != 0:
            raise SetupError("Headscale did not start; its log is in Dozzle.")
        if changed:
            ctx.stream(["docker", "restart", "headscale"])
        ctx.say(f"Headscale: {url}" + (" (people sign in with their Quorate login)" if oidc else ""))

    def hs_user(self, ctx: Any, name: str) -> str:
        """The Headscale user id for a person (made when missing)."""
        name = nl.slug(name) or "devices"
        users = nl._js(self.hs(ctx, "users", "list").stdout) or []
        for u in users if isinstance(users, list) else []:
            if u.get("name") == name:
                return str(u.get("id"))
        made = nl._js(self.hs(ctx, "users", "create", name).stdout) or {}
        if not made.get("id"):
            users = nl._js(self.hs(ctx, "users", "list").stdout) or []
            made = next((u for u in users if isinstance(u, dict) and u.get("name") == name), {})
        if not made.get("id"):
            raise SetupError("Headscale did not make the person's account (is it running?).")
        return str(made["id"])

    def hs_key(self, ctx: Any, owner: str, hours: int = KEY_HOURS) -> dict:
        """A one-time pre-authentication key: {"key", "id", "expiration"}."""
        uid = self.hs_user(ctx, owner)
        key = nl._js(self.hs(ctx, "preauthkeys", "create", "--user", uid, "--expiration", f"{hours}h").stdout) or {}
        if not key.get("key"):
            raise SetupError("Headscale did not make a key for the device (is it running?).")
        return {"key": key["key"], "id": str(key.get("id", "")), "expiration": key.get("expiration")}

    def join_headscale(self, ctx: Any, prefs: list[str]) -> None:
        key = self.hs_key(ctx, "server", 1)
        keyfile = f"{paths.RUN_DIR}/headscale-join.key"
        ctx.mkdir(paths.RUN_DIR, 0o755)
        ctx.write_file(keyfile, key["key"] + "\n", 0o600, backup=False)
        try:
            ctx.run(["tailscale", "up", f"--login-server=http://127.0.0.1:{HS_PORT}",
                     f"--auth-key=file:{ctx.path(keyfile)}", "--reset"] + prefs, check=False, timeout=120)
        finally:
            ctx.remove(keyfile)
        ctx.say("This server joined its Headscale network")

    def hs_approve(self, ctx: Any, state: dict) -> None:
        nodes = nl.parse_headscale_nodes(self.hs(ctx, "nodes", "list").stdout)
        me = next((n for n in nodes if set(n.get("addresses") or []) & set(state.get("ips") or [])), None)
        net = lan(ctx).get("network")
        if me and net:
            self.hs(ctx, "nodes", "approve-routes", "--identifier", me["id"], "--routes", f"{net},0.0.0.0/0,::/0")

    # IPsec -------------------------------------------------------------------------------------------------
    def openssl(self, ctx: Any, *args: str, input: str | None = None) -> Any:
        proc = ctx.run(["openssl", *args], check=False, timeout=60, input=input)
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-2:]
            raise SetupError(f"openssl {args[0]} failed: {' / '.join(tail) or proc.returncode}")
        return proc

    def issue(self, ctx: Any, name: str, dns: list[str], ips: list[str], eku: str, folder: str,
              days: int = DEVICE_DAYS) -> dict:
        """A P-256 certificate from this server's CA (its name constraints: DNS names under the gateway domains)."""
        if not (ctx.exists(CA_KEY) and ctx.exists(CA_CERT)) and ctx.gateway.enabled and ctx.which("openssl"):
            ctx.gateway.ca.ensure(ctx.gateway.domains, ctx.hostname())     # the first apply: made now, not at its end
        if not (ctx.exists(CA_KEY) and ctx.exists(CA_CERT)):
            raise SetupError("This server's certificate authority is not made yet: turn on Names and certificates "
                             "(the gateway) and apply first.")
        ctx.mkdir(folder, 0o700)
        p = ctx.path
        key, csr, crt, cnf = (f"{folder}/{name}.{x}" for x in ("key", "csr", "crt", "cnf"))
        san = ", ".join([f"DNS:{d}" for d in dns] + [f"IP:{i}" for i in ips])
        ctx.write_file(cnf, f"[req]\ndistinguished_name = dn\nprompt = no\n[dn]\nO = Quorate\nCN = {dns[0]}\n"
                            f"[ext]\nbasicConstraints = critical, CA:FALSE\nkeyUsage = critical, digitalSignature\n"
                            f"extendedKeyUsage = {eku}\nsubjectAltName = {san}\nsubjectKeyIdentifier = hash\n"
                            "authorityKeyIdentifier = keyid:always\n", 0o600, backup=False)
        serial = _secrets.token_hex(16)
        self.openssl(ctx, "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-pkeyopt",
                     "ec_param_enc:named_curve", "-out", str(p(key)))
        self.openssl(ctx, "req", "-new", "-key", str(p(key)), "-config", str(p(cnf)), "-out", str(p(csr)))
        self.openssl(ctx, "x509", "-req", "-in", str(p(csr)), "-CA", str(p(CA_CERT)), "-CAkey", str(p(CA_KEY)),
                     "-set_serial", f"0x{serial}", "-days", str(days), "-sha384", "-extfile", str(p(cnf)),
                     "-extensions", "ext", "-out", str(p(crt)))
        ctx.remove(csr)
        ctx.remove(cnf)
        return {"key": key, "crt": crt, "serial": _index_serial(serial),
                "expires_at": now_iso(time.time() + days * 86400)}

    def p12(self, ctx: Any, cert: dict, name: str, password: str, out: str) -> str:
        self.openssl(ctx, "pkcs12", "-export", "-inkey", str(ctx.path(cert["key"])), "-in",
                     str(ctx.path(cert["crt"])), "-certfile", str(ctx.path(CA_CERT)), "-name", name,
                     "-keypbe", "AES-256-CBC", "-certpbe", "AES-256-CBC", "-macalg", "sha256",
                     "-passout", "stdin", "-out", str(ctx.path(out)), input=password + "\n")
        return out

    def nss(self, ctx: Any) -> None:
        """libreswan's NSS database, with a password (NSS in FIPS mode wants one), kept in nsspassword (0600)."""
        if ctx.exists(f"{NSS_DIR}/cert9.db"):
            return
        password = ctx.secrets.get_or_create("ipsec.nss", 24)
        ctx.run(["ipsec", "initnss", "--nssdir", NSS_DIR], check=False, timeout=60)
        pwfile = f"{paths.RUN_DIR}/nss-new.pw"
        ctx.mkdir(paths.RUN_DIR, 0o755)
        ctx.write_file(pwfile, password + "\n", 0o600, backup=False)
        empty = f"{paths.RUN_DIR}/nss-old.pw"
        ctx.write_file(empty, "\n", 0o600, backup=False)
        try:
            ctx.run(["certutil", "-W", "-d", f"sql:{ctx.path(NSS_DIR)}", "-f", str(ctx.path(empty)), "-@",
                     str(ctx.path(pwfile))], check=False, timeout=60)
        finally:
            ctx.remove(pwfile)
            ctx.remove(empty)
        ctx.write_file(NSS_PWFILE, f"NSS Certificate DB:{password}\nNSS FIPS 140-2 Certificate DB:{password}\n",
                       0o600, backup=False)

    def ipsec(self, ctx: Any, choices: dict) -> None:
        if not ctx.which("ipsec"):
            raise SetupError("libreswan is not installed, so IPsec cannot be set up (it is on the DOD image).")
        name = choices.get("ipsec_name") or f"vpn.{ctx.domain}"
        public = str(choices.get("ipsec_public") or "").strip()
        meta = ctx.read_json(f"{IPSEC_DIR}/server.json", {}) or {}
        self.nss(ctx)
        if meta.get("name") != name or meta.get("public") != public or not ctx.exists(f"{IPSEC_DIR}/server.crt"):
            ips = [public] if re.fullmatch(r"[0-9.]+|[0-9a-fA-F:]+", public) else []
            dns = [name] + ([public] if public and not ips and public != name else [])
            cert = self.issue(ctx, "server", dns, ips, "serverAuth, 1.3.6.1.5.5.8.2.2", IPSEC_DIR)
            password = _secrets.token_urlsafe(18)
            out = self.p12(ctx, cert, SERVER_NICK, password, f"{IPSEC_DIR}/server.p12")
            pwfile = f"{paths.RUN_DIR}/p12.pw"
            ctx.write_file(pwfile, password + "\n", 0o600, backup=False)
            try:
                ctx.run(["certutil", "-D", "-d", f"sql:{ctx.path(NSS_DIR)}", "-n", SERVER_NICK, "-f",
                         str(ctx.path(NSS_PWFILE))], check=False)
                ctx.run(["pk12util", "-i", str(ctx.path(out)), "-d", f"sql:{ctx.path(NSS_DIR)}", "-w",
                         str(ctx.path(pwfile)), "-k", str(ctx.path(NSS_PWFILE))], check=False, timeout=60)
                ctx.run(["certutil", "-M", "-d", f"sql:{ctx.path(NSS_DIR)}", "-n", "Quorate Root CA", "-t",
                         "CT,,", "-f", str(ctx.path(NSS_PWFILE))], check=False)
            finally:
                ctx.remove(pwfile)
                ctx.remove(out)
                ctx.remove(cert["key"])
            ctx.write_json(f"{IPSEC_DIR}/server.json", {"name": name, "public": public,
                                                        "serial": cert["serial"], "expires_at": cert["expires_at"]},
                           mode=0o644)
            ctx.say(f"IPsec: made this server's VPN certificate for {name} (ECDSA P-256, from its CA)")
        nw = ctx.module_config("network")
        fw = ctx.module_config("firewall")
        cui = [n for n in (nl.network_of(fw.get("enclave_address")), lan(ctx).get("network")) if n]
        dns = [nw.get("server_address") or lan(ctx).get("address")] if ctx.module_enabled("network") else []
        text = nl.libreswan_conf(server_id=name, server_cert=SERVER_NICK, pool=choices.get("ipsec_pool") or
                                 "10.250.0.0/24", dns=[d for d in dns if d], domain=ctx.domain, cui_networks=cui)
        changed = ctx.write_file(IPSEC_CONF, text, 0o644, backup=False)
        if changed:
            check = ctx.run(["ipsec", "addconn", "--checkconfig", "--config", "/etc/ipsec.conf"], check=False,
                            timeout=60)
            if check.returncode != 0:
                ctx.remove(IPSEC_CONF)
                raise SetupError("libreswan refused the IPsec settings: " +
                                 ((check.stderr or check.stdout or "").strip().splitlines() or ["?"])[-1])
        ctx.systemctl("enable", "ipsec")
        if changed or not ctx.unit_active("ipsec"):
            ctx.systemctl("restart", "ipsec")
        ctx.say(f"IPsec: remote CUI access at {public or name} (IKEv2, AES-GCM, ECDSA; all traffic through the "
                "tunnel)")

    def ipsec_off(self, ctx: Any) -> None:
        ctx.remove(IPSEC_CONF)
        ctx.systemctl("disable", "--now", "ipsec")
        ctx.say("IPsec off: remote devices cannot connect (their certificates are kept until removed)")

    # ------------------------------------------------------------------------------------------------ off
    def disable(self, ctx):
        prev = dict(ctx.previous or ctx.config or {})
        if ctx.which("tailscale"):
            self.tailscale_off(ctx)
        if ctx.stacks.is_installed("headscale"):
            ctx.stacks.down("headscale")
        if ctx.is_dod and ctx.exists(IPSEC_CONF):
            self.ipsec_off(ctx)
        self.firewall_refresh(ctx, None, prev)
        ctx.say("Remote access off (this server left its tailnet; sign in again to turn it back on)")

    # ------------------------------------------------------------------------------------------------ status
    def status(self, ctx):
        choices = ctx.module_config(self.id)
        enabled = ctx.module_enabled(self.id)
        overlay = self.overlay(ctx, choices) if enabled else "none"
        out: dict = {"method": self.method(ctx, choices) if enabled else None, "overlay": overlay,
                     "provider": choices.get("provider") or ("ipsec" if ctx.is_dod else "tailscale"),
                     "lan": lan(ctx), "ca_url": ctx.gateway.ca_url(), "domain": ctx.domain,
                     "devices": len(self.registry(ctx)), "methods": self.methods(ctx, choices) if enabled else []}
        if ctx.which("tailscale") or not ctx.is_dod:
            out["tailscale"] = tailscale_status(ctx)
        if not ctx.is_dod:
            out["headscale"] = {"enabled": enabled and overlay == "headscale",
                                "url": choices.get("headscale_url") or f"https://headscale.{ctx.domain}",
                                "running": bool(ctx.stacks.states().get("headscale", {}).get("running")),
                                "relay": choices.get("relay", "public"),
                                "oidc": ctx.exists(HS_OIDC_SECRET)}
        else:
            meta = ctx.read_json(f"{IPSEC_DIR}/server.json", {}) or {}
            out["ipsec"] = {"enabled": enabled and bool(choices.get("ipsec", True)), "name": meta.get("name"),
                            "public": meta.get("public"), "pool": choices.get("ipsec_pool", "10.250.0.0/24"),
                            "certificate_expires": meta.get("expires_at"),
                            "running": enabled and ctx.unit_active("ipsec")}
            out["controls"] = complete_controls(self.controls(ctx, choices, enabled),
                                                evidence=f"{IPSEC_CONF}; ipsec trafficstatus; Devices page")
        return out

    def methods(self, ctx: Any, choices: dict) -> list[str]:
        out = []
        if ctx.is_dod and choices.get("ipsec", True):
            out.append("ipsec")
        overlay = self.overlay(ctx, choices)
        if overlay in ("tailscale", "headscale"):
            out.append(overlay)
        return out

    def controls(self, ctx: Any, choices: dict, enabled: bool) -> list[dict]:
        def c(cid, state, evidence):
            return {"id": cid, "state": state, "evidence": evidence}
        ipsec = enabled and bool(choices.get("ipsec", True))
        overlay = self.overlay(ctx, choices) if enabled else "none"
        conf = ctx.read_file(IPSEC_CONF) or ""
        fips = (ctx.read_file("/proc/sys/crypto/fips_enabled") or "").strip() == "1"
        devices = [d for d in self.registry(ctx) if d.get("via") == "ipsec"]
        if not enabled:
            return [c("3.1.12", "met", "No remote access to this server is set up."),
                    c("3.13.7", "met", "No remote access: split tunnelling cannot happen.")]
        out = []
        if ipsec:
            out.append(c("3.1.12", "partial", f"Remote sessions are IPsec only, per device certificate "
                         f"({len(devices)} device{'s' if len(devices) != 1 else ''}); connected devices are listed on "
                         "the Devices page and logged by libreswan in the journal. Reviewing them is the "
                         "organisation's."))
            out.append(c("3.1.13", "met" if "aes256_gcm16" in conf else "partial",
                         f"IKEv2 with {nl.IKE_FIPS} / ESP {nl.ESP_FIPS} (FIPS-approved), ECDSA certificates."))
            out.append(c("3.1.14", "met" if overlay == "none" else "partial",
                         "All remote access terminates at this server's IPsec gateway (zone quorate-vpn)." +
                         ("" if overlay == "none" else f" {overlay.title()} is on too, for administration only "
                                                       "(Cockpit and SSH).")))
            out.append(c("3.13.7", "met" if "narrowing=no" in conf and "leftsubnet=0.0.0.0/0" in conf else
                         "not_met", "The server offers only 0.0.0.0/0 and refuses narrower traffic selectors "
                         "(narrowing=no), so a connected device cannot split its traffic; the firewall lets tunnelled "
                         "traffic reach only the CUI network (policies quorate-vpn-cui / quorate-vpn-out)."))
            out.append(c("3.13.8", "met", "Remote traffic is encrypted with IPsec ESP AES-GCM; app traffic with "
                         "TLS 1.2/1.3 at the gateway."))
            out.append(c("3.13.11", "partial" if fips else "not_met",
                         ("FIPS mode is on: libreswan uses the system's NSS/OpenSSL FIPS providers. Whether those "
                          "binaries are the CMVP-validated ones is shown by the compliance page.") if fips else
                         "FIPS mode is off on this machine."))
            out.append(c("3.13.15", "met", "IKEv2 peers authenticate with certificates from this server's CA "
                         "(ECDSA P-256, name-constrained); removed devices are revoked (CRL in libreswan's NSS)."))
            out.append(c("3.5.2", "met", "Each remote device is identified by its own certificate before it "
                         "connects."))
        else:
            out.append(c("3.1.13", "not_met" if overlay != "none" else "met",
                         "Only the WireGuard overlay is on: not FIPS-approved, administration only."
                         if overlay != "none" else "No remote access."))
        if overlay != "none":
            out.append(c("3.1.15", "partial", f"{overlay.title()} reaches only Cockpit and SSH (zone quorate-remote); "
                         "Tailscale SSH is " + ("on" if choices.get("ssh") else "off") + "."))
        return out

    def health(self, ctx):
        services = []
        overlay = self.overlay(ctx, ctx.config)
        if overlay == "headscale":
            services.append({"name": "Headscale", "ok": bool(ctx.stacks.states().get("headscale", {})
                                                             .get("running"))})
        if ctx.is_dod and ctx.config.get("ipsec", True):
            services.append({"name": "IPsec (libreswan)", "ok": ctx.unit_active("ipsec"), "unit": "ipsec.service"})
        bad = [s["name"] for s in services if not s["ok"]]
        return {"ok": not bad, "detail": f"not running: {', '.join(bad)}" if bad else "", "services": services,
                "public": {"method": self.method(ctx, ctx.config), "devices": len(self.registry(ctx))}}

    def maintain(self, ctx):
        """Renew this server's IPsec certificate 30 days before it ends."""
        meta = ctx.read_json(f"{IPSEC_DIR}/server.json", {}) or {}
        if ctx.is_dod and ctx.config.get("ipsec", True) and meta.get("expires_at"):
            left = time.mktime(time.strptime(meta["expires_at"], "%Y-%m-%dT%H:%M:%SZ")) - time.time()
            if left < 30 * 86400:
                ctx.write_json(f"{IPSEC_DIR}/server.json", {**meta, "name": None}, mode=0o644)
                self.ipsec(ctx, ctx.config)

    # ------------------------------------------------------------------------------------------------ actions
    def actions(self):
        return {"login": self.login, "connect": self.connect, "list_devices": self.list_devices,
                "enroll_device": self.enroll_device, "remove_device": self.remove_device, "trust": self.trust,
                "device_files": self.device_files}

    def login(self, ctx, payload: dict) -> dict:
        """Start signing this server in to Tailscale: {"state", "auth_url"} (Quorate 1's tailscale-login)."""
        ctx.systemctl("enable", "--now", "tailscaled")
        state = tailscale_status(ctx)
        if state["state"] == "Running":
            return {"state": "Running", "auth_url": ""}
        ctx.systemctl("stop", "quorate-tailscale-up")
        args = ["systemd-run", "--unit=quorate-tailscale-up", "--collect", "--quiet",
                "tailscale", "up", "--accept-dns=false", f"--hostname={ctx.hostname()}", "--timeout=15m"]
        if payload.get("ssh"):
            args.append("--ssh")
        ctx.run(args, check=False)
        for _ in range(1 if ctx.dry_run else 30):
            state = tailscale_status(ctx)
            if state["auth_url"] or state["state"] == "Running" or ctx.dry_run:
                break
            time.sleep(1)
        return {"state": state["state"], "auth_url": state["auth_url"]}

    def connect(self, ctx, payload: dict) -> dict:
        """The Control Center's "Connect to Tailscale": the sign-in link as a QR code (action result keys)."""
        if ctx.is_dod:
            self.ensure_tailscale(ctx)
        out = self.login(ctx, payload)
        if out["state"] == "Running":
            return {"ok": True, "message": "This server is signed in to Tailscale.", "values": out}
        if not out["auth_url"]:
            return {"ok": False, "message": "Tailscale gave no sign-in link yet; try again in a moment.",
                    "values": out}
        return {"ok": True, "message": "Open the link or scan the code to sign this server in to your tailnet.",
                "url": out["auth_url"], "url_label": "Open the sign-in page", "qr": out["auth_url"],
                "qr_label": "Sign in on your phone", "values": out}

    def trust(self, ctx, payload: dict) -> dict:
        url = ctx.gateway.ca_url()
        return {"ok": True, "url": url, "url_label": "Download the certificate", "qr": url,
                "qr_label": "Trust this server", "message": "Open this on the device and install the certificate "
                "(iPhone: Settings > General > About > Certificate Trust Settings, turn it on). Then the apps and "
                "the VPN open without warnings.",
                "values": {"ca_url": url, "fingerprint": ctx.gateway.ca.describe(CA_CERT).get("sha256", "")}}

    def list_devices(self, ctx, payload: dict) -> dict:
        choices = ctx.module_config(self.id)
        enabled = ctx.module_enabled(self.id)
        registry = self.registry(ctx)
        overlay = self.overlay(ctx, choices) if enabled else "none"
        ts: list[dict] = []
        if overlay == "tailscale" and ctx.which("tailscale"):
            proc = ctx.run(["tailscale", "status", "--json"], check=False, timeout=15)
            ts = nl.tailscale_devices(nl._js(proc.stdout), registry)
        hs: list[dict] = []
        if overlay == "headscale" and ctx.stacks.is_installed("headscale"):
            hs = nl.parse_headscale_nodes(self.hs(ctx, "nodes", "list").stdout)
        ipsec: list[dict] = []
        if ctx.is_dod and ctx.which("ipsec") and choices.get("ipsec", True):
            ipsec = nl.parse_trafficstatus(ctx.run(["ipsec", "trafficstatus"], check=False, timeout=15).stdout)
        net = ctx.module_config("network") if ctx.module_enabled("network") else {}
        leases = nl.parse_leases(ctx.read_file("/var/lib/dnsmasq/quorate.leases") or "") if net.get(
            "dhcp_server") or net.get("router") else []
        devices = nl.merge_devices(registry=registry, tailscale=ts, headscale=hs, ipsec=ipsec, leases=leases,
                                   reservations=list(net.get("reservations") or []), now=time.time())
        people = self.people(ctx)
        if people:
            for d in devices:
                if d.get("owner"):
                    d["owner"] = self.owner_username(d["owner"], people)
        me = tailscale_status(ctx) if ts or hs else {}
        own = {"name": me.get("name")} if me else {}
        return {"ok": True, "values": {"devices": devices, "methods": self.methods(ctx, choices) if enabled else [],
                                       "server": own}}

    @staticmethod
    def people(ctx) -> list[dict]:
        provider = ctx.provider("identity")
        try:
            return list(provider.people(ctx)) if provider is not None and hasattr(provider, "people") else []
        except Exception:  # noqa: BLE001 - another area's provider must not break the device list
            return []

    @staticmethod
    def owner_username(owner: str, people: list[dict]) -> str:
        """Devices belong to a person by username (the People page counts them by it): an owner given as a person's
        name or email (or a Tailscale login) becomes that person's username; anything else stays as it is."""
        text = str(owner or "").strip()
        low = text.lower()
        for p in people:
            if low and low in (str(p.get("username", "")).lower(), str(p.get("email", "")).lower(),
                               str(p.get("name", "")).lower()):
                return p["username"]
        return text

    def enroll_device(self, ctx, payload: dict) -> dict:
        owner = self.owner_username(str(payload.get("owner") or ctx.user or "").strip(), self.people(ctx))
        name = str(payload.get("name") or "").strip()
        kind = str(payload.get("kind") or "other")
        if not name or len(name) > 63 or not re.match(r"^[\w .'()-]+$", name):
            return {"ok": False, "message": "Give the device a short name (letters, digits, spaces, - and _)."}
        if kind not in nl.KINDS:
            return {"ok": False, "message": f"Kind must be one of: {', '.join(nl.KINDS)}."}
        if not owner:
            return {"ok": False, "message": "Choose whose device it is."}
        choices = ctx.module_config(self.id)
        if not ctx.module_enabled(self.id):
            return {"ok": False, "message": "Turn on Remote access first (Setup > Connect)."}
        methods = self.methods(ctx, choices)
        via = str(payload.get("via") or (methods[0] if methods else ""))
        if via not in methods:
            return {"ok": False, "message": f"{via or 'That way'} is not set up on this server."}
        registry = self.registry(ctx)
        dev_id = f"{via}-{nl.slug(owner)[:20]}-{nl.slug(name)[:24]}-{_secrets.token_hex(2)}"
        entry = {"id": dev_id, "name": name, "owner": owner, "kind": kind, "via": via, "created_at": now_iso()}
        if via == "tailscale":
            url = DOWNLOADS[kind]
            registry.append(entry)
            self.save_registry(ctx, registry)
            return {"ok": True, "message": f"Install Tailscale on {name}, open it and sign in with the account this "
                    "server uses. The device shows up here once it is in.", "url": url, "url_label":
                    "Get Tailscale", "qr": url, "qr_label": "Scan on the device", "values": {"expires_at": None,
                                                                                            "id": dev_id}}
        if via == "headscale":
            key = self.hs_key(ctx, owner)
            server = choices.get("headscale_url") or f"https://headscale.{ctx.domain}"
            entry.update(key_id=key["id"], expires_at=key.get("expiration") or now_iso(time.time() + KEY_HOURS * 3600))
            registry.append(entry)
            self.save_registry(ctx, registry)
            steps = {"phone": "In the Tailscale app: Android, menu > Use an alternate server; iPhone, Settings > "
                              "Tailscale > Alternate coordination server. Enter the address, then sign in",
                     "tv": "In the Tailscale app choose Use an alternate server, enter the address, then sign in",
                     "laptop": "Run: tailscale up --login-server " + server + " --auth-key <the key>",
                     "server": "Run: tailscale up --login-server " + server + " --auth-key <the key>",
                     "other": "Point the Tailscale app at the address, then sign in or use the key"}[kind]
            return {"ok": True, "message": f"{steps}. The one-time key works for {KEY_HOURS} hours.", "url": server,
                    "url_label": "Headscale address", "qr": server, "qr_label": "Scan on the device",
                    "secret": key["key"], "secret_label": "One-time key", "values": {
                        "expires_at": entry["expires_at"], "login_server": server, "id": dev_id}}
        # IPsec: a certificate for the device, packed as PKCS#12 with a one-time password, plus profiles
        domain = ctx.domain
        remote_id = f"{nl.slug(name)[:30] or 'device'}.{nl.slug(owner)[:20] or 'people'}.devices.{domain}"
        folder = f"{DEVICE_DIR}/{dev_id}"
        cert = self.issue(ctx, "device", [remote_id], [], "clientAuth", folder)
        password = _secrets.token_urlsafe(12)
        p12 = self.p12(ctx, cert, remote_id, password, f"{folder}/{nl.slug(name) or 'device'}.p12")
        ctx.remove(cert["key"])
        p12_b64 = base64.b64encode(ctx.path(p12).read_bytes()).decode() if ctx.exists(p12) else ""
        meta = ctx.read_json(f"{IPSEC_DIR}/server.json", {}) or {}
        server = meta.get("public") or choices.get("ipsec_public") or lan(ctx).get("address") or ""
        server_id = meta.get("name") or choices.get("ipsec_name") or f"vpn.{domain}"
        files = [p12]
        sswan = f"{folder}/{nl.slug(name) or 'device'}.sswan"
        ctx.write_file(sswan, nl.ipsec_profile_sswan(name=name, server=server, server_id=server_id, p12_b64=p12_b64,
                                                     remote_id=remote_id), 0o600, backup=False)
        apple = f"{folder}/{nl.slug(name) or 'device'}.mobileconfig"
        uid = "{:08X}-{:04X}-4{:03X}-A{:03X}-{:012X}".format(*(int(_secrets.token_hex(n), 16) for n in (4, 2, 2, 2, 6)))
        ctx.write_file(apple, nl.ipsec_profile_apple(name=name, server=server, server_id=server_id, p12_b64=p12_b64,
                                                     remote_id=remote_id, uid=uid), 0o600, backup=False)
        files += [sswan, apple]
        entry.update(remote_id=remote_id, serial=cert["serial"], expires_at=cert["expires_at"], files=files,
                     cert=cert["crt"])
        registry.append(entry)
        self.save_registry(ctx, registry)
        return {"ok": True, "message": f"Install this server's certificate first (the code), then the profile for "
                f"{name}: iPhone/iPad/Mac the .mobileconfig, Android the .sswan (strongSwan app), others the .p12. "
                "The password opens the profile once.", "url": ctx.gateway.ca_url(), "url_label":
                "This server's certificate", "qr": ctx.gateway.ca_url(), "qr_label": "Trust this server first",
                "secret": password, "secret_label": "Profile password",
                "values": {"expires_at": cert["expires_at"], "id": dev_id, "remote_id": remote_id, "server": server,
                           "files": [{"name": f.rsplit("/", 1)[-1], "path": f} for f in files]}}

    def device_files(self, ctx, payload: dict) -> dict:
        entry = next((d for d in self.registry(ctx) if d["id"] == payload.get("id")), None)
        if not entry:
            return {"ok": False, "message": "There is no such device."}
        files = [f for f in entry.get("files") or [] if ctx.exists(f)]
        return {"ok": True, "values": {"files": [{"name": f.rsplit("/", 1)[-1], "path": f} for f in files]}}

    def revoke(self, ctx: Any, entry: dict) -> None:
        """Put the device's certificate on the CRL and hand it to libreswan."""
        if not entry.get("serial") or not ctx.exists(CA_KEY):
            return
        ctx.mkdir(IPSEC_DIR, 0o755)
        index = ctx.read_file(CRL_INDEX) or ""
        entry["serial"] = _index_serial(entry["serial"])
        if f"\t{entry['serial']}\t" not in index:
            expires = time.strftime("%y%m%d%H%M%SZ", time.strptime(entry.get("expires_at") or now_iso(),
                                                                    "%Y-%m-%dT%H:%M:%SZ"))
            index += f"R\t{expires}\t{time.strftime('%y%m%d%H%M%SZ', time.gmtime())}\t{entry['serial']}\tunknown\t" \
                     f"/O=Quorate/CN={entry.get('remote_id', '')}\n"
            ctx.write_file(CRL_INDEX, index, 0o600, backup=False)
        if not ctx.exists(CRL_NUMBER):
            ctx.write_file(CRL_NUMBER, "1000\n", 0o600, backup=False)
        cnf = f"{CA_DIR}/crl.cnf"
        ctx.write_file(cnf, f"[ca]\ndefault_ca = q\n[q]\ndatabase = {ctx.path(CRL_INDEX)}\ncrlnumber = "
                            f"{ctx.path(CRL_NUMBER)}\ncertificate = {ctx.path(CA_CERT)}\nprivate_key = "
                            f"{ctx.path(CA_KEY)}\ndefault_md = sha384\ndefault_crl_days = 30\n", 0o600, backup=False)
        try:
            self.openssl(ctx, "ca", "-config", str(ctx.path(cnf)), "-gencrl", "-out", str(ctx.path(CRL)))
        finally:
            ctx.remove(cnf)
        if ctx.which("crlutil") and ctx.exists(f"{NSS_DIR}/cert9.db"):
            der = f"{IPSEC_DIR}/devices.crl.der"
            self.openssl(ctx, "crl", "-in", str(ctx.path(CRL)), "-outform", "DER", "-out", str(ctx.path(der)))
            ctx.run(["crlutil", "-I", "-d", f"sql:{ctx.path(NSS_DIR)}", "-i", str(ctx.path(der)), "-B", "-f",
                     str(ctx.path(NSS_PWFILE))], check=False)
            ctx.run(["ipsec", "whack", "--deleteid", "--name", entry.get("remote_id", "")], check=False)

    def remove_device(self, ctx, payload: dict) -> dict:
        dev_id = str(payload.get("id") or "")
        registry = self.registry(ctx)
        entry = next((d for d in registry if d["id"] == dev_id), None)
        if dev_id.startswith("hs:"):
            node = dev_id[3:]
            entry = entry or next((d for d in registry if d.get("via") == "headscale"
                                   and str(d.get("node_id")) == node), None)
            self.hs(ctx, "nodes", "delete", "--identifier", node, "--force")
            msg = "Removed from your Headscale network: it cannot connect any more."
        elif dev_id.startswith("ts:"):
            msg = ("Forgotten here. To cut it off, remove it in the Tailscale admin console (Machines): this "
                   "server cannot do that without an API key.")
            if entry is None:
                return {"ok": True, "message": msg, "url": "https://login.tailscale.com/admin/machines",
                        "url_label": "Open the admin console"}
        elif dev_id.startswith("lan:"):
            return {"ok": False, "message": "This device is on your network, not a remote one: remove its fixed "
                                            "address in Network > DHCP instead."}
        elif entry is None:
            return {"ok": False, "message": "There is no such device."}
        else:
            msg = "Removed."
        if entry is not None:
            if entry.get("via") == "headscale" and entry.get("key_id"):
                self.hs(ctx, "preauthkeys", "expire", "--id", str(entry["key_id"]))
                msg = msg if dev_id.startswith("hs:") else "The unused key is cancelled."
            if entry.get("via") == "ipsec":
                self.revoke(ctx, entry)
                for f in entry.get("files") or []:
                    ctx.remove(f)
                try:
                    ctx.path(f"{DEVICE_DIR}/{entry['id']}").rmdir()
                except OSError:
                    pass
                msg = "Its certificate is revoked: it cannot connect any more."
            registry = [d for d in registry if d is not entry]
            self.save_registry(ctx, registry)
        return {"ok": True, "message": msg}


def _index_serial(serial: str) -> str:
    """A serial as openssl's CA database writes it: upper-case hex, whole bytes (an even number of digits, leading
    zero bytes dropped). A random serial starting with one zero digit used to lose it and give "bad serial number
    length" when the device was revoked."""
    text = str(serial or "").upper()
    text = text if len(text) % 2 == 0 else "0" + text
    while len(text) > 2 and text.startswith("00"):
        text = text[2:]
    return text or "00"
