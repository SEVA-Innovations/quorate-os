#!/usr/bin/python3
"""Directory page fixtures (S8) made by the real module in dry runs: status (off, joined, hosting) and the results
of the actions the page calls (discover, preview, people_summary). Written to tests/ui/directory/*.json.

    python3 tests/ui/directory_fixtures.py          # test_directory_ui_fixtures checks they are current
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[1] / "src")]

from dirtools import Engine, act, box, join, request  # noqa: E402

OUT = HERE / "directory"
TIMES = ("updated_at", "joined_at", "synced_at")
IDS = ("id", "mapper")
FIXED = {"expires": "Nov 21 10:00:00 2046 GMT", "sha256": "5C:E5:02:E8:1D:F4:59:87:14:5D:A9:19:D7:FF:DC:78:29:DD:20:1B"}


def scrub(value):
    """Times and generated ids out, so the fixtures only change when the module does."""
    if isinstance(value, dict):
        return {k: ("2026-11-26 10:00" if k in TIMES and isinstance(v, str) else
                    f"{k}-fixture" if k in IDS and isinstance(v, str) else
                    FIXED[k] if k in FIXED and isinstance(v, str) else scrub(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    return value


def status(ctx) -> dict:
    return scrub(Engine(ctx).module("directory").status(ctx.scoped("directory")))


def make() -> dict:
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        ctx, kc, mem = box(t / "off", "dod-server")
        out["status-dod-off"] = status(ctx)
        out["discover-ipa"] = act(ctx, "directory", "discover", {"domain": "corp.example.test"})
        out["discover-ad-dod"] = act(ctx, "directory", "discover", {"domain": "ad.example.test"})
        out["preview-join"] = act(ctx, "directory", "preview", {"mode": "join-ipa", "domain": "corp.example.test",
                                                                "smartcard": True})
        out["preview-host"] = act(ctx, "directory", "preview", {"mode": "host-ipa", "smartcard": True, "hbac": True})
        assert join(ctx, smartcard=True), "\n".join(ctx.lines)
        for user, name, groups in (("jdoe", "Jane Doe", ["cui-users", "quorate-admins"]),
                                   ("rsmith", "Robert Smith", ["cipher-analysts", "cui-users"]),
                                   ("aking", "Amelia King", ["auditors"])):
            act(ctx, "identity", "add_person", {"username": user, "name": name, "groups": groups})
        mem.state["users"]["aking"]["_expired"] = False      # she chose her own password already
        mem.state["servers"] = ["ipa1.corp.example.test", "ipa2.corp.example.test"]
        Engine(ctx).apply(request(directory={}), only=["directory"])
        out["status-dod-joined"] = status(ctx)
        out["people-dod-joined"] = scrub(act(ctx, "directory", "people_summary"))
        ctx, kc, mem = box(t / "host", "dod-server", server="quorate.quorate.internal", realm="QUORATE.INTERNAL")
        assert Engine(ctx).apply(request(directory={"enabled": True, "mode": "host-ipa", "hbac": True,
                                                    "smartcard": True}), only=["directory"]), "\n".join(ctx.lines)
        act(ctx, "identity", "add_person", {"username": "jdoe", "name": "Jane Doe", "groups": ["quorate-admins"]})
        out["status-dod-hosting"] = status(ctx)
        out["people-dod-hosting"] = scrub(act(ctx, "directory", "people_summary"))
        ctx, kc, mem = box(t / "c", "consumer-server")
        out["status-consumer-off"] = status(ctx)
        out["preview-consumer"] = act(ctx, "directory", "preview", {"mode": "join-ipa"})
    return out


def main(argv=None) -> int:
    OUT.mkdir(exist_ok=True)
    for name, data in make().items():
        (OUT / f"{name}.json").write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    print(f"fixtures in {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
