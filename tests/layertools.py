"""Helpers for the Quorate layer's tests (tests/test_layer_*.py): a fake DGX OS 7 machine in a temporary folder and
a FakeRunner that answers like it (apt, dpkg, Docker, ss, ufw, systemd), with an optional existing CIPHER kit.

GUESSES, until a sample is read on a real DGX Spark (nothing is ever run on Jim's GB10): the DGX_* lines of
/etc/dgx-release and the DMI names. Ubuntu's os-release lines are the real 24.04 ones.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "src", ROOT / "src" / "layer"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from quorate.runner import FakeRunner  # noqa: E402
from quorate_layer.host import Host  # noqa: E402

UBUNTU_2404 = """PRETTY_NAME="Ubuntu 24.04.3 LTS"
NAME="Ubuntu"
VERSION_ID="24.04"
VERSION="24.04.3 LTS (Noble Numbat)"
VERSION_CODENAME=noble
ID=ubuntu
ID_LIKE=debian
HOME_URL="https://www.ubuntu.com/"
UBUNTU_CODENAME=noble
"""
DGX_RELEASE = """DGX_NAME="DGX Spark"
DGX_PRETTY_NAME="NVIDIA DGX Spark"
DGX_SWBUILD_DATE="2026-10-30-12-00-00"
DGX_SWBUILD_VERSION="7.4.0"
DGX_COMMIT_ID="0000000"
DGX_PLATFORM="DGX Server for DGX Spark"
"""
CIPHER_COMPOSE = """name: cipher
services:
  cipher-api:
    image: cipher-api:0.20.1
  cipher-proxy:
    image: caddy:2
    ports:
      - "${CIPHER_HTTP_PORT:-80}:80"
"""
CIPHER_ENV = "# CIPHER settings\nPOSTGRES_PASSWORD=not-a-real-one\nCIPHER_GPU=nvidia\nGOPRO_RTMP_BIND=127.0.0.1\n"
CIPHER_DIR = "/home/sevadev/cipher"
BASE_INSTALLED = {"ufw", "python3", "iproute2", "pciutils", "curl", "docker-ce", "nvidia-container-toolkit"}


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel.lstrip("/")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def dgx_root(root: Path, *, dgx: bool = True, product: str = "NVIDIA DGX Spark", vendor: str = "NVIDIA",
             os_release: str = UBUNTU_2404, kernel: str = "7.0.0-1026-nvidia") -> Path:
    write(root, "etc/os-release", os_release)
    if dgx:
        write(root, "etc/dgx-release", DGX_RELEASE)
    write(root, "sys/class/dmi/id/sys_vendor", vendor + "\n")
    write(root, "sys/class/dmi/id/product_name", product + "\n")
    write(root, "sys/class/dmi/id/board_name", "P4242\n")
    write(root, "proc/sys/kernel/osrelease", kernel + "\n")
    write(root, "proc/cpuinfo", "processor\t: 0\nCPU implementer\t: 0x41\nCPU part\t: 0xd85\n")   # Cortex-X925
    write(root, "proc/meminfo", "MemTotal:       125829120 kB\n")
    write(root, "etc/passwd", "root:x:0:0:root:/root:/bin/bash\nsevadev:x:1000:1000:Seva Dev:/home/sevadev:/bin/bash\n")
    write(root, "etc/group", "root:x:0:\nsudo:x:27:sevadev\ndocker:x:988:sevadev\n")
    # What the quorate-layer .deb puts in place (Cockpit's login look comes from the repository).
    src = ROOT / "src" / "cockpit" / "branding"
    for folder in src.glob("quorate*"):
        shutil.copytree(folder, root / "usr/share/cockpit/branding" / folder.name, dirs_exist_ok=True)
    write(root, "usr/share/quorate/firewalld/quorate.xml",
          (ROOT / "src/files/usr/lib/firewalld/services/quorate.xml").read_text())
    write(root, "etc/docker/daemon.json", '{"runtimes": {"nvidia": {"path": "nvidia-container-runtime"}}}\n')
    return root


def cipher_kit(root: Path, env: str = CIPHER_ENV, tls: bool = False) -> Path:
    kit = root / CIPHER_DIR.lstrip("/")
    write(root, f"{CIPHER_DIR}/docker-compose.yml", CIPHER_COMPOSE)
    write(root, f"{CIPHER_DIR}/scripts/linux-amd64.sh", "#!/usr/bin/env bash\necho fake CIPHER start\n")
    write(root, f"{CIPHER_DIR}/VERSION", "0.20.1\n")
    write(root, f"{CIPHER_DIR}/.env", env + ("CIPHER_TLS=1\n" if tls else ""))
    (kit / ".env").chmod(0o600)
    (kit / "backups").mkdir(exist_ok=True)
    return kit


def tree_hash(folder: Path) -> str:
    """Every file's path, mode and bytes: proof that nothing in a folder changed."""
    h = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        h.update(str(path.relative_to(folder)).encode())
        if path.is_file():
            h.update(oct(path.stat().st_mode).encode())
            h.update(path.read_bytes())
    return h.hexdigest()


def cipher_rows(tls: bool = False, http: str = "0.0.0.0:80") -> list[dict]:
    labels = f"com.docker.compose.project=cipher,com.docker.compose.project.working_dir={CIPHER_DIR}," \
             "com.docker.compose.service={svc},com.docker.compose.oneoff=False"
    ports = f"{http}->80/tcp" + (", 0.0.0.0:443->443/tcp" if tls else "")
    return [
        {"Names": "cipher-cipher-proxy-1", "State": "running", "Status": "Up 3 days", "Ports": ports,
         "Labels": labels.format(svc="cipher-proxy")},
        {"Names": "cipher-cipher-api-1", "State": "running", "Status": "Up 3 days (healthy)", "Ports": "",
         "Labels": labels.format(svc="cipher-api")},
    ]


class Machine:
    """The fake DGX machine's moving parts: installed packages, listening ports, containers, HTTP answers."""

    def __init__(self, root: Path, *, cipher: bool = False, tls: bool = False, ufw_active: bool = False,
                 arch: str = "arm64", docker: bool = True, compose: bool = True) -> None:
        self.root = root
        self.installed = set(BASE_INSTALLED)
        self.ports: dict[int, str] = {22: "sshd", 53: "systemd-resolve"}
        self.rows: list[dict] = []
        self.http: dict[str, int] = {}
        self.extra_sim: list[str] = []         # extra apt -s lines (e.g. a protected package)
        self.policy_seen: list[bool] = []      # was policy-rc.d in place while apt-get install ran?
        self.starts: list[list[str]] = []
        self.start_hook = None                 # callable(machine, cmd) run when CIPHER's script starts
        self.ufw_active = ufw_active
        self.arch = arch
        self.docker = docker
        self.compose = compose
        if cipher:
            self.rows = cipher_rows(tls)
            self.ports[80] = "docker-proxy"
            if tls:
                self.ports[443] = "docker-proxy"
                self.http["https://127.0.0.1/api/health"] = 200
            else:
                self.http["http://127.0.0.1/api/health"] = 200
        self.runner = self._runner()

    # ------------------------------------------------------------------------------------------ answers
    def _dpkg_query(self, cmd, _input):
        name = cmd[-1]
        if name in self.installed:
            return (0, "install ok installed\t1.0-1", "")
        return (1, "", f"dpkg-query: no packages found matching {name}")

    def _apt_sim(self, cmd, _input):
        names = [c for c in cmd[cmd.index("install" if "install" in cmd else "remove") + 1:] if not c.startswith("-")]
        verb = "Remv" if "remove" in cmd else "Inst"
        lines = ["NOTE: This is only a simulation!"]
        lines += [f"{verb} {n} (1.0-1 Ubuntu:24.04/noble [{self.arch}])" for n in names]
        lines += [f"Inst libssl3t64 [3.0.13-0ubuntu3.1] (3.0.13-0ubuntu3.6 Ubuntu:24.04/noble-updates [{self.arch}])"]
        lines += self.extra_sim
        return (0, "\n".join(lines) + "\n", "")

    def _apt_install(self, cmd, _input):
        self.policy_seen.append((self.root / "usr/sbin/policy-rc.d").exists())
        for name in cmd[2:]:
            if not name.startswith("-") and name not in ("Dpkg::Options::=--force-confold",
                                                         "Dpkg::Options::=--force-confdef"):
                self.installed.add(name)
        return (0, "Setting up packages ...\n", "")

    def _apt_remove(self, cmd, _input):
        for name in cmd[3:]:
            self.installed.discard(name)
        return (0, "", "")

    def _ss(self, _cmd, _input):
        lines = [f'LISTEN 0 4096 0.0.0.0:{p} 0.0.0.0:* users:(("{who}",pid={1000 + p},fd=4))'
                 for p, who in sorted(self.ports.items())]
        return (0, "\n".join(lines) + "\n", "")

    def _docker_ps(self, _cmd, _input):
        return (0, "".join(json.dumps(r) + "\n" for r in self.rows), "")

    def _start(self, cmd, _input):
        self.starts.append(list(cmd))
        if self.start_hook:
            self.start_hook(self, cmd)
        return (0, "CIPHER is up\n", "")

    def _systemctl(self, cmd, _input):
        if "is-active" in cmd:
            return (0, "active\n", "") if cmd[-1] in ("docker", "cockpit.socket") else (3, "inactive\n", "")
        if "is-enabled" in cmd:
            return (0, "enabled\n", "")
        if cmd[1:3] == ["enable", "--now"] and "nginx" in cmd:
            self.ports[80] = self.ports.get(80) if self.ports.get(80) not in (None, "nginx") else "nginx"
        return (0, "", "")

    def _runner(self) -> FakeRunner:
        fake = FakeRunner(real=("openssl",))
        fake.on("dpkg", "--print-architecture", stdout=f"{self.arch}\n")
        fake.on("dpkg-query", reply=self._dpkg_query)
        fake.on("apt-get", "-s", reply=self._apt_sim)
        fake.on("apt-get", "install", reply=self._apt_install)
        fake.on("apt-get", "remove", reply=self._apt_remove)
        fake.on("apt-get", "update", stdout="Reading package lists... Done\n")
        fake.on("ss", reply=self._ss)
        fake.on("docker", "version", stdout="29.1.2\n" if self.docker else "", rc=0 if self.docker else 1)
        fake.on("docker", "compose", "version", stdout="2.40.3\n", rc=0 if self.compose else 1)
        fake.on("docker", "info", stdout='{"io.containerd.runc.v2":{},"nvidia":{"path":"nvidia-container-runtime"}}\n')
        fake.on("docker", "ps", reply=self._docker_ps)
        fake.on("nvidia-smi", "-L", stdout="GPU 0: NVIDIA GB10 (UUID: GPU-00000000-0000-0000-0000-000000000000)\n")
        fake.on("ufw", "status", stdout="Status: active\n" if self.ufw_active else "Status: inactive\n")
        fake.on("systemctl", reply=self._systemctl)
        fake.on("runuser", reply=self._start)
        fake.on("bash", "scripts/linux-amd64.sh", reply=self._start)
        fake.on("ip", "-j", "route", stdout=json.dumps([{"dst": "default", "gateway": "192.168.1.1", "dev": "enP7s7"}]))
        fake.on("ip", "-j", "-4", "addr", stdout=json.dumps([{"ifname": "enP7s7", "addr_info": [
            {"family": "inet", "local": "192.168.1.42", "prefixlen": 24, "scope": "global"}]}]))
        fake.on("nginx", "-v", stderr="nginx version: nginx/1.24.0 (Ubuntu)\n")
        fake.on("lspci", stdout="000f:01:00.0 3D controller [0302]: NVIDIA Corporation GB20B [GB10] [10de:2e12]\n")
        if not self.docker:
            fake.missing.add("docker")
        return fake

    def get(self, url: str, timeout: float = 8.0, host_header: str | None = None) -> int | None:
        return self.http.get(url)

    def host(self, *, dry_run: bool = False, euid: int = 0) -> Host:
        return Host(self.root, self.runner, dry_run=dry_run, out=lambda line: None, http=self.get, euid=euid,
                    sleep=lambda s: None)

    # ------------------------------------------------------------------------------------------ checks
    def changing(self) -> list[str]:
        """Commands that would change the system (not reads)."""
        reads = ("dpkg --print-architecture", "dpkg-query", "apt-get -s", "ss ", "docker version", "docker compose",
                 "docker info", "docker ps", "nvidia-smi", "ufw status", "systemctl is-", "ip -j", "nginx -v",
                 "lspci", "openssl")
        return [c for c in self.runner.commands if not c.startswith(reads)]
