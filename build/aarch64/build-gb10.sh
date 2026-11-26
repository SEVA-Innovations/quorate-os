#!/bin/bash
# EXPERIMENTAL (S6) - the GB10 repository for the aarch64 Quorate installer: NVIDIA's patched kernel and the open GPU
# kernel modules built for it, as RPMs in a repository the installer installs from on a GB10 machine
# (editions/fragments/gb10.yaml). Reproducible: every source is pinned in build/aarch64/gb10-versions.env.
#
#   build/aarch64/build-gb10.sh --base el|fedora [--source redhat|nvidia] [--pages 4k|64k] [--bundle-nvidia]
#                               [--print] [--inside]
#     --base el       Quorate DOD Server (AlmaLinux 10 aarch64); default source: redhat
#     --base fedora   Quorate Server (Fedora 45 aarch64);         default source: nvidia
#     --source redhat Red Hat's RHEL 10 GB10 kernel tree (RH_GB10_TAG): `make dist-rpms`
#     --source nvidia NVIDIA's DGX OS kernel (NVK_TAG): its Ubuntu config annotations + fedora-gb10.config,
#                     `make binrpm-pkg`
#     --pages 64k     kernel-64k instead of 4 KiB pages (default: GB10_PAGES)
#     --bundle-nvidia also download NVIDIA's driver userspace and the container toolkit into the repository, for an
#                     offline image (check NVIDIA's driver licence before shipping such an image)
#     --print         say what would be done, build nothing
# Output: $QUORATE_OUT (out/) /gb10/<base><release>-aarch64/gb10-repo (+ logs/build-gb10-<base>.log)
#
# Where to run it: an aarch64 machine with Docker or Podman (any arm64 Linux box or cloud VM; a GB10 under DGX OS is
# ideal and takes well under an hour). On x86_64 it runs under qemu-user emulation (binfmt): it works, but a kernel
# takes many hours there; it was NOT built on Quorate's x86_64 build host (no ISO, no kernel in wave 2).
# Cross-compiling on x86_64 (kernel-ark's dist-cross-aarch64-rpms) is possible for --source redhat on a Fedora host,
# but modules for it would then be built with a different compiler than the target's: not used.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
# shellcheck source=gb10-versions.env
. "$HERE/gb10-versions.env"
OUT=${QUORATE_OUT:-$ROOT/out}
BASE= SOURCE= PAGES=$GB10_PAGES BUNDLE= PRINT= INSIDE=
while [ $# -gt 0 ]; do
  case "$1" in
    --base) BASE=$2; shift ;;
    --source) SOURCE=$2; shift ;;
    --pages) PAGES=$2; shift ;;
    --bundle-nvidia) BUNDLE=1 ;;
    --print) PRINT=1 ;;
    --inside) INSIDE=1 ;;
    -h|--help) sed -n '2,25p' "$0"; exit 0 ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done
case "$BASE" in el) SOURCE=${SOURCE:-redhat}; CONTAINER=$EL_CONTAINER; TAG=el10; DRIVER=$NVIDIA_EL_VERSION ;;
                fedora) SOURCE=${SOURCE:-nvidia}; CONTAINER=$FEDORA_CONTAINER; TAG=fedora45; DRIVER=$NVIDIA_FEDORA_VERSION ;;
                *) echo "--base el|fedora" >&2; exit 2 ;; esac
case "$SOURCE" in redhat|nvidia) ;; *) echo "--source redhat|nvidia" >&2; exit 2 ;; esac
case "$PAGES" in 4k|64k) ;; *) echo "--pages 4k|64k" >&2; exit 2 ;; esac
if [ "$SOURCE" = nvidia ] && [ "$PAGES" = 64k ]; then FLAVOUR=nvidia-64k; else FLAVOUR=nvidia; fi
# Red Hat's tree: BUILDOPTS replaces the tree's own list (which drops the 4 KiB kernel): keep what it drops, and pick
# the page size. No debug kernels, no debuginfo (hours less).
RH_OPTS="-realtime -realtime_arm64_64k -zfcpdump -automotive -debug -debuginfo"
if [ "$PAGES" = 4k ]; then RH_OPTS="$RH_OPTS -arm64_64k"; else RH_OPTS="$RH_OPTS -arm64_4k"; fi

if [ -n "$PRINT" ]; then
  echo "base: $BASE ($CONTAINER, linux/arm64); kernel source: $SOURCE; pages: $PAGES; driver: $DRIVER"
  if [ "$SOURCE" = redhat ]; then
    echo "kernel: git clone --filter=blob:none --branch $RH_GB10_TAG $RH_GB10_REPO"
    echo "        make dist-get-buildreqs; make dist-rpms BUILDOPTS=\"$RH_OPTS\""
  else
    echo "kernel: git clone --depth 1 --branch $NVK_TAG $NVK_REPO"
    echo "        debian/scripts/misc/annotations --file debian.nvidia/config/annotations --arch arm64 --flavour $FLAVOUR --export"
    echo "        merge_config.sh fedora-gb10.config; make olddefconfig; make binrpm-pkg"
  fi
  echo "modules: kmod-nvidia-open-gb10.spec (open-gpu-kernel-modules $DRIVER)"
  echo "output: $OUT/gb10/$TAG-aarch64/gb10-repo"
  exit 0
fi

if [ -z "$INSIDE" ]; then
  mkdir -p "$OUT/gb10/$TAG-aarch64" "$OUT/logs"
  engine=$(command -v docker || command -v podman)
  host_arch=$(uname -m)
  if [ "$host_arch" != aarch64 ] && [ ! -e /proc/sys/fs/binfmt_misc/qemu-aarch64 ]; then
    echo "This is $host_arch: emulation is needed first (docs/decisions/build.md, section 6)." >&2; exit 1
  fi
  [ "$host_arch" = aarch64 ] || echo "Warning: building a kernel under emulation on $host_arch takes many hours." >&2
  args=(run --rm --platform linux/arm64 --network host -v "$ROOT:/quorate:ro" -v "$OUT/gb10/$TAG-aarch64:/out"
        -e "QUORATE_OUT=/out")
  for v in HTTPS_PROXY https_proxy NO_PROXY no_proxy; do [ -n "${!v:-}" ] && args+=(-e "$v=${!v}"); done
  [ -n "${QUORATE_CA:-}" ] && args+=(-v "$(realpath "$QUORATE_CA"):/quorate-ca.crt:ro")
  opts=(--base "$BASE" --source "$SOURCE" --pages "$PAGES"); [ -n "$BUNDLE" ] && opts+=(--bundle-nvidia)
  "$engine" "${args[@]}" "$CONTAINER" bash /quorate/build/aarch64/build-gb10.sh "${opts[@]}" --inside \
    2>&1 | tee "$OUT/logs/build-gb10-$BASE.log"
  exit "${PIPESTATUS[0]}"
fi

# ------------------------------------------------------------------------------------------------ in the container
[ "$(uname -m)" = aarch64 ] || { echo "the build runs in an aarch64 container" >&2; exit 1; }
if [ -f /quorate-ca.crt ]; then cp /quorate-ca.crt /etc/pki/ca-trust/source/anchors/ && update-ca-trust; fi
WORK=$(mktemp -d /var/tmp/gb10.XXXX)
REPO=/out/gb10-repo
mkdir -p "$REPO"
JOBS=$(nproc)
step() { echo; echo "== $*"; }
step "tools"
dnf -y -q install git make gcc rpm-build rpmdevtools createrepo_c dnf-plugins-core python3 bc bison flex \
  elfutils-libelf-devel openssl-devel openssl dwarves perl rsync kmod hostname zstd xz tar findutils curl
if [ "$BASE" = el ]; then dnf config-manager --set-enabled crb; dnf -y -q install epel-release; fi

step "kernel ($SOURCE, $PAGES pages)"
cd "$WORK"
if [ "$SOURCE" = redhat ]; then
  git clone -q --filter=blob:none --branch "$RH_GB10_TAG" "$RH_GB10_REPO" kernel
  cd kernel
  : > localversion                      # no git hash in the version (Red Hat's article does the same)
  missing=$(make dist-get-buildreqs 2>/dev/null | sed -n 's/^Missing dependencies://p')
  [ -z "$missing" ] || dnf -y -q install $missing
  make -j"$JOBS" dist-rpms BUILDOPTS="$RH_OPTS"
  find redhat/rpm/RPMS -name '*.rpm' -exec cp {} "$REPO/" \;
  KREL=$(rpm -qp --qf '%{VERSION}-%{RELEASE}.%{ARCH}\n' "$REPO"/kernel-core-[0-9]*.rpm | head -n 1)
  [ "$PAGES" = 64k ] && KREL="$KREL+64k"
  UNAME=1
else
  git clone -q --depth 1 --branch "$NVK_TAG" "$NVK_REPO" kernel
  cd kernel
  python3 debian/scripts/misc/annotations --file debian.nvidia/config/annotations --arch arm64 \
    --flavour "$FLAVOUR" --export > .config
  scripts/kconfig/merge_config.sh -m .config "$HERE/fedora-gb10.config"
  [ "$PAGES" = 64k ] && scripts/config --disable ARM64_4K_PAGES --enable ARM64_64K_PAGES
  make olddefconfig
  make -j"$JOBS" binrpm-pkg
  find . -path '*rpmbuild/RPMS/*' -name '*.rpm' -exec cp {} "$REPO/" \;
  KREL=$(make -s kernelrelease)
  UNAME=0
fi
echo "kernel release: $KREL"

step "open GPU kernel modules $DRIVER for $KREL"
dnf -y -q install "$REPO"/kernel-devel-*.rpm || rpm -i --nodeps "$REPO"/kernel-devel-*.rpm
mkdir -p "$WORK/rpmbuild/SOURCES"
curl -fsSL "$OPEN_GPU_MODULES/$DRIVER.tar.gz" -o "$WORK/rpmbuild/SOURCES/$DRIVER.tar.gz"
rpmbuild -bb --define "_topdir $WORK/rpmbuild" --define "kernel_release $KREL" --define "driver_version $DRIVER" \
  --define "uname_provides $UNAME" "$HERE/kmod-nvidia-open-gb10.spec"
find "$WORK/rpmbuild/RPMS" -name '*.rpm' -exec cp {} "$REPO/" \;

if [ -n "$BUNDLE" ]; then
  step "NVIDIA's driver userspace $DRIVER and the container toolkit (for an offline image)"
  mkdir -p /etc/yum.repos.d
  curl -fsSL "$NVIDIA_CTK_REPO" -o /etc/yum.repos.d/nvidia-container-toolkit.repo
  if [ "$BASE" = el ]; then
    curl -fsSL "$NVIDIA_EL_REPO/cuda-rhel10.repo" -o /etc/yum.repos.d/cuda-rhel10.repo
    pkgs="nvidia-driver-3:$DRIVER nvidia-driver-libs-3:$DRIVER nvidia-driver-cuda-3:$DRIVER nvidia-driver-cuda-libs-3:$DRIVER nvidia-kmod-common-3:$DRIVER nvidia-modprobe-3:$DRIVER nvidia-persistenced-3:$DRIVER"
  else
    dnf -y -q install "$RPMFUSION_NONFREE"
    pkgs="xorg-x11-drv-nvidia-3:$DRIVER xorg-x11-drv-nvidia-libs-3:$DRIVER xorg-x11-drv-nvidia-cuda-3:$DRIVER xorg-x11-drv-nvidia-cuda-libs-3:$DRIVER xorg-x11-drv-nvidia-kmodsrc-3:$DRIVER"
  fi
  ( cd "$REPO" && dnf -y -q download --resolve --arch aarch64,noarch $pkgs nvidia-container-toolkit \
      --exclude 'kmod-nvidia*-dkms' --exclude 'akmod-nvidia*' --exclude 'kernel*' )
fi

step "repository"
createrepo_c -q "$REPO"
{ echo "kernel_release=$KREL"; echo "source=$SOURCE"; echo "pages=$PAGES"; echo "driver=$DRIVER"
  echo "built=$(date -u +%Y-%m-%dT%H:%M:%SZ)"; } > "$REPO/GB10-BUILD.txt"
ls -1 "$REPO"
