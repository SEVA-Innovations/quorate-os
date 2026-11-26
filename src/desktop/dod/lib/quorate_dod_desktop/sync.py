"""quorate-dod-desktop-sync: turn the admin's files into what the desktop surfaces read.

Inputs (admin-owned):   /etc/quorate/classification.json, /etc/quorate/notice.txt, /etc/quorate/routes.json,
                        /run/quorate/summary.json (A1, non-secret state), /etc/quorate/smartcard/state.json
Outputs (generated):    /run/quorate/marking.json                    the banner (quorate-marking)
                        /run/quorate/desktop-dod/sddm-theme.conf      the sign-in screen (theme.conf.user symlink)
                        /run/quorate/desktop-dod/urls.json            launchers and Dolphin places
                        /run/quorate/desktop-dod.json                 status for the Control Center (no secrets)
                        /etc/firefox/policies/policies.json           Firefox enterprise policies

Runs as root at boot (before the display manager) and whenever an input changes (systemd path unit).
"""
from __future__ import annotations

import glob
import re
import sys
from typing import Dict, List, Optional
from urllib.parse import urlsplit

from . import marking, notice
from .util import Context, dump_json, ini_quote

RUN_DIR = "/run/quorate/desktop-dod"
SDDM_CONF = RUN_DIR + "/sddm-theme.conf"
URLS = RUN_DIR + "/urls.json"
STATUS = "/run/quorate/desktop-dod.json"
FIREFOX_POLICIES = "/etc/firefox/policies/policies.json"
SUMMARY = "/run/quorate/summary.json"
ROUTES = "/etc/quorate/routes.json"
DEFAULT_DOMAIN = "quorate.internal"
OPENSC = "/usr/lib64/opensc-pkcs11.so"
EDITION_NAME = "Quorate DOD Desktop"

_HOST = re.compile(r"^(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")
_SCHEMES = {"https", "davs", "webdavs", "smb"}


def safe_url(u, schemes=_SCHEMES) -> Optional[str]:
    """Accept only well-formed URLs with a plain host name: they end up in JSON, XML and desktop files."""
    if not isinstance(u, str) or not u or len(u) > 512 or any(c in u for c in " \"'<>`\\\n\r\t"):
        return None
    try:
        p = urlsplit(u)
    except ValueError:
        return None
    host = p.hostname or ""
    if p.scheme not in schemes or not _HOST.match(host) or p.username or p.password:
        return None
    return u


def _route_host(routes, name: str) -> Optional[str]:
    """Find a route's host name in A1's routes.json, whatever its exact shape (list or {"routes": [...]})."""
    items = routes.get("routes", routes) if isinstance(routes, dict) else routes
    if isinstance(items, dict):
        items = [dict(v, route=k) if isinstance(v, dict) else {"route": k, "host": v} for k, v in items.items()]
    if not isinstance(items, list):
        return None
    for r in items:
        if not isinstance(r, dict):
            continue
        rid = str(r.get("route") or r.get("id") or r.get("name") or "")
        host = str(r.get("host") or r.get("fqdn") or r.get("server_name") or "")
        if rid == name or host.split(".")[0] == name:
            if host and _HOST.match(host):
                return host
    return None


def urls(ctx: Context) -> Dict[str, str]:
    summary = ctx.read_json(SUMMARY, {}) or {}
    if not isinstance(summary, dict):
        summary = {}
    domain = summary.get("domain") or (ctx.read("/etc/quorate/domain", "") or "").strip() or DEFAULT_DOMAIN
    if not _HOST.match(str(domain)):
        domain = DEFAULT_DOMAIN
    given = summary.get("urls") if isinstance(summary.get("urls"), dict) else {}
    routes = ctx.read_json(ROUTES, None)
    out = {
        "control_center": safe_url(given.get("control_center"), {"https"}) or "https://localhost:9090/quorate",
        "cipher": safe_url(given.get("cipher"), {"https"}) or
        "https://%s/" % (_route_host(routes, "cipher") or "cipher." + domain),
        "files": safe_url(given.get("files"), {"https"}) or
        "https://%s/" % (_route_host(routes, "files") or "files." + domain),
        "domain": domain,
    }
    # Dolphin place for the file service: WebDAV over TLS through the gateway unless the server says otherwise
    # (summary "urls": {"files_webdav": null} turns it off).
    if "files_webdav" in given:
        dav = safe_url(given.get("files_webdav"), {"davs", "webdavs"})
    else:
        dav = "webdavs://%s/" % (_route_host(routes, "files") or "files." + domain)
    if dav:
        out["files_webdav"] = "webdavs://" + dav[len("davs://"):] if dav.startswith("davs://") else dav
    smb = safe_url(given.get("files_smb"), {"smb"})
    if smb:
        out["files_smb"] = smb
    return out


def firefox_policies(u: Dict[str, str]) -> Dict:
    """Firefox enterprise policies (https://mozilla.github.io/policy-templates/) for a CUI workstation."""
    return {"policies": {
        "DisableTelemetry": True,
        "DisableFirefoxStudies": True,
        "DisableFeedbackCommands": True,
        "DisablePocket": True,
        "DisableFirefoxAccounts": True,
        "DisableAppUpdate": True,
        "DontCheckDefaultBrowser": True,
        "OverrideFirstRunPage": "",
        "OverridePostUpdatePage": "",
        "NetworkPrediction": False,
        "CaptivePortal": False,
        "SearchSuggestEnabled": False,
        "DNSOverHTTPS": {"Enabled": False, "Locked": True},
        "FirefoxHome": {"SponsoredTopSites": False, "SponsoredPocket": False, "Pocket": False, "Snippets": False,
                        "Locked": True},
        "FirefoxSuggest": {"WebSuggestions": False, "SponsoredSuggestions": False, "ImproveSuggest": False,
                           "Locked": True},
        "UserMessaging": {"ExtensionRecommendations": False, "FeatureRecommendations": False,
                          "UrlbarInterventions": False, "SkipOnboarding": True, "MoreFromMozilla": False,
                          "Locked": True},
        "PasswordManagerEnabled": False,
        "OfferToSaveLogins": False,
        "SSLVersionMin": "tls1.2",
        "ExtensionSettings": {"*": {"installation_mode": "blocked",
                                    "blocked_install_message": "Add-ons are managed by your administrator."}},
        "SecurityDevices": {"Add": {"Smart card (OpenSC)": OPENSC}},
        "Preferences": {"security.default_personal_cert": {"Value": "Ask Every Time", "Status": "locked"}},
        "Homepage": {"URL": u["control_center"], "StartPage": "homepage"},
        "DisplayBookmarksToolbar": "always",
        "ManagedBookmarks": [
            {"toplevel_name": "Quorate"},
            {"name": "Control Center", "url": u["control_center"]},
            {"name": "CIPHER", "url": u["cipher"]},
            {"name": "Files", "url": u["files"]},
        ],
    }}


def sddm_theme_conf(m: Dict, n: Dict, smartcard_mode: str) -> str:
    """theme.conf.user for the Quorate Field SDDM theme (QSettings INI, read by SDDM's ThemeConfig)."""
    items = [
        ("edition", EDITION_NAME),
        ("level", m["level"]),
        ("markingText", m["text"]),
        ("markingBg", m["bg"]),
        ("markingFg", m["fg"]),
        ("markingBottom", "true" if m["bottom"] else "false"),
        ("noticeKind", n["kind"]),
        ("noticeHeading", n["heading"]),
        ("noticeTitle", n["title"]),
        ("noticeText", n["text"].rstrip("\n")),
        ("smartcard", smartcard_mode),
    ]
    lines = ["# Generated by quorate-dod-desktop-sync from /etc/quorate. Do not edit.", "[General]"]
    for k, v in items:
        lines.append("%s=%s" % (k, ini_quote(v) if k in ("noticeText", "noticeHeading", "noticeTitle",
                                                            "markingText", "edition") else v))
    return "\n".join(lines) + "\n"


def autologin_users(ctx: Context) -> List[str]:
    """SDDM automatic login must stay off (NIST 800-171 3.5.1/3.5.2 identification before access)."""
    users: List[str] = []
    paths = sorted(glob.glob(ctx.path("/usr/lib/sddm/sddm.conf.d/*.conf"))) + \
        sorted(glob.glob(ctx.path("/etc/sddm.conf.d/*.conf"))) + [ctx.path("/etc/sddm.conf")]
    last = ""
    for p in paths:
        try:
            text = open(p, encoding="utf-8").read()
        except OSError:
            continue
        section = ""
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("[") and line.endswith("]"):
                section = line[1:-1]
            elif section == "Autologin" and line.startswith("User=") and not line.startswith("#"):
                last = line[5:].strip()
    if last:
        users.append(last)
    return users


def run(ctx: Context) -> Dict:
    m = marking.load(ctx)
    n, nproblems = notice.active(ctx)
    from . import smartcard
    sc = smartcard.load_state(ctx)
    sc_mode = sc["mode"] if sc["enabled"] else "off"
    u = urls(ctx)
    changed = []
    if ctx.write(marking.RUNTIME_PATH, dump_json({k: v for k, v in m.items()}), mode=0o644):
        changed.append(marking.RUNTIME_PATH)
    if ctx.write(SDDM_CONF, sddm_theme_conf(m, n, sc_mode), mode=0o644):
        changed.append(SDDM_CONF)
    if ctx.write(URLS, dump_json(u), mode=0o644):
        changed.append(URLS)
    if ctx.write(FIREFOX_POLICIES, dump_json(firefox_policies(u)), mode=0o644):
        changed.append(FIREFOX_POLICIES)
    problems = list(m["problems"]) + nproblems
    auto = autologin_users(ctx)
    if auto:
        problems.append("Automatic sign-in is set for %s in SDDM; remove [Autologin] User= (NIST 800-171 3.5.1)."
                        % ", ".join(auto))
    status = {"version": 1, "marking": {k: m[k] for k in ("level", "text", "bg", "fg", "bottom")},
              "notice": {k: n[k] for k in ("kind", "title", "source")}, "smartcard": sc_mode,
              "autologin": bool(auto), "urls": u, "problems": problems, "note": marking.NOT_ACCREDITED}
    if ctx.write(STATUS, dump_json(status), mode=0o644):
        changed.append(STATUS)
    return {"changed": changed, "problems": problems}


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="quorate-dod-desktop-sync",
                                description="Refresh the classification banner, sign-in notice, Firefox policies "
                                            "and desktop links from /etc/quorate.")
    p.add_argument("--root", default="/", help=argparse.SUPPRESS)
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    ctx = Context(root=a.root, dry_run=a.dry_run)
    res = run(ctx)
    for c in res["changed"]:
        print("updated " + c)
    for pr in res["problems"]:
        print("note: " + pr, file=sys.stderr)
    return 0
