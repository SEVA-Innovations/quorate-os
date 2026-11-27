"""Quorate hardware (quorate-hardware): the AMD APU USB controller fix and the hardware report. Standard library only,
Python 3.9 or later (EL 10 and Fedora 45). Installed as /usr/lib/quorate/hardware/quorate_hw.py; quorate-xhci and
quorate-hw-report are its command lines. Decisions and sources: docs/decisions/hardware.md.

The USB problem (kernel.org bug 221073, "xHCI host controller dies on resume from s2idle on AMD Strix Halo"): the
xHCI controller built into the APU's GPU device (same PCI slot as the display function, e.g. c1:00.0 GPU and c1:00.4
USB) races the GPU's long resume; it then gets no MSI-X interrupts and the kernel says "HC died". Every USB device
behind it is gone (keyboard, mouse, drives) until the driver is unbound and bound again. Upstream fixed it in amdgpu
(commit 75c8746b9d0a0, "drm/amd: Create a device link between APU display and XHCI devices", Linux 7.3; Fedora 45's
7.3.4 has it, EL 10's 6.12 does not). Quorate, on affected machines:
  * kernels without that device link: switches those controllers to legacy interrupts (INTx), the same thing as the
    reporters' tested work-around xhci_hcd.quirks=0x40 but for these controllers only (sysfs msi_bus=0 and one
    unbind/bind at start, while nothing on them is in use);
  * every kernel: after each resume, finds controllers that died (kernel log, no driver, no root hub, or all devices
    lost) and unbinds/binds them, logs it and writes a hardware report.
QUORATE_HW_ROOT (tests) puts every path under another folder; QUORATE_HW_KMSG replaces /dev/kmsg.
"""

from __future__ import annotations

import errno
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Iterable

ROOT = os.environ.get("QUORATE_HW_ROOT", "")
CONF = "/etc/quorate/hardware.conf"
STATE_DIR = "/var/lib/quorate/hardware"
RUN_DIR = "/run/quorate/hardware"
REPORT_DIR = "/var/log/quorate/hardware"
XHCI_CLASS = 0x0C0330
DISPLAY_CLASS = 0x03
AMD_CPU_VENDOR = 0x1022
AMD_GPU_VENDOR = 0x1002
AFFECTED_CPU_FAMILY = 0x1A            # Zen 5 APUs: Strix Point, Krackan, Strix Halo and its Gorgon Halo refresh
XHCI_DRIVER = "xhci_hcd"
DEATH = re.compile(r"xhci_hcd (?P<addr>[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]): "
                   r"(?P<what>HC died|xHCI host controller not responding, assume dead|"
                   r"xHCI host not responding to stop endpoint command)")
SUSPEND_ENTRY = re.compile(r"PM: suspend entry")
KEYS = ("USB4_AUTHORIZE", "USB4_ALLOW", "SLEEP", "XHCI_RESUME_FIX")
XHCI_MODES = ("auto", "on", "recover", "off")


# ------------------------------------------------------------------------------------------------------- files
def p(path: str) -> Path:
    """An absolute system path under QUORATE_HW_ROOT."""
    return Path(ROOT + path) if ROOT else Path(path)


def read(path: str | Path, default: str = "") -> str:
    try:
        return Path(path).read_text(errors="replace").strip()
    except OSError:
        return default


def write_sys(path: str | Path, value: str) -> bool:
    """Write a sysfs attribute; False (and no exception) when the kernel refuses."""
    try:
        with open(path, "w") as fh:
            fh.write(value)
        return True
    except OSError:
        return False


def atomic_write(path: str | Path, text: str, mode: int = 0o644) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp{os.getpid()}")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.replace(tmp, path)


def conf() -> dict[str, str]:
    """hardware.conf as {KEY: value} ("auto" for what is not set)."""
    out = {k: "auto" for k in KEYS}
    out["USB4_ALLOW"] = ""
    for line in read(p(CONF)).splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.split("#", 1)[0].strip().strip("\"'")
        if key.strip() in KEYS and value:
            out[key.strip()] = value
    return out


def os_release() -> dict[str, str]:
    out: dict[str, str] = {}
    for line in (read(p("/etc/os-release")) or read(p("/usr/lib/os-release"))).splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip().strip("\"'")
    return out


def installer() -> bool:
    """The installer's runtime (lorax writes /.buildstamp; the boot line has inst.stage2= or inst.repo=)."""
    if p("/.buildstamp").exists():
        return True
    cmd = f" {read(p('/proc/cmdline'))} "
    return " inst.stage2=" in cmd or " inst.repo=" in cmd


def edition() -> str:
    ed = read(p("/etc/quorate/edition")) or os_release().get("VARIANT_ID", "")
    return ed if ed in ("consumer-server", "consumer-desktop", "dod-server", "dod-desktop") else ""


def base() -> str:
    osr = os_release()
    words = f" {osr.get('ID_LIKE', '')} {osr.get('ID', '')} ".split()
    if any(w in words for w in ("rhel", "centos", "almalinux", "rocky")):
        return "el"
    return "fedora" if "fedora" in words else "unknown"


# ------------------------------------------------------------------------------------------------------- PCI
def pci_devices() -> list[dict]:
    out = []
    root = p("/sys/bus/pci/devices")
    if not root.is_dir():
        return out
    for dev in sorted(root.iterdir()):
        try:
            cls = int(read(dev / "class", "0x0"), 16)
            vendor = int(read(dev / "vendor", "0x0"), 16)
            device = int(read(dev / "device", "0x0"), 16)
        except ValueError:
            continue
        drv = dev / "driver"
        out.append({"addr": dev.name, "class": cls, "vendor": vendor, "device": device,
                    "driver": os.path.basename(os.readlink(drv)) if drv.is_symlink() else "",
                    "path": dev})
    return out


def slot(addr: str) -> str:
    """0000:c1:00.4 -> 0000:c1:00 (the PCI device the function belongs to)."""
    return addr.rsplit(".", 1)[0]


def cpu() -> dict:
    """{"vendor", "family", "model", "name"} of the first processor."""
    info: dict[str, str] = {}
    for line in read(p("/proc/cpuinfo")).splitlines():
        if not line.strip():
            if info:
                break
            continue
        k, _, v = line.partition(":")
        info.setdefault(k.strip(), v.strip())
    try:
        family = int(info.get("cpu family", "0"))
        model = int(info.get("model", "0"))
    except ValueError:
        family, model = 0, 0
    return {"vendor": info.get("vendor_id", ""), "family": family, "model": model,
            "name": info.get("model name", ""), "microcode": info.get("microcode", "")}


def usb_children(dev: Path) -> list[str]:
    """Root hubs (usbN) of a USB controller."""
    try:
        return sorted(c.name for c in dev.iterdir() if re.fullmatch(r"usb\d+", c.name))
    except OSError:
        return []


def usb_devices(dev: Path) -> list[str]:
    """USB devices (not hubs' interfaces) below a controller: 1-1, 1-1.2 ..."""
    out = []
    for hub in usb_children(dev):
        for path, dirs, _files in os.walk(dev / hub):
            for d in dirs:
                if re.fullmatch(r"\d+-\d+(\.\d+)*", d):
                    out.append(d)
    return sorted(set(out))


def irq_mode(dev: Path) -> str:
    """msi (MSI or MSI-X vectors in use), intx (a driver and no MSI vectors), none (no driver)."""
    if not (dev / "driver").exists():
        return "none"
    msi = dev / "msi_irqs"
    try:
        return "msi" if msi.is_dir() and any(msi.iterdir()) else "intx"
    except OSError:
        return "intx"


def suppliers(dev: Path) -> list[str]:
    """PCI addresses this device's device links depend on (supplier:pci:<addr>)."""
    try:
        return sorted(c.name.split(":", 2)[-1] for c in dev.iterdir() if c.name.startswith("supplier:pci:"))
    except OSError:
        return []


def xhci_controllers(devices: list[dict] | None = None, cpuinfo: dict | None = None) -> list[dict]:
    """Every xHCI controller, with whether the AMD APU resume problem affects it and whether the kernel fixed it."""
    devices = pci_devices() if devices is None else devices
    cpuinfo = cpu() if cpuinfo is None else cpuinfo
    amd_apu = cpuinfo.get("vendor") == "AuthenticAMD" and cpuinfo.get("family") == AFFECTED_CPU_FAMILY
    gpus = {slot(d["addr"]): d for d in devices if d["vendor"] == AMD_GPU_VENDOR and d["class"] >> 16 == DISPLAY_CLASS}
    out = []
    for d in devices:
        if d["class"] != XHCI_CLASS:
            continue
        dev = d["path"]
        gpu = gpus.get(slot(d["addr"])) if d["vendor"] == AMD_CPU_VENDOR else None
        affected = bool(amd_apu and gpu)
        linked = bool(gpu and gpu["addr"] in suppliers(dev))
        out.append({
            "addr": d["addr"], "id": f"{d['vendor']:04x}:{d['device']:04x}", "driver": d["driver"],
            "root_hubs": usb_children(dev), "devices": usb_devices(dev), "irq": irq_mode(dev),
            "msi_bus": read(dev / "msi_bus"), "power_state": read(dev / "power_state"),
            "d3cold_allowed": read(dev / "d3cold_allowed"), "runtime_pm": read(dev / "power" / "control"),
            "suppliers": suppliers(dev), "gpu": gpu["addr"] if gpu else "", "affected": affected,
            "kernel_fix": linked,
        })
    return out


def resume_fix_mode(ctrl: dict, setting: str | None = None) -> str:
    """What Quorate does for one controller: on (INTx + recovery), recover (recovery only), off."""
    setting = (setting or conf()["XHCI_RESUME_FIX"]).lower()
    if setting not in XHCI_MODES:
        setting = "auto"
    if setting == "off":
        return "off"
    if setting == "auto":
        if not ctrl["affected"] or installer():
            return "recover"                 # a controller that dies is still brought back, wherever it is
        if read(p(f"{RUN_DIR}/sleep")).startswith("never"):
            return "recover"                 # a machine that never sleeps (servers) has nothing to prevent
        return "recover" if ctrl["kernel_fix"] else "on"
    return setting


# ------------------------------------------------------------------------------------------------------- kernel log
def kmsg_records() -> list[tuple[int, str]]:
    """(seq, message) of every record still in the kernel's log buffer."""
    path = os.environ.get("QUORATE_HW_KMSG") or "/dev/kmsg"
    out: list[tuple[int, str]] = []
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return out
    try:
        if path == "/dev/kmsg":
            buf = []
            while True:
                try:
                    chunk = os.read(fd, 8192)
                except OSError as exc:
                    if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                        break
                    if exc.errno == errno.EPIPE:      # overwritten while reading: skip the lost records
                        continue
                    raise
                if not chunk:
                    break
                buf.append(chunk)
            text = b"\n".join(buf).decode("utf-8", "replace")
        else:
            text = os.read(fd, 64 << 20).decode("utf-8", "replace")
    finally:
        os.close(fd)
    if not text.strip() and path == "/dev/kmsg" and not ROOT and shutil.which("dmesg"):
        # /dev/kmsg not readable here: dmesg (syslog interface), numbered in order
        raw = run(["dmesg", "-r"])
        text = "\n".join(f"{m.group(1)},{i + 1},0,-;{m.group(2)}" for i, m in
                         enumerate(re.finditer(r"^<(\d+)>(?:\[[^\]]*\] ?)?(.*)$", raw, re.M)))
    for line in text.splitlines():
        if not line or line.startswith(" "):
            continue                                   # continuation lines (SUBSYSTEM=..., DEVICE=...)
        head, sep, msg = line.partition(";")
        if not sep:
            continue
        fields = head.split(",")
        try:
            out.append((int(fields[1]), msg))
        except (IndexError, ValueError):
            continue
    return out


def since_last_suspend(records: list[tuple[int, str]]) -> list[tuple[int, str]]:
    last = None
    for i, (_seq, msg) in enumerate(records):
        if SUSPEND_ENTRY.search(msg):
            last = i
    return records[last:] if last is not None else []


def deaths(records: Iterable[tuple[int, str]]) -> dict[str, str]:
    """{controller address: what the kernel said} for the controllers that died."""
    out: dict[str, str] = {}
    for _seq, msg in records:
        m = DEATH.search(msg)
        if m:
            out.setdefault(m.group("addr"), m.group("what"))
    return out


# ------------------------------------------------------------------------------------------------------- actions
def log(text: str, level: int = 5) -> None:
    """To the journal (kernel log: also seen when the journal is not running yet) and stderr."""
    path = os.environ.get("QUORATE_HW_KMSG") or "/dev/kmsg"
    try:
        with open(path, "a") as fh:
            fh.write(f"<{level}>quorate-xhci: {text}\n")
    except OSError:
        pass
    print(f"quorate-xhci: {text}", file=sys.stderr)


def event(kind: str, addr: str, detail: str) -> dict:
    """Remember what was done (the newest 30), for the report and the Control Center."""
    path = p(f"{STATE_DIR}/xhci-events.json")
    try:
        events = json.loads(read(path) or "[]")
        if not isinstance(events, list):
            events = []
    except ValueError:
        events = []
    item = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "kind": kind, "controller": addr, "detail": detail}
    events = (events + [item])[-30:]
    try:
        atomic_write(path, json.dumps(events, indent=1) + "\n")
    except OSError:
        pass
    return item


def in_use(addr: str) -> list[str]:
    """Block devices below this controller that are mounted, swap, or under device-mapper/RAID (so a rebind would
    pull a disk out from under the system)."""
    blocks = p("/sys/class/block")
    if not blocks.is_dir():
        return []
    mounted = set()
    for line in read(p("/proc/self/mountinfo")).splitlines():
        parts = line.split()
        if len(parts) > 2:
            mounted.add(parts[2])
    swaps = {line.split()[0] for line in read(p("/proc/swaps")).splitlines()[1:] if line.split()}
    busy = []
    for blk in sorted(blocks.iterdir()):
        try:
            real = os.path.realpath(blk)
        except OSError:
            continue
        if f"/{addr}/" not in real + "/":
            continue
        holders = blk / "holders"
        if read(blk / "dev") in mounted or f"/dev/{blk.name}" in swaps or (holders.is_dir() and any(holders.iterdir())):
            busy.append(blk.name)
    return busy


def rebind(addr: str, why: str, wait: Callable[[float], None] = time.sleep) -> bool:
    """Unbind and bind xhci_hcd on one controller (the work-around from bug 221073): its USB devices come back."""
    drivers = p(f"/sys/bus/pci/drivers/{XHCI_DRIVER}")
    dev = p(f"/sys/bus/pci/devices/{addr}")
    holder = os.path.basename(os.readlink(dev / "driver")) if (dev / "driver").is_symlink() else ""
    if holder and holder != XHCI_DRIVER:
        log(f"{addr}: left alone: {holder} holds it, not {XHCI_DRIVER}", 6)
        return False
    if holder:
        if not write_sys(drivers / "unbind", addr):
            log(f"{addr}: could not unbind {XHCI_DRIVER} ({why})", 3)
            event("failed", addr, f"unbind refused ({why})")
            return False
        wait(1.0)
    ok = write_sys(drivers / "bind", addr)
    if not ok:
        wait(1.0)
        ok = write_sys(drivers / "bind", addr) or (dev / "driver").exists()
    if ok:
        log(f"{addr}: USB controller restarted ({why}); its USB devices come back now")
        event("restarted", addr, why)
    else:
        log(f"{addr}: could not bind {XHCI_DRIVER} again ({why}); restart the machine to get its USB devices back", 3)
        event("failed", addr, f"bind refused ({why})")
    return ok


def boot(wait: Callable[[float], None] = time.sleep) -> list[dict]:
    """At start: affected controllers on kernels without the upstream fix go to legacy interrupts (INTx)."""
    done = []
    if installer():
        return done
    setting = conf()["XHCI_RESUME_FIX"]
    cmdline = f" {read(p('/proc/cmdline'))} "
    no_amdgpu = any(w in cmdline for w in (" nomodeset ", " amdgpu.modeset=0 ", "blacklist=amdgpu"))
    for _ in range(0 if no_amdgpu else 10):  # amdgpu makes its device link when it loads (usually in the initramfs)
        ctrls = xhci_controllers()
        gpus = [c["gpu"] for c in ctrls if c["affected"]]
        if all((p(f"/sys/bus/pci/devices/{g}") / "driver").exists() for g in gpus):
            break
        wait(1.0)
    for c in xhci_controllers():
        mode = resume_fix_mode(c, setting)
        if not c["affected"]:
            continue
        if mode != "on":
            if c["kernel_fix"]:
                log(f"{c['addr']}: the kernel orders its resume after the GPU {c['gpu']} (amdgpu device link): "
                    f"only the after-resume check is on", 6)
            continue
        dev = p(f"/sys/bus/pci/devices/{c['addr']}")
        if c["msi_bus"] != "0" and not write_sys(dev / "msi_bus", "0"):
            log(f"{c['addr']}: could not switch MSI off (msi_bus); only the after-resume check is on", 4)
            continue
        if c["irq"] != "msi":
            done.append(event("intx", c["addr"], "already on legacy interrupts"))
            continue
        busy = in_use(c["addr"])
        if busy:
            log(f"{c['addr']}: left on MSI for now: {', '.join(busy)} on it is in use; it switches to legacy "
                f"interrupts the next time it restarts", 4)
            done.append(event("deferred", c["addr"], f"in use: {', '.join(busy)}"))
            continue
        if rebind(c["addr"], "switching to legacy interrupts (INTx) against the resume failure of kernel bug 221073",
                  wait):
            done.append(event("intx", c["addr"], "switched to legacy interrupts at start"))
    return done


def pre_sleep() -> dict:
    """Before sleep: which USB devices each controller has, and where the kernel log is."""
    records = kmsg_records()
    snap = {"time": time.time(), "seq": records[-1][0] if records else 0,
            "controllers": {c["addr"]: {"driver": c["driver"], "devices": c["devices"]} for c in xhci_controllers()}}
    try:
        atomic_write(p(f"{RUN_DIR}/pre-sleep.json"), json.dumps(snap) + "\n")
    except OSError:
        pass
    return snap


def dead_controllers(lost_check: bool = False) -> dict[str, str]:
    """{address: why} for controllers that need a restart after resume."""
    out: dict[str, str] = {}
    try:
        snap = json.loads(read(p(f"{RUN_DIR}/pre-sleep.json")) or "{}")
    except ValueError:
        snap = {}
    records = kmsg_records()
    after = [r for r in records if r[0] > int(snap.get("seq") or 0)] if snap.get("seq") else since_last_suspend(records)
    said = deaths(after)
    setting = conf()["XHCI_RESUME_FIX"]
    before_all = snap.get("controllers") or {}
    for c in xhci_controllers():
        if resume_fix_mode(c, setting) == "off":
            continue
        addr = c["addr"]
        before = before_all.get(addr) or {}
        if isinstance(before, list):                      # an older snapshot: the devices only
            before = {"driver": XHCI_DRIVER, "devices": before}
        if c["driver"] and c["driver"] != XHCI_DRIVER:
            continue                                      # vfio-pci and the like: not ours
        if addr in said:
            out[addr] = f"the kernel said: {said[addr]}"
        elif not c["driver"]:
            if before.get("driver") == XHCI_DRIVER:
                out[addr] = "no driver after resume"
        elif not c["root_hubs"]:
            out[addr] = "no root hub after resume"
        elif lost_check and c["affected"]:
            had = before.get("devices") or []
            if had and not c["devices"]:
                out[addr] = f"all {len(had)} USB devices it had before sleep are gone"
    return out


def resume(recheck: bool = False, wait: Callable[[float], None] = time.sleep,
           report: Callable[[str], Any] | None = None) -> list[dict]:
    """After resume (system-sleep hook: right away; quorate-xhci-recheck.service: again after 20 and 45 seconds)."""
    done: list[dict] = []
    restarted: set[str] = set()
    rounds = [20.0, 25.0] if recheck else [0.0]
    for delay in rounds:
        if delay:
            wait(delay)
        for addr, why in dead_controllers(lost_check=recheck).items():
            if addr in restarted:
                continue
            restarted.add(addr)
            ok = rebind(addr, f"after resume: {why}", wait)
            done.append({"controller": addr, "why": why, "ok": ok})
    if done:
        try:
            (report or write_report)("resume")
        except Exception as exc:  # noqa: BLE001 - the report must never break the recovery
            log(f"the hardware report could not be written: {exc}", 4)
    return done


# ------------------------------------------------------------------------------------------------------- report
def run(cmd: list[str], timeout: int = 20) -> str:
    if ROOT or not shutil.which(cmd[0]):
        return f"({cmd[0]} is not available)"
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"({' '.join(cmd)}: {exc})"
    return (out.stdout or "") + (out.stderr or "")


def usb4_domains() -> list[dict]:
    root = p("/sys/bus/thunderbolt/devices")
    out = []
    if not root.is_dir():
        return out
    for dom in sorted(root.iterdir()):
        if not re.fullmatch(r"domain\d+", dom.name):
            continue
        real = Path(os.path.realpath(dom)) if not ROOT else dom
        devices = []
        for d in sorted(root.iterdir()):
            if not re.fullmatch(r"\d+-[0-9a-f]+", d.name) or not (d / "authorized").exists():
                continue
            if d.name.split("-")[0] != dom.name[len("domain"):]:
                continue
            devices.append({"name": d.name, "vendor": read(d / "vendor_name"), "device": read(d / "device_name"),
                            "authorized": read(d / "authorized"), "boot": read(d / "boot"),
                            "unique_id": read(d / "unique_id"), "generation": read(d / "generation")})
        out.append({"name": dom.name, "security": read(real / "security"),
                    "iommu_dma_protection": read(real / "iommu_dma_protection"),
                    "deauthorization": read(real / "deauthorization"), "devices": devices})
    return out


def usb4_policy(c: dict | None = None) -> str:
    """all | protected | manual: USB4_AUTHORIZE, or for "auto" the installer's base (EL: protected) and the
    installed system's edition (DOD: protected; without an edition, the base). Same rules as quorate-hw-lib.sh."""
    c = c or conf()
    value = c.get("USB4_AUTHORIZE", "auto")
    if value in ("all", "protected", "manual"):
        return value
    ed = "" if installer() else edition()
    if ed:
        dod = ed.startswith("dod-")
    else:
        dod = base() == "el"
    return "protected" if dod else "all"


def dmi() -> dict[str, str]:
    keys = ("sys_vendor", "product_name", "product_version", "product_family", "board_vendor", "board_name",
            "board_version", "bios_vendor", "bios_version", "bios_date", "bios_release", "ec_firmware_release")
    return {k: read(p(f"/sys/class/dmi/id/{k}")) for k in keys}     # no serial numbers or UUIDs


def gpus() -> list[dict]:
    out = []
    for d in pci_devices():
        if d["class"] >> 16 != DISPLAY_CLASS:
            continue
        dev = d["path"]
        gc = dev / "ip_discovery" / "die" / "0" / "GC" / "0"
        ip = ".".join(read(gc / k) for k in ("major", "minor", "revision")) if gc.is_dir() else ""
        mib = {}
        for name in ("mem_info_vram_total", "mem_info_gtt_total", "mem_info_vis_vram_total"):
            v = read(dev / name)
            if v.isdigit():
                mib[name] = int(v) // (1 << 20)
        out.append({"addr": d["addr"], "id": f"{d['vendor']:04x}:{d['device']:04x}", "driver": d["driver"],
                    "gc_ip": ip, "memory_mib": mib})
    return out


def section(title: str, body: str) -> str:
    return f"\n===== {title} {'=' * max(3, 100 - len(title))}\n{body.rstrip()}\n"


def kv(items: dict) -> str:
    return "\n".join(f"  {k:28} {v}" for k, v in items.items())


def report_text(when: str = "") -> str:
    """The whole report: plain text, no serial numbers, no network addresses."""
    records = kmsg_records()
    journal = [] if ROOT else run(["journalctl", "-k", "-b", "-o", "cat", "--no-pager"], timeout=30).splitlines()
    if len(journal) > len(records) and not journal[0].startswith("("):
        records = [(i + 1, m) for i, m in enumerate(journal)]
    last = since_last_suspend(records)
    osr = os_release()
    c = conf()
    head = {
        "made": time.strftime("%Y-%m-%d %H:%M:%S %z") + (f" ({when})" if when else ""),
        "host": socket.gethostname() if not ROOT else "test",
        "system": osr.get("PRETTY_NAME", "?"), "edition": edition() or "-", "base": base(),
        "installer": "yes" if installer() else "no",
        "kernel": platform.release() if not ROOT else read(p("/proc/sys/kernel/osrelease")),
        "kernel command line": read(p("/proc/cmdline")),
        "settings": " ".join(f"{k}={v}" for k, v in c.items() if v),
    }
    out = [f"Quorate hardware report\n{kv(head)}\n"]
    cp = cpu()
    mem = next((line.split(":", 1)[1].strip() for line in read(p("/proc/meminfo")).splitlines()
                if line.startswith("MemTotal:")), "?")
    out.append(section("Machine (DMI: no serial numbers)", kv(dmi())))
    out.append(section("Processor and memory", kv({"cpu": cp["name"], "family/model": f"{cp['family']:#x}/"
                                                   f"{cp['model']:#x}", "microcode": cp["microcode"],
                                                   "memory": mem})))
    gtext = []
    for g in gpus():
        gtext.append(f"  {g['addr']} [{g['id']}] driver={g['driver'] or '-'} GC IP={g['gc_ip'] or '-'} "
                     + " ".join(f"{k.replace('mem_info_', '')}={v} MiB" for k, v in g["memory_mib"].items()))
        vram = g["memory_mib"].get("mem_info_vram_total", 0)
        if g["id"].startswith("1002:") and vram > 1024:
            gtext.append(f"    ! The firmware reserves {vram} MiB for the GPU. AMD recommends the smallest reservation "
                         f"(0.5 GB) on these APUs and letting the kernel share memory (Quorate's memory tuning does); "
                         f"large reservations make the USB-after-sleep failure much more likely.")
    gtext += ["", "  kernel messages:"] + [f"    {m}" for _s, m in records
                                            if re.search(r"amdgpu|\[drm\]|nouveau|nvidia|i915|xe ", m)][:60]
    out.append(section("Graphics", "\n".join(gtext)))
    out.append(section("PCI devices (lspci -nnk)", run(["lspci", "-nnk"]) if not ROOT else
                       "\n".join(f"  {d['addr']} [{d['class']:06x}] {d['vendor']:04x}:{d['device']:04x} "
                                 f"driver={d['driver'] or '-'}" for d in pci_devices())))
    xtext = []
    for x in xhci_controllers():
        xtext.append(f"  {x['addr']} [{x['id']}] driver={x['driver'] or 'NONE'} root hubs={','.join(x['root_hubs']) or 'NONE'}"
                     f" devices={len(x['devices'])} irq={x['irq']} msi_bus={x['msi_bus']} power={x['power_state']}"
                     f" d3cold_allowed={x['d3cold_allowed']} runtime_pm={x['runtime_pm']}")
        if x["affected"]:
            xtext.append(f"    affected by the AMD APU resume problem (shares {slot(x['addr'])} with the GPU "
                         f"{x['gpu']}); kernel fix (device link): {'yes' if x['kernel_fix'] else 'no'}; "
                         f"Quorate: {resume_fix_mode(x, c['XHCI_RESUME_FIX'])}")
    events = read(p(f"{STATE_DIR}/xhci-events.json"))
    xtext += ["", "  Quorate's USB controller restarts:", events or "    (none)"]
    xtext += ["", "  lsusb -t:", run(["lsusb", "-t"])]
    out.append(section("USB controllers (xHCI)", "\n".join(xtext)))
    ttext = [f"  policy: USB4_AUTHORIZE={c['USB4_AUTHORIZE']} -> {usb4_policy(c)}; USB4_ALLOW={c['USB4_ALLOW'] or '-'}"]
    doms = usb4_domains()
    for dom in doms:
        ttext.append(f"  {dom['name']}: security={dom['security'] or '?'} iommu_dma_protection="
                     f"{dom['iommu_dma_protection'] or '?'} deauthorization={dom['deauthorization'] or '?'}")
        for d in dom["devices"]:
            ttext.append(f"    {d['name']} {d['vendor']} {d['device']} authorized={d['authorized']} boot={d['boot']}"
                         f" gen={d['generation'] or '?'} id={d['unique_id']}")
    if not doms:
        ttext.append("  no USB4/Thunderbolt domain (no controller, or the thunderbolt driver is not loaded)")
    ttext += ["", "  Quorate's authorizations this boot:", read(p(f"{RUN_DIR}/usb4")) or "    (none)",
              "", "  boltctl list:", run(["boltctl", "list"])]
    out.append(section("USB4 / Thunderbolt", "\n".join(ttext)))
    stext = [f"  /sys/power/state: {read(p('/sys/power/state'))}",
             f"  /sys/power/mem_sleep: {read(p('/sys/power/mem_sleep'))}",
             f"  Quorate sleep policy: {read(p(f'{RUN_DIR}/sleep')) or '?'}"]
    stats = p("/sys/power/suspend_stats")
    if stats.is_dir():
        stext.append("  suspend_stats: " + " ".join(f"{f.name}={read(f)}" for f in sorted(stats.iterdir())
                                                   if f.is_file()))
    stext += ["", "  kernel messages since the last suspend:"] + \
             ([f"    {m}" for _s, m in last][-300:] or ["    (no suspend since this start)"])
    out.append(section("Sleep and the last resume", "\n".join(stext)))
    fw = [m for _s, m in records if re.search(r"firmware", m, re.I)
          and re.search(r"fail|error|missing|unable|not found|-2\b", m, re.I)]
    out.append(section("Firmware load problems", "\n".join(f"  {m}" for m in fw) or "  none in the kernel log"))
    errs = [m for _s, m in records if re.search(r"\b(error|failed|timed out|not responding|died)\b", m, re.I)]
    out.append(section("Kernel errors (last 120)", "\n".join(f"  {m}" for m in errs[-120:]) or "  none"))
    out.append(section("Quorate hardware services (journal)",
                       run(["journalctl", "-b", "--no-pager", "-n", "200", "-o", "short-monotonic",
                            "-t", "quorate-xhci", "-t", "quorate-usb4", "-t", "quorate-hw-power",
                            "-u", "quorate-hw-power.service", "-u", "quorate-xhci.service",
                            "-u", "quorate-xhci-recheck.service"])))
    return "".join(out)


def write_report(when: str = "", directory: str | None = None, keep: int = 10) -> Path:
    """Write the report to /var/log/quorate/hardware/ (or /tmp in the installer); the newest `keep` stay."""
    text = report_text(when)
    folder = Path(directory) if directory else p("/tmp/quorate-hardware") if installer() else p(REPORT_DIR)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        if directory:
            raise
        folder = p("/tmp/quorate-hardware")           # not root: the report still gets written
        folder.mkdir(parents=True, exist_ok=True)
    host = re.sub(r"[^A-Za-z0-9.-]", "_", socket.gethostname() if not ROOT else "test")
    name = f"hardware-report-{host}-{time.strftime('%Y%m%d-%H%M%S')}{('-' + when) if when else ''}.txt"
    path = folder / name
    atomic_write(path, text, 0o600)
    old = sorted(folder.glob("hardware-report-*.txt"))
    for f in old[:-keep]:
        try:
            f.unlink()
        except OSError:
            pass
    return path


# ------------------------------------------------------------------------------------------------------- CLI
def status() -> dict:
    c = conf()
    try:
        events = json.loads(read(p(f"{STATE_DIR}/xhci-events.json")) or "[]")
    except ValueError:
        events = []
    reports = sorted(p(REPORT_DIR).glob("hardware-report-*.txt")) if p(REPORT_DIR).is_dir() else []
    return {"settings": c, "installer": installer(), "edition": edition(), "base": base(),
            "usb4_policy": usb4_policy(c), "usb4": usb4_domains(),
            "xhci": [dict(x, mode=resume_fix_mode(x, c["XHCI_RESUME_FIX"])) for x in xhci_controllers()],
            "gpus": [{"addr": g["addr"], "id": g["id"], "driver": g["driver"], "gc_ip": g["gc_ip"],
                      "vram_mib": g["memory_mib"].get("mem_info_vram_total", 0)} for g in gpus()],
            "sleep": read(p(f"{RUN_DIR}/sleep")), "events": events if isinstance(events, list) else [],
            "reports": [str(f) for f in reports][-5:]}


def xhci_main(argv: list[str]) -> int:
    usage = ("usage: quorate-xhci status [--json] | boot | pre-sleep | resume [--recheck] | rebind ADDRESS\n"
             "  the AMD APU USB-after-sleep fix (docs/decisions/hardware.md)")
    if not argv:
        print(usage, file=sys.stderr)
        return 2
    cmd = argv[0]
    if cmd == "status":
        st = status()
        if "--json" in argv:
            print(json.dumps(st, indent=1))
        else:
            for x in st["xhci"]:
                print(f"{x['addr']} [{x['id']}] driver={x['driver'] or '-'} irq={x['irq']} affected="
                      f"{'yes' if x['affected'] else 'no'} kernel_fix={'yes' if x['kernel_fix'] else 'no'} "
                      f"quorate={x['mode']}")
        return 0
    if cmd == "boot":
        boot()
        return 0
    if cmd == "pre-sleep":
        pre_sleep()
        return 0
    if cmd == "resume":
        resume(recheck="--recheck" in argv)
        return 0
    if cmd == "rebind" and len(argv) == 2 and re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]", argv[1]):
        return 0 if rebind(argv[1], "asked for by hand") else 1
    print(usage, file=sys.stderr)
    return 2


def report_main(argv: list[str]) -> int:
    usage = ("usage: quorate-hw-report [--stdout] [--out DIR] [--quiet]\n"
             "  writes a hardware report (no serial numbers) to /var/log/quorate/hardware/ and prints its path")
    if "-h" in argv or "--help" in argv:
        print(usage)
        return 0
    if "--stdout" in argv:
        sys.stdout.write(report_text())
        return 0
    out = None
    if "--out" in argv:
        i = argv.index("--out")
        if i + 1 >= len(argv):
            print(usage, file=sys.stderr)
            return 2
        out = argv[i + 1]
    path = write_report(directory=out)
    if "--quiet" in argv:
        print(path)
    else:
        print(f"Hardware report: {path}\nCopy it off this machine (USB drive, scp, or Cockpit > Files) and send it.")
    return 0
