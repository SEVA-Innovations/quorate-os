#!/bin/bash
# Quorate Master: one boot medium for testing that installs every edition (online installs).
#   build/master.sh [--arch x86_64|aarch64] [--dry-run]          (./build.sh --master [--arch A] runs it)
# Output: $QUORATE_OUT/Quorate-<version>-Master-<arch>.iso (+ .sha256), screenshots/notes in docs/decisions/
# release-testing.md ("Quorate Master").
#
# What it is made of (everything comes from the editions' own builds; run those first):
#   * the Fedora 45 installer of Quorate Server:  out/lorax-fedora45-<arch>-consumer-server/images/boot.iso
#     (its boot loader, kernel, initrd and install.img are the Master's own; the GRUB menu is replaced)
#   * the AlmaLinux 10 installer of Quorate DOD Server: out/lorax-almalinux10-<arch>-dod-server/images/boot.iso
#     (kernel, initrd, install.img at the medium's /images: FIPS mode checks that kernel; Fedora's go to /fedora/)
#   * both Quorate repositories -> /quorate-repo-fedora, /quorate-repo-el: from every package the base's last build
#     made (out/repos/<base>-<arch>/all-rpms; older builds: quorate-repo), only the Quorate packages the base's two
#     editions name and need (build/editions.py repo-select, review R1-012); CIPHER only with --with-cipher
#   * the four editions' kickstarts (build/editions.py) -> /ks/<edition>.ks, with the Quorate repository path of
#     their base on this medium
#   * the Desktop editions use their base's Server installer with an updates image (/updates/<edition>.img) that
#     gives the installer the Desktop edition's identity (os-release, so its name and its Anaconda profile)
# GRUB menu: one entry per edition (DOD entries with fips=1), "Test options" (basic graphics, text install, check
# the medium, rescue) and the Quorate GRUB theme (quorate-grub2-theme) when the medium's GRUB can draw it.
# Secure Boot: the medium starts Fedora's shim and GRUB; they only boot kernels signed for Fedora, so the DOD
# entries (AlmaLinux kernels) need Secure Boot off. See release-testing.md.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=${QUORATE_OUT:-$ROOT/out}
ARCH=$(uname -m); DRY=
while [ $# -gt 0 ]; do
  case "$1" in
    --arch) ARCH=${2:?}; shift ;;
    --arch=*) ARCH=${1#*=} ;;
    --dry-run) DRY=1 ;;
    -h|--help) awk 'NR > 1 && !/^#/ {exit} NR > 1 {sub(/^# ?/, ""); print}' "$0"; exit 0 ;;
    *) echo "master: unknown option $1"; exit 2 ;;
  esac
  shift
done
case "$ARCH" in x86_64) EFIARCH=x64; EFIBIN=BOOTX64.EFI ;; aarch64) EFIARCH=aa64; EFIBIN=BOOTAA64.EFI ;;
  *) echo "master: --arch x86_64 or aarch64"; exit 2 ;; esac
step() { printf '\n==> %s\n' "$*"; }
fail() { echo "master: $*" >&2; exit 1; }
SHORT=$(cut -d. -f1,2 "$ROOT/VERSION")
VOLID="Quorate-2-Master-$ARCH"
# QUORATE_MASTER_SUFFIX=-r2 makes Quorate-<v>-Master-<arch>-r2.iso (never overwrite a medium someone is testing)
ISO_NAME="Quorate-$SHORT-Master-$ARCH${QUORATE_MASTER_SUFFIX:-}.iso"
ED() { python3 "$ROOT/build/editions.py" "$@"; }
FED_TAG=fedora$(sed -n 's/^  release: *\([0-9]*\).*/\1/p' "$ROOT/editions/bases.yaml" | head -1)
EL_TAG=$(sed -n 's/^  vendor: *\([a-z]*\).*/\1/p' "$ROOT/editions/bases.yaml" | head -1)$(sed -n 's/^  major: *\([0-9]*\).*/\1/p' "$ROOT/editions/bases.yaml" | head -1)
FED_ISO="$OUT/lorax-$FED_TAG-$ARCH-consumer-server/images/boot.iso"
EL_ISO="$OUT/lorax-$EL_TAG-$ARCH-dod-server/images/boot.iso"
# Where the base's packages come from: every package its last build made (all-rpms), or an older build's repository
src_repo() { if [ -d "$OUT/repos/$1-$ARCH/all-rpms/repodata" ]; then echo "$OUT/repos/$1-$ARCH/all-rpms"
             else echo "$OUT/repos/$1-$ARCH/quorate-repo"; fi; }
FED_REPO=$(src_repo "$FED_TAG")
EL_REPO=$(src_repo "$EL_TAG")
# edition | base | name | installer folder on the medium ("" = the medium's root) | extra kernel arguments
# The AlmaLinux installer sits at the medium's root (/images): in FIPS mode its initrd checks the kernel at
# /run/install/repo/images/pxeboot/vmlinuz against the HMAC in its install.img (dracut fips.sh), so that path must be
# the AlmaLinux kernel. The Fedora installer (no FIPS check) moves to /fedora/images.
EDITIONS="consumer-server|fedora|Quorate Server|/fedora|
consumer-desktop|fedora|Quorate Desktop|/fedora|
dod-server|el|Quorate DOD Server||fips=1
dod-desktop|el|Quorate DOD Desktop||fips=1"

step "Quorate Master for $ARCH ($ISO_NAME, volume $VOLID)"
missing=
for f in "$FED_ISO" "$EL_ISO" "$FED_REPO/repodata/repomd.xml" "$EL_REPO/repodata/repomd.xml"; do
  if [ -e "$f" ]; then echo "  have    ${f#$OUT/}"; else echo "  MISSING ${f#$OUT/}"; missing=1; fi
done
echo "$EDITIONS" | while IFS='|' read -r ed base name dir args; do
  printf '  entry   %-20s %-7s installer %-4s %s\n' "$name" "$base" "${dir:-/}" "$args"
done
if [ -n "$DRY" ]; then
  [ -z "$missing" ] || echo "  (build the missing parts first: ./build.sh --edition consumer-server|dod-server --arch $ARCH)"
  echo "dry run: nothing made"
  exit 0
fi
[ -z "$missing" ] || fail "build the editions first (./build.sh --edition consumer-server --arch $ARCH; ./build.sh --edition dod-server --arch $ARCH)"
for t in xorriso mcopy cpio gzip rpm2cpio createrepo_c; do command -v "$t" >/dev/null || fail "needs $t"; done

WORK=$(mktemp -d /var/tmp/quorate-master.XXXXXX)
trap 'rm -rf "$WORK"' EXIT
M="$WORK/add"       # what is added to the Fedora installer's medium
mkdir -p "$M/ks" "$M/updates" "$WORK/el/images/pxeboot" "$M/boot/grub2/themes"

step "The AlmaLinux installer (kernel, initrd, install.img) -> /images; Fedora's -> /fedora/images"
xorriso -osirrox on -indev "$EL_ISO" -extract /images/install.img "$WORK/el/images/install.img" \
  -extract /images/pxeboot/vmlinuz "$WORK/el/images/pxeboot/vmlinuz" \
  -extract /images/pxeboot/initrd.img "$WORK/el/images/pxeboot/initrd.img" \
  >/dev/null 2>&1 || fail "could not read $EL_ISO"
chmod -R u+w "$WORK/el"
ls -la "$WORK/el/images" "$WORK/el/images/pxeboot" | grep -E 'img|vmlinuz'

step "The Quorate repositories and the kickstarts"
# Each base's repository holds only what its two editions name (and need), never debuginfo or the build's other
# packages. CIPHER is SEVA Innovations' proprietary software: on the Master only with --with-cipher
# (QUORATE_WITH_CIPHER=1, for SEVA's own testing; such a medium is never published). Without it the DOD entries
# install without the CIPHER kit package (the Control Center then asks for a kit).
pick() {   # pick SOURCE DEST EDITION...
  local src=$1 dest=$2; shift 2
  mkdir -p "$dest"
  for ed in "$@"; do
    ED repo-select "$ed" --arch "$ARCH" --rpms "$src" ${QUORATE_WITH_CIPHER:+--with-cipher} \
      || fail "$ed: choosing its Quorate packages failed"
  done | sort -u > "$WORK/pick.txt"
  [ -n "${QUORATE_WITH_CIPHER:-}" ] || sed -i '/\/quorate-cipher-[^/]*$/d' "$WORK/pick.txt"
  xargs -a "$WORK/pick.txt" -d '\n' cp -t "$dest/"
  createrepo_c -q "$dest"
  echo "  /$(basename "$dest") (from ${src#$OUT/}): $(ls "$dest" | grep -c '\.rpm$') packages"
  ls "$dest" | grep '\.rpm$' | sed 's/^/    /'
}
pick "$FED_REPO" "$M/quorate-repo-fedora" consumer-server consumer-desktop
pick "$EL_REPO" "$M/quorate-repo-el" dod-server dod-desktop
if [ -z "${QUORATE_WITH_CIPHER:-}" ]; then
  ! ls "$M"/quorate-repo-*/ | grep -q '^quorate-cipher-' || fail "the CIPHER package is on the medium"
  echo "  CIPHER: left out (--with-cipher to include it)"
else
  echo "  CIPHER: included (--with-cipher): for SEVA Innovations' own use, never publish this medium"
fi
echo "$EDITIONS" | while IFS='|' read -r ed base name dir args; do
  ED kickstart "$ed" --arch "$ARCH" \
    | sed "s|file:///run/install/repo/quorate-repo\$|file:///run/install/repo/quorate-repo-$base|" \
    | if [ -z "${QUORATE_WITH_CIPHER:-}" ]; then grep -vx 'quorate-cipher'; else cat; fi > "$M/ks/$ed.ks"
  grep -q "quorate-repo-$base" "$M/ks/$ed.ks" || fail "$ed: the kickstart's Quorate repository line was not found"
  echo "  /ks/$ed.ks"
done

step "Updates images: the Desktop editions' identity for their base's installer"
for pair in consumer-desktop:"$M/quorate-repo-fedora" dod-desktop:"$M/quorate-repo-el"; do
  ed=${pair%%:*}; repo=${pair#*:}
  rpm=$(ls "$repo"/quorate-release-"$ed"-[0-9]*.rpm | head -1)
  u="$WORK/u-$ed"; mkdir -p "$u"
  ( cd "$u" && rpm2cpio "$rpm" | cpio -idm --quiet )
  # The installer's /usr/lib/os-release (a link into os-release.d) becomes this edition's; /etc/quorate/edition too.
  install -D -m 0644 "$u/usr/lib/os-release.d/os-release-$ed" "$u/tree/usr/lib/os-release"
  install -D -m 0644 /dev/stdin "$u/tree/etc/quorate/edition" <<< "$ed"
  ( cd "$u/tree" && find . | cpio -o -H newc --quiet | gzip -9 ) > "$M/updates/$ed.img"
  echo "  /updates/$ed.img: $(sed -n 's/^PRETTY_NAME=//p' "$u/tree/usr/lib/os-release")"
done

step "The GRUB menu (and the Quorate theme when quorate-grub2-theme is there)"
THEME=
trpm=$(ls "$FED_REPO"/quorate-grub2-theme-[0-9]*.rpm 2>/dev/null | head -1 || true)
if [ -n "$trpm" ] && command -v grub2-mkfont >/dev/null; then
  t="$WORK/theme"; mkdir -p "$t"
  ( cd "$t" && rpm2cpio "$trpm" | cpio -idm --quiet )
  if [ -d "$t/usr/share/grub/themes/quorate" ]; then
    cp -a "$t/usr/share/grub/themes/quorate" "$M/boot/grub2/themes/quorate"
    # The Master's entries are longer than an installed system's: a wider menu (at 800x600 too)
    sed -i 's/^\(    width = \)44%/\162%/' "$M/boot/grub2/themes/quorate/theme.txt"
    font=$(fc-match -f '%{file}' 'Inter:style=Regular' 2>/dev/null || true)
    if [ -n "$font" ] && grub2-mkfont -s 16 -n "Inter Regular 16" -o "$M/boot/grub2/themes/quorate/inter-16.pf2" "$font" 2>/dev/null; then
      THEME=1; echo "  theme: quorate (font $(basename "$font"))"
    fi
  fi
fi
[ -n "$THEME" ] || echo "  theme: none (quorate-grub2-theme or grub2-mkfont/Inter missing): plain menu"

menu() {   # menu efi|bios
  local L=linux I=initrd
  cat <<EOF
# Quorate Master ($ARCH): every edition on one medium. Made by build/master.sh.
set default=0
set timeout=60
function load_video {
  insmod all_video
}
load_video
set gfxpayload=keep
insmod gzio
insmod part_gpt
insmod ext2
insmod chain
search --no-floppy --set=root -l '$VOLID'
EOF
  if [ -n "$THEME" ]; then
    cat <<EOF
insmod gfxterm
insmod gfxmenu
insmod png
if loadfont (\$root)/boot/grub2/themes/quorate/inter-16.pf2 ; then
  set gfxmode=auto
  terminal_output gfxterm
  set theme=(\$root)/boot/grub2/themes/quorate/theme.txt
fi
EOF
  fi
  local common="quiet"           # no rhgb: the installers' initrds carry no Quorate splash (see build/inside.sh)
  echo "$EDITIONS" | while IFS='|' read -r ed base name dir args; do
    local stage2="hd:LABEL=$VOLID${dir:+:$dir}"
    local upd=""
    case "$ed" in *desktop) upd=" inst.updates=hd:LABEL=$VOLID:/updates/$ed.img" ;; esac
    cat <<EOF
menuentry 'Install $name $SHORT${args:+ · FIPS}' --class fedora --class gnu-linux --class gnu --class os {
	$L ${dir}/images/pxeboot/vmlinuz inst.stage2=$stage2 inst.ks=hd:LABEL=$VOLID:/ks/$ed.ks$upd ${args:+$args }$common
	$I ${dir}/images/pxeboot/initrd.img
}
EOF
  done
  echo "submenu 'Test options -->' {"
  echo "$EDITIONS" | while IFS='|' read -r ed base name dir args; do
    local stage2="hd:LABEL=$VOLID${dir:+:$dir}"
    local upd=""
    case "$ed" in *desktop) upd=" inst.updates=hd:LABEL=$VOLID:/updates/$ed.img" ;; esac
    for opt in "basic graphics|nomodeset" "text install|inst.text"; do
      cat <<EOF
	menuentry '$name: ${opt%%|*}' --class fedora --class gnu-linux --class gnu --class os {
		$L ${dir}/images/pxeboot/vmlinuz inst.stage2=$stage2 inst.ks=hd:LABEL=$VOLID:/ks/$ed.ks$upd ${args:+$args }${opt#*|} quiet
		$I ${dir}/images/pxeboot/initrd.img
	}
EOF
    done
  done
  cat <<EOF
	menuentry 'Check this medium, then install Quorate Server' --class fedora --class gnu-linux --class gnu --class os {
		$L /fedora/images/pxeboot/vmlinuz inst.stage2=hd:LABEL=$VOLID:/fedora rd.live.check inst.ks=hd:LABEL=$VOLID:/ks/consumer-server.ks quiet
		$I /fedora/images/pxeboot/initrd.img
	}
	menuentry 'Rescue a Quorate system (Fedora based)' --class fedora --class gnu-linux --class gnu --class os {
		$L /fedora/images/pxeboot/vmlinuz inst.stage2=hd:LABEL=$VOLID:/fedora inst.rescue quiet
		$I /fedora/images/pxeboot/initrd.img
	}
	menuentry 'Rescue a Quorate DOD system (AlmaLinux based, FIPS mode)' --class fedora --class gnu-linux --class gnu --class os {
		$L /images/pxeboot/vmlinuz inst.stage2=hd:LABEL=$VOLID inst.rescue fips=1 quiet
		$I /images/pxeboot/initrd.img
	}
}
EOF
  if [ "$1" = efi ]; then
    cat <<'EOF'
menuentry 'UEFI firmware settings' --id 'uefi-firmware' {
	fwsetup
}
EOF
  fi
}
menu efi > "$WORK/grub-efi.cfg"
menu bios > "$WORK/grub-bios.cfg"
grep -c "^menuentry\|^	menuentry" "$WORK/grub-efi.cfg" | sed 's/^/  menu entries: /'

step "The EFI boot image with the Master's menu"
# lorax 40 keeps the EFI system partition outside the ISO tree (appended partition 2, hidden El Torito image)
mkdir -p "$WORK/bootimgs"
xorriso -osirrox on -indev "$FED_ISO" -extract_boot_images "$WORK/bootimgs/" >/dev/null 2>&1 || true
efi=$( (ls "$WORK"/bootimgs/*uefi*.img "$WORK"/bootimgs/gpt_part2_efi.img 2>/dev/null || true) | head -1)
[ -n "$efi" ] || fail "no EFI boot image in $FED_ISO ($(ls "$WORK/bootimgs" | tr '\n' ' '))"
cp "$efi" "$WORK/efiboot.img" && chmod u+w "$WORK/efiboot.img"
mcopy -o -i "$WORK/efiboot.img" "$WORK/grub-efi.cfg" ::/EFI/BOOT/grub.cfg
mdir -i "$WORK/efiboot.img" ::/EFI/BOOT | grep -iE 'efi|cfg' | sed 's/^/  /'

step "The medium (xorriso, the Fedora installer's boot setup replayed)"
mkdir -p "$OUT"
ISO="$OUT/$ISO_NAME"
rm -f "$ISO" "$ISO.sha256"
args=(-indev "$FED_ISO" -outdev "$ISO" -boot_image any replay -volid "$VOLID"
      -update "$WORK/grub-efi.cfg" /EFI/BOOT/grub.cfg)
xorriso -indev "$FED_ISO" -ls /boot/grub2/grub.cfg >/dev/null 2>&1 && args+=(-update "$WORK/grub-bios.cfg" /boot/grub2/grub.cfg)
# Fedora's installer files move to /fedora/images (the boot images El Torito uses, images/eltorito.img and the EFI
# partition, stay where they are); AlmaLinux's take their place.
args+=(-mkdir /fedora /fedora/images -- -mv /images/install.img /fedora/images/install.img --
       -mv /images/pxeboot /fedora/images/pxeboot -- -mkdir /images/pxeboot --
       -map "$WORK/el/images/install.img" /images/install.img
       -map "$WORK/el/images/pxeboot/vmlinuz" /images/pxeboot/vmlinuz
       -map "$WORK/el/images/pxeboot/initrd.img" /images/pxeboot/initrd.img)
for p in "$M"/*; do args+=(-map "$p" "/$(basename "$p")"); done
# x86_64 (lorax 40): the EFI system partition is appended partition 2. Where an installer keeps it in the tree instead
# (images/efiboot.img, as aarch64 images have done), that file is replaced; not yet tried with an aarch64 installer.
if [ "$ARCH" = x86_64 ]; then
  args+=(-append_partition 2 C12A7328-F81F-11D2-BA4B-00A0C93EC93B "$WORK/efiboot.img")
elif xorriso -indev "$FED_ISO" -ls /images/efiboot.img >/dev/null 2>&1; then
  args+=(-update "$WORK/efiboot.img" /images/efiboot.img)
else
  args+=(-append_partition 2 C12A7328-F81F-11D2-BA4B-00A0C93EC93B "$WORK/efiboot.img")
fi
size=$(du -sb "$M" | cut -f1)
[ "$size" -gt 4000000000 ] && args+=(-as mkisofs -iso-level 3)
xorriso "${args[@]}" 2>&1 | grep -vE '^xorriso : UPDATE' | tail -5
( cd "$OUT" && sha256sum "$ISO_NAME" > "$ISO_NAME.sha256" )
ls -lh "$ISO"
echo "Secure Boot: Fedora's shim and GRUB start the medium; the DOD entries boot AlmaLinux kernels, which Fedora's"
echo "shim does not trust: turn Secure Boot off to install the DOD editions from the Master."
