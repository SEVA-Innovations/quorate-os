"""The first-run wizard (U5): its fixtures follow A1's real engine, the actions it calls are the blueprint's 3.9a
contracts, its stylesheet is offline, and the notices it offers exist. The jsdom flows are in tests/ui/firstrun.test.mjs
(run by tests/ui/run.sh, which test_ui_design_system.py runs)."""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "src/cockpit/quorate/ui"
FIXTURES = ROOT / "tests/ui/fixtures/firstrun"


def test_fixtures_match_the_engine():
    r = subprocess.run([sys.executable, "tests/ui/tools/make-firstrun-fixtures.py", "--check"], cwd=ROOT,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_actions_are_the_blueprint_contracts():
    blueprint = (ROOT / "docs/BLUEPRINT.md").read_text()
    section = blueprint[blueprint.index("### 3.9a"):blueprint.index("### 3.10")]
    contracts = set(re.findall(r"^\| `([a-z-]+)` \| `([a-z_]+)` \|", section, re.M))
    plan = (UI / "firstrun-plan.js").read_text()
    used = set(re.findall(r'(\w+): \{ module: "([a-z-]+)", action: "([a-z_]+)"', plan))
    assert used, "QUEUES not found"
    for _kind, module, action in used:
        assert (module, action) in contracts, f"{module} {action} is not in blueprint 3.9a"
    again = set(re.findall(r'module: "([a-z-]+)", action: "[a-z_]+", again: "([a-z_]+)"', plan))
    for module, action in again:
        assert (module, action) in contracts, f"{module} {action} is not in blueprint 3.9a"
    # payload keys: exactly the documented ones
    assert 'return { username: item.username, name: item.name, email: item.email || "", groups: item.groups || [] };' in plan
    assert "return { owner: item.owner, name: item.name, kind: item.kind };" in plan


def test_stylesheet_is_offline_and_tokens_only():
    css = (UI / "firstrun.css").read_text()
    assert not re.search(r"url\(", css), "no images or fonts from the stylesheet"
    assert not re.search(r"#[0-9a-fA-F]{6}\b", css.replace("#FFFFFF", "")), "colors come from tokens.css"
    js = (UI / "firstrun.js").read_text()
    assert 'new URL("./firstrun.css", import.meta.url)' in js


def test_notice_choices_exist_and_levels_are_the_two():
    notices = ROOT / "src/desktop/dod/notices"
    for edition in ("dod-server", "dod-desktop"):
        schema = json.loads((FIXTURES / f"schema-{edition}.json").read_text())
        comp = next(m for m in schema["modules"] if m["id"] == "compliance")
        fields = {f["key"]: f for f in comp["fields"] if f.get("key")}
        level = fields.get("classification") or fields["level"]          # S4's module calls it `level`
        assert sorted(o["value"] for o in level["options"]) == ["CUI", "UNCLASSIFIED"]
        fallback = {"dod": "dod-notice-and-consent.txt", "cui": "cui-system-use.txt"}
        for o in fields["notice"]["options"]:
            if o["value"] == "custom":
                continue
            assert (notices / (o.get("file") or fallback[o["value"]])).is_file(), o["value"]
        remote = next(m for m in schema["modules"] if m["id"] == "remote-access")
        assert remote["default_enabled"] is False, "no WireGuard by default on DOD"


def test_no_secrets_or_people_tables_in_the_contract_fixtures():
    for path in FIXTURES.glob("schema-*.json"):
        schema = json.loads(path.read_text())
        for m in schema["modules"]:
            for f in m["fields"]:
                assert f["type"] != "password" or "value" not in f, path.name
                if m["id"] in ("identity", "logins", "vault"):
                    assert f["type"] != "table", f"{path.name}: {m['id']} lists are made with 3.9a actions"


def test_notices_package_for_both_dod_editions():
    """The notice templates ship in quorate-notices (U6, wave 3) so DOD Server has them too; DOD Desktop requires it."""
    spec = (ROOT / "rpms/quorate-notices.spec").read_text()
    assert spec.splitlines()[0].startswith("# quorate-source: src/desktop/dod/notices")
    assert "BuildArch:      noarch" in spec and "%{_datadir}/quorate/notices/" in spec
    dod = (ROOT / "rpms/quorate-desktop-dod.spec").read_text()
    assert "Requires:       quorate-notices = %{version}-%{release}" in dod
    assert "%{_datadir}/quorate/notices/" not in dod.split("%files", 1)[1], "one owner for the notice files"
    assert sorted(p.name for p in (ROOT / "src/desktop/dod/notices").glob("*.txt")) == ["cui-system-use.txt",
                                                                                         "dod-notice-and-consent.txt"]
