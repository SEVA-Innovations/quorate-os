"""Shared helpers for the hardware tests (tests/test_hardware_*.py, H1): fake /sys, /proc and /etc trees for
quorate-hardware's programs (QUORATE_HW_ROOT), shaped like a Ryzen AI Max+ 395 (Strix Halo) box, and runners for the
shell programs. The PCI addresses and IDs follow kernel.org bug 221073 (c1:00.0 GPU 1002:1586, c1:00.4 USB
1022:1587); the USB4 router names follow the kernel's sysfs ABI (Documentation/ABI/testing/sysfs-bus-thunderbolt)."""
from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HW = ROOT / "src/hardware"
LIB_SH = HW / "lib/quorate-hw-lib.sh"
sys.path.insert(0, str(HW / "lib"))

STRIX_CPUINFO = """processor\t: 0
vendor_id\t: AuthenticAMD
cpu family\t: 26
model\t\t: 112
model name\t: AMD RYZEN AI MAX+ 395 w/ Radeon 8060S
microcode\t: 0xb700032

processor\t: 1
vendor_id\t: AuthenticAMD
"""
INTEL_CPUINFO = "processor\t: 0\nvendor_id\t: GenuineIntel\ncpu family\t: 6\nmodel\t\t: 207\nmodel name\t: Intel(R) Xeon\n"
OS_RELEASE = {
    "fedora": 'NAME="Quorate OS"\nID=quorate\nID_LIKE=fedora\nVERSION_ID=45\nVARIANT_ID={ed}\n',
    "el": 'NAME="Quorate OS"\nID=quorate\nID_LIKE="rhel centos fedora"\nVERSION_ID="10.3"\nVARIANT_ID={ed}\n',
}


def lib():
    """A fresh quorate_hw (it reads QUORATE_HW_ROOT when imported)."""
    import quorate_hw
    return importlib.reload(quorate_hw)


class Machine:
    """A fake machine under `root`: os-release, edition, cpuinfo, PCI devices, USB4 domains, kernel log."""

    def __init__(self, root: Path, base: str = "el", edition: str | None = "dod-desktop", cpu: str = STRIX_CPUINFO):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.kmsg = root / "kmsg"
        self.kmsg.write_text("")
        self.seq = 100
        self.write("/etc/os-release", OS_RELEASE[base].format(ed=edition or ""))
        if edition:
            self.write("/etc/quorate/edition", edition + "\n")
        self.write("/proc/cpuinfo", cpu)
        self.write("/proc/cmdline", "BOOT_IMAGE=(hd0,gpt2)/vmlinuz root=UUID=1 ro rhgb quiet\n")
        self.write("/proc/self/mountinfo", "22 1 259:2 / / rw,relatime - xfs /dev/nvme0n1p2 rw\n")
        self.write("/proc/swaps", "Filename\tType\tSize\tUsed\tPriority\n")
        (root / "sys/bus/pci/devices").mkdir(parents=True, exist_ok=True)
        (root / "sys/bus/pci/drivers/xhci_hcd").mkdir(parents=True, exist_ok=True)
        (root / "sys/bus/thunderbolt/devices").mkdir(parents=True, exist_ok=True)

    # -------------------------------------------------------------------------------------------- files
    def path(self, path: str) -> Path:
        return self.root / path.lstrip("/")

    def write(self, path: str, text: str) -> Path:
        p = self.path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    def read(self, path: str) -> str:
        return self.path(path).read_text()

    def conf(self, **values: str) -> None:
        self.write("/etc/quorate/hardware.conf", "# test\n" + "".join(f"{k}={v}\n" for k, v in values.items()))

    def installer(self, on: bool = True) -> None:
        if on:
            self.write("/.buildstamp", "[Main]\nProduct=Quorate OS\n")
        elif self.path("/.buildstamp").exists():
            self.path("/.buildstamp").unlink()

    def log(self, *messages: str) -> None:
        with self.kmsg.open("a") as fh:
            for m in messages:
                self.seq += 1
                fh.write(f"6,{self.seq},{self.seq * 1000},-;{m}\n")

    # -------------------------------------------------------------------------------------------- PCI
    def pci(self, addr: str, vendor: int, device: int, cls: int, driver: str = "", msi: bool = False,
            bridge: str = "pci0000:00/0000:00:08.1") -> Path:
        dev = self.root / "sys/devices" / bridge / addr
        dev.mkdir(parents=True, exist_ok=True)
        (dev / "vendor").write_text(f"0x{vendor:04x}\n")
        (dev / "device").write_text(f"0x{device:04x}\n")
        (dev / "class").write_text(f"0x{cls:06x}\n")
        (dev / "msi_bus").write_text("1\n")
        (dev / "power_state").write_text("D0\n")
        (dev / "d3cold_allowed").write_text("1\n")
        (dev / "power").mkdir(exist_ok=True)
        (dev / "power/control").write_text("auto\n")
        if msi:
            (dev / "msi_irqs").mkdir(exist_ok=True)
            (dev / "msi_irqs/45").write_text("msix\n")
        link = self.root / "sys/bus/pci/devices" / addr
        if not link.is_symlink():
            link.symlink_to(os.path.relpath(dev, link.parent))
        if driver:
            self.bind(addr, driver)
        return dev

    def dev(self, addr: str) -> Path:
        return self.root / "sys/bus/pci/devices" / addr

    def bind(self, addr: str, driver: str = "xhci_hcd") -> None:
        drv = self.root / "sys/bus/pci/drivers" / driver
        drv.mkdir(parents=True, exist_ok=True)
        link = self.dev(addr) / "driver"
        if link.is_symlink():
            link.unlink()
        link.symlink_to(os.path.relpath(drv, self.dev(addr).resolve()))

    def unbind(self, addr: str) -> None:
        link = self.dev(addr) / "driver"
        if link.is_symlink():
            link.unlink()

    def root_hub(self, addr: str, n: int, devices: tuple[str, ...] = ()) -> None:
        hub = self.dev(addr).resolve() / f"usb{n}"
        hub.mkdir(parents=True, exist_ok=True)
        for d in devices:
            (hub / d).mkdir(parents=True, exist_ok=True)

    def link_supplier(self, consumer: str, supplier: str) -> None:
        link = self.dev(consumer).resolve() / f"supplier:pci:{supplier}"
        link.symlink_to(os.path.relpath(self.dev(supplier).resolve(), link.parent))

    def strix_halo(self, kernel_fix: bool = False, msi: bool = True) -> None:
        """Strix Halo: GPU 1002:1586 at c1:00.0 (amdgpu), its USB 1022:1587 at c1:00.4 (keyboard and mouse on it), a
        second xHCI 1022:1588 elsewhere."""
        self.pci("0000:c1:00.0", 0x1002, 0x1586, 0x030000, driver="amdgpu")
        self.pci("0000:c1:00.4", 0x1022, 0x1587, 0x0C0330, driver="xhci_hcd", msi=msi)
        self.root_hub("0000:c1:00.4", 1, ("1-1", "1-1.2"))
        self.root_hub("0000:c1:00.4", 2)
        self.pci("0000:c3:00.3", 0x1022, 0x1588, 0x0C0330, driver="xhci_hcd", msi=True,
                 bridge="pci0000:00/0000:00:08.3")
        self.root_hub("0000:c3:00.3", 3, ("3-2",))
        self.root_hub("0000:c3:00.3", 4)
        if kernel_fix:
            self.link_supplier("0000:c1:00.4", "0000:c1:00.0")

    def usb_disk(self, addr: str, hub: str, name: str = "sda", mounted: bool = True) -> None:
        """A USB disk below a controller, in /sys/class/block (and mounted, by its major:minor)."""
        blk = self.dev(addr).resolve() / hub / f"{hub[3:]}-9" / "host0" / "block" / name
        blk.mkdir(parents=True, exist_ok=True)
        (blk / "dev").write_text("8:0\n")
        (blk / "holders").mkdir(exist_ok=True)
        cls = self.root / "sys/class/block"
        cls.mkdir(parents=True, exist_ok=True)
        (cls / name).symlink_to(os.path.relpath(blk, cls))
        if mounted:
            with self.path("/proc/self/mountinfo").open("a") as fh:
                fh.write("40 22 8:0 / /mnt/usb rw,relatime - exfat /dev/sda rw\n")

    # -------------------------------------------------------------------------------------------- USB4
    def usb4(self, domain: int = 0, security: str = "user", dma: str = "1", devices: tuple = ("1",)) -> list[Path]:
        """A USB4 host router (domainN/N-0) with devices N-<route> below it, not authorized yet."""
        base = self.root / f"sys/devices/pci0000:00/0000:00:08.3/0000:c3:00.6/domain{domain}"
        (base / f"{domain}-0").mkdir(parents=True, exist_ok=True)
        (base / "security").write_text(security + "\n")
        (base / "iommu_dma_protection").write_text(dma + "\n")
        (base / "deauthorization").write_text("1\n")
        bus = self.root / "sys/bus/thunderbolt/devices"
        for name, target in ((f"domain{domain}", base), (f"{domain}-0", base / f"{domain}-0")):
            if not (bus / name).is_symlink():
                (bus / name).symlink_to(os.path.relpath(target, bus))
        (base / f"{domain}-0" / "authorized").write_text("1\n")
        out = []
        for route in devices:
            d = base / f"{domain}-0" / f"{domain}-{route}"
            d.mkdir(parents=True, exist_ok=True)
            (d / "authorized").write_text("0\n")
            (d / "vendor_name").write_text("ACME\n")
            (d / "device_name").write_text("USB4 NVMe enclosure\n")
            (d / "unique_id").write_text(f"d0000000-{domain}{route}-4000-8000-000000000001\n")
            (d / "generation").write_text("4\n")
            (d / "boot").write_text("0\n")
            (bus / f"{domain}-{route}").symlink_to(os.path.relpath(d, bus))
            out.append(d)
        return out

    # -------------------------------------------------------------------------------------------- programs
    def env(self, **extra: str) -> dict:
        return dict(os.environ, QUORATE_HW_ROOT=str(self.root), QUORATE_HW_KMSG=str(self.kmsg),
                    QUORATE_HW_LIB=str(LIB_SH), **extra)

    def sh(self, program: str, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["sh", str(HW / "libexec" / program), *args], env=self.env(), capture_output=True,
                              text=True, timeout=60)

    def sh_lib(self, expr: str) -> str:
        """Evaluate quorate-hw-lib.sh functions: sh_lib('qhw_usb4_policy')."""
        out = subprocess.run(["sh", "-c", f'. "{LIB_SH}"; {expr}'], env=self.env(), capture_output=True, text=True,
                             timeout=30)
        assert out.returncode == 0, out.stderr
        return out.stdout.strip()

    def kernel_log(self) -> str:
        return self.kmsg.read_text()

    def json(self, path: str):
        return json.loads(self.read(path))
