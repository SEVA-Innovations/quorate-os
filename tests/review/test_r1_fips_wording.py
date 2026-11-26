"""R1-003 fixed: nothing Quorate shows or ships says its cryptography is FIPS-validated (AlmaLinux 10's modules have no
FIPS 140-3 certificate yet; Quorate says "FIPS mode, FIPS-approved algorithms"). The claim filter of the exported
report (_compliance_matrix.forbidden_claims) now also catches the "uses only FIPS 140-validated cryptography" kind of
wording, and runs here over the UI copy, the modules, the editions, the desktops and the docs people read, and over
the dry-run schema and status of both DOD editions. python3 -m pytest tests/review/test_r1_fips_wording.py"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from coretools import ROOT, server  # noqa: E402

from quorate.engine import Engine  # noqa: E402
from quorate.modules import _compliance_matrix as matrix  # noqa: E402

SCANNED = ("src/cockpit/quorate/**/*.js", "src/cockpit/branding/**/*", "src/quorate/**/*.py", "src/layer/**/*",
           "src/desktop/**/*", "src/boot/**/*", "src/files/**/*", "src/stacks/**/*", "editions/**/*.yaml",
           "kickstart/**/*", "docs/BLUEPRINT.md", "README.md", "docs/ai/*.md")


@pytest.mark.parametrize("text", [
    "The system uses only FIPS 140-validated cryptography. The installer turned it on.",
    "Set by the installer: only FIPS-validated cryptography is used.",
    "DNS uses unbound from the base system, with its FIPS-validated OpenSSL.",
    "Host nginx (from the base OS, so DOD uses the validated system OpenSSL)",
    "not part of the system's validated (FIPS) packages",
    "host nginx with the system OpenSSL (FIPS-validated provider on DOD editions)",
    "The crypto is FIPS-validated.",
])
def test_the_filter_catches_the_old_wording(text):
    assert matrix.forbidden_claims(text), text


@pytest.mark.parametrize("text", [
    "FIPS mode, turned on by the installer: only FIPS-approved algorithms are used. AlmaLinux 10's modules are not "
    "FIPS 140-3 validated yet.",
    "Encryption is used, but not yet FIPS-validated", "Employ FIPS-validated cryptography when used to protect CUI.",
    "FIPS-validated cryptography (3.13.11)", "Vaultwarden's cryptography is not FIPS-validated.",
    "Windows devices use nginx's own OpenSSL, which is not FIPS-validated: only for non-CUI work.",
    matrix.FIPS_POSITION,
])
def test_honest_wording_passes(text):
    assert matrix.forbidden_claims(text) == [], text


def test_no_file_people_read_claims_fips_validation():
    bad = {}
    for pattern in SCANNED:
        for path in sorted(ROOT.glob(pattern)):
            if not path.is_file() or path.suffix in (".png", ".svg", ".jpg", ".woff2", ".ttf", ".ico", ".gz"):
                continue
            try:
                text = path.read_text()
            except (UnicodeDecodeError, OSError):
                continue
            found = matrix.forbidden_claims(text)
            if found:
                bad[str(path.relative_to(ROOT))] = found[:3]
    assert bad == {}


@pytest.mark.parametrize("edition", ["dod-server", "dod-desktop"])
def test_the_dod_schema_and_status_say_fips_mode_not_validated(tmp_path, edition):
    ctx = server(tmp_path, edition)
    engine = Engine(ctx)
    text = json.dumps(engine.schema()) + json.dumps(engine.status(), default=str)
    assert matrix.forbidden_claims(text) == []
