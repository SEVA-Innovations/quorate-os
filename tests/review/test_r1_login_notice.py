"""R1-009 fixed: the chosen system-use notice is on the single sign-on page (Keycloak's realm heading, shown above
every sign-in form of the realm), and 3.1.9 is "met" only when every sign-in surface shows it (CIPHER's own page
cannot, so a DOD machine with CIPHER says partial and names it). python3 -m pytest tests/review/test_r1_login_notice.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from compliance_fixtures import apply_compliance, dod  # noqa: E402
from s2tools import box  # noqa: E402

from quorate.engine import Engine  # noqa: E402
from quorate.modules import _idhelpers as idh  # noqa: E402

NOTICE = "You are accessing an information system that holds CUI.\nUse is monitored.\n\nUnauthorized use <is> refused.\n"


def login_check(ctx):
    return next(c for c in Engine(ctx).status()["modules"]["compliance"]["checks"] if c["id"] == "login_notice")


def test_the_sign_in_page_carries_the_notice(tmp_path):
    ctx, kc = box(tmp_path, "dod-server")
    (tmp_path / "etc/quorate").mkdir(parents=True, exist_ok=True)
    (tmp_path / "etc/quorate/notice.txt").write_text(NOTICE)
    Engine(ctx).apply({"modules": {}}, only=["identity"])        # the end of an apply syncs it (registry commit)
    realm = kc.get_realm() if hasattr(kc, "get_realm") else None
    shown = (realm or {}).get("displayNameHtml") or idh.login_notice_settings(ctx)["displayNameHtml"]
    assert "Use is monitored." in shown and "&lt;is&gt;" in shown and "<is>" not in shown
    mark = ctx.read_json(idh.LOGIN_NOTICE_MARK, {})
    assert mark["sha256"] == idh.notice_digest(NOTICE)


def test_a_changed_notice_is_not_met_until_the_sign_in_page_shows_it(tmp_path):
    ctx = dod(tmp_path)
    apply_compliance(ctx, notice="cui")
    ctx.store.state("identity").update(enabled=True, ok=True, applied_at="now")
    idh.record_login_notice(ctx)
    assert login_check(ctx)["state"] == "met"
    (tmp_path / "etc/quorate/notice.txt").write_text((tmp_path / "etc/quorate/notice.txt").read_text() + "More.\n")
    for f in ("etc/issue", "etc/issue.cockpit"):
        (tmp_path / f).write_text((tmp_path / "etc/quorate/notice.txt").read_text())
    check = login_check(ctx)
    assert check["state"] == "partial" and "web sign-in" in check["detail"]


def test_cipher_on_dod_is_named(tmp_path):
    ctx = dod(tmp_path)
    apply_compliance(ctx, notice="dod")
    ctx.store.state("identity").update(enabled=True, ok=True, applied_at="now")
    ctx.store.state("cipher").update(enabled=True)
    idh.record_login_notice(ctx)
    check = login_check(ctx)
    assert check["state"] == "partial" and "CIPHER's own sign-in page" in check["detail"]
