"""Is this NVIDIA's DGX OS, and on which GB10 machine? (S6, for the Quorate layer on DGX OS.) Reads files only.

DGX OS 7 is Ubuntu 24.04 ("noble") with NVIDIA's own kernel (linux-nvidia), driver, container toolkit and the
DGX tools. It keeps Ubuntu's /etc/os-release (ID=ubuntu) and says what it is in /etc/dgx-release (KEY="value"
lines: DGX_NAME, DGX_PRETTY_NAME, DGX_SWBUILD_VERSION, ...). The machine says what it is in DMI
(/sys/class/dmi/id: sys_vendor, product_name, board_name).

  detect(root) -> {"ubuntu": "24.04", "codename": "noble", "dgx_os": True, "dgx_os_version": "7.4.0",
                   "dgx_name": "DGX Spark", "vendor": "NVIDIA", "product": "NVIDIA DGX Spark", "gb10": True,
                   "machine": "NVIDIA DGX Spark", "kernel_flavour": "nvidia" | None, "supported": True}

GUESSES (no sample from a real DGX Spark was available; tests mark them): the exact DGX_* keys and values of
/etc/dgx-release on a DGX Spark, and the DMI names of the OEM GB10 boxes.
"""

from __future__ import annotations

import re
from pathlib import Path

from quorate.platform import read_os_release

# DMI product names of GB10 machines (vendor, pattern, friendly name). From the vendors' product names; the exact
# DMI strings are guesses until a sample is read on each box.
GB10_MACHINES = (
    ("nvidia", re.compile(r"DGX\s*Spark", re.I), "NVIDIA DGX Spark"),
    ("asus", re.compile(r"Ascent\s*GX10|\bGX10\b", re.I), "ASUS Ascent GX10"),
    ("dell", re.compile(r"Pro\s*Max.*GB10", re.I), "Dell Pro Max with GB10"),
    ("lenovo", re.compile(r"ThinkStation\s*PGX|\bPGX\b", re.I), "Lenovo ThinkStation PGX"),
    ("hp", re.compile(r"ZGX\s*Nano", re.I), "HP ZGX Nano G1n AI Station"),
    ("msi", re.compile(r"EdgeXpert|MS-C931", re.I), "MSI EdgeXpert"),
    ("acer", re.compile(r"Veriton\s*GN100|GN100", re.I), "Acer Veriton GN100"),
    ("gigabyte", re.compile(r"AI\s*TOP\s*ATOM", re.I), "Gigabyte AI TOP ATOM"),
    ("generic", re.compile(r"\bGB10\b", re.I), "NVIDIA GB10"),
)
SUPPORTED_UBUNTU = ("24.04",)


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace").strip()
    except OSError:
        return ""


def read_dgx_release(text: str) -> dict[str, str]:
    """/etc/dgx-release: the same KEY="value" form as os-release."""
    return read_os_release(text or "")


def gb10_machine(vendor: str, product: str, board: str = "") -> str | None:
    """The friendly name of a GB10 machine from its DMI names, or None."""
    names = " ".join(x for x in (vendor, product, board) if x)
    for _key, pattern, friendly in GB10_MACHINES:
        if pattern.search(names):
            return friendly
    return None


def kernel_flavour(release: str) -> str | None:
    """'nvidia' for NVIDIA's DGX kernels (6.17.0-1032-nvidia, 7.0.0-1026-nvidia, ...-nvidia-64k), else None."""
    m = re.search(r"-(nvidia(?:-64k)?)$", (release or "").strip())
    return m.group(1) if m else None


def detect(root: str | Path = "/", kernel_release: str | None = None) -> dict:
    root = Path(root)
    osr = read_os_release(_read(root / "etc/os-release") or _read(root / "usr/lib/os-release"))
    dgx = read_dgx_release(_read(root / "etc/dgx-release"))
    dmi = {k: _read(root / "sys/class/dmi/id" / k) for k in ("sys_vendor", "product_name", "board_name")}
    if kernel_release is None:
        kernel_release = _read(root / "proc/sys/kernel/osrelease")
    ubuntu = osr.get("VERSION_ID", "") if osr.get("ID", "").lower() == "ubuntu" else ""
    is_dgx = bool(dgx) and any(k.startswith("DGX_") for k in dgx)
    version = dgx.get("DGX_SWBUILD_VERSION") or dgx.get("DGX_OTA_VERSION") or ""
    if not version:
        m = re.search(r"\b(\d+\.\d+(?:\.\d+)?)\b", dgx.get("DGX_PRETTY_NAME", ""))
        version = m.group(1) if m else ""
    friendly = gb10_machine(dmi["sys_vendor"], dmi["product_name"], dmi["board_name"])
    platform_text = " ".join(dgx.get(k, "") for k in ("DGX_NAME", "DGX_PRETTY_NAME", "DGX_PLATFORM"))
    if friendly is None and re.search(r"Spark|GB10", platform_text, re.I):
        friendly = "NVIDIA DGX Spark" if re.search(r"Spark", platform_text, re.I) else "NVIDIA GB10"
    return {
        "ubuntu": ubuntu,
        "codename": osr.get("VERSION_CODENAME", "") or osr.get("UBUNTU_CODENAME", ""),
        "os": osr.get("PRETTY_NAME", "") or osr.get("NAME", ""),
        "dgx_os": is_dgx,
        "dgx_os_version": version,
        "dgx_name": dgx.get("DGX_NAME", "") or dgx.get("DGX_PRETTY_NAME", ""),
        "vendor": dmi["sys_vendor"],
        "product": dmi["product_name"],
        "gb10": friendly is not None,
        "machine": friendly or " ".join(x for x in (dmi["sys_vendor"], dmi["product_name"]) if x) or "this machine",
        "kernel": kernel_release or "",
        "kernel_flavour": kernel_flavour(kernel_release or ""),
        "supported": ubuntu in SUPPORTED_UBUNTU,
    }
