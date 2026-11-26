"""AI drivers (blueprint 1.3): find the GPU and NPU, say what this machine needs for AI, install it from the
internet or from an offline driver pack, and tune the unified memory of the AMD Halo boxes. Owner: S7.

The steps, each usable on its own (docs/decisions/ai-drivers.md has the support matrix and the sources):

  scan(ctx)                 facts: quorate.hardware plus kernel, Secure Boot, FIPS, amdgpu/KFD, ROCm, Vulkan ICDs,
                            render/video groups, the NPU's driver, firmware and XRT, NVIDIA driver and container
                            toolkit, the GTT/TTM memory limits, and the driver packs found on this machine or a USB
                            drive. Reads files and runs read-only commands; no network, nothing changes.
  make_plan(ctx, facts, c)  per component: needed?, ready?, where it comes from on this base (Fedora 45, EL 10,
                            DGX OS), how well it is supported (official / distribution / community / none).
  install(ctx, source, ...) the missing components, online (vendor repositories) or offline (a driver pack), with
                            each step said as it goes (quorate-setup apply --only ai-drivers streams it).

Actions (quorate-setup action ai-drivers <name> < payload): scan, plan, install {source, components},
status, import_pack {path}, verify_pack {path}, mok_enroll, memory_rollback. The Control Center streams an
install with `apply --only ai-drivers` and {"install": "online"|"offline"|"auto"} (never saved).

Provider ctx.provider("ai-drivers") (S3's page and runtimes, the wizard, the gpu module): status(ctx), scan(ctx),
plan(ctx), install(ctx, source, components) -> bool, import_pack(ctx, path) -> dict, packs(ctx) -> list.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import json
import re
import time
from pathlib import Path
from typing import Any

from quorate.module import Module, SetupError
from quorate.schema import field, info, option, warning

STATE = "/var/lib/quorate/ai-drivers/state.json"            # last install, pending restart / MOK (0644, no secrets)
INVENTORY = "/var/lib/quorate/ai-drivers/inventory.json"    # what was installed from where (S4's evidence)
PACKS_DIR = "/var/lib/quorate/driver-packs"                 # driver packs copied from the image or a USB drive
PACK_KEYS = "/etc/pki/quorate/pack-keys"                    # public keys (PEM) that may sign driver packs
TTM_CONF = "/etc/modprobe.d/quorate-ttm.conf"
NPU_LIMITS = "/etc/security/limits.d/90-quorate-npu.conf"
MANIFEST = "quorate-driver-pack.json"
PACK_SCHEMA = "quorate-driver-pack/1"
PAGES_PER_GB = 262144                                       # 4 KiB pages (AMD's amd-ttm: 100 GB = 26214400 pages)
USB_ROOTS = ("/run/media", "/media", "/mnt")

# ------------------------------------------------------------------------------------------------ the catalog
# What each component is made of, per base. Package names were checked against the distributions' package
# databases on 2026-11-26 (docs/decisions/ai-drivers.md, section 3). "repo" says where an online install takes them
# from; an offline install takes the same names from a driver pack.
CATALOG: dict[str, dict] = {
    "amdgpu": {
        "title": "Radeon graphics driver and firmware",
        "what": "The kernel driver (amdgpu) is part of the system; this adds the GPU's firmware files.",
        "packages": {"fedora": ["amd-gpu-firmware"], "el": ["amd-gpu-firmware"]},
        "repo": {"fedora": "fedora", "el": "baseos"},
        "licence": "Redistributable firmware (LICENSE.amdgpu)",
    },
    "vulkan": {
        "title": "Vulkan (Mesa RADV)",
        "what": "The graphics API llama.cpp and Lemonade use on any Radeon: the path that always works.",
        "packages": {"fedora": ["mesa-vulkan-drivers", "vulkan-loader", "vulkan-tools"],
                     "el": ["mesa-vulkan-drivers", "vulkan-loader", "vulkan-tools"]},
        "repo": {"fedora": "fedora", "el": "appstream"},
        "licence": "MIT",
    },
    "rocm": {
        "title": "ROCm compute (HIP)",
        "what": "AMD's compute stack: faster prompt processing than Vulkan for llama.cpp, needed by vLLM on Radeon.",
        "packages": {"fedora": ["rocm-hip", "rocm-runtime", "rocminfo", "rocm-smi", "rocblas", "hipblas", "hipblaslt"],
                     "el": ["rocm-hip", "rocm-runtime", "rocminfo", "rocm-smi", "rocblas", "hipblas", "hipblaslt"],
                     "el-amd": ["amdrocm10.2", "amdrocm10.2-gfx1151"]},
        "repo": {"fedora": "fedora", "el": "epel", "el-amd": "amd-rocm"},
        "licence": "MIT AND Apache-2.0 AND BSD-3-Clause (ROCm)",
    },
    "npu-firmware": {
        "title": "NPU firmware",
        "what": "The XDNA 2 NPU's firmware (amdnpu/), version 1.1.0.0 or newer for LLMs on the NPU.",
        "packages": {"fedora": ["amd-gpu-firmware"], "el": ["amd-gpu-firmware"]},
        "repo": {"fedora": "fedora", "el": "baseos"},
        "licence": "Redistributable firmware (LICENSE.amdnpu)",
    },
    "npu-driver": {
        "title": "NPU driver (amdxdna)",
        "what": "The kernel driver of the Ryzen AI NPU. In the kernel on Fedora; AMD's DKMS module on EL 10.3.",
        "packages": {"fedora": [], "el": ["dkms", "kernel-devel-matched", "xrt-plugin-amdxdna"]},
        "repo": {"fedora": "kernel", "el": "pack"},
        "licence": "GPL-2.0-only (amdxdna)",
    },
    "xrt": {
        "title": "NPU runtime (XRT)",
        "what": "AMD's runtime the NPU apps (FastFlowLM in Lemonade) talk to the NPU through.",
        "packages": {"fedora": ["xrt"], "el": ["xrt"]},
        "repo": {"fedora": "pack", "el": "pack"},
        "licence": "Apache-2.0",
    },
    "gpu-access": {
        "title": "GPU access for the AI services",
        "what": "Puts the administrator and the AI services in the render and video groups, and lets the NPU lock "
                "the memory it needs.",
        "packages": {}, "repo": {}, "licence": "",
    },
    "unified-memory": {
        "title": "Unified memory for the GPU",
        "what": "How much of the shared memory the GPU may use for AI models (the kernel's TTM page limit).",
        "packages": {}, "repo": {}, "licence": "",
    },
    "nvidia-driver": {
        "title": "NVIDIA driver",
        "what": "The NVIDIA kernel modules (open) and driver libraries, with CUDA support for the AI containers.",
        "packages": {"fedora": ["akmod-nvidia", "xorg-x11-drv-nvidia-cuda", "kernel-devel"],
                     "el": ["nvidia-open-kmod", "nvidia-driver", "nvidia-driver-cuda"],
                     "el-cuda": ["kernel-devel-matched", "dkms", "nvidia-open"]},
        "repo": {"fedora": "rpmfusion", "el": "almalinux-nvidia", "el-cuda": "cuda"},
        "licence": "NVIDIA licence (2.1.2: Linux binaries redistributable unmodified); open kernel modules MIT/GPL-2.0",
    },
    "nvidia-container-toolkit": {
        "title": "NVIDIA Container Toolkit",
        "what": "Lets Docker give the AI containers (vLLM) the GPU.",
        "packages": {"fedora": ["nvidia-container-toolkit"], "el": ["nvidia-container-toolkit"],
                     "ubuntu-layer": ["nvidia-container-toolkit"]},
        "repo": {"fedora": "nvidia-ctk", "el": "nvidia-ctk", "ubuntu-layer": "system"},
        "licence": "Apache-2.0",
    },
}

# Online repositories, as Quorate writes them (HTTPS, signed). Docs: decisions/ai-drivers.md section 3.
REPOS: dict[str, dict] = {
    "amd-rocm": {"file": "/etc/yum.repos.d/quorate-amd-rocm.repo", "text":
                 "[amdrocm-stable]\nname=AMD ROCm 10.2 (added by Quorate)\n"
                 "baseurl=https://stable.repo.amd.com/rocm/core/packages/rhel10/$basearch\nenabled=1\ngpgcheck=1\n"
                 "gpgkey=https://stable.repo.amd.com/rocm/gpg/packages.gpg\n"},
    "nvidia-ctk": {"file": "/etc/yum.repos.d/nvidia-container-toolkit.repo", "text":
                   "[nvidia-container-toolkit]\nname=NVIDIA Container Toolkit (added by Quorate)\n"
                   "baseurl=https://nvidia.github.io/libnvidia-container/stable/rpm/$basearch\nrepo_gpgcheck=1\n"
                   "gpgcheck=0\nenabled=1\ngpgkey=https://nvidia.github.io/libnvidia-container/gpgkey\n"
                   "sslverify=1\nsslcacert=/etc/pki/tls/certs/ca-bundle.crt\n"},
}
RPMFUSION = ("https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-{fedora}.noarch.rpm",
             "https://mirrors.rpmfusion.org/nonfree/fedora/rpmfusion-nonfree-release-{fedora}.noarch.rpm")
CUDA_REPO = "https://developer.download.nvidia.com/compute/cuda/repos/rhel{el}/{arch}/cuda-rhel{el}.repo"

# Unified memory presets: the share of RAM the GPU may map (GTT), keeping room for the system.
MEMORY_PRESETS = {
    "kernel": "Leave it to the kernel (about half the memory)",
    "balanced": "Balanced: the GPU may use up to 75 %",
    "ai": "AI first: everything but what the system needs (10 %, at least 8 GB)",
}
GORGON_GPU_CAP_GB = 160          # blueprint 1.2: up to 160 GB of the 495's 192 GB usable by the GPU


# ---------------------------------------------------------------------------------------------------- helpers
def _num(text: str | None) -> int | None:
    text = (text or "").strip()
    return int(text) if text.isdigit() else None


def kernel_tuple(release: str) -> tuple[int, int, int]:
    m = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", release or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) if m else (0, 0, 0)


def el_build(release: str) -> int:
    """The RHEL kernel build number: 6.12.0-264.el10 -> 264 (0 when it is not an EL kernel)."""
    m = re.match(r"\d+\.\d+\.\d+-(\d+)[.\w]*\.el\d+", release or "")
    return int(m.group(1)) if m else 0


def os_release(ctx: Any) -> dict:
    data = dict(getattr(ctx.platform, "os_release", {}) or {})
    if not data.get("VERSION_ID"):
        from quorate.platform import read_os_release
        data.update(read_os_release(ctx.read_file("/etc/os-release") or ctx.read_file("/usr/lib/os-release") or ""))
    return data


def base_release(ctx: Any) -> str:
    """"45" (Fedora), "10.3" (EL), "24.04" (DGX OS / Ubuntu); "" when unknown."""
    return str(os_release(ctx).get("VERSION_ID") or "")


def el_minor(ctx: Any) -> int:
    parts = base_release(ctx).split(".")
    return int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0


def installed_packages(ctx: Any, names: list[str]) -> dict[str, str]:
    """{name: version} of the installed ones among `names` (rpm on Fedora/EL, dpkg on the DGX OS layer)."""
    names = sorted({n for n in names if n})
    if not names:
        return {}
    if ctx.base == "ubuntu-layer":
        proc = ctx.run(["dpkg-query", "-W", "-f=${Package} ${Version} ${db:Status-Status}\\n", *names], check=False,
                       timeout=60)
        out = {}
        for line in (proc.stdout or "").splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[0] in names and parts[2] == "installed":
                out[parts[0]] = parts[1]
        return out
    proc = ctx.run(["rpm", "-q", "--qf", "%{NAME} %{VERSION}-%{RELEASE}\\n", *names], check=False, timeout=60)
    out = {}
    for line in (proc.stdout or "").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] in names:
            out[parts[0]] = parts[1]
    return out


PROBE = {"fedora": "https://mirrors.fedoraproject.org/", "el": "https://repo.almalinux.org/",
         "ubuntu-layer": "https://archive.ubuntu.com/"}


def online_reachable(ctx: Any) -> bool:
    """Whether the base's package mirrors answer (only asked before an automatic online install)."""
    url = PROBE.get(ctx.base, PROBE["fedora"])
    proc = ctx.run(["curl", "-fsS", "-o", "/dev/null", "--max-time", "8", url], check=False, timeout=15)
    return proc.returncode == 0


def _group_names(ctx: Any) -> dict[int, str]:
    out = {}
    for line in (ctx.read_file("/etc/group") or "").splitlines():
        row = line.split(":")
        if len(row) >= 3 and row[2].isdigit():
            out[int(row[2])] = row[0]
    return out


def _device(ctx: Any, path: str, groups: dict[int, str]) -> dict:
    real = ctx.path(path)
    try:
        st = real.stat()
    except OSError:
        return {"path": path, "exists": False}
    return {"path": path, "exists": True, "group": groups.get(st.st_gid), "mode": oct(st.st_mode & 0o777),
            "world": st.st_mode & 0o006 == 0o006}


def _glob(ctx: Any, pattern: str) -> list[str]:
    """Absolute paths (as the system sees them) matching `pattern` under ctx.root."""
    root = ctx.path("/")
    rel = pattern.lstrip("/")
    return sorted("/" + str(p.relative_to(root)) for p in root.glob(rel))


# --------------------------------------------------------------------------------------------------------- scan
def scan(ctx: Any) -> dict:
    """What this machine has and what is ready for AI (JSON-safe; see the module docstring)."""
    hw = dict(ctx.hardware or {})
    gpus = hw.get("gpus") or []
    kernel = (ctx.run(["uname", "-r"], check=False, timeout=10).stdout or "").strip()
    cmdline = (ctx.read_file("/proc/cmdline") or "").strip()
    groups = _group_names(ctx)
    sb = (ctx.run(["mokutil", "--sb-state"], check=False, timeout=20).stdout or "").lower() \
        if ctx.which("mokutil") else ""
    names = [p for c in CATALOG.values() for lst in c["packages"].values() for p in lst]
    pkgs = installed_packages(ctx, names + ["rocm-core", "akmods", "nvidia-kmod-common", "lemonade-server"])
    facts = {
        "scanned_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "base": ctx.base, "release": base_release(ctx), "arch": ctx.arch, "edition": ctx.edition,
        "os": os_release(ctx).get("PRETTY_NAME") or ctx.platform.os_name,
        "kernel": kernel, "kernel_version": ".".join(map(str, kernel_tuple(kernel))), "cmdline_flags":
            [w for w in cmdline.split() if w.split("=")[0] in ("amd_iommu", "iommu", "amdgpu.gttsize", "ttm.pages_limit",
                                                               "ttm.page_pool_size", "nouveau.modeset", "rd.driver.blacklist")],
        "secure_boot": "enabled" in sb, "fips": (ctx.read_file("/proc/sys/crypto/fips_enabled") or "0").strip() == "1",
        "hardware": {k: hw.get(k) for k in ("profile", "machine", "codename", "cpu_model", "memory_gb",
                                             "unified_memory", "gpu_memory_gb", "gfx", "npu", "npu_name")},
        "gpus": [{k: g.get(k) for k in ("pci", "id", "vendor", "name", "driver", "gfx", "vram_gb", "gtt_gb",
                                        "integrated")} for g in gpus],
        "packages": pkgs,
        "vulkan": _scan_vulkan(ctx),
        "groups": _scan_groups(ctx),
        "packs": [p["summary"] for p in find_packs(ctx)],
    }
    amd = [g for g in gpus if g.get("vendor") == "amd"]
    if amd or hw.get("profile") in ("amd-halo", "amd"):
        facts["amd"] = _scan_amd(ctx, hw, amd, kernel, pkgs, groups)
    if hw.get("npu"):
        facts["npu"] = _scan_npu(ctx, hw, kernel, cmdline, pkgs)
    if any(g.get("vendor") == "nvidia" for g in gpus) or hw.get("profile") in ("nvidia", "nvidia-gb10"):
        facts["nvidia"] = _scan_nvidia(ctx, hw, pkgs)
    if hw.get("profile") == "amd-halo":
        facts["memory"] = _scan_memory(ctx, hw, amd)
    return facts


def _scan_vulkan(ctx: Any) -> dict:
    icds = []
    for pattern in ("/usr/share/vulkan/icd.d/*.json", "/etc/vulkan/icd.d/*.json"):
        icds += [Path(p).name for p in _glob(ctx, pattern)]
    kinds = sorted({k for k, pat in (("radv", "radeon_icd*"), ("nvidia", "nvidia_icd*"), ("lavapipe", "lvp_icd*"),
                                    ("intel", "intel_icd*")) if any(fnmatch.fnmatch(i, pat) for i in icds)})
    return {"icds": sorted(set(icds)), "drivers": kinds, "loader": ctx.exists("/usr/lib64/libvulkan.so.1")
            or ctx.exists("/usr/lib/x86_64-linux-gnu/libvulkan.so.1") or ctx.exists("/usr/lib/aarch64-linux-gnu/libvulkan.so.1")}


def _scan_groups(ctx: Any) -> dict:
    user = ctx.user or ctx.store.data.get("user") or ""
    out = {"user": user}
    for name in ("render", "video"):
        out[name] = {"gid": ctx.users.gid(name), "members": ctx.users.members(name)}
    out["user_ok"] = bool(user) and all(user in out[n]["members"] for n in ("render", "video"))
    return out


def _scan_amd(ctx: Any, hw: dict, amd: list[dict], kernel: str, pkgs: dict, groups: dict) -> dict:
    rocm_version = (ctx.read_file("/opt/rocm/.info/version") or "").strip() or pkgs.get("rocm-hip") or \
        pkgs.get("amdrocm10.2") or ""
    firmware = _glob(ctx, "/usr/lib/firmware/amdgpu/gc_11_5_1*") if hw.get("gfx") == "gfx1151" else \
        _glob(ctx, "/usr/lib/firmware/amdgpu/*")[:1]
    kv = kernel_tuple(kernel)
    if ctx.base == "fedora":
        kernel_ok = kv >= (6, 18, 4) if kv != (0, 0, 0) else None
    elif ctx.base == "el":
        kernel_ok = None            # RHEL 10 backports DRM; AMD lists no EL kernel for Ryzen APUs (unverified)
    else:
        kernel_ok = kv >= (6, 14, 0) if kv != (0, 0, 0) else None
    return {
        "driver": any(g.get("driver") == "amdgpu" for g in amd) or ctx.exists("/sys/module/amdgpu"),
        "kfd": bool(hw.get("kfd")) or ctx.exists("/dev/kfd"),
        "render": bool(hw.get("dri")) or bool(_glob(ctx, "/dev/dri/renderD*")),
        "devices": [_device(ctx, "/dev/kfd", groups)] + [_device(ctx, p, groups) for p in _glob(ctx, "/dev/dri/renderD*")],
        "gfx": hw.get("gfx"),
        "firmware": bool(firmware),
        "rocm": rocm_version,
        "rocm_source": "amd" if ctx.exists("/opt/rocm/.info/version") or "amdrocm10.2" in pkgs else
                       ("distribution" if rocm_version else ""),
        "rocminfo": ctx.which("rocminfo") is not None,
        "kernel_ok": kernel_ok,
    }


def _scan_npu(ctx: Any, hw: dict, kernel: str, cmdline: str, pkgs: dict) -> dict:
    loaded = bool(hw.get("npu_driver")) or ctx.exists("/sys/bus/pci/drivers/amdxdna")
    module = bool(_glob(ctx, f"/lib/modules/{kernel}/kernel/drivers/accel/amdxdna/amdxdna.ko*")
                  or _glob(ctx, f"/lib/modules/{kernel}/extra/amdxdna.ko*")
                  or _glob(ctx, f"/lib/modules/{kernel}/updates/dkms/amdxdna.ko*")) if kernel else False
    fw_dirs = [Path(p).name for p in _glob(ctx, "/usr/lib/firmware/amdnpu/*")]
    fw_version = ""
    for path in _glob(ctx, "/sys/bus/pci/drivers/amdxdna/*/fw_version"):
        fw_version = (ctx.read_file(path) or "").strip() or fw_version
    xrt = ctx.which("xrt-smi") is not None or ctx.exists("/opt/xilinx/xrt/bin/xrt-smi") or "xrt" in pkgs
    gorgon = hw.get("codename") == "Gorgon Halo"
    return {
        "name": hw.get("npu_name") or "NPU",
        "loaded": loaded,
        "module": module or loaded,
        "device": ctx.exists("/dev/accel/accel0"),
        "firmware": [d for d in fw_dirs if d.startswith(("17f0", "1502"))] or fw_dirs,
        "fw_version": fw_version,
        "fw_ok": _version_at_least(fw_version, (1, 1, 0, 0)) if fw_version else None,
        "xrt": xrt,
        "xrt_version": pkgs.get("xrt", ""),
        "iommu_off": bool(re.search(r"(^|\s)amd_iommu=off(\s|$)", cmdline)),
        "memlock": ctx.exists(NPU_LIMITS),
        "needs_kernel": "7.4" if gorgon and kernel_tuple(kernel) < (7, 4, 0) else "",
    }


def _version_at_least(text: str, want: tuple) -> bool:
    nums = tuple(int(x) for x in re.findall(r"\d+", text)[:len(want)])
    return nums >= want


def _scan_nvidia(ctx: Any, hw: dict, pkgs: dict) -> dict:
    version_text = ctx.read_file("/proc/driver/nvidia/version") or ""
    m = re.search(r"Kernel Module(?: for \w+)?\s+([\d.]+)", version_text) or re.search(r"\s(\d{3}\.\d+(?:\.\d+)?)\s",
                                                                                      version_text)
    daemon = ctx.read_file("/etc/docker/daemon.json") or ""
    return {
        "loaded": bool(hw.get("nvidia_driver")) or bool(version_text),
        "version": m.group(1) if m else "",
        "open": "Open Kernel Module" in version_text,
        "nouveau": ctx.exists("/sys/module/nouveau"),
        "smi": ctx.which("nvidia-smi") is not None,
        "toolkit": ctx.which("nvidia-ctk") is not None,
        "toolkit_version": pkgs.get("nvidia-container-toolkit", ""),
        "docker_runtime": '"nvidia"' in daemon,
        "cdi": ctx.exists("/etc/cdi/nvidia.yaml") or ctx.exists("/var/run/cdi/nvidia.yaml"),
        "gb10": hw.get("profile") == "nvidia-gb10",
        "akmod_key": ctx.exists("/etc/pki/akmods/certs/public_key.der"),
        "dkms_key": ctx.exists("/var/lib/dkms/mok.pub"),
    }


def _scan_memory(ctx: Any, hw: dict, amd: list[dict]) -> dict:
    total = float(hw.get("memory_gb") or 0)
    gpu = amd[0] if amd else {}
    pages = _num(ctx.read_file("/sys/module/ttm/parameters/pages_limit"))
    conf = ctx.read_file(TTM_CONF) or ""
    m = re.search(r"pages_limit=(\d+)", conf)
    other = [p for p in ("/etc/modprobe.d/ttm.conf", "/etc/modprobe.d/amdgpu.conf")
             if re.search(r"pages_limit|gttsize", ctx.read_file(p) or "")]
    return {
        "total_gb": total,
        "vram_gb": gpu.get("vram_gb"),
        "gtt_gb": gpu.get("gtt_gb"),
        "pages_limit": pages,
        "limit_gb": round(pages / PAGES_PER_GB, 1) if pages else None,
        "configured_pages": int(m.group(1)) if m else None,
        "configured_gb": round(int(m.group(1)) / PAGES_PER_GB, 1) if m else None,
        "other_config": other,
        "large_carveout": bool(gpu.get("vram_gb") and gpu["vram_gb"] > 4),
    }


# ------------------------------------------------------------------------------------------------ memory sizes
def memory_target_gb(preset: str, total_gb: float, codename: str | None = None) -> int | None:
    """GB the GPU may map for a preset (None: the kernel's own default). Keeps at least 8 GB (and 10 %) for the
    system; never above the platform's limit (Gorgon Halo: 160 GB)."""
    if preset == "kernel" or not total_gb:
        return None
    total = int(total_gb)
    if preset == "balanced":
        target = int(total * 0.75)
    else:
        target = total - max(8, -(-total // 10))
    if codename == "Gorgon Halo":
        target = min(target, GORGON_GPU_CAP_GB)
    return max(target, total // 2) if target > 0 else None


def ttm_conf(gb: int) -> str:
    pages = gb * PAGES_PER_GB
    return ("# Made by Quorate Setup (AI drivers): how much of the unified memory the GPU may use for AI models.\n"
            f"# {gb} GB = {pages} pages of 4 KiB (AMD's recommended way: the TTM page limit, see amd-ttm).\n"
            "# Remove this file (or choose 'Leave it to the kernel') and restart to go back to the default.\n"
            f"options ttm pages_limit={pages} page_pool_size={pages}\n")


# ------------------------------------------------------------------------------------------------------- packs
def _safe_rel(path: str) -> bool:
    p = Path(path)
    return bool(path) and not p.is_absolute() and ".." not in p.parts and "\\" not in path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_manifest(folder: Path, meta: dict) -> dict:
    """The manifest of a driver pack folder: every file but the manifest, its signature and SHA256SUMS, with its
    size and SHA-256 (build/driver-pack.sh calls this through `python3 -m quorate.modules.ai_drivers manifest`)."""
    files = []
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        rel = path.relative_to(folder).as_posix()
        if rel in (MANIFEST, MANIFEST + ".sig", "SHA256SUMS"):
            continue
        entry = {"path": rel, "size": path.stat().st_size, "sha256": sha256_file(path)}
        extra = (meta.get("file_info") or {}).get(rel)
        if isinstance(extra, dict):
            entry.update({k: v for k, v in extra.items() if k in ("licence", "origin", "component")})
        files.append(entry)
    out = {"schema": PACK_SCHEMA, **{k: v for k, v in meta.items() if k != "file_info"}, "files": files}
    out.setdefault("created", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    return out


def verify_pack(folder: Path, *, keys_dir: Path | None = None, runner: Any = None, require_signature: bool = False,
                strict: bool = False) -> dict:
    """Check a driver pack folder: manifest schema, every listed file there with its size and SHA-256, no path
    outside the folder, (strict) no unlisted files, and its signature when there is one (or required).
    {"ok", "problems": [...], "manifest", "signed": bool|None, "files": n}. Never raises for a bad pack."""
    problems: list[str] = []
    folder = Path(folder)
    man_path = folder / MANIFEST
    try:
        manifest = json.loads(man_path.read_text())
    except (OSError, ValueError) as exc:
        return {"ok": False, "problems": [f"{MANIFEST} is missing or not JSON ({type(exc).__name__})"],
                "manifest": None, "signed": None, "files": 0}
    if not isinstance(manifest, dict) or manifest.get("schema") != PACK_SCHEMA:
        problems.append(f"not a Quorate driver pack (schema must be {PACK_SCHEMA})")
        manifest = manifest if isinstance(manifest, dict) else {}
    for key in ("id", "base", "arch"):
        if not manifest.get(key):
            problems.append(f"the manifest has no {key}")
    listed = set()
    for entry in manifest.get("files") or []:
        rel = str(entry.get("path") or "")
        if not _safe_rel(rel):
            problems.append(f"{rel!r}: a path outside the pack")
            continue
        listed.add(rel)
        path = folder / rel
        if not path.is_file():
            problems.append(f"{rel}: missing")
            continue
        if entry.get("size") is not None and path.stat().st_size != entry["size"]:
            problems.append(f"{rel}: wrong size (changed or damaged)")
            continue
        if sha256_file(path) != str(entry.get("sha256", "")).lower():
            problems.append(f"{rel}: checksum does not match (changed or damaged)")
    if strict:
        for path in folder.rglob("*"):
            rel = path.relative_to(folder).as_posix()
            if path.is_file() and rel not in listed and rel not in (MANIFEST, MANIFEST + ".sig", "SHA256SUMS"):
                problems.append(f"{rel}: not in the manifest")
    signed = None
    sig = folder / (MANIFEST + ".sig")
    if sig.is_file():
        signed = _check_signature(man_path, sig, keys_dir, runner)
        if not signed:
            problems.append("the signature does not match any trusted key")
    elif require_signature:
        problems.append("the pack is not signed (DOD editions take signed driver packs only)")
    return {"ok": not problems, "problems": problems, "manifest": manifest, "signed": signed,
            "files": len(listed)}


def check_pack_rpms(ctx: Any, pack_path: str, manifest: dict) -> bool:
    """With the keys the manifest lists (keys/*.asc), check every RPM it lists in a throw-away keyring (rpmkeys
    --dbpath/--define _keyringpath, signature required); SetupError when one does not pass. False when the pack has
    no keys (dnf then checks against the system's own keys)."""
    import shutil
    import tempfile
    listed = [str(e.get("path") or "") for e in manifest.get("files") or [] if isinstance(e, dict)]
    keys = [r for r in listed if r.startswith("keys/") and r.endswith(".asc") and _safe_rel(r)]
    rpms = [r for r in listed if r.startswith("rpms/") and r.endswith(".rpm") and _safe_rel(r)]
    if not keys:
        return False
    work = ctx.path("/run/quorate")
    work.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="driver-pack-keys-", dir=str(work))
    shown = "/" + str(Path(tmp).relative_to(ctx.path("/"))) if str(ctx.path("/")) != "/" else tmp
    opts = ["--dbpath", shown, "--define", f"_keyringpath {shown}/pubkeys"]
    try:
        os.chmod(tmp, 0o700)
        for key in keys:
            proc = ctx.run(["rpmkeys", *opts, "--import", f"{pack_path}/{key}"], check=False, timeout=60)
            if proc.returncode != 0:
                raise SetupError(f"the pack's key {key} could not be read: "
                                 f"{(proc.stderr or proc.stdout or '').strip()[-160:]}")
        for rpm in rpms:
            proc = ctx.run(["rpmkeys", *opts, "--define", "_pkgverify_level signature", "--checksig",
                            f"{pack_path}/{rpm}"], check=False, timeout=300)
            if proc.returncode != 0:
                raise SetupError(f"{rpm} is not signed by the pack's keys (or was changed): nothing was installed")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return True


def _check_signature(manifest: Path, sig: Path, keys_dir: Path | None, runner: Any) -> bool:
    """ECDSA (P-384 or P-256) / RSA signature over the manifest bytes, SHA-384, checked with the system OpenSSL
    against the PEM public keys in keys_dir."""
    import subprocess
    keys = sorted(Path(keys_dir).glob("*.pem")) if keys_dir and Path(keys_dir).is_dir() else []
    for key in keys:
        cmd = ["openssl", "dgst", "-sha384", "-verify", str(key), "-signature", str(sig), str(manifest)]
        try:
            if runner is not None:
                rc = runner.run(cmd, timeout=30).returncode
            else:
                rc = subprocess.run(cmd, capture_output=True, timeout=30).returncode
        except (OSError, subprocess.SubprocessError):
            rc = 1
        if rc == 0:
            return True
    return False


def find_packs(ctx: Any) -> list[dict]:
    """Driver packs on this machine (PACKS_DIR) and on mounted drives: [{"path", "summary"}]. Reads manifests only
    (verify_pack checks the files)."""
    found = []
    candidates = _glob(ctx, f"{PACKS_DIR}/*/{MANIFEST}")
    for root in USB_ROOTS:
        for depth in ("*", "*/*", "*/*/*"):
            candidates += _glob(ctx, f"{root}/{depth}/{MANIFEST}")
            candidates += _glob(ctx, f"{root}/{depth}/quorate-driver-pack/{MANIFEST}")
    seen = set()
    for man in candidates:
        if man in seen:
            continue
        seen.add(man)
        data = ctx.read_json(man, {})
        if not isinstance(data, dict) or data.get("schema") != PACK_SCHEMA:
            continue
        folder = str(Path(man).parent)
        found.append({"path": folder, "summary": {
            "id": data.get("id"), "path": folder, "base": data.get("base"), "release": str(data.get("release", "")),
            "arch": data.get("arch"), "profiles": data.get("profiles") or [], "created": data.get("created"),
            "components": [c.get("id") for c in data.get("components") or [] if isinstance(c, dict)],
            "installed": folder.startswith(PACKS_DIR + "/"), "files": len(data.get("files") or [])}})
    return found


def pack_for(ctx: Any, component: str, packs: list[dict] | None = None) -> dict | None:
    """The first found pack for this base/arch that carries `component`."""
    rel = base_release(ctx)
    for pack in (packs if packs is not None else find_packs(ctx)):
        s = pack["summary"]
        if s.get("base") == ctx.base and s.get("arch") == ctx.arch and component in s.get("components", []) and \
                (not s.get("release") or not rel or s["release"].split(".")[0] == rel.split(".")[0]):
            return pack
    return None


# --------------------------------------------------------------------------------------------------------- plan
def _component(cid: str, ctx: Any, variant: str | None = None, **kw: Any) -> dict:
    cat = CATALOG[cid]
    key = variant or ctx.base
    out = {"id": cid, "title": cat["title"], "what": cat["what"], "needed": True, "state": "missing",
           "support": "distribution", "packages": list(cat["packages"].get(key, [])),
           "repo": cat["repo"].get(key, ""), "licence": cat["licence"], "restart": False, "notes": [],
           "online": True, "offline": False}
    out.update(kw)
    return out


def make_plan(ctx: Any, facts: dict | None = None, choices: dict | None = None) -> dict:
    """What this machine needs (see the module docstring). Pure apart from reading the facts."""
    facts = facts or scan(ctx)
    choices = choices or {}
    hw = facts.get("hardware") or {}
    profile = hw.get("profile") or "cpu"
    pkgs = facts.get("packages") or {}
    packs = [{"path": s["path"], "summary": s} for s in facts.get("packs") or []]
    comps: list[dict] = []
    base = ctx.base
    is_el = base == "el"
    amd, npu, nv = facts.get("amd"), facts.get("npu"), facts.get("nvidia")

    def have(names: list[str]) -> bool:
        return bool(names) and all(n in pkgs for n in names)

    if amd:
        c = _component("amdgpu", ctx, support="official" if base == "fedora" else "distribution")
        if amd.get("driver") and amd.get("firmware"):
            c["state"] = "ready"
        elif base == "ubuntu-layer":
            c.update(state="manual", packages=[], notes=["Comes with the host system."])
        elif not amd.get("driver") and amd.get("firmware"):
            c.update(state="blocked", packages=[], notes=["The amdgpu driver is not loaded: check that the kernel "
                                                            "is new enough and the GPU is not switched off in the BIOS."])
        if amd.get("kernel_ok") is False:
            c["notes"].append(f"Kernel {facts.get('kernel_version')} is older than 6.18.4, the first with the "
                              "ROCm fixes for Ryzen AI Max: update the system first.")
        elif amd.get("kernel_ok") is None and is_el:
            c["notes"].append("EL 10's kernel (6.12 with Red Hat's graphics backports) is not on AMD's list for "
                              "Ryzen AI Max: Vulkan is the safe path; ROCm is best effort.")
        comps.append(c)

        v = _component("vulkan", ctx, support="distribution")
        if "radv" in (facts.get("vulkan") or {}).get("drivers", []) and (have(v["packages"]) or not v["packages"]):
            v["state"] = "ready"
        elif base == "ubuntu-layer":
            v.update(state="manual", packages=[])
        comps.append(v)

        want_rocm = choices.get("rocm", True)
        variant = "el-amd" if is_el and choices.get("rocm_source") == "amd" else None
        r = _component("rocm", ctx, variant, needed=bool(want_rocm),
                       support="community" if hw.get("gfx") == "gfx1151" else "distribution")
        if amd.get("rocm") and (have(r["packages"]) or amd.get("rocm_source") == "amd"):
            r["state"] = "ready"
        elif amd.get("rocm"):
            r["state"] = "update"
            r["notes"].append(f"ROCm {amd['rocm']} is there, but not every library the AI runtimes use.")
        if hw.get("gfx") == "gfx1151":
            r["notes"].append("AMD supports ROCm on Ryzen AI Max only on Ubuntu and Windows; "
                              + ("Fedora builds ROCm 7.2 for gfx1151 itself." if base == "fedora" else
                                 "EPEL 10 has Fedora's ROCm 7.2 build for gfx1151 (default); AMD's ROCm 10.2 "
                                 "repository has a gfx1151 package too (choose it under Compute packages)."))
        if base == "ubuntu-layer":
            r.update(state="manual", packages=[], notes=["Ubuntu: AMD's own ROCm repository (amdgpu-install)."])
        if not want_rocm:
            r["state"] = "not-needed" if r["state"] != "ready" else "ready"
        comps.append(r)

    if npu:
        want_npu = choices.get("npu", True)
        fw = _component("npu-firmware", ctx, support="official", needed=bool(want_npu))
        if npu.get("firmware") and npu.get("fw_ok") is not False:
            fw["state"] = "ready"
        if npu.get("fw_ok") is False:
            fw.update(state="update", notes=[f"Firmware {npu.get('fw_version')} is older than 1.1.0.0, the first "
                                             "that runs LLMs on the NPU: update amd-gpu-firmware."])
        comps.append(fw)

        d = _component("npu-driver", ctx, needed=bool(want_npu))
        if base == "fedora":
            d.update(support="official", repo="kernel", packages=[])
            d["state"] = "ready" if npu.get("module") else "blocked"
            if not npu.get("module"):
                d["notes"].append(f"This kernel ({facts.get('kernel_version')}) has no amdxdna module.")
        elif is_el:
            in_kernel = el_minor(ctx) >= 4 or el_build(facts.get("kernel", "")) >= 274
            if in_kernel:
                d.update(support="distribution", repo="kernel", packages=[],
                         state="ready" if npu.get("module") else "blocked")
            else:
                d.update(support="community", state="ready" if npu.get("module") else "missing", online=False,
                         restart=True)
                d["notes"].append("EL 10.3's kernel has no amdxdna (it arrives with EL 10.4, kernel 6.12.0-274): "
                                  "AMD's out-of-tree module, built by DKMS, comes from a Quorate driver pack.")
                if facts.get("secure_boot"):
                    d["notes"].append("Secure Boot is on: the DKMS module is signed with this machine's own key, "
                                      "which you enrol once (Enroll the driver key).")
        else:
            d.update(state="ready" if npu.get("module") else "manual", packages=[],
                     notes=[] if npu.get("module") else ["Ubuntu: amdxdna-dkms from the Lemonade PPA."])
        if npu.get("needs_kernel"):
            d.update(state="blocked")
            d["notes"].append(f"Ryzen AI Max 400's NPU needs Linux {npu['needs_kernel']} or newer.")
        if npu.get("iommu_off"):
            d.update(state="blocked")
            d["notes"].append("amd_iommu=off is on the kernel command line, which switches the NPU off: remove it.")
        comps.append(d)

        x = _component("xrt", ctx, needed=bool(want_npu), support="distribution" if is_el else "community")
        if npu.get("xrt"):
            x["state"] = "ready"
        else:
            x["online"] = is_el and el_minor(ctx) >= 4
            if not x["online"]:
                x["notes"].append("XRT is packaged from Fedora 46 and EPEL 10.4 on; for this release Quorate's driver "
                                  "pack carries a rebuild of that package.")
        if base == "ubuntu-layer":
            x.update(state="ready" if npu.get("xrt") else "manual", packages=[],
                     notes=[] if npu.get("xrt") else ["Ubuntu: libxrt-npu2 from the Lemonade PPA."])
        comps.append(x)

    if amd or npu:
        g = _component("gpu-access", ctx, support="official", packages=[], repo="system")
        grp = facts.get("groups") or {}
        ok_mem = not npu or (npu or {}).get("memlock")
        g["state"] = "ready" if (grp.get("user_ok") or not grp.get("user")) and ok_mem else "missing"
        comps.append(g)

    if profile == "amd-halo":
        mem = facts.get("memory") or {}
        preset = choices.get("unified_memory") or default_memory_preset(ctx)
        target = memory_target_gb(preset, mem.get("total_gb") or 0, hw.get("codename"))
        u = _component("unified-memory", ctx, support="official", packages=[], repo="system", restart=True,
                       target_gb=target, preset=preset)
        configured = mem.get("configured_gb")
        if target is None:
            u["state"] = "ready" if configured is None else "update"
        else:
            u["state"] = "ready" if configured is not None and int(round(configured)) == target else "update"
        if mem.get("other_config"):
            u["notes"].append("Another memory setting is in " + ", ".join(mem["other_config"]) + ": Quorate's "
                              "setting is used and that file is left alone; remove it to avoid confusion.")
        if mem.get("large_carveout"):
            u["notes"].append(f"The BIOS reserves {mem.get('vram_gb')} GB for the GPU. AMD recommends a small "
                              "reservation (0.5 GB) and this shared limit instead.")
        comps.append(u)

    if nv:
        gb10 = nv.get("gb10")
        variant = "el-cuda" if is_el and choices.get("nvidia_source") == "cuda" else None
        n = _component("nvidia-driver", ctx, variant, support="official", restart=True)
        if gb10 or base == "ubuntu-layer":
            n.update(packages=[], repo="system", support="official",
                     state="ready" if nv.get("loaded") else "manual",
                     notes=["The GB10's driver comes with DGX OS or NVIDIA's kernel (S6's gb10 packages)."])
        elif nv.get("loaded"):
            n["state"] = "ready"
        if is_el and not variant:
            n["notes"].append("From AlmaLinux's NVIDIA repository: modules built for this kernel and signed for "
                              "Secure Boot (no key to enrol).")
        elif base == "fedora" and not gb10:
            n["notes"].append("From RPM Fusion (akmod: rebuilt for every new kernel)."
                              + (" Secure Boot is on: enrol the driver key once after the install."
                                 if facts.get("secure_boot") else ""))
        if nv.get("nouveau") and not nv.get("loaded"):
            n["notes"].append("The open-source nouveau driver is loaded now; the NVIDIA driver replaces it after a "
                              "restart.")
        comps.append(n)

        t = _component("nvidia-container-toolkit", ctx, support="official")
        if nv.get("toolkit") and (nv.get("docker_runtime") or nv.get("cdi")):
            t["state"] = "ready"
        elif nv.get("toolkit"):
            t.update(state="update", notes=["Installed, but Docker is not set up to use it yet."])
        if base == "ubuntu-layer" and not nv.get("toolkit"):
            t["notes"].append("DGX OS ships it: reinstall it with apt (nvidia-container-toolkit).")
        comps.append(t)

    # where every component would come from offline
    for c in comps:
        c["offline"] = bool(not c["packages"] or pack_for(ctx, c["id"], packs))
        if c["repo"] == "pack" and not c["offline"] and c["state"] in ("missing", "update"):
            c["notes"].append("Needs a Quorate driver pack (on the offline installer, or on a USB drive).")

    todo = [c for c in comps if c["needed"] and c["state"] in ("missing", "update")]
    blocked = [c for c in comps if c["needed"] and c["state"] == "blocked"]
    return {
        "profile": profile, "base": base, "release": facts.get("release"), "arch": ctx.arch,
        "components": comps, "todo": [c["id"] for c in todo], "blocked": [c["id"] for c in blocked],
        "restart_after": any(c["restart"] for c in todo),
        "online_only": [c["id"] for c in todo if c["packages"] and not c["offline"]],
        "offline_ready": all(c["offline"] for c in todo),
        "runtime": possible_runtime(ctx, facts, comps),
    }


def default_memory_preset(ctx: Any) -> str:
    return "balanced" if ctx.is_desktop else "ai"


NPU_ENDPOINT = "http://host.docker.internal:13305/api/v1"   # the host's Lemonade (FastFlowLM), seen from containers
NPU_KEY_SECRET = "ai-drivers.npu-key"                       # its API key in ctx.secrets, when it has one
NPU_UNIT = "lemond"


def possible_runtime(ctx: Any, facts: dict, comps: list[dict]) -> dict:
    """What the drivers in place make possible for the AI model servers. The ai module (S3) chooses its runtimes
    among these; nothing here picks one (docs/decisions/integration.md, "Who picks the AI runtime").

    Quorate's model servers are containers that bring their own Vulkan, ROCm or CUDA user space, so what counts is the
    host's part: the amdgpu kernel driver with its render node (Vulkan) and /dev/kfd (ROCm); the NVIDIA driver with
    Docker's NVIDIA runtime or a CDI spec (CUDA); the NPU's driver, firmware and XRT, and the host's Lemonade
    (FastFlowLM) that serves it.

    {"scanned": True,
     "possible": {"vulkan", "rocm", "cuda", "npu"}        what works now,
     "after_install": {...}                               once this plan's missing parts are in (and a restart, where
                                                          the plan says so),
     "backends": ["vulkan", "rocm", "cpu"]                the possible ones, in the order the ai module prefers,
     "npu_endpoint", "npu_key_secret"                     the host's NPU server (a secret's name, never the key),
     "memory_limit_gb"                                    what the GPU may map now (TTM/GTT), None when unknown,
     "host": {"vulkan", "rocm", "lemonade"}               user space on the host itself (host-native tools),
     "engines", "backend", "npu", "why"                   a summary for the AI hardware page}"""
    hw = facts.get("hardware") or {}
    profile = hw.get("profile") or "cpu"
    state = {c["id"]: c["state"] for c in comps}
    ready = {k: v == "ready" for k, v in state.items()}
    fixable = {k: v in ("ready", "missing", "update") for k, v in state.items()}
    amd, nv, npu = facts.get("amd") or {}, facts.get("nvidia") or {}, facts.get("npu") or {}
    pkgs = facts.get("packages") or {}

    vulkan = bool(amd) and bool(amd.get("driver")) and bool(amd.get("render"))
    rocm = vulkan and bool(amd.get("kfd")) and amd.get("kernel_ok") is not False
    toolkit = bool(nv.get("toolkit")) and bool(nv.get("docker_runtime") or nv.get("cdi"))
    cuda = bool(nv) and bool(nv.get("loaded")) and toolkit
    npu_drivers = bool(npu) and all(ready.get(k) for k in ("npu-driver", "npu-firmware", "xrt"))
    lemonade = "lemonade-server" in pkgs
    server = npu_drivers and lemonade and ctx.unit_active(NPU_UNIT)
    possible = {"vulkan": vulkan, "rocm": rocm, "cuda": cuda, "npu": bool(server)}
    after = {"vulkan": vulkan or (bool(amd) and fixable.get("amdgpu", False) and bool(amd.get("driver"))),
             "rocm": rocm or (bool(amd.get("kfd")) and amd.get("kernel_ok") is not False and vulkan),
             "cuda": cuda or (bool(nv) and fixable.get("nvidia-driver", False)
                              and fixable.get("nvidia-container-toolkit", False)),
             "npu": bool(server) or (bool(npu) and all(fixable.get(k, False) for k in ("npu-driver", "npu-firmware",
                                                                                         "xrt")))}
    backends = [b for b in ("vulkan", "rocm", "cuda") if possible[b]] + ["cpu"]
    mem = facts.get("memory") or {}
    out = {"scanned": True, "possible": possible, "after_install": after, "backends": backends,
           "backend": backends[0], "npu": possible["npu"], "npu_drivers": npu_drivers,
           "npu_endpoint": NPU_ENDPOINT if server else None,
           "npu_key_secret": NPU_KEY_SECRET if server and ctx.secrets.get(NPU_KEY_SECRET) else None,
           "memory_limit_gb": mem.get("limit_gb") or mem.get("gtt_gb"),
           "nvidia": {"driver": bool(nv.get("loaded")), "toolkit": toolkit} if nv else None,
           "host": {"vulkan": "radv" in (facts.get("vulkan") or {}).get("drivers", []),
                    "rocm": bool(ready.get("rocm")), "lemonade": lemonade}}
    if profile in ("nvidia", "nvidia-gb10"):
        out.update(engines=["vllm", "llama.cpp"] if cuda else ["llama.cpp"],
                   why="vLLM with CUDA for the big models, llama.cpp (CUDA) for GGUF ones." if cuda else
                       "The NVIDIA driver and Docker's NVIDIA runtime come first; until then the processor.")
    elif profile in ("amd-halo", "amd"):
        engines = ["lemonade"] if vulkan and ctx.arch == "x86_64" else ["llama.cpp"]
        if rocm:
            engines.append("vllm")
        where = "Vulkan or ROCm" if rocm else ("Vulkan" if vulkan else "the processor until the GPU driver is in")
        out.update(engines=engines, why=(f"Lemonade (llama.cpp on {where}" + (", FastFlowLM on the NPU" if server else "")
                                         + ")") if engines[0] == "lemonade" else f"llama.cpp on {where}")
    else:
        out.update(engines=["llama.cpp"], why="No GPU for AI: llama.cpp on the processor.")
    return out


# ------------------------------------------------------------------------------------------------------ install
class Installer:
    """Runs a plan's missing components. Every step is said (» / · / !); returns True when all went in."""

    def __init__(self, ctx: Any, plan: dict, facts: dict, choices: dict) -> None:
        self.ctx, self.plan, self.facts, self.choices = ctx, plan, facts, choices
        self.installed: list[dict] = []
        self.restart = False
        self.mok_key: str | None = None
        self.failed: list[str] = []

    # -------------------------------------------------------------------------------------- sources
    def resolve_source(self, source: str) -> str:
        ctx = self.ctx
        allow_online = not ctx.is_dod or bool(self.choices.get("allow_online"))
        if source == "online" and not allow_online:
            raise SetupError("DOD editions install drivers from driver packs only (switch on 'Allow installs from "
                             "the internet' to change that, and record it as a change).")
        if source == "auto":
            if self.plan["todo"] and self.plan["offline_ready"]:
                return "offline"
            return "online" if allow_online else "offline"
        return source

    def dnf(self, packages: list[str], pack: dict | None) -> int:
        ctx = self.ctx
        if pack:
            repo = f"file://{pack['path']}/rpms"
            # R1-006: the pack's keys never go into the system's RPM keyring (that would trust them for every
            # repository, for good). Only keys the manifest lists (so its checksums and, on DOD, its signature cover
            # them) check the pack's RPMs, in a keyring of their own that is thrown away; dnf then installs from the
            # pack alone. A pack without keys must carry RPMs signed by a key this system already trusts.
            gpgcheck = "0" if check_pack_rpms(ctx, pack["path"], pack.get("manifest") or {}) else "1"
            cmd = ["dnf", "-y", "--disablerepo=*", f"--repofrompath=quorate-driver-pack,{repo}",
                   "--enablerepo=quorate-driver-pack", f"--setopt=quorate-driver-pack.gpgcheck={gpgcheck}", "install",
                   *packages]
        else:
            cmd = ["dnf", "-y", "install", *packages]
        return ctx.stream(cmd)

    def ensure_repo(self, repo: str) -> None:
        ctx = self.ctx
        if repo in ("fedora", "baseos", "appstream", "kernel", "system", "pack", ""):
            return
        if repo == "epel":
            if not ctx.exists("/etc/yum.repos.d/epel.repo"):
                ctx.say("Turning on EPEL (and CRB) for ROCm")
                ctx.run(["dnf", "config-manager", "--set-enabled", "crb"], check=False, timeout=300)
                ctx.run(["dnf", "-y", "install", "epel-release"], timeout=900)
        elif repo == "rpmfusion":
            if not ctx.exists("/etc/yum.repos.d/rpmfusion-nonfree.repo"):
                ctx.say("Turning on RPM Fusion (free and nonfree) for the NVIDIA driver")
                rel = base_release(ctx) or "45"
                ctx.run(["dnf", "-y", "install", *[u.format(fedora=rel) for u in RPMFUSION]], timeout=900)
        elif repo == "almalinux-nvidia":
            if not ctx.exists("/etc/yum.repos.d/almalinux-nvidia.repo"):
                ctx.say("Turning on AlmaLinux's NVIDIA repository (signed driver modules)")
                ctx.run(["dnf", "-y", "install", "almalinux-release-nvidia-driver"], timeout=900)
        elif repo == "cuda":
            el = base_release(ctx).split(".")[0] or "10"
            arch = "sbsa" if ctx.arch == "aarch64" else ctx.arch
            ctx.say("Adding NVIDIA's CUDA repository")
            ctx.run(["dnf", "config-manager", "--add-repo", CUDA_REPO.format(el=el, arch=arch)], timeout=300)
        elif repo in REPOS:
            spec = REPOS[repo]
            if ctx.write_file(spec["file"], spec["text"], 0o644):
                ctx.detail(f"Repository file {spec['file']}")

    # -------------------------------------------------------------------------------------- run
    def run(self, source: str, only: list[str] | None = None) -> bool:
        ctx = self.ctx
        source = self.resolve_source(source)
        todo = [c for c in self.plan["components"] if c["id"] in self.plan["todo"] and (not only or c["id"] in only)]
        if not todo:
            ctx.say("AI drivers: everything this machine needs is in place")
            return True
        ctx.say(f"AI drivers: installing {', '.join(c['title'].lower() for c in todo)} "
                f"({'from a driver pack' if source == 'offline' else 'from the internet'})")
        packs = [{"path": s["path"], "summary": s} for s in self.facts.get("packs") or []]
        for comp in todo:
            try:
                self.component(comp, source, packs)
            except SetupError as exc:
                ctx.warn(f"{comp['title']}: {exc}")
                self.failed.append(comp["id"])
        self.finish(source)
        return not self.failed

    def component(self, comp: dict, source: str, packs: list[dict]) -> None:
        ctx = self.ctx
        cid = comp["id"]
        if cid == "gpu-access":
            return self.gpu_access()
        if cid == "unified-memory":
            return self.memory(comp)
        packages = comp["packages"]
        if packages:
            pack = None
            if source == "offline":
                pack = pack_for(ctx, cid, packs)
                if pack is None:
                    raise SetupError("not in any driver pack found here (insert the USB drive with the Quorate "
                                     "driver pack, or install from the internet)")
                report = verify_pack(Path(ctx.path(pack["path"])), keys_dir=ctx.path(PACK_KEYS),
                                     runner=ctx.runner if ctx.dry_run else None, require_signature=ctx.is_dod
                                     and not self.choices.get("allow_unsigned_packs"), strict=True)
                if not report["ok"]:
                    raise SetupError("the driver pack did not pass its check: " + "; ".join(report["problems"][:3]))
                pack = {**pack, "manifest": report["manifest"]}
            elif not comp.get("online", True):
                raise SetupError("not available from the internet for this release: it needs a Quorate driver pack")
            else:
                self.ensure_repo(comp["repo"])
            ctx.say(f"Installing {comp['title']}")
            if ctx.base == "ubuntu-layer":
                rc = ctx.stream(["apt-get", "install", "-y", *packages])
            else:
                rc = self.dnf(packages, pack)
            if rc != 0:
                raise SetupError(f"the package install failed (exit {rc}); the lines above say why")
            self.installed.append({"component": cid, "packages": packages, "source":
                                   (f"pack {pack['summary'].get('id')}" if pack else comp["repo"]),
                                   "at": time.strftime("%Y-%m-%d %H:%M:%S")})
            if comp.get("restart"):
                self.restart = True
        self.after(comp, source)

    def after(self, comp: dict, source: str) -> None:
        ctx = self.ctx
        cid = comp["id"]
        if cid == "nvidia-driver" and ctx.base == "fedora" and "akmod-nvidia" in comp["packages"]:
            ctx.say("Building the NVIDIA driver for this kernel (a few minutes)")
            kernel = self.facts.get("kernel") or ""
            ctx.run(["akmods", "--force", *(["--kernels", kernel] if kernel else [])], check=False, timeout=1800)
            if self.facts.get("secure_boot"):
                self.mok_key = "/etc/pki/akmods/certs/public_key.der"
        elif cid == "nvidia-driver" and "dkms" in comp["packages"] and self.facts.get("secure_boot"):
            self.mok_key = "/var/lib/dkms/mok.pub"
        elif cid == "npu-driver" and "dkms" in comp["packages"]:
            self.restart = True
            if self.facts.get("secure_boot"):
                self.mok_key = "/var/lib/dkms/mok.pub"
        elif cid == "nvidia-container-toolkit":
            if ctx.which("docker"):
                ctx.say("Letting Docker use the NVIDIA GPU")
                ctx.run(["nvidia-ctk", "runtime", "configure", "--runtime=docker"], timeout=120)
                ctx.systemctl("restart", "docker")
            ctx.mkdir("/etc/cdi")
            ctx.run(["nvidia-ctk", "cdi", "generate", "--output=/etc/cdi/nvidia.yaml"], check=False, timeout=120)
        elif cid in ("npu-firmware", "amdgpu") and comp["packages"]:
            self.restart = True

    def gpu_access(self) -> None:
        ctx = self.ctx
        users = [u for u in [(self.facts.get("groups") or {}).get("user")] if u]
        if ctx.users.user("lemonade"):
            users.append("lemonade")
        for name in ("render", "video"):
            if ctx.users.gid(name) is None and not ctx.dry_run:
                ctx.run(["groupadd", "-r", name], check=False)
        for user in users:
            groups = (self.facts.get("groups") or {})
            if all(user in groups.get(g, {}).get("members", []) for g in ("render", "video")):
                continue
            ctx.run(["usermod", "-aG", "render,video", user])
            ctx.detail(f"{user} may now use the GPU and NPU (from its next sign-in)")
        if self.facts.get("npu"):
            if ctx.write_file(NPU_LIMITS, "# Made by Quorate Setup (AI drivers): the NPU's apps lock the memory they "
                              "share with it.\n@render  -  memlock  unlimited\n", 0o644):
                ctx.detail("The render group may lock memory for the NPU (memlock unlimited)")

    def memory(self, comp: dict) -> None:
        ctx = self.ctx
        target = comp.get("target_gb")
        if target is None:
            if ctx.exists(TTM_CONF):
                ctx.remove(TTM_CONF, backup=True)
                ctx.say("Unified memory: back to the kernel's default (about half); takes effect after a restart")
                self.initramfs()
                self.restart = True
            return
        total = (self.facts.get("memory") or {}).get("total_gb") or 0
        if target > total - 4:
            raise SetupError(f"{target} GB would leave the system less than 4 GB; choose a smaller share")
        if ctx.write_file(TTM_CONF, ttm_conf(target), 0o644):
            ctx.say(f"Unified memory: the GPU may use up to {target} GB of {int(total)} GB after a restart")
            self.initramfs()
            self.restart = True

    def initramfs(self) -> None:
        """The TTM option must be in the initramfs (amdgpu, and so ttm, load there). Only the running kernel's is
        made again: older kernels keep the default, so the boot menu has a way back."""
        ctx = self.ctx
        if ctx.base == "ubuntu-layer":
            ctx.run(["update-initramfs", "-u"], check=False, timeout=900)
        else:
            ctx.run(["dracut", "-f"], check=False, timeout=900)

    def finish(self, source: str) -> None:
        ctx = self.ctx
        state = ctx.read_json(STATE, {}) or {}
        if self.installed or self.restart or self.mok_key:
            state.update(last_install={"source": source, "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                                       "ok": not self.failed, "components": [i["component"] for i in self.installed],
                                       "failed": self.failed})
            if self.restart:
                state["restart_needed"] = True
            if self.mok_key:
                state["mok_pending"] = self.mok_key
            ctx.mkdir("/var/lib/quorate/ai-drivers", 0o755)
            ctx.write_json(STATE, state, mode=0o644)
        if self.installed:
            inv = ctx.read_json(INVENTORY, []) or []
            inv += self.installed
            ctx.write_json(INVENTORY, inv[-500:], mode=0o644)
            if ctx.is_dod:
                ctx.detail("Recorded in /var/lib/quorate/ai-drivers/inventory.json (software inventory)")
        if self.mok_key:
            ctx.warn("Secure Boot is on: enrol the driver's key once (AI hardware > Enroll the driver key), then "
                     "restart and choose 'Enroll MOK' on the blue screen.")
        if self.restart:
            ctx.say("Restart the server to finish the driver install, then come back here")


# ------------------------------------------------------------------------------------------------------- module
def _quiet(ctx: Any) -> list[str]:
    """Collect what an action says instead of printing it (an action answers with one JSON object)."""
    lines: list[str] = []
    ctx._out = lines.append
    return lines


class Provider:
    """ctx.provider("ai-drivers") for S3, the wizard and the gpu module."""

    def __init__(self, module: AiDrivers) -> None:
        self.module = module

    def scan(self, ctx: Any) -> dict:
        return scan(ctx)

    def plan(self, ctx: Any) -> dict:
        return make_plan(ctx, None, self.module.choices(ctx))

    def runtime(self, ctx: Any) -> dict:
        """What the drivers make possible for the AI runtimes now (possible_runtime); the ai module chooses."""
        return self.plan(ctx)["runtime"]

    def status(self, ctx: Any) -> dict:
        return self.module.status(ctx)

    def install(self, ctx: Any, source: str = "auto", components: list[str] | None = None) -> bool:
        facts = scan(ctx)
        choices = self.module.choices(ctx)
        return Installer(ctx, make_plan(ctx, facts, choices), facts, choices).run(source, components)

    def import_pack(self, ctx: Any, path: str) -> dict:
        return self.module.import_pack(ctx, {"path": path})

    def packs(self, ctx: Any) -> list[dict]:
        return [p["summary"] for p in find_packs(ctx)]


class AiDrivers(Module):
    id = "ai-drivers"
    title = "AI drivers"
    summary = "Finds the GPU and NPU and installs what AI needs, from the internet or a driver pack."
    group = "AI"
    order = 57

    def choices(self, ctx: Any) -> dict:
        saved = dict(ctx.store.config(self.id))
        saved.setdefault("unified_memory", default_memory_preset(ctx))
        saved.setdefault("auto", True)
        return saved

    # ------------------------------------------------------------------------------------------ schema
    def schema(self, ctx):
        hw = ctx.hardware or {}
        profile = hw.get("profile") or "cpu"
        gpus = hw.get("gpus") or []
        found = [g.get("name") for g in gpus if not g.get("integrated") or profile == "amd-halo"]
        fields = [info(f"Found: {hw.get('machine') or 'this machine'}"
                       + (f", {', '.join(n for n in found if n)}" if found else "")
                       + (f", {hw.get('npu_name')} NPU" if hw.get("npu") else "")
                       + (f", {hw.get('memory_gb')} GB {'unified ' if hw.get('unified_memory') else ''}memory"
                          if hw.get("memory_gb") else ""), key="found")]
        if profile == "cpu" and not hw.get("npu"):
            fields.append(info("No GPU or NPU for AI here: AI models run on the processor. Nothing to install.",
                               key="cpu"))
            return {"fields": fields}
        fields.append(field("auto", "toggle", "Install the drivers this machine needs during setup", default=True,
                            help="From the driver pack on the offline installer or a USB drive when there is one, "
                                 "else from the vendors' repositories" + (" (only if allowed below)." if ctx.is_dod
                                                                          else ".")))
        fields.append(field("source", "select", "Where drivers come from", default="offline" if ctx.is_dod else "auto",
                            options=[option("auto", "Driver pack if there is one, else the internet",
                                            help="Best for most machines."),
                                     option("offline", "Driver packs only", help="Nothing is downloaded."),
                                     option("online", "The internet", help="The vendors' signed repositories.")]))
        if ctx.is_dod:
            fields.append(field("allow_online", "toggle", "Allow installs from the internet", default=False,
                                help="Off: only signed driver packs are used (air gap). Each install is recorded in "
                                     "the software inventory."))
            fields.append(field("allow_unsigned_packs", "toggle", "Allow driver packs without a signature",
                                default=False, help="Checksums are always checked; this only skips the signature."))
        if profile in ("amd-halo", "amd"):
            fields.append(field("rocm", "toggle", "ROCm compute", default=True,
                                help="Faster than Vulkan for long prompts. Vulkan is always installed and always "
                                     "works."))
            if ctx.base == "el":
                fields.append(field("rocm_source", "select", "Compute packages", default="distribution",
                                    when={"key": "rocm", "truthy": True},
                                    options=[option("distribution", "EPEL 10 (Fedora's ROCm 7.2 build)",
                                                    help="Built for gfx1151; matches the system's libraries."),
                                             option("amd", "AMD's ROCm 10.2 repository",
                                                    help="Newer; AMD does not support Ryzen AI Max on RHEL.")]))
        if hw.get("npu"):
            fields.append(field("npu", "toggle", "NPU driver and runtime", default=True,
                                help="Runs small models and speech on the Ryzen AI NPU, next to the GPU."))
        if profile == "amd-halo":
            fields.append(field("unified_memory", "select", "Memory the GPU may use", default=default_memory_preset(ctx),
                                options=[option(k, v) for k, v in MEMORY_PRESETS.items()],
                                help="Takes effect after a restart. Older kernels in the boot menu keep the default, "
                                     "so there is always a way back."))
        if any(g.get("vendor") == "nvidia" for g in gpus) and profile != "nvidia-gb10" and ctx.base == "el":
            fields.append(field("nvidia_source", "select", "NVIDIA driver from", default="almalinux",
                                options=[option("almalinux", "AlmaLinux's signed modules",
                                                help="Works with Secure Boot as it is."),
                                         option("cuda", "NVIDIA's CUDA repository (DKMS)",
                                                help="Newest driver; Secure Boot needs a key enrolled.")]))
        if ctx.is_dod:
            fields.append(warning("Driver packages are third-party software: every install is written to the "
                                  "software inventory for your records.", key="dod-note", level="info"))
        return {"fields": fields}

    # ------------------------------------------------------------------------------------------ status
    def status(self, ctx):
        facts = scan(ctx)
        plan = make_plan(ctx, facts, self.choices(ctx))
        state = ctx.read_json(STATE, {}) or {}
        runtime = dict(plan["runtime"])
        chosen = self._chosen(ctx, runtime)
        if chosen:
            # the AI hardware page's "AI runs on" shows what the ai module chose among the possible ones
            runtime.update(chosen=chosen, engines=chosen["engines"], backend=chosen["backend"])
            plan = {**plan, "runtime": runtime}
        return {"facts": facts, "plan": plan, "last_install": state.get("last_install"),
                "restart_needed": bool(state.get("restart_needed")), "mok_pending": bool(state.get("mok_pending")),
                "ready": not plan["todo"] and not plan["blocked"], "runtime": runtime,
                "allow_online": not ctx.is_dod or bool(self.choices(ctx).get("allow_online"))}

    @staticmethod
    def _chosen(ctx, runtime: dict) -> dict | None:
        ai = ctx.provider("ai")
        if ai is None or not hasattr(ai, "chosen"):
            return None
        try:
            return ai.chosen(ctx, drivers=runtime)
        except Exception:  # noqa: BLE001 - another area's provider must not break this page
            return None

    def health(self, ctx):
        hw = ctx.hardware or {}
        if (hw.get("profile") or "cpu") == "cpu" and not hw.get("npu"):
            return None
        state = ctx.read_json(STATE, {}) or {}
        detail = "restart to finish the driver install" if state.get("restart_needed") else ""
        return {"ok": True, "detail": detail, "services": [],
                "public": {"profile": hw.get("profile"), "restart_needed": bool(state.get("restart_needed"))}}

    def providers(self, ctx):
        return {"ai-drivers": Provider(self)}

    # ------------------------------------------------------------------------------------------ apply
    def apply(self, ctx, choices):
        explicit = ctx.config.pop("install", None) if isinstance(ctx.config, dict) else None
        explicit = explicit or choices.get("install")
        facts = scan(ctx)
        plan = make_plan(ctx, facts, choices)
        hw = facts.get("hardware") or {}
        if (hw.get("profile") or "cpu") == "cpu" and not hw.get("npu"):
            ctx.detail("No GPU or NPU for AI here: the AI runs on the processor")
            return
        ctx.detail(f"{hw.get('machine')}: {plan['runtime']['why']}")
        self._clear_restart_flag(ctx, facts)
        if explicit not in (None, "", "online", "offline", "auto"):
            raise SetupError(f"Unknown install source {explicit!r}")
        if not plan["todo"]:
            ctx.detail("AI drivers: everything needed is in place")
            return
        if not explicit and not choices.get("auto", True):
            ctx.detail("AI drivers still to install: " + ", ".join(plan["todo"]) + " (automatic install is off)")
            return
        installer = Installer(ctx, plan, facts, choices)
        if explicit:
            if not installer.run(explicit):
                raise SetupError("Some AI drivers did not install; the lines above say why. AI runs on what is ready.")
            return
        # During setup: never fail the whole setup over a driver. Without a pack and without the internet, say so.
        source = choices.get("source") or "auto"
        try:
            resolved = installer.resolve_source(source)
        except SetupError as exc:
            ctx.warn(f"AI drivers: {exc}")
            return
        if resolved == "offline" and not plan["offline_ready"]:
            missing = [c for c in plan["todo"] if c in plan["online_only"]]
            ctx.warn("AI drivers: " + ", ".join(missing) + " need a driver pack (none found)"
                     + ("" if ctx.is_dod and not choices.get("allow_online") else " or the internet")
                     + ". AI runs on what is ready; install them later under AI hardware.")
            if len(missing) == len(plan["todo"]):
                return
        elif resolved == "online" and not online_reachable(ctx):
            ctx.warn("AI drivers: no internet and no driver pack, so nothing was installed now. AI runs on what is "
                     "ready; install the rest later under AI hardware.")
            return
        if not installer.run(resolved):
            ctx.warn("AI drivers: some parts did not install (see above). AI runs on what is ready; try again under "
                     "AI hardware.")

    def _clear_restart_flag(self, ctx, facts) -> None:
        """After a restart the pending flag goes (the boot time is newer than the install)."""
        state = ctx.read_json(STATE, {}) or {}
        if not state.get("restart_needed"):
            return
        boot = _num((ctx.read_file("/proc/stat") or "").split("btime", 1)[-1].split("\n", 1)[0])
        at = (state.get("last_install") or {}).get("at")
        try:
            installed = time.mktime(time.strptime(at, "%Y-%m-%d %H:%M:%S")) if at else 0
        except ValueError:
            installed = 0
        if boot and installed and boot > installed:
            state.pop("restart_needed", None)
            ctx.write_json(STATE, state, mode=0o644)

    # ------------------------------------------------------------------------------------------ actions
    def actions(self):
        return {"scan": self.a_scan, "plan": self.a_plan, "install": self.a_install, "status": self.a_status,
                "import_pack": self.import_pack, "verify_pack": self.a_verify_pack, "mok_enroll": self.mok_enroll,
                "memory_rollback": self.memory_rollback}

    def a_scan(self, ctx, payload):
        return {"ok": True, "values": {"scan": scan(ctx)}}

    def a_plan(self, ctx, payload):
        choices = {**self.choices(ctx), **{k: v for k, v in (payload or {}).items() if k in
                                          ("rocm", "npu", "rocm_source", "nvidia_source", "unified_memory")}}
        return {"ok": True, "values": {"plan": make_plan(ctx, None, choices)}}

    def a_status(self, ctx, payload):
        return {"ok": True, "values": self.status(ctx)}

    def a_install(self, ctx, payload):
        source = (payload or {}).get("source") or "auto"
        if source not in ("auto", "online", "offline"):
            raise SetupError("source is auto, online or offline")
        lines = _quiet(ctx)
        facts = scan(ctx)
        choices = self.choices(ctx)
        ok = Installer(ctx, make_plan(ctx, facts, choices), facts, choices).run(source, payload.get("components"))
        return {"ok": ok, "message": "The AI drivers are installed." if ok else "Some AI drivers did not install.",
                "values": {"lines": lines, "status": self.status(ctx)}}

    def a_verify_pack(self, ctx, payload):
        path = str((payload or {}).get("path") or "")
        if not path.startswith("/"):
            raise SetupError("Give the driver pack's folder (an absolute path).")
        report = verify_pack(ctx.path(path), keys_dir=ctx.path(PACK_KEYS), runner=ctx.runner if ctx.dry_run else None,
                             require_signature=ctx.is_dod and not self.choices(ctx).get("allow_unsigned_packs"),
                             strict=True)
        report.pop("manifest", None)
        return {"ok": report["ok"], "message": "The driver pack is complete and unchanged." if report["ok"] else
                "The driver pack did not pass: " + "; ".join(report["problems"][:4]), "values": {"report": report}}

    def import_pack(self, ctx, payload):
        """Copy a verified driver pack (a USB drive, an AI pack's `drivers` folder) to /var/lib/quorate/driver-packs."""
        path = str((payload or {}).get("path") or "")
        if not path.startswith("/"):
            raise SetupError("Give the driver pack's folder (an absolute path).")
        src = ctx.path(path)
        report = verify_pack(src, keys_dir=ctx.path(PACK_KEYS), runner=ctx.runner if ctx.dry_run else None,
                             require_signature=ctx.is_dod and not self.choices(ctx).get("allow_unsigned_packs"),
                             strict=True)
        if not report["ok"]:
            return {"ok": False, "message": "This driver pack was not imported: " + "; ".join(report["problems"][:4])}
        man = report["manifest"]
        if man.get("base") not in (ctx.base, "any") or man.get("arch") not in (ctx.arch, "any"):
            return {"ok": False, "message": f"This driver pack is for {man.get('base')} {man.get('arch')}, not "
                                           f"{ctx.base} {ctx.arch}."}
        pack_id = re.sub(r"[^A-Za-z0-9._-]", "-", str(man["id"]))[:80]
        dest = f"{PACKS_DIR}/{pack_id}"
        ctx.mkdir(PACKS_DIR, 0o755)
        ctx.mkdir(dest, 0o755)
        ctx.run(["cp", "-a", "--", path + "/.", dest + "/"], timeout=1800)
        if ctx.dry_run:                 # the fake runner copies nothing: the dry root gets the files itself
            import shutil
            shutil.copytree(src, ctx.path(dest), dirs_exist_ok=True)
        again = verify_pack(ctx.path(dest), keys_dir=ctx.path(PACK_KEYS), runner=ctx.runner if ctx.dry_run else None)
        if not again["ok"]:
            raise SetupError("The copy of the driver pack is damaged: " + "; ".join(again["problems"][:3]))
        return {"ok": True, "message": f"Driver pack {man['id']} is on this server ({again['files']} files checked).",
                "values": {"pack": {"id": man["id"], "path": dest}}}

    def mok_enroll(self, ctx, payload):
        """Queue the driver signing key for Secure Boot: a one-time password, shown once, typed on the next boot's
        blue MOK screen. The password goes to mokutil on stdin only."""
        import secrets as _s
        state = ctx.read_json(STATE, {}) or {}
        key = state.get("mok_pending") or next((k for k in ("/etc/pki/akmods/certs/public_key.der",
                                                             "/var/lib/dkms/mok.pub") if ctx.exists(k)), None)
        if not key:
            return {"ok": False, "message": "There is no driver key to enrol on this machine."}
        password = "".join(_s.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
        proc = ctx.run(["mokutil", "--import", key], check=False, input=f"{password}\n{password}\n", timeout=60)
        if proc.returncode != 0:
            return {"ok": False, "message": "mokutil did not take the key: "
                    + " ".join((proc.stderr or proc.stdout or "").split())[:200]}
        state["mok_pending"] = None
        state["mok_queued"] = key
        state["restart_needed"] = True
        ctx.write_json(STATE, state, mode=0o644)
        return {"ok": True, "secret": password, "secret_label": "One-time password for the blue MOK screen",
                "message": "Restart the server with a screen and keyboard attached. On the blue screen choose "
                           "Enroll MOK, Continue, Yes, type this password, then Reboot."}

    def memory_rollback(self, ctx, payload):
        lines = _quiet(ctx)
        if not ctx.exists(TTM_CONF):
            return {"ok": True, "message": "The GPU memory limit is already the kernel's default."}
        ctx.remove(TTM_CONF, backup=True)
        Installer(ctx, {"components": [], "todo": []}, {}, {}).initramfs()
        cfg = ctx.store.config(self.id)
        cfg["unified_memory"] = "kernel"
        ctx.store.save()
        state = ctx.read_json(STATE, {}) or {}
        state["restart_needed"] = True
        ctx.mkdir("/var/lib/quorate/ai-drivers", 0o755)
        ctx.write_json(STATE, state, mode=0o644)
        return {"ok": True, "message": "Back to the kernel's default GPU memory limit after a restart.",
                "values": {"lines": lines}}


# ------------------------------------------------------------------------------------------------------ CLI
def _main(argv: list[str]) -> int:
    """python3 -m quorate.modules.ai_drivers catalog [--base B] [--profile P] [--json]
                                             manifest DIR META.json      (writes DIR/quorate-driver-pack.json)
                                             verify DIR [--keys DIR] [--strict]"""
    import argparse
    import sys
    ap = argparse.ArgumentParser(prog="ai_drivers")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("catalog")
    c.add_argument("--base", default="fedora")
    c.add_argument("--profile", default="amd-halo")
    c.add_argument("--variant", default="")
    m = sub.add_parser("manifest")
    m.add_argument("folder")
    m.add_argument("meta")
    v = sub.add_parser("verify")
    v.add_argument("folder")
    v.add_argument("--keys", default=None)
    v.add_argument("--strict", action="store_true")
    v.add_argument("--require-signature", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "catalog":
        print(json.dumps(catalog_for(args.base, args.profile, args.variant), indent=2))
        return 0
    if args.cmd == "manifest":
        meta = json.loads(Path(args.meta).read_text())
        man = build_manifest(Path(args.folder), meta)
        (Path(args.folder) / MANIFEST).write_text(json.dumps(man, indent=2, sort_keys=True) + "\n")
        (Path(args.folder) / "SHA256SUMS").write_text("".join(f"{f['sha256']}  {f['path']}\n" for f in man["files"]))
        print(f"{MANIFEST}: {len(man['files'])} files")
        return 0
    report = verify_pack(Path(args.folder), keys_dir=Path(args.keys) if args.keys else None, strict=args.strict,
                         require_signature=args.require_signature)
    report.pop("manifest", None)
    print(json.dumps(report, indent=2))
    sys.stdout.flush()
    return 0 if report["ok"] else 1


PROFILE_COMPONENTS = {
    "amd-halo": ["amdgpu", "vulkan", "rocm", "npu-firmware", "npu-driver", "xrt"],
    "amd": ["amdgpu", "vulkan", "rocm"],
    "nvidia": ["nvidia-driver", "nvidia-container-toolkit"],
    "nvidia-gb10": ["nvidia-container-toolkit"],
    "cpu": [],
}


def catalog_for(base: str, profile: str, variant: str = "") -> dict:
    """{component: {packages, repo, licence}} for a base and hardware profile (what a driver pack carries)."""
    out = {}
    for cid in PROFILE_COMPONENTS.get(profile, []):
        cat = CATALOG[cid]
        key = variant if variant and variant in cat["packages"] and variant.startswith(base) else base
        packages = cat["packages"].get(key, [])
        if packages:
            out[cid] = {"packages": packages, "repo": cat["repo"].get(key, ""), "licence": cat["licence"]}
    return out


if __name__ == "__main__":
    import sys as _sys
    raise SystemExit(_main(_sys.argv[1:]))
