"""Shared helpers for the core engine's tests (tests/test_core_*.py): a dry-run context that looks like a small
home server (one LAN, two spare drives)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from quorate.context import Context  # noqa: E402
from quorate.runner import FakeRunner  # noqa: E402

LSBLK = {"blockdevices": [
    {"name": "nvme0n1", "path": "/dev/nvme0n1", "type": "disk", "model": "SYS", "children": [
        {"name": "nvme0n1p1", "path": "/dev/nvme0n1p1", "type": "part", "fstype": "vfat", "uuid": "EFI1",
         "mountpoints": ["/boot/efi"], "size": 600 << 20},
        {"name": "nvme0n1p2", "path": "/dev/nvme0n1p2", "type": "part", "fstype": "xfs", "uuid": "ROOT1",
         "mountpoints": ["/"], "size": 500 << 30}]},
    {"name": "sda", "path": "/dev/sda", "type": "disk", "model": "WD 14TB", "tran": "sata", "children": [
        {"name": "sda1", "path": "/dev/sda1", "type": "part", "fstype": "ntfs", "uuid": "MEDIA1", "label": "Movies",
         "mountpoints": [None], "size": 14 * 10 ** 12}]},
    {"name": "sdb", "path": "/dev/sdb", "type": "disk", "fstype": "xfs", "uuid": "APPS1", "mountpoints": [],
     "size": 2 * 10 ** 12, "model": "Samsung 990"},
]}
ROUTE = [{"dst": "default", "gateway": "192.168.1.1", "dev": "eno1"}]
ADDR = [{"ifname": "eno1", "addr_info": [{"family": "inet", "local": "192.168.1.10", "prefixlen": 24,
                                          "scope": "global"}]}]


def lsblk_after_setup() -> dict:
    """The drives once the first setup mounted them (the apps disk on /srv, the media drive on /mnt/media/movies)."""
    tree = json.loads(json.dumps(LSBLK))
    tree["blockdevices"][1]["children"][0]["mountpoints"] = ["/mnt/media/movies"]
    tree["blockdevices"][2]["mountpoints"] = ["/srv"]
    return tree


def server_runner(real: tuple = (), mounted: bool = False) -> FakeRunner:
    fake = FakeRunner(real=real)
    fake.on("lsblk", stdout=json.dumps(lsblk_after_setup() if mounted else LSBLK))
    fake.on("ip", "-j", "route", stdout=json.dumps(ROUTE))
    fake.on("ip", "-j", "-4", "addr", stdout=json.dumps(ADDR))
    fake.on("timedatectl", "list-timezones", stdout="UTC\nPacific/Auckland\nEurope/London\n")
    fake.on("timedatectl", "show", stdout="Pacific/Auckland\n")
    fake.on("docker", "network", "inspect", rc=0 if mounted else 1)
    fake.on("pdbedit", rc=0 if mounted else 1)    # the Samba user exists after the first setup
    fake.on("findmnt", rc=0 if mounted else 1)    # mounted after the first setup
    fake.on("nginx", "-v", stderr="nginx version: nginx/1.26.3\n")
    return fake


def server(tmp_path: Path, edition: str = "consumer-server", real: tuple = (), mounted: bool = False,
           **kw) -> Context:
    """A dry-run server; mounted=True: the second time round (its drives are mounted, files from before stay)."""
    ctx = Context.dry(tmp_path, edition=edition, runner=server_runner(real, mounted), **kw)
    if not (tmp_path / "etc/hostname").exists():
        (tmp_path / "etc/hostname").write_text("quorate\n")
    if not (tmp_path / "etc/timezone").exists():
        (tmp_path / "etc/timezone").write_text("Pacific/Auckland\n")

    def set_hostname(cmd, _input):
        (tmp_path / "etc/hostname").write_text(cmd[-1] + "\n")
        return 0, "", ""

    def set_timezone(cmd, _input):
        (tmp_path / "etc/timezone").write_text(cmd[-1] + "\n")
        return 0, "", ""

    ctx.runner.on("hostnamectl", "set-hostname", reply=set_hostname)
    ctx.runner.on("timedatectl", "set-timezone", reply=set_timezone)
    ctx.runner.on("timedatectl", "show", reply=lambda cmd, _in: (0, (tmp_path / "etc/timezone").read_text(), ""))
    if not (tmp_path / "etc/fstab").exists():
        (tmp_path / "etc/fstab").write_text("UUID=ROOT1 / xfs defaults 0 0\n")
    return ctx


def request(**modules) -> dict:
    return {"user": "admin", "modules": {k.replace("_", "-"): v for k, v in modules.items()}}
