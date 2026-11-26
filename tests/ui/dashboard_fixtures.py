"""The U4 dashboard fixtures: U1's status-<edition>.json with dashboard-<edition>.json deep-merged over it, and
dashboard-summary-<edition>.json, with relative times ("@-90m", "@-3h", "@-2d", "@-1mZ" for UTC ISO) made absolute.
tests/ui/dashtools.mjs does the same for the jsdom tests."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures"
REL = re.compile(r"^@-(\d+)([mhd])(Z?)(.*)$", re.S)
UNIT = {"m": 60, "h": 3600, "d": 86400}


def merge(base, over):
    if isinstance(base, dict) and isinstance(over, dict):
        out = dict(base)
        for k, v in over.items():
            if k.startswith("_"):
                continue
            out[k] = merge(base.get(k), v) if k in base else v
        return out
    return over


def resolve(value, now: float | None = None):
    now = time.time() if now is None else now
    if isinstance(value, dict):
        return {k: resolve(v, now) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, now) for v in value]
    if isinstance(value, str):
        m = REL.match(value)
        if m:
            t = now - int(m.group(1)) * UNIT[m.group(2)]
            stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)) if m.group(3) else \
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))
            return stamp + m.group(4)
    return value


def status(edition: str) -> dict:
    base = json.loads((FIXTURES / f"status-{edition}.json").read_text())
    over = FIXTURES / f"dashboard-{edition}.json"
    if over.is_file():
        base = merge(base, json.loads(over.read_text()))
    return resolve(base)


def summary(edition: str) -> dict | None:
    path = FIXTURES / f"dashboard-summary-{edition}.json"
    return resolve(json.loads(path.read_text())) if path.is_file() else None
