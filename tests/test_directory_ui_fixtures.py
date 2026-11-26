"""S8: the Directory page's fixtures (tests/ui/directory/*.json) are what the real module says now; regenerate them
with python3 tests/ui/directory_fixtures.py."""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "ui"))

import directory_fixtures as fx  # noqa: E402


def test_fixtures_match_the_module():
    made = fx.make()
    for name, data in made.items():
        have = json.loads((fx.OUT / f"{name}.json").read_text())
        assert have == json.loads(json.dumps(data)), f"{name}.json is stale: run python3 tests/ui/directory_fixtures.py"
    assert sorted(p.stem for p in fx.OUT.glob("*.json")) == sorted(made)
