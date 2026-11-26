"""S4: the notice before sign-in is U3's text, word for word, and the chosen one reaches every surface."""
from __future__ import annotations

import hashlib
import re

import pytest

from compliance_fixtures import ROOT, apply_compliance, dod, module
from quorate.errors import SetupError
from quorate.modules import _compliance_config as cfg
from quorate.modules import _compliance_notices as notices

U3 = ROOT / "src/desktop/dod/notices"


def test_the_texts_are_u3s_word_for_word():
    assert notices.DOD == (U3 / "dod-notice-and-consent.txt").read_text()
    assert notices.CUI == (U3 / "cui-system-use.txt").read_text()
    # U3 pins the DoD text (DISA RHEL-09-211020 check text); it must stay that file
    assert hashlib.sha256(notices.DOD.encode()).hexdigest() == \
        "998e7013530b712ebfc901d5e3279815b08534637dd52d080f7419ac042b2aa8"


def test_banner_regex_matches_the_text_the_way_scanners_do():
    rx = cfg.banner_regex(notices.DOD)
    assert re.match(rx, " ".join(notices.DOD.split()).replace(" ", "\n", 3)) or re.match(rx, notices.DOD.strip())
    assert not re.match(rx, notices.CUI.strip())


@pytest.mark.parametrize("kind", ["dod", "cui"])
def test_the_chosen_notice_reaches_every_surface(tmp_path, kind):
    ctx = dod(tmp_path)
    apply_compliance(ctx, notice=kind)
    want = notices.TEMPLATES[kind]
    for path in (cfg.NOTICE, cfg.ISSUE, cfg.ISSUE_COCKPIT):
        assert (tmp_path / path.lstrip("/")).read_text() == want, path
    st = ctx.store
    engine, ok = apply_compliance(ctx, notice=kind)
    status = engine.status()["modules"]["compliance"]
    assert status["consent_text"] == want.strip() and status["notice_kind"] == kind
    check = next(c for c in status["checks"] if c["id"] == "login_notice")
    # R1-009: with Accounts off the apps show their own sign-in pages, without the notice
    assert check["state"] == "partial" and "the apps' own sign-in pages" in check["detail"]
    # Accounts on: the identity module put this notice on the single sign-on page (what it records)
    from quorate.modules import _idhelpers as idh
    st.state("identity").update(enabled=True, ok=True, applied_at="now")
    idh.record_login_notice(ctx)
    check = next(c for c in engine.status()["modules"]["compliance"]["checks"] if c["id"] == "login_notice")
    assert check["state"] == "met" and "SSH" in check["detail"] and "Control Center" in check["detail"]
    assert "web sign-in (single sign-on)" in check["detail"]
    assert idh.login_notice_settings(ctx)["displayNameHtml"].startswith('<div class="quorate-notice">')


def test_installed_templates_win_over_the_copies(tmp_path):
    ctx = dod(tmp_path)
    folder = tmp_path / cfg.NOTICE_TEMPLATES.lstrip("/")
    folder.mkdir(parents=True)
    (folder / "cui-system-use.txt").write_text("Authorized use only.\nMonitored.\n")
    apply_compliance(ctx)
    assert (tmp_path / "etc/issue").read_text() == "Authorized use only.\nMonitored.\n"


def test_own_text_through_the_page(tmp_path):
    ctx = dod(tmp_path)
    engine, ok = apply_compliance(ctx)
    mod, view = module(engine), ctx.scoped("compliance")
    out = mod.set_notice(view, {"kind": "custom", "text": "ACME Corp system.\r\nAuthorized use only.  \n"})
    assert out["values"]["consent_text"] == "ACME Corp system.\nAuthorized use only.\n"
    assert (tmp_path / "etc/issue.cockpit").read_text() == "ACME Corp system.\nAuthorized use only.\n"
    assert ctx.store.config("compliance")["notice"] == "custom"
    engine, ok = apply_compliance(ctx)                               # Apply keeps the own text
    assert ok and (tmp_path / "etc/issue").read_text().startswith("ACME Corp")
    for bad in ("", "a\\nb", "x\x07y", "y" * 9000):
        with pytest.raises(SetupError):
            mod.set_notice(view, {"kind": "custom", "text": bad})
    templates = mod.notice_templates(view, {})["values"]["templates"]
    assert templates["dod"]["text"] == notices.DOD


def test_cockpit_conf_keeps_other_settings():
    existing = "[WebService]\nOrigins = https://quorate:9090\n\n[Session]\nIdleTimeout=30\nBanner=/old\nOther=1\n"
    out = cfg.cockpit_conf(existing, 10)
    assert "Origins = https://quorate:9090" in out and "Other=1" in out
    assert out.count("IdleTimeout=") == 1 and "IdleTimeout=10" in out and "Banner=/etc/issue.cockpit" in out
    assert cfg.cockpit_conf(out, 10) == out
