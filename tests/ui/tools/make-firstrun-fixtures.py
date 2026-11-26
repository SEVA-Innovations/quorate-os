#!/usr/bin/python3
"""Make the first-run wizard's fixtures (tests/ui/fixtures/firstrun/) from the real engine (wave 3: every module):

  schema-<edition>.json / status-<edition>.json            `quorate-setup schema` and `status` of a fresh install, in a
                                                           dry run on the target hardware (tests/ui/real_machine.py:
                                                           detected from sample /proc, /sys and lspci text)
  schema-core-<edition>.json / status-core-<edition>.json  the same, with A1's core modules only: every wave-2 step
                                                           must skip and the wizard must still finish

  python3 tests/ui/tools/make-firstrun-fixtures.py [--check]
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tests/ui"))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "src"))

from real_machine import HOSTNAMES, machine  # noqa: E402
from quorate.cli import status_json  # noqa: E402
from quorate.engine import Engine  # noqa: E402

OUT = ROOT / "tests/ui/fixtures/firstrun"
EDITIONS = ["consumer-server", "consumer-desktop", "dod-server", "dod-desktop"]
# A1's wave-1 modules (blueprint 2.1), remote-access as A1 first ported it
CORE = {"system", "gpu", "storage", "share", "stacks", "gateway", "remote-access", "fans", "updates"}
STAMP = re.compile(r"20\d\d-\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:\.\d+)?Z?")


def stable(data):
    """Times of the dry run (scanned_at, ...) as one fixed time, so --check does not depend on the clock."""
    return json.loads(STAMP.sub("2026-11-26 09:00:00", json.dumps(data)))


def build(edition: str):
    with tempfile.TemporaryDirectory() as tmp:
        ctx = machine(Path(tmp), edition)
        engine = Engine(ctx)
        schema = engine.schema()
        status = status_json(engine)
    schema, status = stable(schema), stable(status)
    status["done"] = False
    status["hostname"] = HOSTNAMES[edition]
    core_schema = {**schema, "modules": [m for m in schema["modules"] if m["id"] in CORE]}
    core_status = {**status, "modules": {k: v for k, v in status["modules"].items() if k in CORE},
                   "state": {k: v for k, v in (status.get("state") or {}).items() if k in CORE}}
    return {f"schema-{edition}.json": schema, f"status-{edition}.json": status,
            f"schema-core-{edition}.json": core_schema, f"status-core-{edition}.json": core_status}


def main() -> int:
    check = "--check" in sys.argv
    OUT.mkdir(parents=True, exist_ok=True)
    stale = []
    for edition in EDITIONS:
        for name, data in build(edition).items():
            text = json.dumps(data, indent=1, sort_keys=True) + "\n"
            path = OUT / name
            if check:
                if not path.exists() or path.read_text() != text:
                    stale.append(name)
            else:
                path.write_text(text)
    if check and stale:
        print("stale first-run fixtures (run tests/ui/tools/make-firstrun-fixtures.py):", ", ".join(stale))
        return 1
    if not check:
        print(f"wrote {len(EDITIONS) * 4} fixtures to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
