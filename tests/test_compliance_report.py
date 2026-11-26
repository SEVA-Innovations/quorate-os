"""S4: the exported evidence report (HTML, JSON, CSV for the SSP/POA&M), scans, AIDE; and that nothing claims
certification."""
from __future__ import annotations

import csv
import io
import json
import shutil
from pathlib import Path

from compliance_fixtures import ROOT, apply_compliance, dod, module
from quorate.modules import _compliance_config as cfg
from quorate.modules import _compliance_matrix as matrix

SMALL = ROOT / "tests/data/compliance/results-small.xml"


def fake_oscap(tmp_path):
    """oscap that writes a (small, real-derived) XCCDF results file where it was told to."""
    def reply(cmd, _input):
        out = Path(cmd[cmd.index("--results") + 1])
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(SMALL, out)
        (out.parent / "report.html").write_text("<html>oscap report</html>")
        return 2, "", ""
    return reply


def test_parse_real_results():
    parsed = cfg.parse_results(SMALL)
    assert parsed["profile"] == "xccdf_org.quorate_profile_quorate_stig"
    s = cfg.scan_summary(parsed)
    assert s["passed"] == 3 and s["failed"] == 2 and s["requirements"]["3.4.8"] == {"pass": 3, "fail": 1, "other": 0}
    assert s["failed_rules"][0]["severity"] == "high"


def test_scan_now_and_the_scheduled_scan(tmp_path):
    ctx = dod(tmp_path)
    engine, ok = apply_compliance(ctx)
    mod = module(engine)
    view = ctx.scoped("compliance")
    assert mod.scan_now(view, {})["ok"]
    assert ctx.runner.ran("systemctl", "start", "--no-block", "quorate-compliance-scan.service")
    ctx.runner.on("oscap", reply=fake_oscap(tmp_path))
    out = mod.scan_run(view, {})
    assert out["ok"] and "3 rules pass, 2 fail" in out["message"]
    last = json.loads((tmp_path / "var/lib/quorate/compliance/last-scan.json").read_text())
    assert last["failed"] == 2 and last["high"] == 2 and last["report"].endswith("report.html")
    folder = tmp_path / last["folder"].lstrip("/")
    assert (folder / "summary.json").exists() and not (folder / "results.xml").exists()
    st = engine.status()["modules"]["compliance"]
    check = next(c for c in st["checks"] if c["id"] == "scap")
    assert check["state"] == "partial" and "3 rules pass, 2 fail" in check["detail"]


def test_old_scans_are_pruned(tmp_path):
    ctx = dod(tmp_path)
    engine, ok = apply_compliance(ctx)
    scans = tmp_path / "var/lib/quorate/compliance/scans"
    for i in range(15):
        (scans / f"2026010{i:02d}-000000").mkdir(parents=True)
    module(engine).prune_scans(ctx.scoped("compliance"))
    assert len(list(scans.iterdir())) == 12


def test_aide_baseline_check_and_accept(tmp_path):
    ctx = dod(tmp_path)
    engine, ok = apply_compliance(ctx)
    mod, view = module(engine), ctx.scoped("compliance")

    def init(cmd, _in):
        (tmp_path / "var/lib/aide").mkdir(parents=True, exist_ok=True)
        (tmp_path / cfg.AIDE_DB_NEW.lstrip("/")).write_bytes(b"db")
        return 0, "AIDE initialized database at /var/lib/aide/aide.db.new.gz", ""
    ctx.runner.on("aide", "--init", reply=init)
    assert mod.aide_run(view, {})["ok"] and (tmp_path / cfg.AIDE_DB.lstrip("/")).exists()
    ctx.runner.on("aide", "--check", rc=4, stdout="Summary:\n  Added entries:\t0\n  Removed entries:\t0\n"
                                                  "  Changed entries:\t2\n---\nf   ...    : /etc/ssh/sshd_config\n")
    out = mod.aide_run(view, {})
    assert "2 files changed" in out["message"]
    check = next(c for c in engine.status()["modules"]["compliance"]["checks"] if c["id"] == "aide")
    assert check["state"] == "partial" and "2 changed files" in check["detail"]
    ctx.runner.on("aide", "--update", reply=init)
    assert mod.aide_accept(view, {})["ok"]
    check = next(c for c in engine.status()["modules"]["compliance"]["checks"] if c["id"] == "aide")
    assert check["state"] == "met"                                   # the accepted state is the new baseline


def test_export_report_is_honest_and_complete(tmp_path):
    ctx = dod(tmp_path)
    engine, ok = apply_compliance(ctx)
    ctx.runner.on("oscap", reply=fake_oscap(tmp_path))
    module(engine).scan_run(ctx.scoped("compliance"), {})
    out = engine.action("compliance", "export_report", {})
    assert out["ok"] and "not a certification" in out["message"]
    paths = out["values"]["report"]
    for kind in ("html", "csv", "json"):
        assert (tmp_path / paths[kind].lstrip("/")).exists()
    html = out["values"]["html"]
    assert matrix.forbidden_claims(html) == []
    assert "does not make an organisation CMMC certified" in html
    assert "not accredited for classified information" in html
    assert "SC.L2-3.13.11" in html and "POA&amp;M" in html and "AlmaLinux 10" in html
    assert "Revision 2" in html and "Rev. 3" in html
    assert "sysctl_net_ipv4_conf_all_forwarding" in html          # deviations are listed with their reasons
    assert "3 rules pass, 2 fail" in html
    rows = list(csv.reader(io.StringIO(out["values"]["csv"])))
    assert rows[0] == matrix.CSV_COLUMNS and len(rows) == 111
    states = {r[0]: r[6] for r in rows[1:]}
    assert states["3.13.11"] == "Not met / POA&M" and states["3.2.1"] == "Organisation"
    by = {r[0]: r for r in rows[1:]}
    assert by["3.13.11"][10] == "yes" and by["3.13.11"][11] == "3"
    data = json.loads((tmp_path / paths["json"].lstrip("/")).read_text())
    assert len(data["rows"]) == 110 and data["summary"]["total"] == 110
    assert out["values"]["summary"]["organisation"] == data["summary"]["org"]


def test_report_wording_never_claims_certification():
    for text in (matrix.DISCLAIMER, matrix.FIPS_POSITION, matrix.REVISION_NOTE, matrix.NOT_ACCREDITED,
                 *matrix.LABELS.values()):
        assert matrix.forbidden_claims(text) == [], text
    assert matrix.forbidden_claims("Quorate makes you CMMC certified.")
    assert matrix.forbidden_claims("This system is fully compliant.")
    assert matrix.forbidden_claims("The crypto is FIPS-validated.")
    # and the page and module never say so either
    for path in ("src/quorate/modules/compliance.py", "src/cockpit/quorate/pages/compliance.js"):
        text = (ROOT / path).read_text()
        assert matrix.forbidden_claims(text) == [], path
