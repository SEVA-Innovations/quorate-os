"""R1-005 fixed: Home (status.modules.compliance.controls) and the Compliance page (the matrix action) print the same
count, made once by the compliance module, and the other modules' claims are collected again at the end of every
apply (not only by Heal's daily upkeep). python3 -m pytest tests/review/test_r1_compliance_counts.py"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from compliance_fixtures import dod  # noqa: E402
from coretools import request  # noqa: E402

from quorate.engine import Engine  # noqa: E402

KEYS = ("met", "partial", "org", "not_met", "total", "system", "score", "sentence")


def test_home_and_the_compliance_page_say_the_same(tmp_path):
    ctx = dod(tmp_path)
    engine = Engine(ctx)
    assert engine.apply(request(compliance={}, stacks={}))
    claims = json.loads((tmp_path / "var/lib/quorate/compliance/claims.json").read_text())
    assert claims.get("collected_at") and claims.get("modules"), "collected at the end of the apply"
    home = Engine(ctx).status()["modules"]["compliance"]["controls"]
    page = engine.action("compliance", "matrix", {})["values"]["matrix"]["summary"]
    assert {k: home[k] for k in KEYS} == {k: page[k] for k in KEYS}
    assert home["sentence"] == f"{home['met']} of 110 requirements met by Quorate ({home['org']} are your organisation's)"
    assert home["system"] == 110 - home["org"] and home["score"] == round(100 * home["met"] / 110)
    assert home["claims_at"] and home["claims_at"].endswith("Z")


def test_an_apply_of_another_part_refreshes_the_claims(tmp_path):
    ctx = dod(tmp_path)
    engine = Engine(ctx)
    assert engine.apply(request(compliance={}, stacks={}))
    path = tmp_path / "var/lib/quorate/compliance/claims.json"
    path.write_text(json.dumps({"claims": {}, "modules": [], "collected_at": 1}))
    Engine(ctx).apply(request(stacks={}), only=["stacks"])
    assert json.loads(path.read_text())["collected_at"] > 1
