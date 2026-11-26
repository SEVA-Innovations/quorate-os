"""System-use notices shown before sign-in.

Templates (plain text, shipped by the package):  /usr/share/quorate/notices/{dod-notice-and-consent,cui-system-use}.txt
Active notice (admin-owned, plain text):         /etc/quorate/notice.txt

The compliance module (S4) reuses the same files for /etc/issue, sshd's Banner and the Cockpit login page.
"""
from __future__ import annotations

import os
import re
from typing import Dict, List, Optional, Tuple

TEMPLATE_DIR = "/usr/share/quorate/notices"
ACTIVE_PATH = "/etc/quorate/notice.txt"
TEMPLATES = {
    "dod": ("dod-notice-and-consent.txt", "U.S. Government information system",
            "Standard Mandatory DoD Notice and Consent Banner"),
    "cui": ("cui-system-use.txt", "Authorized use only", "System use notice - Controlled Unclassified Information"),
}
DEFAULT_TEMPLATE = "cui"      # contractors' own systems; U.S. Government systems choose "dod"
MAX_BYTES = 8192

# Shown if neither the active notice nor the templates can be read, so the sign-in screen is never without one.
FALLBACK = ("This system is for authorized use only. Activity on this system is monitored and recorded. "
            "By signing in you consent to these conditions.")


class NoticeError(ValueError):
    pass


def normalize(text: str) -> str:
    """LF line ends, no trailing spaces, exactly one newline at the end."""
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    t = "\n".join(line.rstrip() for line in t.split("\n"))
    return t.strip("\n") + "\n"


def validate(text: str) -> str:
    if not isinstance(text, str):
        raise NoticeError("The notice must be text.")
    t = normalize(text)
    if not t.strip():
        raise NoticeError("The notice is empty.")
    if len(t.encode("utf-8")) > MAX_BYTES:
        raise NoticeError("The notice is longer than %d bytes; keep it to one screen." % MAX_BYTES)
    bad = [c for c in t if (ord(c) < 0x20 and c not in "\n\t") or ord(c) == 0x7F]
    if bad:
        raise NoticeError("The notice contains control characters.")
    return t


def template_path(name: str) -> str:
    if name not in TEMPLATES:
        raise NoticeError("Unknown template %r. Choose: %s." % (name, ", ".join(sorted(TEMPLATES))))
    return os.path.join(TEMPLATE_DIR, TEMPLATES[name][0])


def read_template(ctx, name: str) -> Optional[str]:
    text = ctx.read(template_path(name))
    return normalize(text) if text is not None else None


def _canon(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def kind_of(ctx, text: str) -> str:
    """'dod' or 'cui' when the text is a template word for word (spacing aside), otherwise 'custom'."""
    c = _canon(text)
    for name in TEMPLATES:
        t = read_template(ctx, name)
        if t is not None and _canon(t) == c:
            return name
    return "custom"


def active(ctx) -> Tuple[Dict, List[str]]:
    """The notice every sign-in surface shows: {"kind", "title", "heading", "text", "source"} and problems."""
    problems: List[str] = []
    text = ctx.read(ACTIVE_PATH)
    source = ACTIVE_PATH
    if text is not None:
        try:
            text = validate(text)
        except NoticeError as e:
            problems.append("%s is not usable (%s); showing the default notice." % (ACTIVE_PATH, e))
            text = None
    else:
        problems.append("No system-use notice is chosen yet; showing the CUI template.")
    if text is None:
        text = read_template(ctx, DEFAULT_TEMPLATE)
        source = template_path(DEFAULT_TEMPLATE)
    if text is None:
        text, source = FALLBACK + "\n", "built-in"
        problems.append("The notice templates are missing; showing a short built-in notice.")
    kind = kind_of(ctx, text)
    if kind == "custom":
        heading, title = "Authorized use only", "System use notice"
    else:
        heading, title = TEMPLATES[kind][1], TEMPLATES[kind][2]
    return {"kind": kind, "heading": heading, "title": title, "text": text, "source": source}, problems


def use_template(ctx, name: str) -> bool:
    text = read_template(ctx, name)
    if text is None:
        raise NoticeError("The %s template is missing (%s)." % (name, template_path(name)))
    return ctx.write(ACTIVE_PATH, validate(text), mode=0o644, backup=True)


def use_text(ctx, text: str) -> bool:
    return ctx.write(ACTIVE_PATH, validate(text), mode=0o644, backup=True)


def main(argv=None) -> int:
    import argparse
    import sys
    from .util import Context

    p = argparse.ArgumentParser(prog="quorate-notice", description="Choose the system-use notice shown before sign-in.")
    p.add_argument("--root", default="/", help=argparse.SUPPRESS)
    p.add_argument("--dry-run", action="store_true", help="show what would change, change nothing")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("show", help="print the active notice and where it comes from")
    u = sub.add_parser("use", help="copy a template to /etc/quorate/notice.txt")
    u.add_argument("template", choices=sorted(TEMPLATES))
    f = sub.add_parser("use-file", help="check a text file and make it the active notice")
    f.add_argument("file")
    a = p.parse_args(argv)
    ctx = Context(root=a.root, dry_run=a.dry_run)
    try:
        if a.cmd in (None, "show"):
            n, problems = active(ctx)
            print("# %s (%s, from %s)" % (n["title"], n["kind"], n["source"]))
            for pr in problems:
                print("# note: " + pr)
            sys.stdout.write(n["text"])
            return 0
        if a.cmd == "use":
            changed = use_template(ctx, a.template)
        else:
            with open(a.file, "r", encoding="utf-8") as fh:
                changed = use_text(ctx, fh.read())
        print("The sign-in notice is %s." % ("updated" if changed else "already set"))
        return 0
    except (NoticeError, OSError) as e:
        print("quorate-notice: %s" % e, file=sys.stderr)
        return 1
