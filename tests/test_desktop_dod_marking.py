"""Classification banner config parser, notices and the desktop sync (Quorate DOD Desktop, U3). No root needed."""
import hashlib
import json
import os
import re
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
DOD = os.path.join(REPO, "src", "desktop", "dod")
sys.path.insert(0, os.path.join(DOD, "lib"))

from quorate_dod_desktop import marking, notice, sync  # noqa: E402
from quorate_dod_desktop.util import Context, ini_quote  # noqa: E402


def make_root(tmp_path, classification=None, notice_text=None, summary=None):
    root = tmp_path / "root"
    nd = root / "usr/share/quorate/notices"
    nd.mkdir(parents=True)
    for name in ("dod-notice-and-consent.txt", "cui-system-use.txt"):
        (nd / name).write_text(open(os.path.join(DOD, "notices", name), encoding="utf-8").read(), encoding="utf-8")
    (root / "etc/quorate").mkdir(parents=True)
    if classification is not None:
        (root / "etc/quorate/classification.json").write_text(
            classification if isinstance(classification, str) else json.dumps(classification))
    if notice_text is not None:
        (root / "etc/quorate/notice.txt").write_text(notice_text, encoding="utf-8")
    if summary is not None:
        (root / "run/quorate").mkdir(parents=True)
        (root / "run/quorate/summary.json").write_text(json.dumps(summary))
    return Context(root=str(root))


# --- levels and colors ---------------------------------------------------------------------------------------

def test_levels_match_brand_tokens():
    tokens = json.load(open(os.path.join(REPO, "src", "brand", "tokens.json"), encoding="utf-8"))
    cls = {k: v for k, v in tokens["classification"].items() if not k.startswith("_")}
    assert set(cls) == set(marking.LEVELS) == {"UNCLASSIFIED", "CUI"}
    for k, v in cls.items():
        assert marking.LEVELS[k]["bg"] == v["bg"] and marking.LEVELS[k]["fg"] == v["fg"]


@pytest.mark.parametrize("raw,level,text", [
    ({"level": "CUI"}, "CUI", "CUI"),
    ({"level": "UNCLASSIFIED"}, "UNCLASSIFIED", "UNCLASSIFIED"),
    ({"level": " cui "}, "CUI", "CUI"),
    ({"level": "unclassified", "text": "UNCLASSIFIED // Lab network"}, "UNCLASSIFIED", "UNCLASSIFIED // Lab network"),
    ({"level": "CUI", "text": "CUI//SP-PRVCY"}, "CUI", "CUI//SP-PRVCY"),
    ({"level": "CUI", "text": "  CONTROLLED   UNCLASSIFIED INFORMATION "}, "CUI", "CONTROLLED UNCLASSIFIED INFORMATION"),
    ({"level": "CUI", "text": "CUI//NOFORN"}, "CUI", "CUI//NOFORN"),
])
def test_parse_valid(raw, level, text):
    m, problems = marking.parse(raw)
    assert problems == []
    assert (m["level"], m["text"]) == (level, text)
    assert m["bg"] == marking.LEVELS[level]["bg"]
    assert "not accredited for classified" in m["note"]


@pytest.mark.parametrize("raw", [
    {"level": "SECRET"}, {"level": "TOP SECRET"}, {"level": "Confidential"}, {"level": "TS//SCI"},
    {"level": "S//NF"}, {"level": "restricted"}, {"level": ""}, {"level": 3}, {}, None, [], "CUI",
])
def test_parse_refuses_and_falls_back_to_cui(raw):
    m, problems = marking.parse(raw)
    assert m["level"] == "CUI" and m["text"] == "CUI" and m["bg"] == "#502B85"
    if raw != {}:
        assert problems


@pytest.mark.parametrize("text", ["SECRET//NOFORN", "CUI but actually SECRET", "TOP SECRET", "S//REL TO USA",
                                  "UNCLASSIFIED", "Hello", "CUI\x07", "CUI " + "x" * 200])
def test_parse_bad_text_keeps_level_text(text):
    m, problems = marking.parse({"level": "CUI", "text": text})
    assert m["level"] == "CUI" and m["text"] == "CUI" and problems


def test_bottom_must_be_bool():
    assert marking.parse({"level": "CUI", "bottom": True})[0]["bottom"] is True
    m, p = marking.parse({"level": "CUI", "bottom": "yes"})
    assert m["bottom"] is False and p


def test_load_broken_json(tmp_path):
    ctx = make_root(tmp_path, classification="{not json")
    m = marking.load(ctx)
    assert m["level"] == "CUI" and "not valid JSON" in m["problems"][0]


def test_classification_cli(tmp_path, capsys):
    ctx = make_root(tmp_path)
    assert marking.main(["--root", ctx.root, "set", "unclassified", "--bottom"]) == 0
    doc = json.loads(open(ctx.path(marking.CONFIG_PATH)).read())
    assert doc == {"level": "UNCLASSIFIED", "bottom": True}
    assert oct(os.stat(ctx.path(marking.CONFIG_PATH)).st_mode & 0o777) == "0o644"
    out = capsys.readouterr().out
    assert "not accredited for classified information" in out
    assert marking.main(["--root", ctx.root, "set", "SECRET"]) == 1
    err = capsys.readouterr().err
    assert "classified" in err and "not accredited" in err
    assert json.loads(open(ctx.path(marking.CONFIG_PATH)).read())["level"] == "UNCLASSIFIED"
    assert marking.main(["--root", ctx.root, "--dry-run", "set", "CUI"]) == 0
    assert json.loads(open(ctx.path(marking.CONFIG_PATH)).read())["level"] == "UNCLASSIFIED"


# --- notices -------------------------------------------------------------------------------------------------

STIG_CHECK_TEXT_SHA256 = "70091adc2d42ea56c2e33143c22362cafa6409b6df88c7b465f5739746e3b4ac"


def test_dod_notice_is_the_exact_stig_text():
    text = open(os.path.join(DOD, "notices", "dod-notice-and-consent.txt"), encoding="utf-8").read()
    assert text.endswith(".\n") and not text.endswith("\n\n")
    # sha256 of the RHEL-09-211020 check text (DISA RHEL 9 STIG), without the final newline
    assert hashlib.sha256(text[:-1].encode("utf-8")).hexdigest() == STIG_CHECK_TEXT_SHA256
    assert text.startswith("You are accessing a U.S. Government (USG) Information System (IS) that is provided for "
                           "USG-authorized use only.")
    assert "interests--not for your personal benefit" in text


def test_notice_files_are_plain_text():
    for name in ("dod-notice-and-consent.txt", "cui-system-use.txt"):
        raw = open(os.path.join(DOD, "notices", name), "rb").read()
        raw.decode("utf-8")
        assert b"\r" not in raw and b"\t" not in raw
        assert notice.validate(raw.decode()) == raw.decode()


def test_cui_notice_covers_ac8_elements():
    t = open(os.path.join(DOD, "notices", "cui-system-use.txt"), encoding="utf-8").read().lower()
    for words in ("authorized use", "monitored", "recorded", "audited", "unauthorized", "penalties", "consent",
                  "controlled unclassified information", "800-171", "32 cfr part 2002"):
        assert words in t


def test_active_notice_defaults_and_kinds(tmp_path):
    ctx = make_root(tmp_path)
    n, problems = notice.active(ctx)
    assert n["kind"] == "cui" and problems
    assert notice.use_template(ctx, "dod")
    n, problems = notice.active(ctx)
    assert n["kind"] == "dod" and not problems and n["heading"] == "U.S. Government information system"
    assert open(ctx.path("/etc/quorate/notice.txt")).read().startswith("You are accessing")
    notice.use_text(ctx, "Our own words.\r\n\r\nSecond paragraph.   \n\n\n")
    n, _ = notice.active(ctx)
    assert n["kind"] == "custom" and n["text"] == "Our own words.\n\nSecond paragraph.\n"
    with pytest.raises(notice.NoticeError):
        notice.use_text(ctx, "  \n ")
    with pytest.raises(notice.NoticeError):
        notice.use_text(ctx, "bell \x07")
    with pytest.raises(notice.NoticeError):
        notice.use_text(ctx, "x" * 9000)


def test_notice_cli(tmp_path, capsys):
    ctx = make_root(tmp_path)
    assert notice.main(["--root", ctx.root, "use", "dod"]) == 0
    assert notice.main(["--root", ctx.root, "show"]) == 0
    out = capsys.readouterr().out
    assert "Standard Mandatory DoD Notice and Consent Banner" in out and "USG-authorized use only" in out


# --- sync ----------------------------------------------------------------------------------------------------

def qsettings_unescape(value):
    """Reverse of ini_quote, as Qt's QSettings INI reader does for quoted strings."""
    assert value.startswith('"') and value.endswith('"')
    out, i, v = [], 0, value[1:-1]
    while i < len(v):
        c = v[i]
        if c == "\\":
            n = v[i + 1]
            out.append({"n": "\n", "t": "\t", "\\": "\\", '"': '"'}[n])
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def read_ini(path):
    vals = {}
    for line in open(path, encoding="utf-8"):
        line = line.rstrip("\n")
        if "=" in line and not line.startswith(("#", "[")):
            k, v = line.split("=", 1)
            vals[k] = qsettings_unescape(v) if v.startswith('"') else v
    return vals


def test_ini_quote_round_trip():
    s = 'He said "no"\\ then\nleft, again;\ttab  — ünïcode'
    assert qsettings_unescape(ini_quote(s)) == s
    assert "\n" not in ini_quote(s)


def test_sync_writes_every_surface(tmp_path):
    ctx = make_root(tmp_path, classification={"level": "CUI", "text": "CUI//SP-EXPT", "bottom": True},
                    summary={"domain": "corp.example", "hostname": "q1"})
    notice.use_template(ctx, "dod")
    res = sync.run(ctx)
    assert res["problems"] == []
    m = json.loads(open(ctx.path("/run/quorate/marking.json")).read())
    assert (m["level"], m["text"], m["bg"], m["bottom"]) == ("CUI", "CUI//SP-EXPT", "#502B85", True)
    ini = read_ini(ctx.path(sync.SDDM_CONF))
    assert ini["level"] == "CUI" and ini["markingText"] == "CUI//SP-EXPT" and ini["markingBottom"] == "true"
    assert ini["noticeKind"] == "dod" and ini["smartcard"] == "off"
    dod = open(os.path.join(DOD, "notices", "dod-notice-and-consent.txt"), encoding="utf-8").read()
    assert ini["noticeText"] == dod.rstrip("\n")
    u = json.loads(open(ctx.path(sync.URLS)).read())
    assert u["cipher"] == "https://cipher.corp.example/" and u["files_webdav"] == "webdavs://files.corp.example/"
    pol = json.loads(open(ctx.path(sync.FIREFOX_POLICIES)).read())["policies"]
    assert pol["DisableTelemetry"] is True and pol["DNSOverHTTPS"]["Enabled"] is False
    assert {"name": "CIPHER", "url": "https://cipher.corp.example/"} in pol["ManagedBookmarks"]
    assert pol["SecurityDevices"]["Add"]["Smart card (OpenSC)"].endswith("opensc-pkcs11.so")
    st = json.loads(open(ctx.path(sync.STATUS)).read())
    assert st["marking"]["level"] == "CUI" and st["notice"]["kind"] == "dod" and st["autologin"] is False
    assert sync.run(ctx)["changed"] == []          # idempotent


def test_sync_defaults_and_unsafe_urls(tmp_path):
    ctx = make_root(tmp_path, summary={"domain": "bad domain\"<x>", "urls": {
        "cipher": "javascript:alert(1)", "control_center": "https://q1.lab:9090/quorate", "files_webdav": None,
        "files_smb": "smb://q1.lab/cui"}})
    res = sync.run(ctx)
    u = json.loads(open(ctx.path(sync.URLS)).read())
    assert u["domain"] == "quorate.internal" and u["cipher"] == "https://cipher.quorate.internal/"
    assert u["control_center"] == "https://q1.lab:9090/quorate"
    assert "files_webdav" not in u and u["files_smb"] == "smb://q1.lab/cui"
    assert any("No classification" in p for p in res["problems"])
    assert read_ini(ctx.path(sync.SDDM_CONF))["level"] == "CUI"


def test_sync_routes_json_shapes(tmp_path):
    ctx = make_root(tmp_path, summary={"domain": "d.example"})
    os.makedirs(ctx.path("/etc/quorate"), exist_ok=True)
    open(ctx.path("/etc/quorate/routes.json"), "w").write(json.dumps(
        {"routes": [{"route": "cipher", "host": "analysis.d.example", "upstream": "http://127.0.0.1:8190"}]}))
    assert sync.urls(ctx)["cipher"] == "https://analysis.d.example/"
    open(ctx.path("/etc/quorate/routes.json"), "w").write(json.dumps({"files": {"host": "share.d.example"}}))
    assert sync.urls(ctx)["files"] == "https://share.d.example/"


def test_sync_flags_autologin(tmp_path):
    ctx = make_root(tmp_path, classification={"level": "UNCLASSIFIED"})
    os.makedirs(ctx.path("/etc/sddm.conf.d"))
    open(ctx.path("/etc/sddm.conf.d/zz-local.conf"), "w").write("[Autologin]\nUser=alice\nSession=plasma\n")
    res = sync.run(ctx)
    assert any("Automatic sign-in" in p for p in res["problems"])
    assert json.loads(open(ctx.path(sync.STATUS)).read())["autologin"] is True


def test_sync_dry_run_writes_nothing(tmp_path):
    ctx = make_root(tmp_path, classification={"level": "CUI"})
    ctx.dry_run = True
    sync.run(ctx)
    assert not os.path.exists(ctx.path("/run/quorate/marking.json"))
    assert "/run/quorate/marking.json" in ctx.writes


def test_sddm_theme_defaults_are_safe():
    """The theme's own defaults (used if the generated file is missing) must be CUI with the tokens' color."""
    conf = open(os.path.join(DOD, "sddm", "quorate-field", "theme.conf"), encoding="utf-8").read()
    assert re.search(r"^level=CUI$", conf, re.M) and re.search(r"^markingBg=#502B85$", conf, re.M)
    assert re.search(r"^showPower=false$", conf, re.M)
