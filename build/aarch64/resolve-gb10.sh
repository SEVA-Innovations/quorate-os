#!/bin/bash
# EXPERIMENTAL (S6): resolve the GB10 package set for aarch64, in an arm64 container (native, or under qemu-user
# emulation on x86_64), without building anything big: the gb10 fragment's packages, NVIDIA's driver at the pinned
# version (EL 10: NVIDIA's CUDA repository for sbsa; Fedora 45: RPM Fusion) and the container toolkit, with a
# stand-in for kmod-nvidia-open-gb10 (same Provides, no modules) so the driver resolves against OUR kernel module and
# never pulls NVIDIA's DKMS or RPM Fusion's akmod; and the kernel build tools.
#   build/aarch64/resolve-gb10.sh [el] [fedora]      -> out/logs/resolve-gb10-<base>.log
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
. "$HERE/gb10-versions.env"
OUT=${QUORATE_OUT:-$ROOT/out}
MIRROR=${QUORATE_DOCKERHUB_MIRROR:-mirror.gcr.io}
BASES=("$@"); [ ${#BASES[@]} -gt 0 ] || BASES=(el fedora)
CA=${QUORATE_CA:-}; [ -z "$CA" ] && [ -f /root/.ccr/ca-bundle.crt ] && CA=/root/.ccr/ca-bundle.crt

if [ "${1:-}" = --inside ]; then
  base=$2
  [ -f /quorate-ca.crt ] && cp /quorate-ca.crt /etc/pki/ca-trust/source/anchors/ && update-ca-trust
  echo "arch: $(uname -m); $(. /etc/os-release; echo "$PRETTY_NAME")"
  dnf -y -q install rpm-build createrepo_c >/dev/null
  curl -fsSL "$NVIDIA_CTK_REPO" | sed '/experimental/,$d' > /etc/yum.repos.d/nvidia-container-toolkit.repo
  if [ "$base" = el ]; then
    ver=$NVIDIA_EL_VERSION
    curl -fsSL "$NVIDIA_EL_REPO/cuda-rhel10.repo" -o /etc/yum.repos.d/cuda-rhel10.repo
    dnf -y -q install epel-release >/dev/null; dnf config-manager --set-enabled crb
    frag="linux-firmware rdma-core libibverbs-utils ethtool pciutils mokutil dracut"
    nvidia="nvidia-driver-3:$ver nvidia-driver-cuda-3:$ver nvidia-persistenced-3:$ver nvidia-container-toolkit"
  else
    ver=$NVIDIA_FEDORA_VERSION
    dnf -y -q install "$RPMFUSION_NONFREE" >/dev/null
    frag="linux-firmware rdma-core libibverbs-utils ethtool pciutils mokutil dracut realtek-firmware mt7xxx-firmware"
    nvidia="xorg-x11-drv-nvidia-3:$ver xorg-x11-drv-nvidia-cuda-3:$ver nvidia-container-toolkit"
  fi
  # The stand-in for kmod-nvidia-open-gb10: the real spec's Provides/Conflicts, no files.
  mkdir -p /tmp/stub/SPECS /tmp/stub-repo
  sed -e '/^Source0:/d' -e '/^BuildRequires:/d' -e '/^%if /,/^%endif/d' -e '/^%prep/,/^%changelog/d' \
      "$HERE/kmod-nvidia-open-gb10.spec" > /tmp/stub/SPECS/stub.spec
  printf '%%files\n%%changelog\n' >> /tmp/stub/SPECS/stub.spec
  rpmbuild -bb -D "_topdir /tmp/stub" -D "driver_version $ver" -D "kernel_release 0-stub" -D "uname_provides 0" \
    /tmp/stub/SPECS/stub.spec >/dev/null
  cp /tmp/stub/RPMS/*/*.rpm /tmp/stub-repo/ && createrepo_c -q /tmp/stub-repo
  echo "stand-in: $(rpm -qp --provides /tmp/stub-repo/*.rpm | grep nvidia-kmod)"
  echo "--- the GB10 set (fragment + NVIDIA driver $ver + toolkit + our module)"
  dnf -y --assumeno --repofrompath=gb10,file:///tmp/stub-repo --setopt=gb10.gpgcheck=0 \
      --exclude='kmod-nvidia*-dkms' --exclude='akmod-nvidia*' \
      install $frag $nvidia kmod-nvidia-open-gb10 > /tmp/set.log 2>&1 || true
  grep -q "Operation aborted\|Transaction Summary\|Total download size" /tmp/set.log \
    || { tail -25 /tmp/set.log; echo "RESOLVE FAILED"; exit 1; }
  grep -E "^ +(kmod-nvidia|akmod|nvidia-driver |xorg-x11-drv-nvidia |nvidia-kmod-common|nvidia-container-toolkit |linux-firmware |realtek-firmware|mt7xxx)" /tmp/set.log | awk '{print "  "$1" "$3}' | sort -u
  ! grep -qE "^ +(kmod-nvidia-open-dkms|kmod-nvidia-latest-dkms|akmod-nvidia|kernel-core) " /tmp/set.log \
    || { echo "RESOLVE FAILED: NVIDIA's DKMS/akmod or a distribution kernel would come in"; exit 1; }
  grep -E "^(Install|Upgrade) +[0-9]+ Packages|^Total download size|^Total size|Installing:|packages to install" /tmp/set.log | head -3
  echo "--- kernel build tools"
  dnf -y --assumeno install git make gcc rpm-build rpmdevtools bc bison flex elfutils-libelf-devel openssl-devel \
      dwarves perl python3 rsync kmod hostname zstd > /tmp/tools.log 2>&1 || true
  grep -qE "Transaction Summary|Total download size|Operation aborted" /tmp/tools.log \
    && ! grep -q "No match for argument" /tmp/tools.log && echo "  resolve" || { tail -10 /tmp/tools.log; exit 1; }
  echo "RESOLVED ($base, aarch64)"
  exit 0
fi

mkdir -p "$OUT/logs"
for base in "${BASES[@]}"; do
  case "$base" in el) image=$MIRROR/library/almalinux:10 ;; fedora) image=$MIRROR/library/fedora:45 ;;
                  *) echo "el or fedora" >&2; exit 2 ;; esac
  platform=(--platform linux/arm64)
  if [ "$(uname -m)" != aarch64 ] && [ ! -e /proc/sys/fs/binfmt_misc/qemu-aarch64 ]; then
    echo "arm64 emulation is needed (docs/decisions/build.md, section 6)" >&2; exit 1
  fi
  args=(run --rm "${platform[@]}" --network host -v "$ROOT:/quorate:ro")
  for v in HTTPS_PROXY https_proxy NO_PROXY no_proxy; do [ -n "${!v:-}" ] && args+=(-e "$v=${!v}"); done
  [ -n "$CA" ] && args+=(-v "$CA:/quorate-ca.crt:ro")
  log="$OUT/logs/resolve-gb10-$base.log"
  echo "== $base: $log"
  docker "${args[@]}" "$image" bash /quorate/build/aarch64/resolve-gb10.sh --inside "$base" > "$log" 2>&1 \
    && tail -n 14 "$log" || { tail -n 30 "$log"; exit 1; }
done
