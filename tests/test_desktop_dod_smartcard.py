"""quorate-smartcard (Quorate DOD Desktop, U3): dry-run and temporary-root tests, no root and no card needed.

Certificates are made on the fly with the system openssl so the subject/issuer handling and the DoD-style bundle
verification run against real X.509 data.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "src", "desktop", "dod", "lib"))

from quorate_dod_desktop import smartcard as sc  # noqa: E402
from quorate_dod_desktop.util import Context, Result, HelperError  # noqa: E402

OPENSSL = shutil.which("openssl")
needs_openssl = pytest.mark.skipif(not OPENSSL, reason="openssl not installed")

PAM_SDDM_EL10 = """auth     [success=done ignore=ignore default=bad] pam_selinux_permit.so
auth        substack      password-auth
-auth        optional      pam_gnome_keyring.so
auth        include       postlogin

account     required      pam_nologin.so
account     include       password-auth

password    include       password-auth

session     required      pam_selinux.so close
session     include       password-auth
"""


class FakeRunner:
    """Records commands; runs openssl for real; answers authselect/p11tool/opensc-tool from canned data."""

    def __init__(self, authselect="local with-faillock", p11=None, exports=None):
        self.calls = []
        self.authselect = authselect
        self.p11 = p11
        self.exports = exports or {}

    def __call__(self, argv, input=None):
        self.calls.append(argv)
        if argv[0] == "openssl":
            p = subprocess.run(argv, input=input, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               universal_newlines=True)
            return Result(p.returncode, p.stdout, p.stderr)
        if argv[:3] == ["authselect", "current", "--raw"]:
            return Result(0, self.authselect + "\n", "") if self.authselect else Result(2, "", "No existing config")
        if argv[:2] == ["p11tool", "--list-token-urls"]:
            if self.p11 is None:
                return Result(0, "pkcs11:model=p11-kit-trust;manufacturer=PKCS%2311%20Kit;serial=1;token=System%20Trust\n", "")
            return Result(0, "pkcs11:model=p11-kit-trust;manufacturer=PKCS%2311%20Kit;serial=1;token=Default%20Trust\n"
                             "pkcs11:model=PKCS%2315%20emulated;manufacturer=piv_II;serial=00e1;token=CAC\n", "")
        if argv[:2] == ["p11tool", "--list-all-certs"]:
            assert "p11-kit-trust" not in argv[2]
            return Result(0, self.p11, "")
        if argv[:2] == ["p11tool", "--export"]:
            return Result(0, self.exports[argv[2]], "")
        if argv[0] == "opensc-tool":
            return Result(0, "# Detected readers (pcsc)\nNr.  Card  Features  Name\n0    Yes             "
                             "Generic USB Smart Card Reader 00 00\n", "")
        return Result(0, "", "")

    def ran(self, *prefix):
        return [c for c in self.calls if c[:len(prefix)] == list(prefix)]


def make_root(tmp_path, users=("alice", "bob"), wheel=("alice",), pam=PAM_SDDM_EL10, sssd_group=True):
    root = tmp_path / "root"
    (root / "etc/pam.d").mkdir(parents=True)
    (root / "etc/sssd/conf.d").mkdir(parents=True)
    (root / "etc/sssd/pki").mkdir(parents=True)
    passwd = ["root:x:0:0:root:/root:/bin/bash"] + ["%s:x:%d:%d::/home/%s:/bin/bash" % (u, 1000 + i, 1000 + i, u)
                                                     for i, u in enumerate(users)]
    (root / "etc/passwd").write_text("\n".join(passwd) + "\n")
    groups = ["root:x:0:", "wheel:x:10:%s" % ",".join(wheel)] + (["sssd:x:977:"] if sssd_group else [])
    (root / "etc/group").write_text("\n".join(groups) + "\n")
    if pam is not None:
        (root / "etc/pam.d/sddm").write_text(pam)
    (root / "etc/sssd/sssd.conf").write_text("")
    for paths in sc.REQUIRED_PACKAGES.values():
        p = root / paths[0].lstrip("/")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("")
    return root


def ctx_for(root, runner, dry_run=False):
    return Context(root=str(root), dry_run=dry_run, runner=runner, now=1764000000)


# --- certificate fixtures ------------------------------------------------------------------------------------

def _ossl(*args, cwd):
    subprocess.run([OPENSSL] + list(args), cwd=cwd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    if not OPENSSL:
        pytest.skip("openssl not installed")
    d = str(tmp_path_factory.mktemp("pki"))
    ext = os.path.join(d, "ext.cnf")
    open(ext, "w").write("[ca]\nbasicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\n"
                         "[leaf]\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                         "extendedKeyUsage=clientAuth\n"
                         "[signer]\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                         "extendedKeyUsage=emailProtection\n")
    _ossl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-384", "-nodes", "-keyout", "root.key",
          "-out", "root.pem", "-days", "30", "-subj", "/C=US/O=U.S. Test (Lab)/OU=PKI/CN=Test Root CA 9",
          "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign", cwd=d)
    for name, subj, extsec in (("leaf", "/C=US/O=U.S. Test (Lab)/OU=PKI/OU=CONTRACTOR/CN=DOE.JANE.Q.1234567890", "leaf"),
                               ("signer", "/C=US/O=U.S. Test (Lab)/OU=PKI/CN=Bundle Signer", "signer")):
        _ossl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-keyout", name + ".key",
              "-out", name + ".csr", "-subj", subj, cwd=d)
        _ossl("x509", "-req", "-in", name + ".csr", "-CA", "root.pem", "-CAkey", "root.key", "-CAcreateserial",
              "-out", name + ".pem", "-days", "30", "-extfile", ext, "-extensions", extsec, cwd=d)
    _ossl("x509", "-in", "leaf.pem", "-outform", "DER", "-out", "leaf.der", cwd=d)
    return d


def dod_style_bundle(pki, folder, tamper=False):
    """A bundle laid out like DoD Cyber Exchange's 'PKCS#7 for DoD PKI Only' zip, signed by our test PKI."""
    os.makedirs(folder)
    shutil.copy(os.path.join(pki, "root.pem"), os.path.join(folder, "DoD_PKE_CA_chain.pem"))
    _ossl("crl2pkcs7", "-nocrl", "-certfile", os.path.join(pki, "root.pem"), "-outform", "DER", "-out",
          os.path.join(folder, "Certificates_PKCS7_v9_9_DoD.der.p7b"), cwd=folder)
    digest = hashlib.sha256(open(os.path.join(folder, "Certificates_PKCS7_v9_9_DoD.der.p7b"), "rb").read()).hexdigest()
    if tamper:
        digest = "0" * 64
    open(os.path.join(folder, "sums.txt"), "w").write("%s  Certificates_PKCS7_v9_9_DoD.der.p7b\r\n" % digest)
    _ossl("smime", "-sign", "-nodetach", "-binary", "-in", "sums.txt", "-signer", os.path.join(pki, "signer.pem"),
          "-inkey", os.path.join(pki, "signer.key"), "-outform", "DER", "-out", "Certificates_PKCS7_v9_9_DoD.sha256",
          cwd=folder)
    os.unlink(os.path.join(folder, "sums.txt"))
    fp = subprocess.run([OPENSSL, "x509", "-in", os.path.join(pki, "root.pem"), "-noout", "-fingerprint", "-sha256"],
                        stdout=subprocess.PIPE, universal_newlines=True).stdout.split("=", 1)[1].strip()
    return fp


# --- pure functions ------------------------------------------------------------------------------------------

def test_regex_escape_and_matchrule():
    assert sc.regex_escape("O=U.S. Government (DoD)+x") == "O=U\\.S\\. Government \\(DoD\\)\\+x"
    rule = sc.matchrule("CN=DOE.JANE.1234,OU=DoD,O=U.S. Government,C=US", "CN=DOD ID CA-70,O=U.S. Government,C=US")
    assert rule == ("&&<SUBJECT>^CN=DOE\\.JANE\\.1234,OU=DoD,O=U\\.S\\. Government,C=US$"
                    "<ISSUER>^CN=DOD ID CA-70,O=U\\.S\\. Government,C=US$")
    assert sc.matchrule("CN=a", None) == "<SUBJECT>^CN=a$"


def test_snippet_never_touches_sssd_domains_and_allows_desktop_services():
    text = sc.render_snippet({"ocsp": "off", "crl": False})
    assert "[domain/quorate-local]" in text and "enabled = true" in text
    assert "id_provider = proxy" in text and "proxy_lib_name = files" in text and "auth_provider = none" in text
    assert "local_auth_policy = only" in text
    assert "[sssd]" not in text and "domains" not in text.replace("[domain/", "")
    line = [l for l in text.splitlines() if l.startswith("pam_p11_allowed_services")][0]
    for s in ("+sddm", "+kde-smartcard", "+kde"):
        assert s in line
    assert "pam_cert_verification = no_ocsp" in text
    t2 = sc.render_snippet({"ocsp": "on", "crl": True})
    assert "pam_cert_verification = crl_file=/etc/sssd/pki/quorate-crl.pem, soft_crl" in t2 and "no_ocsp" not in t2


def test_certmap_rule_names_are_accounts():
    text = sc.render_certmap([{"user": "bob", "subject": "CN=B", "issuer": "CN=I"},
                              {"user": "alice", "subject": "CN=A.(x)", "issuer": "CN=I", "subject_only": True}])
    assert text.index("[certmap/quorate-local/alice]") < text.index("[certmap/quorate-local/bob]")
    assert "matchrule = <SUBJECT>^CN=A\\.\\(x\\)$" in text
    assert "matchrule = &&<SUBJECT>^CN=B$<ISSUER>^CN=I$" in text
    assert "no cards are mapped" in sc.render_certmap([])


def test_pam_sddm_update_round_trip():
    opt = sc.pam_sddm_update(PAM_SDDM_EL10, "optional")
    assert "auth        substack      system-auth" in opt and sc.PAM_MARK in opt
    assert "account     include       password-auth" in opt          # only the auth stack changes
    req = sc.pam_sddm_update(opt, "required")
    assert "auth        substack      smartcard-auth" in req and req.count(sc.PAM_MARK) == 1
    assert sc.pam_sddm_update(req, None) == PAM_SDDM_EL10
    with pytest.raises(HelperError):
        sc.pam_sddm_update("auth include common-auth\n", "optional")


# --- enable / disable ----------------------------------------------------------------------------------------

def test_enable_from_local_profile(tmp_path):
    root = make_root(tmp_path)
    r = FakeRunner(authselect="local with-faillock with-silent-lastlog")
    res = sc.cmd_enable(ctx_for(root, r))
    assert res["mode"] == "optional"
    sel = r.ran("authselect", "select")[0]
    assert sel[:3] == ["authselect", "select", "sssd"]
    assert "with-faillock" in sel and "with-smartcard" in sel and "with-smartcard-required" not in sel
    assert "--force" in sel and any(a.startswith("--backup=") for a in sel)
    assert r.ran("systemctl", "enable", "--now", "pcscd.socket") and r.ran("systemctl", "restart", "sssd.service")
    snip = root / "etc/sssd/conf.d/50-quorate-smartcard.conf"
    assert oct(snip.stat().st_mode & 0o777) == "0o640"        # root:sssd 0640 as EL 10 ships sssd.conf
    assert "services = nss, pam" in (root / "etc/sssd/sssd.conf").read_text()
    assert "system-auth" in (root / "etc/pam.d/sddm").read_text()
    assert (root / "etc/pam.d/sddm.quorate-orig").read_text() == PAM_SDDM_EL10
    assert json.loads((root / "etc/quorate/smartcard/state.json").read_text())["enabled"] is True
    assert any("import-ca" in n for n in res["notes"]) and any("map" in n for n in res["notes"])


def test_enable_keeps_existing_sssd_conf_and_uses_features(tmp_path):
    root = make_root(tmp_path, sssd_group=False)
    (root / "etc/sssd/sssd.conf").write_text("[sssd]\nservices = nss, pam, sudo\ndomains = corp.example\n")
    r = FakeRunner(authselect="sssd with-mkhomedir")
    sc.cmd_enable(ctx_for(root, r))
    assert (root / "etc/sssd/sssd.conf").read_text().startswith("[sssd]\nservices = nss, pam, sudo")
    assert r.ran("authselect", "enable-feature", "with-smartcard") and not r.ran("authselect", "select")
    assert oct((root / "etc/sssd/conf.d/50-quorate-smartcard.conf").stat().st_mode & 0o777) == "0o600"


def test_required_mode_protects_admins(tmp_path, pki):
    root = make_root(tmp_path)
    r = FakeRunner(authselect="sssd")
    with pytest.raises(HelperError, match="lock out"):
        sc.cmd_enable(ctx_for(root, r), required=True)
    sc.cmd_map(ctx_for(root, r), "bob", cert_file=os.path.join(pki, "leaf.pem"))   # bob is not in wheel
    with pytest.raises(HelperError):
        sc.cmd_enable(ctx_for(root, r), required=True)
    sc.cmd_map(ctx_for(root, r), "alice", cert_file=os.path.join(pki, "leaf.pem"))
    res = sc.cmd_enable(ctx_for(root, r), required=True)
    assert res["mode"] == "required" and any("emergency" in n for n in res["notes"])
    assert r.ran("authselect", "enable-feature", "with-smartcard-required")
    assert "smartcard-auth" in (root / "etc/pam.d/sddm").read_text()


def test_dry_run_changes_nothing(tmp_path):
    root = make_root(tmp_path)
    r = FakeRunner()
    out = open(os.devnull, "w")
    ctx = Context(root=str(root), dry_run=True, runner=r, out=out, now=1764000000)
    sc.cmd_enable(ctx)
    assert not (root / "etc/sssd/conf.d/50-quorate-smartcard.conf").exists()
    assert (root / "etc/pam.d/sddm").read_text() == PAM_SDDM_EL10
    assert not r.ran("authselect", "select") and not r.ran("systemctl")       # only read-only commands ran
    assert ["authselect", "select", "sssd", "with-faillock", "with-smartcard",
            "--backup=quorate-smartcard-1764000000", "--force"] in ctx.commands
    assert "/etc/sssd/conf.d/50-quorate-smartcard.conf" in ctx.writes


def test_disable_restores(tmp_path):
    root = make_root(tmp_path)
    r = FakeRunner(authselect="sssd with-smartcard with-faillock")
    sc.cmd_enable(ctx_for(root, r))
    sc.cmd_disable(ctx_for(root, r))
    assert not (root / "etc/sssd/conf.d/50-quorate-smartcard.conf").exists()
    assert (root / "etc/pam.d/sddm").read_text() == PAM_SDDM_EL10
    assert r.ran("authselect", "disable-feature", "with-smartcard")
    assert json.loads((root / "etc/quorate/smartcard/state.json").read_text())["enabled"] is False


# --- mapping and testing with real certificates --------------------------------------------------------------

@needs_openssl
def test_map_from_file_pem_and_der(tmp_path, pki):
    root = make_root(tmp_path)
    r = FakeRunner(authselect="sssd")
    sc.cmd_enable(ctx_for(root, r))
    res = sc.cmd_map(ctx_for(root, r), "alice", cert_file=os.path.join(pki, "leaf.der"))
    assert res["subject"] == "CN=DOE.JANE.Q.1234567890,OU=CONTRACTOR,OU=PKI,O=U.S. Test (Lab),C=US"
    assert res["issuer"] == "CN=Test Root CA 9,OU=PKI,O=U.S. Test (Lab),C=US"
    assert res["chain"]["ok"] is False                 # no CA imported yet
    cm = (root / "etc/sssd/conf.d/51-quorate-certmap.conf").read_text()
    assert "[certmap/quorate-local/alice]" in cm
    assert "<SUBJECT>^CN=DOE\\.JANE\\.Q\\.1234567890,OU=CONTRACTOR,OU=PKI,O=U\\.S\\. Test \\(Lab\\),C=US$" in cm
    assert oct((root / "etc/quorate/smartcard/mappings.json").stat().st_mode & 0o777) == "0o600"
    sc.cmd_map(ctx_for(root, r), "alice", cert_file=os.path.join(pki, "leaf.pem"), subject_only=True)
    items = sc.load_mappings(ctx_for(root, r))
    assert len(items) == 1 and items[0]["subject_only"] is True
    with pytest.raises(HelperError, match="no local account"):
        sc.cmd_map(ctx_for(root, r), "mallory", cert_file=os.path.join(pki, "leaf.pem"))
    with pytest.raises(HelperError, match="CA certificate"):
        sc.cmd_map(ctx_for(root, r), "bob", cert_file=os.path.join(pki, "root.pem"))
    sc.cmd_unmap(ctx_for(root, r), "alice")
    assert "no cards are mapped" in (root / "etc/sssd/conf.d/51-quorate-certmap.conf").read_text()


@needs_openssl
def test_map_from_card_picks_piv_authentication(tmp_path, pki):
    root = make_root(tmp_path)
    pem = open(os.path.join(pki, "leaf.pem")).read()
    listing = ("Object 0:\n\tURL: pkcs11:token=CAC;id=%02;object=Certificate%20for%20Digital%20Signature;type=cert\n"
               "\tType: X.509 Certificate (EC/ECDSA-SECP256R1)\n\tLabel: Certificate for Digital Signature\n\n"
               "Object 1:\n\tURL: pkcs11:token=CAC;id=%01;object=Certificate%20for%20PIV%20Authentication;type=cert\n"
               "\tType: X.509 Certificate (EC/ECDSA-SECP256R1)\n\tLabel: Certificate for PIV Authentication\n")
    url = "pkcs11:token=CAC;id=%01;object=Certificate%20for%20PIV%20Authentication;type=cert"
    r = FakeRunner(p11=listing, exports={url: pem})
    res = sc.cmd_map(ctx_for(root, r), "bob", from_card=True)
    assert r.ran("p11tool", "--export", url) and res["user"] == "bob"
    assert r.ran("p11tool", "--list-all-certs", "pkcs11:model=PKCS%2315%20emulated;manufacturer=piv_II;serial=00e1;token=CAC")
    with pytest.raises(HelperError, match="No smart card"):
        sc.card_certificates(ctx_for(root, FakeRunner(p11=None)))


@needs_openssl
def test_test_command_reports_trust_and_mapping(tmp_path, pki):
    root = make_root(tmp_path)
    r = FakeRunner(authselect="sssd")
    sc.cmd_enable(ctx_for(root, r))
    sc.cmd_import_ca(ctx_for(root, r), pem_file=os.path.join(pki, "root.pem"))
    rep = sc.cmd_test(ctx_for(root, r), cert_file=os.path.join(pki, "leaf.pem"))
    cert = rep["certificates"][0]
    assert cert["trusted"] is True and cert["account"] is None and rep["ok"] is False
    sc.cmd_map(ctx_for(root, r), "alice", cert_file=os.path.join(pki, "leaf.pem"))
    rep = sc.cmd_test(ctx_for(root, r), cert_file=os.path.join(pki, "leaf.pem"))
    assert rep["ok"] is True and rep["certificates"][0]["account"] == "alice"
    assert not [c for c in r.calls if "--login" in c or "pin" in " ".join(c).lower()]   # never touches the PIN


@needs_openssl
def test_import_ca_pem_dedupes_and_skips_leaf(tmp_path, pki):
    root = make_root(tmp_path)
    r = FakeRunner()
    both = tmp_path / "both.pem"
    both.write_text(open(os.path.join(pki, "root.pem")).read() + open(os.path.join(pki, "leaf.pem")).read())
    res = sc.cmd_import_ca(ctx_for(root, r), pem_file=str(both), system_trust=True)
    assert res["added"] == 1 and res["skipped"] == 1
    assert sc.cmd_import_ca(ctx_for(root, r), pem_file=str(both))["added"] == 0
    db = (root / "etc/sssd/pki/sssd_auth_ca_db.pem").read_text()
    assert db.count("BEGIN CERTIFICATE") == 1 and "Test Root CA 9" in db
    assert (root / "etc/pki/ca-trust/source/anchors/quorate-smartcard-cas.pem").exists()
    assert r.ran("update-ca-trust", "extract")


@needs_openssl
def test_import_dod_style_bundle_requires_fingerprint_and_signature(tmp_path, pki):
    root = make_root(tmp_path)
    r = FakeRunner()
    folder = str(tmp_path / "bundle")
    fp = dod_style_bundle(pki, folder)
    with pytest.raises(HelperError, match="crl.disa.mil"):
        sc.cmd_import_ca(ctx_for(root, r), dod_bundle=folder)
    with pytest.raises(HelperError, match="does not match"):
        sc.cmd_import_ca(ctx_for(root, r), dod_bundle=folder, root_fp="AA:BB")
    assert not (root / "etc/sssd/pki/sssd_auth_ca_db.pem").exists()
    res = sc.cmd_import_ca(ctx_for(root, r), dod_bundle=folder, root_fp=fp)
    assert res["added"] == 1
    # the same as a zip, like the download
    zpath = shutil.make_archive(str(tmp_path / "bundle-zip"), "zip", folder)
    assert sc.cmd_import_ca(ctx_for(root, r), dod_bundle=zpath, root_fp=fp.replace(":", "").lower())["added"] == 0
    bad = str(tmp_path / "tampered")
    dod_style_bundle(pki, bad, tamper=True)
    with pytest.raises(HelperError, match="checksum"):
        sc.cmd_import_ca(Context(root=str(tmp_path / "other"), runner=r), dod_bundle=bad, root_fp=fp)


def test_status_and_cli_json(tmp_path, capsys):
    root = make_root(tmp_path)
    assert sc.main(["--root", str(root), "--json", "status"]) == 0
    st = json.loads(capsys.readouterr().out)
    assert st["enabled"] is False and st["sddm_auth_stack"] == "password-auth" and st["trusted_cas"] == 0
    assert sc.main(["--root", str(root), "--dry-run", "map", "nobody", "--cert", "/nonexistent"]) == 1
    assert "no local account" in capsys.readouterr().err.lower()
