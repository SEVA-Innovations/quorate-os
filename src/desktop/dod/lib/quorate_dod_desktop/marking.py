"""The classification marking shown by the banner, the sign-in screen and the lock screen.

Source of truth: /etc/quorate/classification.json (root-owned, 0644)

    {"level": "CUI" | "UNCLASSIFIED", "text": "optional override line", "bottom": false}

Quorate offers only UNCLASSIFIED and CUI. It is not accredited for classified information, so any other level is
refused by `quorate-classification set` and, if written by hand, is shown as CUI with a problem reported.
When the file is missing or broken the banner shows CUI: over-marking is the safe failure for a CUI workstation.

The parser writes a normalized copy to /run/quorate/marking.json that the banner (quorate-marking) reads.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

CONFIG_PATH = "/etc/quorate/classification.json"
RUNTIME_PATH = "/run/quorate/marking.json"

NOT_ACCREDITED = ("Quorate is not accredited for classified information. Use it only for UNCLASSIFIED and "
                  "Controlled Unclassified Information (CUI).")

# Colors from src/brand/tokens.json "classification" (tests check they stay equal).
LEVELS: Dict[str, Dict[str, str]] = {
    "UNCLASSIFIED": {"bg": "#007A33", "fg": "#FFFFFF", "label": "UNCLASSIFIED",
                     "about": "Unclassified information that is not CUI."},
    "CUI": {"bg": "#502B85", "fg": "#FFFFFF", "label": "CUI",
            "about": "Controlled Unclassified Information (32 CFR Part 2002)."},
}
DEFAULT_LEVEL = "CUI"
MAX_TEXT = 120

# Words that belong to classified markings (EO 13526, ISOO marking guide). They never appear on a Quorate banner.
_CLASSIFIED = re.compile(
    r"(\bTOP\s*SECRET\b|\bSECRET\b|\bCONFIDENTIAL\b|\bRESTRICTED\s+DATA\b|\bFORMERLY\s+RESTRICTED\s+DATA\b|"
    r"^\s*(TS|S|C)\s*//|\bSCI\b|\bSIGMA\b)",
    re.IGNORECASE)
_PREFIXES = {"UNCLASSIFIED": ("UNCLASSIFIED",), "CUI": ("CUI", "CONTROLLED UNCLASSIFIED INFORMATION", "CONTROLLED")}


class MarkingError(ValueError):
    pass


def check_level(value) -> str:
    """Return the canonical level or raise MarkingError with a plain explanation."""
    if not isinstance(value, str) or not value.strip():
        raise MarkingError("Choose a level: UNCLASSIFIED or CUI.")
    v = re.sub(r"\s+", " ", value.strip().upper())
    if v in ("U", "UNCLASS"):
        v = "UNCLASSIFIED"
    if v in ("CONTROLLED UNCLASSIFIED INFORMATION",):
        v = "CUI"
    if v in LEVELS:
        return v
    if _CLASSIFIED.search(v):
        raise MarkingError("%r is a classified level. %s" % (value, NOT_ACCREDITED))
    raise MarkingError("Unknown level %r. Choose UNCLASSIFIED or CUI." % (value,))


def check_text(level: str, text) -> Optional[str]:
    """Validate the optional override line. Returns the cleaned text, None for "use the default"."""
    if text is None:
        return None
    if not isinstance(text, str):
        raise MarkingError("The banner text must be a line of text.")
    t = re.sub(r"\s+", " ", text).strip()
    if not t:
        return None
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in t):
        raise MarkingError("The banner text contains control characters.")
    if len(t) > MAX_TEXT:
        raise MarkingError("The banner text is longer than %d characters." % MAX_TEXT)
    if _CLASSIFIED.search(t):
        raise MarkingError("The banner text contains a classified marking. %s" % NOT_ACCREDITED)
    if not t.upper().startswith(_PREFIXES[level]):
        raise MarkingError("The banner text must start with the level (%s), so the words and the color agree."
                           % " or ".join(_PREFIXES[level]))
    return t


def parse(raw) -> Tuple[Dict, List[str]]:
    """Parse the decoded classification.json. Never raises: returns (marking, problems)."""
    problems: List[str] = []
    if raw is None:
        problems.append("No classification is set yet; showing CUI until an administrator chooses a level.")
        raw = {}
    if not isinstance(raw, dict):
        problems.append("classification.json is not a JSON object; showing CUI.")
        raw = {}
    try:
        level = check_level(raw.get("level", DEFAULT_LEVEL))
    except MarkingError as e:
        problems.append(str(e) + " Showing CUI.")
        level = DEFAULT_LEVEL
    text = None
    try:
        text = check_text(level, raw.get("text"))
    except MarkingError as e:
        problems.append(str(e) + " Showing the standard text.")
    bottom = raw.get("bottom", False)
    if not isinstance(bottom, bool):
        problems.append("\"bottom\" must be true or false; showing the top banner only.")
        bottom = False
    info = LEVELS[level]
    marking = {
        "version": 1,
        "level": level,
        "text": text or info["label"],
        "bg": info["bg"],
        "fg": info["fg"],
        "bottom": bottom,
        "note": NOT_ACCREDITED,
        "problems": problems,
    }
    return marking, problems


def load(ctx) -> Dict:
    """Read and parse /etc/quorate/classification.json under ctx.root."""
    text = ctx.read(CONFIG_PATH)
    if text is None:
        return parse(None)[0]
    import json
    try:
        raw = json.loads(text)
    except ValueError:
        m, _ = parse({})
        m["problems"].insert(0, "classification.json is not valid JSON; showing CUI.")
        return m
    return parse(raw)[0]


def make_config(level: str, text: Optional[str] = None, bottom: bool = False) -> Dict:
    """Build a classification.json document after validating it (used by `quorate-classification set`)."""
    lv = check_level(level)
    t = check_text(lv, text)
    doc = {"level": lv, "bottom": bool(bottom)}
    if t:
        doc["text"] = t
    return doc


def main(argv=None) -> int:
    """quorate-classification: show or set the level the banner shows."""
    import argparse
    import sys
    from .util import Context, dump_json

    p = argparse.ArgumentParser(
        prog="quorate-classification",
        description="Show or set the classification banner level. " + NOT_ACCREDITED)
    p.add_argument("--root", default="/", help=argparse.SUPPRESS)
    p.add_argument("--dry-run", action="store_true", help="show what would change, change nothing")
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("show", help="print the level the banner shows now")
    s.add_argument("--json", action="store_true")
    st = sub.add_parser("set", help="choose UNCLASSIFIED or CUI")
    st.add_argument("level", help="UNCLASSIFIED or CUI")
    st.add_argument("--text", help="optional banner line, for example 'CUI//SP-PRVCY'; must start with the level")
    st.add_argument("--bottom", action="store_true", help="also show the banner at the bottom of every screen")
    a = p.parse_args(argv)
    ctx = Context(root=a.root, dry_run=a.dry_run)
    if a.cmd in (None, "show"):
        m = load(ctx)
        if getattr(a, "json", False):
            sys.stdout.write(dump_json(m))
        else:
            print("Banner: %s (%s on %s)%s" % (m["text"], m["level"], m["bg"], ", top and bottom" if m["bottom"] else ""))
            for pr in m["problems"]:
                print("Note: " + pr)
            print(NOT_ACCREDITED)
        return 0
    try:
        doc = make_config(a.level, a.text, a.bottom)
    except MarkingError as e:
        print("quorate-classification: %s" % e, file=sys.stderr)
        return 1
    changed = ctx.write(CONFIG_PATH, dump_json(doc), mode=0o644, backup=True)
    print("The banner now shows %s.%s" % (doc.get("text", doc["level"]), "" if changed else " (unchanged)"))
    print(NOT_ACCREDITED)
    return 0
