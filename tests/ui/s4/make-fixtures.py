#!/usr/bin/python3
"""S4: fixtures for the Compliance and Files pages, made by the real modules in dry runs (a hardened DOD machine
with a finished scan and AIDE check; a consumer server with group folders), merged into U1's status fixtures.

  python3 tests/ui/s4/make-fixtures.py        writes tests/ui/s4/*.json
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "src"))

from compliance_fixtures import dod, request, server  # noqa: E402
from quorate.engine import Engine  # noqa: E402

SMALL = REPO / "tests/data/compliance/results-small.xml"
FAKE_FAILED = [("partition_for_var_log_audit", "high"), ("grub2_password", "high"),
               ("accounts_password_set_max_life_existing", "medium"), ("sshd_set_max_sessions", "medium"),
               ("audit_rules_suid_auid_privilege_function", "medium"), ("file_permissions_sshd_private_key", "low")]


def dod_fixture(edition: str) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="s4-fix-"))
    ctx = dod(tmp, edition)
    if edition == "dod-desktop":
        (tmp / "etc/quorate/smartcard").mkdir(parents=True, exist_ok=True)
        (tmp / "etc/quorate/smartcard/state.json").write_text('{"enabled": true, "required": true}')
        (tmp / "usr/share/sddm/themes/quorate-field").mkdir(parents=True, exist_ok=True)
        (tmp / "usr/share/sddm/themes/quorate-field/Main.qml").write_text("// theme\n")
    ctx.runner.on("systemctl", "is-active", "quorate-aide.service", stdout="inactive\n")
    engine = Engine(ctx)
    assert engine.apply(request(compliance={"fapolicyd": "enforce"}, files={"enabled": True,
                                                                         "group_folders": ["cui-users", "cipher-analysts"]}),
                        only=["compliance", "files"]), ctx.lines
    view = ctx.scoped("compliance")
    # a finished baseline scan and a clean AIDE check, as a week of running gives them
    now = time.time() - 3 * 3600
    last = {"started_at": now - 420, "finished_at": now, "profile": "xccdf_org.quorate_profile_quorate_stig",
            "profile_title": "DISA STIG" + (" with GUI" if edition == "dod-desktop" else ""), "passed": 287, "failed": 6,
            "high": 2, "score": 94.2, "report": "/var/lib/quorate/compliance/scans/20261126-031512/report.html",
            "failed_rules": [{"id": r, "title": r.replace("_", " ").capitalize(), "severity": s} for r, s in FAKE_FAILED]}
    (tmp / "var/lib/quorate/compliance").mkdir(parents=True, exist_ok=True)
    (tmp / "var/lib/quorate/compliance/last-scan.json").write_text(json.dumps(last))
    (tmp / "var/lib/aide").mkdir(parents=True, exist_ok=True)
    (tmp / "var/lib/aide/aide.db.gz").write_bytes(b"db")
    (tmp / "var/lib/quorate/compliance/aide").mkdir(parents=True, exist_ok=True)
    (tmp / "var/lib/quorate/compliance/aide/last.json").write_text(json.dumps(
        {"at": time.time() - 5 * 3600, "ok": True, "added": 0, "removed": 0, "changed": 0, "error": None}))
    ctx.runner.on("systemctl", "is-active", "fapolicyd", stdout="active\n")
    st = engine.status()
    matrix = engine.action("compliance", "matrix", {})["values"]["matrix"]
    files_st = st["modules"]["files"]
    files_st.update(web_running=True, volume={"total": 3_840_000_000_000, "used": 912_000_000_000,
                                              "free": 2_928_000_000_000}, file_passwords=["admin"])
    files_st["shares"][1]["members"] = ["admin", "bchen", "mlopez"]
    shutil.rmtree(tmp, ignore_errors=True)
    return {"compliance": st["modules"]["compliance"], "files": files_st, "matrix": matrix}


def consumer_fixture() -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="s4-fix-"))
    ctx = server(tmp)
    (tmp / "etc/group").write_text("root:x:0:\nwheel:x:10:admin\nadmin:x:1000:\nmedia:x:13000:admin\n"
                                   "family:x:2001:admin,sam,ria\nguests:x:2002:kai\n")
    engine = Engine(ctx)
    assert engine.apply(request(share={"enabled": True, "password": "media-share-pw-1"},
                                files={"enabled": True, "group_folders": ["family", "guests"]}),
                        only=["share", "files"]), ctx.lines
    st = engine.status()["modules"]["files"]
    st.update(web_running=True, smb_running=True, filebrowser=True, file_passwords=["admin", "sam"],
              volume={"total": 14_000_000_000_000, "used": 9_100_000_000_000, "free": 4_900_000_000_000})
    shutil.rmtree(tmp, ignore_errors=True)
    return {"files": st}


def main() -> None:
    out = {}
    for ed in ("dod-server", "dod-desktop"):
        out[ed] = dod_fixture(ed)
    out["consumer-server"] = consumer_fixture()
    out["consumer-desktop"] = out["consumer-server"]
    for ed, data in out.items():
        base = json.loads((REPO / f"tests/ui/fixtures/status-{ed}.json").read_text())
        for mod in ("compliance", "files"):
            if mod in data:
                base["modules"][mod] = data[mod]
        if "compliance" in data:
            base["classification"] = data["compliance"]["classification"]
        (HERE / f"status-{ed}.json").write_text(json.dumps(base, indent=1) + "\n")
        if "matrix" in data:
            (HERE / f"matrix-{ed}.json").write_text(json.dumps(data["matrix"], indent=1) + "\n")
    print("wrote", sorted(p.name for p in HERE.glob("*.json")))


if __name__ == "__main__":
    main()
