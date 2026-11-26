"""S4: what applying Compliance writes on a DOD machine (dry run): notices on every surface, classification, sign-in and
session rules, audit, USBGuard with smart card readers, AIDE, the tailored baseline; FIPS is never turned off."""
from __future__ import annotations

import json

import pytest

from compliance_fixtures import ROOT, apply_compliance, dod, module
from quorate.context import Context
from quorate.engine import Engine
from quorate.modules import _compliance_config as cfg
from quorate.modules import _compliance_notices as notices
from quorate.platform import CONSUMER


def read(tmp, path):
    return (tmp / path.lstrip("/")).read_text()


@pytest.mark.parametrize("edition", ["dod-server", "dod-desktop"])
def test_apply_writes_the_baseline(tmp_path, edition):
    ctx = dod(tmp_path, edition)
    engine, ok = apply_compliance(ctx)
    assert ok, ctx.lines
    # the notice on the console, SSH and the Control Center sign-in (U3 shows the same file at SDDM)
    notice = read(tmp_path, cfg.NOTICE)
    assert notice == notices.CUI and read(tmp_path, cfg.ISSUE) == notice == read(tmp_path, cfg.ISSUE_COCKPIT)
    sshd = read(tmp_path, cfg.SSHD_DROPIN)
    assert "Banner /etc/issue" in sshd and "PermitRootLogin no" in sshd and "ClientAliveInterval 600" in sshd
    cockpit = read(tmp_path, cfg.COCKPIT_CONF)
    assert "Banner=/etc/issue.cockpit" in cockpit and "IdleTimeout=10" in cockpit
    # classification (CUI until chosen) and the Cockpit sign-in page's strips (U1's CSS)
    assert json.loads(read(tmp_path, cfg.CLASSIFICATION)) == {"level": "CUI", "bottom": False}
    assert "CUI" in read(tmp_path, cfg.COCKPIT_CLASS_CSS)
    # sign-in rules
    assert "deny = 3" in read(tmp_path, cfg.FAILLOCK) and "unlock_time = 900" in read(tmp_path, cfg.FAILLOCK)
    assert "minlen = 15" in read(tmp_path, cfg.PWQUALITY) and "remember = 5" in read(tmp_path, cfg.PWHISTORY)
    defs = read(tmp_path, cfg.LOGIN_DEFS)
    assert "ENCRYPT_METHOD SHA512" in defs and "YESCRYPT" not in defs and "PASS_MAX_DAYS 60" in defs
    assert "INACTIVE=35" in read(tmp_path, cfg.USERADD)
    assert "TMOUT=600" in read(tmp_path, cfg.TMOUT_PROFILE)
    assert (tmp_path / cfg.LOGIND_DROPIN.lstrip("/")).exists() == (edition == "dod-server")   # desktops lock
    # audit: Quorate's watches, the STIG sample, setuid programs, locked
    rules = tmp_path / cfg.AUDIT_RULES_D.lstrip("/")
    quorate = (rules / cfg.AUDIT_FILES["quorate"]).read_text()
    for watched in ("/etc/quorate/classification.json", "/etc/quorate/notice.txt", "/etc/quorate/secrets/",
                    "/etc/usbguard/", "/etc/issue.cockpit"):
        assert f"-w {watched} " in quorate
    assert "key=identity" in (rules / cfg.AUDIT_FILES["stig"]).read_text()
    assert "path=/usr/bin/sudo" in (rules / cfg.AUDIT_FILES["privileged"]).read_text()
    assert (rules / cfg.AUDIT_FILES["finalize"]).read_text().strip().endswith("-e 2")
    auditd = read(tmp_path, cfg.AUDITD_CONF)
    assert "space_left_action = syslog" in auditd and "log_group = root" in auditd
    # AIDE, fapolicyd, timers
    assert "/usr/libexec/quorate CONTENT_EX" in read(tmp_path, cfg.AIDE_DROPIN)
    assert "permissive = 0" in read(tmp_path, cfg.FAPOLICYD_CONF)          # enforce by default (Jim, 26 Nov)
    rules35 = read(tmp_path, "/etc/fapolicyd/rules.d/35-quorate.rules")
    assert "allow perm=any exe=/usr/bin/runc : all" in rules35 and "dir=/var/lib/docker/" in rules35
    for unit in ("quorate-compliance-scan.service", "quorate-compliance-scan.timer", "quorate-aide.timer"):
        assert (tmp_path / f"etc/systemd/system/{unit}").exists()
    assert "Sun *-*-* 03:15:00" in read(tmp_path, "/etc/systemd/system/quorate-compliance-scan.timer")
    assert ctx.runner.ran("systemctl", "start", "--no-block", "quorate-aide.service")


def test_usbguard_policy_keeps_smart_card_readers(tmp_path):
    ctx = dod(tmp_path, "dod-desktop")
    engine, ok = apply_compliance(ctx)
    policy = read(tmp_path, cfg.USBGUARD_RULES)
    assert 'name "USB Keyboard"' in policy                      # present at setup: still works
    card = read(tmp_path, cfg.USBGUARD_SMARTCARD)
    assert "allow with-interface equals { 0b:*:* }" in card      # CCID (class 0b) readers, for CAC/PIV sign-in
    conf = read(tmp_path, cfg.USBGUARD_CONF)
    assert "AuditBackend=LinuxAudit" in conf and "ImplicitPolicyTarget=block" in conf
    assert (tmp_path / cfg.USBGUARD_RULES.lstrip("/")).stat().st_mode & 0o777 == 0o600
    assert not (tmp_path / cfg.USBGUARD_HID.lstrip("/")).exists()
    # a blocked USB drive can be allowed from the Control Center, once, permanently
    view = ctx.scoped("compliance")
    listing = module(engine).usb_devices(view, {})
    drive = next(d for d in listing["values"]["devices"] if d["target"] == "block")
    assert any(d["smart_card"] for d in listing["values"]["devices"])
    module(engine).usb_allow(view, {"id": drive["id"], "label": "Jim's AI pack drive"})
    allowed = read(tmp_path, cfg.USBGUARD_ALLOWED)
    assert 'allow id 0781:5583 serial "4C530001"' in allowed and 'label "Quorate: Jim\'s AI pack drive"' in allowed
    assert ctx.runner.ran("usbguard", "allow-device", str(drive["id"]))


def test_usbguard_stays_off_when_it_cannot_list_devices(tmp_path):
    ctx = dod(tmp_path)
    ctx.runner.on("usbguard", "generate-policy", rc=1, stderr="IPC connection failed")
    engine, ok = apply_compliance(ctx)
    assert ok and not (tmp_path / cfg.USBGUARD_RULES.lstrip("/")).exists()
    assert not ctx.runner.ran("systemctl", "restart", "usbguard")
    assert any("stays off" in line for line in ctx.lines)


def test_tailoring_has_the_deviations_and_the_choices(tmp_path):
    ctx = dod(tmp_path, "dod-desktop")
    engine, ok = apply_compliance(ctx, idle_minutes=15, faillock_unlock_minutes=0, password_minlen=16)
    scan = read(tmp_path, cfg.TAILORING)
    fix = read(tmp_path, cfg.TAILORING_FIX)
    assert 'extends="xccdf_org.ssgproject.content_profile_stig_gui"' in scan
    assert 'id="xccdf_org.quorate_profile_quorate_stig_gui"' in scan
    for rule in ("sysctl_net_ipv4_conf_all_forwarding", "kernel_module_usb-storage_disabled", "package_tuned_removed",
                 "dconf_gnome_banner_enabled"):
        assert f'content_rule_{rule}" selected="false"' in scan
    assert 'content_rule_grub2_password" selected="false"' not in scan      # still checked ...
    assert 'content_rule_grub2_password" selected="false"' in fix           # ... but never fixed by itself
    assert 'content_value_var_accounts_tmout">900<' in scan
    assert 'content_value_var_accounts_passwords_pam_faillock_unlock_time">0<' in scan
    assert 'content_value_var_password_pam_minlen">16<' in scan
    assert "content_value_login_banner_text" in scan
    cfgd = ctx.store.config("compliance")
    assert cfgd["profile"].endswith("_stig_gui") and cfgd["content"].endswith("ssg-almalinux10-ds.xml")


def test_profile_fallbacks():
    stig = "xccdf_org.ssgproject.content_profile_stig"
    assert cfg.profile_for("dod-server", [stig])[0] == stig
    cui9 = ["xccdf_org.ssgproject.content_profile_cui", stig]
    assert cfg.profile_for("dod-server", cui9, "cui")[0].endswith("_cui")
    assert cfg.profile_for("dod-server", ["xccdf_org.ssgproject.content_profile_cis"])[0].endswith("_cis")
    assert cfg.profile_for("dod-server", [])[0] is None


def test_apply_twice_changes_nothing(tmp_path):
    ctx = dod(tmp_path)
    apply_compliance(ctx)
    files = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file() and "log" not in p.parts
             and "var" not in p.parts and not p.name.startswith("setup.json")}
    ctx2 = dod(tmp_path)
    apply_compliance(ctx2)
    for p, data in files.items():
        if p.suffix == ".xml" or p.name.endswith((".rules", "rules.conf")) or "quorate-" in p.name and p.suffix == "":
            continue                                              # time stamps in headers
        assert p.read_bytes() == data, p


def test_fips_is_never_turned_off(tmp_path):
    ctx = dod(tmp_path, fips=False)
    engine, ok = apply_compliance(ctx)
    assert ok
    assert any("FIPS mode is OFF" in line and "reinstall" in line for line in ctx.lines)
    for cmd in ctx.runner.commands:
        assert "fips-mode-setup" not in cmd and "fips=0" not in cmd and "--set DEFAULT" not in cmd, cmd
    out = module(engine).fips_repair(ctx.scoped("compliance"), {})
    assert out["ok"] is False and "reinstall" in out["message"]
    ctx2 = dod(tmp_path / "on")
    ctx2.path("/etc/crypto-policies/state/current").write_text("DEFAULT\n")
    apply_compliance(ctx2)
    assert ctx2.runner.ran("update-crypto-policies", "--set", "FIPS")


def test_classification_refuses_classified_levels(tmp_path):
    ctx = dod(tmp_path)
    engine, ok = apply_compliance(ctx, level="UNCLASSIFIED")
    assert json.loads(read(tmp_path, cfg.CLASSIFICATION))["level"] == "UNCLASSIFIED"
    assert "UNCLASSIFIED" in read(tmp_path, cfg.COCKPIT_CLASS_CSS)
    mod = module(engine)
    from quorate.errors import SetupError
    for bad in ("SECRET", "TOP SECRET//SCI", "Confidential"):
        with pytest.raises(SetupError, match="not accredited for classified"):
            mod.set_classification(ctx.scoped("compliance"), {"level": bad})
    with pytest.raises(SetupError, match="start with the level"):
        mod.set_classification(ctx.scoped("compliance"), {"level": "CUI", "text": "PRIVACY//CUI"})
    out = mod.set_classification(ctx.scoped("compliance"), {"level": "CUI", "text": "CUI//SP-PRVCY", "bottom": True})
    assert "not accredited for classified" in out["message"]
    assert json.loads(read(tmp_path, cfg.CLASSIFICATION)) == {"level": "CUI", "text": "CUI//SP-PRVCY", "bottom": True}


def test_session_settings_are_rolled_back_when_sshd_refuses_them(tmp_path):
    ctx = dod(tmp_path)
    ctx.runner.on("sshd", "-t", rc=255, stderr="Bad configuration option: Foo")
    engine, ok = apply_compliance(ctx)
    assert not ok and not (tmp_path / cfg.SSHD_DROPIN.lstrip("/")).exists()
    assert any("sshd -t" in line for line in ctx.lines)


def test_install_baseline_from_the_kickstart(tmp_path):
    ctx = dod(tmp_path, hardened=False)
    out = Engine(ctx).action("compliance", "install_baseline", {})
    assert out["ok"]
    assert read(tmp_path, cfg.ISSUE) == notices.CUI
    assert ctx.runner.ran("aide", "--init")                        # the baseline of the pristine system
    assert ctx.runner.ran("oscap", "xccdf", "eval", "--remediate")
    remediate = next(c for c in ctx.runner.find("oscap") if "--remediate" in c.cmd)
    assert "xccdf_org.quorate_profile_quorate_stig_fix" in remediate.cmd
    assert not ctx.runner.ran("usbguard", "generate-policy")       # made at setup, not from the installer stick
    assert not ctx.runner.ran("setenforce")
    assert ctx.store.state("compliance")["applied_at"]
    saved = json.loads(read(tmp_path, "/etc/quorate/setup.json"))
    assert saved["modules"]["compliance"]["profile"].endswith("_stig")


def test_only_dod_editions_have_it(tmp_path):
    for edition in CONSUMER:
        ctx = Context.dry(tmp_path / edition, edition=edition)
        assert "compliance" not in Engine(ctx).by_id


def test_schema_is_valid_and_says_not_accredited(tmp_path):
    ctx = dod(tmp_path)
    schema = Engine(ctx).schema()
    mod = next(m for m in schema["modules"] if m["id"] == "compliance")
    keys = [f.get("key") for f in mod["fields"]]
    assert {"level", "notice", "baseline", "idle_minutes", "usbguard", "aide", "fapolicyd"} <= set(keys)
    assert "not accredited for classified" in json.dumps(mod)
    assert mod["group"] == "Security" and mod["optional"] is False
