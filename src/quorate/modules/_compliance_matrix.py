"""The control matrix (S4): every NIST SP 800-171 Rev. 2 requirement, its state on this machine and the evidence,
from Quorate's own checks plus what the other setup modules report in status()["controls"]; and the exported
report (HTML, JSON, CSV).

States, and what they mean (also in the report):
  met       "Met by Quorate": the technical setting the requirement asks for is in place on this machine and was
            checked (or does not apply here, which CMMC scores as met). The organisation still describes it in
            its system security plan.
  partial   Quorate does part of it; the organisation must do the rest (said in each row), or a check found the
            setting only partly done.
  org       The organisation's responsibility (policy, training, people, physical security, procedures).
  not_met   Not met on this machine: fix it, or put it on the POA&M where the CMMC rules allow.

How other modules report (docs/decisions/compliance.md): status()["controls"] is a list of
{"id": "3.5.3", "state": "met"|"partial"|"not_met"|"na", "detail": "plain words", "evidence": "where to look"}.
Ids may also be written "AC.L2-3.5.3" or "03.05.03" (Rev. 3 numbering of the same requirement); a dict
{id: state} or {id: {...}} and a list of ids (claimed met) are accepted too.
"""

from __future__ import annotations

import csv
import html
import io
import json
import re
import time
from typing import Any

from quorate.modules import _compliance_catalog as catalog

STATES = ("met", "partial", "org", "not_met")
LABELS = {"met": "Met by Quorate", "partial": "Partial: Quorate does part, the organisation the rest",
          "org": "Organisation's responsibility", "not_met": "Not met (POA&M)"}
SHORT = {"met": "Met by Quorate", "partial": "Partial", "org": "Organisation", "not_met": "Not met / POA&M"}
RANK = {"na": 0, "met": 1, "partial": 2, "not_met": 3}     # "unknown" (a check that cannot tell) is left out

DISCLAIMER = ("Quorate helps meet NIST SP 800-171 Rev. 2 requirements and produces evidence for them. It does not "
              "make an organisation CMMC certified or compliant: certification (or a self-assessment) covers the "
              "whole organisation, its policies, people and facilities, and is decided by the organisation's "
              "assessment, not by this machine. Requirements marked Organisation's responsibility or Partial need "
              "work outside Quorate.")
NOT_ACCREDITED = ("Quorate is not accredited for classified information. Use it only for UNCLASSIFIED and "
                  "Controlled Unclassified Information (CUI).")
REVISION_NOTE = ("CMMC Level 2 assesses NIST SP 800-171 Revision 2 (32 CFR 170). DoD keeps Rev. 2 for DFARS "
                 "252.204-7012 through a class deviation and will move to Rev. 3 (May 2024) only by future "
                 "rulemaking (DoD CIO CMMC FAQs, rev. 2.3/2.4, July 2026). The DoD CIO memorandum of 13 July 2026 "
                 "suspended the move to CMMC Phase 2 (third-party assessments); the Rev. 2 requirements still "
                 "apply. Checked 26 Nov 2026.")
FIPS_POSITION = ("SC.L2-3.13.11 (FIPS-validated cryptography): the DOD editions run AlmaLinux OS 10 in FIPS mode "
                 "with the FIPS crypto policy, so only FIPS-approved algorithms are used. No FIPS 140-3 certificate "
                 "exists yet for AlmaLinux 10's cryptographic modules. Encryption is employed but not "
                 "FIPS-validated: under 32 CFR 170.21(a)(2)(ii) this requirement may stay on a POA&M (3 points "
                 "lost, to be closed within 180 days of conditional status) until certificates are issued, or the "
                 "machine is rebuilt on the AlmaLinux 9.6 validated stream (TuxCare certificates #5374, #5373).")

# Words a report must never say about itself (tests check the exported text against these).
FORBIDDEN = [
    r"(?<!not )(?<!never )\b(is|are|now|becomes?|be|get|gets|makes? (you|your organi[sz]ation|it|this (machine|system)))"
    r"\s+(fully\s+)?"
    r"(CMMC[- ](level[- ]2[- ])?)?(certified|compliant)\b",
    r"\bcertification (is )?(achieved|granted|guaranteed)\b", r"\bguarantees? (CMMC |full )?compliance\b",
    r"\bpasses CMMC\b", r"\b100\s*% compliant\b", r"\b(is|are)\s+FIPS[- ](140[- ]\d\s+)?validated\b",
    r"(?<!not )\baccredited for classified\b",
]
# R1-003: affirmative wording that calls Quorate's cryptography validated, anywhere (UI copy, schema text, docs).
# AlmaLinux 10's modules have no FIPS 140-3 certificate, so Quorate says "FIPS mode, FIPS-approved algorithms". A
# match of the first, second and last patterns is not a claim when the words just before it in the same sentence
# negate it ("not", "no", "never", "without", "until" ...); the third and fourth are never excused.
FIPS_CLAIMS = [
    r"\b(uses?|using|used|only|with|runs?|has|have|its|their|our)\s+(only\s+)?(the\s+)?(system(['\u2019]s)?\s+)?"
    r"(own\s+)?FIPS[- ]?(140(-[23])?[- ])?validated\b",
    r"\bFIPS[- ]?(140(-[23])?[- ])?validated\s+(OpenSSL|provider|modules?|kernel|binaries|packages|libraries)\b",
    r"\bvalidated\s+(system\s+)?OpenSSL\b",
    r"\bvalidated\s+\(FIPS\)",
    r"\bFIPS[- ]?(140(-[23])?[- ])?validated\s+(cryptography|crypto|encryption)\s+(is|are)\s+(used|in use|employed|on)\b",
]
NEGATION = re.compile(r"\b(not|no|never|nor|without|isn['\u2019]t|aren['\u2019]t|unless|until|whether)\b", re.I)


def normalize_id(value: Any) -> str | None:
    """'3.1.1', 'AC.L2-3.1.1', '03.01.01' -> '3.1.1' (None when it is not an 800-171 requirement)."""
    text = str(value or "").strip()
    m = re.search(r"(?:^|[^\d])(0?3)\.(\d{1,2})\.(\d{1,2})$", text)
    if not m:
        return None
    req = f"3.{int(m.group(2))}.{int(m.group(3))}"
    return req if req in catalog.ASSESS else None


def normalize_state(value: Any) -> str:
    if value is True:
        return "met"
    if value is False or value is None:
        return "not_met"
    v = re.sub(r"[\s-]+", "_", str(value).strip().lower())
    return {"met": "met", "pass": "met", "ok": "met", "implemented": "met", "yes": "met", "partial": "partial",
            "partially_met": "partial", "planned": "partial", "in_progress": "partial", "not_met": "not_met",
            "fail": "not_met", "no": "not_met", "notmet": "not_met", "na": "na", "n/a": "na",
            "not_applicable": "na"}.get(v, "partial")


def normalize_claims(module_id: str, controls: Any) -> tuple:
    """(claims {req: [claim]}, unknown ids) from one module's status()["controls"]."""
    items: list = []
    if isinstance(controls, dict):
        for key, value in controls.items():
            items.append({"id": key, **value} if isinstance(value, dict) else {"id": key, "state": value})
    elif isinstance(controls, list):
        for entry in controls:
            items.append({"id": entry, "state": "met"} if isinstance(entry, str) else entry)
    claims: dict = {}
    unknown: list = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        raw = entry.get("id") or entry.get("requirement") or entry.get("control")
        req = normalize_id(raw)
        if req is None:
            if raw:
                unknown.append(str(raw))
            continue
        claims.setdefault(req, []).append({
            "source": module_id, "state": normalize_state(entry.get("state", entry.get("status", "met"))),
            "title": str(entry.get("title") or module_id)[:120],
            "detail": str(entry.get("detail") or entry.get("how") or entry.get("note") or "")[:500],
            "evidence": str(entry.get("evidence") or "")[:300]})
    return claims, unknown


def collect_claims(ctx: Any, exclude: str = "compliance") -> dict:
    """Ask every other enabled module of this edition for status()["controls"]: {"claims", "unknown", "modules",
    "broken", "collected_at"}."""
    from quorate.engine import for_edition, load_modules
    modules, broken = load_modules()
    claims: dict = {}
    unknown: dict = {}
    reported: list = []
    problems = dict(broken)
    for module in for_edition(modules, ctx.edition):
        if module.id == exclude:
            continue
        state = ctx.store.state(module.id)
        if module.optional and not state.get("enabled"):
            continue
        try:
            status = module.status(ctx.scoped(module.id)) or {}
        except Exception as exc:  # noqa: BLE001
            problems[module.id] = f"{type(exc).__name__}: {exc}"
            continue
        controls = status.get("controls") if isinstance(status, dict) else None
        if not controls:
            continue
        found, bad = normalize_claims(module.id, controls)
        reported.append(module.id)
        for req, entries in found.items():
            claims.setdefault(req, []).extend(entries)
        if bad:
            unknown[module.id] = bad
    return {"claims": claims, "unknown": unknown, "modules": reported, "broken": problems,
            "collected_at": time.time()}


def _worst(states: list) -> str:
    return max(states, key=lambda s: RANK.get(s, 2)) if states else ""


def assess(req: dict, checks: dict, claims: list) -> dict:
    """One row of the matrix."""
    evidence = []
    for check_id in req["checks"]:
        c = checks.get(check_id)
        if c:
            evidence.append({"source": "compliance", "check": check_id, "title": c["title"], "state": c["state"],
                             "detail": c["detail"], "evidence": c.get("evidence", "")})
    for claim in claims:
        evidence.append({"source": claim["source"], "check": None, "title": claim["title"], "state": claim["state"],
                         "detail": claim["detail"], "evidence": claim["evidence"]})
    signals = [e["state"] for e in evidence if e["state"] != "unknown"]
    worst = _worst([s for s in signals if s != "na"])
    if req.get("combine") == "any" and "met" in signals and "not_met" not in signals:
        worst = "met"
    note = ""
    owner = req["owner"]
    if owner == "org":
        state = "partial" if any(s in ("met", "partial") for s in signals) else "org"
    elif not signals:
        state = req.get("none", "partial")
        note = "Nothing on this machine reports this yet."
    elif not worst:                                        # every signal: does not apply here
        state = "met"
        note = "Not applicable on this machine (counts as met under CMMC scoring); say why in the SSP."
    else:
        state = worst
        if owner == "shared" and state == "met":
            state = "partial"
    partly = False
    if req["id"] == "3.13.11" and state == "not_met":
        by = {e["check"]: e["state"] for e in evidence if e["check"]}
        partly = by.get("fips_mode") == "met" and by.get("crypto_policy") == "met"
    if req["id"] == "3.5.3" and state == "partial":
        partly = True
    lost = 0
    if state == "not_met":
        lost = catalog.PARTIAL_CREDIT[req["id"]] if partly and req["id"] in catalog.PARTIAL_CREDIT else req["points"]
    return {**{k: req[k] for k in ("id", "cmmc", "family", "family_id", "kind", "text", "points", "owner",
                                   "quorate", "org")},
            "state": state, "label": LABELS[state], "note": note, "evidence": evidence,
            "points_lost": lost, "poam_eligible": state == "not_met" and catalog.poam_eligible(req["id"], partly)}


def build(ctx: Any, checks: dict, claims: dict | None = None, meta: dict | None = None) -> dict:
    claims = claims or {}
    rows = [assess(req, checks, claims.get(req["id"], [])) for req in catalog.requirements()]
    counts = {s: sum(1 for r in rows if r["state"] == s) for s in STATES}
    summary = {"total": len(rows), **counts, "organisation": counts["org"],
               "poam": [r["id"] for r in rows if r["state"] == "not_met"],
               "poam_ineligible": [r["id"] for r in rows if r["state"] == "not_met" and not r["poam_eligible"]],
               "points_lost_on_machine": sum(r["points_lost"] for r in rows)}
    summary.update(_counted(summary, (meta or {}).get("claims_at")))
    return {"revision": catalog.REVISION, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "edition": ctx.edition, "hostname": ctx.hostname(), "summary": summary, "rows": rows,
            "checks": checks, "meta": meta or {}, "disclaimer": DISCLAIMER, "fips_position": FIPS_POSITION,
            "revision_note": REVISION_NOTE, "not_accredited": NOT_ACCREDITED}


def _counted(s: dict, claims_at: Any) -> dict:
    """R1-005: the one count every page prints (Home and the Compliance page both read it): `system` (what is not
    the organisation's), `score` (per cent of all requirements met by Quorate, the Compliance ring's share), the
    sentence, and when the other modules' claims were collected."""
    total, met, org = s["total"], s["met"], s["org"]
    if isinstance(claims_at, (int, float)):
        claims_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(claims_at))
    return {"system": total - org, "score": round(100 * met / total) if total else 0,
            "sentence": f"{met} of {total} requirements met by Quorate ({org} are your organisation's)",
            "claims_at": claims_at}


def summary_only(matrix: dict) -> dict:
    s = matrix["summary"]
    counted = {k: s[k] for k in ("system", "score", "sentence", "claims_at") if k in s} or \
        _counted(s, (matrix.get("meta") or {}).get("claims_at"))
    return {"met": s["met"], "partial": s["partial"], "organisation": s["org"], "org": s["org"],
            "not_met": s["not_met"], "total": s["total"], "poam": s["poam"], "generated_at": matrix["generated_at"],
            **counted}


# ------------------------------------------------------------------------------------------------------- export
CSV_COLUMNS = ["Requirement", "CMMC practice", "Family", "Type", "Points", "Requirement text", "State",
               "Quorate implementation", "Organisation responsibility", "Evidence", "POA&M eligible",
               "Points lost if not met", "Assessed at"]


def evidence_text(row: dict) -> str:
    parts = []
    for e in row["evidence"]:
        where = f" [{e['evidence']}]" if e.get("evidence") else ""
        src = "Quorate check" if e["source"] == "compliance" else f"module {e['source']}"
        parts.append(f"{e['title']} ({src}): {e['state']}. {e['detail']}{where}".strip())
    if row.get("note"):
        parts.append(row["note"])
    return " | ".join(parts)


def to_csv(matrix: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(CSV_COLUMNS)
    for r in matrix["rows"]:
        w.writerow([r["id"], r["cmmc"], r["family"], r["kind"], r["points"], r["text"], SHORT[r["state"]],
                    r["quorate"], r["org"], evidence_text(r), "yes" if r["poam_eligible"] else
                    ("no" if r["state"] == "not_met" else ""), r["points_lost"] or "", matrix["generated_at"]])
    return buf.getvalue()


def to_json(matrix: dict) -> str:
    return json.dumps(matrix, indent=1, sort_keys=False, default=str) + "\n"


CSS = """body{font:14px/1.45 system-ui,'Noto Sans',sans-serif;margin:0;color:#14171f;background:#f6f7f9}
.wrap{max-width:1100px;margin:0 auto;padding:28px}.strip{background:#502B85;color:#fff;text-align:center;
font:600 12px/24px system-ui;letter-spacing:.08em}.strip.u{background:#007A33}h1{font-size:24px;margin:8px 0}
h2{font-size:18px;margin:28px 0 8px}h3{font-size:15px;margin:18px 0 6px}.muted{color:#4b5563}
.box{background:#fff;border:1px solid #d6dae1;border-radius:8px;padding:14px 16px;margin:12px 0}
.warn{border-left:4px solid #b45309}.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}
.tile{background:#fff;border:1px solid #d6dae1;border-radius:8px;padding:12px}.tile b{font-size:26px;display:block}
table{width:100%;border-collapse:collapse;background:#fff;font-size:13px}th,td{border:1px solid #d6dae1;
padding:6px 8px;vertical-align:top;text-align:left}th{background:#eef0f4}.s{font-weight:600;white-space:nowrap}
.met{color:#166534}.partial{color:#92400e}.org{color:#1e3a8a}.not_met{color:#991b1b}code{font-size:12px}
@media print{.wrap{padding:0}body{background:#fff}}"""


def to_html(matrix: dict) -> str:
    e = html.escape
    s = matrix["summary"]
    meta = matrix.get("meta") or {}
    level = meta.get("classification") or "CUI"
    strip = f'<div class="strip{" u" if level == "UNCLASSIFIED" else ""}">{e(level)}</div>'
    tiles = "".join(f'<div class="tile"><b class="{k}">{s[k]}</b>{e(SHORT[k])}</div>' for k in STATES)
    scan = meta.get("scan") or {}
    scan_html = ("<p>No OpenSCAP scan has run yet.</p>" if not scan.get("finished_at") else
                 f"<p>Profile <code>{e(str(scan.get('profile') or ''))}</code> ({e(str(scan.get('profile_title') or ''))})"
                 f", {e(time.strftime('%Y-%m-%d %H:%M', time.localtime(float(scan['finished_at']))))}: "
                 f"{scan.get('passed', 0)} rules pass, {scan.get('failed', 0)} fail. Full report: "
                 f"<code>{e(str(scan.get('report') or ''))}</code></p>")
    deviations = meta.get("deviations") or {}
    dev_rows = "".join(f"<tr><td><code>{e(k)}</code></td><td>{e(v)}</td></tr>" for k, v in sorted(deviations.items()))
    parts = [f"<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>Quorate evidence report: "
             f"{e(matrix['hostname'])}</title><style>{CSS}</style></head><body>{strip}<div class=\"wrap\">",
             f"<p class=\"muted\">Quorate evidence report · {e(catalog.REVISION)} control matrix</p>",
             f"<h1>{e(matrix['hostname'])} — {e(meta.get('edition_name') or matrix['edition'])}</h1>",
             f"<p class=\"muted\">Made {e(matrix['generated_at'])} by Quorate {e(str(meta.get('version') or ''))} on "
             f"{e(str(meta.get('os') or ''))}.</p>",
             f'<div class="box warn"><b>What this report is.</b> {e(matrix["disclaimer"])}</div>',
             f'<div class="box"><b>Classification.</b> {e(matrix["not_accredited"])}</div>',
             f'<div class="grid">{tiles}</div>',
             f'<div class="box"><b>Which revision.</b> {e(matrix["revision_note"])}</div>',
             f'<div class="box warn"><b>FIPS-validated cryptography (3.13.11).</b> {e(matrix["fips_position"])}'
             f'<br><span class="muted">{e(str((meta.get("fips") or {}).get("about") or ""))}</span></div>',
             "<h2>Security baseline scan (OpenSCAP)</h2>", scan_html]
    if dev_rows:
        parts += ["<h3>Deviations from the profile (tailoring)</h3><p class=\"muted\">Rules left out of the scans "
                  "on purpose, and why. Approve them as part of your baseline (3.4.2).</p>",
                  f"<table><tr><th>Rule</th><th>Why</th></tr>{dev_rows}</table>"]
    if s["poam"]:
        items = "".join(f"<li><b>{e(r['id'])}</b> {e(r['text'])} — "
                        f"{'may be on a POA&amp;M' if r['poam_eligible'] else 'may not be on a POA&amp;M: must be met'}"
                        f" ({r['points_lost']} points)</li>" for r in matrix["rows"] if r["state"] == "not_met")
        parts += ["<h2>Not met on this machine</h2>", f"<ul>{items}</ul>"]
    family = None
    for r in matrix["rows"]:
        if r["family"] != family:
            if family is not None:
                parts.append("</table>")
            family = r["family"]
            parts.append(f"<h2>{e(r['family_id'])} · {e(family)}</h2><table><tr><th>Req.</th><th>Requirement"
                         "</th><th>State</th><th>Quorate</th><th>Organisation</th><th>Evidence</th></tr>")
        ev = "<br>".join(f"<b>{e(x['title'])}</b> ({e(x['state'])}): {e(x['detail'])}"
                         + (f" <code>{e(x['evidence'])}</code>" if x.get("evidence") else "") for x in r["evidence"])
        if r.get("note"):
            ev += ("<br>" if ev else "") + e(r["note"])
        parts.append(f"<tr><td>{e(r['id'])}<br><span class=\"muted\">{e(r['cmmc'])} · {r['points']} pt</span></td>"
                     f"<td>{e(r['text'])}</td><td class=\"s {r['state']}\">{e(SHORT[r['state']])}</td>"
                     f"<td>{e(r['quorate'])}</td><td>{e(r['org'])}</td><td>{ev}</td></tr>")
    parts += ["</table>", f'<p class="muted">{e(matrix["disclaimer"])}</p></div>{strip}</body></html>']
    return "\n".join(parts) + "\n"


def forbidden_claims(text: str) -> list:
    """Phrases in a report (or UI copy) that would claim certification or FIPS validation (tests use it; empty
    means honest)."""
    # one line per sentence: a phrase broken over lines (or comment lines) is still one phrase
    text = re.sub(r"[ \t]*\n[ \t]*(?:\*(?!/)|#|//)?[ \t]*", " ", str(text))
    found = []
    for pattern in FORBIDDEN:
        for m in re.finditer(pattern, text, re.I):
            found.append(m.group(0))
    for i, pattern in enumerate(FIPS_CLAIMS):
        for m in re.finditer(pattern, text, re.I):
            before = re.split(r"[.;!?]", text[max(0, m.start() - 60):m.start()])[-1]
            # these two call the system's own modules validated even after a "not" ("not part of the system's
            # validated, FIPS, packages"): no negation excuses them
            if i in (2, 3) or not NEGATION.search(before):
                found.append(m.group(0))
    return found
