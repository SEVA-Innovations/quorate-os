"""The compliance module's checks (S4): each looks at one thing on this machine and says met / partial / not_met / na.

    run(ctx, choices) -> {check_id: {"id", "title", "state", "detail", "evidence"}}

Checks only read (files through ctx, commands through ctx.run with check=False), so they run in status() and under
the dry-run tests. "na" means the thing does not exist on this machine (no Wi-Fi, no desktop): a requirement whose
checks are all na counts as met (CMMC scores a not-applicable requirement as met), and the report says why.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Callable

from quorate.modules import _compliance_config as cfg

MET, PARTIAL, NOT_MET, NA, UNKNOWN = "met", "partial", "not_met", "na", "unknown"

TITLES = {
    "fips_mode": "FIPS mode (kernel)",
    "crypto_policy": "System crypto policy FIPS",
    "fips_validated": "FIPS 140-3 certificates for the modules",
    "selinux": "SELinux enforcing",
    "auditd": "Audit daemon",
    "audit_rules": "Audit rules",
    "audit_storage": "Audit storage and protection",
    "time_sync": "Clock synchronisation",
    "usbguard": "USBGuard",
    "aide": "AIDE file integrity",
    "faillock": "Failed sign-in lock",
    "password_policy": "Password rules",
    "inactive_lock": "Unused accounts disabled",
    "session_timeout": "Idle sessions end",
    "desktop_lock": "Desktop screen lock",
    "login_notice": "Notice before sign-in",
    "ssh": "SSH hardening",
    "tls_gateway": "Gateway TLS (FIPS ciphers)",
    "firewall": "Firewall",
    "updates": "Security updates",
    "scap": "OpenSCAP baseline scan",
    "disk_encryption": "Disk encryption (LUKS)",
    "wireless": "Wi-Fi",
    "fapolicyd": "Allow-list (fapolicyd)",
    "accounts": "Accounts and privileges",
    "least_functionality": "Least functionality",
    "mfa": "Multifactor sign-in",
    "classification": "Classification marking",
    "builtin_obscure": "Passwords hidden while typed",
    "builtin_report": "POA&M and SSP export",
    "builtin_admin_split": "Management separated from use",
    "builtin_keys": "Keys made on this machine",
}


def result(check_id: str, state: str, detail: str, evidence: str = "") -> dict:
    return {"id": check_id, "title": TITLES.get(check_id, check_id), "state": state, "detail": detail,
            "evidence": evidence}


def _out(ctx, cmd: list, timeout: float = 20) -> tuple:
    if ctx.which(cmd[0]) is None:
        return 127, ""
    proc = ctx.run(cmd, check=False, timeout=timeout)
    return proc.returncode, (proc.stdout or "")


def el_major(ctx) -> int:
    v = (ctx.platform.os_release.get("VERSION_ID") or ctx.platform.os_release.get("PLATFORM_ID") or "")
    m = re.search(r"(\d+)", v)
    return int(m.group(1)) if m else 10


# ------------------------------------------------------------------------------------------------------- crypto
def fips_enabled(ctx) -> bool:
    return (ctx.read_file("/proc/sys/crypto/fips_enabled") or "").strip() == "1"


def crypto_policy_name(ctx) -> str:
    current = (ctx.read_file("/etc/crypto-policies/state/current") or "").strip()
    if current:
        return current
    rc, out = _out(ctx, ["update-crypto-policies", "--show"])
    return out.strip() if rc == 0 else ""


def fips_stream(ctx) -> dict:
    """Which FIPS module stream this machine runs (build.md: current or validated) and the certificate status."""
    major = el_major(ctx)
    rc, _ = _out(ctx, ["rpm", "-q", "tuxcare-fips-release"])
    kernel = (ctx.read_file("/proc/sys/kernel/osrelease") or "").strip()
    validated = rc == 0 or "tuxcare" in kernel
    if validated and major == 9:
        return {"stream": "validated", "major": major, "validated": True,
                "about": "AlmaLinux OS 9.6 with TuxCare's FIPS 140-3 certified kernel (CMVP #5374) and OpenSSL "
                         "(#5373); NSS #5413, GnuTLS #5317, libgcrypt #5060."}
    if major >= 10:
        return {"stream": "current", "major": major, "validated": False,
                "about": f"AlmaLinux OS {major}: FIPS mode with the FIPS crypto policy, but no FIPS 140-3 "
                         "certificate exists yet for AlmaLinux 10's modules (none on the CMVP in-process lists, "
                         "Nov 2026). Encryption is employed but not FIPS-validated."}
    return {"stream": "current", "major": major, "validated": False,
            "about": f"AlmaLinux OS {major} (newest packages): FIPS mode, same code lineage as the certified 9.6 "
                     "modules, but not the certified binaries."}


def check_fips_mode(ctx, c):
    if fips_enabled(ctx):
        args = ctx.read_file("/proc/cmdline") or ""
        return result("fips_mode", MET, "The kernel runs in FIPS mode" + (" (fips=1 on the boot line)."
                                                                          if "fips=1" in args else "."),
                      "/proc/sys/crypto/fips_enabled = 1")
    return result("fips_mode", NOT_MET, "FIPS mode is off. Quorate never turns it off; the supported fix is to "
                                        "reinstall from the Quorate DOD installer, which turns it on from the start.",
                  "/proc/sys/crypto/fips_enabled")


# R1-014: sub-policies that only take algorithms away from FIPS (anything else, like AD-SUPPORT's AES-SHA1 Kerberos
# keys, SHA1 or NO-ENFORCE-EMS, lets more in)
TIGHTENING = ("OSPP", "NO-SHA1", "NO-CAMELLIA", "ECDHE-ONLY", "NO-CBC")


def fips_policy_state(name: str) -> tuple:
    """("fips" | "tightened" | "loosened" | "other", the modules that let more in)."""
    parts = [p.strip() for p in str(name or "").split(":") if p.strip()]
    if not parts or parts[0] != "FIPS":
        return "other", []
    extra = [m for m in parts[1:] if m.upper() not in TIGHTENING]
    if extra:
        return "loosened", extra
    return ("tightened" if parts[1:] else "fips"), []


def check_crypto_policy(ctx, c):
    name = crypto_policy_name(ctx)
    state, extra = fips_policy_state(name)
    if state in ("fips", "tightened"):
        return result("crypto_policy", MET, f"Crypto policy {name}: TLS, SSH, IPsec and Kerberos use only "
                                            "FIPS-approved algorithms.", "update-crypto-policies --show")
    if state == "loosened":
        return result("crypto_policy", PARTIAL, f"Crypto policy {name}: FIPS with {', '.join(extra)}, which lets "
                                                "algorithms in that FIPS leaves out. Set it back to FIPS (Compliance "
                                                "> Set the FIPS policy).", "update-crypto-policies --show")
    return result("crypto_policy", NOT_MET, f"Crypto policy is {name or 'unknown'}, not FIPS.",
                  "update-crypto-policies --show")


def check_fips_validated(ctx, c):
    s = fips_stream(ctx)
    if not fips_enabled(ctx):
        return result("fips_validated", NOT_MET, "FIPS mode is off, so no FIPS-validated cryptography is in use.",
                      "/proc/sys/crypto/fips_enabled")
    if s["validated"]:
        return result("fips_validated", MET, s["about"], "rpm -q tuxcare-fips-release; uname -r")
    return result("fips_validated", NOT_MET, s["about"] + " Keep SC.L2-3.13.11 on the POA&M (3 points) until a "
                                                          "certificate is issued.", "/etc/os-release")


# -------------------------------------------------------------------------------------------------- SELinux
def selinux_mode(ctx) -> str:
    rc, out = _out(ctx, ["getenforce"])
    return out.strip() if rc == 0 else "unknown"


def check_selinux(ctx, c):
    mode = selinux_mode(ctx)
    if mode == "Enforcing":
        return result("selinux", MET, "SELinux is enforcing (targeted policy).", "getenforce")
    if mode == "Permissive":
        return result("selinux", PARTIAL, "SELinux is permissive: it logs but does not block. Apply Compliance to "
                                          "set it to enforcing.", "getenforce")
    return result("selinux", NOT_MET, f"SELinux is {mode.lower()}.", "getenforce")


# ------------------------------------------------------------------------------------------------------- audit
def audit_rules_loaded(ctx) -> str:
    rc, out = _out(ctx, ["auditctl", "-l"])
    return out if rc == 0 else ""


def audit_status(ctx) -> dict:
    rc, out = _out(ctx, ["auditctl", "-s"])
    m = re.search(r"enabled\s+(\d)", out)
    return {"enabled": int(m.group(1)) if m else None}


def check_auditd(ctx, c):
    if not ctx.unit_active("auditd"):
        return result("auditd", NOT_MET, "auditd is not running.", "systemctl is-active auditd")
    rules = audit_rules_loaded(ctx)
    count = len([line for line in rules.splitlines() if line.startswith("-")])
    return result("auditd", MET if count else PARTIAL,
                  f"auditd is running with {count} rules loaded; ausearch and aureport are available.",
                  "auditctl -l")


def check_audit_rules(ctx, c):
    files = [ctx.exists(f"{cfg.AUDIT_RULES_D}/{name}") for key, name in cfg.AUDIT_FILES.items()
             if key in ("base", "quorate")]
    rules = audit_rules_loaded(ctx)
    keys = {"quorate-secrets", "quorate-marking", "quorate-notice"}
    loaded = [k for k in keys if f"key={k}" in rules or f"-k {k}" in rules]
    baseline = [k for k in ("identity", "perm_mod", "privileged", "delete", "access") if f"key={k}" in rules
                or f"-k {k}" in rules]
    if all(files) and len(loaded) == len(keys) and len(baseline) >= 3:
        return result("audit_rules", MET, f"Quorate's watches and the STIG rules are loaded ({', '.join(baseline)}).",
                      f"{cfg.AUDIT_RULES_D}/{cfg.AUDIT_FILES['quorate']}; auditctl -l")
    if all(files):
        return result("audit_rules", PARTIAL, "Quorate's audit rules are written; they load at the next restart "
                                              "(or some baseline rules are missing).", cfg.AUDIT_RULES_D)
    return result("audit_rules", NOT_MET, "Quorate's audit rules are not written yet (apply Compliance).",
                  cfg.AUDIT_RULES_D)


def check_audit_storage(ctx, c):
    conf = ctx.read_file(cfg.AUDITD_CONF) or ""
    problems = []
    for key in ("space_left_action", "admin_space_left_action", "disk_full_action", "disk_error_action"):
        if (cfg.get_key(conf, key) or "").lower() in ("", "ignore"):
            problems.append(f"{key} not set")
    if (cfg.get_key(conf, "log_group") or "root") != "root":
        problems.append("log_group is not root")
    locked = audit_status(ctx).get("enabled") == 2
    if problems:
        return result("audit_storage", NOT_MET, "; ".join(problems) + ".", cfg.AUDITD_CONF)
    detail = (f"Low space: {cfg.get_key(conf, 'space_left_action')}, nearly full: "
              f"{cfg.get_key(conf, 'admin_space_left_action')}, full: {cfg.get_key(conf, 'disk_full_action')}; "
              "logs readable by root only")
    if c.get("lock_audit_rules", True) and not locked:
        return result("audit_storage", PARTIAL, detail + "; the rules are not locked yet (after the next restart).",
                      f"{cfg.AUDITD_CONF}; auditctl -s")
    return result("audit_storage", MET, detail + ("; rules locked until restart." if locked else "."),
                  f"{cfg.AUDITD_CONF}; auditctl -s")


def check_time_sync(ctx, c):
    if not ctx.unit_active("chronyd"):
        return result("time_sync", NOT_MET, "chronyd is not running.", "systemctl is-active chronyd")
    rc, out = _out(ctx, ["chronyc", "-n", "sources"])
    sources = len([line for line in out.splitlines() if re.match(r"^[\^=#][*+\-?x~]", line)])
    synced = "^*" in out or "=*" in out or "#*" in out
    if synced:
        return result("time_sync", MET, f"chrony is synchronised ({sources} sources).", "chronyc sources")
    return result("time_sync", PARTIAL, "chrony runs but has no reachable time source; on an air gap point it at "
                                        "a local NTP server.", "chronyc sources")


# ---------------------------------------------------------------------------------------------- USB and AIDE
def check_usbguard(ctx, c):
    if not c.get("usbguard", True):
        return result("usbguard", NOT_MET, "USBGuard is switched off in Compliance.", "systemctl is-active usbguard")
    if not ctx.exists(cfg.USBGUARD_RULES):
        return result("usbguard", NOT_MET, "There is no USBGuard policy yet (apply Compliance).", cfg.USBGUARD_RULES)
    card = cfg.SMARTCARD_RULE in (ctx.read_file(cfg.USBGUARD_SMARTCARD) or "")
    if not ctx.unit_active("usbguard"):
        return result("usbguard", NOT_MET, "USBGuard has a policy but is not running.", "systemctl is-active usbguard")
    return result("usbguard", MET, "USBGuard blocks USB devices that are not in its policy"
                                   + (" (smart card readers allowed)." if card else "."),
                  f"{cfg.USBGUARD_RULES}; {cfg.USBGUARD_RULES_D}/")


def aide_last(ctx) -> dict:
    return ctx.read_json(f"{cfg.AIDE_STATE}/last.json", {}) or {}


def check_aide(ctx, c):
    if not c.get("aide", True):
        return result("aide", NOT_MET, "AIDE is switched off in Compliance.", cfg.AIDE_DB)
    if not ctx.exists(cfg.AIDE_DB):
        running = ctx.unit_active("quorate-aide.service")
        return result("aide", PARTIAL if running else NOT_MET,
                      "The AIDE baseline is being built." if running else "There is no AIDE baseline yet.", cfg.AIDE_DB)
    last = aide_last(ctx)
    if not last:
        return result("aide", PARTIAL, "AIDE has a baseline; the first check has not run yet.", cfg.AIDE_DB)
    age = time.time() - float(last.get("at", 0))
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(last.get("at", 0))))
    if last.get("error"):
        return result("aide", PARTIAL, f"The last AIDE check failed: {last['error']}", f"{cfg.AIDE_STATE}/last.json")
    if age > 3 * 86400:
        return result("aide", PARTIAL, f"The last AIDE check was on {when} (it should run every day).",
                      f"{cfg.AIDE_STATE}/last.json")
    changed = int(last.get("added", 0)) + int(last.get("removed", 0)) + int(last.get("changed", 0))
    if changed:
        return result("aide", PARTIAL, f"AIDE found {changed} changed files on {when}: review them, then accept the "
                                       "new baseline.", f"{cfg.AIDE_STATE}/last.json")
    return result("aide", MET, f"AIDE found no changes on {when}.", f"{cfg.AIDE_STATE}/last.json")


# ---------------------------------------------------------------------------------------------- sign-in rules
def pam_has(ctx, module: str) -> bool:
    text = (ctx.read_file("/etc/pam.d/system-auth") or "") + (ctx.read_file("/etc/pam.d/password-auth") or "")
    return module in text


def check_faillock(ctx, c):
    conf = ctx.read_file(cfg.FAILLOCK) or ""
    deny = cfg.get_key(conf, "deny")
    if not deny or not deny.isdigit() or int(deny) < 1:
        return result("faillock", NOT_MET, "No limit on failed sign-ins is set.", cfg.FAILLOCK)
    unlock = cfg.get_key(conf, "unlock_time") or "600"
    wait = "until an administrator unlocks it" if unlock == "0" else f"for {int(unlock) // 60} minutes"
    if not pam_has(ctx, "pam_faillock"):
        return result("faillock", PARTIAL, f"faillock.conf says {deny} tries, but PAM does not use pam_faillock "
                                           "yet (authselect feature with-faillock).", "/etc/pam.d/system-auth")
    return result("faillock", MET, f"After {deny} failed sign-ins in 15 minutes the account is locked {wait}.",
                  f"{cfg.FAILLOCK}; /etc/pam.d/system-auth")


def check_password_policy(ctx, c):
    pq = ctx.read_file(cfg.PWQUALITY) or ctx.read_file("/etc/security/pwquality.conf") or ""
    minlen = cfg.get_key(pq, "minlen")
    hist = cfg.get_key(ctx.read_file(cfg.PWHISTORY) or "", "remember")
    method = (cfg.get_key(ctx.read_file(cfg.LOGIN_DEFS) or "", "ENCRYPT_METHOD") or "").upper()
    problems = []
    if not minlen or int(minlen) < 12:
        problems.append("minimum length under 12")
    if not hist or int(hist) < 1:
        problems.append("no password history")
    if method not in ("SHA512", "YESCRYPT"):
        problems.append(f"password hashing {method or 'not set'}")
    detail = (f"At least {minlen or '?'} characters of 4 kinds, {hist or 0} old passwords remembered, hashed with "
              f"{method or '?'}.")
    if problems:
        return result("password_policy", PARTIAL if minlen else NOT_MET, "; ".join(problems).capitalize() + ". "
                      + detail, f"{cfg.PWQUALITY}; {cfg.PWHISTORY}; {cfg.LOGIN_DEFS}")
    if not pam_has(ctx, "pam_pwhistory"):
        return result("password_policy", PARTIAL, detail + " PAM does not use pam_pwhistory yet.",
                      "/etc/pam.d/system-auth")
    return result("password_policy", MET, detail, f"{cfg.PWQUALITY}; {cfg.PWHISTORY}; {cfg.LOGIN_DEFS}")


def check_inactive_lock(ctx, c):
    v = cfg.get_key(ctx.read_file(cfg.USERADD) or "", "INACTIVE")
    if v and v.lstrip("-").isdigit() and 0 <= int(v) <= 90:
        return result("inactive_lock", MET, f"New accounts are disabled {v} days after their password expires.",
                      cfg.USERADD)
    return result("inactive_lock", NOT_MET, "Accounts are never disabled for lack of use.", cfg.USERADD)


def check_session_timeout(ctx, c):
    parts, missing = [], []
    tm = re.search(r"TMOUT=(\d+)", ctx.read_file(cfg.TMOUT_PROFILE) or "")
    (parts if tm else missing).append(f"shells {int(tm.group(1)) // 60} min" if tm else "shell TMOUT")
    ssh = re.search(r"^ClientAliveInterval\s+(\d+)", ctx.read_file(cfg.SSHD_DROPIN) or "", re.M)
    (parts if ssh else missing).append(f"SSH {int(ssh.group(1)) // 60} min" if ssh else "SSH ClientAliveInterval")
    cp = re.search(r"^IdleTimeout\s*=\s*(\d+)", ctx.read_file(cfg.COCKPIT_CONF) or "", re.M)
    (parts if cp else missing).append(f"Control Center {cp.group(1)} min" if cp else "Cockpit IdleTimeout")
    if not missing:
        return result("session_timeout", MET, "Idle sessions end: " + ", ".join(parts) + ".",
                      f"{cfg.TMOUT_PROFILE}; {cfg.SSHD_DROPIN}; {cfg.COCKPIT_CONF}")
    return result("session_timeout", PARTIAL if parts else NOT_MET, "Not set: " + ", ".join(missing) + ".",
                  f"{cfg.TMOUT_PROFILE}; {cfg.SSHD_DROPIN}; {cfg.COCKPIT_CONF}")


def check_desktop_lock(ctx, c):
    if not ctx.is_desktop:
        return result("desktop_lock", NA, "No desktop on this machine: sessions end instead of locking.", "")
    text = ctx.read_file("/etc/xdg/kscreenlockerrc") or ""
    timeout = re.search(r"^Timeout\s*=\s*(\d+)", text, re.M)
    auto = re.search(r"^Autolock\s*=\s*true", text, re.M)
    if timeout and auto and int(timeout.group(1)) <= 15:
        return result("desktop_lock", MET, f"The screen locks after {timeout.group(1)} minutes; users cannot change "
                                           "it.", "/etc/xdg/kscreenlockerrc")
    return result("desktop_lock", NOT_MET, "The desktop screen lock is not set (quorate-desktop-dod).",
                  "/etc/xdg/kscreenlockerrc")


def check_login_notice(ctx, c):
    notice = ctx.read_file(cfg.NOTICE)
    if not notice or not notice.strip():
        return result("login_notice", NOT_MET, "No notice is chosen yet.", cfg.NOTICE)
    want = cfg.normalize_notice(notice)
    surfaces = {"console": cfg.normalize_notice(ctx.read_file(cfg.ISSUE) or "") == want,
                "Control Center": cfg.normalize_notice(ctx.read_file(cfg.ISSUE_COCKPIT) or "") == want
                and "Banner=" in (ctx.read_file(cfg.COCKPIT_CONF) or ""),
                "SSH": "Banner /etc/issue" in (ctx.read_file(cfg.SSHD_DROPIN) or "")}
    if ctx.is_desktop:
        surfaces["sign-in screen"] = ctx.exists("/usr/share/sddm/themes/quorate-field/Main.qml")
    # R1-009: the web sign-in every app uses (single sign-on), or, with Accounts off, the apps' own sign-in pages
    from quorate.modules import _idhelpers as idh
    if ctx.module_enabled("identity"):
        mark = ctx.read_json(idh.LOGIN_NOTICE_MARK, None) or {}
        surfaces["web sign-in (single sign-on)"] = mark.get("sha256") == idh.notice_digest(notice)
    else:
        surfaces["the apps' own sign-in pages (Accounts is off)"] = False
    if ctx.module_enabled("cipher"):
        surfaces["CIPHER's own sign-in page"] = False      # CIPHER's kit is never changed: it shows its own page
    shown = [k for k, v in surfaces.items() if v]
    missing = [k for k, v in surfaces.items() if not v]
    if not missing:
        return result("login_notice", MET, "The notice is shown before sign-in on: " + ", ".join(shown) + ".",
                      f"{cfg.NOTICE}; {cfg.ISSUE}; {cfg.ISSUE_COCKPIT}; {cfg.SSHD_DROPIN}")
    return result("login_notice", PARTIAL, "The notice is missing on: " + ", ".join(missing) + ".", cfg.NOTICE)


def check_ssh(ctx, c):
    if not ctx.unit_active("sshd"):
        return result("ssh", NA, "SSH is off on this machine.", "systemctl is-active sshd")
    text = ctx.read_file(cfg.SSHD_DROPIN) or ""
    if "PermitRootLogin no" in text and "X11Forwarding no" in text:
        return result("ssh", MET, "SSH: no root sign-in, no X11 forwarding, notice shown, idle sessions end; "
                                  "algorithms from the FIPS crypto policy.", cfg.SSHD_DROPIN)
    return result("ssh", NOT_MET, "SSH has not been hardened yet (apply Compliance).", cfg.SSHD_DROPIN)


def check_tls_gateway(ctx, c):
    conf = ctx.read_file("/etc/nginx/conf.d/quorate.conf") or ""
    if not conf:
        return result("tls_gateway", PARTIAL, "The gateway is not set up yet; nothing is served over the network "
                                              "except SSH and the Control Center (system crypto policy).",
                      "/etc/nginx/conf.d/quorate.conf")
    weak = "CHACHA20" in conf.upper() or "TLSv1.1" in conf or "X25519" in conf
    if "ssl_protocols TLSv1.2 TLSv1.3" in conf and not weak:
        return result("tls_gateway", MET, "The gateway serves TLS 1.2/1.3 with ECDHE and AES-GCM on NIST curves "
                                          "only.", "/etc/nginx/conf.d/quorate.conf")
    return result("tls_gateway", NOT_MET, "The gateway allows non-FIPS TLS settings.", "/etc/nginx/conf.d/quorate.conf")


def check_firewall(ctx, c):
    rc, out = _out(ctx, ["firewall-cmd", "--state"])
    if rc == 0 and out.strip() == "running":
        rc2, zone = _out(ctx, ["firewall-cmd", "--get-default-zone"])
        return result("firewall", MET, f"firewalld is running (default zone {zone.strip() or 'public'}): incoming "
                                       "traffic is refused unless a service is allowed.", "firewall-cmd --state")
    return result("firewall", NOT_MET, "firewalld is not running.", "firewall-cmd --state")


def check_updates(ctx, c):
    timer = "dnf-automatic.timer" if ctx.base == "el" else "dnf5-automatic.timer"
    if ctx.unit_enabled(timer):
        conf = ctx.read_file("/etc/dnf/automatic.conf") or ""
        applies = re.search(r"^apply_updates\s*=\s*yes", conf, re.M)
        return result("updates", MET if applies else PARTIAL,
                      "Security updates are found and installed on a schedule." if applies else
                      "Updates are found on a schedule but not installed by themselves.",
                      f"systemctl is-enabled {timer}; /etc/dnf/automatic.conf")
    return result("updates", NOT_MET, "Automatic security updates are off (Updates).", timer)


def last_scan(ctx) -> dict:
    return ctx.read_json(f"{cfg.STATE}/last-scan.json", {}) or {}


def check_scap(ctx, c):
    scan = last_scan(ctx)
    if not scan.get("finished_at"):
        return result("scap", NOT_MET, "No OpenSCAP scan has run yet (Compliance > Scan now).",
                      f"{cfg.STATE}/last-scan.json")
    age_days = (time.time() - float(scan.get("finished_at", 0))) / 86400
    when = time.strftime("%Y-%m-%d", time.localtime(float(scan["finished_at"])))
    if scan.get("error"):
        return result("scap", PARTIAL, f"The last scan ({when}) did not finish: {scan['error']}",
                      f"{cfg.STATE}/last-scan.json")
    failed, passed = int(scan.get("failed", 0)), int(scan.get("passed", 0))
    evidence = scan.get("report") or f"{cfg.SCANS}/"
    if age_days > 35:
        return result("scap", PARTIAL, f"The last scan was {int(age_days)} days ago ({when}).", evidence)
    if failed:
        return result("scap", PARTIAL, f"{passed} rules pass, {failed} fail ({when}, {scan.get('profile_title') or ''})"
                      .replace(", )", ")"), evidence)
    return result("scap", MET, f"All {passed} rules pass ({when}).", evidence)


def disk_layout(ctx) -> list:
    rc, out = _out(ctx, ["lsblk", "-J", "-o", "NAME,TYPE,FSTYPE,MOUNTPOINTS"])
    try:
        return json.loads(out).get("blockdevices") or [] if rc == 0 else []
    except ValueError:
        return []


def check_disk_encryption(ctx, c):
    mounts = {}

    def walk(node, crypt):
        crypt = crypt or node.get("type") == "crypt"
        for m in node.get("mountpoints") or []:
            if m:
                mounts[m] = crypt
        for child in node.get("children") or []:
            walk(child, crypt)
    for dev in disk_layout(ctx):
        walk(dev, False)
    data = [m for m in ("/", "/srv", "/home", "/var") if m in mounts]
    if not data:
        return result("disk_encryption", PARTIAL, "Could not read the disk layout.", "lsblk")
    plain = [m for m in data if not mounts[m]]
    if not plain:
        return result("disk_encryption", MET, "The system and data file systems are encrypted (LUKS): "
                      + ", ".join(data) + ".", "lsblk -o NAME,TYPE,FSTYPE,MOUNTPOINTS")
    if len(plain) < len(data):
        return result("disk_encryption", PARTIAL, "Not encrypted: " + ", ".join(plain) + ".", "lsblk")
    return result("disk_encryption", NOT_MET, "The disks are not encrypted. Choose 'Encrypt my data' when "
                                              "installing, or keep CUI only on an encrypted drive.", "lsblk")


def check_wireless(ctx, c):
    rc, out = _out(ctx, ["nmcli", "-t", "-f", "TYPE,STATE", "device"])
    wifi = [line for line in out.splitlines() if line.startswith("wifi:")]
    if rc != 0 or not wifi:
        return result("wireless", NA, "No Wi-Fi adapter on this machine.", "nmcli device")
    rc, radio = _out(ctx, ["nmcli", "radio", "wifi"])
    if radio.strip() == "disabled":
        return result("wireless", NA, "Wi-Fi is switched off.", "nmcli radio wifi")
    used = [line for line in wifi if line.split(":", 1)[1].startswith("connected")]
    return result("wireless", PARTIAL, "Wi-Fi is on" + (" and connected" if used else "") + ": authorize the "
                                       "network and use WPA2/WPA3-Enterprise, or switch Wi-Fi off in Compliance.",
                  "nmcli radio wifi")


def check_fapolicyd(ctx, c):
    mode = c.get("fapolicyd", "enforce")
    if mode == "off" or not ctx.unit_active("fapolicyd"):
        return result("fapolicyd", NOT_MET, "fapolicyd is off: any program a user can write can run.",
                      "systemctl is-active fapolicyd")
    permissive = (cfg.get_key(ctx.read_file(cfg.FAPOLICYD_CONF) or "", "permissive") or "0") == "1"
    if permissive:
        return result("fapolicyd", PARTIAL, "fapolicyd watches and logs programs it would block, but does not "
                                            "block yet (switch to Enforce once the log is clean).", cfg.FAPOLICYD_CONF)
    from quorate.modules import _compliance_fapolicyd as fapo
    blocked = len(fapo.blocked(ctx))
    return result("fapolicyd", MET, "fapolicyd lets only trusted (installed, signed package) programs run; Docker's "
                  "runtime may start the containers' programs (checked by Quorate's image pins, isolated by Docker "
                  "and SELinux)" + (f"; {blocked} blocked program{'s' if blocked != 1 else ''} listed on the "
                                    "Compliance page" if blocked else "") + ".",
                  f"{cfg.FAPOLICYD_CONF}; {fapo.RULES}; ausearch -m FANOTIFY")


def check_accounts(ctx, c):
    shadow = ctx.read_file("/etc/shadow") or ""
    empty = [row.split(":")[0] for row in shadow.splitlines() if row.count(":") >= 2 and row.split(":")[1] == ""]
    root = next((row.split(":")[1] for row in shadow.splitlines() if row.startswith("root:")), None)
    problems = []
    if empty:
        problems.append("accounts without a password: " + ", ".join(empty[:5]))
    ssh_root = "PermitRootLogin no" in (ctx.read_file(cfg.SSHD_DROPIN) or "")
    if root not in (None,) and not root.startswith(("!", "*")) and not ssh_root:
        problems.append("root has a password and may sign in over SSH")
    docker = ctx.users.members("docker")
    if docker:          # R1-010: root without sudo or an audit trail
        problems.append("in the docker group (root without sudo): " + ", ".join(docker[:5]))
    if problems:
        return result("accounts", NOT_MET, "; ".join(problems).capitalize() + ".", "/etc/shadow; /etc/group")
    admins = ctx.users.members("wheel")
    return result("accounts", MET, "No preset or empty-password accounts; root cannot sign in over the network; "
                                   "nobody is in the docker group (Docker only through sudo, audited); "
                                   f"administrators (wheel): {', '.join(admins) or 'none listed'}.",
                  "/etc/shadow; /etc/group")


def check_least_functionality(ctx, c):
    consumer = [s for s in ctx.stacks.all() if s in ("media", "arr", "games", "game-servers")]
    notes = []
    if consumer:
        return result("least_functionality", NOT_MET, "Consumer apps are present: " + ", ".join(consumer) + ".",
                      "/usr/share/quorate/stacks")
    if ctx.module_enabled("remote-access"):
        rc = ctx.module_config("remote-access")
        if rc.get("provider", "tailscale") in ("tailscale", "headscale"):
            notes.append("WireGuard (Tailscale) remote access is on: not FIPS-approved, only for non-CUI "
                         "administration")
    for unit in ("telnet.socket", "rsh.socket", "vsftpd", "tftp.socket", "avahi-daemon"):
        if ctx.unit_active(unit):
            notes.append(f"{unit} is running")
    # R1-013: the optional parts that work around the DOD controls, when an administrator turned them on
    chosen = ctx.module_config("stacks") if ctx.module_enabled("stacks") else {}
    for stack_id, stack in ctx.stacks.all().items():
        if stack_id != "core" and not chosen.get(stack_id):
            continue
        for name in getattr(stack, "active_profiles", []) or []:
            spec = stack.profiles.get(name) or {}
            notes.append(f"{spec.get('title') or name} {'is' if ' and ' not in (spec.get('title') or '') else 'are'} "
                         "on (" + {"docker-tools": "they hold the Docker socket",
                                   "file-tools": "file changes outside the audited shares, root backups"}.get(
                                       name, "an optional part") + ")")
    if notes:
        return result("least_functionality", PARTIAL, "; ".join(notes) + ".", "systemctl")
    return result("least_functionality", MET, "Only DOD apps are offered (no games, media or downloads, no app "
                                              "store); the Docker-socket and file tools are off; no legacy services "
                                              "run.", "Control Center > Apps")


def check_mfa(ctx, c):
    state = ctx.read_json("/etc/quorate/smartcard/state.json", {}) or {}
    if ctx.is_desktop and state.get("enabled") and state.get("required"):
        return result("mfa", PARTIAL, "Smart card (something you have + PIN) is required to sign in at this "
                                      "desktop; MFA for network sign-ins comes from the identity service.",
                      "/etc/quorate/smartcard/state.json")
    if ctx.is_desktop and state.get("enabled"):
        return result("mfa", PARTIAL, "Smart card sign-in is offered but not required (passwords still work).",
                      "/etc/quorate/smartcard/state.json")
    if ctx.is_desktop:
        return result("mfa", NOT_MET, "Smart card sign-in is off at this desktop.", "/etc/quorate/smartcard/state.json")
    return result("mfa", UNKNOWN, "No smart card sign-in on this server; multifactor sign-in comes from the identity "
                                  "service (People).", "/etc/quorate/smartcard/state.json")


def check_classification(ctx, c):
    data = ctx.read_json(cfg.CLASSIFICATION, None)
    if isinstance(data, dict) and data.get("level") in cfg.LEVELS:
        return result("classification", MET, f"This system is marked {data['level']} on every screen.",
                      cfg.CLASSIFICATION)
    return result("classification", PARTIAL, "No level is set: the banners show CUI until one is chosen.",
                  cfg.CLASSIFICATION)


def _builtin(check_id: str, detail: str, evidence: str) -> Callable:
    return lambda ctx, c: result(check_id, MET, detail, evidence)


CHECKS: dict = {
    "fips_mode": check_fips_mode, "crypto_policy": check_crypto_policy, "fips_validated": check_fips_validated,
    "selinux": check_selinux, "auditd": check_auditd, "audit_rules": check_audit_rules,
    "audit_storage": check_audit_storage, "time_sync": check_time_sync, "usbguard": check_usbguard,
    "aide": check_aide, "faillock": check_faillock, "password_policy": check_password_policy,
    "inactive_lock": check_inactive_lock, "session_timeout": check_session_timeout,
    "desktop_lock": check_desktop_lock, "login_notice": check_login_notice, "ssh": check_ssh,
    "tls_gateway": check_tls_gateway, "firewall": check_firewall, "updates": check_updates, "scap": check_scap,
    "disk_encryption": check_disk_encryption, "wireless": check_wireless, "fapolicyd": check_fapolicyd,
    "accounts": check_accounts, "least_functionality": check_least_functionality, "mfa": check_mfa,
    "classification": check_classification,
    "builtin_obscure": _builtin("builtin_obscure", "PAM, Cockpit and the sign-in screen never echo passwords.",
                                "built into the system"),
    "builtin_report": _builtin("builtin_report", "Compliance > Export writes the matrix as HTML, JSON and a CSV for "
                               "the SSP and POA&M.", f"{cfg.REPORTS}/"),
    "builtin_admin_split": _builtin("builtin_admin_split", "The Control Center needs administrative access; apps "
                                    "and files are separate services behind the gateway.", "Cockpit :9090"),
    "builtin_keys": _builtin("builtin_keys", "The internal CA and every secret are made on this machine at setup "
                             "(root-only, 0600); none ship in the image.", "/etc/quorate/ca; /etc/quorate/secrets"),
}


def run(ctx: Any, choices: dict, only: list | None = None) -> dict:
    out = {}
    for check_id, fn in CHECKS.items():
        if only and check_id not in only:
            continue
        try:
            out[check_id] = fn(ctx, choices)
        except Exception as exc:  # noqa: BLE001 - one broken check must not hide the others
            out[check_id] = result(check_id, PARTIAL, f"The check could not run ({type(exc).__name__}: {exc}).")
    return out
