#!/bin/bash
# Quorate Master: one boot medium for testing that installs every edition (online installs), for one architecture
# or for both on one stick.
#   build/master.sh [--arch x86_64|aarch64|both] [--dry-run]        (./build.sh --master [--arch A|both] runs it)
# Output: $QUORATE_OUT/Quorate-<version>-Master-<arch>[-<suffix>].iso (both: ...-Master-x86_64-aarch64...iso) +
# .sha256. Record: docs/decisions/release-testing.md ("Quorate Master").
#
# What it is made of (everything comes from the editions' own builds; run those first):
#   * per architecture, the two installers, each its own unmodified lorax boot.iso, NESTED on the medium:
#       /<arch>/fedora/installer.iso  <- out/lorax-fedora45-<arch>-consumer-server/images/boot.iso
#       /<arch>/el/installer.iso      <- out/lorax-almalinux10-<arch>-dod-server/images/boot.iso
#     GRUB boots each one's kernel and initrd from inside it (loopback), and the installer's stage 2 is
#     inst.stage2=hd:LABEL=<volume>:/<arch>/<base>/installer.iso, so in the installer /run/install/repo is that
#     installer ISO and the stick is /run/install/isodir. Why: in FIPS mode the EL installer's initrd (dracut fips.sh)
#     checks /run/install/repo/images/pxeboot/vmlinuz against the HMAC in its install.img; with every installer in
#     its own ISO that path is always the kernel of the installer that booted, on both architectures, and the
#     check runs unchanged (it is never skipped). One medium can then carry two EL installers.
#   * both Quorate repositories per architecture -> /<arch>/<base>/quorate-repo: from every package the base's last
#     build made (out/repos/<base>-<arch>/all-rpms), only the Quorate packages the base's two editions name and
#     need (build/editions.py repo-select, review R1-012); CIPHER only with --with-cipher, and then on the DOD
#     entries (the editions that carry it), never in the consumer repository
#   * the editions' kickstarts (build/editions.py) -> /<arch>/<base>/ks/<edition>.ks, their medium paths
#     (/run/install/repo/...) pointed at /run/install/isodir/<arch>/<base>/...
#   * an updates image for EVERY entry (/<arch>/<base>/updates/<edition>.img, inst.updates): the edition's identity
#     (os-release, /etc/quorate/edition: the Desktop editions use their base's Server installer) and the installer
#     runtime files the base's Quorate packages ship under /usr/share/quorate/installer-updates/ (a root overlay:
#     the hardware fixes reach installers built before them: build/hardware-updates.sh, H1)
#   * the firmware packages the editions name (H1's hardware fragment: linux-firmware, amd-gpu-firmware, Wi-Fi ...),
#     downloaded from the base's own signed repositories (signatures checked) -> /firmware/<base> (noarch: one per
#     base), added to every kickstart of that base as a repository, so installs take them from the stick
#     (QUORATE_MASTER_FIRMWARE=0 leaves them out). The installers themselves already carry every firmware file.
#   * the AI driver pack when $OUT/driver-packs/<base>-<arch>/ has one (build/driver-pack.sh; Jim: NVIDIA's driver,
#     unmodified with its licence, on consumer x86_64 media) -> /<arch>/<base>/quorate-driver-pack, copied to
#     /var/lib/quorate/driver-packs/image/ by the kickstarts
# Kernel arguments: each edition's own (editions.py plan BOOT_ARGS: fips=1 on DOD, the GB10's on aarch64, the
# hardware fragment's), without rhgb (the installers' initrds carry no Quorate splash).
# Boot: the first architecture's Fedora installer gives the medium its boot setup (x86_64: BIOS + UEFI); the EFI
# system partition holds BOOTX64.EFI and BOOTAA64.EFI (shim + GRUB of each Fedora installer) and one grub.cfg that
# shows the menu of the architecture it runs on ($grub_cpu). Secure Boot: Fedora's shim and GRUB start the medium;
# they only boot kernels signed for Fedora, so the DOD entries (AlmaLinux kernels) need Secure Boot off.
# Write it in DD mode (Rufus "DD image"): every entry finds its files by the volume label.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=${QUORATE_OUT:-$ROOT/out}
ARCHES=$(uname -m); DRY=
while [ $# -gt 0 ]; do
  case "$1" in
    --arch) ARCHES=${2:?}; shift ;;
    --arch=*) ARCHES=${1#*=} ;;
    --dry-run) DRY=1 ;;
    -h|--help) awk 'NR > 1 && !/^#/ {exit} NR > 1 {sub(/^# ?/, ""); print}' "$0"; exit 0 ;;
    *) echo "master: unknown option $1"; exit 2 ;;
  esac
  shift
done
case "$ARCHES" in x86_64|aarch64) ;; both|x86_64,aarch64|x86_64+aarch64) ARCHES="x86_64 aarch64" ;;
  *) echo "master: --arch x86_64, aarch64 or both"; exit 2 ;; esac
step() { printf '\n==> %s\n' "$*"; }
fail() { echo "master: $*" >&2; exit 1; }
SHORT=$(cut -d. -f1,2 "$ROOT/VERSION")
SUFFIX=${QUORATE_MASTER_SUFFIX:-}
LABEL=$(echo "$ARCHES" | tr ' ' '-')
# QUORATE_MASTER_SUFFIX=-r5 makes Quorate-<v>-Master-<arch>-r5.iso (never overwrite a medium someone is testing). The
# suffix is in the volume label too, so two Masters plugged in at once do not find each other's files.
ISO_NAME="Quorate-$SHORT-Master-$LABEL$SUFFIX.iso"
if [ "$ARCHES" = "x86_64 aarch64" ]; then VOLID="Quorate-2-Master$SUFFIX"; else VOLID="Quorate-2-Master-$ARCHES$SUFFIX"; fi
[ "${#VOLID}" -le 32 ] || fail "volume label $VOLID is longer than 32 characters (shorten QUORATE_MASTER_SUFFIX)"
ED() { python3 "$ROOT/build/editions.py" "$@"; }
FED_TAG=fedora$(sed -n 's/^  release: *\([0-9]*\).*/\1/p' "$ROOT/editions/bases.yaml" | head -1)
EL_TAG=$(sed -n 's/^  vendor: *\([a-z]*\).*/\1/p' "$ROOT/editions/bases.yaml" | head -1)$(sed -n 's/^  major: *\([0-9]*\).*/\1/p' "$ROOT/editions/bases.yaml" | head -1)
tag() { [ "$1" = fedora ] && echo "$FED_TAG" || echo "$EL_TAG"; }
installer() { [ "$1" = fedora ] && echo "$OUT/lorax-$FED_TAG-$2-consumer-server/images/boot.iso" \
                                || echo "$OUT/lorax-$EL_TAG-$2-dod-server/images/boot.iso"; }
# Where a base's packages come from: every package its last build made (all-rpms), or an older build's repository
src_repo() { if [ -d "$OUT/repos/$(tag "$1")-$2/all-rpms/repodata" ]; then echo "$OUT/repos/$(tag "$1")-$2/all-rpms"
             else echo "$OUT/repos/$(tag "$1")-$2/quorate-repo"; fi; }
# edition | base | name
EDITIONS="consumer-server|fedora|Quorate Server
consumer-desktop|fedora|Quorate Desktop
dod-server|el|Quorate DOD Server
dod-desktop|el|Quorate DOD Desktop"
FIRST=${ARCHES%% *}
BOOT_ISO=$(installer fedora "$FIRST")            # the medium's boot setup (BIOS + UEFI on x86_64)
CIPHER=${QUORATE_WITH_CIPHER:+1}
# The installer's kernel arguments for an edition (its plan's BOOT_ARGS without rhgb and quiet; quiet is added)
WORK=$(mktemp -d /var/tmp/quorate-master.XXXXXX)
trap 'rm -rf "$WORK"' EXIT
bootargs() {   # bootargs EDITION ARCH
  local d="$WORK/plan-$1-$2"
  [ -f "$d/env.sh" ] || ED plan "$1" --arch "$2" --allow-missing --out "$d" >/dev/null 2>"$d.err" \
    || { cat "$d.err" >&2; fail "$1 ($2): the edition's plan failed"; }
  ( . "$d/env.sh"; printf '%s\n' $BOOT_ARGS | { grep -vxE 'rhgb|quiet|' || true; } | tr '\n' ' ' | sed 's/ *$//' )
}

step "Quorate Master for $ARCHES ($ISO_NAME, volume $VOLID)${CIPHER:+, with CIPHER}"
missing=
for a in $ARCHES; do
  for base in fedora el; do
    for f in "$(installer "$base" "$a")" "$(src_repo "$base" "$a")/repodata/repomd.xml"; do
      if [ -e "$f" ]; then echo "  have    ${f#$OUT/}"; else echo "  MISSING ${f#$OUT/}"; missing=1; fi
    done
    x="$OUT/driver-packs/$base-$a/quorate-driver-pack.json"
    [ -e "$x" ] && echo "  extra   ${x#$OUT/}"
  done
  echo "$EDITIONS" | while IFS='|' read -r ed base name; do
    printf '  entry   %-8s %-20s /%s/%s  %s\n' "$a" "$name" "$a" "$base" "$(bootargs "$ed" "$a")"
  done
done
if [ -n "$DRY" ]; then
  [ -z "$missing" ] || echo "  (build the missing parts first: ./build.sh --edition consumer-server|dod-server --arch <arch>)"
  echo "dry run: nothing made"
  exit 0
fi
[ -z "$missing" ] || fail "build the editions first (./build.sh --edition consumer-server --arch A; ./build.sh --edition dod-server --arch A)"
for t in xorriso mcopy mformat cpio gzip rpm2cpio createrepo_c; do command -v "$t" >/dev/null || fail "needs $t"; done

M="$WORK/add"       # what is added to the boot installer's medium
mkdir -p "$M/boot/grub2/themes"

step "The Quorate repositories, kickstarts and updates images, per architecture and base"
# Each base's repository holds only what its two editions name (and need), never debuginfo or the build's other
# packages. CIPHER is SEVA Innovations' proprietary software: on the Master only with --with-cipher
# (QUORATE_WITH_CIPHER=1, for SEVA's own testing; such a medium is never published), and then only in the EL
# repository the DOD entries install from. Without it the DOD entries install without the CIPHER kit package (the
# Control Center then asks for a kit).
pick() {   # pick SOURCE DEST WITH_CIPHER EDITION...
  local src=$1 dest=$2 wc=$3; shift 3
  mkdir -p "$dest"
  for ed in "$@"; do
    ED repo-select "$ed" --arch "$a" --rpms "$src" ${wc:+--with-cipher} || fail "$ed: choosing its Quorate packages failed"
  done | sort -u > "$WORK/pick.txt"
  [ -n "$wc" ] || sed -i '/\/quorate-cipher-[^/]*$/d' "$WORK/pick.txt"
  xargs -a "$WORK/pick.txt" -d '\n' cp -t "$dest/"
  createrepo_c -q "$dest"
  echo "  /${dest#$M/} (from ${src#$OUT/}): $(ls "$dest" | grep -c '\.rpm$') packages"
  ls "$dest" | grep '\.rpm$' | sed 's/^/    /'
}
installer_updates() {   # installer_updates REPO TREE: the installer runtime files of the repository's packages
  local repo=$1 tree=$2 rpm x
  for rpm in "$repo"/*.rpm; do
    rpm -qlp "$rpm" 2>/dev/null | grep -q '^/usr/share/quorate/installer-updates/' || continue
    x="$WORK/x-$(basename "$rpm" .rpm)"; mkdir -p "$x"
    ( cd "$x" && rpm2cpio "$rpm" | cpio -idm --quiet './usr/share/quorate/installer-updates/*' )
    cp -a "$x/usr/share/quorate/installer-updates/." "$tree/"
    echo "installer runtime files: $(basename "$rpm")" >> "$tree/usr/share/quorate/master-updates.txt"
    rm -rf "$x"
  done
}
# The hardware fixes for the installers themselves (H1: USB4/Thunderbolt authorization, no sleep while installing, the
# hardware report): every entry's updates image gets /usr/share/quorate/installer-updates/ of its base's quorate-hardware
# package (installer_updates above); build/hardware-updates.sh writes the same tree from the sources, used where a
# base's repository has no such package (its scripts look at the installer they run in).
HW_TREE=
if [ -f "$ROOT/build/hardware-updates.sh" ]; then
  HW_TREE="$WORK/hardware-updates"
  bash "$ROOT/build/hardware-updates.sh" --out "$HW_TREE" > "$WORK/hardware-updates.log" 2>&1 \
    || { cat "$WORK/hardware-updates.log"; fail "build/hardware-updates.sh failed"; }
  echo "  installer runtime files (build/hardware-updates.sh): $(find "$HW_TREE" -type f | wc -l) files, $(find "$HW_TREE" -type l | wc -l) links"
fi
# The firmware packages of a base: every *-firmware / linux-firmware* / *-ucode* package its two editions name (any
# architecture: they are noarch), from the base's repositories as the plan names them, signatures checked.
firmware_repo() {   # firmware_repo BASE DEST
  local base=$1 dest=$2 a ed plan names keys
  mkdir -p "$dest"
  for a in $ARCHES; do
    for ed in $(echo "$EDITIONS" | awk -F'|' -v b="$base" '$2 == b {print $1}'); do
      bootargs "$ed" "$a" >/dev/null; plan="$WORK/plan-$ed-$a"
      grep -E '^(linux-firmware.*|.*-firmware|.*-ucode.*)$' "$plan/packages.txt" || :
    done
  done | sort -u > "$WORK/fw-$base.txt"
  [ -s "$WORK/fw-$base.txt" ] || { echo "  /firmware/$base: no firmware packages named"; return 0; }
  echo linux-firmware-whence >> "$WORK/fw-$base.txt"
  plan="$WORK/plan-$(echo "$EDITIONS" | awk -F'|' -v b="$base" '$2 == b {print $1; exit}')-$FIRST"
  ( . "$plan/env.sh"; dnf -q --setopt=reposdir="$plan/repos" --releasever="$BASE_RELEASE" --forcearch="$FIRST" download --skip-unavailable --destdir "$dest" $(sort -u "$WORK/fw-$base.txt") ) > "$WORK/fw-$base.log" 2>&1 \
    || { tail -20 "$WORK/fw-$base.log"; fail "downloading $base's firmware packages failed"; }
  # Signatures: the keys the base's repositories name (rpmkeys, a database of their own)
  keys="$WORK/fw-keys-$base"; mkdir -p "$keys"; rpm --dbpath "$keys" --initdb
  sed -n 's/^gpgkey=//p' "$plan"/repos/*.repo | tr ' ' '\n' | grep -E '^https://' | sort -u | while read -r url; do
    curl -fsSL --retry 3 "$url" -o "$keys/key.in" || fail "could not fetch the key $url"
    if grep -q 'BEGIN PGP PUBLIC KEY' "$keys/key.in"; then rpm --dbpath "$keys" --import "$keys/key.in"
    else    # a binary keyring (Fedora's fedora.gpg): one key at a time
      g="$keys/gnupg"; mkdir -p -m 700 "$g"; gpg -q --homedir "$g" --import "$keys/key.in" 2>/dev/null
      for fpr in $(gpg --homedir "$g" --with-colons --list-keys 2>/dev/null | awk -F: '$1 == "fpr" {print $10}'); do
        gpg --homedir "$g" --export --armor "$fpr" > "$keys/one.asc" 2>/dev/null && rpm --dbpath "$keys" --import "$keys/one.asc"
      done
    fi
  done
  for f in "$dest"/*.rpm; do
    rpmkeys --dbpath "$keys" --checksig "$f" | grep -q 'signatures OK$' || fail "$(basename "$f"): signature check failed"
  done
  createrepo_c -q "$dest"
  echo "  /firmware/$base: $(ls "$dest"/*.rpm | wc -l) packages, $(du -sh "$dest" | cut -f1), signatures OK: $(ls "$dest" | grep '\.rpm$' | sed 's/-[0-9].*//' | tr '\n' ' ')"
}
if [ "${QUORATE_MASTER_FIRMWARE:-1}" != 0 ]; then
  for base in fedora el; do firmware_repo "$base" "$WORK/firmware/$base"; done
fi
# Firmware for the installer itself (x-master-firmware, H1's hardware fragment: Wi-Fi/Bluetooth, whose drivers load in
# stage 2, so a newer file in the updates image reaches them; GPU and wired NIC drivers load in the initrd with the
# installer's own firmware). The packages' /usr/lib/firmware files go into that edition's updates images.
master_firmware() {   # master_firmware EDITION ARCH: the package names (selectors resolved like any fragment key)
  python3 - "$ROOT" "$1" "$2" <<'PY'
import importlib.util, sys
from pathlib import Path
root, edition, arch = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
spec = importlib.util.spec_from_file_location("editions", root / "build/editions.py")
ed = importlib.util.module_from_spec(spec); spec.loader.exec_module(ed)
doc = ed.load_edition(edition, root); tags = ed.tags_for(doc, arch, False); known = ed.known_tags(root)
names = []
for ref in ed.fragment_refs(doc, arch):
    frag = ed.load_fragment(ref, root)
    if frag and "x-master-firmware" in frag:
        names += [n for n in ed.selected(frag["x-master-firmware"], tags, f"{ref} x-master-firmware", known) if n not in names]
print(" ".join(names))
PY
}
for a in $ARCHES; do
  for base in fedora el; do
    d="$M/$a/$base"; mkdir -p "$d/ks" "$d/updates"
    if [ "$base" = fedora ]; then pick "$(src_repo fedora "$a")" "$d/quorate-repo" "" consumer-server consumer-desktop
    else pick "$(src_repo el "$a")" "$d/quorate-repo" "$CIPHER" dod-server dod-desktop; fi
    fw="$WORK/firmware/$base"
    pack="$OUT/driver-packs/$base-$a"
    [ -f "$fw/repodata/repomd.xml" ] || fw=
    [ -f "$pack/quorate-driver-pack.json" ] || pack=
    echo "$EDITIONS" | while IFS='|' read -r ed b name; do
      [ "$b" = "$base" ] || continue
      # The kickstart: the medium's paths are this installer's folder on the stick (/run/install/isodir/<arch>/<base>)
      ED kickstart "$ed" --arch "$a" \
        | sed "s|/run/install/repo\b|/run/install/isodir/$a/$base|g" \
        | if [ -z "$CIPHER" ] || [ "$base" = fedora ]; then grep -vx 'quorate-cipher'; else cat; fi > "$d/ks/$ed.ks"
      grep -q "^repo --name=quorate --baseurl=file:///run/install/isodir/$a/$base/quorate-repo\$" "$d/ks/$ed.ks" \
        || fail "$ed ($a): the kickstart's Quorate repository line was not found"
      ! grep -q '/run/install/repo\b' "$d/ks/$ed.ks" || fail "$ed ($a): a medium path was not moved to this installer's folder"
      if [ -n "$fw" ]; then
        sed -i "/^repo --name=quorate --baseurl=/a repo --name=quorate-firmware --baseurl=file:///run/install/isodir/firmware/$base --cost=10" "$d/ks/$ed.ks"
      fi
      if [ -n "$pack" ]; then
        cat >> "$d/ks/$ed.ks" <<EOF
# Quorate Master: the AI driver pack of this medium ($a, $base), for driver installs with no network later.
%post --nochroot --log=/tmp/quorate-ks-master-driver-pack.log
src=/run/install/isodir/$a/$base/quorate-driver-pack
dest="\${ANA_INSTALL_PATH:-/mnt/sysroot}/var/lib/quorate/driver-packs/image"
if [ -f "\$src/quorate-driver-pack.json" ]; then
  mkdir -p "\$dest"
  cp -a "\$src"/. "\$dest"/
  chmod 755 "\$dest"
  echo "AI driver pack copied: \$(du -sh "\$dest" | cut -f1)"
  if [ -f "\$src/LICENSES/NVIDIA-LICENSE.txt" ]; then
    install -D -m 0644 "\$src/LICENSES/NVIDIA-LICENSE.txt" \\
      "\${ANA_INSTALL_PATH:-/mnt/sysroot}/usr/share/licenses/quorate-driver-pack/NVIDIA-LICENSE.txt"
  fi
fi
cp /tmp/quorate-ks-master-driver-pack.log "\${ANA_INSTALL_PATH:-/mnt/sysroot}/root/" 2>/dev/null || :
%end
EOF
      fi
      # The updates image: the edition's identity + the installer runtime files of the base's Quorate packages
      # (+ firmware). Anaconda copies it over the installer's root before stage 2 starts.
      rpm=$(ls "$d/quorate-repo"/quorate-release-"$ed"-[0-9]*.rpm | head -1)
      u="$WORK/u-$ed-$a"; mkdir -p "$u/tree/usr/share/quorate"
      ( cd "$u" && rpm2cpio "$rpm" | cpio -idm --quiet )
      installer_updates "$d/quorate-repo" "$u/tree"
      # the base's own quorate-hardware package first; the source tree (build/hardware-updates.sh) when it has none
      if [ -n "$HW_TREE" ] && ! grep -q '^installer runtime files' "$u/tree/usr/share/quorate/master-updates.txt" 2>/dev/null; then
        cp -a "$HW_TREE/." "$u/tree/"
        echo "installer runtime files: build/hardware-updates.sh (quorate-hardware)" >> "$u/tree/usr/share/quorate/master-updates.txt"
      fi
      for name in $(master_firmware "$ed" "$a"); do
        f=$(ls "$WORK/firmware/$base/$name"-[0-9]*.rpm 2>/dev/null | head -1)
        [ -n "$f" ] || fail "$ed ($a): x-master-firmware names $name, which is not in /firmware/$base (QUORATE_MASTER_FIRMWARE=0?)"
        ( cd "$u/tree" && rpm2cpio "$f" | cpio -idm --quiet './usr/lib/firmware/*' )
        echo "installer firmware: $(basename "$f" .rpm)" >> "$u/tree/usr/share/quorate/master-updates.txt"
      done
      # The installer's /usr/lib/os-release (a link into os-release.d) becomes this edition's; /etc/quorate/edition too.
      install -D -m 0644 "$u/usr/lib/os-release.d/os-release-$ed" "$u/tree/usr/lib/os-release"
      install -D -m 0644 /dev/stdin "$u/tree/etc/quorate/edition" <<< "$ed"
      echo "identity: $ed (quorate-release-$ed), Quorate Master $SHORT$SUFFIX, $a" >> "$u/tree/usr/share/quorate/master-updates.txt"
      ( cd "$u/tree" && find . | cpio -o -H newc --quiet | gzip -9 ) > "$d/updates/$ed.img"
      echo "  /$a/$base/ks/$ed.ks, /$a/$base/updates/$ed.img ($(du -h "$d/updates/$ed.img" | cut -f1)): $(sed -n 's/^PRETTY_NAME=//p' "$u/tree/usr/lib/os-release")$(grep -c '^installer runtime' "$u/tree/usr/share/quorate/master-updates.txt" | sed 's/^0$//; s/^\([1-9]\)/, installer runtime files from \1 package(s)/')"
      rm -rf "$u"
    done
  done
done
if [ -z "$CIPHER" ]; then
  ! find "$M" -name 'quorate-cipher-*' | grep -q . || fail "the CIPHER package is on the medium"
  echo "  CIPHER: left out (--with-cipher to include it)"
else
  ! find "$M"/*/fedora -name 'quorate-cipher-*' | grep -q . || fail "the CIPHER package is in a consumer repository"
  for a in $ARCHES; do
    c=$(ls "$M/$a/el/quorate-repo"/quorate-cipher-[0-9]*.rpm 2>/dev/null | head -1)
    [ -n "$c" ] || fail "--with-cipher, but no CIPHER package for $a (build dod-server for $a with the kit in src/cipher/kit/)"
    rpm -qlp "$c" | grep -q '/usr/share/quorate/cipher/CIPHER-.*\.zip$' \
      || fail "$(basename "$c") holds no CIPHER kit (put CIPHER-<version>.zip in src/cipher/kit/, rebuild dod-server for $a)"
    echo "  CIPHER ($a): $(basename "$c"), kit $(rpm -qlp "$c" | sed -n 's|.*/\(CIPHER-.*\.zip\)$|\1|p')"
  done
  cat > "$M/SEVA-INNOVATIONS-ONLY.txt" <<EOF
This Quorate Master carries CIPHER, SEVA Innovations' proprietary software (the quorate-cipher package in the
DOD entries' repositories). It is for SEVA Innovations' own testing only: do not publish, share or hand it out.
EOF
  echo "  CIPHER: included in the DOD entries (--with-cipher): for SEVA Innovations' own use, never publish this medium"
fi

step "The GRUB menu (and the Quorate theme when quorate-grub2-theme is there)"
THEME=
trpm=$(ls "$(src_repo fedora "$FIRST")"/quorate-grub2-theme-[0-9]*.rpm 2>/dev/null | head -1 || true)
if [ -n "$trpm" ] && command -v grub2-mkfont >/dev/null; then
  t="$WORK/theme"; mkdir -p "$t"
  ( cd "$t" && rpm2cpio "$trpm" | cpio -idm --quiet )
  if [ -d "$t/usr/share/grub/themes/quorate" ]; then
    q="$M/boot/grub2/themes/quorate"
    cp -a "$t/usr/share/grub/themes/quorate" "$q"
    # The Master's entries are longer than an installed system's: a wider menu (at 800x600 too)
    sed -i 's/^\(    width = \)44%/\162%/' "$q/theme.txt"
    sed -i "s/^\(    height = \)48%/\158%/" "$q/theme.txt"
    font=$(fc-match -f '%{file}' 'Inter:style=Regular' 2>/dev/null || true)
    if [ -n "$font" ] && grub2-mkfont -s 16 -n "Inter Regular 16" -o "$q/inter-16.pf2" "$font" 2>/dev/null; then
      THEME=1; echo "  theme: quorate (font $(basename "$font"))"
      # One theme per architecture: its own line naming the medium and the machines its menu is for
      for a in $ARCHES; do
        case "$a" in x86_64) m="x86_64 machines (AMD Ryzen AI Max and other PCs)" ;; aarch64) m="ARM64 machines (NVIDIA GB10)" ;; esac
        { cat "$q/theme.txt"; cat <<EOF

+ label {
    left = 6%
    top = 22%
    width = 80%
    height = 24
    text = "Quorate Master $SHORT${SUFFIX:+ ${SUFFIX#-}} · $m${CIPHER:+ · SEVA Innovations only (CIPHER)}"
    font = "Inter Regular 16"
    color = "#8A94A8"
}
EOF
        } > "$q/theme-$a.txt"
      done
    fi
  fi
fi
[ -n "$THEME" ] || echo "  theme: none (quorate-grub2-theme or grub2-mkfont/Inter missing): plain menu"

# Every entry: no GPT root auto-discovery. Booted from a USB stick (DD mode) through its EFI partition, GRUB tells the
# installers' systemd which disk it came from, and their initrd then also waits for a "GPT auto root" that an
# installer never has; on a slow boot it gives up after 90 s, before Anaconda has found its stage 2 (seen in QEMU with
# r4 and r5 alike). Anaconda's own root is untouched by this.
NOAUTO="rd.systemd.gpt_auto=0 systemd.gpt_auto=0"
entry() {   # entry TITLE LOOP ARCH BASE KS_EDITION UPDATES_EDITION TAB ARGS...: one menu entry booting the installer
  local title=$1 loop=$2 a=$3 base=$4 ed=$5 upd=$6 tab=$7; shift 7   # nested at /ARCH/BASE
  local iso="hd:LABEL=$VOLID:/$a/$base/installer.iso" ks=""
  [ -n "$ed" ] && ks=" inst.ks=hd:LABEL=$VOLID:/$a/$base/ks/$ed.ks"
  [ -n "$upd" ] && ks="$ks inst.updates=hd:LABEL=$VOLID:/$a/$base/updates/$upd.img"
  cat <<EOF
${tab}menuentry '$title' --class fedora --class gnu-linux --class gnu --class os {
${tab}	linux ($loop)/images/pxeboot/vmlinuz inst.stage2=$iso$ks $* $NOAUTO
${tab}	initrd ($loop)/images/pxeboot/initrd.img
${tab}}
EOF
}
loopname() { echo "q${1:0:1}${2:0:1}"; }     # GRUB's loopback device of an installer: qxf qxe qaf qae
arch_menu() {   # the entries of one architecture
  local a=$1 tab=$2 an
  case "$a" in x86_64) an=x86_64 ;; aarch64) an=ARM64 ;; esac
  echo "${tab}loopback $(loopname "$a" fedora) /$a/fedora/installer.iso"
  echo "${tab}loopback $(loopname "$a" el) /$a/el/installer.iso"
  if [ -n "$THEME" ]; then echo "${tab}set theme=(\$root)/boot/grub2/themes/quorate/theme-$a.txt"; fi
  echo "$EDITIONS" | while IFS='|' read -r ed base name; do
    args=$(bootargs "$ed" "$a")
    fips=; [[ " $args " == *" fips=1 "* ]] && fips=" · FIPS"
    entry "Install $name $SHORT$fips${TWO:+ ($an)}" "$(loopname "$a" "$base")" "$a" "$base" "$ed" "$ed" "$tab" $args quiet
  done
  echo "${tab}submenu 'Test options${TWO:+ ($an)} -->' {"
  echo "$EDITIONS" | while IFS='|' read -r ed base name; do
    args=$(bootargs "$ed" "$a")
    entry "$name: basic graphics" "$(loopname "$a" "$base")" "$a" "$base" "$ed" "$ed" "$tab	" $args nomodeset quiet
    entry "$name: text install" "$(loopname "$a" "$base")" "$a" "$base" "$ed" "$ed" "$tab	" $args inst.text quiet
  done
  entry "Check this medium, then install Quorate Server" "$(loopname "$a" fedora)" "$a" fedora consumer-server consumer-server "$tab	" \
    $(bootargs consumer-server "$a") rd.live.check quiet
  entry "Rescue a Quorate system (Fedora based)" "$(loopname "$a" fedora)" "$a" fedora "" consumer-server "$tab	" \
    $(bootargs consumer-server "$a") inst.rescue quiet
  entry "Rescue a Quorate DOD system (AlmaLinux based, FIPS mode)" "$(loopname "$a" el)" "$a" el "" dod-server "$tab	" \
    $(bootargs dod-server "$a") inst.rescue quiet
  echo "${tab}}"
}
TWO=; [ "$ARCHES" = "x86_64 aarch64" ] && TWO=1
{
  cat <<EOF
# Quorate Master $SHORT$SUFFIX ($ARCHES): every edition on one medium. Made by build/master.sh.
# One file for every GRUB that reads it (x86_64 UEFI and BIOS, ARM64 UEFI): \$grub_cpu picks the menu.
set default=0
set timeout=60
function load_video {
  insmod all_video
}
load_video
set gfxpayload=keep
insmod gzio
insmod part_gpt
insmod iso9660
insmod loopback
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
  if [ -n "$TWO" ]; then
    echo 'if [ "$grub_cpu" = "arm64" ]; then'
    arch_menu aarch64 "  "
    echo 'else'
    arch_menu x86_64 "  "
    echo 'fi'
  else
    case "$ARCHES" in x86_64) cpu='[ "$grub_cpu" = "x86_64" -o "$grub_cpu" = "i386" ]' ;; aarch64) cpu='[ "$grub_cpu" = "arm64" ]' ;; esac
    echo "if $cpu; then"
    arch_menu "$ARCHES" "  "
    echo 'else'
    echo "  menuentry 'This Quorate Master is for $ARCHES machines only' { true }"
    echo 'fi'
  fi
  cat <<'EOF'
if [ "$grub_platform" = "efi" ]; then
  menuentry 'UEFI firmware settings' --id 'uefi-firmware' {
  	fwsetup
  }
fi
EOF
} > "$WORK/grub.cfg"
grep -cE '^[[:space:]]*menuentry' "$WORK/grub.cfg" | sed 's/^/  menu entries (all architectures): /'

step "The EFI system partition (shim + GRUB of each architecture's Fedora installer, one grub.cfg)"
esp_of() {   # esp_of ISO DEST: the installer's EFI boot image (appended partition or images/efiboot.img)
  local x="$WORK/bootimgs-$(basename "$(dirname "$(dirname "$1")")")" f
  mkdir -p "$x"
  xorriso -osirrox on -indev "$1" -extract_boot_images "$x/" >/dev/null 2>&1 || true
  f=$( (ls "$x"/*uefi*.img "$x"/gpt_part2_efi.img "$x"/*efi*part*.img 2>/dev/null || true) | head -1)
  if [ -z "$f" ]; then xorriso -osirrox on -indev "$1" -extract /images/efiboot.img "$x/efiboot.img" >/dev/null 2>&1 || true; f="$x/efiboot.img"; fi
  [ -s "$f" ] || fail "no EFI boot image in $1 ($(ls "$x" | tr '\n' ' '))"
  cp "$f" "$2" && chmod u+w "$2"
}
mkdir -p "$WORK/esp/EFI/BOOT"
for a in $ARCHES; do
  esp_of "$(installer fedora "$a")" "$WORK/esp-$a.img"
  MTOOLS_SKIP_CHECK=1 mcopy -s -n -i "$WORK/esp-$a.img" '::/EFI/BOOT/*' "$WORK/esp/EFI/BOOT/"
  echo "  from the $a installer: $(MTOOLS_SKIP_CHECK=1 mdir -b -i "$WORK/esp-$a.img" ::/EFI/BOOT | xargs -n1 basename | tr '\n' ' ')"
done
cp "$WORK/grub.cfg" "$WORK/esp/EFI/BOOT/grub.cfg"
[ -e "$WORK/esp/EFI/BOOT/BOOT.conf" ] && cp "$WORK/grub.cfg" "$WORK/esp/EFI/BOOT/BOOT.conf"
kb=$(( $(du -sk "$WORK/esp" | cut -f1) + 2048 )); kb=$(( (kb + 1023) / 1024 * 1024 ))
[ "$kb" -ge 16384 ] || kb=16384
dd if=/dev/zero of="$WORK/efiboot.img" bs=1k count=0 seek="$kb" status=none
if command -v mkfs.fat >/dev/null; then mkfs.fat -n ANACONDA "$WORK/efiboot.img" >/dev/null
else MTOOLS_SKIP_CHECK=1 mformat -i "$WORK/efiboot.img" -v ANACONDA ::; fi
MTOOLS_SKIP_CHECK=1 mcopy -s -i "$WORK/efiboot.img" "$WORK/esp/EFI" ::/
MTOOLS_SKIP_CHECK=1 mdir -/ -b -i "$WORK/efiboot.img" ::/EFI/BOOT | sed 's|^::/EFI/BOOT/|  |' | grep -iE '\.efi$|\.cfg$|\.conf$' | tr '\n' ' '; echo
echo "  EFI system partition: $((kb / 1024)) MiB"

step "The medium (xorriso: $(basename "$(dirname "$(dirname "$BOOT_ISO")")")'s boot setup replayed, the installers nested)"
mkdir -p "$OUT"
ISO="$OUT/$ISO_NAME"
rm -f "$ISO" "$ISO.sha256"
args=(-indev "$BOOT_ISO" -outdev "$ISO" -boot_image any replay -volid "$VOLID"
      -publisher "Quorate OS${CIPHER:+ - SEVA Innovations internal, carries CIPHER: do not distribute}"
      -update "$WORK/grub.cfg" /EFI/BOOT/grub.cfg)
xorriso -indev "$BOOT_ISO" -ls /boot/grub2 2>/dev/null | grep -qx "'grub.cfg'" && args+=(-update "$WORK/grub.cfg" /boot/grub2/grub.cfg)
# The boot installer's own copy of its installer goes (it is nested like every other); what El Torito and BIOS GRUB
# use stays (images/eltorito.img, boot/, EFI/).
gone=()
have=$(xorriso -indev "$BOOT_ISO" -ls / -ls /images 2>/dev/null | tr -d "'")
for p in images/install.img images/pxeboot .treeinfo .discinfo; do
  grep -qx "${p#*/}" <<< "$have" && gone+=("/$p")
done
[ "${#gone[@]}" -eq 0 ] || args+=(-rm_r "${gone[@]}" --)
for a in $ARCHES; do
  for base in fedora el; do args+=(-map "$(installer "$base" "$a")" "/$a/$base/installer.iso"); done
  for base in fedora el; do
    [ -f "$OUT/driver-packs/$base-$a/quorate-driver-pack.json" ] && args+=(-map "$OUT/driver-packs/$base-$a" "/$a/$base/quorate-driver-pack")
  done
done
for base in fedora el; do
  [ -f "$WORK/firmware/$base/repodata/repomd.xml" ] && args+=(-map "$WORK/firmware/$base" "/firmware/$base")
done
for p in "$M"/*; do args+=(-map "$p" "/$(basename "$p")"); done
# The EFI system partition: where the boot installer keeps it (x86_64 lorax 40: appended partition 2; aarch64 lorax:
# images/efiboot.img in the tree, the El Torito EFI image).
efipath=$(xorriso -indev "$BOOT_ISO" -report_el_torito plain 2>/dev/null | awk '$1 == "El" && $3 == "img" && $4 == "path" && $7 ~ /efiboot/ {print $7; exit}')
if [ -n "$efipath" ]; then args+=(-update "$WORK/efiboot.img" "$efipath")
else args+=(-append_partition 2 C12A7328-F81F-11D2-BA4B-00A0C93EC93B "$WORK/efiboot.img"); fi
# Files of 4 GiB or more need ISO 9660 level 3 (none expected: each installer is about 1 GB)
if find -L "$M" "$OUT"/lorax-*/images/boot.iso "$WORK/firmware" "$OUT/driver-packs" -size +4194303k 2>/dev/null | grep -q .; then args+=(-compliance iso_9660_level=3); fi
xorriso "${args[@]}" > "$WORK/xorriso.log" 2>&1 || { tail -30 "$WORK/xorriso.log"; fail "xorriso failed"; }
grep -vE "^xorriso : UPDATE" "$WORK/xorriso.log" | grep -E "SORRY|FAILURE|WARNING|produced|Written|completed" || :
if command -v implantisomd5 >/dev/null; then
  implantisomd5 --force "$ISO" >/dev/null && echo "  checksum for 'Check this medium' implanted (implantisomd5)"
fi
( cd "$OUT" && sha256sum "$ISO_NAME" > "$ISO_NAME.sha256" )
ls -l "$ISO"; cat "$OUT/$ISO_NAME.sha256"
echo "Write it in DD mode (Rufus: DD image). Secure Boot: Fedora's shim and GRUB start the medium; the DOD entries boot"
echo "AlmaLinux kernels, which Fedora's shim does not trust: turn Secure Boot off to install the DOD editions from it."
[ -z "$CIPHER" ] || echo "This medium carries CIPHER (SEVA Innovations): for SEVA's own testing, never publish it."
