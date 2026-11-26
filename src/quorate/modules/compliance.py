"""DOD compliance (S4): FIPS and SELinux state, the OpenSCAP baseline (DISA STIG for AlmaLinux OS 10, tailored),
audit, USBGuard, AIDE, fapolicyd, sign-in and session rules, the notice before sign-in, the classification level,
and the NIST SP 800-171 Rev. 2 control matrix with its exported evidence report.

Quorate helps meet NIST SP 800-171 / CMMC Level 2 requirements and says which ones are the organisation's. It never
claims certification, never turns FIPS mode off, and is not accredited for classified information.
Decisions and sources: docs/decisions/compliance.md. Helpers: _compliance_catalog (the 110 requirements),
_compliance_checks (what is checked on this machine), _compliance_matrix (matrix and report), _compliance_config
(the files written).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

from quorate import paths
from quorate.module import Module, SetupError
from quorate.modules import _compliance_catalog as catalog
from quorate.modules import _compliance_checks as checks
from quorate.modules import _compliance_config as cfg
from quorate.modules import _compliance_fapolicyd as fapo
from quorate.modules import _compliance_matrix as matrix
from quorate.modules import _compliance_notices as notices
from quorate.platform import DOD
from quorate.schema import field, info, option, validate, warning

KEEP_SCANS = 12
CLAIMS_CACHE = f"{cfg.STATE}/claims.json"
PROFILES_CACHE = f"{cfg.STATE}/profiles.json"


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


class AllowList:
    """ctx.provider("allowlist") on DOD editions: other modules say which folders hold scripts Quorate put on the
    machine and runs on the host (CIPHER's kit scripts): allow_folder(ctx, name, paths); trust(ctx, name, paths)
    trusts single files by checksum. Harmless without fapolicyd."""

    def allow_folder(self, ctx, name: str, paths: list[str]) -> bool:
        return fapo.allow_folder(ctx, name, list(paths))

    def trust(self, ctx, name: str, paths: list[str]) -> bool:
        return fapo.trust(ctx, name, list(paths))


class Claims:
    """ctx.provider("claims"): the engine commits it at the end of every apply (R1-005), so the counts Home and the
    Compliance page show come from what the modules claim now, not from yesterday's upkeep."""

    def __init__(self, module: "Compliance", ctx: Any) -> None:
        self.module = module
        self.ctx = ctx

    def commit(self) -> bool:
        state = self.ctx.store.state("compliance")
        if not state.get("applied_at"):
            return False
        self.module.refresh_claims(self.ctx.scoped("compliance"))
        return True


class Compliance(Module):
    id = "compliance"
    title = "Compliance"
    summary = ("FIPS, the DISA STIG baseline, audit, USB control and file integrity for NIST SP 800-171 / CMMC "
               "Level 2, with an evidence report.")
    group = "Security"
    order = 80
    editions = DOD
    optional = False

    # ------------------------------------------------------------------------------------------------ helpers
    def content(self, ctx) -> str | None:
        """The SCAP Security Guide data stream for this EL (ssg-almalinux10-ds.xml on AlmaLinux 10)."""
        folder = ctx.path(cfg.SSG_DIR)
        os_id = (ctx.platform.os_release.get("ID") or "").lower()
        major = checks.el_major(ctx)
        names = {"almalinux": "almalinux", "rocky": "rl", "rhel": "rhel", "centos": "cs"}
        order = [names.get(os_id, "almalinux"), "almalinux", "rl", "rhel", "cs"]
        for name in order:
            if (folder / f"ssg-{name}{major}-ds.xml").is_file():
                return f"{cfg.SSG_DIR}/ssg-{name}{major}-ds.xml"
        found = sorted(folder.glob(f"ssg-*{major}-ds.xml")) if folder.is_dir() else []
        return f"{cfg.SSG_DIR}/{found[0].name}" if found else None

    def profiles(self, ctx, content: str | None) -> list:
        """The profile ids in the data stream (read once per file version, then cached)."""
        if not content:
            return []
        real = ctx.path(content)
        try:
            mtime = real.stat().st_mtime
        except OSError:
            return []
        cache = ctx.read_json(PROFILES_CACHE, {}) or {}
        if cache.get("content") == content and cache.get("mtime") == mtime:
            return list(cache.get("profiles") or [])
        found = []
        with open(real, "r", errors="replace") as fh:
            for line in fh:
                for m in re.finditer(r'<(?:xccdf-1\.2:)?Profile\s+id="([^"]+)"', line):
                    if m.group(1) not in found:
                        found.append(m.group(1))
        if not ctx.dry_run or ctx.exists(cfg.STATE):
            try:
                ctx.mkdir(cfg.STATE, 0o700)
                ctx.write_json(PROFILES_CACHE, {"content": content, "mtime": mtime, "profiles": found}, mode=0o600)
            except OSError:
                pass
        return found

    def notice_template(self, ctx, kind: str) -> str:
        text = ctx.read_file(f"{cfg.NOTICE_TEMPLATES}/{cfg.NOTICE_FILES.get(kind, '')}")
        return cfg.normalize_notice(text) if text and text.strip() else notices.TEMPLATES.get(kind, notices.CUI)

    def notice_kind(self, ctx, text: str) -> str:
        canon = re.sub(r"\s+", " ", text or "").strip()
        for kind in ("dod", "cui"):
            if re.sub(r"\s+", " ", self.notice_template(ctx, kind)).strip() == canon:
                return kind
        return "custom"

    def unit_state(self, ctx, unit: str) -> str:
        return (ctx.run(["systemctl", "is-active", unit], check=False, timeout=20).stdout or "").strip() or "unknown"

    def defaults(self, ctx) -> dict:
        return validate(self.schema(ctx), {})

    # ------------------------------------------------------------------------------------------------- schema
    def schema(self, ctx):
        content = self.content(ctx)
        available = self.profiles(ctx, content)
        base_options = [option("auto", "Automatic (DISA STIG)", help="The DoD baseline; the CUI profile does not "
                                                                         "exist for EL 10")]
        if any(p.endswith(("_stig", "_stig_gui")) for p in available) or not available:
            base_options.append(option("stig", "DISA STIG", help="DISA STIG for AlmaLinux OS"))
        if any(p.endswith("_cui") for p in available):
            base_options.append(option("cui", "CUI (NIST SP 800-171)", help="Only in EL 9 content"))
        if any("_cis" in p for p in available) or not available:
            base_options.append(option("cis", "CIS Level 2", help="CIS benchmark instead of the STIG"))
        return {"summary": self.summary, "fields": [
            warning(cfg.NOT_ACCREDITED, key="not_accredited", level="info"),
            field("level", "select", "Classification of this system", default="CUI",
                  options=[option("CUI", "CUI", help="Controlled Unclassified Information"),
                           option("UNCLASSIFIED", "UNCLASSIFIED", help="Unclassified information that is not CUI")],
                  help="Shown on the banner of every screen and on the Control Center sign-in page."),
            field("banner_text", "text", "Banner text (optional)", max_length=120, required=False,
                  placeholder="CUI//SP-PRVCY", help="Must start with the level. Leave empty for the level alone."),
            field("banner_bottom", "toggle", "Also show the banner at the bottom", default=False),
            field("notice", "select", "Notice before sign-in", default="cui",
                  options=[option("cui", "CUI system-use notice", help="For your own systems with CUI"),
                           option("dod", "DoD Notice and Consent Banner", help="For U.S. Government systems"),
                           option("custom", "Your own text", help="Edit it on the Compliance page")],
                  help="Shown at the console, SSH, the Control Center and the desktop sign-in."),
            field("baseline", "select", "Security baseline", default="auto", options=base_options,
                  help="OpenSCAP checks this baseline on a schedule; the report lists Quorate's deviations."),
            field("scan_schedule", "select", "Scan the baseline", default="weekly",
                  options=[option("daily", "Every day"), option("weekly", "Every week"),
                           option("monthly", "Every month")]),
            field("idle_minutes", "number", "End idle sessions after", default=10, min=5, max=60, unit="minutes",
                  help="Console, SSH and Control Center. DISA STIG: 10 minutes."),
            field("faillock_deny", "number", "Lock an account after failed sign-ins", default=3, min=3, max=10,
                  unit="tries", help="Within 15 minutes."),
            field("faillock_unlock_minutes", "number", "Unlock it again after", default=15, min=0, max=1440,
                  unit="minutes", help="0 keeps it locked until an administrator unlocks it (DISA STIG). Quorate's "
                                       "default unlocks after 15 minutes so nobody is locked out for good."),
            field("password_minlen", "number", "Shortest password", default=15, min=12, max=64, unit="characters"),
            field("password_remember", "number", "Old passwords that cannot be used again", default=5, min=5,
                  max=24),
            field("password_max_days", "number", "Passwords expire after", default=60, min=0, max=365, unit="days",
                  help="0 = never. DISA STIG: 60."),
            field("inactive_days", "number", "Disable accounts unused for", default=35, min=0, max=90, unit="days",
                  help="Counted from the password's expiry."),
            field("audit_full", "select", "When audit storage is nearly full", default="warn",
                  options=[option("warn", "Warn and keep running", help="Logged and shown as a problem here"),
                           option("stig", "Stop the system (DISA STIG)",
                                  help="Single-user mode when nearly full, halt when full: nothing is lost, but the "
                                       "machine stops")]),
            field("audit_keep", "select", "Old audit logs", default="rotate",
                  options=[option("rotate", "Keep the newest 20 x 32 MB"),
                           option("keep", "Keep all (watch the disk)")]),
            field("lock_audit_rules", "toggle", "Lock the audit rules until restart", default=True,
                  help="Nobody can change them while the system runs (3.3.8). Changes then need a restart."),
            field("log_server", "text", "Send logs to (optional)", required=False, placeholder="logs.example.mil:6514",
                  pattern=r"[A-Za-z0-9.-]+:\d{1,5}", error="Send logs to: write it as host:port",
                  help="Your log server, over TLS (its certificate must be trusted by this machine)."),
            field("usbguard", "toggle", "Control USB devices (USBGuard)", default=True,
                  help="Devices present now and smart card readers stay allowed; new devices need your OK."),
            field("usb_allow_hid", "toggle", "Allow any keyboard and mouse", default=False,
                  when={"key": "usbguard", "truthy": True},
                  help="Convenient, but a USB device can pretend to be a keyboard."),
            field("aide", "toggle", "Check system files every day (AIDE)", default=True),
            field("fapolicyd", "select", "Allow only installed programs to run (fapolicyd)", default="enforce",
                  options=[option("enforce", "Enforce: block everything else",
                                  help="Recommended. Quorate's programs, Docker and the apps keep running; anything "
                                       "blocked is listed on the Compliance page with a button to allow it."),
                           option("watch", "Watch: log what would be blocked"), option("off", "Off")]),
            field("wifi_off", "toggle", "Switch Wi-Fi off", default=False,
                  help="Do not turn it off if this machine reaches the network only by Wi-Fi."),
            info("FIPS mode stays on: Quorate never turns it off. AlmaLinux 10's modules are not FIPS 140-3 "
                 "validated yet, so 3.13.11 is reported as a POA&M item until they are.", key="fips_info"),
        ]}

    # ------------------------------------------------------------------------------------------------- status
    def claims(self, ctx) -> dict:
        return ctx.read_json(CLAIMS_CACHE, {}) or {}

    def current_matrix(self, ctx, results: dict | None = None, claims: dict | None = None) -> dict:
        config = {**self.defaults(ctx), **(ctx.config or {})}
        results = results if results is not None else checks.run(ctx, config)
        cache = claims if claims is not None else self.claims(ctx)
        scan = checks.last_scan(ctx)
        meta = {"version": self._version(), "edition_name": ctx.platform.edition_name, "os": ctx.platform.os_name,
                "classification": self.level(ctx), "scan": scan, "fips": checks.fips_stream(ctx),
                "deviations": self.deviations(ctx), "claims_from": cache.get("modules", []),
                "claims_at": cache.get("collected_at")}
        return matrix.build(ctx, results, cache.get("claims") or {}, meta)

    @staticmethod
    def _version() -> str:
        from quorate import __version__
        return __version__

    def deviations(self, ctx) -> dict:
        out = dict(cfg.DEVIATIONS)
        if ctx.is_desktop:
            out.update(cfg.DESKTOP_DEVIATIONS)
        return out

    def level(self, ctx) -> str:
        data = ctx.read_json(cfg.CLASSIFICATION, None)
        return data.get("level") if isinstance(data, dict) and data.get("level") in cfg.LEVELS else "CUI"

    def status(self, ctx):
        config = {**self.defaults(ctx), **(ctx.config or {})}
        results = checks.run(ctx, config)
        m = self.current_matrix(ctx, results)
        notice = ctx.read_file(cfg.NOTICE) or ""
        data = ctx.read_json(cfg.CLASSIFICATION, None)
        scan = checks.last_scan(ctx)
        stream = checks.fips_stream(ctx)
        return {
            "classification": self.level(ctx),
            "classification_set": isinstance(data, dict) and data.get("level") in cfg.LEVELS,
            "banner_text": (data or {}).get("text") if isinstance(data, dict) else None,
            "not_accredited": cfg.NOT_ACCREDITED,
            "consent_text": notice.strip() or None,
            "notice_kind": self.notice_kind(ctx, notice) if notice.strip() else None,
            "fips": checks.fips_enabled(ctx),
            "fips_state": {"enabled": checks.fips_enabled(ctx), "policy": checks.crypto_policy_name(ctx),
                           "stream": stream["stream"], "validated": stream["validated"], "about": stream["about"]},
            "selinux": checks.selinux_mode(ctx).lower(),
            "fapolicyd": fapo.public(ctx, config.get("fapolicyd", "enforce")),
            "blocked": fapo.public(ctx, config.get("fapolicyd", "enforce"))["blocked"],
            "controls": matrix.summary_only(m),
            "checks": list(results.values()),
            "baseline": {"content": ctx.config.get("content") if ctx.config else None,
                         "profile": (ctx.config or {}).get("profile"),
                         "profile_title": (ctx.config or {}).get("profile_title"),
                         "tailored": (ctx.config or {}).get("tailored_profile")},
            "last_scan": scan.get("finished_at") and time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                                   time.gmtime(float(scan["finished_at"]))),
            "scan": {k: scan.get(k) for k in ("finished_at", "passed", "failed", "score", "profile", "profile_title",
                                              "report", "error", "high")} if scan else None,
            "scan_running": self.unit_state(ctx, "quorate-compliance-scan.service") in ("active", "activating"),
            "fix_running": self.unit_state(ctx, "quorate-compliance-fix.service") in ("active", "activating"),
            "aide": checks.aide_last(ctx) or None,
            "aide_running": self.unit_state(ctx, "quorate-aide.service") in ("active", "activating"),
            "revision": catalog.REVISION,
            "revision_note": matrix.REVISION_NOTE,
            "fips_position": matrix.FIPS_POSITION,
            "disclaimer": matrix.DISCLAIMER,
        }

    def health(self, ctx):
        config = {**self.defaults(ctx), **(ctx.config or {})}
        results = checks.run(ctx, config)
        services = [{"name": "Audit (auditd)", "ok": results["auditd"]["state"] != "not_met",
                     "detail": results["auditd"]["detail"]}]
        if config.get("usbguard", True):
            services.append({"name": "USBGuard", "ok": results["usbguard"]["state"] == "met",
                             "detail": results["usbguard"]["detail"], "unit": "usbguard.service"})
        if config.get("fapolicyd", "enforce") != "off":
            fapo.refresh_blocked(ctx, permissive=config.get("fapolicyd") == "watch")   # every 2 minutes (Heal)
            services.append({"name": "fapolicyd", "ok": results["fapolicyd"]["state"] != "not_met",
                             "detail": results["fapolicyd"]["detail"], "unit": "fapolicyd.service"})
        problems = [r["detail"] for k, r in results.items() if r["state"] == "not_met"
                    and k in ("fips_mode", "selinux", "auditd", "audit_storage")]
        cache = self.claims(ctx)
        m = self.current_matrix(ctx, results, cache)
        return {"ok": not problems and all(s["ok"] for s in services), "detail": "; ".join(problems),
                "services": services,
                "public": {"classification": self.level(ctx), "controls": matrix.summary_only(m),
                           "fips": checks.fips_enabled(ctx), "last_scan": checks.last_scan(ctx).get("finished_at")}}

    def maintain(self, ctx):
        """Once a day: ask the other modules again what they cover (for the matrix shown in status)."""
        self.refresh_claims(ctx)

    def refresh_claims(self, ctx) -> dict:
        data = matrix.collect_claims(ctx)
        ctx.mkdir(cfg.STATE, 0o700)
        ctx.write_json(CLAIMS_CACHE, data, mode=0o600)
        return data

    # -------------------------------------------------------------------------------------------------- apply
    def apply(self, ctx, choices):
        self.apply_all(ctx, choices, installing=False)

    def apply_all(self, ctx, c: dict, installing: bool) -> None:
        ctx.mkdir(cfg.ETC, 0o755)
        for folder in (cfg.STATE, cfg.SCANS, cfg.REPORTS, cfg.AIDE_STATE):
            ctx.mkdir(folder, 0o700)
        self.apply_crypto(ctx, installing)
        self.apply_classification(ctx, c)
        notice = self.apply_notice(ctx, c)
        self.apply_signin(ctx, c, installing)
        self.apply_sessions(ctx, c, installing)
        self.apply_audit(ctx, c, installing)
        self.apply_usbguard(ctx, c, installing)
        self.apply_aide(ctx, c, installing)
        self.apply_fapolicyd(ctx, c, installing)
        if c.get("wifi_off"):
            ctx.run(["nmcli", "radio", "wifi", "off"], check=False)
            ctx.say("Wi-Fi is off")
        self.apply_scap(ctx, c, notice, installing)
        if not installing:
            ctx.run(["systemctl", "daemon-reload"], check=False)
        ctx.say("Compliance: the evidence report is in Compliance > Export (Quorate helps meet NIST SP 800-171; "
                "it does not make anyone CMMC certified)")

    def apply_crypto(self, ctx, installing: bool) -> None:
        if checks.fips_enabled(ctx):
            policy = checks.crypto_policy_name(ctx)
            if checks.fips_policy_state(policy)[0] not in ("fips", "tightened"):     # R1-014: no loosening modules
                ctx.run(["update-crypto-policies", "--set", "FIPS"], check=False, timeout=300)
                ctx.say(f"Crypto policy was {policy or 'unknown'}; set to FIPS (FIPS mode is on)")
            stream = checks.fips_stream(ctx)
            ctx.detail(f"FIPS mode on; {stream['about']}")
        else:
            ctx.warn("FIPS mode is OFF on this DOD system. Quorate does not switch it on after installation (RHEL 10 "
                     "no longer supports that, and keys made before stay non-FIPS); reinstall from the Quorate DOD "
                     "installer, which runs in FIPS mode from the start. 3.13.11 and 3.1.13 show as not met.")
        if installing:
            return
        mode = checks.selinux_mode(ctx)
        if mode == "Permissive":
            ctx.run(["setenforce", "1"], check=False)
            self.selinux_config(ctx)
            ctx.say("SELinux set to enforcing")
        elif mode not in ("Enforcing", "unknown"):
            ctx.warn("SELinux is disabled. Turning it on needs a full relabel and a restart: use Compliance > "
                     "SELinux > Turn on (the restart takes a while).")

    def selinux_config(self, ctx) -> None:
        text = ctx.read_file("/etc/selinux/config") or "SELINUX=enforcing\nSELINUXTYPE=targeted\n"
        ctx.write_file("/etc/selinux/config", cfg.set_keys(text, {"SELINUX": "enforcing"}, sep="="))

    def apply_classification(self, ctx, c: dict) -> None:
        try:
            level = cfg.check_level(c.get("level") or "CUI")
            text = cfg.check_banner_text(level, c.get("banner_text"))
        except ValueError as exc:
            raise SetupError(str(exc)) from None
        data = {"level": level, "bottom": bool(c.get("banner_bottom"))}
        if text:
            data["text"] = text
        ctx.write_json(cfg.CLASSIFICATION, data, mode=0o644, backup=True)
        css = ctx.read_file(f"{cfg.COCKPIT_BRANDING}/quorate-classification-{level}.css")
        if css:
            ctx.mkdir("/etc/cockpit/branding", 0o755)
            ctx.write_file(cfg.COCKPIT_CLASS_CSS, css, 0o644)
        else:
            ctx.detail("Cockpit branding is not installed: the sign-in page keeps its default marking (CUI)")
        ctx.say(f"Classification: {text or level} (Quorate is not accredited for classified information)")

    def apply_notice(self, ctx, c: dict) -> str:
        kind = c.get("notice") or "cui"
        current = ctx.read_file(cfg.NOTICE) or ""
        if kind == "custom":
            if not current.strip():
                raise SetupError("Notice before sign-in: write your own text on the Compliance page first "
                                 "(or choose one of the two notices).")
            text = current
        else:
            text = self.notice_template(ctx, kind)
        try:
            text = cfg.check_notice(text)
        except ValueError as exc:
            raise SetupError(f"Notice before sign-in: {exc}") from None
        ctx.write_file(cfg.NOTICE, text, 0o644)
        ctx.write_file(cfg.ISSUE, text, 0o644)
        ctx.write_file(cfg.ISSUE_COCKPIT, text, 0o644)
        ctx.say("Notice before sign-in: " + {"cui": "CUI system-use notice", "dod": "DoD Notice and Consent Banner",
                                              "custom": "your own text"}[kind] + " (console, SSH, Control Center)")
        return text

    def apply_signin(self, ctx, c: dict, installing: bool) -> None:
        unlock = int(c.get("faillock_unlock_minutes", 15)) * 60
        ctx.write_file(cfg.FAILLOCK, cfg.faillock_conf(int(c.get("faillock_deny", 3)), 900, unlock))
        ctx.write_file(cfg.PWQUALITY, cfg.pwquality_conf(int(c.get("password_minlen", 15))))
        ctx.write_file(cfg.PWHISTORY, cfg.pwhistory_conf(int(c.get("password_remember", 5))))
        defs = {"ENCRYPT_METHOD": "SHA512", "PASS_MIN_DAYS": "1",
                "PASS_MAX_DAYS": str(int(c.get("password_max_days", 60)) or 99999), "UMASK": "077",
                "SHA_CRYPT_MIN_ROUNDS": "100000", "FAIL_DELAY": "4"}
        login_defs = ctx.read_file(cfg.LOGIN_DEFS)
        if login_defs is not None or ctx.dry_run:
            ctx.write_file(cfg.LOGIN_DEFS, cfg.set_keys(login_defs or "", defs))
        useradd = ctx.read_file(cfg.USERADD) or ""
        ctx.write_file(cfg.USERADD, cfg.set_keys(useradd, {"INACTIVE": str(int(c.get("inactive_days", 35)))},
                                                 sep="="))
        ctx.mkdir("/var/log/faillock", 0o755)
        if ctx.which("semanage"):
            ctx.run(["semanage", "fcontext", "-a", "-t", "faillog_t", "/var/log/faillock(/.*)?"], check=False,
                    timeout=300)
            ctx.run(["restorecon", "-R", ctx.path("/var/log/faillock").as_posix()], check=False)
        current = ctx.run(["authselect", "current", "--raw"], check=False)
        if current.returncode == 0 and (current.stdout or "").strip():
            for feature in ("with-faillock", "with-pwhistory"):
                if feature not in (current.stdout or ""):
                    ctx.run(["authselect", "enable-feature", feature], check=False)
            ctx.run(["authselect", "apply-changes"], check=False)
            ctx.say(f"Sign-in rules: {c.get('faillock_deny', 3)} tries, passwords of {c.get('password_minlen', 15)}+ "
                    f"characters, {c.get('password_remember', 5)} remembered")
        else:
            ctx.warn("authselect has no profile selected, so PAM does not use faillock and pwhistory yet; select one "
                     "(authselect select local) and apply again")

    def apply_sessions(self, ctx, c: dict, installing: bool) -> None:
        idle = int(c.get("idle_minutes", 10))
        ctx.write_file(cfg.TMOUT_PROFILE, cfg.tmout_profile(idle * 60))
        if ctx.is_desktop:
            ctx.remove(cfg.LOGIND_DROPIN, backup=True)
        else:
            ctx.write_file(cfg.LOGIND_DROPIN, cfg.logind_dropin(idle * 60))
        old_sshd = ctx.read_file(cfg.SSHD_DROPIN)
        changed = ctx.write_file(cfg.SSHD_DROPIN, cfg.sshd_dropin(idle * 60), 0o600)
        if changed and not installing:
            test = ctx.run(["sshd", "-t"], check=False)
            if test.returncode != 0:
                if old_sshd is None:
                    ctx.remove(cfg.SSHD_DROPIN)
                else:
                    ctx.write_file(cfg.SSHD_DROPIN, old_sshd, 0o600, backup=False)
                raise SetupError("The SSH settings did not pass sshd -t, so the old ones were kept: "
                                 + ((test.stderr or test.stdout or "").strip().splitlines() or ["no detail"])[-1])
            ctx.run(["systemctl", "try-reload-or-restart", "sshd"], check=False)
        ctx.mkdir("/etc/cockpit", 0o755)
        ctx.write_file(cfg.COCKPIT_CONF, cfg.cockpit_conf(ctx.read_file(cfg.COCKPIT_CONF) or "", idle))
        if not installing and not ctx.is_desktop:
            ctx.run(["systemctl", "try-reload-or-restart", "systemd-logind"], check=False)
        ctx.say(f"Idle sessions end after {idle} minutes (console, SSH, Control Center from the next sign-in)")

    def apply_audit(self, ctx, c: dict, installing: bool) -> None:
        conf = ctx.read_file(cfg.AUDITD_CONF) or ""
        ctx.write_file(cfg.AUDITD_CONF, cfg.set_keys(conf, cfg.auditd_values(c.get("audit_full", "warn"),
                                                                             c.get("audit_keep", "rotate")),
                                                       sep=" = "), 0o640)
        d = cfg.AUDIT_RULES_D
        ctx.mkdir(d, 0o750)
        ctx.write_file(f"{d}/{cfg.AUDIT_FILES['base']}", cfg.audit_base_rules(), 0o600)
        ctx.write_file(f"{d}/{cfg.AUDIT_FILES['loginuid']}", cfg.audit_loginuid_rules(), 0o600)
        for key, sample in (("stig", "30-stig.rules"), ("modules", "43-module-load.rules")):
            text = ctx.read_file(f"{cfg.AUDIT_SAMPLES}/{sample}")
            if text:
                ctx.write_file(f"{d}/{cfg.AUDIT_FILES[key]}", f"{cfg.MARK}\n# From {cfg.AUDIT_SAMPLES}/{sample} "
                                                              "(the audit package's sample rules).\n" + text, 0o600)
        ctx.write_file(f"{d}/{cfg.AUDIT_FILES['quorate']}", cfg.audit_quorate_rules(), 0o600)
        found = ctx.run(["find", "/usr", "/opt", "-xdev", "-type", "f", "-perm", "/6000"], check=False, timeout=300)
        programs = [p for p in (found.stdout or "").split() if p.startswith("/")]
        if programs or not ctx.exists(f"{d}/{cfg.AUDIT_FILES['privileged']}"):
            ctx.write_file(f"{d}/{cfg.AUDIT_FILES['privileged']}", cfg.audit_privileged_rules(programs), 0o600)
        if c.get("lock_audit_rules", True):
            ctx.write_file(f"{d}/{cfg.AUDIT_FILES['finalize']}", cfg.audit_finalize_rules(), 0o600)
        else:
            ctx.remove(f"{d}/{cfg.AUDIT_FILES['finalize']}", backup=True)
        server = (c.get("log_server") or "").strip()
        if server:
            host, port = server.rsplit(":", 1)
            ctx.write_file(cfg.RSYSLOG_FORWARD, cfg.rsyslog_forward(host, int(port)))
            ctx.write_file(cfg.AUDIT_SYSLOG_PLUGIN, cfg.audit_syslog_plugin(True), 0o640)
        else:
            ctx.remove(cfg.RSYSLOG_FORWARD, backup=True)
            if ctx.exists(cfg.AUDIT_SYSLOG_PLUGIN) and "Quorate" in (ctx.read_file(cfg.AUDIT_SYSLOG_PLUGIN) or ""):
                ctx.write_file(cfg.AUDIT_SYSLOG_PLUGIN, cfg.audit_syslog_plugin(False), 0o640)
        if installing:
            ctx.run(["systemctl", "enable", "auditd"], check=False)
            return
        locked = checks.audit_status(ctx).get("enabled") == 2
        ctx.run(["systemctl", "enable", "--now", "auditd"], check=False)
        if locked:
            ctx.say("Audit rules written; they are locked until the next restart, so they take effect then")
        else:
            load = ctx.run(["augenrules", "--load"], check=False, timeout=120)
            if load.returncode != 0:
                ctx.detail("augenrules reported rules that were already loaded (kept)")
            ctx.run(["service", "auditd", "reload"], check=False)
            ctx.say("Audit rules loaded" + (" and locked until the next restart" if c.get("lock_audit_rules", True)
                                            else ""))
        if server:
            ctx.run(["systemctl", "restart", "rsyslog"], check=False)
            ctx.say(f"Logs (with the audit records) are sent to {server} over TLS")

    def apply_usbguard(self, ctx, c: dict, installing: bool) -> None:
        if not c.get("usbguard", True):
            if ctx.unit_enabled("usbguard") or ctx.unit_active("usbguard"):
                ctx.run(["systemctl", "disable", "--now", "usbguard"], check=False)
                ctx.say("USBGuard off: every USB device works (3.8.7 shows as not met)")
            return
        ctx.mkdir(cfg.USBGUARD_RULES_D, 0o755)
        ctx.write_file(cfg.USBGUARD_CONF, cfg.usbguard_daemon_conf(ctx.read_file(cfg.USBGUARD_CONF) or ""), 0o600)
        ctx.write_file(cfg.USBGUARD_SMARTCARD, cfg.usbguard_smartcard_rules(), 0o600)
        if c.get("usb_allow_hid"):
            ctx.write_file(cfg.USBGUARD_HID, cfg.usbguard_hid_rules(), 0o600)
        else:
            ctx.remove(cfg.USBGUARD_HID, backup=True)
        if installing:
            return                      # the policy is made at setup, from the devices of the machine in use
        if not ctx.exists(cfg.USBGUARD_RULES) or not ctx.unit_enabled("usbguard"):
            if not self.snapshot_policy(ctx):
                return
        ctx.run(["systemctl", "enable", "usbguard"], check=False)
        ctx.run(["systemctl", "restart", "usbguard"], check=False)
        ctx.say("USBGuard on: the devices connected now and smart card readers are allowed; others need your OK in "
                "Compliance > USB devices")

    def snapshot_policy(self, ctx) -> bool:
        gen = ctx.run(["usbguard", "generate-policy", "--no-hashes"], check=False, timeout=60)
        if gen.returncode != 0:
            ctx.warn("USBGuard could not list the USB devices, so it stays off (nothing would be allowed): "
                     + ((gen.stderr or "").strip().splitlines() or ["no detail"])[-1])
            return False
        ctx.write_file(cfg.USBGUARD_RULES, cfg.usbguard_policy(gen.stdout or ""), 0o600)
        count = len([line for line in (gen.stdout or "").splitlines() if line.startswith("allow")])
        if not count:
            ctx.warn("No USB devices are connected now: a keyboard plugged in later is blocked until you allow it "
                     "in Compliance > USB devices (or allow keyboards and mice)")
        else:
            ctx.detail(f"USBGuard policy: {count} devices connected now")
        return True

    def apply_aide(self, ctx, c: dict, installing: bool) -> None:
        name = "quorate-aide"
        if not c.get("aide", True):
            ctx.run(["systemctl", "disable", "--now", f"{name}.timer"], check=False)
            return
        ctx.mkdir("/etc/aide.d", 0o755)
        ctx.write_file(cfg.AIDE_DROPIN, cfg.aide_dropin(), 0o600)
        desc, action, timeout = cfg.UNITS[name]
        ctx.write_file(f"{cfg.UNIT_DIR}/{name}.service", cfg.unit_service(desc, action, timeout))
        ctx.write_file(f"{cfg.UNIT_DIR}/{name}.timer", cfg.unit_timer("Quorate: daily AIDE check",
                                                                      "*-*-* 04:05:00"))
        ctx.run(["systemctl", "enable", f"{name}.timer"], check=False)
        if installing:
            self.aide_run(ctx, {})
        elif not ctx.exists(cfg.AIDE_DB):
            ctx.run(["systemctl", "daemon-reload"], check=False)
            ctx.run(["systemctl", "start", "--no-block", f"{name}.service"], check=False)
            ctx.say("AIDE: building the baseline of the system files in the background (a few minutes)")
        else:
            ctx.run(["systemctl", "start", "--no-block", f"{name}.timer"], check=False)

    def apply_fapolicyd(self, ctx, c: dict, installing: bool) -> None:
        """Enforce by default (Jim, 26 Nov): Quorate's rules for Docker and the containers first, the files other
        modules asked to trust (CIPHER's scripts) trusted again, then fapolicyd (re)started."""
        mode = c.get("fapolicyd", "enforce")
        if mode == "off":
            ctx.run(["systemctl", "disable", "--now", "fapolicyd"], check=False)
            return
        if not ctx.exists(cfg.FAPOLICYD_CONF) and not ctx.dry_run:
            ctx.warn("fapolicyd is not installed")
            return
        ctx.mkdir("/etc/fapolicyd/rules.d", 0o750)
        ctx.write_file(fapo.RULES, fapo.rules_text(fapo.folders(ctx)), 0o644, backup=False)
        n = fapo.trust_all(ctx)
        if n:
            ctx.detail(f"fapolicyd: {n} file{'s' if n != 1 else ''} Quorate runs on the host trusted (by SHA-256)")
        ctx.write_file(cfg.FAPOLICYD_CONF, cfg.fapolicyd_conf(ctx.read_file(cfg.FAPOLICYD_CONF) or "",
                                                              permissive=mode == "watch"), 0o644)
        ctx.run(["systemctl", "enable", "fapolicyd"], check=False)
        if not installing:
            ctx.run(["systemctl", "restart", "fapolicyd"], check=False)     # fagenrules compiles rules.d first
        ctx.say("fapolicyd: " + ("logs programs it would block (watch)" if mode == "watch"
                                 else "only trusted programs may run (enforce); Docker and the apps keep running"))

    # ---------------------------------------------------------------------------------------------- fapolicyd
    def fapolicyd_blocked(self, ctx, payload):
        """What fapolicyd blocked (watch: would block) since this morning, read from the audit log now."""
        mode = (ctx.config or {}).get("fapolicyd", "enforce")
        fapo.refresh_blocked(ctx, "today", permissive=mode == "watch")
        return {"ok": True, "values": {"fapolicyd": fapo.public(ctx, mode)}}

    def allow(self, ctx, payload):
        """Allow one blocked program (or the folder it is in) to run: trusted by its SHA-256 in the trust file
        quorate-allowed. Written to the audit trail; programs in world-writable folders are refused."""
        path = os.path.normpath(str((payload or {}).get("path") or "").strip())
        problem = fapo.allowable(path)
        if problem:
            raise SetupError(problem)
        if not ctx.exists(path):
            raise SetupError(f"{path} is not on this machine (any more).")
        fapo.trust(ctx, fapo.ALLOWED_NAME, [path])
        fapo.refresh_blocked(ctx)
        ctx.run(["logger", "-t", "quorate-compliance", "-p", "authpriv.notice",
                 f"fapolicyd: {ctx.user or 'an administrator'} allowed {path}"], check=False, timeout=10)
        return {"ok": True, "message": f"{path} may run now (trusted by its checksum; a changed file is blocked "
                                       "again).", "values": {"fapolicyd": fapo.public(ctx, (ctx.config or {}).get(
                                           "fapolicyd", "enforce"))}}

    def fapolicyd_mode(self, ctx, payload):
        """{mode: "watch" | "enforce"}: switch fapolicyd at once, without a whole Apply (the way back when a first
        real install shows containers or Quorate's own programs blocked: watch logs what it would block, the page
        lists those programs to allow, then enforce again). Saved as the module's choice and written to the audit
        trail. Same as Setup > Compliance > Allow only installed programs."""
        mode = str((payload or {}).get("mode") or "")
        if mode not in ("watch", "enforce"):
            raise SetupError("Choose watch or enforce.")
        c = {**self.defaults(ctx), **(ctx.config or {}), "fapolicyd": mode}
        self.apply_fapolicyd(ctx, c, installing=False)
        self._save(ctx, {"fapolicyd": mode})
        ctx.run(["logger", "-t", "quorate-compliance", "-p", "authpriv.notice",
                 f"fapolicyd: {ctx.user or 'an administrator'} switched to {mode}"], check=False, timeout=10)
        fapo.refresh_blocked(ctx, permissive=mode == "watch")
        return {"ok": True, "message": ("fapolicyd now only logs what it would block (watch): nothing is stopped. "
                                        "Allow the programs listed under Blocked programs, then switch back to "
                                        "enforce.") if mode == "watch" else
                "fapolicyd enforces again: only trusted programs may run.",
                "values": {"fapolicyd": fapo.public(ctx, mode)}}

    def providers(self, ctx):
        return {"allowlist": AllowList(), "claims": Claims(self, ctx)}

    def apply_scap(self, ctx, c: dict, notice: str, installing: bool) -> None:
        content = self.content(ctx)
        if not content:
            ctx.warn("The SCAP Security Guide content is not installed (scap-security-guide), so no baseline scan "
                     "can run; 3.4.2 shows as not met")
            return
        profile, why = cfg.profile_for(ctx.edition, self.profiles(ctx, content), c.get("baseline", "auto"))
        if not profile:
            ctx.warn(f"The SCAP content {content} has {why}; no baseline scan can run")
            return
        variables = cfg.scap_variables(c, notice)
        ctx.write_file(cfg.TAILORING, cfg.tailoring_xml(profile, ctx.edition, variables, fix=False, content=content))
        ctx.write_file(cfg.TAILORING_FIX, cfg.tailoring_xml(profile, ctx.edition, variables, fix=True,
                                                            content=content))
        ctx.config.update(content=content, profile=profile, profile_title=why,
                          tailored_profile=cfg.tailored_profile_id(profile))
        for name in ("quorate-compliance-scan", "quorate-compliance-fix"):
            desc, action, timeout = cfg.UNITS[name]
            ctx.write_file(f"{cfg.UNIT_DIR}/{name}.service", cfg.unit_service(desc, action, timeout))
        schedule = cfg.SCHEDULES.get(c.get("scan_schedule", "weekly"), cfg.SCHEDULES["weekly"])
        ctx.write_file(f"{cfg.UNIT_DIR}/quorate-compliance-scan.timer",
                       cfg.unit_timer("Quorate: scheduled baseline scan", schedule))
        ctx.run(["systemctl", "enable", "quorate-compliance-scan.timer"], check=False)
        if not installing:
            ctx.run(["systemctl", "daemon-reload"], check=False)
            ctx.run(["systemctl", "start", "--no-block", "quorate-compliance-scan.timer"], check=False)
        when = {"daily": "every day", "weekly": "every week", "monthly": "every month"}
        ctx.say(f"Baseline: {why} ({content.rsplit('/', 1)[-1]}), tailored for Quorate; scanned "
                f"{when.get(c.get('scan_schedule', 'weekly'), 'every week')}")

    # ------------------------------------------------------------------------------------------------ actions
    def actions(self):
        return {"matrix": self.a_matrix, "export_report": self.export_report, "scan_now": self.scan_now,
                "scan_run": self.scan_run, "fix_now": self.fix_now, "fix_run": self.fix_run,
                "aide_run": self.aide_run, "aide_now": self.aide_now, "aide_accept": self.aide_accept,
                "usb_devices": self.usb_devices, "usb_allow": self.usb_allow, "usb_snapshot": self.usb_snapshot,
                "set_classification": self.set_classification, "set_notice": self.set_notice,
                "notice_templates": self.notice_templates, "fips_repair": self.fips_repair,
                "selinux_enforce": self.selinux_enforce, "set_boot_password": self.set_boot_password,
                "install_baseline": self.install_baseline, "last_scan": self.a_last_scan,
                "fapolicyd_blocked": self.fapolicyd_blocked, "allow": self.allow,
                "fapolicyd_mode": self.fapolicyd_mode}

    def a_matrix(self, ctx, payload):
        claims = self.refresh_claims(ctx)
        m = self.current_matrix(ctx, None, claims)
        s = m["summary"]
        return {"ok": True, "message": f"{s['met']} met by Quorate, {s['partial']} partial, {s['org']} the "
                                       f"organisation's, {s['not_met']} not met (of {s['total']}).",
                "values": {"matrix": m}}

    def export_report(self, ctx, payload):
        claims = self.refresh_claims(ctx)
        m = self.current_matrix(ctx, None, claims)
        folder = f"{cfg.REPORTS}/{_stamp()}"
        ctx.mkdir(cfg.REPORTS, 0o750)
        ctx.mkdir(folder, 0o750)
        html_text, csv_text, json_text = matrix.to_html(m), matrix.to_csv(m), matrix.to_json(m)
        found = matrix.forbidden_claims(html_text)
        if found:                       # a bug in Quorate's wording; never ship it
            raise SetupError(f"The report would claim more than Quorate can ({found[0]!r}); not written.")
        out = {}
        gid = ctx.users.gid("auditors")
        for name, text in (("report.html", html_text), ("matrix.csv", csv_text), ("matrix.json", json_text)):
            ctx.write_file(f"{folder}/{name}", text, 0o640, backup=False,
                           owner=(0, gid) if gid is not None else None)
            out[name.split(".")[1]] = f"{folder}/{name}"
        if gid is not None:
            ctx.chown(folder, 0, gid)
        s = m["summary"]
        return {"ok": True, "message": f"Report written to {folder}: {s['met']} of {s['total']} requirements met by "
                                       f"Quorate, {s['org']} are the organisation's, {s['not_met']} not met. It is "
                                       "evidence for your assessment, not a certification.",
                "values": {"report": out, "csv": csv_text, "html": html_text, "summary": matrix.summary_only(m)}}

    def scan_now(self, ctx, payload):
        if not (ctx.config or {}).get("profile"):
            return {"ok": False, "message": "Apply Compliance first: it chooses the baseline and writes the "
                                            "tailoring."}
        ctx.run(["systemctl", "start", "--no-block", "quorate-compliance-scan.service"])
        return {"ok": True, "message": "The scan runs in the background; it takes a few minutes. This page shows "
                                       "the result when it is done."}

    def scan_run(self, ctx, payload, remediate: bool = False):
        c = ctx.config or {}
        content, profile = c.get("content"), c.get("profile")
        if not content or not profile:
            raise SetupError("Apply Compliance first: no baseline is chosen yet.")
        tailoring = cfg.TAILORING_FIX if remediate else cfg.TAILORING
        tailored = cfg.tailored_profile_id(profile, fix=remediate)
        folder = f"{cfg.SCANS}/{_stamp()}{'-fix' if remediate else ''}"
        ctx.mkdir(folder, 0o700)
        started = time.time()
        proc = ctx.run(cfg.oscap_eval(ctx.path(content).as_posix(), ctx.path(tailoring).as_posix(), tailored,
                                      ctx.path(folder).as_posix(), remediate), check=False, timeout=3 * 3600)
        results = ctx.path(f"{folder}/results.xml")
        record = {"started_at": started, "finished_at": time.time(), "profile": tailored,
                  "profile_title": c.get("profile_title"), "content": content, "folder": folder,
                  "report": f"{folder}/report.html", "arf": f"{folder}/arf.xml", "rc": proc.returncode,
                  "remediated": remediate}
        if proc.returncode not in (0, 2) or not results.is_file():
            record["error"] = ((proc.stderr or proc.stdout or "").strip().splitlines() or
                               [f"oscap exit {proc.returncode}"])[-1][:300]
        else:
            summary = cfg.scan_summary(cfg.parse_results(results))
            record.update(summary)
            record["high"] = sum(1 for r in summary["failed_rules"] if r.get("severity") == "high")
            ctx.write_json(f"{folder}/summary.json", summary, mode=0o600)
            results.unlink()            # the ARF file holds the same results (and is the evidence format)
        ctx.write_json(f"{cfg.STATE}/last-scan.json", record, mode=0o600)
        self.prune_scans(ctx)
        if record.get("error"):
            return {"ok": False, "message": f"The scan did not finish: {record['error']}"}
        return {"ok": True, "message": f"{record['passed']} rules pass, {record['failed']} fail.",
                "values": {"scan": {k: v for k, v in record.items() if k not in ("requirements",)}}}

    def prune_scans(self, ctx) -> None:
        root = ctx.path(cfg.SCANS)
        if not root.is_dir():
            return
        folders = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name)
        for old in folders[:-KEEP_SCANS]:
            shutil.rmtree(old, ignore_errors=True)

    def a_last_scan(self, ctx, payload):
        scan = checks.last_scan(ctx)
        return {"ok": True, "values": {"scan": scan or None}}

    def fix_now(self, ctx, payload):
        if not (ctx.config or {}).get("profile"):
            return {"ok": False, "message": "Apply Compliance first."}
        ctx.run(["systemctl", "start", "--no-block", "quorate-compliance-fix.service"])
        return {"ok": True, "message": "The baseline's automatic fixes run in the background, then a new scan. "
                                       "Fixes that could lock someone out are left for you (see the report)."}

    def fix_run(self, ctx, payload):
        out = self.scan_run(ctx, payload, remediate=True)
        again = self.scan_run(ctx, payload)
        return again if out.get("ok") else out

    def aide_run(self, ctx, payload):
        """Build the AIDE baseline if there is none, else check against it (the daily timer)."""
        ctx.mkdir(cfg.AIDE_STATE, 0o700)
        if not ctx.exists(cfg.AIDE_DB):
            proc = ctx.run(["aide", "--init"], check=False, timeout=3 * 3600)
            if ctx.exists(cfg.AIDE_DB_NEW):
                os.replace(ctx.path(cfg.AIDE_DB_NEW), ctx.path(cfg.AIDE_DB))
            record = {"at": time.time(), "init": True, "rc": proc.returncode, "ok": ctx.exists(cfg.AIDE_DB),
                      "added": 0, "removed": 0, "changed": 0,
                      "error": None if ctx.exists(cfg.AIDE_DB) else "aide --init made no database"}
            ctx.write_json(f"{cfg.AIDE_STATE}/last.json", record, mode=0o600)
            return {"ok": record["ok"], "message": "AIDE baseline built." if record["ok"] else record["error"]}
        proc = ctx.run(["aide", "--check"], check=False, timeout=3 * 3600)
        record = {"at": time.time(), "init": False, **cfg.parse_aide(proc.stdout or "", proc.returncode)}
        ctx.write_json(f"{cfg.AIDE_STATE}/last.json", record, mode=0o600)
        if record["added"] or record["removed"] or record["changed"]:
            ctx.write_file(f"{cfg.AIDE_STATE}/{_stamp()}.txt", proc.stdout or "", 0o600, backup=False)
        changed = record["added"] + record["removed"] + record["changed"]
        return {"ok": not record["error"], "message": record["error"] or (f"AIDE: {changed} files changed since the "
                                                                          "baseline." if changed else
                                                                          "AIDE: no changes.")}

    def aide_now(self, ctx, payload):
        ctx.run(["systemctl", "start", "--no-block", "quorate-aide.service"])
        return {"ok": True, "message": "AIDE checks the system files in the background (a few minutes)."}

    def aide_accept(self, ctx, payload):
        """Accept the system as it is now as AIDE's new baseline (after reviewing the changes)."""
        proc = ctx.run(["aide", "--update"], check=False, timeout=3 * 3600)
        if not ctx.exists(cfg.AIDE_DB_NEW):
            return {"ok": False, "message": "AIDE could not make a new baseline (exit %d)." % proc.returncode}
        os.replace(ctx.path(cfg.AIDE_DB_NEW), ctx.path(cfg.AIDE_DB))
        record = {"at": time.time(), "init": True, "accepted_by": ctx.user, "rc": 0, "ok": True, "added": 0,
                  "removed": 0, "changed": 0, "error": None}
        ctx.write_json(f"{cfg.AIDE_STATE}/last.json", record, mode=0o600)
        return {"ok": True, "message": "The current system files are AIDE's new baseline (recorded in the audit "
                                       "log)."}

    def usb_devices(self, ctx, payload):
        proc = ctx.run(["usbguard", "list-devices"], check=False, timeout=30)
        if proc.returncode != 0:
            return {"ok": False, "message": "USBGuard is not running.", "values": {"devices": []}}
        devices = []
        for line in (proc.stdout or "").splitlines():
            m = re.match(r"^\s*(\d+):\s+(allow|block|reject)\s+id\s+([0-9a-f]{4}:[0-9a-f]{4})(.*)$", line)
            if not m:
                continue
            name = re.search(r'name\s+"([^"]*)"', m.group(4))
            iface = re.search(r"with-interface\s+(\{[^}]*\}|\S+)", m.group(4))
            devices.append({"id": int(m.group(1)), "target": m.group(2), "usb_id": m.group(3),
                            "name": name.group(1) if name else "", "interfaces": iface.group(1) if iface else "",
                            "smart_card": bool(iface and "0b:" in iface.group(1)), "rule": line.strip()})
        blocked = sum(1 for d in devices if d["target"] != "allow")
        return {"ok": True, "message": f"{len(devices)} USB devices, {blocked} blocked.",
                "values": {"devices": devices}}

    def usb_allow(self, ctx, payload):
        try:
            device = int(payload.get("id"))
        except (TypeError, ValueError):
            raise SetupError("Which device? (id from the list)") from None
        listing = self.usb_devices(ctx, {})
        found = next((d for d in listing["values"]["devices"] if d["id"] == device), None)
        if found is None:
            raise SetupError("That device is not connected any more.")
        try:
            rule = cfg.usb_allow_rule(found["rule"], str(payload.get("label") or found["name"] or found["usb_id"]))
        except ValueError as exc:
            raise SetupError(str(exc)) from None
        current = ctx.read_file(cfg.USBGUARD_ALLOWED) or (cfg.MARK.split(" A copy")[0] + "\n# Devices allowed in the "
                                                          "Control Center (Compliance > USB devices).\n")
        if rule not in current:
            ctx.write_file(cfg.USBGUARD_ALLOWED, current.rstrip("\n") + "\n" + rule + "\n", 0o600)
        ctx.run(["usbguard", "allow-device", str(device)], check=False)
        ctx.log(f"compliance: USB device allowed by {ctx.user or 'an administrator'}: {rule}")
        return {"ok": True, "message": f"Allowed {found['name'] or found['usb_id']} (now and when plugged in "
                                       "again)."}

    def usb_snapshot(self, ctx, payload):
        ok = self.snapshot_policy(ctx)
        if ok:
            ctx.run(["systemctl", "restart", "usbguard"], check=False)
        return {"ok": ok, "message": "The devices connected now are the USBGuard policy." if ok else
                "USBGuard could not list the devices."}

    def set_classification(self, ctx, payload):
        c = {**self.defaults(ctx), **(ctx.config or {})}
        c.update(level=payload.get("level", c.get("level")), banner_text=payload.get("text", c.get("banner_text")),
                 banner_bottom=bool(payload.get("bottom", c.get("banner_bottom"))))
        self.apply_classification(ctx, c)
        self._save(ctx, {k: c[k] for k in ("level", "banner_text", "banner_bottom")})
        return {"ok": True, "message": f"This system is now marked {c['level']}. {cfg.NOT_ACCREDITED}"}

    def set_notice(self, ctx, payload):
        kind = payload.get("kind") or "custom"
        if kind not in ("cui", "dod", "custom"):
            raise SetupError("Choose cui, dod or custom.")
        text = self.notice_template(ctx, kind) if kind != "custom" else str(payload.get("text") or "")
        try:
            text = cfg.check_notice(text)
        except ValueError as exc:
            raise SetupError(str(exc)) from None
        ctx.write_file(cfg.NOTICE, text, 0o644)
        c = {**self.defaults(ctx), **(ctx.config or {}), "notice": kind}
        self.apply_notice(ctx, c)
        self._save(ctx, {"notice": kind})
        return {"ok": True, "message": "The notice is shown at the next sign-in (console, SSH, Control Center, "
                                       "desktop).", "values": {"consent_text": text}}

    def notice_templates(self, ctx, payload):
        return {"ok": True, "values": {"templates": {k: {"title": notices.TITLES[k], "text": self.notice_template(ctx, k)}
                                                     for k in ("cui", "dod")},
                                       "current": ctx.read_file(cfg.NOTICE) or ""}}

    def _save(self, ctx, values: dict) -> None:
        ctx.store.data["modules"].setdefault(self.id, {}).update(values)
        ctx.store.save()

    def fips_repair(self, ctx, payload):
        """Make the crypto policy match FIPS mode. Never turns FIPS off; says how to turn it on when it is off."""
        if not checks.fips_enabled(ctx):
            return {"ok": False, "message": "FIPS mode is off. The supported way to turn it on is to reinstall from "
                                            "the Quorate DOD installer (FIPS from the first boot, so every key is "
                                            "made in FIPS mode). Turning it on afterwards (fips=1 on the boot line "
                                            "and the FIPS policy) is not supported by RHEL 10 and leaves keys made "
                                            "before; Quorate does not do it by itself."}
        ctx.run(["update-crypto-policies", "--set", "FIPS"], timeout=300)
        return {"ok": True, "message": "Crypto policy set to FIPS. Restart services (or the machine) so they use "
                                       "it."}

    def selinux_enforce(self, ctx, payload):
        mode = checks.selinux_mode(ctx)
        self.selinux_config(ctx)
        if mode == "Permissive":
            ctx.run(["setenforce", "1"], check=False)
            return {"ok": True, "message": "SELinux is enforcing now and after restarts."}
        if mode == "Enforcing":
            return {"ok": True, "message": "SELinux is already enforcing."}
        ctx.write_file("/.autorelabel", "", 0o644, backup=False)
        return {"ok": True, "message": "SELinux will be enforcing after the next restart. The first restart "
                                       "relabels every file and takes a while; do it when the machine may be down."}

    def set_boot_password(self, ctx, payload):
        password = str(payload.get("password") or "")
        if len(password) < 15:
            raise SetupError("The boot password needs 15 or more characters.")
        ctx.run(["grub2-setpassword"], input=f"{password}\n{password}\n", timeout=60)
        return {"ok": True, "message": "The boot menu now needs this password to change boot options (keep it "
                                       "with your other administrator secrets)."}

    def install_baseline(self, ctx, payload):
        """Run by the installer (%post, no running services): the defaults, the AIDE baseline and the baseline's
        safe automatic fixes. Saved as the module's choices, so the Control Center starts from them."""
        choices = self.defaults(ctx)
        view = ctx
        view._config = {k: v for k, v in choices.items()}
        self.apply_all(view, choices, installing=True)
        fixed = None
        if view.config.get("profile"):
            ctx.mkdir(f"{cfg.SCANS}/install", 0o700)
            proc = ctx.run(cfg.oscap_eval(ctx.path(view.config["content"]).as_posix(),
                                          ctx.path(cfg.TAILORING_FIX).as_posix(),
                                          cfg.tailored_profile_id(view.config["profile"], fix=True),
                                          ctx.path(cfg.SCANS).as_posix() + "/install", remediate=True),
                           check=False, timeout=3 * 3600)
            fixed = proc.returncode
            ctx.say("Applied the baseline's automatic fixes" if proc.returncode in (0, 2)
                    else f"! The baseline's automatic fixes reported a problem (exit {proc.returncode})")
        ctx.store.data["modules"][self.id] = view.config
        ctx.store.state(self.id).update(enabled=True, ok=True, error=None,
                                        applied_at=time.strftime("%Y-%m-%d %H:%M:%S"))
        ctx.store.save()
        return {"ok": True, "message": "Compliance baseline installed.", "values": {"remediation_rc": fixed}}
