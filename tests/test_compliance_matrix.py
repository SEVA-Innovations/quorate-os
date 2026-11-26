"""S4: the control matrix: Quorate's checks plus every module's status()["controls"], and the honest states."""
from __future__ import annotations

from compliance_fixtures import apply_compliance, dod, module
from quorate.module import Module
from quorate.modules import _compliance_catalog as catalog
from quorate.modules import _compliance_matrix as matrix


def check(state, cid="x"):
    return {"id": cid, "title": cid, "state": state, "detail": "d", "evidence": ""}


def req(rid):
    return next(r for r in catalog.requirements() if r["id"] == rid)


def test_ids_in_every_form_and_states_normalise():
    assert matrix.normalize_id("3.1.1") == "3.1.1"
    assert matrix.normalize_id("AC.L2-3.1.1") == "3.1.1"
    assert matrix.normalize_id("03.05.03") == "3.5.3"          # Rev. 3 numbering of the same requirement
    assert matrix.normalize_id("3.15.1") is None and matrix.normalize_id("SC-13") is None
    assert matrix.normalize_state("Not met") == "not_met" and matrix.normalize_state(True) == "met"
    assert matrix.normalize_state("N/A") == "na" and matrix.normalize_state("something odd") == "partial"


def test_claims_from_lists_dicts_and_bare_ids():
    claims, unknown = matrix.normalize_claims("identity", [
        {"id": "IA.L2-3.5.3", "state": "met", "detail": "TOTP for every account", "evidence": "/etc/x"},
        "3.5.1", {"control": "3.99.1", "state": "met"}, 42])
    assert set(claims) == {"3.5.3", "3.5.1"} and unknown == ["3.99.1"]
    assert claims["3.5.3"][0]["source"] == "identity" and claims["3.5.1"][0]["state"] == "met"
    claims, _ = matrix.normalize_claims("network", {"3.13.6": "met", "3.13.7": {"state": "partial", "detail": "x"}})
    assert claims["3.13.7"][0]["detail"] == "x"


def test_org_requirements_stay_the_organisations_unless_quorate_helps():
    row = matrix.assess(req("3.10.1"), {}, [])
    assert row["state"] == "org" and "physical access" in row["org"]
    helped = matrix.assess(req("3.8.4"), {"classification": check("met", "classification")}, [])
    assert helped["state"] == "partial"                          # the banner helps; marking media stays the org's


def test_shared_requirements_are_never_shown_as_fully_met():
    row = matrix.assess(req("3.3.7"), {"time_sync": check("met", "time_sync")}, [])
    assert row["state"] == "partial" and row["org"]


def test_system_requirements_take_the_worst_signal_and_na_counts_as_met():
    r = req("3.1.13")
    good = {c: check("met", c) for c in r["checks"]}
    assert matrix.assess(r, good, [])["state"] == "met"
    bad = dict(good, tls_gateway=check("not_met", "tls_gateway"))
    assert matrix.assess(r, bad, [])["state"] == "not_met"
    claims = [{"source": "network", "state": "partial", "title": "IPsec", "detail": "", "evidence": ""}]
    assert matrix.assess(r, good, claims)["state"] == "partial"
    wifi = matrix.assess(req("3.1.16"), {"wireless": check("na", "wireless")}, [])
    assert wifi["state"] == "met" and "Not applicable" in wifi["note"]


def test_no_evidence_means_the_requirements_default():
    assert matrix.assess(req("3.5.3"), {}, [])["state"] == "not_met"
    assert matrix.assess(req("3.5.9"), {}, [])["state"] == "partial"


def test_3_13_11_on_el10_is_a_poam_item_with_partial_credit():
    r = req("3.13.11")
    on = {"fips_mode": check("met", "fips_mode"), "crypto_policy": check("met", "crypto_policy"),
          "fips_validated": check("not_met", "fips_validated")}
    row = matrix.assess(r, on, [])
    assert row["state"] == "not_met" and row["poam_eligible"] and row["points_lost"] == 3
    off = dict(on, fips_mode=check("not_met", "fips_mode"))
    row = matrix.assess(r, off, [])
    assert not row["poam_eligible"] and row["points_lost"] == 5


def test_matrix_on_a_hardened_el10_machine(tmp_path):
    ctx = dod(tmp_path)
    engine, ok = apply_compliance(ctx)
    assert ok
    st = engine.status()["modules"]["compliance"]
    c = st["controls"]
    assert c["total"] == 110 == c["met"] + c["partial"] + c["org"] + c["not_met"]
    assert c["organisation"] == c["org"] >= 35
    assert "3.13.11" in c["poam"]                                   # AlmaLinux 10: not FIPS-validated yet
    assert st["fips_state"]["validated"] is False and "AlmaLinux OS 10" in st["fips_state"]["about"]
    m = module(engine).current_matrix(ctx.scoped("compliance"))
    rows = {r["id"]: r for r in m["rows"]}
    for met in ("3.1.8", "3.1.11", "3.3.4", "3.5.7", "3.5.8", "3.8.7", "3.13.16", "3.14.1"):
        assert rows[met]["state"] == "met", (met, rows[met]["evidence"])
    assert rows["3.1.9"]["state"] == "partial"        # R1-009: Accounts is not set up here, so no web sign-in notice
    assert rows["3.13.11"]["state"] == "not_met" and rows["3.13.11"]["poam_eligible"]
    assert rows["3.2.1"]["state"] == "org"


def test_el9_validated_stream_meets_3_13_11(tmp_path):
    ctx = dod(tmp_path, os_version="9.6", tuxcare=True)
    engine, ok = apply_compliance(ctx)
    m = module(engine).current_matrix(ctx.scoped("compliance"))
    row = next(r for r in m["rows"] if r["id"] == "3.13.11")
    assert row["state"] == "met" and "#5374" in " ".join(e["detail"] for e in row["evidence"])


def test_modules_report_controls_and_the_matrix_aggregates_them(tmp_path, monkeypatch):
    class Identity(Module):
        id = "identity"
        title = "People"
        optional = True

        def status(self, ctx):
            return {"controls": [{"id": "3.5.3", "state": "met", "detail": "TOTP and smart cards for everyone",
                                  "evidence": "Kanidm policy"}, {"id": "3.5.9", "state": "met"},
                                 {"id": "bogus", "state": "met"}]}

    class Broken(Module):
        id = "broken"
        title = "Broken"

        def status(self, ctx):
            raise RuntimeError("boom")

    from quorate import engine as eng
    real = eng.load_modules

    def fake():
        mods, broken = real()
        return [m for m in mods if m.id != "identity"] + [Identity(), Broken()], broken   # S2's real one aside
    monkeypatch.setattr(eng, "load_modules", fake)
    ctx = dod(tmp_path)
    ctx.store.state("identity").update(enabled=True)
    data = matrix.collect_claims(ctx)
    assert data["modules"] == ["identity"] and data["unknown"] == {"identity": ["bogus"]}
    assert "broken" in data["broken"]
    engine, ok = apply_compliance(ctx)
    out = module(engine).a_matrix(ctx.scoped("compliance"), {})
    rows = {r["id"]: r for r in out["values"]["matrix"]["rows"]}
    assert rows["3.5.9"]["state"] == "partial"                    # shared: the organisation still has a part
    sources = {e["source"] for e in rows["3.5.3"]["evidence"]}
    assert "identity" in sources and "compliance" in sources
    # no smart cards on a server (the check cannot tell), the identity service covers every account: met
    assert rows["3.5.3"]["state"] == "met"
