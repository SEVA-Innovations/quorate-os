"""quorate-dod-places (runs in each user's session): add the Quorate file services to Dolphin's Places.

Reads /run/quorate/desktop-dod/urls.json (written by quorate-dod-desktop-sync) and adds missing entries to
~/.local/share/user-places.xbel, the file KIO's places panel uses. Existing entries and the user's own changes are
kept; an entry the user removed stays removed (we remember what we added in ~/.local/share/quorate/places.json).
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Dict, List, Tuple
from xml.sax.saxutils import escape

URLS = "/run/quorate/desktop-dod/urls.json"


def wanted(u: Dict[str, str]) -> List[Tuple[str, str, str, str]]:
    """(id, title, href, icon) for each file service the server offers."""
    out = []
    if u.get("files_webdav"):
        out.append(("quorate-files", "Quorate Files", u["files_webdav"], "folder-network"))
    if u.get("files_smb"):
        out.append(("quorate-shares", "Quorate Shares", u["files_smb"], "folder-remote"))
    return out


def bookmark_xml(pid: str, title: str, href: str, icon: str) -> str:
    return (' <bookmark href="%s">\n  <title>%s</title>\n  <info>\n'
            '   <metadata owner="http://freedesktop.org">\n    <bookmark:icon name="%s"/>\n   </metadata>\n'
            '   <metadata owner="http://www.kde.org">\n    <ID>%s</ID>\n    <isSystemItem>false</isSystemItem>\n'
            '   </metadata>\n  </info>\n </bookmark>\n' % (escape(href, {'"': "&quot;"}), escape(title),
                                                         escape(icon), escape(pid)))


EMPTY = ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xbel>\n'
         '<xbel xmlns:bookmark="http://www.freedesktop.org/standards/desktop-bookmarks" '
         'xmlns:mime="http://www.freedesktop.org/standards/shared-mime-info" '
         'xmlns:kdepriv="http://www.kde.org/kdepriv">\n</xbel>\n')


def merge(xbel: str, items, already_added: List[str]) -> Tuple[str, List[str]]:
    """Insert entries not present yet (by href or ID) and not added before. Returns (new text, ids added)."""
    added = []
    insert = ""
    for pid, title, href, icon in items:
        if pid in already_added:
            continue
        if ('href="%s"' % escape(href, {'"': "&quot;"})) in xbel or ("<ID>%s</ID>" % pid) in xbel:
            added.append(pid)
            continue
        insert += bookmark_xml(pid, title, href, icon)
        added.append(pid)
    if not insert:
        return xbel, added
    end = xbel.rfind("</xbel>")
    if end < 0:
        raise ValueError("not an XBEL file")
    return xbel[:end] + insert + xbel[end:], added


def main(argv=None) -> int:
    home = os.path.expanduser("~")
    data = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    xbel_path = os.path.join(data, "user-places.xbel")
    memo_path = os.path.join(data, "quorate", "places.json")
    try:
        with open(URLS, encoding="utf-8") as f:
            u = json.load(f)
    except (OSError, ValueError):
        return 0
    items = wanted(u)
    if not items:
        return 0
    for _ in range(20):           # plasmashell usually creates the file within seconds of the first login
        if os.path.exists(xbel_path):
            break
        time.sleep(1)
    try:
        memo = json.load(open(memo_path, encoding="utf-8")).get("added", [])
    except (OSError, ValueError, AttributeError):
        memo = []
    try:
        text = open(xbel_path, encoding="utf-8").read()
    except OSError:
        text = EMPTY
    try:
        new, added = merge(text, items, memo)
    except ValueError:
        print("quorate-dod-places: %s is not a places file; left alone" % xbel_path, file=sys.stderr)
        return 0
    if new != text:
        os.makedirs(os.path.dirname(xbel_path), exist_ok=True)
        tmp = xbel_path + ".quorate-tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(new)
        os.replace(tmp, xbel_path)
    os.makedirs(os.path.dirname(memo_path), exist_ok=True)
    with open(memo_path, "w", encoding="utf-8") as f:
        json.dump({"added": sorted(set(memo) | set(added))}, f)
    return 0
