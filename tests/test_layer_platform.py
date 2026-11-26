"""The layer's platform detection: DGX OS 7 from /etc/os-release + /etc/dgx-release + DMI, the OEM GB10 boxes,
plain Ubuntu, and what the engine makes of it (base ubuntu-layer, ufw). GUESSES are marked in layertools.py."""
from __future__ import annotations

import pytest

import layertools as lt
from quorate import dgx, platform
from quorate.context import Context, Firewall
from quorate.ufw import UfwFirewall


def test_dgx_spark(tmp_path):
    lt.dgx_root(tmp_path)
    out = dgx.detect(tmp_path)
    assert out["dgx_os"] and out["dgx_os_version"] == "7.4.0" and out["dgx_name"] == "DGX Spark"
    assert out["ubuntu"] == "24.04" and out["codename"] == "noble" and out["supported"]
    assert out["gb10"] and out["machine"] == "NVIDIA DGX Spark"
    assert out["kernel"] == "7.0.0-1026-nvidia" and out["kernel_flavour"] == "nvidia"


@pytest.mark.parametrize("vendor,product,name", [
    ("ASUSTeK COMPUTER INC.", "ASUS Ascent GX10", "ASUS Ascent GX10"),            # GUESS (DMI strings)
    ("Dell Inc.", "Dell Pro Max with GB10 FCM1253", "Dell Pro Max with GB10"),     # GUESS
    ("LENOVO", "ThinkStation PGX", "Lenovo ThinkStation PGX"),                   # GUESS
    ("Micro-Star International Co., Ltd.", "EdgeXpert MS-C931", "MSI EdgeXpert"),  # GUESS
    ("Some OEM", "NVIDIA GB10 reference", "NVIDIA GB10"),
])
def test_oem_gb10_boxes(tmp_path, vendor, product, name):
    lt.dgx_root(tmp_path, vendor=vendor, product=product)
    out = dgx.detect(tmp_path)
    assert out["gb10"] and out["machine"] == name


def test_plain_ubuntu_pc_is_not_dgx(tmp_path):
    lt.dgx_root(tmp_path, dgx=False, vendor="Framework", product="Laptop 13", kernel="6.8.0-48-generic")
    out = dgx.detect(tmp_path)
    assert not out["dgx_os"] and not out["gb10"] and out["supported"] and out["kernel_flavour"] is None
    assert out["machine"] == "Framework Laptop 13"


def test_the_dgx_name_alone_is_enough_when_dmi_says_little(tmp_path):
    lt.dgx_root(tmp_path, vendor="", product="")
    assert dgx.detect(tmp_path)["machine"] == "NVIDIA DGX Spark"


def test_dgx_os_6_on_ubuntu_22_04_is_not_supported(tmp_path):
    lt.dgx_root(tmp_path, os_release=lt.UBUNTU_2404.replace("24.04", "22.04").replace("noble", "jammy"))
    out = dgx.detect(tmp_path)
    assert out["dgx_os"] and not out["supported"] and out["codename"] == "jammy"


def test_64k_kernel_flavour():
    assert dgx.kernel_flavour("6.17.0-1032-nvidia-64k") == "nvidia-64k"
    assert dgx.kernel_flavour("6.12.0-249.gb10.0.el10.aarch64") is None


def test_engine_platform_on_the_layer(tmp_path):
    lt.dgx_root(tmp_path)
    lt.write(tmp_path, "etc/quorate/edition", "dod-server\n")
    plat = platform.detect(tmp_path, machine="aarch64")
    assert plat.base == "ubuntu-layer" and plat.edition == "dod-server" and plat.arch == "aarch64" and plat.is_dod
    assert plat.os_name == "Ubuntu 24.04.3 LTS"


def test_gb10_hardware_profile_on_the_layer(tmp_path):
    from quorate import hardware
    lt.dgx_root(tmp_path)
    lt.write(tmp_path, "proc/cpuinfo", "processor\t: 0\nCPU implementer\t: 0x41\nCPU part\t: 0xd85\n")
    lt.write(tmp_path, "proc/meminfo", "MemTotal:       125829120 kB\n")
    machine = lt.Machine(tmp_path)
    out = hardware.detect(tmp_path, machine.runner)
    assert out["profile"] == "nvidia-gb10" and out["machine"] == "NVIDIA DGX Spark" and out["unified_memory"]


def test_firewall_is_ufw_only_on_the_layer(tmp_path):
    layer_ctx = Context.dry(tmp_path / "a", base="ubuntu-layer", arch="aarch64")
    assert isinstance(layer_ctx.firewall, UfwFirewall)
    for base in ("fedora", "el"):
        ctx = Context.dry(tmp_path / base, base=base)
        assert isinstance(ctx.firewall, Firewall) and not isinstance(ctx.firewall, UfwFirewall)
