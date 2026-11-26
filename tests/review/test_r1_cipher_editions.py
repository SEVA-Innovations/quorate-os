"""R1-012, the editions side (the build side is I2's: build/** and rpms/**): only the editions where CIPHER is on by
default (DOD) name the quorate-cipher package (the proprietary kit); a consumer edition's package list never does,
not through another fragment, not through another package's Requires, and its kickstart does not either.
python3 -m pytest tests/review/test_r1_cipher_editions.py"""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_build_editions import ROOT, plan  # noqa: E402


@pytest.mark.parametrize("edition,carries", [("consumer-server", False), ("consumer-desktop", False),
                                              ("dod-server", True), ("dod-desktop", True)])
@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
@pytest.mark.parametrize("offline", [False, True])
def test_only_the_dod_editions_name_the_cipher_kit(edition, carries, arch, offline):
    try:
        p = plan(edition, arch, offline)
    except Exception as exc:  # noqa: BLE001 - an edition that is not built for this arch
        if "not built for" in str(exc):
            pytest.skip(str(exc))
        raise
    assert ("quorate-cipher" in p["packages"]) is carries, p["packages"]


def test_no_other_package_pulls_the_kit_in():
    """quorate-os and every other spec: no Requires/Recommends on quorate-cipher (else a consumer image gets it)."""
    for spec in sorted((ROOT / "rpms").glob("*.spec")):
        if spec.name == "quorate-cipher.spec":
            continue
        text = spec.read_text()
        assert not re.search(r"(?im)^\s*(Requires|Recommends|Suggests|Supplements)\s*:.*\bquorate-cipher\b", text), spec


def test_consumer_fragments_never_name_it():
    for frag in sorted((ROOT / "editions/fragments").glob("*.yaml")):
        text = frag.read_text()
        for line in text.splitlines():
            if "quorate-cipher" in line and not line.lstrip().startswith("#"):
                assert frag.name == "cipher.yaml" and line.strip().startswith("dod:"), (frag.name, line)
