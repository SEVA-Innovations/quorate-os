"""The directory module's files (S8), as pure functions: SSSD snippets, the gateway's SNI front (nginx stream),
FreeIPA's httpd moved to loopback ports, DNS records for the directory, the Samba member block, LDIF for the single
sign-on's system account. No files are read or written here; directory.py does that through ctx.

Run as a script it re-applies the httpd ports (the httpd.service drop-in calls it before httpd starts, so an
ipa-server-upgrade that put "Listen 443" back cannot take port 443 from the gateway):

    python3 -I /usr/lib/quorate/python/quorate/modules/_directory_conf.py httpd-ports

Decisions and sources: docs/decisions/directory.md.
"""

from __future__ import annotations

import re
import sys

MARK = "# Made by Quorate Setup (Directory). Written again on every Apply; change it in the Control Center."

# Loopback ports (blueprint 3.5: identity block 8950-8999)
IPA_HTTP = 8980          # FreeIPA's httpd, plain HTTP (OCSP, CRL, ca.crt, redirects)
IPA_HTTPS = 8981         # FreeIPA's httpd, TLS (its own certificate, Kerberos, client certificates)
GW_INTERNAL = 8982       # the gateway's own HTTPS servers while the SNI front owns 443 (PROXY protocol)
SNI_STRIP = 8983         # drops the PROXY header before FreeIPA's httpd (TLS stays end to end)
PORTS = (IPA_HTTP, IPA_HTTPS, GW_INTERNAL, SNI_STRIP)

HTTPD_CONF = "/etc/httpd/conf/httpd.conf"
SSL_CONF = "/etc/httpd/conf.d/ssl.conf"

SMARTCARD_IPA_MAPRULE = "(|(ipacertmapdata=X509:<I>{issuer_dn!nss_x500}<S>{subject_dn!nss_x500})" \
                        "(userCertificate;binary={cert!bin}))"
SMARTCARD_AD_MAPRULE = "(|(userCertificate;binary={cert!bin})" \
                       "(altSecurityIdentities=X509:<I>{issuer_dn!ad_x500}<S>{subject_dn!ad_x500}))"
SMARTCARD_MATCHRULE = "<KU>digitalSignature"
# U3's PAM services for KDE (desktop-dod.md section 5); AD's GPO access control must allow them too.
KDE_SERVICES = ("sddm", "kde", "kde-smartcard", "kscreensaver")


def realm_of(domain: str) -> str:
    return (domain or "").strip(".").upper()


def suffix_of(realm: str) -> str:
    """FreeIPA's LDAP base: the realm's labels as dc= parts (ipautil.realm_to_suffix)."""
    return ",".join(f"dc={part}" for part in (realm or "").lower().split(".") if part)


def _ini(sections: list[tuple[str, list[tuple[str, str]]]], header: str) -> str:
    out = [header]
    for name, items in sections:
        out += ["", f"[{name}]"] + [f"{k} = {v}" for k, v in items]
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------------------------------------------ SSSD
def sssd_snippet(kind: str, domain: str, *, smartcard: bool = True, homedirs: bool = True,
                 fully_qualified: bool = True) -> str:
    """/etc/sssd/conf.d/60-quorate-directory.conf: what Quorate adds to the domain section that ipa-client-install or
    realm join wrote in sssd.conf. It never has a [pam] or [sssd] section and never names "quorate-local": U3's
    smart card snippet (50-quorate-smartcard.conf: pam_cert_auth, pam_p11_allowed_services +sddm, +kde,
    +kde-smartcard) and the local-accounts domain stay as they are."""
    dom = (domain or "").lower()
    items: list[tuple[str, str]] = [("cache_credentials", "True"), ("krb5_store_password_if_offline", "True")]
    if kind == "ad":
        items += [("use_fully_qualified_names", "True" if fully_qualified else "False"),
                  ("fallback_homedir", "/home/%u@%d" if fully_qualified else "/home/%u"),
                  ("default_shell", "/bin/bash"),
                  # GPO-based access control: KDE's sign-in, lock screen and smart card services count as
                  # interactive sign-ins (sssd's default list has sddm but not kde / kde-smartcard)
                  ("ad_gpo_map_interactive", ", ".join(f"+{s}" for s in KDE_SERVICES if s != "sddm")),
                  ("ldap_user_extra_attrs", "altSecurityIdentities:altSecurityIdentities")]
    else:
        items += [("ipa_hbac_refresh", "300")]
    sections = [(f"domain/{dom}", items)]
    if smartcard and kind == "ad":
        # FreeIPA sends its certificate mapping rules to SSSD itself (ipa certmaprule-add); AD has none, so the rule
        # lives here: a card signs in as the AD user whose altSecurityIdentities or userCertificate matches.
        sections.append((f"certmap/{dom}/quorate-smartcard",
                         [("matchrule", SMARTCARD_MATCHRULE), ("maprule", SMARTCARD_AD_MAPRULE), ("priority", "10")]))
    header = (f"{MARK}\n# Directory accounts ({'Active Directory' if kind == 'ad' else 'FreeIPA / IdM'} {dom}) on "
              "this machine. The domain itself is in sssd.conf (ipa-client-install / realm join);\n# smart card "
              "sign-in settings are in 50-quorate-smartcard.conf (DOD Desktop); local accounts keep their own domain."
              + ("" if homedirs else "\n# Home folders are not made automatically (choice)."))
    return _ini(sections, header)


def authselect_restore(before: list[str], after: list[str]) -> list[str]:
    """The authselect features to enable again after ipa-client-install / realm join: they run `authselect select
    sssd with-mkhomedir with-sudo --force`, which drops features other areas set (U3's with-smartcard, S4's
    with-faillock and with-pwhistory)."""
    have = set(after)
    return [f for f in before if f.startswith("with-") and f not in have]


def parse_authselect(text: str) -> tuple[str, list[str]]:
    """`authselect current --raw` -> (profile, features)."""
    words = (text or "").split()
    if not words:
        return "", []
    return words[0], words[1:]


# -------------------------------------------------------------------------------------------- the SNI front
def nginx_stream(passthrough: list[str], *, ipv6: bool = True) -> str:
    """/etc/nginx/quorate-stream.d/directory.conf: port 443 belongs to this small router while FreeIPA runs here. It
    reads only the name in the TLS hello (ssl_preread, no decryption): FreeIPA's names go untouched to its own httpd
    (TLS end to end, so Kerberos, client certificates and its Referer checks work as on any IdM server), every other
    name to the gateway's HTTPS servers on 127.0.0.1:8982 with the PROXY protocol (they still see the client's
    address)."""
    names = sorted({n.lower().rstrip(".") for n in passthrough if n})
    lines = [MARK, "# The gateway's SNI front: FreeIPA (hosted on this machine) and the gateway share port 443.",
             "stream {",
             "    log_format quorate_sni '$remote_addr [$time_local] $ssl_preread_server_name -> $upstream_addr '",
             "                           '$status $bytes_sent $bytes_received $session_time';",
             "    map $ssl_preread_server_name $quorate_sni_upstream {"]
    width = max([len(n) for n in names] + [7])
    lines += [f"        {n.ljust(width)} 127.0.0.1:{SNI_STRIP};" for n in names]
    lines += [f"        {'default'.ljust(width)} 127.0.0.1:{GW_INTERNAL};", "    }",
              "    server {", "        listen 443;"]
    if ipv6:
        lines.append("        listen [::]:443;")
    lines += ["        ssl_preread on;", "        proxy_protocol on;", "        proxy_pass $quorate_sni_upstream;",
              "        proxy_connect_timeout 10s;",
              "        access_log /var/log/nginx/quorate-sni.log quorate_sni;", "    }",
              "    # FreeIPA's own web server: the PROXY header is dropped here, the TLS session passes unchanged.",
              "    server {", f"        listen 127.0.0.1:{SNI_STRIP} proxy_protocol;",
              f"        proxy_pass 127.0.0.1:{IPA_HTTPS};", "        proxy_connect_timeout 10s;", "    }", "}"]
    return "\n".join(lines) + "\n"


STREAM_INCLUDE = "include /etc/nginx/quorate-stream.d/*.conf;"


def nginx_main_with_include(text: str) -> str:
    """nginx.conf with the stream include at the top level, after the modules (stream is a dynamic module that
    /usr/share/nginx/modules/mod-stream.conf loads). Idempotent; an empty folder is fine for nginx."""
    lines = [line for line in (text or "").splitlines() if line.strip() != STREAM_INCLUDE]
    at = next((i + 1 for i, line in enumerate(lines) if re.match(r"^\s*include\s+/usr/share/nginx/modules/", line)),
              None)
    if at is None:
        at = next((i for i, line in enumerate(lines) if re.match(r"^\s*(events|http)\s*\{", line)), len(lines))
    lines.insert(at, f"{STREAM_INCLUDE}   # Quorate: the gateway's SNI front (Directory)")
    return "\n".join(lines) + "\n"


def nginx_main_without_include(text: str) -> str:
    return "\n".join(line for line in (text or "").splitlines()
                     if not line.strip().startswith(STREAM_INCLUDE)) + "\n"


def front_plan(fqdn: str, domain: str) -> dict:
    """What the gateway needs from the front (gateway.render_nginx(front=...))."""
    names = [fqdn.lower(), f"ipa-ca.{domain.lower()}"]
    return {"internal": f"127.0.0.1:{GW_INTERNAL}", "passthrough": names, "http_names": names,
            "http_upstream": f"http://127.0.0.1:{IPA_HTTP}"}


# --------------------------------------------------------------------------------------------- FreeIPA httpd
def httpd_ports(httpd_conf: str, ssl_conf: str) -> tuple[str, str]:
    """httpd.conf and mod_ssl's ssl.conf with FreeIPA's web server on loopback ports: Listen 80 ->
    127.0.0.1:8980, Listen 443 -> 127.0.0.1:8981 and the TLS virtual host with it. ipa-server-install keeps them
    (it sets directives by name and adds its Include before </VirtualHost>, never Listen or the port). Idempotent."""
    http = re.sub(r"(?m)^[ \t]*Listen[ \t]+(?:\[?[0-9a-fA-F.:]*\]?:)?80[ \t]*$", f"Listen 127.0.0.1:{IPA_HTTP}",
                  httpd_conf or "")
    ssl = re.sub(r"(?m)^[ \t]*Listen[ \t]+(?:\[?[0-9a-fA-F.:]*\]?:)?443([ \t]+https)?[ \t]*$",
                 f"Listen 127.0.0.1:{IPA_HTTPS} https", ssl_conf or "")
    ssl = re.sub(r"(?m)^([ \t]*)<VirtualHost[ \t]+_default_:443[ \t]*>", rf"\1<VirtualHost _default_:{IPA_HTTPS}>",
                 ssl)
    return http, ssl


def httpd_ports_ok(httpd_conf: str, ssl_conf: str) -> bool:
    return httpd_ports(httpd_conf, ssl_conf) == (httpd_conf, ssl_conf) and \
        f"Listen 127.0.0.1:{IPA_HTTPS}" in (ssl_conf or "") and f"Listen 127.0.0.1:{IPA_HTTP}" in (httpd_conf or "")


def httpd_dropin(python: str = "/usr/bin/python3",
                 script: str = "/usr/lib/quorate/python/quorate/modules/_directory_conf.py") -> str:
    return (f"{MARK}\n# FreeIPA's web server answers on 127.0.0.1:{IPA_HTTP}/{IPA_HTTPS}; the gateway's SNI front "
            "owns 80/443.\n# Before every start the ports are put back if an update changed them.\n[Service]\n"
            f"ExecStartPre=-{python} -I {script} httpd-ports\n")


# ---------------------------------------------------------------------------------------------------- DNS
def dns_records(*, domain: str, realm: str, fqdn: str, address: str | None) -> list[dict]:
    """The records an IdM server without its own DNS needs (what `ipa dns-update-system-records --dry-run`
    prints): Kerberos and LDAP SRV records, the realm TXT, ipa-ca for OCSP/CRL, and the server's own name."""
    d = domain.lower().rstrip(".")
    f = fqdn.lower().rstrip(".")
    out = []
    if address:
        out.append({"name": f, "type": "A" if ":" not in address else "AAAA", "value": address})
        out.append({"name": f"ipa-ca.{d}", "type": "A" if ":" not in address else "AAAA", "value": address})
    for svc, proto, port in (("_kerberos", "_tcp", 88), ("_kerberos", "_udp", 88), ("_kerberos-master", "_tcp", 88),
                             ("_kerberos-master", "_udp", 88), ("_kpasswd", "_tcp", 464), ("_kpasswd", "_udp", 464),
                             ("_ldap", "_tcp", 389)):
        out.append({"name": f"{svc}.{proto}.{d}", "type": "SRV", "value": f"0 100 {port} {f}."})
    out.append({"name": f"_kerberos.{d}", "type": "TXT", "value": f'"{realm}"'})
    return out


def unbound_snippet(records: list[dict]) -> str:
    """/etc/unbound/conf.d/quorate-directory.conf (DOD DNS is unbound, S1): local-data next to S1's static zone."""
    lines = [MARK, "# The directory's Kerberos/LDAP records (FreeIPA runs here without its own DNS server).",
             "server:"]
    for r in records:
        lines.append(f"    local-data: '{r['name']}. 3600 IN {r['type']} {r['value']}'")   # TXT keeps its quotes
    return "\n".join(lines) + "\n"


ADGUARD_BEGIN = "! quorate-directory begin"
ADGUARD_END = "! quorate-directory end"


def adguard_rules(records: list[dict], existing: list[str]) -> list[str]:
    """AdGuard Home's user rules (consumer DNS, S1) with the directory's records as $dnsrewrite rules between
    Quorate's markers; the person's own rules stay."""
    kept, inside = [], False
    for rule in existing or []:
        if rule.strip() == ADGUARD_BEGIN:
            inside = True
            continue
        if rule.strip() == ADGUARD_END:
            inside = False
            continue
        if not inside:
            kept.append(rule)
    block = [ADGUARD_BEGIN]
    for r in records:
        value = r["value"].strip('"') if r["type"] == "TXT" else r["value"]
        block.append(f"|{r['name']}^$dnsrewrite=NOERROR;{r['type']};{value}")
    block.append(ADGUARD_END)
    return kept + (block if records else [])


def hosts_line(address: str, fqdn: str) -> str:
    return f"{address} {fqdn} {fqdn.split('.', 1)[0]}   # Quorate: this server's name in the directory"


def hosts_with(text: str, address: str | None, fqdn: str) -> str:
    lines = [line for line in (text or "").splitlines() if "# Quorate: this server's name in the directory" not in line]
    if address:
        lines.append(hosts_line(address, fqdn))
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------------------------- Samba
def samba_member_conf(kind: str, *, realm: str, workgroup: str, netbios: str, ranges: list[tuple[int, int]]) -> str:
    """The [global] lines of a Samba domain member with Kerberos only (FIPS mode: NTLM is refused), for
    /etc/samba/quorate-directory.conf (included at the end of [global], like the files module's own include).
    IdM: what ipa-client-samba writes (dedicated keytab, idmap through SSSD). AD: realm join
    --membership-software=samba, with SSSD's ID mapping for winbind (sssd-winbind-idmap)."""
    lines = [MARK, f"# Samba as a domain member of {realm} (Kerberos only).",
             "   server role = member server", "   security = ads", f"   realm = {realm}",
             f"   workgroup = {workgroup}", f"   netbios name = {netbios}",
             "   kerberos encryption types = strong", "   ntlm auth = disabled",
             "   idmap config * : backend = tdb", "   idmap config * : range = 0 - 0"]
    if kind == "ipa":       # as ipa-client-samba (FreeIPA 4.13) writes it
        lines += ["   dedicated keytab file = FILE:/etc/samba/samba.keytab", "   kerberos method = dedicated keytab"]
    for low, high in ranges:
        lines += [f"   idmap config {workgroup} : backend = sss", f"   idmap config {workgroup} : range = {low} - {high}"]
    return "\n".join(lines) + "\n"


# ----------------------------------------------------------------------------------------------------- LDAP
def sysaccount_ldif(dn: str, password: str, *, modify: bool = False) -> str:
    """A FreeIPA system account (cn=sysaccounts,cn=etc) that single sign-on binds with to read people and groups.
    Goes to ldapmodify on stdin (the password never on a command line)."""
    uid = dn.split(",", 1)[0].split("=", 1)[1]
    if modify:
        return f"dn: {dn}\nchangetype: modify\nreplace: userPassword\nuserPassword: {password}\n-\n"
    return (f"dn: {dn}\nchangetype: add\nobjectClass: account\nobjectClass: simpleSecurityObject\nuid: {uid}\n"
            f"userPassword: {password}\npasswordExpirationTime: 20380119031407Z\nnsIdleTimeout: 0\n")


# --------------------------------------------------------------------------------------------------- script
def _main(argv: list[str]) -> int:
    if argv[1:] != ["httpd-ports"]:
        print("usage: _directory_conf.py httpd-ports", file=sys.stderr)
        return 2
    try:
        with open(HTTPD_CONF) as fh:
            http = fh.read()
        with open(SSL_CONF) as fh:
            ssl = fh.read()
    except OSError as exc:
        print(f"quorate-directory: {exc}", file=sys.stderr)
        return 0
    new_http, new_ssl = httpd_ports(http, ssl)
    for path, old, new in ((HTTPD_CONF, http, new_http), (SSL_CONF, ssl, new_ssl)):
        if old != new:
            with open(path + ".quorate-new", "w") as fh:
                fh.write(new)
            import os
            os.chmod(path + ".quorate-new", 0o644)
            os.replace(path + ".quorate-new", path)
            print(f"quorate-directory: {path}: FreeIPA's web server moved back to its loopback port")
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
