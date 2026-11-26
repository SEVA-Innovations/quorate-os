"""Quorate AI worker for Linux (Fedora, EL, Ubuntu and DGX OS): scan this machine, install its GPU/NPU drivers and
an AI runtime, and join a Quorate so its models are served through the Quorate's single AI endpoint.

  quorate-ai-worker.sh                 runs `setup` (scan, install, join) - it asks for the join code once
  python3 quorate_ai_worker.py scan|plan [--json]
                               install [--offline DIR | --online] [--runtime KIND] [--model NAME] [--yes]
                               join --code-file FILE
                               heartbeat        (quorate-ai-worker.timer, every 30 s)
                               status | leave
  Options before the command: --dry-run --root DIR (tests: nothing runs, files go under DIR), --config FILE (JSON
  with the QUORATE_* values instead of the environment).

What it sets up: the drivers (as the Quorate's ai-drivers module chooses them for this base), the runtime
(Lemonade on AMD with Fedora/Ubuntu, llama.cpp in a container on EL and CPU-only machines, vLLM in a container on
NVIDIA), and nginx in front of it on port 8443 that accepts only the Quorate's AI router (mutual TLS with the
workers' CA the Quorate made). The runtime itself listens on 127.0.0.1 only. Standard library only, Python >= 3.9.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

VERSION = "2.0.0"
CONF = "/etc/quorate-ai-worker"
STATE = "/var/lib/quorate-ai-worker"
NGINX_CONF = "/etc/nginx/conf.d/quorate-ai-worker.conf"
RUNTIME_UNIT = "quorate-ai-runtime.service"
TIMER = "quorate-ai-worker.timer"
FIPS_CIPHERS = "ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES256-GCM-SHA384:" \
               "ECDHE-RSA-AES128-GCM-SHA256"
RUNTIMES = {
    "vllm": {"image": "docker.io/vllm/vllm-openai:v0.34.0", "port": 8000},
    "llama.cpp-vulkan": {"image": "ghcr.io/ggml-org/llama.cpp:server-vulkan-b12723", "port": 8080},
    "llama.cpp-rocm": {"image": "ghcr.io/ggml-org/llama.cpp:server-rocm-b12723", "port": 8080},
    "llama.cpp-cuda": {"image": "ghcr.io/ggml-org/llama.cpp:server-cuda-b12723", "port": 8080},
    "llama.cpp-cpu": {"image": "ghcr.io/ggml-org/llama.cpp:server-b12723", "port": 8080},
    "lemonade": {"version": "11.9.0", "port": 13305},
}
ENV_KEYS = ("SERVER", "JOIN_HOST", "DOMAIN", "CA_SHA256", "DOD", "ALLOW_ONLINE", "FIPS_REQUIRED", "WORKER_PORT",
            "HEARTBEAT", "CA_PEM")


class WorkerError(Exception):
    pass


# --------------------------------------------------------------------------------------------------- the system
class System:
    """Commands and files. dry=True: commands are recorded (answers from `answers`), files go under root."""

    def __init__(self, root: str = "/", dry: bool = False) -> None:
        self.root = Path(root)
        self.dry = dry
        self.commands: list[list[str]] = []
        self.inputs: list[str | None] = []
        self.answers: list[tuple[tuple, tuple]] = []
        self.missing: set[str] = set()

    def path(self, p: str) -> Path:
        return Path(p) if str(self.root) == "/" else self.root / p.lstrip("/")

    def run(self, cmd: list[str], check: bool = False, input: str | None = None, timeout: int = 1800) -> tuple:
        self.commands.append(list(cmd))
        self.inputs.append(input)
        if self.dry:
            for prefix, answer in reversed(self.answers):
                if tuple(cmd[:len(prefix)]) == prefix:
                    rc, out, err = answer(cmd, input) if callable(answer) else answer
                    break
            else:
                rc, out, err = 0, "", ""
        else:
            try:
                p = subprocess.run(cmd, input=input, capture_output=True, text=True, timeout=timeout)
                rc, out, err = p.returncode, p.stdout, p.stderr
            except (OSError, subprocess.SubprocessError) as exc:
                rc, out, err = 127, "", str(exc)
        if check and rc != 0:
            raise WorkerError(f"{' '.join(cmd[:3])} failed: {' / '.join((err or out).strip().splitlines()[-2:])}")
        return rc, out, err

    def stream(self, cmd: list[str]) -> int:
        """Run with its output shown (package installs take a while)."""
        if self.dry:
            return self.run(cmd)[0]
        self.commands.append(list(cmd))
        self.inputs.append(None)
        print("  $ " + " ".join(cmd), flush=True)
        try:
            return subprocess.call(cmd)
        except OSError:
            return 127

    def which(self, name: str) -> str | None:
        if name in self.missing:
            return None
        return f"/usr/bin/{name}" if self.dry else shutil.which(name)

    def read(self, p: str) -> str:
        try:
            return self.path(p).read_text(errors="replace")
        except OSError:
            return ""

    def exists(self, p: str) -> bool:
        return self.path(p).exists()

    def write(self, p: str, text: str | bytes, mode: int = 0o644) -> bool:
        real = self.path(p)
        data = text.encode() if isinstance(text, str) else text
        if real.is_file() and real.read_bytes() == data:
            return False
        real.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(real.parent), prefix=f".{real.name}.")
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, real)
        return True

    def remove(self, p: str) -> None:
        try:
            self.path(p).unlink()
        except OSError:
            pass


def say(text: str) -> None:
    print(f"» {text}", flush=True)


def detail(text: str) -> None:
    print(f"· {text}", flush=True)


def warn(text: str) -> None:
    print(f"! {text}", flush=True)


# ---------------------------------------------------------------------------------------------------- the config
def load_config(path: str | None = None) -> dict:
    """The QUORATE_* values: from the setup file's block (the shell exports them) or a JSON file."""
    if path:
        data = json.loads(Path(path).read_text())
    else:
        data = {k: os.environ.get(f"QUORATE_{k}", "") for k in ENV_KEYS}
    cfg = {k.lower(): str(data.get(k, data.get(k.lower(), "")) or "") for k in ENV_KEYS}
    cfg["dod"] = cfg["dod"] in ("1", "true", "True")
    cfg["allow_online"] = cfg["allow_online"] in ("1", "true", "True")
    cfg["fips_required"] = cfg["fips_required"] in ("1", "true", "True")
    cfg["worker_port"] = int(cfg["worker_port"] or 8443)
    cfg["heartbeat"] = int(cfg["heartbeat"] or 30)
    return cfg


def ca_pin(pem: str) -> str:
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()


# ------------------------------------------------------------------------------------------------------- scan
def os_release(sys_: System) -> dict:
    out = {}
    for line in (sys_.read("/etc/os-release") or sys_.read("/usr/lib/os-release")).splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def family(osr: dict) -> str:
    ids = {osr.get("ID", "").lower(), *osr.get("ID_LIKE", "").lower().split()}
    if ids & {"ubuntu", "debian"}:
        return "ubuntu"
    if ids & {"rhel", "centos", "almalinux", "rocky"}:
        return "el"
    if "fedora" in ids:
        return "fedora"
    return "other"


LSPCI = re.compile(r"^(\S+)\s+(.+?)\s\[(\w{4})\]:\s(.*)\s\[(\w{4}):(\w{4})\]")


def scan(sys_: System) -> dict:
    osr = os_release(sys_)
    _, lspci, _ = sys_.run(["lspci", "-Dnn"])
    gpus, npu = [], None
    for line in lspci.splitlines():
        m = LSPCI.match(line.strip())
        if not m:
            continue
        cls, name, ven, dev = m.group(3), re.sub(r"\s*\(rev \w+\)$", "", m.group(4)), m.group(5), m.group(6)
        ident = f"{ven}:{dev}".lower()
        if cls.lower() in ("0300", "0302", "0380") and ven.lower() in ("1002", "10de"):
            gpus.append({"pci": m.group(1), "id": ident, "vendor": "amd" if ven.lower() == "1002" else "nvidia",
                         "name": name})
        if ident in ("1022:17f0", "1022:1502"):
            npu = {"id": ident, "name": "XDNA 2" if ident.endswith("17f0") else "XDNA"}
    cpu = re.search(r"^model name\s*:\s*(.+)$", sys_.read("/proc/cpuinfo"), re.M)
    mem = re.search(r"^MemTotal:\s+(\d+)", sys_.read("/proc/meminfo"), re.M)
    _, kernel, _ = sys_.run(["uname", "-r"])
    _, arch, _ = sys_.run(["uname", "-m"])
    cpu_model = cpu.group(1).strip() if cpu else ""
    arch = arch.strip() or "x86_64"
    nvidia_loaded = sys_.exists("/proc/driver/nvidia/version")
    gb10 = arch == "aarch64" and any(g["id"] == "10de:2e12" or "GB10" in g["name"] for g in gpus)
    halo = bool(re.search(r"ryzen\s+ai\s+max", cpu_model, re.I)) or any(g["id"] == "1002:1586" for g in gpus)
    if gb10:
        profile = "nvidia-gb10"
    elif halo:
        profile = "amd-halo"
    elif any(g["vendor"] == "nvidia" for g in gpus):
        profile = "nvidia"
    elif any(g["vendor"] == "amd" and not re.search(r"Phoenix|Rembrandt|Raphael|Strix\b|Krackan|Radeon Graphics",
                                                    g["name"]) for g in gpus):
        profile = "amd"
    else:
        profile = "cpu"
    return {"os": {"family": "linux", "distro": family(osr), "id": osr.get("ID", ""),
                   "version": osr.get("VERSION_ID", ""), "name": osr.get("PRETTY_NAME", ""),
                   "dgx": sys_.exists("/etc/dgx-release")},
            "kernel": kernel.strip(), "arch": arch, "profile": profile, "cpu": cpu_model,
            "memory_gb": round(int(mem.group(1)) / 1024 ** 2, 1) if mem else 0, "gpus": gpus, "npu": npu,
            "drivers": {"amdgpu": sys_.exists("/sys/module/amdgpu"), "kfd": sys_.exists("/dev/kfd"),
                        "nvidia": nvidia_loaded, "amdxdna": sys_.exists("/sys/bus/pci/drivers/amdxdna"),
                        "nvidia_toolkit": sys_.which("nvidia-ctk") is not None},
            "fips": sys_.read("/proc/sys/crypto/fips_enabled").strip() == "1",
            "secure_boot": "enabled" in sys_.run(["mokutil", "--sb-state"])[1].lower(),
            "containers": "docker" if sys_.which("docker") else ("podman" if sys_.which("podman") else "")}


# ------------------------------------------------------------------------------------------------------- plan
def plan(facts: dict, runtime: str = "", model: str = "") -> dict:
    """Drivers, runtime and front for this machine (mirrors the Quorate's ai-drivers catalog per base)."""
    distro, profile = facts["os"]["distro"], facts["profile"]
    drv = facts["drivers"]
    steps: list[dict] = []
    if distro not in ("fedora", "el", "ubuntu"):
        raise WorkerError(f"{facts['os'].get('name') or 'This Linux'} is not supported: use Fedora, EL 9/10 or Ubuntu.")
    if profile in ("amd-halo", "amd"):
        if distro == "fedora":
            steps.append({"id": "amd", "packages": ["amd-gpu-firmware", "mesa-vulkan-drivers", "vulkan-loader",
                                                    "rocm-hip", "rocm-runtime", "rocminfo", "rocblas", "hipblas"]})
        elif distro == "el":
            steps.append({"id": "amd", "repo": "epel", "packages": ["amd-gpu-firmware", "mesa-vulkan-drivers",
                                                                     "vulkan-loader", "rocm-hip", "rocm-runtime",
                                                                     "rocminfo", "rocblas", "hipblas"]})
        else:
            steps.append({"id": "amd", "packages": ["mesa-vulkan-drivers", "libvulkan1"]})
        if facts.get("npu") and distro == "ubuntu":
            steps.append({"id": "npu", "repo": "lemonade-ppa", "packages": ["libxrt-npu2", "amdxdna-dkms"]})
        elif facts.get("npu") and distro == "fedora" and not drv.get("amdxdna"):
            steps.append({"id": "npu", "packages": [], "note": "amdxdna is in Fedora's kernel; XRT comes from the "
                                                              "Quorate's driver pack"})
    if profile in ("nvidia", "nvidia-gb10") and not drv.get("nvidia"):
        if facts["os"].get("dgx") or profile == "nvidia-gb10":
            steps.append({"id": "nvidia", "packages": [], "note": "DGX OS / NVIDIA's kernel carries the driver"})
        elif distro == "fedora":
            steps.append({"id": "nvidia", "repo": "rpmfusion", "packages": ["akmod-nvidia", "xorg-x11-drv-nvidia-cuda"]})
        elif distro == "el":
            steps.append({"id": "nvidia", "repo": "almalinux-nvidia",
                          "packages": ["nvidia-open-kmod", "nvidia-driver", "nvidia-driver-cuda"]})
        else:
            steps.append({"id": "nvidia", "packages": [], "command": ["ubuntu-drivers", "install", "--gpgpu"]})
    if profile in ("nvidia", "nvidia-gb10") and not drv.get("nvidia_toolkit"):
        steps.append({"id": "nvidia-toolkit", "repo": "nvidia-ctk", "packages": ["nvidia-container-toolkit"]})
    if not runtime:
        if profile in ("nvidia", "nvidia-gb10"):
            runtime = "vllm"
        elif profile in ("amd-halo", "amd"):
            runtime = "lemonade" if distro in ("fedora", "ubuntu") else "llama.cpp-vulkan"
        else:
            runtime = "llama.cpp-cpu"
    if runtime not in RUNTIMES:
        raise WorkerError(f"Unknown runtime {runtime!r} (choose {', '.join(RUNTIMES)})")
    rt = {"kind": runtime, **RUNTIMES[runtime], "model": model}
    if runtime == "lemonade":
        rt["packages"] = ["lemonade-server"]
        rt["repo"] = "lemonade-ppa" if distro == "ubuntu" else ("fedora" if distro == "fedora" else "github")
    else:
        rt["container"] = facts.get("containers") or "podman"
        if not facts.get("containers"):
            steps.append({"id": "containers", "packages": ["podman"] if distro != "ubuntu" else ["docker.io"]})
    steps.append({"id": "front", "packages": ["nginx"]})
    return {"profile": profile, "distro": distro, "steps": steps, "runtime": rt}


# -------------------------------------------------------------------------------------------------- install
def install(sys_: System, facts: dict, the_plan: dict, cfg: dict, offline: str | None = None) -> None:
    distro = the_plan["distro"]
    online = offline is None
    if online and not cfg.get("allow_online", True):
        raise WorkerError("This Quorate does not allow downloads from the internet: run the setup with the driver "
                          "pack (--offline /path/to/pack, or from the USB drive the Control Center wrote).")
    if offline:
        verify_pack(Path(offline))
    for step in the_plan["steps"]:
        pkgs = step.get("packages") or []
        if step.get("note"):
            detail(f"{step['id']}: {step['note']}")
        if step.get("command") and online:
            say(f"{step['id']}: {' '.join(step['command'])}")
            sys_.stream(step["command"])
        if not pkgs:
            continue
        say(f"Installing {step['id']}: {' '.join(pkgs)}")
        if online:
            add_repo(sys_, distro, step.get("repo", ""))
        if package_install(sys_, distro, pkgs, offline) != 0:
            raise WorkerError(f"{step['id']}: the package install failed (see above)")
    rt = the_plan["runtime"]
    if rt.get("packages"):
        say(f"Installing the runtime: {rt['kind']}")
        if online:
            add_repo(sys_, distro, rt.get("repo", ""))
        if package_install(sys_, distro, rt["packages"], offline) != 0:
            raise WorkerError("the runtime did not install (see above)")
    groups(sys_)
    runtime_service(sys_, facts, rt, offline)


def verify_pack(folder: Path) -> None:
    """The driver pack's manifest checks (the same rules as the Quorate's): every file's size and SHA-256."""
    try:
        man = json.loads((folder / "quorate-driver-pack.json").read_text())
    except (OSError, ValueError):
        raise WorkerError(f"{folder} is not a Quorate driver pack (no quorate-driver-pack.json)") from None
    bad = []
    for entry in man.get("files") or []:
        rel = str(entry.get("path", ""))
        if not rel or rel.startswith("/") or ".." in Path(rel).parts:
            bad.append(rel)
            continue
        p = folder / rel
        if not p.is_file() or p.stat().st_size != entry.get("size") or \
                hashlib.sha256(p.read_bytes()).hexdigest() != entry.get("sha256"):
            bad.append(rel)
    if bad:
        raise WorkerError("The driver pack is damaged or changed: " + ", ".join(bad[:4]))
    detail(f"Driver pack {man.get('id')}: {len(man.get('files') or [])} files checked")


def check_pack_rpms(sys_: System, folder: Path) -> bool:
    """The manifest's keys/*.asc check every RPM it lists (rpmkeys with a throw-away --dbpath/_keyringpath, a
    signature required); WorkerError when one does not pass. False when the pack has no keys."""
    import shutil
    import tempfile
    try:
        man = json.loads((Path(folder) / "quorate-driver-pack.json").read_text())
    except (OSError, ValueError):
        man = {}
    listed = [str(e.get("path") or "") for e in man.get("files") or [] if isinstance(e, dict)]
    ok = [r for r in listed if r and not r.startswith("/") and ".." not in Path(r).parts]
    keys = [r for r in ok if r.startswith("keys/") and r.endswith(".asc")]
    rpms = [r for r in ok if r.startswith("rpms/") and r.endswith(".rpm")]
    if not keys:
        return False
    tmp = tempfile.mkdtemp(prefix="quorate-pack-keys-")
    opts = ["--dbpath", tmp, "--define", f"_keyringpath {tmp}/pubkeys"]
    try:
        for key in keys:
            if sys_.run(["rpmkeys", *opts, "--import", str(Path(folder) / key)])[0] != 0:
                raise WorkerError(f"The driver pack's key {key} could not be read.")
        for rpm in rpms:
            if sys_.run(["rpmkeys", *opts, "--define", "_pkgverify_level signature", "--checksig",
                         str(Path(folder) / rpm)])[0] != 0:
                raise WorkerError(f"{rpm} is not signed by the driver pack's keys (or was changed).")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return True


def add_repo(sys_: System, distro: str, repo: str) -> None:
    if not repo or repo in ("fedora", "system"):
        return
    if repo == "epel" and not sys_.exists("/etc/yum.repos.d/epel.repo"):
        sys_.run(["dnf", "config-manager", "--set-enabled", "crb"])
        sys_.run(["dnf", "-y", "install", "epel-release"], check=True)
    elif repo == "rpmfusion" and not sys_.exists("/etc/yum.repos.d/rpmfusion-nonfree.repo"):
        rel = os_release(sys_).get("VERSION_ID", "")
        sys_.run(["dnf", "-y", "install",
                  f"https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-{rel}.noarch.rpm",
                  f"https://mirrors.rpmfusion.org/nonfree/fedora/rpmfusion-nonfree-release-{rel}.noarch.rpm"],
                 check=True)
    elif repo == "almalinux-nvidia":
        sys_.run(["dnf", "-y", "install", "almalinux-release-nvidia-driver"], check=True)
    elif repo == "nvidia-ctk":
        if distro == "ubuntu":
            key = "/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg"
            _, gpg, _ = sys_.run(["curl", "-fsSL", "https://nvidia.github.io/libnvidia-container/gpgkey"], check=True)
            sys_.run(["gpg", "--dearmor", "-o", key, "--yes"], input=gpg, check=True)
            sys_.write("/etc/apt/sources.list.d/nvidia-container-toolkit.list",
                       f"deb [signed-by={key}] https://nvidia.github.io/libnvidia-container/stable/deb/$(ARCH) /\n")
            sys_.run(["apt-get", "update"])
        else:
            sys_.write("/etc/yum.repos.d/nvidia-container-toolkit.repo",
                       "[nvidia-container-toolkit]\nname=NVIDIA Container Toolkit\n"
                       "baseurl=https://nvidia.github.io/libnvidia-container/stable/rpm/$basearch\nrepo_gpgcheck=1\n"
                       "gpgcheck=0\nenabled=1\ngpgkey=https://nvidia.github.io/libnvidia-container/gpgkey\n")
    elif repo == "lemonade-ppa":
        sys_.run(["add-apt-repository", "-y", "ppa:lemonade-team/stable"], check=True)
        sys_.run(["apt-get", "update"])
    elif repo == "github":
        raise WorkerError("Lemonade is not packaged for EL: use --runtime llama.cpp-vulkan (the default on EL)")


def package_install(sys_: System, distro: str, pkgs: list[str], offline: str | None) -> int:
    if distro == "ubuntu":
        if offline:
            debs = Path(offline) / "debs"
            sys_.write("/etc/apt/sources.list.d/quorate-driver-pack.list", f"deb [trusted=yes] file:{debs} ./\n")
            sys_.run(["apt-get", "update"])
        return sys_.stream(["apt-get", "install", "-y", *pkgs])
    if offline:
        # R1-006: the pack's keys never go into this machine's RPM keyring; the keys the pack's manifest lists check
        # its RPMs in a keyring of their own that is thrown away, then dnf installs from the pack alone
        gpgcheck = "0" if check_pack_rpms(sys_, Path(offline)) else "1"
        return sys_.stream(["dnf", "-y", "--disablerepo=*", f"--repofrompath=quorate-driver-pack,file://{offline}/rpms",
                            "--enablerepo=quorate-driver-pack", f"--setopt=quorate-driver-pack.gpgcheck={gpgcheck}",
                            "install", *pkgs])
    return sys_.stream(["dnf", "-y", "install", *pkgs])


def groups(sys_: System) -> None:
    for user in ("lemonade",):
        if sys_.run(["id", user])[0] == 0:
            sys_.run(["usermod", "-aG", "render,video", user])
    sys_.write("/etc/security/limits.d/90-quorate-npu.conf",
               "# Quorate AI worker: the NPU's apps lock the memory they share with it.\n@render  -  memlock  unlimited\n")


def runtime_service(sys_: System, facts: dict, rt: dict, offline: str | None) -> None:
    kind = rt["kind"]
    if kind == "lemonade":
        sys_.run(["lemonade", "config", "set", "host=127.0.0.1"])
        sys_.run(["lemonade", "config", "set", "broadcast=false"])        # no LAN announcements (CIPHER does the same)
        sys_.run(["systemctl", "enable", "--now", "lemond.service"])
        detail(f"Lemonade Server on 127.0.0.1:{rt['port']}")
        return
    engine = rt.get("container") or "podman"
    gpu: list[str] = []
    if kind in ("vllm", "llama.cpp-cuda"):
        gpu = ["--gpus", "all"] if engine == "docker" else ["--device", "nvidia.com/gpu=all"]
        if engine == "podman":
            sys_.run(["nvidia-ctk", "cdi", "generate", "--output=/etc/cdi/nvidia.yaml"])
    elif kind in ("llama.cpp-vulkan", "llama.cpp-rocm"):
        gpu = ["--device", "/dev/dri"] + (["--device", "/dev/kfd"] if kind.endswith("rocm") else []) + \
            ["--group-add", "keep-groups" if engine == "podman" else "video"]
    if offline:
        for tar in sorted((Path(offline) / "images").glob("*.tar")) if (Path(offline) / "images").is_dir() else []:
            sys_.run([engine, "load", "-i", str(tar)])
    port = rt["port"]
    model = rt.get("model") or ""
    if kind == "vllm":
        args = ["--model", model or "MODEL", "--host", "0.0.0.0", "--port", str(port)]
    else:
        args = ["--host", "0.0.0.0", "--port", str(port), "--models-dir", "/models"] + (["-m", model] if model else [])
    sys_.path(f"{STATE}/models").mkdir(parents=True, exist_ok=True)
    cmd = [f"/usr/bin/{engine}", "run", "--rm", "--name", "quorate-ai-runtime", "-p", f"127.0.0.1:{port}:{port}",
           "--ulimit", "memlock=-1", *gpu, "-v", f"{STATE}/models:/models:Z", rt["image"], *args]
    unit = ("[Unit]\nDescription=Quorate AI worker runtime (" + kind + ")\nAfter=network-online.target\n\n[Service]\n"
            f"ExecStartPre=-/usr/bin/{engine} rm -f quorate-ai-runtime\nExecStart=" + " ".join(cmd) +
            f"\nExecStop=/usr/bin/{engine} stop quorate-ai-runtime\nRestart=on-failure\n\n[Install]\n"
            "WantedBy=multi-user.target\n")
    sys_.write(f"/etc/systemd/system/{RUNTIME_UNIT}", unit)
    sys_.run(["systemctl", "daemon-reload"])
    if kind == "vllm" and not model:
        detail("vLLM starts once a model is chosen for this device (the Quorate's AI page, or --model)")
        sys_.run(["systemctl", "enable", RUNTIME_UNIT])
    else:
        sys_.run(["systemctl", "enable", "--now", RUNTIME_UNIT])
    detail(f"{kind} ({rt['image']}) on 127.0.0.1:{port}")


# ------------------------------------------------------------------------------------------------------ HTTPS
class PinnedConnection(http.client.HTTPSConnection):
    """HTTPS to the Quorate's address with the join host's name (SNI and the certificate check), so no DNS is
    needed, trusting only the Quorate's own CA."""

    def __init__(self, address: str, host: str, cafile: str, dod: bool, timeout: float = 30) -> None:
        ctx = ssl.create_default_context(cafile=cafile)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        if dod:
            ctx.set_ciphers(FIPS_CIPHERS)
        super().__init__(host, 443, timeout=timeout, context=ctx)
        self._address = address
        self._ctx = ctx

    def connect(self) -> None:
        sock = socket.create_connection((self._address, 443), self.timeout)
        self.sock = self._ctx.wrap_socket(sock, server_hostname=self.host)


def https_json(cfg: dict, cafile: str, method: str, path: str, body: dict | None = None, token: str | None = None,
               opener: Any = None) -> tuple[int, dict]:
    """(status, JSON) from the Quorate's join service. `opener` replaces the network in tests."""
    data = json.dumps(body or {}).encode()
    headers = {"Content-Type": "application/json", "User-Agent": f"quorate-ai-worker/{VERSION}"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if opener is not None:
        return opener(method, path, body or {}, headers)
    conn = PinnedConnection(cfg["server"], cfg["join_host"], cafile, cfg.get("dod", False))
    try:
        conn.request(method, path, body=data if method == "POST" else None, headers=headers)
        resp = conn.getresponse()
        raw = resp.read(1 << 20)
        try:
            return resp.status, json.loads(raw or b"{}")
        except ValueError:
            return resp.status, {"error": raw[:200].decode(errors="replace")}
    except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
        raise WorkerError(f"Could not reach the Quorate at {cfg['server']} ({exc})") from None
    finally:
        conn.close()


# ------------------------------------------------------------------------------------------------------- join
def trust(sys_: System, cfg: dict) -> str:
    """Write the Quorate's CA (from the setup file) and check it against the fingerprint the setup carries."""
    pem = cfg.get("ca_pem", "").strip()
    if not pem or not cfg.get("ca_sha256"):
        raise WorkerError("This setup file has no Quorate in it: download it again from the Control Center.")
    if ca_pin(pem + "\n") != cfg["ca_sha256"].lower():
        raise WorkerError("The Quorate certificate in this setup does not match its fingerprint: download it again.")
    path = f"{CONF}/quorate-ca.crt"
    sys_.path(CONF).mkdir(parents=True, exist_ok=True)
    os.chmod(sys_.path(CONF), 0o700)
    sys_.write(path, pem + "\n", 0o644)
    return str(sys_.path(path))


def join_quorate(sys_: System, cfg: dict, facts: dict, the_plan: dict, code: str, name: str = "",
                 opener: Any = None) -> dict:
    if cfg.get("fips_required") and not facts.get("fips"):
        raise WorkerError("This Quorate takes AI devices in FIPS mode only: turn FIPS mode on (fips-mode-setup "
                          "--enable, then restart) and run the setup again.")
    cafile = trust(sys_, cfg)
    key, csr = f"{CONF}/worker.key", f"{CONF}/worker.csr"
    say("Making this device's key (ECDSA P-256) and certificate request")
    sys_.run(["openssl", "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out",
              str(sys_.path(key))], check=True)
    if sys_.exists(key):
        os.chmod(sys_.path(key), 0o600)
    sys_.run(["openssl", "req", "-new", "-key", str(sys_.path(key)), "-subj", "/O=Quorate/CN=ai-worker", "-out",
              str(sys_.path(csr))], check=True)
    csr_pem = sys_.read(csr) or ("-----BEGIN CERTIFICATE REQUEST-----\n(dry run)\n"
                                 "-----END CERTIFICATE REQUEST-----\n" if sys_.dry else "")
    rt = the_plan["runtime"]
    body = {"code": code, "name": name or socket.gethostname(), "csr": csr_pem, "fips": facts.get("fips", False),
            "os": facts["os"], "port": cfg["worker_port"],
            "hardware": {k: facts.get(k) for k in ("profile", "cpu", "memory_gb", "gpus", "npu", "arch", "kernel")},
            "runtime": {"kind": rt["kind"], "port": rt["port"], "models": runtime_models(rt["port"], sys_)}}
    say(f"Joining the Quorate at {cfg['join_host']} ({cfg['server']})")
    status, answer = https_json(cfg, cafile, "POST", "/v1/join", body, opener=opener)
    if status != 200:
        raise WorkerError(answer.get("error") or f"The Quorate said no (HTTP {status}).")
    sys_.write(f"{CONF}/worker.crt", answer["certificate"], 0o644)
    sys_.write(f"{CONF}/workers-ca.crt", answer["worker_ca"], 0o644)
    me = {"worker_id": answer["worker_id"], "server_name": answer["server_name"], "token": answer["token"],
          "router_name": answer["router_name"], "heartbeat_url": answer["heartbeat_url"],
          "heartbeat_seconds": answer.get("heartbeat_seconds", 30), "runtime": rt, "config": {
              k: cfg[k] for k in ("server", "join_host", "domain", "ca_sha256", "dod", "worker_port")}}
    sys_.write(f"{CONF}/worker.json", json.dumps(me, indent=2) + "\n", 0o600)
    front(sys_, me, the_plan["distro"])
    units(sys_)
    detail(f"Joined as {answer['worker_id']} ({answer['server_name']})")
    return me


def runtime_models(port: int, sys_: System) -> list[str]:
    if sys_.dry:
        return []
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/models", timeout=5) as resp:   # noqa: S310
            data = json.loads(resp.read(1 << 20))
        return [m.get("id") for m in data.get("data", []) if isinstance(m, dict) and m.get("id")][:64]
    except (OSError, ValueError):
        return []


def nginx_conf(me: dict) -> str:
    """nginx in front of the runtime: TLS with this device's certificate, and only the Quorate's AI router (a client
    certificate from the workers' CA with its name) gets through."""
    port = int(me["config"]["worker_port"])
    rt_port = int(me["runtime"]["port"])
    router = re.escape(me["router_name"])
    dod = me["config"].get("dod")
    ciphers = FIPS_CIPHERS if dod else ("ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-ECDSA-AES256-GCM-SHA384:"
                                        "ECDHE-ECDSA-CHACHA20-POLY1305")
    curves = "secp384r1:prime256v1" if dod else "X25519:prime256v1:secp384r1"
    return f"""# Made by the Quorate AI worker setup: the Quorate's AI router reaches this device's runtime here.
map $ssl_client_s_dn $quorate_router {{
    default 0;
    "~CN={router}(,|$)" 1;
}}
server {{
    listen {port} ssl;
    listen [::]:{port} ssl;
    server_name {me['server_name']};
    ssl_certificate {CONF}/worker.crt;
    ssl_certificate_key {CONF}/worker.key;
    ssl_client_certificate {CONF}/workers-ca.crt;
    ssl_verify_client on;
    ssl_verify_depth 1;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers {ciphers};
    ssl_ecdh_curve {curves};
    ssl_prefer_server_ciphers on;
    ssl_session_tickets off;
    client_max_body_size 64m;
    if ($quorate_router = 0) {{ return 403; }}
    location = /quorate/health {{
        default_type application/json;
        alias {STATE}/health.json;
    }}
    location / {{
        proxy_pass http://127.0.0.1:{rt_port};
        proxy_http_version 1.1;
        proxy_buffering off;
        proxy_read_timeout 3600s;
        proxy_set_header Host 127.0.0.1;
    }}
}}
"""


def front(sys_: System, me: dict, distro: str) -> None:
    say(f"nginx on port {me['config']['worker_port']}: only the Quorate's AI router gets through (mutual TLS)")
    sys_.write(NGINX_CONF, nginx_conf(me))
    if distro in ("fedora", "el"):
        sys_.run(["setsebool", "-P", "httpd_can_network_connect", "1"])
        sys_.run(["semanage", "port", "-a", "-t", "http_port_t", "-p", "tcp", str(me["config"]["worker_port"])])
        if sys_.which("firewall-cmd"):
            rule = (f"rule family=ipv4 source address={me['config']['server']}/32 port port="
                    f"{me['config']['worker_port']} protocol=tcp accept")
            sys_.run(["firewall-cmd", "--permanent", f"--add-rich-rule={rule}"])
            sys_.run(["firewall-cmd", "--reload"])
    elif sys_.which("ufw") and "active" in sys_.run(["ufw", "status"])[1]:
        sys_.run(["ufw", "allow", "from", me["config"]["server"], "to", "any", "port", str(me["config"]["worker_port"]),
                  "proto", "tcp"])
    rc, _, err = sys_.run(["nginx", "-t"])
    if rc != 0:
        raise WorkerError(f"nginx did not take the setup: {err.strip()[-200:]}")
    sys_.run(["systemctl", "enable", "--now", "nginx"])
    sys_.run(["systemctl", "reload", "nginx"])


def units(sys_: System) -> None:
    agent = "/usr/local/lib/quorate-ai-worker/quorate_ai_worker.py"
    sys_.path(agent).parent.mkdir(parents=True, exist_ok=True)
    try:
        sys_.write(agent, Path(__file__).read_bytes(), 0o755)
    except OSError:
        pass
    sys_.write("/etc/systemd/system/quorate-ai-worker.service",
               "[Unit]\nDescription=Quorate AI worker: report to the Quorate\nAfter=network-online.target\n\n"
               f"[Service]\nType=oneshot\nExecStart=/usr/bin/python3 -I {agent} heartbeat\n")
    sys_.write(f"/etc/systemd/system/{TIMER}",
               "[Unit]\nDescription=Quorate AI worker: report to the Quorate every 30 seconds\n\n[Timer]\n"
               "OnBootSec=20s\nOnUnitActiveSec=30s\nAccuracySec=5s\n\n[Install]\nWantedBy=timers.target\n")
    sys_.run(["systemctl", "daemon-reload"])
    sys_.run(["systemctl", "enable", "--now", TIMER])


# -------------------------------------------------------------------------------------------- heartbeat, leave
def read_me(sys_: System) -> dict:
    try:
        return json.loads(sys_.read(f"{CONF}/worker.json"))
    except ValueError:
        raise WorkerError("This device has not joined a Quorate (run the setup).") from None


def heartbeat(sys_: System, opener: Any = None) -> int:
    me = read_me(sys_)
    rt = me["runtime"]
    models = runtime_models(rt["port"], sys_)
    state = "ready" if models else ("no-model" if not rt.get("model") and rt["kind"] == "vllm" else "starting")
    health = {"ok": True, "state": state, "worker_id": me["worker_id"], "runtime": rt["kind"], "models": models,
              "at": int(time.time()), "version": VERSION}
    sys_.path(STATE).mkdir(parents=True, exist_ok=True)
    sys_.write(f"{STATE}/health.json", json.dumps(health) + "\n", 0o644)
    cfg = {**me["config"]}
    body = {"state": state, "runtime": {"kind": rt["kind"], "port": rt["port"], "models": models},
            "load": load(sys_)}
    try:
        status, answer = https_json(cfg, str(sys_.path(f"{CONF}/quorate-ca.crt")), "POST", me["heartbeat_url"], body,
                                    token=me["token"], opener=opener)
    except WorkerError as exc:
        warn(str(exc))
        return 1
    if status == 410:
        warn("The Quorate removed this AI device: it stops serving.")
        stop_serving(sys_)
        return 0
    if status != 200:
        warn(answer.get("error") or f"HTTP {status}")
        return 1
    if answer.get("renew"):
        renew(sys_, me, opener)
    return 0


def load(sys_: System) -> dict:
    parts = sys_.read("/proc/loadavg").split()
    return {"load1": float(parts[0])} if parts else {}


def renew(sys_: System, me: dict, opener: Any = None) -> None:
    key, csr = f"{CONF}/worker.key", f"{CONF}/worker.csr"
    sys_.run(["openssl", "req", "-new", "-key", str(sys_.path(key)), "-subj", "/O=Quorate/CN=ai-worker", "-out",
              str(sys_.path(csr))])
    status, answer = https_json(me["config"], str(sys_.path(f"{CONF}/quorate-ca.crt")), "POST",
                                f"/v1/workers/{me['worker_id']}/renew", {"csr": sys_.read(csr)}, token=me["token"],
                                opener=opener)
    if status == 200 and answer.get("certificate"):
        sys_.write(f"{CONF}/worker.crt", answer["certificate"], 0o644)
        sys_.run(["systemctl", "reload", "nginx"])
        detail("Certificate renewed")


def stop_serving(sys_: System) -> None:
    sys_.remove(NGINX_CONF)
    sys_.run(["systemctl", "reload", "nginx"])
    sys_.run(["systemctl", "disable", "--now", TIMER])
    sys_.remove(f"{CONF}/worker.json")


def leave(sys_: System, opener: Any = None) -> int:
    me = read_me(sys_)
    status, _ = https_json(me["config"], str(sys_.path(f"{CONF}/quorate-ca.crt")), "POST",
                           f"/v1/workers/{me['worker_id']}/leave", {}, token=me["token"], opener=opener)
    stop_serving(sys_)
    say("This device left the Quorate" + ("" if status == 200 else " (the Quorate did not answer; remove it there)"))
    return 0


# -------------------------------------------------------------------------------------------------------- main
def read_code(path: str | None) -> str:
    if path:
        return Path(path).read_text().strip()
    if os.environ.get("QUORATE_JOIN_CODE"):
        return os.environ["QUORATE_JOIN_CODE"].strip()
    if sys.stdin.isatty():
        import getpass
        return getpass.getpass("Join code (from the Control Center: AI hardware > Add an AI device): ").strip()
    raise WorkerError("No join code: give --code-file, or run the setup in a terminal.")


def main(argv: list[str] | None = None, *, system: System | None = None, opener: Any = None) -> int:
    ap = argparse.ArgumentParser(prog="quorate-ai-worker", description="Quorate AI worker (Linux)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--root", default="/")
    ap.add_argument("--config", default=None)
    ap.add_argument("command", choices=["setup", "scan", "plan", "install", "join", "heartbeat", "status", "leave"])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--offline", default=None, help="a Quorate driver pack folder")
    ap.add_argument("--online", action="store_true")
    ap.add_argument("--runtime", default="")
    ap.add_argument("--model", default="")
    ap.add_argument("--name", default="")
    ap.add_argument("--code-file", default=None)
    ap.add_argument("--yes", action="store_true")
    args = ap.parse_args(argv)
    sys_ = system or System(args.root, args.dry_run)
    if not sys_.dry and os.geteuid() != 0 and args.command not in ("scan", "plan", "status"):
        print("Run it as root (sudo).", file=sys.stderr)
        return 2
    try:
        cfg = load_config(args.config)
        if args.command == "heartbeat":
            return heartbeat(sys_, opener)
        if args.command == "leave":
            return leave(sys_, opener)
        if args.command == "status":
            me = read_me(sys_)
            print(json.dumps({k: me.get(k) for k in ("worker_id", "server_name", "runtime")}, indent=2))
            print(sys_.read(f"{STATE}/health.json"))
            return 0
        facts = scan(sys_)
        if args.command == "scan":
            print(json.dumps(facts, indent=2) if args.json else
                  f"{facts['cpu'] or 'This machine'}: profile {facts['profile']}, {facts['memory_gb']} GB, "
                  f"{facts['os']['name']}, {len(facts['gpus'])} GPU(s){', NPU' if facts['npu'] else ''}")
            return 0
        offline = args.offline
        if offline is None and not args.online:
            here = Path(os.environ.get("QUORATE_SETUP_DIR", "."))
            found = sorted(here.glob("driver-pack-*/quorate-driver-pack.json"))
            if found:
                offline = str(found[0].parent)
            elif not cfg.get("allow_online"):
                offline = ""
        the_plan = plan(facts, args.runtime, args.model)
        if args.command == "plan":
            print(json.dumps(the_plan, indent=2))
            return 0
        say(f"This machine: {facts['cpu'] or facts['arch']}, {facts['os']['name']} - profile {facts['profile']}, "
            f"runtime {the_plan['runtime']['kind']}")
        if args.command in ("setup", "install"):
            if offline == "":
                raise WorkerError("This Quorate does not allow downloads from the internet and no driver pack was "
                                  "found: put the USB drive's driver pack next to this setup (or use --offline DIR).")
            install(sys_, facts, the_plan, cfg, offline or None)
        if args.command in ("setup", "join"):
            code = read_code(args.code_file)
            join_quorate(sys_, cfg, facts, the_plan, code, args.name, opener=opener)
            heartbeat(sys_, opener)
            say("Done: this device serves AI for the Quorate. Its models show up on the Quorate's AI page.")
        return 0
    except WorkerError as exc:
        warn(str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
