"""Accounts: one sign-in per person for every app.

Single sign-on with Keycloak (realm "quorate", https://auth.<domain>), the groups of blueprint 3.8, an OIDC client
for every app that asks (ctx.identity.oidc_client / stack.json "oidc"), the gateway's sign-in in front of apps that
have none of their own (oauth2-proxy through nginx auth_request), and the people actions of blueprint 3.9a. On the
desktop editions a person can also get a computer account (DOD: a local account that U3's SSSD domain serves, so a
smart card can be mapped to it). docs/decisions/identity.md has the research and the reasons.
"""

from __future__ import annotations

import json
import time

from quorate import identity as registry
from quorate.module import Module, SetupError
from quorate.modules import _idhelpers as h
from quorate.modules._keycloak import Keycloak, KeycloakError, MemoryKeycloak, Unreachable
from quorate.schema import field, info, option, warning

ROUTE = "auth"
BASE = "http://127.0.0.1:8950"
PROXY = "http://127.0.0.1:8951"
REALM = "quorate"
ADMIN_CLIENT = "quorate-setup"
BOOTSTRAP_CLIENT = "quorate-bootstrap"
ADMIN_SECRET = "identity.admin-client"
BOOTSTRAP_SECRET = "stacks.identity.kc_bootstrap_secret"
MAIL_SECRET = "identity.mail-password"
STATE_DIR = "/var/lib/quorate/identity"
SUMMARY = f"{STATE_DIR}/summary.json"
DRY_KEYCLOAK = f"{STATE_DIR}/dry-run-keycloak.json"
BCFIPS_SRC = (f"{STATE_DIR}/bcfips", "/usr/share/quorate/identity/bcfips")
PROVIDERS_DIR = "/srv/appdata/keycloak/providers"
TRUST_DIR = "/srv/appdata/keycloak/truststores"
SMARTCARD_CAS = "/etc/sssd/pki/sssd_auth_ca_db.pem"
VALKEY_DIR = "/srv/appdata/sso-sessions"
VALKEY_GID = 1000                                   # the valkey group inside valkey/valkey:8.1-alpine
# Bouncy Castle FIPS (the versions Keycloak 26.8's FIPS guide names; SHA-256 checked against Maven Central's own
# .sha256 files on 2026-11-26). bc-fips is the FIPS 140-3 module of CMVP certificate #4943 (BC-FJA).
BCFIPS = (
    ("bc-fips-2.1.3.jar", "https://repo1.maven.org/maven2/org/bouncycastle/bc-fips/2.1.3/bc-fips-2.1.3.jar",
     "f55fc476ede820d5c03fe87e6ced5bb0095e1dc30b387445846a3ff0274f8c0e"),
    ("bctls-fips-2.1.25.jar", "https://repo1.maven.org/maven2/org/bouncycastle/bctls-fips/2.1.25/bctls-fips-2.1.25.jar",
     "af604aa5b337725872651067a819ebc03aa298685572b0b2ad5343c786faad0a"),
    ("bcpkix-fips-2.1.13.jar", "https://repo1.maven.org/maven2/org/bouncycastle/bcpkix-fips/2.1.13/bcpkix-fips-2.1.13.jar",
     "cf161ba2f6b4505816f4661663b3e0771184a50ee5b178a0018c817b336f0e5c"),
    ("bcutil-fips-2.1.8.jar", "https://repo1.maven.org/maven2/org/bouncycastle/bcutil-fips/2.1.8/bcutil-fips-2.1.8.jar",
     "f44904f61552c823bcc3686a24052ee3135212d547754eaa2ff6532e210103cb"),
)
CONSUMER_POLICY = "length(10) and maxLength(128) and notUsername and notEmail"
DOD_POLICY = ("length(15) and maxLength(128) and upperCase(1) and lowerCase(1) and digits(1) and specialChars(1) and "
              "notUsername and notEmail and passwordHistory(5) and hashAlgorithm(pbkdf2-sha512) and "
              "hashIterations(210000)")
GROUP_LABELS = {"quorate-admins": "Administrators", "quorate-users": "Everyone", "media": "Media", "family": "Family",
                "guests": "Guests", "cipher-operators": "CIPHER operators", "cipher-analysts": "CIPHER analysts",
                "cui-users": "CUI users", "auditors": "Auditors"}
GROUP_HELP = {"quorate-admins": "Can change this server and see every device password",
              "quorate-users": "Every person (added by itself)", "media": "Plex, Jellyfin, requests",
              "family": "Family apps and files", "guests": "Only what you share with guests",
              "cipher-operators": "Run capture in CIPHER", "cipher-analysts": "Review and analyse in CIPHER",
              "cui-users": "May handle CUI", "auditors": "Read the audit records and evidence"}

# How each app signs people in, and whether the gateway asks for the single sign-on in front of it by default.
#   sso: oidc (its own single sign-on, wired through stack.json "oidc"), plugin / manual (OIDC after a manual step),
#        external (trusts the gateway), header (reads the user from a header), own (its own accounts), none (no
#        sign-in at all), plex (plex.tv accounts)
#   admins: only quorate-admins get past the gateway; api: paths left to the app's own API keys (phone apps)
APPS = {
    "homepage": {"sso": "none", "gate": True},
    "dockge": {"sso": "own", "gate": True, "admins": True},
    "portainer": {"sso": "manual", "gate": True, "admins": True},
    "dozzle": {"sso": "header", "gate": True, "admins": True},
    "uptime": {"sso": "own", "gate": True, "admins": True, "api": ["/api/push/", "/api/badge/"]},
    "scrutiny": {"sso": "none", "gate": True, "admins": True},
    "filebrowser": {"sso": "header", "gate": True},
    "duplicati": {"sso": "own", "gate": True, "admins": True},
    "adguard": {"sso": "own", "gate": True, "admins": True, "api": ["/dns-query"]},
    "plex": {"sso": "plex", "gate": False},
    "jellyfin": {"sso": "plugin", "gate": False},
    "seerr": {"sso": "own", "gate": True},
    "tdarr": {"sso": "none", "gate": True, "admins": True},
    "sonarr": {"sso": "external", "gate": True, "admins": True, "api": ["/api/", "/feed/"]},
    "radarr": {"sso": "external", "gate": True, "admins": True, "api": ["/api/", "/feed/"]},
    "prowlarr": {"sso": "external", "gate": True, "admins": True, "api": ["/api/", "/1/", "/2/", "/3/"]},
    "bazarr": {"sso": "external", "gate": True, "admins": True, "api": ["/api/"]},
    "qbittorrent": {"sso": "own", "gate": True, "admins": True, "api": ["/api/"]},
    "sabnzbd": {"sso": "own", "gate": True, "admins": True, "api": ["/api"]},
    "romm": {"sso": "oidc", "gate": False},
    "crafty": {"sso": "own", "gate": True, "admins": True},
    "cipher": {"sso": "own", "gate": False},
    "vault": {"sso": "oidc", "gate": False},
}
SSO_WORDS = {"oidc": "its own single sign-on", "plugin": "SSO plugin; TV apps use its own accounts",
             "manual": "OAuth after a step in its settings", "external": "trusts the gateway", "header": "reads the user",
             "own": "its own sign-in", "none": "no sign-in of its own", "plex": "plex.tv accounts"}


# ============================================================================================== connections
_DRY: dict = {}


def transport_for(ctx):
    """The HTTP transport: tests set ctx.http_transport; a dry run without one keeps Keycloak in a JSON file under
    the dry-run root (one per process, so every call sees the same state); a real run uses urllib (None)."""
    given = getattr(ctx, "http_transport", None)
    if given is not None:
        return given
    if ctx.dry_run:
        ctx.mkdir(STATE_DIR, 0o700)
        path = str(ctx.path(DRY_KEYCLOAK))
        if path not in _DRY:
            _DRY[path] = MemoryKeycloak(path)
        return _DRY[path]
    return None


def connect(ctx, *, need_setup: bool = True) -> Keycloak:
    """Keycloak, signed in as Quorate's own admin client."""
    if need_setup and not (ctx.store.state("identity").get("applied_at") and ctx.store.state("identity").get("enabled")):
        raise SetupError("Single sign-on is not set up yet: turn on Accounts in Setup and press Apply.")
    secret = ctx.secrets.get(ADMIN_SECRET)
    if not secret:
        raise SetupError("Single sign-on has no admin access yet: press Apply in Setup (Accounts) once more.")
    return Keycloak(BASE, ADMIN_CLIENT, secret, transport=transport_for(ctx))


def issuer(ctx) -> str:
    return f"https://{ctx.fqdn(ROUTE)}/realms/{REALM}"


def account_url(ctx) -> str:
    return f"https://{ctx.fqdn(ROUTE)}/realms/{REALM}/account"


def identity_ok(ctx) -> bool:
    state = ctx.store.state("identity")
    return bool(state.get("enabled") and state.get("ok") and state.get("applied_at"))


def gated_routes(ctx) -> list[str]:
    """The apps the gateway asks the sign-in for: the ones chosen, plus apps that came later and are gated by
    default (the choice only covers the apps that were there when it was made)."""
    return gated_routes_from(ctx, ctx.store.config("identity"))


def known_routes(ctx) -> dict[str, dict]:
    """{route: {"name", "stack"}} of every app this edition offers (from the stacks)."""
    out = {}
    for stack in ctx.stacks.all().values():
        for svc in stack.services:
            if svc.get("route") and svc["route"] != ROUTE:
                out[svc["route"]] = {"name": svc.get("name") or svc["route"], "stack": stack.id}
    return out


def gated_routes_from(ctx, cfg: dict) -> list[str]:
    gate = cfg.get("gate")
    if gate is None:
        return default_gate(ctx)
    seen = set(cfg.get("gate_known") or gate)
    return sorted(set(g for g in gate if g != ROUTE) | {r for r in default_gate(ctx) if r not in seen})


def default_gate(ctx) -> list[str]:
    return [r for r in known_routes(ctx) if APPS.get(r, {}).get("gate")]


def write_summary(ctx, kc: Keycloak, fips: bool | None = None) -> None:
    """/var/lib/quorate/identity/summary.json: counts for status() and Heal (no network needed to read)."""
    old = ctx.read_json(SUMMARY, {}) or {}
    people = kc.users("quorate_kind:person")
    groups = kc.groups()
    admins = len(kc.group_members(groups["quorate-admins"])) if "quorate-admins" in groups else 0
    clients = sorted(c["clientId"] for c in kc.clients() if (c.get("attributes") or {}).get("quorate.managed"))
    new = {"people": len(people), "admins": admins, "clients": clients,
           "fips": old.get("fips", False) if fips is None else fips}
    if {k: old.get(k) for k in new} == new:
        return                              # unchanged: the file (and its time) stay as they are
    ctx.mkdir(STATE_DIR, 0o700)
    ctx.write_json(SUMMARY, {**new, "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")}, mode=0o600)


# ============================================================================================== the providers
class KeycloakProvider:
    """ctx.identity's provider (docs/decisions/core.md section 5): makes every requested OIDC client in Keycloak."""

    def issuer(self, ctx) -> str:
        return issuer(ctx)

    def provision(self, ctx, clients) -> None:
        if not identity_ok(ctx):
            return
        try:
            kc = connect(ctx)
            # the end of every apply: the notice the compliance module chose (after Accounts, in the first setup)
            kc.ensure_realm(h.login_notice_settings(ctx))
            h.record_login_notice(ctx)
            scope_id = None
            wanted = set()
            for c in clients:
                wanted.add(c.client_id)
                rep = {"clientId": c.client_id, "name": c.name, "enabled": True, "protocol": "openid-connect",
                       "publicClient": c.public, "redirectUris": c.redirect_uris, "webOrigins": ["+"],
                       "standardFlowEnabled": True, "implicitFlowEnabled": False, "directAccessGrantsEnabled": False,
                       "serviceAccountsEnabled": False, "frontchannelLogout": True,
                       "attributes": {"quorate.managed": "true", "quorate.module": str(c.module or ""),
                                      "post.logout.redirect.uris": "+"}}
                if c.public:
                    rep["attributes"]["pkce.code.challenge.method"] = "S256"
                else:
                    rep["secret"] = c.secret()
                    rep["clientAuthenticatorType"] = "client-secret"
                cid = kc.ensure_client(rep)
                if scope_id is None:
                    scope_id = kc.ensure_groups_scope()
                have = kc.call("GET", f"/{REALM}/clients/{cid}/default-client-scopes") or []
                if not any(s.get("id") == scope_id for s in have):
                    kc.call("PUT", f"/{REALM}/clients/{cid}/default-client-scopes/{scope_id}")
            for existing in kc.clients():
                attrs = existing.get("attributes") or {}
                if attrs.get("quorate.managed") == "true" and attrs.get("quorate.kind") != "service" \
                        and existing["clientId"] not in wanted:
                    kc.delete_client(existing["clientId"])
                    ctx.detail(f"Single sign-on: removed the app sign-in {existing['clientId']} (nothing asks for it)")
            write_summary(ctx, kc)
        except Unreachable as exc:
            ctx.warn(f"App sign-ins wait until single sign-on runs again ({exc}).")

    def remove(self, ctx, client_id: str) -> None:
        if identity_ok(ctx):
            try:
                connect(ctx).delete_client(client_id)
            except (Unreachable, SetupError):
                pass

    def people(self, ctx) -> list[dict]:
        """[{username, name, email}] of the people (for other modules: whose device is this?). No device counts, so
        S1's list_devices can call it without calling back. Empty when single sign-on is not reachable."""
        if not identity_ok(ctx):
            return []
        try:
            kc = connect(ctx)
            out = []
            for u in kc.users("quorate_kind:person"):
                made = ((u.get("attributes") or {}).get("quorate_email") or [""])[0] == "made"
                name = " ".join(x for x in (u.get("firstName"), u.get("lastName")) if x) or u["username"]
                out.append({"username": u["username"], "name": name, "email": "" if made else (u.get("email") or "")})
            return out
        except (Unreachable, SetupError):
            return []


class GatewayAuth:
    """The "gateway-auth" provider: nginx lines that ask for the single sign-on in front of chosen apps
    (oauth2-proxy via auth_request) and pass the smart card certificate to Keycloak."""

    def __init__(self, ctx) -> None:
        self.ctx = ctx

    def _route_app(self, route: dict) -> str:
        return route.get("name") or route["host"].split(".", 1)[0]

    def gated(self, route: dict) -> bool:
        ctx = self.ctx
        if not identity_ok(ctx) or route.get("module") == "identity":
            return False
        return self._route_app(route) in gated_routes(ctx)

    def _cac(self) -> bool:
        return bool(self.ctx.is_dod and self.ctx.store.config("identity").get("cac") and identity_ok(self.ctx))

    def server_lines(self, route: dict) -> list[str]:
        if route.get("module") == "identity" and self._route_app(route) == ROUTE:
            lines = ["    # Keycloak's pages set large cookies", "    proxy_buffer_size 32k;", "    proxy_buffers 8 32k;"]
            if self._cac():
                lines += ["    # Smart card (CAC/PIV) sign-in: the browser offers the card's certificate; Keycloak checks it",
                          "    ssl_verify_client optional_no_ca;", "    ssl_verify_depth 4;"]
            return lines
        if not self.gated(route):
            return []
        app = APPS.get(self._route_app(route), {})
        query = "?allowed_groups=quorate-admins" if app.get("admins") else ""
        headers = ["        proxy_set_header Host $host;",
                   "        proxy_set_header X-Real-IP $remote_addr;",
                   "        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
                   "        proxy_set_header X-Forwarded-Proto https;",
                   "        proxy_set_header X-Forwarded-Host $host;"]
        lines = ["    # Single sign-on in front of this app (Quorate Accounts; oauth2-proxy on " + PROXY[7:] + ")",
                 "    proxy_buffer_size 16k;", "    proxy_buffers 8 16k;",
                 "    location /oauth2/ {", "        auth_request off;", f"        proxy_pass {PROXY};", *headers,
                 "        proxy_set_header X-Auth-Request-Redirect $request_uri;", "    }",
                 "    location = /oauth2/auth {", "        internal;", "        auth_request off;",
                 f"        proxy_pass {PROXY}/oauth2/auth{query};", "        proxy_pass_request_body off;",
                 '        proxy_set_header Content-Length "";', *headers,
                 "        proxy_set_header X-Forwarded-Uri $request_uri;", "    }",
                 "    auth_request /oauth2/auth;",
                 "    auth_request_set $quorate_user $upstream_http_x_auth_request_preferred_username;",
                 "    auth_request_set $quorate_email $upstream_http_x_auth_request_email;",
                 "    auth_request_set $quorate_groups $upstream_http_x_auth_request_groups;",
                 "    auth_request_set $quorate_cookie $upstream_http_set_cookie;",
                 "    add_header Set-Cookie $quorate_cookie;",
                 "    error_page 401 = /oauth2/sign_in;"]
        for prefix in app.get("api", []):
            lines += [f"    # {prefix}: the app's own API keys (phone apps, other apps)",
                      f"    location ^~ {prefix} {{", "        auth_request off;", f"        proxy_pass {route['upstream']};",
                      "        proxy_http_version 1.1;", *headers, "        proxy_buffering off;", "    }"]
        return lines

    def location_lines(self, route: dict) -> list[str]:
        if route.get("module") == "identity" and self._route_app(route) == ROUTE:
            return ["        proxy_set_header ssl-client-cert $ssl_client_escaped_cert;"] if self._cac() else []
        if not self.gated(route):
            return []
        return ["        # who signed in, for apps that read it (only behind the gateway's sign-in)",
                "        proxy_set_header X-Forwarded-User $quorate_user;",
                "        proxy_set_header X-Forwarded-Email $quorate_email;",
                "        proxy_set_header X-Forwarded-Groups $quorate_groups;",
                "        proxy_set_header Remote-User $quorate_user;",
                "        proxy_set_header Remote-Email $quorate_email;",
                "        proxy_set_header Remote-Groups $quorate_groups;"]


# ============================================================================================== the module
class Identity(Module):
    id = "identity"
    title = "Accounts"
    summary = "One sign-in per person for every app (single sign-on), with groups for what each person may use."
    group = "People"
    order = 40
    requires = ("gateway",)
    optional = True
    default_enabled = True

    # ------------------------------------------------------------------------------------------ schema
    def schema(self, ctx):
        dod = ctx.is_dod
        routes = known_routes(ctx)
        gate_options = []
        for route, meta in sorted(routes.items()):
            app = APPS.get(route, {})
            words = SSO_WORDS.get(app.get("sso", ""), "")
            help_text = (f"{words}; " if words else "") + ("administrators only" if app.get("admins") else "everyone")
            gate_options.append(option(route, meta["name"], help=help_text))
        fields = [
            info(f"Each person gets one sign-in for every app at https://{ctx.fqdn(ROUTE)}. Apps with single sign-on "
                 "of their own use it directly; for the others the gateway asks for it first."),
            field("admin_email", "email", "Your email", required=False,
                  help="For your own sign-in and password resets. It stays on this server."),
            field("mfa", "select", "Second step at sign-in (an authenticator app)", default="admins" if dod else "off",
                  options=[option("off", "Off"), option("admins", "Administrators", help="Recommended"),
                           option("everyone", "Everyone")],
                  help="Asked for the first time each person signs in. A smart card counts as the second step."),
        ]
        if gate_options:
            fields.append(field("gate", "multiselect", "Ask for the sign-in in front of these apps",
                                options=gate_options, default=[r for r in default_gate(ctx)], style="chips",
                                help="Plex and Jellyfin stay open to their TV apps; apps with their own single "
                                     "sign-on do not need it."))
        fields += [
            field("mail", "toggle", "Send invitations and password resets by email", default=False,
                  help="Needs a mail server Quorate may send through. Without it, people get a one-time password."),
            field("mail_host", "hostname", "Mail server", when={"key": "mail", "truthy": True}, required=True,
                  width="half"),
            field("mail_port", "number", "Port", default=587, min=1, max=65535, when={"key": "mail", "truthy": True},
                  width="half"),
            field("mail_from", "email", "Send as", when={"key": "mail", "truthy": True}, required=True, width="half"),
            field("mail_security", "select", "Security", default="starttls", when={"key": "mail", "truthy": True},
                  options=[option("starttls", "STARTTLS"), option("ssl", "TLS"), option("none", "None")],
                  width="half"),
            field("mail_user", "text", "Mail user name", when={"key": "mail", "truthy": True}, width="half"),
            field("mail_password", "password", "Mail password", when={"key": "mail", "truthy": True},
                  has_value=ctx.secrets.exists(MAIL_SECRET), width="half",
                  help="Leave it empty to keep the one set before."),
        ]
        if dod:
            fields += [
                field("cac", "toggle", "Smart cards (CAC / PIV) for web sign-in", default=False,
                      help="People sign in to the apps with their card. Import the DoD or your organisation's "
                           "certificate authorities first (Smart card on the DOD Desktop, or the file below)."),
                field("cac_ca", "text", "Smart card certificate authorities (PEM file)", default=SMARTCARD_CAS,
                      monospace=True, when={"key": "cac", "truthy": True}),
                field("cac_map", "select", "Match the card to a person by", default="upn",
                      when={"key": "cac", "truthy": True},
                      options=[option("upn", "Principal name (EDIPI@mil)", help="The card's UPN, set on each person"),
                               option("cn", "Common name", help="e.g. DOE.JANE.Q.1234567890")]),
            ]
            if not self.fips_ready(ctx):
                fields.append(warning("Single sign-on runs without FIPS mode until the Bouncy Castle FIPS files are "
                                      "on this server (the offline image brings them; online they are fetched)."))
        fields.append({"key": "admin_password", "type": "secret_reveal", "action": "admin_password",
                       "label": "Your single sign-on password",
                       "help": "A one-time password for your own sign-in: you choose your own the first time."})
        return {"fields": fields}

    # ------------------------------------------------------------------------------------------ status
    def status(self, ctx):
        summary = ctx.read_json(SUMMARY, {}) or {}
        links = []
        if identity_ok(ctx):
            links = [{"name": "Your account", "url": account_url(ctx), "about": "Password, second step, sessions"},
                     {"name": "Single sign-on admin", "url": f"https://{ctx.fqdn(ROUTE)}/admin/{REALM}/console/",
                      "about": "Keycloak's own console (administrators)"}]
        return {"sso": identity_ok(ctx), "issuer": issuer(ctx), "url": account_url(ctx),
                "people": summary.get("people", 0), "admins": summary.get("admins", 0),
                "clients": summary.get("clients", []), "gated": gated_routes(ctx) if identity_ok(ctx) else [],
                "fips": summary.get("fips", False), "groups": registry.groups(ctx.is_dod),
                "group_labels": {g: GROUP_LABELS.get(g, g) for g in registry.groups(ctx.is_dod)},
                "desktop_accounts": ctx.is_desktop, "updated_at": summary.get("updated_at"), "links": links,
                **({"controls": self.controls(ctx, summary)} if ctx.is_dod else {})}

    def controls(self, ctx, summary: dict) -> list[dict]:
        """What single sign-on enforces, for the compliance matrix (S4's controls contract). Only while Accounts is
        set up; the settings are the realm's (realm_settings) and the second-step choice."""
        from quorate.controls import control
        if not identity_ok(ctx):
            return [control("3.5.3", "not_met", "Single sign-on is not set up, so no second step is asked for.",
                            "Setup > Accounts")]
        c = ctx.module_config(self.id)
        mfa = c.get("mfa") or ("admins" if ctx.is_dod else "off")
        cards = bool(c.get("cac"))
        page, ev = "People page; Keycloak realm quorate", "/var/log/quorate/accounts.log"
        if mfa == "everyone" or cards:
            mfa_state, mfa_text = "met", ("Every person signs in with a second step (an authenticator app)"
                                          if mfa == "everyone" else "Smart cards (CAC/PIV) are the first step and a "
                                          "password the second") + " to every app behind single sign-on."
        elif mfa == "admins":
            mfa_state, mfa_text = "partial", ("Administrators sign in with a second step (an authenticator app); "
                                              "other people do not yet: choose Everyone for network access.")
        else:
            mfa_state, mfa_text = "not_met", "No second step is asked for at sign-in."
        fips = bool(summary.get("fips"))
        return [
            control("3.5.1", "met", f"Each person has their own account ({summary.get('people', 0)} people); devices "
                    "and services have their own logins (Logins page).", page),
            control("3.5.2", "met", "Apps behind the gateway and apps with single sign-on ask for the person's "
                    "sign-in first.", "/etc/nginx/conf.d/quorate.conf (auth_request); " + page),
            control("3.5.3", mfa_state, mfa_text, "Setup > Accounts > Second step; " + page),
            control("3.5.7", "met", "Passwords: at least 15 characters with upper and lower case, a digit and a "
                    "special character.", "Keycloak password policy (realm quorate)"),
            control("3.5.8", "met", "The last 5 passwords cannot be used again.", "Keycloak password policy"),
            control("3.5.9", "met", "New people and resets get a one-time password that must be changed at the "
                    "first sign-in.", ev),
            control("3.5.10", "met" if fips else "partial", "Passwords are stored only as PBKDF2-SHA512 hashes"
                    + (" made by Bouncy Castle FIPS." if fips else "; Keycloak runs without FIPS mode until the "
                       "Bouncy Castle FIPS files are in place."), "Keycloak password policy (hashAlgorithm)"),
            control("3.5.11", "met", "The sign-in page never shows the password and gives the same answer for a wrong "
                    "user name or password.", "https://" + ctx.fqdn(ROUTE)),
            control("3.1.1", "partial", "Only people with an account reach the apps behind single sign-on; who gets "
                    "an account is the organisation's decision.", page),
            control("3.1.2", "partial", "Administrator tools are limited to the quorate-admins group; other apps to "
                    "the groups chosen for them.", page),
            control("3.1.8", "met", "Three wrong passwords lock the account for 15 minutes.",
                    "Keycloak brute-force detection (realm quorate)"),
            control("3.1.11", "met", "A sign-in ends after 15 minutes without use and after 10 hours at most.",
                    "Keycloak sessions (realm quorate); oauth2-proxy cookie 10 h"),
        ]

    # ------------------------------------------------------------------------------------------ apply
    def fips_ready(self, ctx) -> bool:
        return all(ctx.exists(f"{PROVIDERS_DIR}/{name}") for name, _, _ in BCFIPS) or bool(self._bcfips_source(ctx))

    def _bcfips_source(self, ctx) -> str | None:
        for folder in BCFIPS_SRC:
            if all(ctx.exists(f"{folder}/{name}") for name, _, _ in BCFIPS):
                return folder
        return None

    def install_bcfips(self, ctx) -> bool:
        """The Bouncy Castle FIPS jars into Keycloak's providers folder, each checked against its SHA-256: from the
        offline image (or a USB copy) when there, else from Maven Central. True when all four are in place."""
        import hashlib
        ctx.mkdir(PROVIDERS_DIR, 0o755)
        source = self._bcfips_source(ctx)
        for name, url, sha in BCFIPS:
            target = f"{PROVIDERS_DIR}/{name}"
            if ctx.exists(target) and hashlib.sha256(ctx.path(target).read_bytes()).hexdigest() == sha:
                continue
            data = None
            if source:
                data = ctx.path(f"{source}/{name}").read_bytes()
            elif not ctx.dry_run:
                try:
                    import urllib.request
                    with urllib.request.urlopen(url, timeout=120) as resp:   # noqa: S310 - fixed https URL
                        data = resp.read()
                except OSError as exc:
                    ctx.warn(f"Could not fetch {name} ({exc}); single sign-on starts without FIPS mode.")
                    return False
            if data is None:
                return False
            if hashlib.sha256(data).hexdigest() != sha:
                ctx.warn(f"{name} does not match its known checksum, so it is not used.")
                return False
            ctx.path(target).write_bytes(data)
            ctx.path(target).chmod(0o644)
        return True

    def trust_files(self, ctx, choices) -> None:
        """Keycloak's trust store: this server's CA, and the smart card CAs when cards are on."""
        ctx.mkdir(TRUST_DIR, 0o755)
        own = ctx.read_file(h.CA_CERT)
        if own:
            ctx.write_file(f"{TRUST_DIR}/quorate-ca.pem", own, 0o644, backup=False)
        cards = f"{TRUST_DIR}/smartcard-cas.pem"
        if ctx.is_dod and choices.get("cac"):
            text = ctx.read_file(choices.get("cac_ca") or SMARTCARD_CAS)
            if not text or "BEGIN CERTIFICATE" not in text:
                raise SetupError(f"Smart cards: there are no certificate authorities in {choices.get('cac_ca')} yet "
                                 "(quorate-smartcard import-ca, or your organisation's PEM file).")
            ctx.write_file(cards, text, 0o644, backup=False)
        else:
            ctx.remove(cards)

    def realm_settings(self, ctx, choices) -> dict:
        dod = ctx.is_dod
        settings = {
            "enabled": True, "displayName": "Quorate", "registrationAllowed": False, "loginWithEmailAllowed": True,
            "duplicateEmailsAllowed": False, "editUsernameAllowed": False, "rememberMe": not dod, "verifyEmail": False,
            "sslRequired": "external", "bruteForceProtected": True, "permanentLockout": False,
            "failureFactor": 3 if dod else 10, "waitIncrementSeconds": 900 if dod else 60,
            "maxFailureWaitSeconds": 900, "maxDeltaTimeSeconds": 900 if dod else 43200,
            "accessTokenLifespan": 600, "ssoSessionIdleTimeout": 900 if dod else 7 * 86400,
            "ssoSessionMaxLifespan": 10 * 3600 if dod else 30 * 86400,
            "passwordPolicy": DOD_POLICY if dod else CONSUMER_POLICY,
            "resetPasswordAllowed": bool(choices.get("mail")),
            **h.login_notice_settings(ctx),          # R1-009: the system-use notice above every sign-in form
        }
        if choices.get("mail"):
            security = choices.get("mail_security") or "starttls"
            smtp = {"host": choices["mail_host"], "port": str(int(choices.get("mail_port") or 587)),
                    "from": choices["mail_from"], "fromDisplayName": "Quorate",
                    "starttls": "true" if security == "starttls" else "false",
                    "ssl": "true" if security == "ssl" else "false", "auth": "false"}
            password = ctx.secrets.get(MAIL_SECRET)
            if choices.get("mail_user") and password:
                smtp.update(auth="true", user=choices["mail_user"], password=password)
            settings["smtpServer"] = smtp
        else:
            settings["smtpServer"] = {}
        return settings

    def admin(self, ctx) -> Keycloak:
        """Keycloak signed in as Quorate's permanent admin client, made the first time with the first-start client
        (KC_BOOTSTRAP_ADMIN_CLIENT_*), which is then removed."""
        transport = transport_for(ctx)
        boot_secret = ctx.secrets.get_or_create(BOOTSTRAP_SECRET, 32)
        if isinstance(transport, MemoryKeycloak):
            transport.add_service_client(BOOTSTRAP_CLIENT, boot_secret)      # what Keycloak does on its first start
        secret = ctx.secrets.get_or_create(ADMIN_SECRET, 32)
        kc = Keycloak(BASE, ADMIN_CLIENT, secret, transport=transport)
        ctx.say("Waiting for single sign-on to start (the first time takes a minute or two)")
        if not h.wait_until(kc.ready, 420, dry=ctx.dry_run):
            raise SetupError("Single sign-on (Keycloak) did not start; its log is in Dozzle (container keycloak).")
        try:
            kc.token()
            return kc
        except KeycloakError as exc:
            if exc.status not in (400, 401):
                raise
        boot = Keycloak(BASE, BOOTSTRAP_CLIENT, boot_secret, transport=transport)
        try:
            boot.ensure_master_admin_client(ADMIN_CLIENT, secret)
        except KeycloakError as exc:
            raise SetupError("Quorate could not get admin access to single sign-on: its first-start access is gone "
                             f"and its own does not work ({exc}).") from None
        kc.token(force=True)
        kc.delete_client(BOOTSTRAP_CLIENT, realm="master")
        ctx.say("Single sign-on: Quorate has its own admin access (the first-start one was removed)")
        return kc

    def apply(self, ctx, choices):
        dod = ctx.is_dod
        if choices.get("mail_password"):
            ctx.secrets.set(MAIL_SECRET, choices["mail_password"])
        ctx.systemctl("enable", "--now", "docker")
        fips = False
        if dod:
            fips = self.install_bcfips(ctx)
            if not fips:
                ctx.warn("Single sign-on runs WITHOUT FIPS mode for now: the Bouncy Castle FIPS files are not on "
                         "this server yet. Add them (offline image, or press Apply while online) - see Accounts.")
        h.write_ca_bundle(ctx)              # (makes the gateway's CA first when it is not there yet)
        self.trust_files(ctx, choices)
        if choices.get("gate") is not None:
            ctx.config["gate"] = list(choices["gate"])
            ctx.config["gate_known"] = sorted(known_routes(ctx))
        gate = gated_routes_from(ctx, ctx.config)
        callbacks = [f"https://{ctx.fqdn(r)}/oauth2/callback" for r in sorted(set(gate))] or \
            [f"https://{ctx.fqdn(ROUTE)}/oauth2/callback"]
        proxy = ctx.identity.oidc_client("oauth2-proxy", callbacks, name="Gateway sign-in", route=ROUTE,
                                         module="identity")
        env = {"OAUTH2_PROXY_CLIENT_SECRET": proxy.secret(),
               "OAUTH2_PROXY_GODEBUG": "fips140=on" if dod else "",
               "SSO_COOKIE_EXPIRE": "10h" if dod else "168h", "SSO_COOKIE_REFRESH": "5m" if dod else "1h"}
        self.write_valkey_conf(ctx)         # before install: a missing bind-mount source would become a folder
        target = ctx.stacks.install("identity", env=env)
        ctx.write_file(f"{target}/keycloak.env", "# Made by Quorate Setup (Accounts): Keycloak's FIPS settings.\n"
                       + ("KC_FEATURES=fips\nKC_FIPS_MODE=strict\n" if fips else ""), 0o600, backup=False)
        if ctx.stacks.up("identity") != 0:
            raise SetupError("Single sign-on did not start (docker compose failed); its log is in Dozzle.")
        kc = self.admin(ctx)
        made = kc.ensure_realm(self.realm_settings(ctx, choices))
        h.record_login_notice(ctx)
        ctx.say("Made the sign-in realm \"quorate\"" if made else "Single sign-on settings are up to date")
        kc.relax_user_profile()
        groups = kc.ensure_groups(registry.groups(dod))
        self.ensure_unix_groups(ctx)
        kc.ensure_groups_scope()
        kc.grant_realm_admin(groups["quorate-admins"])
        if dod and choices.get("cac"):
            kc.ensure_x509_flow(self.x509_config(choices))
            ctx.say("Smart cards: the sign-in page takes a CAC/PIV card first, the password as the alternative")
        else:
            kc.reset_browser_flow()
        me = self.ensure_admin_person(ctx, kc, groups, choices)
        self.apply_mfa(ctx, kc, groups, choices.get("mfa") or "off")
        ctx.config["issuer"] = issuer(ctx)
        ctx.config["admin_username"] = me
        self.write_summary(ctx, kc, fips=fips)
        ctx.say(f"Accounts: https://{ctx.fqdn(ROUTE)} (realm quorate, {len(groups)} groups"
                f"{', FIPS mode' if fips else ''}); the gateway asks for the sign-in in front of "
                f"{len(gate)} app{'s' if len(gate) != 1 else ''}")

    def write_valkey_conf(self, ctx) -> None:
        """The gateway sign-in's session store: in memory only, with its password in a file (the container's
        valkey group may read it), not on a command line where every local user would see it."""
        password = ctx.secrets.get_or_create("stacks.identity.sso_sessions_password", 24)
        ctx.mkdir(VALKEY_DIR, 0o750, owner=(0, VALKEY_GID))
        ctx.write_file(f"{VALKEY_DIR}/valkey.conf", "# Made by Quorate Setup (Accounts): the gateway sign-in's "
                       "sessions, in memory only.\nsave \"\"\nappendonly no\nmaxmemory 64mb\n"
                       f"maxmemory-policy allkeys-lru\nprotected-mode yes\nrequirepass {password}\n", 0o640,
                       backup=False, owner=(0, VALKEY_GID))

    def x509_config(self, choices) -> dict:
        upn = (choices.get("cac_map") or "upn") == "upn"
        return {"x509-cert-auth.mapping-source-selection":
                "Subject's Alternative Name otherName (UPN)" if upn else "Subject's Common Name",
                "x509-cert-auth.mapper-selection": "Custom Attribute Mapper",
                "x509-cert-auth.mapper-selection.user-attribute-name": "cac_upn" if upn else "cac_cn",
                "x509-cert-auth.crl-checking-enabled": "false", "x509-cert-auth.ocsp-checking-enabled": "false",
                "x509-cert-auth.crldp-checking-enabled": "false", "x509-cert-auth.timestamp-validation-enabled": "true",
                "x509-cert-auth.keyusage": "digitalSignature", "x509-cert-auth.extendedkeyusage": "",
                "x509-cert-auth.confirmation-page-disallowed": "false"}

    def ensure_admin_person(self, ctx, kc: Keycloak, groups: dict, choices) -> str | None:
        """The administrator who runs the setup is the first person (no password yet: "Your single sign-on
        password" shows a one-time one)."""
        user = ctx.user or ctx.store.data.get("user")
        try:
            username = h.check_username(user or "")
        except SetupError:
            ctx.warn(f"The administrator account {user!r} cannot be a sign-in name; add yourself on the People page.")
            return None
        found = kc.find_user(username)
        account = ctx.users.user(username) or {}
        email = choices.get("admin_email") or ""
        if found is None:
            name = self.os_full_name(ctx, username)
            uid = kc.create_user(person_rep(ctx, username, name, email, os_account="existing" if account else ""))
            ctx.say(f"Added you ({username}) as the first person, in Administrators")
        else:
            uid = found["id"]
            if email and found.get("email") != email.lower():
                kc.update_user(uid, {**found, "email": email.lower(), "emailVerified": True})
        mine = kc.user_groups(uid)
        for g in ("quorate-admins", "quorate-users"):
            if g not in mine:
                kc.join(uid, groups[g])
        return username

    def os_full_name(self, ctx, username: str) -> str:
        for line in (ctx.read_file("/etc/passwd") or "").splitlines():
            parts = line.split(":")
            if parts[0] == username and len(parts) > 4:
                return parts[4].split(",")[0] or username
        return username

    def apply_mfa(self, ctx, kc: Keycloak, groups: dict, mode: str) -> None:
        if mode == "off":
            return
        targets = kc.group_members(groups["quorate-admins"]) if mode == "admins" else kc.users(f"quorate_kind:person")
        for user in targets:
            if any(c.get("type") == "otp" for c in kc.credentials(user["id"])):
                continue
            actions = list(user.get("requiredActions") or [])
            if "CONFIGURE_TOTP" not in actions:
                full = kc.call("GET", f"/{REALM}/users/{user['id']}")
                kc.update_user(user["id"], {**full, "requiredActions": actions + ["CONFIGURE_TOTP"]})

    def write_summary(self, ctx, kc: Keycloak, fips: bool | None = None) -> None:
        write_summary(ctx, kc, fips)

    def disable(self, ctx):
        ctx.stacks.down("identity")
        ctx.say("Accounts off: apps use their own sign-in again (the people and their passwords are kept)")

    # ------------------------------------------------------------------------------------------ heal
    def health(self, ctx):
        kc = Keycloak(BASE, ADMIN_CLIENT, "", transport=transport_for(ctx), timeout=4)
        up = kc.ready()
        state = ctx.stacks.states().get("identity", {})
        proxy_ok = bool(state.get("running", 0) >= 4) if state.get("containers") else up
        summary = ctx.read_json(SUMMARY, {}) or {}
        detail = "" if up else "single sign-on (Keycloak) does not answer"
        if ctx.is_dod and not summary.get("fips"):
            detail = (detail + "; " if detail else "") + "not in FIPS mode (Bouncy Castle FIPS files missing)"
        return {"ok": up and proxy_ok, "detail": detail,
                "services": [{"name": "Single sign-on (Keycloak)", "ok": up},
                             {"name": "Gateway sign-in (oauth2-proxy)", "ok": proxy_ok}],
                "public": {"people": summary.get("people", 0), "url": account_url(ctx)}}

    def maintain(self, ctx):
        h.write_ca_bundle(ctx)
        if identity_ok(ctx):
            try:
                kc = connect(ctx)
                groups = kc.groups()
                if "quorate-admins" in groups:
                    self.apply_mfa(ctx, kc, groups, ctx.config.get("mfa") or "off")
                self.write_summary(ctx, kc)
            except Unreachable as exc:
                raise SetupError(str(exc)) from None

    def providers(self, ctx):
        return {"identity": KeycloakProvider(), "gateway-auth": GatewayAuth(ctx)}

    # ------------------------------------------------------------------------------------------ actions
    def actions(self):
        return h.quiet_actions({"list_people": self.list_people, "add_person": self.add_person,
                                "reset_person": self.reset_person, "set_groups": self.set_groups,
                                "remove_person": self.remove_person, "admin_password": self.admin_password})

    def _directory(self, ctx, payload: dict | None = None):
        """S8's directory (FreeIPA) when it is on and Quorate may change people there: people are added, reset,
        regrouped and removed in it (docs/decisions/directory.md). With a payload: only for someone who is in it
        (people made before the directory stay Keycloak's own)."""
        provider = ctx.provider("directory")
        if provider is None or not provider.writable(ctx):
            return None
        if payload is not None and not provider.has_person(ctx, str(payload.get("username") or "")):
            return None
        return provider

    def _groups_ok(self, ctx, groups) -> list[str]:
        allowed = registry.groups(ctx.is_dod)
        groups = list(dict.fromkeys(str(g) for g in (groups or [])))
        bad = [g for g in groups if g not in allowed]
        if bad:
            raise SetupError(f"Unknown group: {', '.join(bad)} (this server has {', '.join(allowed)}).")
        if "quorate-users" not in groups:
            groups.append("quorate-users")
        return groups

    def _person(self, ctx, kc: Keycloak, username: str) -> dict:
        found = kc.find_user(h.check_username(username) if username else "")
        if not found or "person" not in ((found.get("attributes") or {}).get("quorate_kind") or []):
            raise SetupError(f"There is nobody called {username!r}.")
        return found

    def _row(self, ctx, kc: Keycloak, user: dict, devices: dict) -> dict:
        attrs = user.get("attributes") or {}
        actions = user.get("requiredActions") or []
        state = "disabled" if not user.get("enabled", True) else (
            "invited" if "UPDATE_PASSWORD" in actions else "active")
        synthetic = (attrs.get("quorate_email") or [""])[0] == "made"
        return {"username": user["username"], "name": " ".join(p for p in (user.get("firstName"), user.get("lastName"))
                                                               if p) or user["username"],
                "email": "" if synthetic else (user.get("email") or ""),
                "groups": sorted(kc.user_groups(user["id"])), "devices": devices.get(user["username"], 0),
                "state": state, "os_account": bool((attrs.get("quorate_os") or [""])[0]),
                "second_step": "to set up" if "CONFIGURE_TOTP" in actions else "",
                "created_at": time.strftime("%Y-%m-%d", time.localtime((user.get("createdTimestamp") or 0) / 1000))}

    def _devices(self, ctx) -> dict:
        """{owner: devices} from S1's remote-access list (nothing when it is not there)."""
        if not h.has_action(ctx, "remote-access", "list_devices"):
            return {}
        try:
            rows = (h.call_action(ctx, "remote-access", "list_devices", {}).get("values") or {}).get("devices") or []
        except Exception:  # noqa: BLE001 - another area's action must not break this list
            return {}
        out: dict = {}
        for row in rows:
            owner = (row or {}).get("owner")
            if owner:
                out[owner] = out.get(owner, 0) + 1
        return out

    def list_people(self, ctx, payload):
        kc = connect(ctx)
        devices = self._devices(ctx)
        people = [self._row(ctx, kc, u, devices) for u in kc.users("quorate_kind:person")]
        directory = self._directory(ctx)
        if directory:                       # S8: the directory's people first, Keycloak's own marked "local"
            people = directory.merge_people(ctx, people)
        return {"values": {"people": people, "groups": registry.groups(ctx.is_dod),
                           "directory": bool(directory),
                           "group_labels": {g: GROUP_LABELS.get(g, g) for g in registry.groups(ctx.is_dod)},
                           "group_help": {g: GROUP_HELP.get(g, "") for g in registry.groups(ctx.is_dod)},
                           "mail": bool(ctx.module_config("identity").get("mail")),
                           "desktop_accounts": ctx.is_desktop, "sign_in": account_url(ctx)}}

    def _credentials_result(self, ctx, kc, user_id: str, username: str, name: str, *, invite: str,
                            email: str, os_account: bool, verb: str) -> dict:
        url = account_url(ctx)
        if invite == "email" and email:
            if not ctx.module_config("identity").get("mail"):
                raise SetupError("Invitations by email need a mail server: set one in Setup > Accounts, or give a "
                                 "one-time password instead.")
            kc.execute_actions_email(user_id, ["UPDATE_PASSWORD"], lifespan=3 * 86400)
            full = kc.call("GET", f"/{REALM}/users/{user_id}")
            if "UPDATE_PASSWORD" not in (full.get("requiredActions") or []):
                kc.update_user(user_id, {**full, "requiredActions": (full.get("requiredActions") or []) +
                                         ["UPDATE_PASSWORD"]})
            return {"ok": True, "message": f"{name} was {verb}: an invitation is on its way to {email} (the link "
                                           "works for 3 days).", "url": url, "url_label": "Sign-in page",
                    "qr": url, "qr_label": "Sign-in page"}
        password = h.one_time_password()
        kc.reset_password(user_id, password, temporary=True)
        if os_account:
            self.set_os_password(ctx, username, password)
        return {"ok": True,
                "message": f"{name} was {verb}. They sign in at {url} with their user name {username} and this "
                           "one-time password, then choose their own"
                           + (" (also for this computer)" if os_account else "") + ".",
                "secret": password, "secret_label": f"One-time password for {username}",
                "url": url, "url_label": "Sign-in page", "qr": url, "qr_label": f"Scan to sign in as {username}"}

    def add_person(self, ctx, payload):
        directory = self._directory(ctx)
        if directory:
            return directory.add_person(ctx, payload)
        kc = connect(ctx)
        username = h.check_username(payload.get("username", ""))
        name = h.clean_name(payload.get("name") or username)
        email = str(payload.get("email") or "").strip().lower()
        if email and ("@" not in email or " " in email):
            raise SetupError("Email: that is not an email address.")
        groups = self._groups_ok(ctx, payload.get("groups") or [])
        if kc.find_user(username):
            raise SetupError(f"There is already someone called {username}.")
        want_os = bool(payload.get("os_account")) and ctx.is_desktop
        existing = bool(ctx.users.user(username))
        if want_os and existing and not payload.get("use_existing"):
            raise SetupError(f"This computer already has an account called {username}: tick \"use the existing "
                             "account\" or pick another user name.")
        link = "existing" if existing else ("quorate" if want_os else "")
        want_os = want_os and not existing          # Quorate manages only the accounts it makes
        try:
            uid = kc.create_user(person_rep(ctx, username, name, email, os_account=link))
        except KeycloakError as exc:
            if exc.status == 409:
                raise SetupError("Someone already uses that user name or email.") from None
            raise
        have = kc.ensure_groups(registry.groups(ctx.is_dod))
        for g in groups:
            kc.join(uid, have[g])
        if (ctx.module_config("identity").get("mfa") == "everyone"
                or ("quorate-admins" in groups and ctx.module_config("identity").get("mfa") == "admins")):
            full = kc.call("GET", f"/{REALM}/users/{uid}")
            kc.update_user(uid, {**full, "requiredActions": (full.get("requiredActions") or []) + ["CONFIGURE_TOTP"]})
        if payload.get("cac_upn") and ctx.is_dod:
            full = kc.call("GET", f"/{REALM}/users/{uid}")
            attrs = {**(full.get("attributes") or {}), "cac_upn": [str(payload["cac_upn"]).strip()]}
            kc.update_user(uid, {**full, "attributes": attrs})
        if want_os:
            self.ensure_os_account(ctx, username, name, admin="quorate-admins" in groups)
        self.os_groups(ctx, username, groups)
        try:
            result = self._credentials_result(ctx, kc, uid, username, name, invite=payload.get("invite") or "password",
                                              email=email, os_account=want_os, verb="added")
        except SetupError:
            kc.delete_user(uid)
            raise
        self.write_summary(ctx, kc)
        self.audit(ctx, "add_person", username, groups=groups)
        result["values"] = {"person": self._row(ctx, kc, kc.find_user(username), {})}
        return result

    def reset_person(self, ctx, payload):
        directory = self._directory(ctx, payload)
        if directory:
            return directory.reset_person(ctx, payload)
        kc = connect(ctx)
        user = self._person(ctx, kc, payload.get("username", ""))
        full = {**user, "enabled": True}
        kc.update_user(user["id"], full)
        kc.unlock(user["id"])
        kc.logout(user["id"])
        os_account = bool(((user.get("attributes") or {}).get("quorate_os") or [""])[0] == "quorate")
        name = " ".join(p for p in (user.get("firstName"), user.get("lastName")) if p) or user["username"]
        email = user.get("email") if ((user.get("attributes") or {}).get("quorate_email") or [""])[0] != "made" else ""
        result = self._credentials_result(ctx, kc, user["id"], user["username"], name,
                                          invite=payload.get("invite") or "password", email=email or "",
                                          os_account=os_account, verb="given a new start")
        self.audit(ctx, "reset_person", user["username"])
        result["values"] = {"person": self._row(ctx, kc, kc.find_user(user["username"]), {})}
        return result

    def _last_admin(self, kc: Keycloak, user_id: str) -> bool:
        groups = kc.groups()
        members = [m for m in kc.group_members(groups.get("quorate-admins", "")) if m.get("enabled", True)]
        return len(members) <= 1 and any(m["id"] == user_id for m in members)

    def set_groups(self, ctx, payload):
        directory = self._directory(ctx, payload)
        if directory:
            return directory.set_groups(ctx, payload)
        kc = connect(ctx)
        user = self._person(ctx, kc, payload.get("username", ""))
        groups = self._groups_ok(ctx, payload.get("groups") or [])
        have = kc.user_groups(user["id"])
        if "quorate-admins" in have and "quorate-admins" not in groups and self._last_admin(kc, user["id"]):
            raise SetupError("This is the last administrator: make someone else an administrator first.")
        ids = kc.ensure_groups(registry.groups(ctx.is_dod))
        for g in groups:
            if g not in have:
                kc.join(user["id"], ids[g])
        for g, gid in have.items():
            if g not in groups and g in ids:
                kc.leave(user["id"], gid)
        if ((user.get("attributes") or {}).get("quorate_os") or [""])[0] == "quorate" and ctx.is_desktop:
            self.os_admin(ctx, user["username"], "quorate-admins" in groups)
        self.os_groups(ctx, user["username"], groups)
        self.write_summary(ctx, kc)
        self.audit(ctx, "set_groups", user["username"], groups=groups)
        labels = ", ".join(GROUP_LABELS.get(g, g) for g in groups)
        return {"ok": True, "message": f"{user['username']} is now in: {labels}.",
                "values": {"person": self._row(ctx, kc, kc.find_user(user["username"]), {})}}

    def remove_person(self, ctx, payload):
        directory = self._directory(ctx, payload)
        if directory:
            return directory.remove_person(ctx, payload)
        kc = connect(ctx)
        user = self._person(ctx, kc, payload.get("username", ""))
        if self._last_admin(kc, user["id"]):
            raise SetupError("This is the last administrator: make someone else an administrator first.")
        if user["username"] == (ctx.user or ""):
            raise SetupError("You cannot remove yourself while you are signed in to the Control Center.")
        kc.delete_user(user["id"])
        message = f"{user['username']} was removed: they cannot sign in to any app any more."
        if ((user.get("attributes") or {}).get("quorate_os") or [""])[0] == "quorate" and ctx.users.user(user["username"]):
            home = (ctx.users.user(user["username"]) or {}).get("home") or f"/home/{user['username']}"
            ctx.run(["usermod", "--lock", "--expiredate", "1", user["username"]], check=False)
            ctx.run(["userdel", user["username"]], check=False)
            message += f" Their computer account is gone too; their files stay in {home}."
        self.write_summary(ctx, kc)
        self.audit(ctx, "remove_person", user["username"])
        return {"ok": True, "message": message}

    def admin_password(self, ctx, payload):
        """A one-time password for the administrator's own sign-in (shown once; asking again makes a new one)."""
        kc = connect(ctx)
        username = ctx.module_config("identity").get("admin_username") or ctx.user
        user = kc.find_user(username or "")
        if not user:
            raise SetupError("You are not one of the people yet: press Apply in Setup (Accounts).")
        password = h.one_time_password()
        kc.reset_password(user["id"], password, temporary=True)
        kc.unlock(user["id"])
        self.audit(ctx, "admin_password", user["username"])
        return {"ok": True, "secret": password, "secret_label": f"One-time password for {user['username']}",
                "message": f"Sign in at {account_url(ctx)} as {user['username']} and choose your own password.",
                "url": account_url(ctx), "url_label": "Sign-in page"}

    # ------------------------------------------------------------------------------------------ computer accounts
    def ensure_os_account(self, ctx, username: str, name: str, admin: bool) -> None:
        """A computer account for the desktop (consumer: an ordinary local user; DOD: a local user that U3's SSSD
        domain "quorate-local" serves, so a smart card can be mapped to it with quorate-smartcard map)."""
        if ctx.users.user(username) is None:
            ctx.run(["useradd", "--create-home", "--comment", name, "--shell", "/bin/bash", username])
            ctx.say(f"Made the computer account {username}")
        self.os_admin(ctx, username, admin)

    @staticmethod
    def ensure_unix_groups(ctx) -> list[str]:
        """The groups of blueprint 3.8 as system groups too (S4's file services give each group folder to its Unix
        group; DOD desktops' accounts use them). Only missing ones are made; nothing is removed."""
        made = []
        for group in registry.groups(ctx.is_dod):
            if ctx.users.gid(group) is None:
                ctx.run(["groupadd", "-r", group], check=False)
                made.append(group)
        if made:
            ctx.detail("System groups made: " + ", ".join(made))
        return made

    def os_groups(self, ctx, username: str, groups: list[str]) -> None:
        """A person with a computer account (or a Unix account of the same name) is in the Unix groups that match
        their Quorate groups (the file services' group folders follow them)."""
        if ctx.users.user(username) is None:
            return
        for group in registry.groups(ctx.is_dod):
            member = username in ctx.users.members(group)
            if group in groups and not member:
                ctx.run(["gpasswd", "--add", username, group], check=False)
            elif group not in groups and member:
                ctx.run(["gpasswd", "--delete", username, group], check=False)

    def os_admin(self, ctx, username: str, admin: bool) -> None:
        if ctx.users.user(username) is None:
            return
        ctx.run(["gpasswd", "--add" if admin else "--delete", username, "wheel"], check=False)

    def set_os_password(self, ctx, username: str, password: str) -> None:
        h.set_system_password(ctx, username, password)
        if ctx.is_dod:
            ctx.run(["chage", "--lastday", "0", username])     # NIST SP 800-171 3.5.9: change it at first sign-in

    def audit(self, ctx, what: str, who: str, **extra) -> None:
        """One line per change in /var/log/quorate/accounts.log (no secrets), and the system journal."""
        line = json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "by": ctx.user or "", "action": what,
                           "person": who, **extra}, sort_keys=True)
        try:
            log = ctx.path("/var/log/quorate/accounts.log")
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a") as fh:
                fh.write(line + "\n")
            log.chmod(0o600)
        except OSError:
            pass
        ctx.run(["logger", "-t", "quorate-accounts", line], check=False, timeout=10)


def person_rep(ctx, username: str, name: str, email: str, os_account: str = "") -> dict:
    """A Keycloak user for a person. Without an email they get <user>@<domain> (apps such as the vault need one),
    marked as made up so the Control Center does not show it."""
    parts = name.rsplit(" ", 1) if " " in name else [name, ""]
    made = not email
    attrs = {"quorate_kind": ["person"], "quorate_email": ["made" if made else "given"]}
    if os_account:
        attrs["quorate_os"] = [os_account]
    return {"username": username, "enabled": True, "firstName": parts[0], "lastName": parts[1],
            "email": (email or f"{username}@{ctx.domain}").lower(), "emailVerified": True, "attributes": attrs,
            "requiredActions": ["UPDATE_PASSWORD"]}
