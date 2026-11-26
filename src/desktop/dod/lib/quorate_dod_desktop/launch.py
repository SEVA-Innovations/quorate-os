"""quorate-open: open the Control Center, CIPHER or the file service in the web browser.

The launchers in the menu and the panel call this with a name; the address comes from
/run/quorate/desktop-dod/urls.json (gateway names under the server's domain), so they follow a domain change.
"""
from __future__ import annotations

import json
import os
import shutil
import sys

URLS = "/run/quorate/desktop-dod/urls.json"
DEFAULTS = {"control-center": "https://localhost:9090/quorate", "cipher": "https://cipher.quorate.internal/",
            "files": "https://files.quorate.internal/"}
KEYS = {"control-center": "control_center", "cipher": "cipher", "files": "files"}


def resolve(name: str, path: str = URLS) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            u = json.load(f)
    except (OSError, ValueError):
        u = {}
    url = u.get(KEYS[name]) if isinstance(u, dict) else None
    if not isinstance(url, str) or not url.startswith("https://"):
        url = DEFAULTS[name]
    return url


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1 or args[0] not in KEYS:
        print("usage: quorate-open control-center|cipher|files", file=sys.stderr)
        return 2
    url = resolve(args[0])
    for opener in (["xdg-open"], ["firefox", "--new-tab"]):
        exe = shutil.which(opener[0])
        if exe:
            os.execv(exe, [exe] + opener[1:] + [url])
    print(url)
    return 0
