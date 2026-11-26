"""The files the compliance module writes (S4), as pure functions of the choices, so tests can read them.

Everything here returns text. compliance.py decides when to write it (through ctx, so dry runs and backups work).
Sources for the settings are in docs/decisions/compliance.md (DISA STIG for AlmaLinux OS 10 / RHEL 10 as carried by
scap-security-guide 0.1.82, NIST SP 800-171 Rev. 2, the audit package's sample rules).
"""

from __future__ import annotations

import re
import time
from xml.sax.saxutils import escape

MARK = "# Made by Quorate Setup (Compliance). A copy of the previous file is next to it."

# ------------------------------------------------------------------------------------------------------- paths
ETC = "/etc/quorate/compliance"
STATE = "/var/lib/quorate/compliance"
SCANS = f"{STATE}/scans"
AIDE_STATE = f"{STATE}/aide"
REPORTS = f"{STATE}/reports"
TAILORING = f"{ETC}/tailoring.xml"              # scans: the STIG minus Quorate's design deviations
TAILORING_FIX = f"{ETC}/tailoring-fix.xml"      # automatic fixes: also leaves out fixes that could lock people out
NOTICE = "/etc/quorate/notice.txt"
CLASSIFICATION = "/etc/quorate/classification.json"
NOTICE_TEMPLATES = "/usr/share/quorate/notices"
ISSUE = "/etc/issue"
ISSUE_COCKPIT = "/etc/issue.cockpit"
COCKPIT_CONF = "/etc/cockpit/cockpit.conf"
COCKPIT_CLASS_CSS = "/etc/cockpit/branding/quorate-classification.css"
COCKPIT_BRANDING = "/usr/share/cockpit/branding/quorate"
SSHD_DROPIN = "/etc/ssh/sshd_config.d/10-quorate-dod.conf"
FAILLOCK = "/etc/security/faillock.conf"
PWQUALITY = "/etc/security/pwquality.conf.d/60-quorate.conf"
PWHISTORY = "/etc/security/pwhistory.conf"
LOGIN_DEFS = "/etc/login.defs"
USERADD = "/etc/default/useradd"
TMOUT_PROFILE = "/etc/profile.d/quorate-tmout.sh"
LOGIND_DROPIN = "/etc/systemd/logind.conf.d/60-quorate-dod.conf"
AUDIT_RULES_D = "/etc/audit/rules.d"
AUDITD_CONF = "/etc/audit/auditd.conf"
AUDIT_SAMPLES = "/usr/share/audit-rules"
RSYSLOG_FORWARD = "/etc/rsyslog.d/60-quorate-forward.conf"
AUDIT_SYSLOG_PLUGIN = "/etc/audit/plugins.d/syslog.conf"
USBGUARD_CONF = "/etc/usbguard/usbguard-daemon.conf"
USBGUARD_RULES = "/etc/usbguard/rules.conf"
USBGUARD_RULES_D = "/etc/usbguard/rules.d"
USBGUARD_SMARTCARD = f"{USBGUARD_RULES_D}/50-quorate-smartcard.conf"
USBGUARD_HID = f"{USBGUARD_RULES_D}/55-quorate-keyboards.conf"
USBGUARD_ALLOWED = f"{USBGUARD_RULES_D}/60-quorate-allowed.conf"
AIDE_DROPIN = "/etc/aide.d/quorate.conf"
AIDE_DB = "/var/lib/aide/aide.db.gz"
AIDE_DB_NEW = "/var/lib/aide/aide.db.new.gz"
FAPOLICYD_CONF = "/etc/fapolicyd/fapolicyd.conf"
UNIT_DIR = "/etc/systemd/system"
SETUP = "/usr/libexec/quorate/quorate-setup"
SSG_DIR = "/usr/share/xml/scap/ssg/content"

# Audit rule files Quorate owns (all start with a number and "quorate", so they sort with the others in rules.d)
AUDIT_FILES = {
    "base": "10-quorate-base.rules",
    "loginuid": "11-quorate-loginuid.rules",
    "stig": "30-quorate-stig.rules",
    "privileged": "31-quorate-privileged.rules",
    "modules": "43-quorate-modules.rules",
    "quorate": "60-quorate.rules",
    "finalize": "99-quorate-finalize.rules",
}


# ------------------------------------------------------------------------------------------------- the notices
NOTICE_FILES = {"dod": "dod-notice-and-consent.txt", "cui": "cui-system-use.txt"}


def normalize_notice(text: str) -> str:
    """LF line ends, no trailing spaces, one newline at the end (as U3's quorate-notice writes it)."""
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    t = "\n".join(line.rstrip() for line in t.split("\n"))
    return t.strip("\n") + "\n"


def check_notice(text: str) -> str:
    """The notice, normalised; ValueError in plain words when it cannot be used."""
    t = normalize_notice(text)
    if not t.strip():
        raise ValueError("The notice is empty.")
    if len(t.encode("utf-8")) > 8192:
        raise ValueError("The notice is longer than 8192 bytes; keep it to one screen.")
    if any((ord(c) < 0x20 and c not in "\n\t") or ord(c) == 0x7F for c in t):
        raise ValueError("The notice contains control characters.")
    if "\\" in t:
        raise ValueError("The notice may not contain a backslash (the console would read it as a code).")
    return t


def banner_regex(text: str) -> str:
    """The scap-security-guide form of a banner check (login_banner_text): the words, any white space between."""
    words = [re.escape(w) for w in text.split()]
    return "^(" + r"[\s\n]+".join(words) + ")$"


# ---------------------------------------------------------------------------------------------- classification
LEVELS = ("UNCLASSIFIED", "CUI")
NOT_ACCREDITED = ("Quorate is not accredited for classified information. Use it only for UNCLASSIFIED and "
                  "Controlled Unclassified Information (CUI).")
_CLASSIFIED = re.compile(r"(\bTOP\s*SECRET\b|\bSECRET\b|\bCONFIDENTIAL\b|\bRESTRICTED\s+DATA\b|^\s*(TS|S|C)\s*//|"
                         r"\bSCI\b|\bSIGMA\b|\bNOFORN\s+SECRET\b)", re.I)


def check_level(value: str) -> str:
    v = re.sub(r"\s+", " ", str(value or "").strip().upper())
    if v in ("U", "UNCLASS"):
        v = "UNCLASSIFIED"
    if v == "CONTROLLED UNCLASSIFIED INFORMATION":
        v = "CUI"
    if v in LEVELS:
        return v
    if _CLASSIFIED.search(v):
        raise ValueError(f"{value!r} is a classified level. {NOT_ACCREDITED}")
    raise ValueError(f"Unknown level {value!r}. Choose UNCLASSIFIED or CUI.")


def check_banner_text(level: str, text: str | None) -> str | None:
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t:
        return None
    if len(t) > 120:
        raise ValueError("The banner text is longer than 120 characters.")
    if _CLASSIFIED.search(t):
        raise ValueError(f"The banner text contains a classified marking. {NOT_ACCREDITED}")
    prefixes = ("UNCLASSIFIED",) if level == "UNCLASSIFIED" else ("CUI", "CONTROLLED UNCLASSIFIED INFORMATION")
    if not t.upper().startswith(prefixes):
        raise ValueError("The banner text must start with the level, so the words and the color agree.")
    return t


# ------------------------------------------------------------------------------------------------- sign-in rules
def faillock_conf(deny: int, interval: int, unlock: int) -> str:
    return "\n".join([
        MARK, "# NIST SP 800-171 3.1.8 (limit unsuccessful logon attempts); DISA STIG values except unlock_time,",
        "# which Quorate sets so an administrator cannot lock everyone out for good (0 = until unlocked by hand).",
        f"deny = {deny}", f"fail_interval = {interval}", f"unlock_time = {unlock}", "even_deny_root",
        "root_unlock_time = 60", "audit", "silent", "dir = /var/log/faillock", ""])


def pwquality_conf(minlen: int) -> str:
    return "\n".join([
        MARK, "# NIST SP 800-171 3.5.7 (complexity and change of characters); DISA STIG values.",
        f"minlen = {minlen}", "dcredit = -1", "ucredit = -1", "lcredit = -1", "ocredit = -1", "minclass = 4",
        "difok = 8", "maxrepeat = 3", "maxclassrepeat = 4", "dictcheck = 1", "enforcing = 1", "enforce_for_root",
        ""])


def pwhistory_conf(remember: int) -> str:
    return "\n".join([MARK, "# NIST SP 800-171 3.5.8 (no reuse for a number of generations).",
                      f"remember = {remember}", "enforce_for_root", "file = /etc/security/opasswd", ""])


def set_keys(text: str, values: dict, sep: str = " ", comment: str = "#") -> str:
    """Set `KEY<sep>value` lines in a config file (login.defs, useradd, auditd.conf), keeping everything else.
    A key that is not there is added at the end."""
    lines = (text or "").splitlines()
    done = set()
    out = []
    for line in lines:
        stripped = line.strip()
        key = re.split(r"[\s=]+", stripped, maxsplit=1)[0] if stripped and not stripped.startswith(comment) else ""
        if key in values:
            if key in done:
                continue
            out.append(f"{key}{sep}{values[key]}")
            done.add(key)
        else:
            out.append(line)
    missing = [k for k in values if k not in done]
    if missing:
        out.append("# Quorate Setup (Compliance)")
        out += [f"{k}{sep}{values[k]}" for k in missing]
    return "\n".join(out) + "\n"


def get_key(text: str, key: str) -> str | None:
    for line in (text or "").splitlines():
        s = line.strip()
        if s.startswith("#") or not s:
            continue
        parts = re.split(r"\s*=\s*|\s+", s, maxsplit=1)
        if parts[0] == key and len(parts) > 1:
            return parts[1].strip()
    return None


def tmout_profile(seconds: int) -> str:
    return (f"{MARK}\n# NIST SP 800-171 3.1.11 / 3.13.9: idle shells end after {seconds // 60} minutes.\n"
            f"typeset -xr TMOUT={seconds}\n")


def logind_dropin(seconds: int) -> str:
    return (f"{MARK}\n# NIST SP 800-171 3.1.11: idle sign-in sessions are stopped after {seconds // 60} minutes "
            f"(servers only;\n# DOD Desktop locks its screen instead, so work in a locked session is not lost).\n"
            f"[Login]\nStopIdleSessionSec={seconds}\n")


def sshd_dropin(idle_seconds: int) -> str:
    return "\n".join([
        MARK, "# NIST SP 800-171 3.1.9 notice, 3.1.11 / 3.13.9 idle sessions, 3.1.15 no remote root, 3.1.13 crypto",
        "# (ciphers, MACs and key exchange come from the system crypto policy, FIPS on DOD editions).",
        "Banner /etc/issue", "PermitRootLogin no", "PermitEmptyPasswords no", "PermitUserEnvironment no",
        f"ClientAliveInterval {idle_seconds}", "ClientAliveCountMax 1", "X11Forwarding no", "GSSAPIAuthentication no",
        "KerberosAuthentication no", "IgnoreRhosts yes", "HostbasedAuthentication no", "StrictModes yes",
        "PrintLastLog yes", "LogLevel VERBOSE", "UsePAM yes", ""])


def cockpit_conf(existing: str, idle_minutes: int) -> str:
    """cockpit.conf with [Session] Banner and IdleTimeout set; every other section and key is kept."""
    sections: list = []
    current = None
    for line in (existing or "").splitlines():
        m = re.match(r"^\s*\[([^\]]+)\]\s*$", line)
        if m:
            current = [m.group(1), []]
            sections.append(current)
            continue
        if current is None:
            current = ["", []]
            sections.append(current)
        current[1].append(line)
    session = next((s for s in sections if s[0] == "Session"), None)
    if session is None:
        session = ["Session", []]
        sections.append(session)
    keep = [line for line in session[1] if not re.match(r"^\s*(Banner|IdleTimeout)\s*=", line)]
    while keep and not keep[-1].strip():
        keep.pop()
    session[1] = keep + [f"Banner={ISSUE_COCKPIT}", f"IdleTimeout={idle_minutes}"]
    out = []
    if not (existing or "").startswith("#"):
        out.append(MARK.replace("A copy", "Only [Session] Banner and IdleTimeout are set; a copy"))
    for name, lines in sections:
        if name:
            if out and out[-1].strip():
                out.append("")
            out.append(f"[{name}]")
        out += lines
    return "\n".join(out).rstrip("\n") + "\n"


# ------------------------------------------------------------------------------------------------------ auditd
AUDIT_MODES = {
    # space_left_action, admin_space_left_action, disk_full_action, disk_error_action
    "warn": ("syslog", "syslog", "suspend", "syslog"),
    "stig": ("email", "single", "halt", "halt"),
}


def auditd_values(mode: str, keep: str) -> dict:
    sla, asla, dfa, dea = AUDIT_MODES.get(mode, AUDIT_MODES["warn"])
    return {"local_events": "yes", "write_logs": "yes", "log_file": "/var/log/audit/audit.log", "log_group": "root",
            "log_format": "ENRICHED", "flush": "INCREMENTAL_ASYNC", "freq": "50", "name_format": "hostname",
            "max_log_file": "32", "num_logs": "20" if keep == "rotate" else "5",
            "max_log_file_action": "keep_logs" if keep == "keep" else "rotate",
            "space_left": "25%", "space_left_action": sla, "admin_space_left": "10%",
            "admin_space_left_action": asla, "disk_full_action": dfa, "disk_error_action": dea,
            "overflow_action": "syslog"}


def audit_base_rules() -> str:
    return "\n".join([
        MARK, "# The start of the audit rules (augenrules joins rules.d/ in name order).", "-D", "-b 8192",
        "--backlog_wait_time 60000", "-f 1",
        "# Keep loading when a rule is already there (scap-security-guide's fixes may have added the same rule).",
        "-c", ""])


def audit_loginuid_rules() -> str:
    return f"{MARK}\n# NIST SP 800-171 3.3.2: a person's login id cannot be changed after sign-in.\n--loginuid-immutable\n"


# Quorate's own security files: who changed the marking, the notice, the secrets store, the setup and evidence.
QUORATE_WATCHES = [
    ("/etc/quorate/classification.json", "wa", "quorate-marking"),
    ("/etc/quorate/notice.txt", "wa", "quorate-notice"),
    ("/etc/issue", "wa", "quorate-notice"),
    ("/etc/issue.cockpit", "wa", "quorate-notice"),
    ("/etc/quorate/secrets/", "rwa", "quorate-secrets"),
    ("/etc/quorate/ca/", "rwa", "quorate-ca"),
    ("/etc/quorate/setup.json", "wa", "quorate-config"),
    ("/etc/quorate/routes.json", "wa", "quorate-config"),
    ("/etc/quorate/oidc-clients.json", "wa", "quorate-config"),
    ("/etc/quorate/edition", "wa", "quorate-config"),
    ("/etc/quorate/compliance/", "wa", "quorate-compliance"),
    ("/etc/quorate/smartcard/", "wa", "quorate-smartcard"),
    ("/var/lib/quorate/compliance/", "wa", "quorate-evidence"),
    ("/usr/libexec/quorate/", "wa", "quorate-tools"),
    ("/usr/lib/quorate/", "wa", "quorate-tools"),
    ("/etc/usbguard/", "wa", "quorate-usbguard"),
    ("/etc/aide.conf", "wa", "quorate-aide"),
    ("/etc/aide.d/", "wa", "quorate-aide"),
    ("/etc/fapolicyd/", "wa", "quorate-fapolicyd"),
    ("/etc/cockpit/", "wa", "quorate-cockpit"),
    ("/etc/ssh/sshd_config", "wa", "sshd-config"),
    ("/etc/ssh/sshd_config.d/", "wa", "sshd-config"),
    ("/etc/crypto-policies/config", "wa", "crypto-policy"),
    ("/etc/audit/", "wa", "audit-config"),
    ("/etc/pam.d/", "wa", "pam-config"),
    ("/etc/security/", "wa", "pam-config"),
    ("/etc/sssd/", "wa", "identity-config"),
    ("/var/log/faillock/", "wa", "logins"),
    ("/var/log/lastlog", "wa", "logins"),
    # R1-010: Docker is root; every use of its socket, binaries and settings is recorded (STIG-style "-k docker")
    ("/var/run/docker.sock", "rwxa", "docker"),
    ("/run/docker.sock", "rwxa", "docker"),
    ("/usr/bin/docker", "x", "docker"),
    ("/usr/bin/dockerd", "x", "docker"),
    ("/etc/docker/", "wa", "docker"),
    ("/etc/group", "wa", "identity"),
]


def audit_quorate_rules(extra: list | None = None) -> str:
    lines = [MARK, "# NIST SP 800-171 3.3.1 / 3.3.8 / 3.4.3: changes to Quorate's security files and settings."]
    for path, perm, key in QUORATE_WATCHES + list(extra or []):
        lines.append(f"-w {path} -p {perm} -k {key}")
    return "\n".join(lines) + "\n"


def audit_privileged_rules(programs: list) -> str:
    lines = [MARK, "# NIST SP 800-171 3.1.7: every use of a setuid/setgid program by a person (made from what is "
                   "installed;", "# Apply again after installing software)."]
    for prog in sorted(set(programs)):
        if re.fullmatch(r"/[A-Za-z0-9._+/-]+", prog):
            lines.append(f"-a always,exit -F path={prog} -F perm=x -F auid>=1000 -F auid!=unset -F key=privileged")
    return "\n".join(lines) + "\n"


def audit_finalize_rules() -> str:
    return (f"{MARK}\n# NIST SP 800-171 3.3.8: the rules cannot be changed until the next restart.\n-e 2\n")


def rsyslog_forward(host: str, port: int) -> str:
    """Send the system log (with the audit records, through the audit syslog plugin) to the organisation's log
    server over TLS (GnuTLS, system trust store, the server's name checked)."""
    return "\n".join([
        MARK, "# NIST SP 800-171 3.3.1 / 3.3.8: a copy of the logs on the organisation's log server, over TLS.",
        'global(DefaultNetstreamDriver="gtls" DefaultNetstreamDriverCAFile="/etc/pki/tls/certs/ca-bundle.crt")',
        f'action(type="omfwd" target="{host}" port="{port}" protocol="tcp" StreamDriver="gtls" '
        f'StreamDriverMode="1" StreamDriverAuthMode="x509/name" StreamDriverPermittedPeers="{host}" '
        'queue.type="LinkedList" queue.filename="quorate_fwd" queue.saveOnShutdown="on" action.resumeRetryCount="-1")',
        ""])


def audit_syslog_plugin(active: bool) -> str:
    return "\n".join([MARK, f"active = {'yes' if active else 'no'}", "direction = out",
                      "path = /sbin/audisp-syslog", "type = always", "args = LOG_INFO LOG_LOCAL6", "format = string",
                      ""])


# ---------------------------------------------------------------------------------------------------- USBGuard
SMARTCARD_RULE = 'allow with-interface equals { 0b:*:* } label "Quorate: smart card readers (CCID, class 0b)"'
HID_RULE = 'allow with-interface equals { 03:*:* } label "Quorate: keyboards and mice (HID, class 03)"'


def usbguard_daemon_conf(existing: str) -> str:
    values = {"RuleFile": USBGUARD_RULES, "RuleFolder": USBGUARD_RULES_D + "/", "ImplicitPolicyTarget": "block",
              "PresentDevicePolicy": "apply-policy", "PresentControllerPolicy": "keep",
              "InsertedDevicePolicy": "apply-policy", "IPCAllowedUsers": "root", "IPCAllowedGroups": "wheel",
              "AuditBackend": "LinuxAudit"}
    text = existing or ""
    if not text.strip():
        text = MARK + "\n"
    return set_keys(text, values, sep="=")


def usbguard_policy(generated: str) -> str:
    """The policy of the devices present at setup (usbguard generate-policy), with Quorate's header."""
    rules = [line for line in (generated or "").splitlines() if line.strip() and not line.startswith("#")]
    return "\n".join([MARK.replace(" A copy of the previous file is next to it.", ""),
                      "# NIST SP 800-171 3.8.7 / 3.8.8: the USB devices present when USBGuard was set up "
                      f"({time.strftime('%Y-%m-%d %H:%M')}).",
                      "# Smart card readers and devices allowed later are in rules.d/.", *rules, ""])


def usbguard_smartcard_rules() -> str:
    return (f"{MARK.replace(' A copy of the previous file is next to it.', '')}\n"
            "# Smart card (CAC/PIV) readers: USB interface class 0b (CCID) only, so sign-in with a card keeps working.\n"
            f"{SMARTCARD_RULE}\n")


def usbguard_hid_rules() -> str:
    return (f"{MARK.replace(' A copy of the previous file is next to it.', '')}\n"
            "# Any keyboard or mouse (HID). Convenient, but a USB device can pretend to be a keyboard: off by default.\n"
            f"{HID_RULE}\n")


USB_RULE = re.compile(r"^(allow|block|reject)\s+id\s+[0-9a-f]{4}:[0-9a-f]{4}\b[^\n]*$")


def usb_allow_rule(device_rule: str, label: str) -> str:
    """A permanent allow rule made from a `usbguard list-devices` rule (its id, serial, name, hash, ports...)."""
    rule = re.sub(r"^\s*\d+:\s*", "", device_rule.strip())
    rule = re.sub(r"^(block|reject)\b", "allow", rule)
    rule = re.sub(r'\s+label\s+"[^"]*"', "", rule)
    if not USB_RULE.match(rule) or "\n" in rule:
        raise ValueError("That is not a USB device rule from usbguard.")
    safe = re.sub(r'["\\\n]', "", label)[:60] or "allowed in the Control Center"
    return f'{rule} label "Quorate: {safe}"'


# -------------------------------------------------------------------------------------------------------- AIDE
def aide_dropin() -> str:
    return "\n".join([
        MARK.replace(" A copy of the previous file is next to it.", ""),
        "# Quorate's own programs and settings, and the audit tools (DISA STIG aide_check_audit_tools).",
        "/usr/lib/quorate CONTENT_EX", "/usr/libexec/quorate CONTENT_EX", "/usr/share/quorate CONTENT_EX",
        "/etc/quorate CONTENT_EX", "!/etc/quorate/setup.json", "/usr/share/cockpit/quorate CONTENT_EX",
        "/usr/sbin/auditctl p+i+n+u+g+s+b+acl+xattrs+sha512",
        "/usr/sbin/auditd p+i+n+u+g+s+b+acl+xattrs+sha512",
        "/usr/sbin/ausearch p+i+n+u+g+s+b+acl+xattrs+sha512",
        "/usr/sbin/aureport p+i+n+u+g+s+b+acl+xattrs+sha512",
        "/usr/sbin/autrace p+i+n+u+g+s+b+acl+xattrs+sha512",
        "/usr/sbin/augenrules p+i+n+u+g+s+b+acl+xattrs+sha512",
        "/usr/sbin/rsyslogd p+i+n+u+g+s+b+acl+xattrs+sha512", ""])


def parse_aide(output: str, rc: int) -> dict:
    """Summary of `aide --check` (exit 0: same; 1-7: added/removed/changed bits; 14+: an error)."""
    out: dict = {"rc": rc, "ok": rc == 0, "added": 0, "removed": 0, "changed": 0, "error": None}
    for key in ("added", "removed", "changed"):
        m = re.search(rf"{key.capitalize()} entries:\s*(\d+)", output or "")
        if m:
            out[key] = int(m.group(1))
    if rc >= 14 or rc < 0:
        out["error"] = ((output or "").strip().splitlines() or ["aide failed"])[-1][:200]
    files = re.findall(r"^(?:f|d|l)[^:\n]*:\s+(/\S+)", output or "", re.M)
    out["files"] = files[:50]
    return out


# ---------------------------------------------------------------------------------------------------- fapolicyd
def fapolicyd_conf(existing: str, permissive: bool) -> str:
    text = existing or (MARK + "\n")
    return set_keys(text, {"permissive": "1" if permissive else "0"}, sep=" = ")


# ------------------------------------------------------------------------------------------------- OpenSCAP
RULE = "xccdf_org.ssgproject.content_rule_"
VALUE = "xccdf_org.ssgproject.content_value_"
PROFILE = "xccdf_org.ssgproject.content_profile_"

# Rules of the DISA STIG profile Quorate leaves out of the scans, and why: the deviations the report lists.
DEVIATIONS = {
    "sysctl_net_ipv4_conf_all_forwarding": "Quorate's apps run in containers; Docker needs IPv4 forwarding between "
                                           "its bridge and the host. The firewall restricts what is forwarded.",
    "sysctl_net_ipv6_conf_all_forwarding": "As IPv4 forwarding: needed by the container network.",
    "kernel_module_usb-storage_disabled": "AI packs and driver packs come on USB drives (air gap). USBGuard decides "
                                          "which USB device may be used instead (3.8.7).",
    "package_tuned_removed": "tuned sets the power and performance profiles of the AI hardware; it offers no network "
                             "service.",
    "package_subscription-manager_installed": "Red Hat's subscription tool does not apply to AlmaLinux OS.",
    "wireless_disable_interfaces": "Wi-Fi is a choice in Compliance (some machines have no wired network); 3.1.16 "
                                   "and 3.1.17 show its state.",
    "partition_for_tmp": "The disk layout is chosen in the installer; Quorate never repartitions a disk.",
    "partition_for_var": "As /tmp: the disk layout is the person's choice in the installer.",
    "partition_for_var_log": "As /tmp: the disk layout is the person's choice in the installer.",
    "partition_for_var_log_audit": "As /tmp: the disk layout is the person's choice in the installer.",
    "partition_for_var_tmp": "As /tmp: the disk layout is the person's choice in the installer.",
    "partition_for_home": "As /tmp: the disk layout is the person's choice in the installer.",
    "configure_opensc_card_drivers": "Forcing the CAC driver only would refuse PIV and PIV-I cards that "
                                     "contractors use; OpenSC detects the card type.",
}
DESKTOP_DEVIATIONS = {
    # GNOME settings checked through dconf: DOD Desktop is KDE Plasma; the equivalents are U3's (desktop-dod.md).
    "dconf_gnome_banner_enabled": "KDE Plasma: the SDDM sign-in theme shows the notice and needs consent.",
    "dconf_gnome_login_banner_text": "KDE Plasma: SDDM shows /etc/quorate/notice.txt.",
    "dconf_gnome_disable_user_list": "KDE Plasma: the SDDM theme shows no user list.",
    "dconf_gnome_disable_restart_shutdown": "KDE Plasma: the SDDM theme has no power buttons.",
    "dconf_gnome_disable_ctrlaltdel_reboot": "KDE Plasma: systemd ctrl-alt-del is masked (disable_ctrlaltdel_reboot).",
    "dconf_gnome_screensaver_idle_delay": "KDE Plasma: kscreenlocker Timeout (locked, [$i]).",
    "dconf_gnome_screensaver_lock_delay": "KDE Plasma: kscreenlocker LockGrace=0.",
    "dconf_gnome_screensaver_lock_enabled": "KDE Plasma: kscreenlocker Autolock=true.",
    "dconf_gnome_screensaver_lock_locked": "KDE Plasma: the lock settings are immutable ([$i]).",
    "dconf_gnome_screensaver_mode_blank": "KDE Plasma: the lock screen hides the desktop.",
    "dconf_gnome_screensaver_user_locks": "KDE Plasma: users cannot change the lock settings ([$i]).",
    "dconf_gnome_session_idle_user_locks": "KDE Plasma: users cannot change the idle time ([$i]).",
    "dconf_gnome_disable_automount_open": "KDE Plasma: no automatic opening of media (Solid actions off).",
    "dconf_gnome_disable_autorun": "KDE Plasma: no autorun.",
    "dconf_gnome_lock_screen_on_smartcard_removal": "KDE Plasma: lock on card removal is a known gap (U3).",
    "dconf_db_up_to_date": "No GNOME dconf database on a KDE Plasma desktop.",
    "gnome_gdm_disable_automatic_login": "KDE Plasma: SDDM has no automatic sign-in (checked by U3's sync).",
}
# Automatic fixes Quorate does not let the baseline make by itself (they are still checked by the scans).
NO_AUTOFIX = {
    "configured_firewalld_default_deny": "Changing the firewall's default zone could cut off the Control Center; "
                                         "Network sets the firewall.",
    "grub2_password": "A boot loader password must be chosen by a person (Compliance > Set a boot password).",
    "grub2_uefi_password": "As grub2_password.",
    "usbguard_generate_policy": "Quorate makes the USBGuard policy itself, with smart card readers allowed.",
    "service_usbguard_enabled": "USBGuard starts only after its policy exists, so keyboards keep working.",
    "service_fapolicyd_enabled": "fapolicyd is a choice in Compliance (off, watch, enforce).",
    "fapolicy_default_deny": "As fapolicyd.",
    "sssd_enable_smartcards": "Smart card sign-in is set up by quorate-smartcard (DOD Desktop) and the identity "
                              "service.",
    "sssd_certificate_verification": "As sssd_enable_smartcards.",
    "sssd_enable_certmap": "As sssd_enable_smartcards.",
    "sssd_offline_cred_expiration": "As sssd_enable_smartcards.",
    "accounts_passwords_pam_faillock_unlock_time": "Quorate sets the unlock time from the Control Center choice.",
    "aide_build_database": "Quorate builds the AIDE database itself, in the background.",
}


def profile_for(edition: str, available: list, wanted: str = "auto") -> tuple:
    """(profile id, why) from the profiles the content has. EL 10 content has no CUI (or OSPP) profile: the DISA
    STIG profile is the DoD baseline and carries the most NIST SP 800-171 references."""
    short = {p.replace(PROFILE, ""): p for p in available}
    desktop = edition.endswith("desktop")
    order = {"stig": ["stig_gui" if desktop else "stig", "stig"], "cui": ["cui"],
             "cis": ["cis_workstation_l2" if desktop else "cis", "cis"]}
    if wanted in order:
        for name in order[wanted]:
            if name in short:
                return short[name], f"{name} (chosen)"
    for name in order["stig"] + ["cui", "ospp"] + order["cis"]:
        if name in short:
            why = {"stig": "DISA STIG", "stig_gui": "DISA STIG with GUI", "cui": "CUI (NIST SP 800-171)",
                   "ospp": "OSPP (no STIG or CUI profile in this content)",
                   "cis": "CIS Level 2 (no STIG or CUI profile in this content)",
                   "cis_workstation_l2": "CIS Level 2 workstation (no STIG or CUI profile in this content)"}[name]
            return short[name], why
    return None, "no suitable profile in the installed SCAP content"


def tailoring_xml(base_profile: str, edition: str, variables: dict, *, fix: bool, content: str) -> str:
    """An XCCDF 1.2 tailoring file: the base profile minus the deviations (and, for fix=True, minus the automatic
    fixes Quorate does not allow), with Quorate's choices as values."""
    short = base_profile.replace(PROFILE, "")
    name = f"quorate_{short}{'_fix' if fix else ''}"
    drops = dict(DEVIATIONS)
    if edition.endswith("desktop"):
        drops.update(DESKTOP_DEVIATIONS)
    if fix:
        drops.update(NO_AUTOFIX)
    when = time.strftime("%Y-%m-%dT%H:%M:%S")
    title = f"Quorate {'DOD Desktop' if edition.endswith('desktop') else 'DOD Server'}: {short}, tailored"
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<xccdf-1.2:Tailoring xmlns:xccdf-1.2="http://checklists.nist.gov/xccdf/1.2" '
             f'id="xccdf_org.quorate_tailoring_{name}">',
             f'  <xccdf-1.2:benchmark href="{escape(content)}"/>',
             f'  <xccdf-1.2:version time="{when}">1</xccdf-1.2:version>',
             f'  <xccdf-1.2:Profile id="xccdf_org.quorate_profile_{name}" extends="{escape(base_profile)}">',
             f"    <xccdf-1.2:title>{escape(title)}</xccdf-1.2:title>",
             "    <xccdf-1.2:description>Made by Quorate Setup (Compliance). The rules left out are Quorate's "
             "documented deviations (see the evidence report); values are the choices made in the Control "
             "Center.</xccdf-1.2:description>"]
    for rule in sorted(drops):
        lines.append(f'    <xccdf-1.2:select idref="{RULE}{rule}" selected="false"/>')
    for key in sorted(variables):
        lines.append(f'    <xccdf-1.2:set-value idref="{VALUE}{key}">{escape(str(variables[key]))}</xccdf-1.2:set-value>')
    lines += ["  </xccdf-1.2:Profile>", "</xccdf-1.2:Tailoring>", ""]
    return "\n".join(lines)


def tailored_profile_id(base_profile: str, fix: bool = False) -> str:
    return f"xccdf_org.quorate_profile_quorate_{base_profile.replace(PROFILE, '')}{'_fix' if fix else ''}"


def scap_variables(c: dict, notice: str) -> dict:
    """The tailoring values that follow the Control Center choices, so scans check what was chosen."""
    idle = int(c.get("idle_minutes", 10)) * 60
    sla, asla, dfa, dea = AUDIT_MODES.get(c.get("audit_full", "warn"), AUDIT_MODES["warn"])
    out = {"var_accounts_passwords_pam_faillock_deny": int(c.get("faillock_deny", 3)),
           "var_accounts_passwords_pam_faillock_fail_interval": 900,
           "var_accounts_passwords_pam_faillock_unlock_time": int(c.get("faillock_unlock_minutes", 15)) * 60,
           "var_password_pam_minlen": int(c.get("password_minlen", 15)),
           "var_password_pam_remember": int(c.get("password_remember", 5)),
           "var_accounts_tmout": idle, "sshd_idle_timeout_value": idle, "var_logind_session_timeout": idle,
           "var_account_disable_post_pw_expiration": int(c.get("inactive_days", 35)),
           "var_auditd_space_left_action": sla, "var_auditd_admin_space_left_action": asla,
           "var_auditd_disk_full_action": dfa, "var_auditd_disk_error_action": dea,
           "var_auditd_space_left_percentage": 25}
    if int(c.get("password_max_days", 60)) > 0:
        out["var_accounts_maximum_age_login_defs"] = int(c.get("password_max_days", 60))
    if notice.strip():
        out["login_banner_text"] = banner_regex(notice)
        out["login_banner_contents"] = notice.strip().replace("\n", "\\n")
    return out


def oscap_eval(content: str, tailoring: str, profile: str, out_dir: str, remediate: bool = False) -> list:
    cmd = ["oscap", "xccdf", "eval"]
    if remediate:
        cmd.append("--remediate")
    return cmd + ["--tailoring-file", tailoring, "--profile", profile, "--results-arf", f"{out_dir}/arf.xml",
                  "--results", f"{out_dir}/results.xml", "--report", f"{out_dir}/report.html", content]


def parse_results(path) -> dict:
    """The rule results of an XCCDF results file (oscap --results), read as a stream (the file carries the whole
    benchmark: tens of MB). {"profile", "start", "end", "score", "counts": {result: n}, "rules": {id: result}}."""
    import xml.etree.ElementTree as ET
    ns = "{http://checklists.nist.gov/xccdf/1.2}"
    out: dict = {"profile": None, "start": None, "end": None, "score": None, "max_score": None, "counts": {},
                 "rules": {}, "titles": {}, "severity": {}, "refs": {}}
    titles: dict = {}
    refs: dict = {}
    in_rule = None
    for event, el in ET.iterparse(str(path), events=("start", "end")):
        tag = el.tag
        if event == "start":
            if tag == f"{ns}Rule":
                in_rule = el.get("id")
                out["severity"][in_rule] = el.get("severity")
            elif tag == f"{ns}TestResult":
                out["start"], out["end"] = el.get("start-time"), el.get("end-time")
            continue
        if tag == f"{ns}title" and in_rule and in_rule not in titles:
            titles[in_rule] = (el.text or "").strip()
        elif tag == f"{ns}reference" and in_rule and (el.get("href") or "").endswith("NIST.SP.800-171.pdf"):
            refs.setdefault(in_rule, []).extend(p.strip() for p in (el.text or "").split(",") if p.strip())
        elif tag == f"{ns}Rule":
            in_rule = None
            el.clear()
        elif tag == f"{ns}profile" and out["profile"] is None:
            out["profile"] = el.get("idref")
        elif tag == f"{ns}rule-result":
            result = el.find(f"{ns}result")
            value = (result.text or "").strip() if result is not None else "unknown"
            out["rules"][el.get("idref")] = value
            out["counts"][value] = out["counts"].get(value, 0) + 1
            el.clear()
        elif tag == f"{ns}score":
            try:
                out["score"] = round(float(el.text or 0), 1)
                out["max_score"] = float(el.get("maximum") or 100)
            except ValueError:
                pass
    out["titles"] = {k: v for k, v in titles.items() if k in out["rules"]}
    out["refs"] = {k: v for k, v in refs.items() if k in out["rules"]}
    out["severity"] = {k: v for k, v in out["severity"].items() if k in out["rules"]}
    return out


def scan_summary(parsed: dict) -> dict:
    """What the page, the matrix and the report need from a scan: counts, failed rules, per 800-171 requirement."""
    rules = parsed.get("rules") or {}
    failed = [r for r, v in rules.items() if v in ("fail", "error")]
    per_req: dict = {}
    for rule, result in rules.items():
        if result in ("notselected", "notapplicable", "informational"):
            continue
        for req in (parsed.get("refs") or {}).get(rule, []):
            if not re.fullmatch(r"3\.\d+\.\d+", req):
                continue
            entry = per_req.setdefault(req, {"pass": 0, "fail": 0, "other": 0})
            entry["pass" if result in ("pass", "fixed") else "fail" if result in ("fail", "error") else "other"] += 1
    sev_rank = {"high": 0, "medium": 1, "low": 2}
    failed.sort(key=lambda r: (sev_rank.get((parsed.get("severity") or {}).get(r) or "", 3), r))
    return {"profile": parsed.get("profile"), "start": parsed.get("start"), "end": parsed.get("end"),
            "score": parsed.get("score"), "counts": parsed.get("counts") or {},
            "passed": sum(1 for v in rules.values() if v in ("pass", "fixed")), "failed": len(failed),
            "failed_rules": [{"id": r.replace(RULE, ""), "title": (parsed.get("titles") or {}).get(r, ""),
                              "severity": (parsed.get("severity") or {}).get(r)} for r in failed[:200]],
            "requirements": per_req}


# --------------------------------------------------------------------------------------------- systemd units
def unit_service(description: str, action: str, timeout: str = "2h") -> str:
    return "\n".join([
        MARK.replace(" A copy of the previous file is next to it.", ""), "[Unit]", f"Description={description}",
        "After=local-fs.target", "", "[Service]", "Type=oneshot", f"ExecStart={SETUP} action compliance {action}",
        "StandardInput=null", "Nice=10", "IOSchedulingClass=idle", f"TimeoutStartSec={timeout}", ""])


def unit_timer(description: str, on_calendar: str) -> str:
    return "\n".join([
        MARK.replace(" A copy of the previous file is next to it.", ""), "[Unit]", f"Description={description}", "",
        "[Timer]", f"OnCalendar={on_calendar}", "RandomizedDelaySec=15m", "Persistent=true", "",
        "[Install]", "WantedBy=timers.target", ""])


SCHEDULES = {"daily": "*-*-* 03:15:00", "weekly": "Sun *-*-* 03:15:00", "monthly": "*-*-01 03:15:00"}
UNITS = {
    "quorate-compliance-scan": ("Quorate: OpenSCAP scan of the security baseline", "scan_run", "3h"),
    "quorate-compliance-fix": ("Quorate: apply the security baseline's automatic fixes", "fix_run", "3h"),
    "quorate-aide": ("Quorate: AIDE file integrity check", "aide_run", "3h"),
}
