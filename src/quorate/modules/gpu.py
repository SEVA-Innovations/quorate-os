"""Graphics and AI hardware: what this machine has and whether its drivers are ready. Installs the NVIDIA driver on
request (quorate-setup nvidia-install); for AMD it only reports ROCm / amdgpu / NPU readiness (the AI stack, S3,
uses it). The media apps get the GPU through the #gpu / #dri lines of their compose files."""

from __future__ import annotations

from quorate.module import Module
from quorate.schema import info, warning

NVIDIA_FEDORA = r"""
set -euo pipefail
fedora=$(rpm -E %fedora)
echo "» Turning on RPM Fusion (free and nonfree) for Fedora ${fedora}"
dnf -y install "https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-${fedora}.noarch.rpm" \
               "https://mirrors.rpmfusion.org/nonfree/fedora/rpmfusion-nonfree-release-${fedora}.noarch.rpm"
echo "» Installing the NVIDIA driver (akmod: rebuilt for every new kernel)"
dnf -y install akmod-nvidia xorg-x11-drv-nvidia-cuda kernel-devel-$(uname -r)
echo "» Building the driver for this kernel (a few minutes)"
akmods --force --kernels "$(uname -r)" || true
echo "» Docker's NVIDIA support (nvidia-container-toolkit)"
curl -fsSL https://nvidia.github.io/libnvidia-container/stable/rpm/nvidia-container-toolkit.repo \
  -o /etc/yum.repos.d/nvidia-container-toolkit.repo
dnf -y install nvidia-container-toolkit
nvidia-ctk runtime configure --runtime=docker
systemctl restart docker
echo "» Installed. Restart the server to load the driver, then press Apply on the Quorate page once more."
"""

# Rocky/Alma 9 and 10, from NVIDIA's driver installation guide (CUDA network repository, open kernel modules built
# by DKMS; EPEL provides DKMS). Not yet run on a real EL machine: see docs/decisions/core.md.
NVIDIA_EL = r"""
set -euo pipefail
el=$(rpm -E %rhel)
arch=$(uname -m); [ "$arch" = aarch64 ] && repoarch=sbsa || repoarch=$arch
echo "» Turning on CRB and EPEL (DKMS comes from EPEL) for EL ${el}"
dnf config-manager --set-enabled crb
dnf -y install epel-release
echo "» Kernel headers for this kernel"
dnf -y install kernel-devel-matched kernel-headers
echo "» NVIDIA's CUDA repository for rhel${el}"
dnf config-manager --add-repo "https://developer.download.nvidia.com/compute/cuda/repos/rhel${el}/${repoarch}/cuda-rhel${el}.repo"
dnf clean expire-cache
echo "» Installing the NVIDIA driver (open kernel modules, built by DKMS for every new kernel)"
if [ "$el" -lt 10 ]; then dnf -y module enable nvidia-driver:open-dkms; fi
dnf -y install nvidia-open
echo "» Docker's NVIDIA support (nvidia-container-toolkit)"
curl -fsSL https://nvidia.github.io/libnvidia-container/stable/rpm/nvidia-container-toolkit.repo \
  -o /etc/yum.repos.d/nvidia-container-toolkit.repo
dnf -y install nvidia-container-toolkit
nvidia-ctk runtime configure --runtime=docker
systemctl restart docker
echo "» Installed. Restart the server to load the driver, then press Apply once more."
"""

SECURE_BOOT_HINT = ("Secure Boot is on. The driver this installs is signed with this server's own key, which the "
                    "firmware has to trust first: after the install, open Cockpit's Terminal and run 'sudo mokutil "
                    "--import {key}', choose a one-time password, restart, and choose 'Enroll MOK' on the blue "
                    "screen. Or switch Secure Boot off in the BIOS.")


def legacy_gpus(hw: dict) -> dict:
    """The Quorate 1 "gpus" status: {"nvidia", "nvidia_driver", "dri", "names"}."""
    gpus = hw.get("gpus") or []
    return {"nvidia": any(g["vendor"] == "nvidia" for g in gpus), "nvidia_driver": bool(hw.get("nvidia_driver")),
            "dri": bool(hw.get("dri")), "names": [f"{g['name']} [{g['id']}]"[:120] for g in gpus]}


class Gpu(Module):
    id = "gpu"
    title = "Graphics and AI hardware"
    summary = "What this machine has for video and AI, and whether its drivers are ready."
    group = "Advanced"
    order = 15

    def secure_boot(self, ctx) -> bool:
        return "enabled" in (ctx.run(["mokutil", "--sb-state"], check=False, timeout=20).stdout or "").lower()

    def readiness(self, ctx) -> dict:
        hw = ctx.hardware
        gpus = hw.get("gpus") or []
        out: dict = {"profile": hw.get("profile"), "machine": hw.get("machine")}
        if any(g["vendor"] == "nvidia" for g in gpus) or hw.get("profile") == "nvidia-gb10":
            toolkit = ctx.which("nvidia-ctk") is not None
            daemon = ctx.read_file("/etc/docker/daemon.json") or ""
            out["nvidia"] = {"driver": bool(hw.get("nvidia_driver")), "container_toolkit": toolkit,
                             "docker_runtime": '"nvidia"' in daemon,
                             "installable": ctx.base in ("fedora", "el") and hw.get("profile") != "nvidia-gb10"}
        amd = [g for g in gpus if g["vendor"] == "amd"]
        if amd:
            kernel = (ctx.run(["uname", "-r"], check=False).stdout or "").strip()
            out["amd"] = {"amdgpu": any(g.get("driver") == "amdgpu" for g in amd), "kfd": bool(hw.get("kfd")),
                          "render_nodes": sorted(p.name for p in ctx.path("/dev/dri").glob("renderD*"))
                          if ctx.path("/dev/dri").is_dir() else [],
                          "gfx": hw.get("gfx"), "rocm": ctx.exists("/opt/rocm") or ctx.which("rocminfo") is not None,
                          "kernel": kernel}
        if hw.get("npu"):
            out["npu"] = {"name": hw.get("npu_name"), "driver": bool(hw.get("npu_driver")),
                          "device": ctx.exists("/dev/accel/accel0")}
        return out

    def schema(self, ctx):
        hw = ctx.hardware
        fields = [info(f"{hw.get('machine')}: profile {hw.get('profile')}, {hw.get('memory_gb')} GB memory"
                       + (" (shared by CPU and GPU)" if hw.get("unified_memory") else ""))]
        ready = self.readiness(ctx)
        nv = ready.get("nvidia")
        if nv and not nv["driver"] and nv["installable"]:
            if self.secure_boot(ctx):
                fields.append(warning("Secure Boot is on: after the driver install the server asks you once, on its "
                                      "own screen, to enrol its driver key (choose Enroll MOK). Without a screen and "
                                      "keyboard on the server, turn Secure Boot off in the BIOS instead."))
            fields.append({"key": "nvidia-install", "type": "action", "label": "Install the NVIDIA driver",
                           "command": ["nvidia-install"], "streamed": True,
                           "help": "From RPM Fusion (Fedora) or NVIDIA's repository (EL); needs the internet and a "
                                   "restart."})
        amd = ready.get("amd")
        if amd:
            fields.append(info("AMD graphics: " + ", ".join(
                f"{k} {'ready' if v else 'missing'}" for k, v in (("amdgpu driver", amd["amdgpu"]),
                                                                ("compute (/dev/kfd)", amd["kfd"]),
                                                                ("ROCm", amd["rocm"])))
                + (f"; {amd['gfx']}" if amd["gfx"] else "")))
        return {"fields": fields}

    def status(self, ctx):
        hw = ctx.hardware
        return {"hardware": hw, "gpus": legacy_gpus(hw), "secure_boot": self.secure_boot(ctx),
                "ready": self.readiness(ctx)}

    def apply(self, ctx, choices):
        hw = ctx.hardware
        ready = self.readiness(ctx)
        ctx.say(f"{hw.get('machine')}: hardware profile {hw.get('profile')}")
        nv = ready.get("nvidia")
        if nv:
            if hw.get("profile") == "nvidia-gb10":
                ctx.detail("NVIDIA GB10: the driver comes with the system (DGX OS or NVIDIA's kernel)")
            elif not nv["driver"]:
                ctx.detail("NVIDIA GPU without its driver: use 'Install the NVIDIA driver'")
            elif not nv["container_toolkit"] or not nv["docker_runtime"]:
                ctx.warn("The NVIDIA driver is in, but Docker cannot use the GPU yet (nvidia-container-toolkit): "
                         "run 'Install the NVIDIA driver' again")
            else:
                ctx.detail("NVIDIA driver and Docker's GPU support are ready: the media apps get the card")
        amd = ready.get("amd")
        if amd:
            missing = [k for k in ("amdgpu", "kfd") if not amd[k]]
            if missing:
                ctx.warn(f"AMD graphics: {' and '.join(missing)} not ready (kernel {amd['kernel']})")
            else:
                ctx.detail(f"AMD graphics ready ({amd['gfx'] or 'no compute target'}; ROCm "
                           f"{'installed' if amd['rocm'] else 'comes with the AI stack'})")
        npu = ready.get("npu")
        if npu:
            ctx.detail(f"NPU ({npu['name']}): {'driver loaded' if npu['driver'] else 'no driver (amdxdna) yet'}")
        if not nv and not amd and hw.get("dri"):
            ctx.detail("Intel/AMD graphics: the media apps get /dev/dri for transcoding")

    def nvidia_install(self, ctx) -> int:
        """The NVIDIA driver and Docker's GPU support (streamed; quorate-setup nvidia-install)."""
        hw = ctx.hardware
        if not any(g["vendor"] == "nvidia" for g in hw.get("gpus") or []):
            ctx.warn("No NVIDIA GPU found in this server.")
            return 1
        if hw.get("profile") == "nvidia-gb10" or ctx.base == "ubuntu-layer":
            ctx.say("This machine's NVIDIA driver comes with its system (DGX OS / NVIDIA's kernel): nothing to "
                    "install.")
            return 0
        if ctx.is_dod:
            ctx.warn("The NVIDIA driver comes from NVIDIA's repository on the internet and is not part of the "
                     "system's own (FIPS-mode) packages: record it in the system's software inventory.")
        key = "/etc/pki/akmods/certs/public_key.der" if ctx.base == "fedora" else "/var/lib/dkms/mok.pub"
        if self.secure_boot(ctx):
            ctx.warn(SECURE_BOOT_HINT.format(key=key))
        script = NVIDIA_FEDORA if ctx.base == "fedora" else NVIDIA_EL
        return ctx.stream(["bash", "-c", script], prefix=None)
