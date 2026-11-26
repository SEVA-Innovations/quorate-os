#!/usr/bin/python3
"""The Apps page's data (modules.apps, modules.cipher and their state) made by the real modules in a dry run, for the
jsdom tests (tests/ui/apps.test.mjs) and the screenshots (tests/ui/apps_shots.py):

  python3 tests/ui/apps_fixture.py            writes tests/ui/fixtures/apps-<edition>.json for the four editions

Nothing on this machine is read or changed (a temporary root, a fake runner)."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "src")]

from ciphertools import make_kit, start_reply  # noqa: E402
from coretools import request, server  # noqa: E402
from quorate.engine import Engine  # noqa: E402

EDITIONS = ("consumer-server", "consumer-desktop", "dod-server", "dod-desktop")
HALO = {"profile": "amd-halo", "machine": "Ryzen AI Max+ 395", "memory_gb": 128.0, "unified_memory": True,
        "gfx": "gfx1151", "npu": True, "dri": True, "kfd": True, "nvidia_driver": False, "gpus": [],
        "cpu_model": "AMD Ryzen AI Max+ 395", "arch": "x86_64", "gpu_memory_gb": None}
PS = {"media": ["plex", "jellyfin", "seerr", "tdarr"], "games": ["romm", "romm-db", "crafty"]}


def make(edition: str) -> dict:
    dod = edition.startswith("dod")
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        ctx = server(t, edition, base="el" if dod else "fedora", hardware=HALO)
        if dod:
            make_kit(t / "usr/share/quorate/cipher/CIPHER-0.20.1.zip")
        ctx.runner.on("bash", reply=start_reply())
        ctx.runner.on("docker", "image", "inspect", rc=1)
        ctx.runner.on("docker", "exec", "cipher-api", "python3", "-m", "api.cli", "first-admin-needed", rc=0)
        apps = {} if dod else {"apps": {"media": True, "games": True, "arr": False}}
        ok = Engine(ctx).apply(request(stacks={}, **apps))
        assert ok, "\n".join(ctx.lines)
        rows = [{"Names": c, "State": "running", "Status": "Up 3 days", "Labels": f"com.docker.compose.project={p}"}
                for p, names in PS.items() for c in names]
        ctx.runner.on("docker", "ps", stdout="".join(json.dumps(r) + "\n" for r in rows))
        if dod:
            make_kit(t / "usr/share/quorate/cipher/CIPHER-0.21.0.zip", version="0.21.0")     # a newer kit came
            st = ctx.read_json("/var/lib/quorate/cipher.json", {})
            st["capture_accounts"] = [{"username": "capture-room-1", "name": "Room 1", "role": "operator",
                                       "created_at": "2026-11-25 14:02:11"}]
            ctx.write_json("/var/lib/quorate/cipher.json", st, mode=0o600)
        status = Engine(ctx).status()
    keep = {k: status["modules"][k] for k in ("apps", "cipher") if k in status["modules"]}
    state = {k: {**status["state"][k], "applied_at": status["state"][k]["applied_at"] and "2026-11-26 09:00:00"}
             for k in keep}
    return {"modules": keep, "state": state}


def main() -> int:
    for edition in EDITIONS:
        path = HERE / "fixtures" / f"apps-{edition}.json"
        path.write_text(json.dumps(make(edition), indent=1, sort_keys=True) + "\n")
        print(path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
