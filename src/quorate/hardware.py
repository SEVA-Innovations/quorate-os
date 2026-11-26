"""The hardware profile (blueprint 3.6): what this machine is, for the AI stack (S3), CIPHER and the media apps.

Reads /proc, /sys and `lspci -Dnn` only: no network, no root. Every input lives under `root`, and the lspci text can
be passed in, so the tests feed it sample files.

  profile   amd-halo     AMD Ryzen AI Max (Strix Halo 3xx, Gorgon Halo 4xx): RDNA 3.5 gfx1151 family, unified memory
            nvidia-gb10  aarch64 + NVIDIA GB10 (DGX Spark and the OEM GB10 boxes): unified memory
            nvidia       an NVIDIA GPU
            amd          a discrete AMD GPU
            cpu          anything else (integrated graphics are not used for AI)
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

GPU_CLASSES = {"0300", "0302", "0380"}          # VGA compatible, 3D controller, Display controller
VENDORS = {"1002": "amd", "1022": "amd", "10de": "nvidia", "8086": "intel"}
# Known devices. 1002:1586 and 1022:17f0 are from the pci.ids database (version 2026.11.25); 10de:2e12 is listed
# there as "GB20B [GB10]". Gorgon Halo (Ryzen AI Max 4xx) has no published IDs yet: it is found by its CPU name and
# by the gfx1151 target, which AMD says it shares with Strix Halo.
HALO_GPU_IDS = {"1002:1586"}
GB10_GPU_IDS = {"10de:2e12"}
NPU_IDS = {"1022:17f0": "XDNA 2", "1022:1502": "XDNA"}
APU_NAMES = re.compile(r"Phoenix|Hawk Point|Rembrandt|Renoir|Cezanne|Lucienne|Barcelo|Raphael|Granite Ridge|Mendocino|"
                       r"Picasso|Raven|Strix|Krackan|Van Gogh|Cyan Skillfish|Radeon \d{3,4}M", re.I)
HALO_CPU = re.compile(r"ryzen\s+ai\s+max\s*(\+)?\s*(pro\s+)?(\d{3})", re.I)
LSPCI_LINE = re.compile(r"^(?P<addr>(?:[0-9a-f]{4}:)?[0-9a-f]{2}:[0-9a-f]{2}\.[0-7])\s+(?P<cls>.+?)\s"
                        r"\[(?P<code>[0-9a-f]{4})\]:\s(?P<rest>.*)$", re.I)
VENDOR_PREFIXES = ("Advanced Micro Devices, Inc. [AMD/ATI] ", "Advanced Micro Devices, Inc. [AMD] ",
                   "NVIDIA Corporation ", "Intel Corporation ")


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace").strip()
    except OSError:
        return ""


def _gb(value: float | int | None) -> float | None:
    return round(value / 1024 ** 3, 1) if value else None


# --------------------------------------------------------------------------------------------------------- parsers
def parse_cpuinfo(text: str) -> dict:
    """CPU model, vendor and core count from /proc/cpuinfo (x86 has "model name"; Arm has "CPU part" lines)."""
    model, vendor, parts, cores = "", "", set(), 0
    for line in text.splitlines():
        key, _, value = line.partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "processor":
            cores += 1
        elif key == "model name" and not model:
            model = value
        elif key == "vendor_id" and not vendor:
            vendor = {"authenticamd": "amd", "genuineintel": "intel", "hygongenuine": "hygon"}.get(value.lower(), value)
        elif key == "cpu implementer":
            vendor = vendor or {"0x41": "arm", "0x4e": "nvidia", "0x61": "apple"}.get(value.lower(), "arm")
        elif key == "cpu part":
            parts.add(value.lower())
    return {"model": re.sub(r"\s+", " ", model), "vendor": vendor, "cores": cores, "arm_parts": sorted(parts)}


def parse_meminfo(text: str) -> int:
    """MemTotal in bytes."""
    m = re.search(r"^MemTotal:\s+(\d+)\s*kB", text, re.M)
    return int(m.group(1)) * 1024 if m else 0


def parse_lspci(text: str) -> list[dict]:
    """`lspci -Dnn` lines into {"pci", "class", "class_code", "id", "vendor", "name"}."""
    out = []
    for line in text.splitlines():
        m = LSPCI_LINE.match(line.strip())
        if not m:
            continue
        rest = re.sub(r"\s+\((rev|prog-if) [^)]*\)", "", m.group("rest")).strip()
        ids = re.search(r"\[([0-9a-f]{4}):([0-9a-f]{4})\]\s*$", rest, re.I)
        if not ids:
            continue
        name = rest[:ids.start()].strip()
        for prefix in VENDOR_PREFIXES:
            if name.startswith(prefix):
                name = name[len(prefix):]
                break
        addr = m.group("addr").lower()
        if addr.count(":") == 1:
            addr = "0000:" + addr
        vendor_id = ids.group(1).lower()
        out.append({"pci": addr, "class": m.group("cls"), "class_code": m.group("code").lower(),
                    "id": f"{vendor_id}:{ids.group(2).lower()}", "vendor": VENDORS.get(vendor_id, "other"),
                    "name": name})
    return out


def gfx_name(target_version: int) -> str | None:
    """KFD's gfx_target_version (major*10000 + minor*100 + stepping) as a gfx name: 110501 -> gfx1151."""
    if not target_version:
        return None
    major, minor, step = target_version // 10000, (target_version // 100) % 100, target_version % 100
    return f"gfx{major}{minor:x}{step:x}"


def kfd_nodes(root: Path) -> list[dict]:
    """GPU nodes of the ROCm kernel driver (CPU nodes have no gfx target)."""
    out = []
    for props in sorted((root / "sys/class/kfd/kfd/topology/nodes").glob("*/properties")):
        values = {}
        for line in _read(props).splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1].lstrip("-").isdigit():
                values[parts[0]] = int(parts[1])
        gfx = gfx_name(values.get("gfx_target_version", 0))
        if gfx:
            loc = values.get("location_id", 0)
            pci = f"{values.get('domain', 0):04x}:{loc >> 8:02x}:{(loc >> 3) & 0x1f:02x}.{loc & 7:x}"
            out.append({"gfx": gfx, "pci": pci, "simd_count": values.get("simd_count", 0)})
    return out


def drm_devices(root: Path) -> dict[str, dict]:
    """{pci address: {"driver", "vram", "gtt"}} from /sys/class/drm/card*/device."""
    out: dict[str, dict] = {}
    for card in sorted((root / "sys/class/drm").glob("card[0-9]*")):
        if "-" in card.name:          # card0-HDMI-A-1 and the like are connectors
            continue
        dev = card / "device"
        uevent = dict(line.split("=", 1) for line in _read(dev / "uevent").splitlines() if "=" in line)
        pci = uevent.get("PCI_SLOT_NAME", "").lower()
        if not pci:
            continue

        def num(name: str) -> int:
            raw = _read(dev / name)
            return int(raw) if raw.isdigit() else 0

        out[pci] = {"driver": uevent.get("DRIVER", ""), "vram": num("mem_info_vram_total"),
                    "gtt": num("mem_info_gtt_total")}
    return out


def pci_driver(root: Path, pci: str) -> str:
    link = root / "sys/bus/pci/devices" / pci / "driver"
    try:
        return os.path.basename(os.readlink(link))
    except OSError:
        return ""


def accel_drivers(root: Path) -> list[str]:
    """Drivers of /sys/class/accel devices (amdxdna is the AMD NPU's)."""
    out = []
    for dev in sorted((root / "sys/class/accel").glob("accel*")):
        uevent = dict(line.split("=", 1) for line in _read(dev / "device/uevent").splitlines() if "=" in line)
        driver = uevent.get("DRIVER") or pci_driver(root, uevent.get("PCI_SLOT_NAME", "").lower())
        if driver:
            out.append(driver)
    return out


def nvidia_gpus(root: Path) -> dict[str, str]:
    """{pci address: model} from the loaded NVIDIA driver (/proc/driver/nvidia/gpus/*/information)."""
    out = {}
    for info in sorted((root / "proc/driver/nvidia/gpus").glob("*/information")):
        m = re.search(r"^Model:\s*(.+)$", _read(info), re.M)
        if m:
            out[info.parent.name.lower()] = m.group(1).strip()
    return out


def _lspci(runner: Any) -> str:
    cmd = ["lspci", "-Dnn"]
    try:
        if runner is not None:
            return runner.run(cmd, timeout=20).stdout or ""
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _nvidia_smi(runner: Any) -> dict[str, int]:
    """{pci address: memory MiB} when nvidia-smi answers (unified-memory GPUs say [N/A])."""
    cmd = ["nvidia-smi", "--query-gpu=pci.bus_id,memory.total", "--format=csv,noheader,nounits"]
    try:
        if runner is not None:
            if not runner.which("nvidia-smi"):
                return {}
            text = runner.run(cmd, timeout=20).stdout or ""
        else:
            text = subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout or ""
    except (OSError, subprocess.SubprocessError):
        return {}
    out = {}
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 2 and parts[1].isdigit():
            bus = parts[0].lower()
            if bus.count(":") == 2 and len(bus.split(":")[0]) == 8:     # 00000000:01:00.0
                bus = bus[4:]
            out[bus] = int(parts[1])
    return out


# --------------------------------------------------------------------------------------------------------- detect
def detect(root: str | Path = "/", runner: Any = None, lspci_text: str | None = None) -> dict:
    """The profile (see the module docstring) and the facts behind it. JSON-safe. `runner` (a quorate.runner
    Runner or FakeRunner) answers `lspci -Dnn` and `nvidia-smi`; lspci_text replaces lspci's output."""
    root = Path(root)
    cpu = parse_cpuinfo(_read(root / "proc/cpuinfo"))
    mem = parse_meminfo(_read(root / "proc/meminfo"))
    dmi = {k: _read(root / "sys/class/dmi/id" / k) for k in ("sys_vendor", "product_name", "board_name")}
    dt_model = _read(root / "proc/device-tree/model").strip("\x00")
    devices = parse_lspci(_lspci(runner) if lspci_text is None else lspci_text)
    drm = drm_devices(root)
    kfd = kfd_nodes(root)
    nv_loaded = (root / "proc/driver/nvidia/version").exists()
    nv_models = nvidia_gpus(root)
    nv_mem = _nvidia_smi(runner) if nv_loaded else {}
    arch = _arch(cpu)

    halo_cpu = HALO_CPU.search(cpu["model"])
    gpus = []
    for dev in devices:
        if dev["class_code"] not in GPU_CLASSES:
            continue
        pci = dev["pci"]
        info = drm.get(pci, {})
        gfx = next((n["gfx"] for n in kfd if n["pci"] == pci), None)
        if gfx is None and dev["vendor"] == "amd" and len([d for d in devices if d["class_code"] in GPU_CLASSES
                                                           and d["vendor"] == "amd"]) == 1 and kfd:
            gfx = kfd[0]["gfx"]           # one AMD GPU and KFD knows one: the same (location ids can be 0 on APUs)
        name = nv_models.get(pci) or dev["name"]
        integrated = dev["vendor"] == "intel" and "arc" not in name.lower()
        if dev["vendor"] == "amd":
            integrated = bool(APU_NAMES.search(name) or "radeon" in cpu["model"].lower()
                              or dev["id"] in HALO_GPU_IDS or gfx in ("gfx1150", "gfx1151", "gfx1152", "gfx1153"))
        vram = info.get("vram") or (nv_mem.get(pci, 0) * 1024 ** 2)
        gpus.append({"pci": pci, "id": dev["id"], "vendor": dev["vendor"], "name": name,
                     "driver": info.get("driver") or pci_driver(root, pci), "gfx": gfx,
                     "vram_gb": _gb(vram), "gtt_gb": _gb(info.get("gtt")), "integrated": integrated})

    npu_dev = next((d for d in devices if d["id"] in NPU_IDS or "neural processing" in d["name"].lower()), None)
    npu_drivers = accel_drivers(root)
    names = " ".join([g["name"] for g in gpus] + list(nv_models.values()) + [dmi["product_name"], dt_model])
    is_gb10 = arch == "aarch64" and (any(g["id"] in GB10_GPU_IDS for g in gpus) or "GB10" in names
                                     or re.search(r"DGX Spark|GX10", names, re.I) is not None)
    is_halo = bool(halo_cpu) or any(g["id"] in HALO_GPU_IDS or g["gfx"] == "gfx1151" for g in gpus)

    memory_gb = _gb(mem) or 0.0
    gpu_memory_gb = None
    codename = None
    best: list[dict] = []
    if is_gb10:
        profile, unified, codename = "nvidia-gb10", True, "GB10"
        machine = dmi["product_name"] or dt_model or "NVIDIA GB10"
        if "gb10" not in machine.lower() and not re.search(r"spark|gx10", machine, re.I):
            machine = f"{machine} (NVIDIA GB10)"
        gpu_memory_gb = memory_gb
    elif is_halo:
        profile, unified = "amd-halo", True
        machine, codename = _halo_name(halo_cpu)
        amd = next((g for g in gpus if g["vendor"] == "amd"), None)
        best = [amd] if amd else []
        if amd and (amd["vram_gb"] or amd["gtt_gb"]):
            gpu_memory_gb = round((amd["vram_gb"] or 0) + (amd["gtt_gb"] or 0), 1)
    else:
        unified = False
        nvidia = [g for g in gpus if g["vendor"] == "nvidia"]
        amd = [g for g in gpus if g["vendor"] == "amd" and not g["integrated"]]
        if nvidia:
            profile, best = "nvidia", nvidia
        elif amd:
            profile, best = "amd", amd
        else:
            profile, best = "cpu", []
        if best and any(g["vram_gb"] for g in best):
            gpu_memory_gb = round(sum(g["vram_gb"] or 0 for g in best), 1)
        machine = " ".join(x for x in (dmi["sys_vendor"], dmi["product_name"]) if x and "filled by o.e.m" not in
                           x.lower()) or cpu["model"] or dt_model or "Unknown machine"

    first_gfx = next((g["gfx"] for g in best + gpus if g["gfx"]), None)
    return {
        "profile": profile,
        "machine": machine,
        "codename": codename,
        "arch": arch,
        "cpu_model": cpu["model"] or (f"Arm ({cpu['cores']} cores)" if arch == "aarch64" else ""),
        "cpu_vendor": cpu["vendor"],
        "cpu_cores": cpu["cores"],
        "memory_gb": memory_gb,
        "unified_memory": unified,
        "gpu_memory_gb": gpu_memory_gb,
        "gpus": gpus,
        "gfx": first_gfx,
        "npu": npu_dev is not None or "amdxdna" in npu_drivers,
        "npu_name": (NPU_IDS.get(npu_dev["id"], npu_dev["name"]) if npu_dev else ("XDNA" if npu_drivers else "")),
        "npu_driver": "amdxdna" in npu_drivers,
        "nvidia_driver": nv_loaded,
        "kfd": bool(kfd) or (root / "dev/kfd").exists(),
        "dri": (root / "dev/dri").is_dir(),
    }


def _arch(cpu: dict) -> str:
    import platform as _p
    if cpu["arm_parts"] and not cpu["model"]:
        return "aarch64"
    if cpu["vendor"] in ("amd", "intel", "hygon"):
        return "x86_64"
    from quorate.platform import normalize_arch
    return normalize_arch(_p.machine())


def _halo_name(match: Any) -> tuple[str, str]:
    """("Ryzen AI Max+ 395", "Strix Halo") from the CPU name; 4xx parts are Gorgon Halo."""
    if not match:
        return "Ryzen AI Max", "Strix Halo"
    plus = "+" if match.group(1) else ""
    pro = " PRO" if match.group(2) else ""
    number = match.group(3)
    return f"Ryzen AI Max{plus}{pro} {number}", ("Gorgon Halo" if number.startswith("4") else "Strix Halo")
