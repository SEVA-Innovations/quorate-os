"""The gateway: every app at https://<app>.<domain>, through host nginx, with certificates from this server's own
certificate authority (quorate.gateway does the work at the end of each apply)."""

from __future__ import annotations

from quorate import gateway as gw
from quorate.module import Module, SetupError
from quorate.schema import field, info, warning

SITES_DEFAULT = "/etc/nginx/sites-enabled/default"


class Gateway(Module):
    id = "gateway"
    title = "Names and certificates"
    summary = "Every app at its own https:// name, with certificates this server makes itself."
    group = "Connect"
    order = 30
    optional = True
    default_enabled = True

    def schema(self, ctx):
        domain = ctx.gateway.domain
        fields = [
            field("domain", "hostname", "Name for the apps", default=gw.default_domain(ctx.is_dod), required=True,
                  pattern=r"[a-z0-9-]+(\.[a-z0-9-]+)+", error="Name for the apps: two or more parts, e.g. "
                  + gw.default_domain(ctx.is_dod),
                  help=f"Apps are reached as https://<app>.{domain}. Your network's DNS (the Network settings) "
                       f"answers for these names."),
            info("Phones and laptops trust these names once they have this server's certificate: open the "
                 "address below on each device (or scan the code) and install it."),
            {"key": "ca_url", "type": "qr", "label": "Certificate for your devices", "value": ctx.gateway.ca_url()},
        ]
        if ctx.is_dod:
            fields.append(info("TLS uses FIPS-approved settings only (TLS 1.2 and 1.3, ECDHE with AES-GCM, "
                               "ECDSA P-256/P-384 certificates)."))
        if not ctx.which("nginx"):
            fields.append(warning("nginx is not installed on this server, so the names wait until it is."))
        return {"fields": fields}

    def status(self, ctx):
        routes = [{"host": r["host"], "title": r.get("title"), "module": r.get("module")}
                  for r in ctx.gateway.routes()]
        return {"domain": ctx.gateway.domain, "enabled": ctx.gateway.enabled, "routes": routes,
                "ca_url": ctx.gateway.ca_url(), "ca": ctx.gateway.ca.info(),
                "nginx": ctx.unit_active("nginx") if ctx.which("nginx") else None}

    def apply(self, ctx, choices):
        domain = choices["domain"]
        if domain.endswith((".local", ".localhost")):
            raise SetupError("Name for the apps: .local belongs to mDNS and .localhost to this machine; use "
                             f"{gw.default_domain(ctx.is_dod)} or a name of your own.")
        ctx.gateway.configure(domain=domain, enabled=True)
        if not ctx.which("nginx"):
            return                     # the gateway says so when it writes the routes
        if ctx.which("setsebool"):
            # nginx forwards to the apps' loopback ports, which SELinux treats as non-web ports.
            ctx.run(["setsebool", "-P", "httpd_can_network_connect", "1"], check=False, timeout=300)
        if ctx.base == "ubuntu-layer" and ctx.path(SITES_DEFAULT).is_symlink():
            ctx.remove(SITES_DEFAULT)
            ctx.say("Turned off nginx's default site (it is still in /etc/nginx/sites-available)")
        ctx.firewall.allow("http")
        ctx.firewall.allow("https")
        ctx.say(f"Apps get names under {domain}; the certificate for your devices: {ctx.gateway.ca_url()}")

    def disable(self, ctx):
        ctx.gateway.configure(enabled=False)
        if ctx.gateway.remove_config():
            ctx.say("Gateway off: the apps are on their own ports only (its settings file was kept as a .bak)")
        ctx.firewall.remove("http")
        ctx.firewall.remove("https")

    def health(self, ctx):
        if not ctx.which("nginx"):
            return {"ok": False, "detail": "nginx is not installed", "services": []}
        ok = ctx.unit_active("nginx")
        expiring = [d for d in ctx.gateway.domains if not ctx.gateway.ca.leaf_ok(d)]
        detail = "" if ok else "nginx is not running"
        if expiring:
            detail = (detail + "; " if detail else "") + f"certificate to renew: {', '.join(expiring)}"
        return {"ok": ok and not expiring, "detail": detail,
                "services": [{"name": "Gateway (nginx)", "ok": ok, "unit": "nginx.service"}],
                "public": {"domain": ctx.gateway.domain, "routes": len(ctx.gateway.routes())}}

    def maintain(self, ctx):
        """Renewal: the engine's upkeep commits the gateway after the modules, which renews a certificate 30 days
        before it ends and reloads nginx."""
