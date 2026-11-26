"""quorate-smartcard: smart card (CAC/PIV) sign-in for local accounts on EL 9 and EL 10.

Design (see docs/decisions/desktop-dod.md):

* SSSD does the certificate work (p11_child + OpenSC through p11-kit, certificate chain against
  /etc/sssd/pki/sssd_auth_ca_db.pem, optional CRL). pam_pkcs11 is not used: it is gone from EL 10 and EPEL.
* Local accounts come from an SSSD *proxy* domain over /etc/passwd ("quorate-local"): the files provider is
  deprecated in EL 9 (SSSD 2.9) and removed in EL 10 (SSSD 2.10+). The domain uses `enabled = true` so it never
  touches `[sssd] domains`, which the identity module (S2) may own when it connects a directory.
* A card is mapped to an account with a `[certmap/quorate-local/<user>]` rule matching the certificate's subject
  and issuer; for the proxy provider the rule name is the account (sssd.conf(5), maprule).
* PAM: authselect profile `sssd` with `with-smartcard` (and `with-smartcard-required` on request).
  SDDM normally uses password-auth, which has no smart card step; we point its auth stack at system-auth
  (card or password) or smartcard-auth (card only). The lock screen already runs `kde-smartcard`.
* Nothing is preset: no CA, no mapping, smart card sign-in off until an administrator runs `enable`.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
import tempfile
import zipfile
from typing import Dict, List, Optional, Tuple

from .util import Context, HelperError, dump_json

DOMAIN = "quorate-local"
SSSD_CONF = "/etc/sssd/sssd.conf"
SNIPPET = "/etc/sssd/conf.d/50-quorate-smartcard.conf"
CERTMAP_SNIPPET = "/etc/sssd/conf.d/51-quorate-certmap.conf"
CA_DB = "/etc/sssd/pki/sssd_auth_ca_db.pem"
CRL_FILE = "/etc/sssd/pki/quorate-crl.pem"
SYSTEM_ANCHOR = "/etc/pki/ca-trust/source/anchors/quorate-smartcard-cas.pem"
STATE_DIR = "/etc/quorate/smartcard"
STATE = STATE_DIR + "/state.json"
MAPPINGS = STATE_DIR + "/mappings.json"
PAM_SDDM = "/etc/pam.d/sddm"
PAM_MARK = "# quorate-smartcard:"
# PAM services that may use a card (added to SSSD's default list: login, su, sudo, gdm-*, plasmalogin, ...).
PAM_SERVICES = ("sddm", "kde", "kde-smartcard", "kscreensaver")
SSSD_FEATURES = {"with-faillock", "with-mkhomedir", "with-pwhistory", "with-sudo", "with-pamaccess", "with-fingerprint",
                 "with-silent-lastlog", "with-ecryptfs", "with-gssapi", "with-subid", "with-tlog", "without-nullok",
                 "with-smartcard", "with-smartcard-required", "with-smartcard-lock-on-removal", "with-pam-u2f",
                 "with-pam-u2f-2fa", "without-pam-u2f-nouserok", "with-altfiles", "with-group-merging",
                 "with-libvirt", "with-files-access-provider", "with-pam-gnome-keyring", "with-systemd-homed"}
OCSP = {"off": "no_ocsp", "soft": "soft_ocsp", "on": ""}
REQUIRED_PACKAGES = {
    "opensc (card driver)": ("/usr/lib64/opensc-pkcs11.so", "/usr/lib/opensc-pkcs11.so",
                             "/usr/lib64/pkcs11/opensc-pkcs11.so", "/usr/lib/aarch64-linux-gnu/opensc-pkcs11.so"),
    "pcsc-lite (card reader service)": ("/usr/sbin/pcscd",),
    "sssd (certificate sign-in)": ("/usr/libexec/sssd/p11_child",),
    "sssd-proxy (local accounts in SSSD)": ("/usr/lib64/sssd/libsss_proxy.so", "/usr/lib/sssd/libsss_proxy.so"),
    "authselect": ("/usr/bin/authselect",),
}

_REGEX_SPECIAL = set("^.[$()|*+?{\\")


# --- small helpers ------------------------------------------------------------------------------------------

def regex_escape(s: str) -> str:
    """Escape for POSIX ERE as sss-certmap(5) asks: the characters ^.[$()|*+?{\\ get a backslash."""
    return "".join("\\" + c if c in _REGEX_SPECIAL else c for c in s)


def matchrule(subject: str, issuer: Optional[str]) -> str:
    rule = "<SUBJECT>^%s$" % regex_escape(subject)
    if issuer:
        rule = "&&" + rule + "<ISSUER>^%s$" % regex_escape(issuer)
    return rule


def valid_username(name: str) -> bool:
    return bool(re.match(r"^[a-z_][a-z0-9_.-]{0,31}\$?$", name or ""))


def local_users(ctx: Context) -> Dict[str, Dict]:
    users = {}
    for line in (ctx.read("/etc/passwd", "") or "").splitlines():
        parts = line.split(":")
        if len(parts) >= 7 and parts[0]:
            try:
                uid = int(parts[2])
            except ValueError:
                continue
            users[parts[0]] = {"uid": uid, "home": parts[5], "shell": parts[6]}
    return users


def group_members(ctx: Context, group: str) -> List[str]:
    for line in (ctx.read("/etc/group", "") or "").splitlines():
        parts = line.split(":")
        if len(parts) >= 4 and parts[0] == group:
            return [m for m in parts[3].split(",") if m]
    return []


def split_pem(text: str) -> List[str]:
    return re.findall(r"-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\s]+?-----END CERTIFICATE-----", text or "")


def pem_fingerprint(pem: str) -> str:
    body = re.sub(r"-----(BEGIN|END) CERTIFICATE-----|\s", "", pem)
    der = base64.b64decode(body)
    return hashlib.sha256(der).hexdigest()


def norm_fingerprint(fp: str) -> str:
    return re.sub(r"[^0-9a-f]", "", (fp or "").lower())


def _ini(sections: List[Tuple[str, List[Tuple[str, str]]]], header: str) -> str:
    out = [header.rstrip(), ""]
    for name, items in sections:
        out.append("[%s]" % name)
        for k, v in items:
            out.append("%s = %s" % (k, v))
        out.append("")
    return "\n".join(out)


# --- reading certificates with the system OpenSSL -----------------------------------------------------------

def cert_info(ctx: Context, pem: str) -> Dict:
    """subject/issuer in RFC 4514 order (as SSSD matches them), validity, SHA-256 fingerprint, CA flag, EKU."""
    r = ctx.run(["openssl", "x509", "-noout", "-subject", "-issuer", "-nameopt", "RFC2253", "-enddate",
                 "-startdate", "-ext", "basicConstraints,extendedKeyUsage"], input=pem, changes=False)
    if not r.ok:
        raise HelperError("This is not a readable certificate (%s)." % (r.stderr.strip() or "openssl failed"))
    info = {"subject": "", "issuer": "", "not_after": "", "not_before": "", "ca": False, "eku": "",
            "sha256": pem_fingerprint(pem)}
    lines = r.stdout.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("subject="):
            info["subject"] = line[len("subject="):].strip()
        elif line.startswith("issuer="):
            info["issuer"] = line[len("issuer="):].strip()
        elif line.startswith("notAfter="):
            info["not_after"] = line[len("notAfter="):].strip()
        elif line.startswith("notBefore="):
            info["not_before"] = line[len("notBefore="):].strip()
        elif "CA:TRUE" in line:
            info["ca"] = True
        elif "Extended Key Usage" in line and i + 1 < len(lines):
            info["eku"] = lines[i + 1].strip()
    return info


def to_pem(ctx: Context, data: bytes) -> str:
    """Accept PEM or DER certificate bytes, return PEM text."""
    try:
        text = data.decode("ascii")
        if "-----BEGIN CERTIFICATE-----" in text:
            pems = split_pem(text)
            if pems:
                return pems[0] + "\n"
    except UnicodeDecodeError:
        pass
    b64 = base64.encodebytes(data).decode("ascii").replace("\n", "")
    lines = [b64[i:i + 64] for i in range(0, len(b64), 64)]
    return "-----BEGIN CERTIFICATE-----\n" + "\n".join(lines) + "\n-----END CERTIFICATE-----\n"


def card_certificates(ctx: Context) -> List[Dict]:
    """Certificates on the inserted card(s), read with p11tool (gnutls-utils) through p11-kit/OpenSC.

    p11tool lists certificates per token: list the token URLs first, skip p11-kit's trust stores."""
    r = ctx.run(["p11tool", "--list-token-urls"], changes=False)
    tokens = [u.strip() for u in r.stdout.splitlines()
              if u.strip().startswith("pkcs11:") and "model=p11-kit-trust" not in u]
    if not r.ok or not tokens:
        raise HelperError("No smart card could be read. Check that the reader is plugged in, the card is inserted "
                          "and pcscd is running%s." % ((" (%s)" % r.stderr.strip()) if r.stderr.strip() else ""))
    certs, cur = [], None
    for token in tokens:
        r = ctx.run(["p11tool", "--list-all-certs", token], changes=False)
        for raw in r.stdout.splitlines():
            line = raw.strip()
            if line.startswith("Object"):
                cur = {"token": token}
                certs.append(cur)
            elif cur is not None and ":" in line:
                k, v = line.split(":", 1)
                cur[k.strip().lower()] = v.strip()
    return [c for c in certs if c.get("url", "").startswith("pkcs11:")]


def pick_auth_cert(certs: List[Dict], label: Optional[str] = None) -> Dict:
    if not certs:
        raise HelperError("The card has no certificates.")
    if label:
        for c in certs:
            if label.lower() in c.get("label", "").lower():
                return c
        raise HelperError("No certificate labelled %r on the card." % label)
    for c in certs:   # PIV Authentication (slot 9A) is the sign-in certificate on CAC and PIV cards
        if "piv authentication" in c.get("label", "").lower():
            return c
    return certs[0]


def export_card_cert(ctx: Context, url: str) -> str:
    r = ctx.run(["p11tool", "--export", url], changes=False)
    if not r.ok or "BEGIN CERTIFICATE" not in r.stdout:
        raise HelperError("The certificate could not be read from the card.")
    return split_pem(r.stdout)[0] + "\n"


# --- state ----------------------------------------------------------------------------------------------

def load_state(ctx: Context) -> Dict:
    s = ctx.read_json(STATE, {}) or {}
    return {"enabled": bool(s.get("enabled", False)), "mode": s.get("mode", "optional"),
            "ocsp": s.get("ocsp", "off"), "crl": bool(s.get("crl", False))}


def load_mappings(ctx: Context) -> List[Dict]:
    m = ctx.read_json(MAPPINGS, {}) or {}
    items = m.get("mappings", []) if isinstance(m, dict) else []
    return [i for i in items if isinstance(i, dict) and valid_username(i.get("user", ""))]


def save_mappings(ctx: Context, items: List[Dict]) -> None:
    ctx.write(MAPPINGS, dump_json({"version": 1, "mappings": items}), mode=0o600)


def sssd_gid(ctx: Context) -> Optional[int]:
    for line in (ctx.read("/etc/group", "") or "").splitlines():
        parts = line.split(":")
        if len(parts) >= 3 and parts[0] == "sssd":
            try:
                return int(parts[2])
            except ValueError:
                return None
    return None


def _sssd_mode(ctx: Context, path: str, content: str) -> bool:
    """SSSD reads its files as root (EL 9) or as group sssd (EL 10: root:sssd 0640); never world-readable."""
    gid = sssd_gid(ctx)
    changed = ctx.write(path, content, mode=0o640 if gid is not None else 0o600)
    if changed and gid is not None and not ctx.dry_run and ctx.root in ("", "/"):
        try:
            os.chown(path, 0, gid)
        except OSError:
            pass
    return changed


# --- rendering SSSD configuration -----------------------------------------------------------------------

def render_snippet(state: Dict) -> str:
    verification = [OCSP.get(state.get("ocsp", "off"), "no_ocsp")]
    if state.get("crl"):
        verification += ["crl_file=%s" % CRL_FILE, "soft_crl"]
    verification = [v for v in verification if v]
    pam = [("pam_cert_auth", "True"),
           ("pam_p11_allowed_services", ", ".join("+" + s for s in PAM_SERVICES)),
           ("p11_child_timeout", "30"),
           ("p11_wait_for_card_timeout", "30")]
    if verification:
        pam.append(("pam_cert_verification", ", ".join(verification)))
    sections = [
        ("pam", pam),
        ("domain/%s" % DOMAIN, [("enabled", "true"), ("id_provider", "proxy"), ("proxy_lib_name", "files"),
                                ("auth_provider", "none"), ("local_auth_policy", "only")]),
    ]
    return _ini(sections, "# Written by quorate-smartcard: smart card sign-in for local accounts.\n"
                          "# Local accounts come from /etc/passwd through an SSSD proxy domain; passwords are still\n"
                          "# checked by pam_unix. Change it with quorate-smartcard, not by hand.")


def render_certmap(items: List[Dict]) -> str:
    sections = []
    for m in sorted(items, key=lambda x: (x["user"], x.get("sha256", ""))):
        sections.append(("certmap/%s/%s" % (DOMAIN, m["user"]),
                         [("matchrule", matchrule(m["subject"], None if m.get("subject_only") else m["issuer"]))]))
    header = ("# Written by quorate-smartcard from /etc/quorate/smartcard/mappings.json.\n"
              "# For SSSD's proxy provider the rule name is the local account the certificate signs in as.\n"
              "# One account can have one rule; map again to replace it.")
    if not sections:
        return header + "\n# (no cards are mapped yet)\n"
    return _ini(sections, header)


# --- PAM for SDDM ---------------------------------------------------------------------------------------

def pam_sddm_update(text: str, mode: Optional[str]) -> str:
    """mode None restores password-auth; 'optional' uses system-auth (card or password); 'required' smartcard-auth."""
    lines = [l for l in text.split("\n") if not l.startswith(PAM_MARK)]
    target = {"optional": "system-auth", "required": "smartcard-auth"}.get(mode or "", "password-auth")
    out, done = [], False
    for line in lines:
        m = re.match(r"^(\s*auth\s+substack\s+)(password-auth|system-auth|smartcard-auth)(\s*)$", line)
        if m and not done:
            if mode:
                out.append("%s %s instead of password-auth (smart card sign-in)" % (PAM_MARK, target))
            out.append(m.group(1) + target + m.group(3))
            done = True
        else:
            out.append(line)
    if not done:
        raise HelperError("%s has no 'auth substack password-auth' line; edit it by hand to use %s."
                          % (PAM_SDDM, target))
    return "\n".join(out)


# --- authselect -----------------------------------------------------------------------------------------

def authselect_current(ctx: Context) -> Tuple[Optional[str], List[str]]:
    r = ctx.run(["authselect", "current", "--raw"], changes=False)
    if not r.ok or not r.stdout.strip():
        return None, []
    parts = r.stdout.split()
    return parts[0], parts[1:]


def authselect_apply(ctx: Context, required: bool) -> None:
    profile, features = authselect_current(ctx)
    want = {"with-smartcard"} | ({"with-smartcard-required"} if required else set())
    if profile == "sssd":
        for f in sorted(want - set(features)):
            ctx.run(["authselect", "enable-feature", f])
        if not required and "with-smartcard-required" in features:
            ctx.run(["authselect", "disable-feature", "with-smartcard-required"])
        return
    keep = [f for f in features if f in SSSD_FEATURES and not f.startswith("with-smartcard")]
    ctx.run(["authselect", "select", "sssd"] + keep + sorted(want) +
            ["--backup=quorate-smartcard-%d" % int(ctx.now()), "--force"])


def authselect_remove(ctx: Context) -> None:
    profile, features = authselect_current(ctx)
    if profile != "sssd":
        return
    for f in ("with-smartcard-required", "with-smartcard-lock-on-removal", "with-smartcard"):
        if f in features:
            ctx.run(["authselect", "disable-feature", f])


# --- commands -------------------------------------------------------------------------------------------

def missing_packages(ctx: Context) -> List[str]:
    return [name for name, paths in REQUIRED_PACKAGES.items() if not any(ctx.exists(p) for p in paths)]


def ensure_sssd_conf(ctx: Context) -> None:
    text = ctx.read(SSSD_CONF)
    if text is None or not text.strip():
        _sssd_mode(ctx, SSSD_CONF, "# Written by quorate-smartcard. The identity module may replace this file;\n"
                                   "# smart card settings live in conf.d/50-quorate-smartcard.conf.\n"
                                   "[sssd]\nservices = nss, pam\n")


def restart_sssd(ctx: Context) -> None:
    ctx.run(["systemctl", "enable", "sssd.service"])
    ctx.run(["systemctl", "restart", "sssd.service"])
    ctx.run(["sss_cache", "-E"])


def cmd_enable(ctx: Context, required: bool = False, ocsp: str = "off", crl: Optional[str] = None,
               force: bool = False) -> Dict:
    missing = missing_packages(ctx)
    if missing and not ctx.dry_run:
        raise HelperError("Install these first: %s." % ", ".join(missing))
    if ocsp not in OCSP:
        raise HelperError("--ocsp must be off, soft or on.")
    mappings = load_mappings(ctx)
    if required and not force:
        admins = set(group_members(ctx, "wheel"))
        if not any(m["user"] in admins for m in mappings):
            raise HelperError("Smart card only sign-in would lock out every administrator: no member of 'wheel' has "
                              "a mapped card. Map an administrator's card and test it first (or add --force).")
    state = load_state(ctx)
    state.update({"enabled": True, "mode": "required" if required else "optional", "ocsp": ocsp})
    if crl:
        import_crl(ctx, [crl])
        state["crl"] = True
    elif ctx.exists(CRL_FILE):
        state["crl"] = True
    ensure_sssd_conf(ctx)
    _sssd_mode(ctx, SNIPPET, render_snippet(state))
    _sssd_mode(ctx, CERTMAP_SNIPPET, render_certmap(mappings))
    authselect_apply(ctx, required)
    pam = ctx.read(PAM_SDDM)
    if pam is not None:
        ctx.write(PAM_SDDM, pam_sddm_update(pam, state["mode"]), mode=0o644, backup=True)
    ctx.run(["systemctl", "enable", "--now", "pcscd.socket"])
    restart_sssd(ctx)
    ctx.write(STATE, dump_json(state), mode=0o644)
    notes = []
    if not ctx.exists(CA_DB):
        notes.append("No certificate authority is trusted yet: run 'quorate-smartcard import-ca' so cards can be "
                     "checked. Until then, passwords keep working and cards are refused.")
    if not mappings:
        notes.append("No card is mapped to an account yet: run 'quorate-smartcard map USER --from-card'.")
    if required:
        notes.append("Passwords no longer work at the sign-in and lock screens or for SSH passwords. In an "
                     "emergency, boot into emergency mode and use the root password.")
    if missing:
        notes.append("Missing packages: %s." % ", ".join(missing))
    return {"enabled": True, "mode": state["mode"], "notes": notes}


def cmd_disable(ctx: Context) -> Dict:
    ctx.remove(SNIPPET)
    ctx.remove(CERTMAP_SNIPPET)
    authselect_remove(ctx)
    pam = ctx.read(PAM_SDDM)
    if pam is not None and PAM_MARK in pam:
        ctx.write(PAM_SDDM, pam_sddm_update(pam, None), mode=0o644)
    restart_sssd(ctx)
    state = load_state(ctx)
    state["enabled"] = False
    ctx.write(STATE, dump_json(state), mode=0o644)
    return {"enabled": False, "notes": ["Card mappings and trusted CAs are kept; 'enable' turns sign-in back on."]}


def cmd_map(ctx: Context, user: str, cert_file: Optional[str] = None, from_card: bool = False,
            label: Optional[str] = None, subject_only: bool = False) -> Dict:
    if not valid_username(user) or user not in local_users(ctx):
        raise HelperError("There is no local account named %r." % user)
    if bool(cert_file) == bool(from_card):
        raise HelperError("Give either --cert FILE or --from-card.")
    if cert_file:
        try:
            with open(cert_file, "rb") as f:
                pem = to_pem(ctx, f.read())
        except OSError as e:
            raise HelperError("Cannot read %s: %s" % (cert_file, e.strerror))
    else:
        c = pick_auth_cert(card_certificates(ctx), label)
        pem = export_card_cert(ctx, c["url"])
    info = cert_info(ctx, pem)
    if info["ca"]:
        raise HelperError("That is a CA certificate, not a person's sign-in certificate.")
    if not info["subject"] or not info["issuer"]:
        raise HelperError("The certificate has no subject or issuer name.")
    chain = verify_chain(ctx, pem)
    items = [m for m in load_mappings(ctx) if m["user"] != user]
    entry = {"user": user, "subject": info["subject"], "issuer": info["issuer"], "sha256": info["sha256"],
             "not_after": info["not_after"], "subject_only": bool(subject_only), "added": int(ctx.now())}
    items.append(entry)
    save_mappings(ctx, items)
    if load_state(ctx)["enabled"]:
        _sssd_mode(ctx, CERTMAP_SNIPPET, render_certmap(items))
        restart_sssd(ctx)
    return {"user": user, "subject": info["subject"], "issuer": info["issuer"], "not_after": info["not_after"],
            "chain": chain, "rule": matchrule(info["subject"], None if subject_only else info["issuer"])}


def cmd_unmap(ctx: Context, user: str) -> Dict:
    items = load_mappings(ctx)
    left = [m for m in items if m["user"] != user]
    if len(left) == len(items):
        raise HelperError("No card is mapped to %r." % user)
    save_mappings(ctx, left)
    if load_state(ctx)["enabled"]:
        _sssd_mode(ctx, CERTMAP_SNIPPET, render_certmap(left))
        restart_sssd(ctx)
    return {"user": user, "removed": True}


def verify_chain(ctx: Context, pem: str) -> Dict:
    """Check the certificate against the trusted CAs (and the CRL if one is imported), as SSSD will."""
    if not ctx.exists(CA_DB):
        return {"ok": False, "detail": "no trusted CAs imported yet"}
    with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as f:
        f.write(pem)
        tmp = f.name
    try:
        argv = ["openssl", "verify", "-CAfile", ctx.path(CA_DB), "-purpose", "sslclient"]
        if ctx.exists(CRL_FILE):
            argv += ["-crl_check", "-CRLfile", ctx.path(CRL_FILE)]
        r = ctx.run(argv + [tmp], changes=False)
    finally:
        os.unlink(tmp)
    return {"ok": r.ok, "detail": (r.stdout + r.stderr).strip().splitlines()[-1] if (r.stdout + r.stderr).strip() else ""}


def mapped_user(items: List[Dict], info: Dict) -> Optional[str]:
    for m in items:
        if m["subject"] == info["subject"] and (m.get("subject_only") or m["issuer"] == info["issuer"]):
            return m["user"]
    return None


def cmd_test(ctx: Context, cert_file: Optional[str] = None) -> Dict:
    """Check reader, card, certificates, trust and mapping. Never asks for or tries the PIN."""
    report = {"checks": []}

    def check(name, ok, detail=""):
        report["checks"].append({"check": name, "ok": bool(ok), "detail": detail})

    st = load_state(ctx)
    check("smart card sign-in enabled", st["enabled"], st["mode"] if st["enabled"] else "run: quorate-smartcard enable")
    missing = missing_packages(ctx)
    check("packages installed", not missing, ", ".join(missing))
    check("trusted CAs imported", ctx.exists(CA_DB), CA_DB)
    pems = []
    if cert_file:
        with open(cert_file, "rb") as f:
            pems.append(("file", to_pem(ctx, f.read())))
    else:
        r = ctx.run(["systemctl", "is-active", "pcscd.socket"], changes=False)
        check("card reader service (pcscd)", r.ok, r.stdout.strip())
        r = ctx.run(["opensc-tool", "--list-readers"], changes=False)
        readers = [l for l in r.stdout.splitlines() if re.match(r"^\s*\d+\s", l)]
        check("card reader connected", r.ok and bool(readers), "; ".join(l.strip() for l in readers) or r.stderr.strip())
        try:
            certs = card_certificates(ctx)
            check("card readable", bool(certs), "%d certificate(s)" % len(certs))
            for c in certs:
                pems.append((c.get("label", "certificate"), export_card_cert(ctx, c["url"])))
        except HelperError as e:
            check("card readable", False, str(e))
    items = load_mappings(ctx)
    report["certificates"] = []
    for label, pem in pems:
        info = cert_info(ctx, pem)
        chain = verify_chain(ctx, pem)
        user = mapped_user(items, info)
        report["certificates"].append({"label": label, "subject": info["subject"], "issuer": info["issuer"],
                                       "not_after": info["not_after"], "trusted": chain["ok"],
                                       "trust_detail": chain["detail"], "account": user})
    if pems:
        check("a certificate is trusted and mapped",
              any(c["trusted"] and c["account"] for c in report["certificates"]),
              ", ".join("%s -> %s" % (c["label"], c["account"] or "not mapped") for c in report["certificates"]))
    report["ok"] = all(c["ok"] for c in report["checks"])
    return report


def cmd_status(ctx: Context) -> Dict:
    st = load_state(ctx)
    profile, features = authselect_current(ctx)
    pam = ctx.read(PAM_SDDM) or ""
    sddm_stack = "unknown"
    m = re.search(r"^\s*auth\s+substack\s+(\S+)", pam, re.M)
    if m:
        sddm_stack = m.group(1)
    cas = split_pem(ctx.read(CA_DB, "") or "")
    return {"enabled": st["enabled"], "mode": st["mode"], "ocsp": st["ocsp"], "crl": ctx.exists(CRL_FILE),
            "trusted_cas": len(cas), "mappings": [{"user": x["user"], "subject": x["subject"],
                                                    "not_after": x.get("not_after", "")} for x in load_mappings(ctx)],
            "authselect": {"profile": profile, "features": features}, "sddm_auth_stack": sddm_stack,
            "missing_packages": missing_packages(ctx)}


# --- trusted CAs --------------------------------------------------------------------------------------------

def _verify_dod_bundle(ctx: Context, folder: str, root_fp: Optional[str]) -> List[str]:
    """Verify a DoD PKE PKCS#7 bundle as its README says, return the CA certificates (PEM) it contains."""
    names = os.listdir(folder)
    sums = [n for n in names if n.lower().endswith(".sha256")]
    chain = [n for n in names if n.lower().endswith("_ca_chain.pem")]
    bundles = [n for n in names if re.search(r"_DoD\.der\.p7b$", n)] or [n for n in names if n.endswith(".der.p7b")]
    if not (sums and chain and bundles):
        raise HelperError("This does not look like a DoD PKI CA bundle (expected *.sha256, *_CA_chain.pem, *.der.p7b).")
    chain_path = os.path.join(folder, chain[0])
    r = ctx.run(["openssl", "x509", "-in", chain_path, "-noout", "-subject", "-issuer", "-fingerprint", "-sha256"],
                changes=False)
    m = re.search(r"Fingerprint=([0-9A-Fa-f:]+)", r.stdout)
    signer_root = norm_fingerprint(m.group(1)) if m else ""
    r1 = ctx.run(["openssl", "x509", "-in", chain_path, "-noout", "-fingerprint", "-sha1"], changes=False)
    m1 = re.search(r"Fingerprint=([0-9A-Fa-f:]+)", r1.stdout)
    signer_root_sha1 = norm_fingerprint(m1.group(1)) if m1 else ""
    if not root_fp:
        raise HelperError("Check the bundle's signing root before trusting it. Its root CA fingerprints are\n"
                          "  SHA-256 %s\n  SHA-1   %s\n%s\n"
                          "Compare them with the value published by DISA (https://crl.disa.mil), then run again with "
                          "--root-fingerprint <that value>." % (signer_root, signer_root_sha1, r.stdout.strip()))
    if norm_fingerprint(root_fp) not in (signer_root, signer_root_sha1):
        raise HelperError("The bundle's signing root does not match the fingerprint you gave. Nothing was imported.")
    v = ctx.run(["openssl", "smime", "-verify", "-in", os.path.join(folder, sums[0]), "-inform", "DER",
                 "-CAfile", chain_path], changes=False)
    if not v.ok:
        raise HelperError("The bundle's signature does not verify: %s" % v.stderr.strip())
    listed = {}
    for line in v.stdout.replace("\r", "").splitlines():
        parts = line.split()
        if len(parts) == 2 and re.match(r"^[0-9a-f]{64}$", parts[0]):
            listed[parts[1]] = parts[0]
    for name in bundles[:1]:
        with open(os.path.join(folder, name), "rb") as f:
            if listed.get(name) != hashlib.sha256(f.read()).hexdigest():
                raise HelperError("%s does not match the signed checksum list. Nothing was imported." % name)
    p = ctx.run(["openssl", "pkcs7", "-inform", "DER", "-in", os.path.join(folder, bundles[0]), "-print_certs"],
                changes=False)
    if not p.ok:
        raise HelperError("The certificate bundle could not be read: %s" % p.stderr.strip())
    return split_pem(p.stdout)


def cmd_import_ca(ctx: Context, dod_bundle: Optional[str] = None, pem_file: Optional[str] = None,
                  root_fp: Optional[str] = None, system_trust: bool = False) -> Dict:
    if bool(dod_bundle) == bool(pem_file):
        raise HelperError("Give either --dod-bundle ZIP|FOLDER or --pem FILE.")
    if dod_bundle:
        tmpdir = None
        folder = dod_bundle
        if os.path.isfile(dod_bundle):
            tmpdir = tempfile.mkdtemp(prefix="quorate-pki-")
            with zipfile.ZipFile(dod_bundle) as z:
                for zi in z.infolist():
                    base = os.path.basename(zi.filename)
                    if base and not zi.is_dir() and not base.startswith("."):
                        with open(os.path.join(tmpdir, base), "wb") as out:
                            out.write(z.read(zi))
            folder = tmpdir
        try:
            pems = _verify_dod_bundle(ctx, folder, root_fp)
        finally:
            if tmpdir:
                for n in os.listdir(tmpdir):
                    os.unlink(os.path.join(tmpdir, n))
                os.rmdir(tmpdir)
    else:
        with open(pem_file, "r", encoding="ascii", errors="replace") as f:
            pems = split_pem(f.read())
    added, skipped, existing = [], 0, split_pem(ctx.read(CA_DB, "") or "")
    have = {pem_fingerprint(p) for p in existing}
    blocks = ["# Trusted CAs for smart card sign-in (quorate-smartcard import-ca). One PEM block per CA."]
    for p in existing:
        blocks.append(p)
    for p in pems:
        info = cert_info(ctx, p)
        if not info["ca"]:
            skipped += 1
            continue
        if info["sha256"] in have:
            continue
        have.add(info["sha256"])
        added.append(info["subject"])
        blocks.append("# %s\n# SHA-256 %s\n%s" % (info["subject"], info["sha256"], p))
    if not added:
        return {"added": 0, "skipped": skipped, "total": len(have), "notes": ["No new CA certificates."]}
    content = "\n".join(blocks) + "\n"
    ctx.write(CA_DB, content, mode=0o644)
    if system_trust:
        ctx.write(SYSTEM_ANCHOR, content, mode=0o644)
        ctx.run(["update-ca-trust", "extract"])
    if load_state(ctx)["enabled"]:
        restart_sssd(ctx)
    return {"added": len(added), "skipped": skipped, "total": len(have), "subjects": added}


def import_crl(ctx: Context, files: List[str]) -> Dict:
    out = []
    for fn in files:
        r = ctx.run(["openssl", "crl", "-in", fn, "-inform", "PEM" if fn.lower().endswith(".pem") else "DER",
                     "-outform", "PEM"], changes=False)
        if not r.ok:
            raise HelperError("%s is not a readable CRL." % fn)
        out.append(r.stdout.strip())
    ctx.write(CRL_FILE, "\n".join(out) + "\n", mode=0o644)
    return {"crls": len(out)}


# --- CLI ------------------------------------------------------------------------------------------------

def _print_report(rep: Dict) -> None:
    for c in rep.get("checks", []):
        print("%s %s%s" % ("[ok]  " if c["ok"] else "[fail]", c["check"], (" - " + c["detail"]) if c["detail"] else ""))
    for c in rep.get("certificates", []):
        print("      %s: %s (expires %s) %s, %s" % (c["label"], c["subject"], c["not_after"],
                                                   "trusted" if c["trusted"] else "NOT trusted (%s)" % c["trust_detail"],
                                                   "signs in as %s" % c["account"] if c["account"] else "not mapped"))


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="quorate-smartcard",
                                description="Smart card (CAC/PIV) sign-in for local accounts on Quorate DOD Desktop.")
    p.add_argument("--dry-run", action="store_true", help="show what would change, change nothing")
    p.add_argument("--json", action="store_true", help="print the result as JSON")
    p.add_argument("--root", default="/", help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("status", help="show what is set up")
    e = sub.add_parser("enable", help="turn on smart card sign-in (card or password, or card only)")
    e.add_argument("--required", action="store_true", help="card only: passwords stop working at sign-in")
    e.add_argument("--ocsp", choices=sorted(OCSP), default="off",
                   help="revocation check online: off (air-gapped, default), soft (when reachable), on (always)")
    e.add_argument("--crl", help="import this CRL file and check certificates against it")
    e.add_argument("--force", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("disable", help="turn smart card sign-in off (keeps mappings and CAs)")
    m = sub.add_parser("map", help="let a card's certificate sign in to a local account")
    m.add_argument("user")
    m.add_argument("--cert", help="certificate file (PEM or DER) instead of reading the card")
    m.add_argument("--from-card", action="store_true", help="read the PIV Authentication certificate from the card")
    m.add_argument("--label", help="pick the card certificate whose label contains this text")
    m.add_argument("--subject-only", action="store_true",
                   help="match the subject only, so a re-issued card from another trusted CA still works")
    u = sub.add_parser("unmap", help="remove an account's card mapping")
    u.add_argument("user")
    sub.add_parser("list", help="list mapped cards")
    t = sub.add_parser("test", help="check reader, card, trust and mapping (never asks for the PIN)")
    t.add_argument("--cert", help="test a certificate file instead of the card")
    i = sub.add_parser("import-ca", help="trust certificate authorities for card sign-in")
    i.add_argument("--dod-bundle", help="DoD PKI 'PKCS#7 for DoD PKI Only' zip or folder from DoD Cyber Exchange")
    i.add_argument("--root-fingerprint", help="SHA-256 or SHA-1 fingerprint of the bundle's signing root, as "
                                              "published at https://crl.disa.mil")
    i.add_argument("--pem", help="PEM file with your organisation's CA certificates")
    i.add_argument("--system-trust", action="store_true", help="also trust them for TLS system-wide")
    c = sub.add_parser("import-crl", help="check certificates against these CRL files (offline revocation)")
    c.add_argument("files", nargs="+")
    a = p.parse_args(argv)
    ctx = Context(root=a.root, dry_run=a.dry_run)
    if a.cmd is None:
        a.cmd = "status"
    if a.cmd not in ("status", "list", "test") and os.geteuid() != 0 and not a.dry_run and a.root in ("", "/"):
        print("quorate-smartcard: run this as root (or add --dry-run).", file=sys.stderr)
        return 1
    try:
        if a.cmd == "status":
            res = cmd_status(ctx)
        elif a.cmd == "enable":
            res = cmd_enable(ctx, a.required, a.ocsp, a.crl, a.force)
        elif a.cmd == "disable":
            res = cmd_disable(ctx)
        elif a.cmd == "map":
            res = cmd_map(ctx, a.user, a.cert, a.from_card, a.label, a.subject_only)
        elif a.cmd == "unmap":
            res = cmd_unmap(ctx, a.user)
        elif a.cmd == "list":
            res = {"mappings": load_mappings(ctx)}
        elif a.cmd == "test":
            res = cmd_test(ctx, a.cert)
        elif a.cmd == "import-ca":
            res = cmd_import_ca(ctx, a.dod_bundle, a.pem, a.root_fingerprint, a.system_trust)
        else:
            res = import_crl(ctx, a.files)
            if load_state(ctx)["enabled"]:
                st = load_state(ctx)
                st["crl"] = True
                _sssd_mode(ctx, SNIPPET, render_snippet(st))
                ctx.write(STATE, dump_json(st), mode=0o644)
                restart_sssd(ctx)
    except HelperError as e:
        print("quorate-smartcard: %s" % e, file=sys.stderr)
        return 1
    except OSError as e:
        print("quorate-smartcard: %s: %s" % (e.filename or "", e.strerror or e), file=sys.stderr)
        return 1
    except zipfile.BadZipFile:
        print("quorate-smartcard: that file is not a zip archive", file=sys.stderr)
        return 1
    if a.json:
        sys.stdout.write(dump_json(res))
    elif a.cmd == "test":
        _print_report(res)
    else:
        for k, v in res.items():
            if k == "notes":
                for n in v:
                    print("Note: " + n)
            else:
                print("%s: %s" % (k, json.dumps(v) if isinstance(v, (list, dict)) else v))
    return 0 if (a.cmd != "test" or res.get("ok")) else 2
