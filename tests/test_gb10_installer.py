"""The EXPERIMENTAL aarch64 installer for GB10 machines: editions/fragments/gb10.yaml in the build plans, its
install-time script (run here against a fake installer: fake /sys, fake media, stub dnf/chroot), and the recipe in
build/aarch64 (pinned sources that agree with each other). Nothing here builds a kernel or an ISO."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "build"))
editions = pytest.importorskip("editions")          # build/editions.py (needs PyYAML, as A2's tests)
AARCH64 = ROOT / "build/aarch64"


def versions() -> dict[str, str]:
    out = {}
    for line in (AARCH64 / "gb10-versions.env").read_text().splitlines():
        m = re.match(r"^([A-Z0-9_]+)=(.*)$", line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def plan(edition: str, arch: str) -> dict:
    return editions.merge(edition, arch, allow_missing=True)


@pytest.mark.parametrize("edition", ["consumer-server", "dod-server"])
def test_gb10_is_in_the_aarch64_plans_only(edition):
    p = plan(edition, "aarch64")
    assert "gb10" in p["fragments"]
    assert {"nvidia-drm.modeset=1", "modprobe.blacklist=nouveau"} <= set(p["boot_args"])
    assert "rdma-core" in p["packages"] and "linux-firmware" in p["packages"]
    # Nothing the public repositories cannot resolve (the GB10 RPMs are installed at the end, from the image).
    frag = editions.load_fragment("gb10")
    own = [x for values in frag["packages"].values() for x in values]
    assert not [x for x in own if "gb10" in x or "nvidia" in x or x.startswith("kernel")]
    assert any(name == "gb10" for name, _ in p["posts_nochroot"])
    x86 = plan(edition, "x86_64")
    assert "gb10" not in x86["fragments"] and "nvidia-drm.modeset=1" not in x86["boot_args"]


def test_fedora_gets_its_split_firmware_and_el_not():
    assert "realtek-firmware" in plan("consumer-server", "aarch64")["packages"]
    assert "realtek-firmware" not in plan("dod-server", "aarch64")["packages"]


def test_desktop_editions_skip_it():
    p = plan("consumer-desktop", "aarch64")
    assert "gb10" in p["skipped"] and "gb10" not in p["fragments"]


def test_dod_keeps_fips_first():
    args = plan("dod-server", "aarch64")["boot_args"]
    assert args[0] == "fips=1"


def nochroot_script(edition: str) -> str:
    ks = editions.render_kickstart(plan(edition, "aarch64"))
    block = ks.split("%post --nochroot --log=/tmp/quorate-ks-post-gb10.log\n", 1)[1].split("\n%end", 1)[0]
    return block


@pytest.mark.parametrize("edition", ["consumer-server", "dod-server"])
def test_the_kickstart_renders_and_its_script_is_valid_shell(edition, tmp_path):
    ks = editions.render_kickstart(plan(edition, "aarch64"))
    assert ks.count("%post") == ks.count("%end") - 1 and "@@" not in ks
    script = tmp_path / "gb10.sh"
    script.write_text(nochroot_script(edition))
    subprocess.run(["bash", "-n", str(script)], check=True)


def fake_installer(tmp_path, *, gb10: bool, repo: bool, base: str = "el"):
    sysfs = tmp_path / "sys"
    dev = sysfs / "bus/pci/devices/000f:01:00.0"
    dev.mkdir(parents=True)
    (dev / "vendor").write_text("0x10de\n")
    (dev / "device").write_text("0x2e12\n" if gb10 else "0x2330\n")
    (sysfs / "class/dmi/id").mkdir(parents=True)
    (sysfs / "class/dmi/id/product_name").write_text("Some aarch64 server\n")
    sysroot = tmp_path / "sysroot"
    (sysroot / "root").mkdir(parents=True)
    (sysroot / "etc/yum.repos.d").mkdir(parents=True)
    media = tmp_path / "media"
    kver = "6.12.0-249.gb10.0.el10.aarch64"
    if repo:
        r = media / "gb10-repo"
        r.mkdir(parents=True)
        for name in ("kernel-core-6.12.0-249.gb10.0.el10.aarch64.rpm", "kernel-modules-6.12.0-249.gb10.0.el10.aarch64.rpm",
                     "kernel-headers-6.12.0-249.gb10.0.el10.aarch64.rpm",
                     "kmod-nvidia-open-gb10-620.70.10-1.el10.aarch64.rpm"):
            (r / name).write_text("")
        (r / "GB10-BUILD.txt").write_text(f"kernel_release={kver}\nsource=redhat\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls.log"
    # dnf "installs" the kernel by making its modules folder; chroot records what runs inside.
    (bin_dir / "dnf").write_text(f'#!/bin/sh\necho "dnf $*" >> {calls}\nmkdir -p {sysroot}/lib/modules/{kver}\n')
    (bin_dir / "chroot").write_text(f'#!/bin/sh\necho "chroot $*" >> {calls}\n')
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    env = dict(os.environ, ANA_INSTALL_PATH=str(sysroot), QUORATE_GB10_SYS=str(sysfs), QUORATE_GB10_MEDIA=str(media),
               QUORATE_BASE=base, PATH=f"{bin_dir}:{os.environ['PATH']}")
    return sysroot, calls, env


def run_script(tmp_path, env, edition="dod-server"):
    script = tmp_path / "gb10.sh"
    script.write_text(nochroot_script(edition))
    return subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True, timeout=60)


def test_not_a_gb10_nothing_happens(tmp_path):
    sysroot, calls, env = fake_installer(tmp_path, gb10=False, repo=True)
    proc = run_script(tmp_path, env)
    assert proc.returncode == 0 and "not a GB10" in proc.stdout
    assert not calls.exists() and not (sysroot / "root/QUORATE-GB10.txt").exists()


def test_gb10_without_the_repository_is_told_so(tmp_path):
    sysroot, calls, env = fake_installer(tmp_path, gb10=True, repo=False)
    proc = run_script(tmp_path, env)
    assert proc.returncode == 0 and not calls.exists()
    note = (sysroot / "root/QUORATE-GB10.txt").read_text()
    assert "no GB10 repository" in note and "quorate-layer" in note


def test_gb10_with_the_repository_installs_kernel_modules_and_driver(tmp_path):
    sysroot, calls, env = fake_installer(tmp_path, gb10=True, repo=True)
    proc = run_script(tmp_path, env)
    assert proc.returncode == 0, proc.stderr
    log = calls.read_text()
    dnf = next(line for line in log.splitlines() if line.startswith("dnf "))
    assert f"--installroot={sysroot}" in dnf and "kernel-core-6.12.0-249.gb10" in dnf and "kmod-nvidia-open-gb10" in dnf
    assert "kernel-headers" not in dnf and "--exclude=kmod-nvidia*-dkms" in dnf and "nvidia-driver" in dnf
    assert "chroot " + str(sysroot) + " grubby --set-default=/boot/vmlinuz-6.12.0-249.gb10.0.el10.aarch64" in log
    assert f"chroot {sysroot} bash /root/quorate-gb10-post.sh" in log
    post = (sysroot / "root/quorate-gb10-post.sh").read_text()
    assert "excludepkgs" in post and "nvidia-ctk runtime configure --runtime=docker" in post
    assert "EXPERIMENTAL" in (sysroot / "root/QUORATE-GB10.txt").read_text()
    subprocess.run(["bash", "-n", str(sysroot / "root/quorate-gb10-post.sh")], check=True)


def test_fedora_uses_rpm_fusions_driver_names(tmp_path):
    sysroot, calls, env = fake_installer(tmp_path, gb10=True, repo=True, base="fedora")
    assert run_script(tmp_path, env, "consumer-server").returncode == 0
    dnf = next(line for line in calls.read_text().splitlines() if line.startswith("dnf "))
    assert "xorg-x11-drv-nvidia" in dnf and "--exclude=akmod-nvidia*" in dnf


def test_held_back_kernels_in_the_new_system(tmp_path):
    """The python part of quorate-gb10-post.sh: distribution repositories exclude kernels, GB10/NVIDIA ones not."""
    sysroot, calls, env = fake_installer(tmp_path, gb10=True, repo=True)
    run_script(tmp_path, env)
    post = (sysroot / "root/quorate-gb10-post.sh").read_text()
    code = post.split("python3 - <<'PY'\n", 1)[1].split("\nPY\n", 1)[0].replace("/etc/yum.repos.d", str(tmp_path / "repos"))
    repos = tmp_path / "repos"
    repos.mkdir()
    (repos / "almalinux-baseos.repo").write_text("[baseos]\nname=BaseOS\nbaseurl=https://x/\n")
    (repos / "cuda-rhel10.repo").write_text("[cuda-rhel10-sbsa]\nbaseurl=https://y/\n")
    subprocess.run([sys.executable, "-c", code], check=True)
    assert "excludepkgs = kernel kernel-core" in (repos / "almalinux-baseos.repo").read_text()
    assert "excludepkgs" not in (repos / "cuda-rhel10.repo").read_text()


def test_recipe_pins_agree():
    v = versions()
    assert re.fullmatch(r"kernel-6\.12\.0-\d+\.gb10\.\d+\.el10", v["RH_GB10_TAG"])
    assert re.fullmatch(r"Ubuntu-nvidia-\d+\.\d+\.\d+-\d+\.\d+", v["NVK_TAG"])
    assert v["GB10_PAGES"] in ("4k", "64k")
    spec = (AARCH64 / "kmod-nvidia-open-gb10.spec").read_text()
    assert f"%global driver_version {v['NVIDIA_EL_VERSION']}" in spec
    assert "Provides:       nvidia-kmod = %{epoch}:%{version}" in spec and "Epoch:          3" in spec
    for key in ("NVIDIA_EL_VERSION", "NVIDIA_FEDORA_VERSION"):
        assert re.fullmatch(r"\d{3}\.\d+\.\d+", v[key])
    cfg = (AARCH64 / "fedora-gb10.config").read_text()
    assert "CONFIG_SECURITY_SELINUX=y" in cfg and "CONFIG_ARM64_4K_PAGES=y" in cfg


def test_recipe_scripts_are_valid_and_print_their_plan():
    for name in ("build-gb10.sh", "resolve-gb10.sh"):
        subprocess.run(["bash", "-n", str(AARCH64 / name)], check=True)
    v = versions()
    el = subprocess.run(["bash", str(AARCH64 / "build-gb10.sh"), "--base", "el", "--print"], check=True,
                        capture_output=True, text=True).stdout
    assert v["RH_GB10_TAG"] in el and "-arm64_64k" in el and "dist-rpms" in el      # 4 KiB pages by default
    fedora = subprocess.run(["bash", str(AARCH64 / "build-gb10.sh"), "--base", "fedora", "--print"], check=True,
                            capture_output=True, text=True).stdout
    assert v["NVK_TAG"] in fedora and "--flavour nvidia " in fedora and "binrpm-pkg" in fedora
    k64 = subprocess.run(["bash", str(AARCH64 / "build-gb10.sh"), "--base", "el", "--pages", "64k", "--print"],
                         check=True, capture_output=True, text=True).stdout
    assert "-arm64_4k" in k64


@pytest.mark.skipif(shutil.which("rpmspec") is None, reason="rpmspec is not installed here")
def test_kmod_spec_parses():
    subprocess.run(["rpmspec", "-P", "--define", "kernel_release 6.12.0-249.gb10.0.el10.aarch64",
                    str(AARCH64 / "kmod-nvidia-open-gb10.spec")], check=True, capture_output=True)
