#!/bin/bash
# Quorate hardware (H1): the installer-runtime files of quorate-hardware as a root tree for an Anaconda updates image
# (inst.updates=), so installers built before quorate-hardware was in INSTALLER_PKGS get them too (the Master: M5
# merges this tree into every entry's updates image, e.g. next to the Desktop editions' identity tree).
#
#   build/hardware-updates.sh --out DIR [--img FILE]
#
# DIR gets (the same files, modes and links the RPM installs; src/hardware is the source of both):
#   usr/lib/udev/rules.d/90-quorate-usb4.rules       USB4/Thunderbolt devices authorized as the base's policy says
#   usr/libexec/quorate/quorate-usb4-authorize        (Fedora installer: every device; EL installer: with DMA
#   usr/lib/quorate/hardware/quorate-hw-lib.sh        protection), so a USB4 NVMe drive can be the install target
#   usr/lib/systemd/system/quorate-hw-power.service   no sleep while installing (lid, suspend keys, suspend off),
#   usr/lib/systemd/system/sysinit.target.wants/...   written to /run before systemd-logind starts
#   usr/libexec/quorate/quorate-hw-power
#   usr/libexec/quorate/quorate-hw-report, usr/lib/quorate/hardware/quorate_hw.py, usr/bin/quorate-hw-report
#                                                     the hardware report from the installer's shell (Ctrl+Alt+F2)
#   etc/quorate/hardware.conf                         the defaults (auto)
# Nothing of the AMD USB-after-sleep fix: the installer never sleeps. Paths are /usr/... (never /lib, /bin: an
# updates image must not replace those symlinks). Dracut copies the tree over the installer's root before it starts
# (dmsquash-live apply-live-updates.sh), so the unit is there when systemd starts.
# --img FILE also writes the tree as a gzip'd newc cpio (an updates image by itself). Run as root so the files are
# root's in the image (as build/master.sh does).
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
S="$ROOT/src/hardware"
OUT= IMG=
while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT=${2:?}; shift ;;
    --out=*) OUT=${1#*=} ;;
    --img) IMG=${2:?}; shift ;;
    --img=*) IMG=${1#*=} ;;
    -h|--help) awk 'NR > 1 && !/^#/ {exit} NR > 1 {sub(/^# ?/, ""); print}' "$0"; exit 0 ;;
    *) echo "hardware-updates: unknown option $1" >&2; exit 2 ;;
  esac
  shift
done
[ -n "$OUT" ] || { echo "hardware-updates: --out DIR is needed" >&2; exit 2; }
mkdir -p "$OUT"
OUT=$(cd "$OUT" && pwd)

install -D -m 0644 "$S/udev/90-quorate-usb4.rules" "$OUT/usr/lib/udev/rules.d/90-quorate-usb4.rules"
install -d -m 0755 "$OUT/usr/libexec/quorate" "$OUT/usr/lib/quorate/hardware" "$OUT/usr/bin" \
  "$OUT/usr/lib/systemd/system/sysinit.target.wants" "$OUT/etc/quorate"
for f in quorate-usb4-authorize quorate-hw-power quorate-hw-report; do
  install -m 0755 "$S/libexec/$f" "$OUT/usr/libexec/quorate/$f"
done
install -m 0644 "$S/lib/quorate-hw-lib.sh" "$S/lib/quorate_hw.py" "$OUT/usr/lib/quorate/hardware/"
install -m 0644 "$S/systemd/quorate-hw-power.service" "$OUT/usr/lib/systemd/system/quorate-hw-power.service"
ln -sfn ../quorate-hw-power.service "$OUT/usr/lib/systemd/system/sysinit.target.wants/quorate-hw-power.service"
ln -sfn ../libexec/quorate/quorate-hw-report "$OUT/usr/bin/quorate-hw-report"
install -m 0644 "$S/conf/hardware.conf" "$OUT/etc/quorate/hardware.conf"
sh -n "$OUT/usr/libexec/quorate/quorate-usb4-authorize"
sh -n "$OUT/usr/libexec/quorate/quorate-hw-power"
python3 -c 'import ast, sys; ast.parse(open(sys.argv[1]).read())' "$OUT/usr/lib/quorate/hardware/quorate_hw.py"

if [ -n "$IMG" ]; then
  mkdir -p "$(dirname "$IMG")"
  ( cd "$OUT" && find . -mindepth 1 | LC_ALL=C sort | cpio -o -H newc --quiet | gzip -9 ) > "$IMG"
  echo "hardware-updates: $IMG ($(du -h "$IMG" | cut -f1))"
fi
( cd "$OUT" && find . -mindepth 1 \( -type f -o -type l \) | LC_ALL=C sort | sed 's|^\./|  |' )
