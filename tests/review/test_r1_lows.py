"""R1-014 .. R1-018 (the low findings) fixed. python3 -m pytest tests/review/test_r1_lows.py"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from compliance_fixtures import apply_compliance, dod  # noqa: E402
from coretools import ROOT  # noqa: E402

from quorate.engine import Engine  # noqa: E402
from quorate.modules import _compliance_checks as checks  # noqa: E402


# ------------------------------------------------------------------------------------------------ R1-014
@pytest.mark.parametrize("name,state", [("FIPS", "fips"), ("FIPS:OSPP", "tightened"), ("FIPS:NO-SHA1", "tightened"),
                                        ("FIPS:AD-SUPPORT", "loosened"), ("FIPS:SHA1", "loosened"),
                                        ("FIPS:OSPP:AD-SUPPORT", "loosened"), ("DEFAULT", "other"), ("", "other")])
def test_fips_sub_policies(name, state):
    assert checks.fips_policy_state(name)[0] == state


def test_a_loosening_sub_policy_is_partial_and_set_back(tmp_path):
    ctx = dod(tmp_path)
    (tmp_path / "etc/crypto-policies/state").mkdir(parents=True, exist_ok=True)
    (tmp_path / "etc/crypto-policies/state/current").write_text("FIPS:AD-SUPPORT\n")
    check = checks.check_crypto_policy(ctx, {})
    assert check["state"] == "partial" and "AD-SUPPORT" in check["detail"]
    apply_compliance(ctx)
    assert "update-crypto-policies --set FIPS" in ctx.runner.commands


# ------------------------------------------------------------------------------------------------ R1-015
def test_the_reported_user_comes_only_from_open_webuis_key():
    from quorate.modules._ai import router
    h = object.__new__(router.Handler)
    h.headers = {"X-OpenWebUI-User-Email": "alice@example.org"}
    person = {"id": "k1", "owner": "bob", "kind": "person"}
    webui = {"id": "svc-open-webui", "owner": "open-webui", "kind": "service"}
    assert h.who(person) == "bob" and h.reported_user(person) is None        # bob cannot log as alice
    assert h.who(webui) == "open-webui" and h.reported_user(webui) == "alice@example.org"


# ------------------------------------------------------------------------------------------------ R1-016
@pytest.mark.skipif(__import__("shutil").which("openssl") is None, reason="needs openssl")
@pytest.mark.parametrize("address,ip_san", [("fd00::5", False), ("192.168.1.50", True)])
def test_an_ipv6_worker_gets_a_certificate_that_verifies(tmp_path, address, ip_san):
    import subprocess
    from test_ai_devices_join import csr, quorate
    from quorate.modules import _ai_join as join
    ctx = quorate(tmp_path)
    state = next(p.parent for p in tmp_path.rglob("ca.crt") if (p.parent / "ca.key").exists())
    pem = join._issue(state, "wabc.workers.quorate.home.arpa", address, "serverAuth, clientAuth",
                      csr_pem=csr(tmp_path))
    (tmp_path / "leaf.pem").write_text(pem)
    ok = subprocess.run(["openssl", "verify", "-CAfile", str(state / "ca.crt"), str(tmp_path / "leaf.pem")],
                        capture_output=True, text=True)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    text = subprocess.run(["openssl", "x509", "-in", str(tmp_path / "leaf.pem"), "-noout", "-ext", "subjectAltName"],
                          capture_output=True, text=True).stdout
    assert "DNS:wabc.workers.quorate.home.arpa" in text and ("IP Address" in text) is ip_san


# ------------------------------------------------------------------------------------------------ (found on the way)
def test_device_serials_are_whole_bytes():
    """The IPsec device CA's serials as openssl's index wants them (a random serial with a leading zero digit made
    test_network_remote.py::test_ipsec_certificates_from_the_ca fail now and then: "bad serial number length")."""
    from quorate.modules.remote_access import _index_serial
    assert _index_serial("0a3f") == "0A3F" and _index_serial("a3f") == "0A3F" and _index_serial("00ab") == "AB"
    assert all(len(_index_serial(f"{n:032x}")) % 2 == 0 for n in (1, 15, 16, 255, 4096, 2 ** 124))
