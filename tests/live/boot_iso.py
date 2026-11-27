#!/usr/bin/env python3
"""Boot a Quorate ISO in QEMU (TCG, no KVM needed) and take screenshots: the boot menu, then the installer.

  boot_iso.py ISO --name consumer-server --out DIR [--minutes 25] [--every 60] [--entry install|default]
              [--disk 40G] [--keep-running] [--extra-append "inst.text"] [--usb] [--arch x86_64|aarch64]

--usb attaches the image as a USB stick (what Rufus's DD mode writes) instead of a CD; --arch aarch64 boots it in
qemu-system-aarch64 (virt machine, TCG, AAVMF/edk2 UEFI, virtio GPU, USB keyboard). The serial console goes to
<name>-serial.log.

UEFI (OVMF) with `-cpu max` (EL 10 needs x86-64-v3; QEMU's default qemu64 model cannot run it). The boot menu is
captured after a few seconds; then the first entry ("Install ...", not the media check) is started and a screenshot
is taken every --every seconds for --minutes. A throwaway disk (qcow2, sparse) is attached so the installer has a
target. QMP drives the screendumps (PPM, converted to PNG with Pillow or kept as PPM)."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

OVMF_CODE = next((p for p in ("/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/edk2/ovmf/OVMF_CODE.fd")
                  if os.path.exists(p)), None)
OVMF_VARS = next((p for p in ("/usr/share/OVMF/OVMF_VARS_4M.fd", "/usr/share/edk2/ovmf/OVMF_VARS.fd")
                  if os.path.exists(p)), None)
AAVMF_CODE = next((p for p in ("/usr/share/AAVMF/AAVMF_CODE.fd", "/usr/share/edk2/aarch64/QEMU_EFI-pflash.raw")
                   if os.path.exists(p)), None)
AAVMF_VARS = next((p for p in ("/usr/share/AAVMF/AAVMF_VARS.fd", "/usr/share/edk2/aarch64/vars-template-pflash.raw")
                   if os.path.exists(p)), None)


class QMP:
    def __init__(self, path: str) -> None:
        for _ in range(100):
            try:
                self.s = socket.socket(socket.AF_UNIX)
                self.s.connect(path)
                break
            except OSError:
                time.sleep(0.2)
        self.f = self.s.makefile("rw")
        self.f.readline()
        self.cmd("qmp_capabilities")

    def cmd(self, name: str, **args) -> dict:
        self.f.write(json.dumps({"execute": name, "arguments": args}) + "\n")
        self.f.flush()
        while True:
            msg = json.loads(self.f.readline())
            if "return" in msg or "error" in msg:
                return msg

    def keys(self, *names: str) -> None:
        for n in names:
            self.cmd("send-key", keys=[{"type": "qcode", "data": k} for k in n.split("-")])
            time.sleep(0.4)

    def type(self, text: str) -> None:
        """Type ASCII text on a US keyboard (letters, digits, space and the usual shell punctuation)."""
        named = {" ": "spc", "/": "slash", ".": "dot", "-": "minus", "_": "shift-minus", "=": "equal", ";": "semicolon",
                 ":": "shift-semicolon", "|": "shift-backslash", "*": "shift-8", ">": "shift-dot", "'": "apostrophe", "(": "shift-9", ")": "shift-0",
                 '"': "shift-apostrophe", ",": "comma", "$": "shift-4", "&": "shift-7", "\n": "ret"}
        for ch in text:
            if ch in named:
                key = named[ch]
            elif ch.isupper():
                key = "shift-" + ch.lower()
            else:
                key = ch
            self.cmd("send-key", keys=[{"type": "qcode", "data": k} for k in key.split("-")])
            time.sleep(0.08)


def to_png(ppm: Path) -> Path:
    try:
        from PIL import Image  # noqa: PLC0415
    except ImportError:
        return ppm
    png = ppm.with_suffix(".png")
    Image.open(ppm).save(png)
    ppm.unlink()
    return png


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("iso")
    ap.add_argument("--name", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--minutes", type=float, default=25)
    ap.add_argument("--every", type=int, default=60)
    ap.add_argument("--menu-wait", type=int, default=12)
    ap.add_argument("--entry", choices=("install", "default", "keep"), default="install",
                    help="install: the first entry; default: the menu's default; keep: press nothing")
    ap.add_argument("--disk", default="40G")
    ap.add_argument("--memory", default="4096")
    ap.add_argument("--cpu", default="max", help="QEMU CPU model (EL 10 needs x86-64-v3: max; Fedora: qemu64 is enough)")
    ap.add_argument("--net", default="user", help="user (QEMU's NAT) or none")
    ap.add_argument("--hostfwd", default="", help="e.g. tcp:127.0.0.1:29090-:9090")
    ap.add_argument("--type-at", type=float, default=0, help="minutes after start: open Anaconda's shell (tmux pane 2 on TTY1) and type --type")
    ap.add_argument("--type", default="", help="a shell command to type on the installer's TTY2 (then Enter)")
    ap.add_argument("--select", default="", help="keys after the menu shot, comma separated qcodes (down,down,ret)")
    ap.add_argument("--keep-running", action="store_true")
    ap.add_argument("--usb", action="store_true", help="the image as a USB stick (Rufus DD mode), not a CD")
    ap.add_argument("--arch", choices=("x86_64", "aarch64"), default="x86_64")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="quorate-qemu-"))
    sock = str(tmp / "qmp.sock")
    disk = tmp / "disk.qcow2"
    subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", str(disk), args.disk], check=True)
    if args.arch == "aarch64":
        if not (AAVMF_CODE and AAVMF_VARS):
            sys.exit("boot_iso: no AAVMF/edk2 firmware for aarch64 (apt install qemu-efi-aarch64)")
        cpu = "max,pauth-impdef=on" if args.cpu == "max" else args.cpu
        cmd = ["qemu-system-aarch64", "-machine", "virt", "-cpu", cpu, "-smp", "2", "-m", args.memory,
               "-display", "none", "-device", "virtio-gpu-pci", "-device", "qemu-xhci,id=xhci",
               "-device", "usb-kbd,bus=xhci.0", "-qmp", f"unix:{sock},server,nowait",
               "-serial", f"file:{out / (args.name + '-serial.log')}",
               "-drive", f"file={disk},if=virtio,format=qcow2", "-no-reboot"]
        shutil.copy(AAVMF_VARS, tmp / "vars.fd")
        cmd += ["-drive", f"if=pflash,format=raw,readonly=on,file={AAVMF_CODE}",
                "-drive", f"if=pflash,format=raw,file={tmp / 'vars.fd'}"]
    else:
        cmd = ["qemu-system-x86_64", "-machine", "q35", "-cpu", args.cpu, "-smp", "2", "-m", args.memory,
               "-display", "none", "-vga", "std", "-qmp", f"unix:{sock},server,nowait",
               "-serial", f"file:{out / (args.name + '-serial.log')}",
               "-drive", f"file={disk},if=virtio,format=qcow2", "-no-reboot"]
        if args.usb:
            cmd += ["-device", "qemu-xhci,id=xhci"]
        if OVMF_CODE and OVMF_VARS:
            shutil.copy(OVMF_VARS, tmp / "vars.fd")
            cmd += ["-drive", f"if=pflash,format=raw,readonly=on,file={OVMF_CODE}",
                    "-drive", f"if=pflash,format=raw,file={tmp / 'vars.fd'}"]
    if args.usb or args.arch == "aarch64":
        # what Rufus writes in DD mode: the whole image on a USB stick (partitions, the EFI system partition)
        cmd += ["-drive", f"file={args.iso},if=none,id=stick,format=raw,readonly=on",
                "-device", "usb-storage,bus=xhci.0,drive=stick,removable=on,bootindex=0"]
    else:
        cmd += ["-drive", f"file={args.iso},media=cdrom,readonly=on", "-boot", "d"]
    if args.net == "user":
        fwd = f",hostfwd={args.hostfwd}" if args.hostfwd else ""
        cmd += ["-netdev", f"user,id=n0{fwd}", "-device", "virtio-net-pci,netdev=n0"]
    log = open(out / f"{args.name}-qemu.log", "w")
    vm = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
    q = QMP(sock)
    shots = []

    def shot(label: str) -> None:
        ppm = out / f"{args.name}-{label}.ppm"
        r = q.cmd("screendump", filename=str(ppm))
        if "error" in r:
            print("screendump:", r["error"], file=sys.stderr)
            return
        time.sleep(0.5)
        p = to_png(ppm)
        shots.append(str(p))
        print(f"{time.strftime('%H:%M:%S')} {p}", flush=True)

    time.sleep(args.menu_wait)
    shot("bootmenu")
    if args.select:
        q.keys("home")
        time.sleep(0.5)
        q.keys(*args.select.split(","))
        time.sleep(1)
        shot("bootmenu-selected")
        q.keys("ret")
    elif args.entry == "default":
        q.keys("ret")
    elif args.entry == "install":
        q.keys("home")      # the first entry: Install (Fedora's default is the media check, which takes ages in TCG)
        time.sleep(1)
        shot("bootmenu-selected")
        q.keys("ret")
    start = time.time()
    i = 0
    typed = False
    while time.time() - start < args.minutes * 60:
        wait = args.every
        if args.type and not typed and args.type_at:
            wait = max(1, min(wait, args.type_at * 60 - (time.time() - start)))
        time.sleep(wait)
        if vm.poll() is not None:
            print("QEMU stopped", file=sys.stderr)
            break
        if args.type and not typed and args.type_at and time.time() - start >= args.type_at * 60:
            # Anaconda's shell: the second tmux pane on TTY1 (TTY2 is a login prompt in Fedora 45's installer)
            q.keys("ctrl-alt-f1")
            time.sleep(3)
            q.keys("ctrl-b")
            q.keys("2")
            time.sleep(2)
            q.type(args.type + "\n")
            time.sleep(8)
            shot("shell")
            typed = True
            continue
        i += 1
        shot(f"t{i:03d}")
    if not args.keep_running:
        q.cmd("quit")
        vm.wait(timeout=30)
        shutil.rmtree(tmp, ignore_errors=True)
    print(json.dumps({"shots": shots, "tmp": str(tmp)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
