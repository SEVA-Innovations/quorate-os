"""Sample machines for the AI drivers and devices tests (S7): a dry root with /proc, /sys, /dev and firmware files,
the hardware profile quorate.hardware makes from them, and a dry-run Context on Fedora 45, AlmaLinux 10.3 or the
DGX OS layer.

Where the strings come from: Strix Halo / GB10 lspci lines and IDs as in tests/test_core_hardware.py (pci.ids
2026.11.25). Kernels: Fedora 45 7.3.4-300.fc45 and AlmaLinux 10.3 6.12.0-264.el10 (the distributions' package
pages, 2026-11-26). GUESSES (marked): every Gorgon Halo string, the NPU firmware version strings, the GB10's DMI
names."""
from __future__ import annotations

import os
from pathlib import Path

from coretools import ROOT  # noqa: F401  (puts src/ on the path)
from quorate import hardware as hwmod
from quorate.context import Context
from quorate.runner import FakeRunner

GIB_KB = 1024 * 1024
KERNELS = {"fedora": "7.3.4-300.fc45.x86_64", "el": "6.12.0-264.el10.x86_64", "ubuntu-layer": "6.11.0-1016-nvidia"}
OS_RELEASE = {
    "fedora": 'NAME="Quorate"\nID=quorate\nID_LIKE=fedora\nVERSION_ID=45\nPRETTY_NAME="Quorate 2.0 (Fedora 45)"\n',
    "el": 'NAME="Quorate"\nID=quorate\nID_LIKE="rhel centos fedora"\nVERSION_ID="10.3"\n'
          'PRETTY_NAME="Quorate 2.0 (EL 10.3)"\n',
    "ubuntu-layer": 'NAME="Ubuntu"\nID=ubuntu\nVERSION_ID="24.04"\nPRETTY_NAME="DGX OS 7 (Ubuntu 24.04)"\n',
}

STRIX_LSPCI = """\
0000:c5:00.0 VGA compatible controller [0300]: Advanced Micro Devices, Inc. [AMD/ATI] Strix Halo [Radeon Graphics / \
Radeon 8050S Graphics / Radeon 8060S Graphics] [1002:1586] (rev c1)
0000:c6:00.1 Signal processing controller [1180]: Advanced Micro Devices, Inc. [AMD] Strix/Krackan/Krackan2/Strix \
Halo Neural Processing Unit [1022:17f0] (rev 11)
"""
GORGON_LSPCI = """\
0000:c5:00.0 Display controller [0380]: Advanced Micro Devices, Inc. [AMD/ATI] Device [1002:1590]
0000:c6:00.1 Signal processing controller [1180]: Advanced Micro Devices, Inc. [AMD] Neural Processing Unit [1022:17f0]
"""
GB10_LSPCI = """\
0000:01:00.0 Ethernet controller [0200]: Mellanox Technologies MT2910 Family [ConnectX-7] [15b3:1021]
000f:01:00.0 3D controller [0302]: NVIDIA Corporation GB20B [GB10] [10de:2e12] (rev a1)
"""
RTX_LSPCI = """\
0000:00:02.0 VGA compatible controller [0300]: Intel Corporation AlderLake-S GT1 [8086:4680] (rev 0c)
0000:01:00.0 VGA compatible controller [0300]: NVIDIA Corporation AD104 [GeForce RTX 4070] [10de:2786] (rev a1)
"""
CPU_LSPCI = "0000:00:02.0 VGA compatible controller [0300]: Intel Corporation Alder Lake-N [UHD Graphics] [8086:46d1]\n"


def _files(root: Path, files: dict) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def cpuinfo(model: str, vendor: str = "AuthenticAMD", cores: int = 4) -> str:
    return "".join(f"processor\t: {i}\nvendor_id\t: {vendor}\nmodel name\t: {model}\n\n" for i in range(cores))


def arm_cpuinfo(cores: int = 20) -> str:
    return "".join(f"processor\t: {i}\nCPU implementer\t: 0x41\nCPU part\t: 0xd85\n\n" for i in range(cores))


def meminfo(gib: float) -> str:
    return f"MemTotal:       {int(gib * GIB_KB)} kB\nMemFree:        1000 kB\n"


def halo_files(kernel: str, *, gtt: float = 62.5, vram: float = 0.5, npu_module: bool = True,
               npu_loaded: bool = True, fw_version: str = "1.1.2.64", gfx_firmware: bool = True) -> dict:
    files = {
        "sys/class/kfd/kfd/topology/nodes/0/properties": "cpu_cores_count 16\nsimd_count 0\n",
        "sys/class/kfd/kfd/topology/nodes/1/properties": f"simd_count 80\ngfx_target_version 110501\n"
                                                         f"location_id {0xc5 << 8}\ndomain 0\n",
        "sys/class/drm/card1/device/uevent": "DRIVER=amdgpu\nPCI_SLOT_NAME=0000:c5:00.0\n",
        "sys/class/drm/card1/device/mem_info_vram_total": str(int(vram * 1024 ** 3)),
        "sys/class/drm/card1/device/mem_info_gtt_total": str(int(gtt * 1024 ** 3)),
        "sys/module/amdgpu/version": "",
        "sys/module/ttm/parameters/pages_limit": str(int(gtt * 262144)),
        "dev/kfd": "", "dev/dri/renderD128": "",
        "usr/lib/firmware/amdnpu/17f0_10/npu.sbin.xz": "",
    }
    if gfx_firmware:
        files["usr/lib/firmware/amdgpu/gc_11_5_1_mec.bin.xz"] = ""
    if npu_module:
        files[f"lib/modules/{kernel}/kernel/drivers/accel/amdxdna/amdxdna.ko.xz"] = ""
    if npu_loaded:
        files["sys/class/accel/accel0/device/uevent"] = "DRIVER=amdxdna\nPCI_SLOT_NAME=0000:c6:00.1\n"
        files["sys/bus/pci/drivers/amdxdna/0000:c6:00.1/fw_version"] = fw_version + "\n"
        files["dev/accel/accel0"] = ""
    return files


def machine(tmp_path: Path, kind: str, base: str = "fedora", edition: str | None = None, *,
            installed: dict | None = None, extra: dict | None = None, secure_boot: bool = False,
            runner: FakeRunner | None = None) -> Context:
    """A dry-run context for one sample machine: kind = strix | gorgon | gb10 | rtx | cpu."""
    root = tmp_path
    edition = edition or ("dod-server" if base == "el" else "consumer-server")
    kernel = KERNELS[base] if kind != "gb10" or base == "ubuntu-layer" else "7.3.4-300.fc45.aarch64"
    files: dict = {"etc/os-release": OS_RELEASE[base], "proc/cmdline": f"BOOT_IMAGE=/vmlinuz-{kernel} root=UUID=x ro"}
    lspci = CPU_LSPCI
    if kind == "strix":
        lspci = STRIX_LSPCI
        files.update({"proc/cpuinfo": cpuinfo("AMD RYZEN AI MAX+ 395 w/ Radeon 8060S", cores=32),
                      "proc/meminfo": meminfo(125.0)})
        files.update(halo_files(kernel, npu_module=base == "fedora", npu_loaded=base == "fedora"))
    elif kind == "gorgon":                                                      # GUESS: names and IDs
        lspci = GORGON_LSPCI
        files.update({"proc/cpuinfo": cpuinfo("AMD RYZEN AI MAX+ PRO 495 w/ Radeon 8065S", cores=32),
                      "proc/meminfo": meminfo(187.5)})
        files.update(halo_files(kernel, gtt=93.7, npu_module=base == "fedora", npu_loaded=False))
    elif kind == "gb10":
        lspci = GB10_LSPCI
        files.update({"proc/cpuinfo": arm_cpuinfo(), "proc/meminfo": meminfo(119.7),
                      "sys/class/dmi/id/product_name": "NVIDIA DGX Spark\n"})                         # GUESS
        if base == "ubuntu-layer":
            files.update({
                "proc/driver/nvidia/version": "NVRM version: NVIDIA UNIX Open Kernel Module for aarch64  580.95.05  "
                                              "Release Build\n",
                "proc/driver/nvidia/gpus/000f:01:00.0/information": "Model: \t\t NVIDIA GB10\n",
                "etc/docker/daemon.json": '{"runtimes": {"nvidia": {"path": "nvidia-container-runtime"}}}\n',
                "etc/cdi/nvidia.yaml": "cdiVersion: 0.5.0\n"})
    elif kind == "rtx":
        lspci = RTX_LSPCI
        files.update({"proc/cpuinfo": cpuinfo("12th Gen Intel(R) Core(TM) i7-12700K", "GenuineIntel", 20),
                      "proc/meminfo": meminfo(62.6), "sys/module/nouveau/version": "", "dev/dri/renderD128": ""})
    else:
        files.update({"proc/cpuinfo": cpuinfo("Intel(R) N100", "GenuineIntel"), "proc/meminfo": meminfo(15.4)})
    files.update(extra or {})
    _files(root, files)
    fake = runner or FakeRunner()
    fake.on("lspci", stdout=lspci)
    hw = hwmod.detect(root, fake)
    arch = "aarch64" if kind == "gb10" else "x86_64"
    fake.on("uname", "-r", stdout=kernel + "\n")
    fake.on("mokutil", "--sb-state", stdout="SecureBoot enabled\n" if secure_boot else "SecureBoot disabled\n")
    pkgs = dict(installed or {})

    def rpm_q(cmd, _input):
        names = [c for c in cmd[4:]]
        out = "".join(f"{n} {pkgs[n]}\n" if n in pkgs else f"package {n} is not installed\n" for n in names)
        return (0 if all(n in pkgs for n in names) else len(names)), out, ""

    def dpkg_q(cmd, _input):
        names = [c for c in cmd[3:]]
        return 0, "".join(f"{n} {pkgs[n]} installed\n" for n in names if n in pkgs), ""

    fake.on("rpm", "-q", reply=rpm_q)
    fake.on("dpkg-query", reply=dpkg_q)
    if kind != "gb10" or base != "ubuntu-layer":
        fake.missing.update({"nvidia-ctk", "nvidia-smi", "rocminfo", "xrt-smi"})
    else:
        fake.missing.update({"rocminfo", "xrt-smi"})
    ctx = Context.dry(root, edition=edition, base=base, arch=arch, hardware=hw, runner=fake)
    group = (root / "etc/group").read_text()
    if "render:" not in group:
        (root / "etc/group").write_text(group + "render:x:105:\nvideo:x:39:\n")
    return ctx


def components(plan: dict) -> dict:
    return {c["id"]: c for c in plan["components"]}


def make_pack(folder: Path, base: str, arch: str, components: list[str], release: str = "45",
              files: dict | None = None) -> Path:
    """A small driver pack (fake RPM files) with its manifest, as build/driver-pack.sh lays it out."""
    from quorate.modules import ai_drivers as ad
    folder.mkdir(parents=True, exist_ok=True)
    for rel, data in (files or {"rpms/xrt-2.25.0-2.fc45.x86_64.rpm": b"fake rpm\n",
                                "rpms/repodata/repomd.xml": b"<repomd/>\n",
                                "LICENSES/xrt-Apache-2.0.txt": b"Apache License 2.0\n"}).items():
        p = folder / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    meta = {"id": f"{base}{release}-{arch}-test", "base": base, "release": release, "arch": arch,
            "profiles": ["amd-halo"], "components": [{"id": c, "packages": []} for c in components]}
    man = ad.build_manifest(folder, meta)
    import json
    (folder / ad.MANIFEST).write_text(json.dumps(man, indent=2))
    os.chmod(folder, 0o755)
    return folder
