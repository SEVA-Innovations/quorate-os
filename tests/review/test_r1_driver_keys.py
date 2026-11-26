"""R1-006 fixed: a driver pack's keys never go into the system's RPM keyring. Only the keys its manifest lists check
its RPMs, in a throw-away keyring (rpmkeys --dbpath/_keyringpath, a signature required), and every install checks
the pack strictly (no unlisted files). The AI worker's setup does the same.
python3 -m pytest tests/review/test_r1_driver_keys.py"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ai_driver_fixtures import machine, make_pack  # noqa: E402
from coretools import ROOT, request  # noqa: E402

from quorate.engine import Engine  # noqa: E402

PACK = "run/media/admin/QDRIVERS/quorate-driver-pack"
FILES = {"rpms/xrt-2.25.0-2.fc45.x86_64.rpm": b"fake rpm\n", "rpms/repodata/repomd.xml": b"<repomd/>\n",
         "keys/amd-xrt.asc": b"-----BEGIN PGP PUBLIC KEY BLOCK-----\nx\n-----END PGP PUBLIC KEY BLOCK-----\n",
         "LICENSES/xrt-Apache-2.0.txt": b"Apache License 2.0\n"}


def apply(ctx, **choices):
    return Engine(ctx).apply(request(**{"ai-drivers": {"install": "offline", **choices}}), only=["ai-drivers"])


def test_listed_keys_check_the_rpms_in_a_keyring_of_their_own(tmp_path):
    ctx = machine(tmp_path, "strix", "fedora", installed={"rocm-hip": "7.2.2"})
    make_pack(tmp_path / PACK, "fedora", "x86_64", ["xrt", "rocm", "vulkan"], files=FILES)
    assert apply(ctx), "\n".join(ctx.lines)
    c = ctx.runner.commands
    assert not any(x.startswith("rpm --import") for x in c), "nothing goes into the system keyring"
    imports = [x for x in c if x.startswith("rpmkeys --dbpath /run/quorate/driver-pack-keys-") and "--import" in x]
    assert imports and all(x.endswith(f"/{PACK}/keys/amd-xrt.asc") for x in imports)   # one per install
    assert any("--checksig" in x and "_pkgverify_level signature" in x and x.endswith("xrt-2.25.0-2.fc45.x86_64.rpm")
               for x in c)
    dnf = [x for x in c if x.startswith("dnf")]
    assert dnf and all("--setopt=quorate-driver-pack.gpgcheck=0" in x for x in dnf)
    assert not list((tmp_path / "run/quorate").glob("driver-pack-keys-*")), "the keyring is thrown away"


def test_an_unlisted_key_added_to_the_drive_stops_the_install(tmp_path):
    ctx = machine(tmp_path, "strix", "fedora", installed={"rocm-hip": "7.2.2"})
    pack = make_pack(tmp_path / PACK, "fedora", "x86_64", ["xrt", "rocm", "vulkan"], files=FILES)
    (pack / "keys/evil.asc").write_bytes(b"attacker's key\n")
    assert not apply(ctx)
    c = ctx.runner.commands
    assert not any(x.startswith(("dnf", "rpm --import")) for x in c) and not any("evil.asc" in x for x in c)
    assert any("not in the manifest" in line for line in ctx.lines)


def test_an_rpm_not_signed_by_the_packs_keys_is_not_installed(tmp_path):
    ctx = machine(tmp_path, "strix", "fedora", installed={"rocm-hip": "7.2.2"})
    make_pack(tmp_path / PACK, "fedora", "x86_64", ["xrt", "rocm", "vulkan"], files=FILES)
    ctx.runner.on("rpmkeys", reply=lambda cmd, _in: (1 if "--checksig" in cmd else 0, "", "SIGNATURES NOT OK"))
    assert not apply(ctx)
    assert not any(x.startswith("dnf") for x in ctx.runner.commands)
    assert any("not signed by the pack's keys" in line for line in ctx.lines)


def test_the_worker_never_imports_pack_keys_either(tmp_path):
    sys.path.insert(0, str(ROOT / "src/ai-worker/linux"))
    import quorate_ai_worker as w
    folder = make_pack(tmp_path / "pack", "fedora", "x86_64", ["xrt"], files=FILES)
    s = w.System(str(tmp_path / "root"), dry=True)
    assert w.package_install(s, "fedora", ["xrt"], str(folder)) == 0
    flat = [" ".join(c) for c in s.commands]
    assert not any(x.startswith("rpm --import") for x in flat)
    assert any(x.startswith("rpmkeys --dbpath") and "--checksig" in x for x in flat)
    assert any(x.startswith("dnf") and "gpgcheck=0" in x for x in flat)
    s.answers.append((("rpmkeys",), lambda cmd, _in: (1 if "--checksig" in cmd else 0, "", "")))
    try:
        w.package_install(s, "fedora", ["xrt"], str(folder))
        raise AssertionError("an RPM the keys do not sign must stop the install")
    except w.WorkerError:
        pass
    assert json.loads((folder / "quorate-driver-pack.json").read_text())["files"]
