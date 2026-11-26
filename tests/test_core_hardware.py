"""Hardware detection from sample /proc, /sys and lspci text (blueprint 3.6).

Where the strings come from: the Strix Halo GPU (1002:1586) and NPU (1022:17f0) names are those of the pci.ids
database (version 2026.11.25), the Ryzen AI Max+ 395 CPU name its CPUID brand string; NVIDIA GB10 is 10de:2e12 in
pci.ids ("GB20B [GB10]"). GUESSES (no published sample yet): the bus numbers, the GB10's PCI class and DMI product
names, and every Gorgon Halo (Ryzen AI Max+ PRO 495) string except its gfx1151 target."""
from __future__ import annotations

import os

import pytest

from coretools import ROOT  # puts src/ on the path
from quorate import hardware as hw
from quorate.runner import FakeRunner

GIB_KB = 1024 * 1024
SRC = ROOT / "src"


def make(root, files: dict, links: dict | None = None):
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    for rel, target in (links or {}).items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, path)
    return root


def cpuinfo(model: str, vendor: str = "AuthenticAMD", cores: int = 4) -> str:
    return "".join(f"processor\t: {i}\nvendor_id\t: {vendor}\nmodel name\t: {model}\n\n" for i in range(cores))


def arm_cpuinfo(cores: int = 20) -> str:
    parts = ["0xd85"] * 10 + ["0xd87"] * 10            # Cortex-X925 + Cortex-A725
    return "".join(f"processor\t: {i}\nCPU implementer\t: 0x41\nCPU part\t: {parts[i % 20]}\n\n" for i in range(cores))


def meminfo(gib: float) -> str:
    return f"MemTotal:       {int(gib * GIB_KB)} kB\nMemFree:        1000 kB\n"


def kfd(nodes: list[tuple[int, int]]) -> dict:
    """KFD topology: node 0 the CPU, then (gfx_target_version, location_id) GPUs."""
    files = {"sys/class/kfd/kfd/topology/nodes/0/properties": "cpu_cores_count 16\nsimd_count 0\n"}
    for i, (target, loc) in enumerate(nodes, 1):
        files[f"sys/class/kfd/kfd/topology/nodes/{i}/properties"] = \
            f"simd_count 80\ngfx_target_version {target}\nlocation_id {loc}\ndomain 0\n"
    return files


def drm(card: int, pci: str, driver: str, vram_gib: float, gtt_gib: float = 0) -> dict:
    base = f"sys/class/drm/card{card}/device"
    return {f"{base}/uevent": f"DRIVER={driver}\nPCI_SLOT_NAME={pci}\n",
            f"{base}/mem_info_vram_total": str(int(vram_gib * 1024 ** 3)),
            f"{base}/mem_info_gtt_total": str(int(gtt_gib * 1024 ** 3))}


def runner(lspci: str, smi: str = "") -> FakeRunner:
    fake = FakeRunner()
    fake.on("lspci", stdout=lspci)
    fake.on("nvidia-smi", stdout=smi)
    return fake


STRIX_LSPCI = """\
0000:00:00.0 Host bridge [0600]: Advanced Micro Devices, Inc. [AMD] Strix/Strix Halo Root Complex [1022:1507]
0000:c5:00.0 VGA compatible controller [0300]: Advanced Micro Devices, Inc. [AMD/ATI] Strix Halo [Radeon Graphics / \
Radeon 8050S Graphics / Radeon 8060S Graphics] [1002:1586] (rev c1)
0000:c5:00.1 Audio device [0403]: Advanced Micro Devices, Inc. [AMD/ATI] Rembrandt Radeon High Definition Audio \
Controller [1002:1640]
0000:c6:00.1 Signal processing controller [1180]: Advanced Micro Devices, Inc. [AMD] Strix/Krackan/Krackan2/Strix \
Halo Neural Processing Unit [1022:17f0] (rev 11)
"""


def test_strix_halo(tmp_path):
    root = make(tmp_path, {
        "proc/cpuinfo": cpuinfo("AMD RYZEN AI MAX+ 395 w/ Radeon 8060S", cores=32),
        "proc/meminfo": meminfo(125.0),
        "sys/class/dmi/id/sys_vendor": "Framework\n", "sys/class/dmi/id/product_name": "Desktop (AMD Ryzen AI Max 300 Series)\n",
        **kfd([(110501, (0xc5 << 8))]),
        **drm(1, "0000:c5:00.0", "amdgpu", 0.5, 62.5),
        "sys/class/accel/accel0/device/uevent": "DRIVER=amdxdna\nPCI_SLOT_NAME=0000:c6:00.1\n",
        "dev/kfd": "", "dev/dri/renderD128": "", "dev/accel/accel0": "",
    })
    out = hw.detect(root, runner(STRIX_LSPCI))
    assert out["profile"] == "amd-halo" and out["machine"] == "Ryzen AI Max+ 395" and out["codename"] == "Strix Halo"
    assert out["gfx"] == "gfx1151" and out["unified_memory"] and out["gpu_memory_gb"] == 63.0
    assert out["npu"] and out["npu_driver"] and out["npu_name"] == "XDNA 2"
    assert out["memory_gb"] == 125.0 and out["cpu_cores"] == 32 and out["arch"] == "x86_64"
    gpu = out["gpus"][0]
    assert gpu["id"] == "1002:1586" and gpu["driver"] == "amdgpu" and gpu["integrated"] and gpu["pci"] == "0000:c5:00.0"
    assert out["kfd"] and out["dri"] is True


def test_gorgon_halo_pro_495_guess(tmp_path):
    """GUESS: the CPU name and the GPU id (1002:1590) are made up; the CPU name and gfx1151 decide."""
    root = make(tmp_path, {"proc/cpuinfo": cpuinfo("AMD RYZEN AI MAX+ PRO 495 w/ Radeon 8065S", cores=32),
                           "proc/meminfo": meminfo(187.5), **kfd([(110501, (0xc5 << 8))])})
    lspci = "0000:c5:00.0 Display controller [0380]: Advanced Micro Devices, Inc. [AMD/ATI] Device [1002:1590]\n"
    out = hw.detect(root, runner(lspci))
    assert out["profile"] == "amd-halo" and out["machine"] == "Ryzen AI Max+ PRO 495"
    assert out["codename"] == "Gorgon Halo" and out["gfx"] == "gfx1151"
    assert not out["npu"] and not out["npu_driver"]       # its NPU needs Linux 7.4 (amdxdna "GRGH")


def test_halo_found_by_its_gpu_without_a_cpu_name(tmp_path):
    root = make(tmp_path, {"proc/cpuinfo": "processor : 0\nvendor_id : AuthenticAMD\n", "proc/meminfo": meminfo(64)})
    out = hw.detect(root, runner(STRIX_LSPCI))
    assert out["profile"] == "amd-halo" and out["npu"] and not out["npu_driver"]


GB10_LSPCI = """\
0000:00:00.0 PCI bridge [0604]: NVIDIA Corporation Device [10de:22ce]
0000:01:00.0 Ethernet controller [0200]: Mellanox Technologies MT2910 Family [ConnectX-7] [15b3:1021]
000f:01:00.0 3D controller [0302]: NVIDIA Corporation GB20B [GB10] [10de:2e12] (rev a1)
"""


def test_dgx_spark(tmp_path):
    root = make(tmp_path, {
        "proc/cpuinfo": arm_cpuinfo(), "proc/meminfo": meminfo(119.7),
        "sys/class/dmi/id/sys_vendor": "NVIDIA\n", "sys/class/dmi/id/product_name": "NVIDIA DGX Spark\n",   # GUESS
        "proc/driver/nvidia/version": "NVRM version: NVIDIA UNIX Open Kernel Module for aarch64  580.95.05\n",
        "proc/driver/nvidia/gpus/000f:01:00.0/information": "Model: \t\t NVIDIA GB10\nIRQ:   \t\t 100\n",
    })
    out = hw.detect(root, runner(GB10_LSPCI, smi="00000000F:01:00.0, [N/A]\n"))
    assert out["profile"] == "nvidia-gb10" and out["arch"] == "aarch64" and out["codename"] == "GB10"
    assert out["machine"] == "NVIDIA DGX Spark" and out["unified_memory"]
    assert out["gpu_memory_gb"] == out["memory_gb"] == 119.7
    assert out["nvidia_driver"] and out["gpus"][0]["name"] == "NVIDIA GB10" and out["gpus"][0]["pci"] == "000f:01:00.0"
    assert out["cpu_model"] == "Arm (20 cores)"


def test_oem_gb10_without_its_driver(tmp_path):
    root = make(tmp_path, {"proc/cpuinfo": arm_cpuinfo(), "proc/meminfo": meminfo(119.7),
                           "sys/class/dmi/id/product_name": "ASUS Ascent GX10\n"})                    # GUESS
    out = hw.detect(root, runner(GB10_LSPCI))
    assert out["profile"] == "nvidia-gb10" and out["machine"] == "ASUS Ascent GX10" and not out["nvidia_driver"]


def test_an_nvidia_card_in_an_intel_desktop(tmp_path):
    lspci = """\
0000:00:02.0 VGA compatible controller [0300]: Intel Corporation AlderLake-S GT1 [8086:4680] (rev 0c)
0000:01:00.0 VGA compatible controller [0300]: NVIDIA Corporation GA106 [GeForce RTX 3060 Lite Hash Rate] [10de:2504] (rev a1)
"""
    root = make(tmp_path, {"proc/cpuinfo": cpuinfo("12th Gen Intel(R) Core(TM) i7-12700K", "GenuineIntel", 20),
                           "proc/meminfo": meminfo(62.6), "proc/driver/nvidia/version": "NVRM 580\n",
                           "sys/class/dmi/id/sys_vendor": "Micro-Star International Co., Ltd.\n",
                           "sys/class/dmi/id/product_name": "MS-7D25\n"})
    out = hw.detect(root, runner(lspci, smi="00000000:01:00.0, 12288\n"))
    assert out["profile"] == "nvidia" and out["gpu_memory_gb"] == 12.0 and not out["unified_memory"]
    assert out["machine"] == "Micro-Star International Co., Ltd. MS-7D25"
    assert [g["integrated"] for g in out["gpus"]] == [True, False]


def test_a_discrete_radeon_next_to_the_apu_graphics(tmp_path):
    lspci = """\
0000:03:00.0 VGA compatible controller [0300]: Advanced Micro Devices, Inc. [AMD/ATI] Navi 48 [Radeon RX 9070/9070 XT/9070 GRE] [1002:7550] (rev c0)
0000:7c:00.0 VGA compatible controller [0300]: Advanced Micro Devices, Inc. [AMD/ATI] Raphael [1002:164e] (rev c1)
"""
    root = make(tmp_path, {"proc/cpuinfo": cpuinfo("AMD Ryzen 9 7950X 16-Core Processor", cores=32),
                           "proc/meminfo": meminfo(62.0), **kfd([(120001, 0x03 << 8), (100306, 0x7c << 8)]),
                           **drm(0, "0000:03:00.0", "amdgpu", 16), **drm(1, "0000:7c:00.0", "amdgpu", 0.5)})
    out = hw.detect(root, runner(lspci))
    assert out["profile"] == "amd" and out["gfx"] == "gfx1201" and out["gpu_memory_gb"] == 16.0
    assert [g["integrated"] for g in out["gpus"]] == [False, True]
    assert [g["gfx"] for g in out["gpus"]] == ["gfx1201", "gfx1036"]


def test_an_amd_laptop_chip_is_cpu_only(tmp_path):
    lspci = "0000:c4:00.0 VGA compatible controller [0300]: Advanced Micro Devices, Inc. [AMD/ATI] Phoenix1 [1002:15bf] (rev c4)\n"
    root = make(tmp_path, {"proc/cpuinfo": cpuinfo("AMD Ryzen 7 8845HS w/ Radeon 780M Graphics", cores=16),
                           "proc/meminfo": meminfo(30.6), **kfd([(110003, 0xc4 << 8)])})
    out = hw.detect(root, runner(lspci))
    assert out["profile"] == "cpu" and out["gfx"] == "gfx1103" and out["gpus"][0]["integrated"]


def test_a_mini_pc_with_intel_graphics(tmp_path):
    lspci = "0000:00:02.0 VGA compatible controller [0300]: Intel Corporation Alder Lake-N [UHD Graphics] [8086:46d1]\n"
    root = make(tmp_path, {"proc/cpuinfo": cpuinfo("Intel(R) N100", "GenuineIntel"), "proc/meminfo": meminfo(15.4),
                           "dev/dri/renderD128": ""})
    out = hw.detect(root, runner(lspci))
    assert out["profile"] == "cpu" and out["dri"] and out["gpu_memory_gb"] is None and not out["npu"]
    assert out["machine"] == "Intel(R) N100"


def test_nothing_readable_is_still_an_answer(tmp_path):
    out = hw.detect(tmp_path, runner(""))
    assert out["profile"] == "cpu" and out["gpus"] == [] and out["memory_gb"] == 0.0


@pytest.mark.parametrize("version,name", [(110501, "gfx1151"), (90010, "gfx90a"), (120001, "gfx1201"),
                                          (100306, "gfx1036"), (110003, "gfx1103"), (0, None)])
def test_gfx_names(version, name):
    assert hw.gfx_name(version) == name


def test_lspci_lines_without_domain_and_with_prog_if():
    out = hw.parse_lspci("c1:00.0 VGA compatible controller [0300]: Advanced Micro Devices, Inc. [AMD/ATI] Phoenix1 "
                         "[1002:15bf] (rev cb) (prog-if 00 [VGA controller])\nnot a line\n")
    assert out == [{"pci": "0000:c1:00.0", "class": "VGA compatible controller", "class_code": "0300",
                    "id": "1002:15bf", "vendor": "amd", "name": "Phoenix1"}]


def test_the_platform_reads_edition_and_base(tmp_path):
    from quorate import platform
    make(tmp_path, {"etc/os-release": 'NAME="Quorate"\nID=quorate\nID_LIKE="rhel centos fedora"\nVARIANT_ID=dod-server\n'})
    p = platform.detect(tmp_path, machine="arm64")
    assert (p.edition, p.base, p.arch, p.is_dod, p.is_desktop) == ("dod-server", "el", "aarch64", True, False)
    make(tmp_path, {"etc/quorate/edition": "consumer-desktop\n"})
    assert platform.detect(tmp_path).edition == "consumer-desktop"      # the edition file wins
    make(tmp_path / "f", {"etc/os-release": "ID=quorate\nID_LIKE=fedora\n"})
    assert platform.detect(tmp_path / "f").edition == "consumer-server" and platform.detect(tmp_path / "f").base == "fedora"
    make(tmp_path / "u", {"etc/os-release": "ID=ubuntu\nVERSION_ID=24.04\n"})
    assert platform.detect(tmp_path / "u").base == "ubuntu-layer"
