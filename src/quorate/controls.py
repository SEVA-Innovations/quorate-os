"""The `controls` a module reports for the DOD compliance matrix (S4's contract, docs/decisions/compliance.md):
status()["controls"] = [{"id": "3.5.3", "state": "met" | "partial" | "not_met" | "na", "title": "short",
"detail": "plain words", "evidence": "file, command or page"}]. Claim only what the module enforces on this machine.

control() makes one row; complete() fills in a missing title (from TITLES) and moves a row in the older
{id, state, evidence} shape (evidence written as the explanation) to detail + evidence."""

from __future__ import annotations

STATES = ("met", "partial", "not_met", "na")

# Short titles for the requirements Quorate's modules report (NIST SP 800-171 Rev. 2 numbering).
TITLES = {
    "3.1.1": "Authorized users only", "3.1.2": "Only permitted functions", "3.1.3": "CUI flow",
    "3.1.8": "Failed sign-ins limited", "3.1.11": "Sessions end", "3.1.12": "Remote access monitored",
    "3.1.13": "Remote access encrypted", "3.1.14": "Remote access through managed points",
    "3.1.15": "Remote privileged commands", "3.1.20": "External connections",
    "3.3.1": "Audit records", "3.4.7": "Only needed ports and services",
    "3.5.1": "People and devices identified", "3.5.2": "Authenticated before access",
    "3.5.3": "Multifactor authentication", "3.5.4": "Replay-resistant sign-in", "3.5.5": "Identifiers not reused",
    "3.5.7": "Password complexity", "3.5.8": "Passwords not reused", "3.5.9": "Temporary passwords",
    "3.5.10": "Passwords stored hashed", "3.5.11": "Sign-in feedback obscured",
    "3.13.1": "Boundary protection", "3.13.3": "Management separated", "3.13.6": "Deny by default",
    "3.13.7": "No split tunnelling", "3.13.8": "Encrypted in transit", "3.13.11": "FIPS-validated cryptography",
    "3.13.15": "Session authenticity", "3.14.6": "Traffic monitored",
}


def control(cid: str, state: str, detail: str, evidence: str = "", title: str | None = None) -> dict:
    if state not in STATES:
        raise ValueError(f"control state {state!r}")
    return {"id": cid, "state": state, "title": title or TITLES.get(cid, cid), "detail": detail,
            "evidence": evidence}


def complete(rows: list[dict], evidence: str = "") -> list[dict]:
    """Rows in S4's full shape; `evidence`: the file/command/page for rows that only had an explanation."""
    out = []
    for row in rows or []:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        if "detail" not in row:
            row = {"id": row["id"], "state": row.get("state", "partial"), "detail": row.get("evidence", ""),
                   "evidence": evidence}
        out.append(control(str(row["id"]), str(row.get("state", "partial")), str(row.get("detail", "")),
                           str(row.get("evidence", "")), row.get("title")))
    return out
