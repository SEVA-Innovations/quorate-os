"""quorate-hardware as a package (H1): the spec installs every source file, the fragment puts it on every edition
and in both installers (lorax --installpkgs) and in every image's Quorate repository, the firmware and display
packages per base and architecture, the dracut module, and build/hardware-updates.sh (the Master's updates image)."""
from __future__ import annotations

import ast
import gzip
import importlib.machinery
import importlib.util
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HW = ROOT / "src/hardware"
SPEC = ROOT / "rpms/quorate-hardware.spec"
EDITIONS = ["consumer-server", "consumer-desktop", "dod-server", "dod-desktop"]


def load(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


ed = load(ROOT / "build/editions.py", "quorate_editions_hw")


def test_the_spec_names_its_sources_and_installs_every_file():
    first = SPEC.read_text().splitlines()[0]
    assert first == "# quorate-source: src/hardware,build/hardware-updates.sh,docs/decisions/hardware.md,rpms/LICENSE"
    assert all((ROOT / p).exists() for p in ed.spec_sources(SPEC))
    spec = SPEC.read_text()
    for f in HW.rglob("*"):
        if f.is_file() and "__pycache__" not in f.parts:
            rel = f.relative_to(HW)
            ok = str(rel) in spec or f.name in spec or (rel.parent.name == "systemd" and "$s/systemd/*.service" in spec)
            assert ok, f"{rel} is not installed by the spec"
    for unit in ("quorate-hw-power.service", "quorate-xhci.service", "quorate-xhci-recheck.service"):
        assert f"%{{_unitdir}}/{unit}" in spec
    assert "sysinit.target.wants/quorate-hw-power.service" in spec
    assert "BuildArch:      noarch" in spec and "%config(noreplace) %{_sysconfdir}/quorate/hardware.conf" in spec
    # the installer overlay M5's Master copies into every updates image, made by the same script from the same files
    assert "bash build/hardware-updates.sh --out %{buildroot}%{_datadir}/quorate/installer-updates" in spec
    assert "%{_datadir}/quorate/installer-updates/" in spec and "%undefine __brp_linkdupes" in spec


def test_the_python_runs_on_el_and_fedora_pythons():
    for f in (HW / "lib/quorate_hw.py", HW / "libexec/quorate-xhci", HW / "libexec/quorate-hw-report",
              ROOT / "src/quorate/modules/hardware.py"):
        ast.parse(f.read_text(), feature_version=(3, 9))


@pytest.mark.parametrize("f", ["lib/quorate-hw-lib.sh", "libexec/quorate-usb4-authorize", "libexec/quorate-hw-power",
                               "system-sleep/quorate-xhci"])
def test_shell_syntax(f):
    assert subprocess.run(["sh", "-n", str(HW / f)]).returncode == 0
    assert (HW / f).read_text().startswith("#!/bin/sh") or f.startswith("lib/")


def test_the_dracut_module():
    text = (HW / "dracut/90quorate-usb4/module-setup.sh").read_text()
    assert subprocess.run(["bash", "-n", str(HW / "dracut/90quorate-usb4/module-setup.sh")]).returncode == 0
    check = text.split("check() {")[1].split("}")[0]
    assert "return 0" in check and "return 255" not in check                 # every initramfs, host-only too
    assert "hostonly='' instmods thunderbolt" in text                        # module on Fedora, built in on EL
    for item in ("inst_rules 90-quorate-usb4.rules", "inst_script /usr/libexec/quorate/quorate-usb4-authorize",
                 "inst_simple /usr/lib/quorate/hardware/quorate-hw-lib.sh", "/etc/quorate/hardware.conf",
                 "/etc/quorate/edition"):
        assert item in text
    code = "\n".join(x for x in text.splitlines() if not x.lstrip().startswith("#"))
    assert "fips" not in code.lower() and "hostonly=" not in code.replace("hostonly=''", "")  # FIPS setup as it is


@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
@pytest.mark.parametrize("edition", EDITIONS)
def test_every_edition_and_installer_carries_it(edition, arch):
    p = ed.merge(edition, arch, False, allow_missing=False)
    assert "hardware" in p["fragments"]
    pk = set(p["packages"])
    assert {"quorate-hardware", "bolt", "usbutils", "pciutils", "fwupd", "linux-firmware"} <= pk
    assert "quorate-hardware" in p["installer_packages"]
    assert p["installer_packages"][0] == f"quorate-release-{edition}"
    fedora, desktop = p["base"]["base"] == "fedora", edition.endswith("desktop")
    firmware = {"amd-gpu-firmware", "amd-ucode-firmware", "intel-gpu-firmware", "mt7xxx-firmware",
                "realtek-firmware", "iwlwifi-mvm-firmware", "atheros-firmware", "brcmfmac-firmware"}
    if arch == "x86_64":
        assert firmware <= pk
        assert ("nvidia-gpu-firmware" in pk) == desktop
        assert ({"iwlwifi-mld-firmware", "iwlbluetooth-firmware", "kernel-modules-extra"} <= pk) == fedora
    else:
        assert not (firmware - {"mt7xxx-firmware", "realtek-firmware"}) & pk      # GB10: S6's gb10 fragment
        assert "kernel-modules-extra" not in pk
    assert ({"mesa-dri-drivers", "mesa-vulkan-drivers", "libva", "alsa-sof-firmware"} <= pk) == desktop
    assert ("mesa-va-drivers" in pk) == (desktop and fedora)
    ks = ed.render_kickstart(p)
    assert "\nquorate-hardware\n" in ks


def test_the_build_gives_it_to_lorax_and_the_image_repository(tmp_path):
    ed.write_plan(ed.merge("dod-server", "x86_64", False, allow_missing=False), tmp_path / "plan")
    env = (tmp_path / "plan/env.sh").read_text()
    assert re.search(r"^INSTALLER_PKGS='[^']*\bquorate-hardware\b", env, re.M)
    for base in ("fedora", "el"):
        specs = ed.spec_packages(base)
        for edition in EDITIONS:
            p = ed.merge(edition, "x86_64", False, allow_missing=False)
            if p["base"]["base"] == base:
                assert "quorate-hardware" in [r["name"] for r in ed.image_repo(p, specs)]


def test_the_updates_image_tree(tmp_path):
    if not shutil.which("cpio"):
        pytest.skip("cpio is not installed")
    out = subprocess.run(["bash", str(ROOT / "build/hardware-updates.sh"), "--out", str(tmp_path / "tree"),
                          "--img", str(tmp_path / "hardware.img")], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    tree = tmp_path / "tree"
    files = sorted(str(p.relative_to(tree)) for p in tree.rglob("*") if p.is_file() or p.is_symlink())
    assert files == sorted([
        "etc/quorate/hardware.conf", "usr/bin/quorate-hw-report", "usr/lib/quorate/hardware/quorate-hw-lib.sh",
        "usr/lib/quorate/hardware/quorate_hw.py", "usr/lib/systemd/system/quorate-hw-power.service",
        "usr/lib/systemd/system/sysinit.target.wants/quorate-hw-power.service",
        "usr/lib/udev/rules.d/90-quorate-usb4.rules", "usr/libexec/quorate/quorate-hw-power",
        "usr/libexec/quorate/quorate-hw-report", "usr/libexec/quorate/quorate-usb4-authorize"])
    assert not [f for f in files if f.split("/")[0] in ("lib", "lib64", "bin", "sbin")]   # never over the symlinks
    assert os.readlink(tree / "usr/lib/systemd/system/sysinit.target.wants/quorate-hw-power.service") == \
        "../quorate-hw-power.service"
    for name, src in (("usr/libexec/quorate/quorate-usb4-authorize", "libexec/quorate-usb4-authorize"),
                      ("usr/lib/udev/rules.d/90-quorate-usb4.rules", "udev/90-quorate-usb4.rules"),
                      ("usr/lib/quorate/hardware/quorate_hw.py", "lib/quorate_hw.py")):
        assert (tree / name).read_bytes() == (HW / src).read_bytes()
    assert os.access(tree / "usr/libexec/quorate/quorate-hw-power", os.X_OK)
    with gzip.open(tmp_path / "hardware.img") as fh:
        assert fh.read(6) == b"070701"                                         # newc cpio, gzip'd
    listing = subprocess.run(["sh", "-c", f"zcat {tmp_path / 'hardware.img'} | cpio -t --quiet"],
                             capture_output=True, text=True).stdout.split()
    assert "usr/libexec/quorate/quorate-usb4-authorize" in listing
    assert subprocess.run(["bash", str(ROOT / "build/hardware-updates.sh")], capture_output=True).returncode == 2


def test_the_decision_record_and_the_blueprint():
    doc = (ROOT / "docs/decisions/hardware.md").read_text()
    for must in ("221073", "75c8746b9d0a0", "iommu_dma_protection", "/.buildstamp", "gc_11_5_1", "Not verified"):
        assert must in doc, must
    blueprint = (ROOT / "docs/BLUEPRINT.md").read_text()
    assert re.search(r"^\| H1 \|", blueprint, re.M)
