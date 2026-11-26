"""S4: the NIST SP 800-171 Rev. 2 catalog (110 requirements, CMMC points and POA&M rules, Quorate's assessment)."""
from __future__ import annotations

import collections
import re

from compliance_fixtures import ROOT  # noqa: F401  (sets sys.path)
from quorate.modules import _compliance_catalog as catalog
from quorate.modules import _compliance_checks as checks

FAMILY_COUNTS = {"AC": 22, "AT": 3, "AU": 9, "CM": 9, "IA": 11, "IR": 3, "MA": 6, "MP": 9, "PS": 2, "PE": 6,
                 "RA": 3, "CA": 4, "SC": 16, "SI": 7}


def test_all_110_requirements_once_in_order():
    reqs = catalog.requirements()
    ids = [r["id"] for r in reqs]
    assert len(ids) == 110 == len(set(ids))
    assert ids[0] == "3.1.1" and ids[-1] == "3.14.7" and "3.13.11" in ids
    assert collections.Counter(r["family_id"] for r in reqs) == FAMILY_COUNTS
    assert set(catalog.ASSESS) == set(ids)
    for r in reqs:
        assert re.fullmatch(r"3\.\d{1,2}\.\d{1,2}", r["id"]) and r["text"].endswith(".") and "[" not in r["text"]
        assert r["cmmc"] == f"{r['family_id']}.L2-{r['id']}"
        assert r["kind"] in ("basic", "derived")


def test_known_texts_are_nist_word_for_word():
    by = {r["id"]: r["text"] for r in catalog.requirements()}
    assert by["3.13.11"] == "Employ FIPS-validated cryptography when used to protect the confidentiality of CUI."
    assert by["3.8.7"] == "Control the use of removable media on system components."
    assert by["3.1.9"] == "Provide privacy and security notices consistent with applicable CUI rules."


def test_cmmc_points_add_up_to_the_methodology():
    """32 CFR 170.24: 110 requirements, minimum score 110 - 313 = -203 (3.12.4 has no points)."""
    reqs = catalog.requirements()
    assert sum(r["points"] for r in reqs) == 313
    assert catalog.points("3.1.1") == 5 and catalog.points("3.13.8") == 3 and catalog.points("3.1.3") == 1
    assert catalog.points("3.12.4") == 0 and catalog.points("3.5.3") == 5 and catalog.points("3.13.11") == 5
    assert sum(1 for r in reqs if r["points"] == 5) == 44 and sum(1 for r in reqs if r["points"] == 3) == 14


def test_poam_rules():
    assert catalog.poam_eligible("3.1.3") and not catalog.poam_eligible("3.1.1")          # 1 point / 5 points
    assert not catalog.poam_eligible("3.13.8")                                              # 3 points
    assert catalog.poam_eligible("3.13.11", partly_done=True)                               # used, not validated
    assert not catalog.poam_eligible("3.13.11")                                             # no encryption at all
    for never in ("3.1.20", "3.1.22", "3.10.3", "3.10.4", "3.10.5", "3.12.4"):
        assert not catalog.poam_eligible(never)


def test_assessment_is_complete_and_uses_real_checks():
    owners = collections.Counter()
    for req_id, a in catalog.ASSESS.items():
        assert a["owner"] in ("system", "shared", "org"), req_id
        assert a["none"] in ("partial", "not_met"), req_id
        for check in a["checks"]:
            assert check in checks.CHECKS, (req_id, check)
        assert a["org"].strip(), f"{req_id}: say what the organisation does"
        if a["owner"] == "system":
            assert a["checks"], f"{req_id}: a system requirement needs evidence"
        owners[a["owner"]] += 1
    # the organisation's part is said plainly: policy, people, physical security are never Quorate's
    for fam in ("3.2.", "3.9.", "3.10.", "3.6."):
        assert all(catalog.ASSESS[r]["owner"] == "org" for r in catalog.ASSESS if r.startswith(fam)), fam
    assert owners["org"] >= 35 and owners["system"] >= 30


def test_every_check_has_a_title():
    assert set(checks.CHECKS) <= set(checks.TITLES)
