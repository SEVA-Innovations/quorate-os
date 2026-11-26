"""I2's live AlmaLinux 10 finding (not in R1.md): after the DOD compliance apply, `chpasswd` without -c went through
PAM and took minutes of CPU. Every Linux password Quorate sets (people's computer accounts, kiosk screens) now goes
through _idhelpers.set_system_password: chpasswd -c SHA512 -s 100000 (FIPS-approved hash, the compliance module's
rounds), the password only on stdin, a time limit, and plain words when it fails.
python3 -m pytest tests/review/test_i2_passwords.py"""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from coretools import ROOT  # noqa: E402
from test_identity_logins import box  # noqa: E402

from quorate.engine import Engine  # noqa: E402
from quorate.errors import SetupError  # noqa: E402
from quorate.modules import _idhelpers as h  # noqa: E402

EXPLICIT = ["chpasswd", "--crypt-method", "SHA512", "--sha-rounds", "100000"]


def test_no_bare_chpasswd_anywhere():
    """Every chpasswd in Quorate's code names its method and rounds (so it never goes through PAM)."""
    bad = []
    for path in sorted((ROOT / "src").rglob("*.py")):
        for n, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if re.search(r"""["']chpasswd["']""", line) and not line.startswith("CHPASSWD = ("):
                bad.append(f"{path.relative_to(ROOT)}:{n}: {line.strip()}")
    for path in [p for p in list((ROOT / "src").rglob("*")) + list((ROOT / "kickstart").rglob("*")) +
                 list((ROOT / "editions").rglob("*.yaml")) if p.is_file() and p.suffix in ("", ".sh", ".ks", ".yaml")]:
        for n, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if re.search(r"^\s*[^#]*\bchpasswd\b(?!\s+(-c|--crypt-method))", line):
                bad.append(f"{path.relative_to(ROOT)}:{n}: {line.strip()}")
    assert bad == []


@pytest.mark.parametrize("edition", ["dod-desktop", "consumer-desktop"])
def test_kiosk_and_computer_account_passwords_name_their_method(tmp_path, edition):
    ctx, kc = box(tmp_path, edition)
    r = Engine(ctx).action("logins", "add_login", {"name": "Ops wall", "kind": "kiosk",
                                                    "url": "https://cipher.quorate.internal", "autologin": False})
    call = ctx.runner.find("chpasswd")[-1]
    assert list(call.cmd) == EXPLICIT and call.input == f"kiosk-ops-wall:{r['secret']}\n"
    assert r["secret"] not in " ".join(call.cmd)
    p = Engine(ctx).action("identity", "add_person", {"username": "mere", "name": "Mere", "os_account": True,
                                                       "groups": []})
    call = ctx.runner.find("chpasswd")[-1]
    assert list(call.cmd) == EXPLICIT and call.input == f"mere:{p['secret']}\n"


def test_a_password_that_hangs_is_a_plain_error(tmp_path):
    ctx, _ = box(tmp_path, "dod-server")
    ctx.runner.on("chpasswd", reply=lambda cmd, _in: (124, "", "chpasswd: no answer after 60 s"))
    with pytest.raises(SetupError, match="took too long"):
        h.set_system_password(ctx, "kiosk-x", "Abc-123-def")
    with pytest.raises(SetupError):
        h.set_system_password(ctx, "bad name", "x")
