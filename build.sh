#!/bin/bash
# Quorate - build an install image: out/Quorate-<version>-<edition>-<arch>[-offline].iso (+ .sha256)
#   ./build.sh [--edition ID] [--arch x86_64|aarch64] [--offline [--no-nvidia]] [--dry-run] [--reuse-lorax] [--info]
#   ./build.sh --master [--arch x86_64|aarch64|both] [--dry-run]   the Quorate Master test medium (every edition, one
#                    architecture or both on one stick; build/master.sh)
#   --edition ID     consumer-server (default), consumer-desktop, dod-server, dod-desktop (editions/*.yaml)
#   --arch A         x86_64 or aarch64 (default: this machine's); another arch builds in an emulated container
#   --offline        every package and app image on the image: installs with no internet, plus the AI driver pack
#                    (NVIDIA's driver unmodified, with NVIDIA's licence text)
#   --no-nvidia      (offline) leave NVIDIA's driver out of the driver pack
#   --with-cipher    put the CIPHER package (SEVA Innovations' proprietary kit) on a consumer image, or on the Master
#                    (its DOD entries); the DOD editions always carry it. Such an image is for SEVA's own use: never
#                    publish it
#   --allow-cipher-kit  build a consumer image although a CIPHER kit is in src/cipher/kit/ (without the flag that
#                    stops the build); CIPHER still stays off the image
#   --dry-run        build the packages and check the package set (with --offline: print what the image would
#                    carry), but make no image
#   --emulate        (with --dry-run and another --arch) build in that architecture's emulated container anyway, so
#                    the packages in out/repos/<base>-<arch>/all-rpms are that architecture's (the Master takes them)
#   --reuse-lorax    keep the installer image of an earlier build of this edition (out/lorax-<base>-<arch>-<edition>):
#                    only the Quorate packages and the kickstart on the image change
#   --info           print the edition's base, build container and image name, and stop
# Builds on a machine of the edition's base (Fedora 45 for consumer, the EL vendor for DOD) with sudo, or anywhere
# with Docker (or sudo + Podman) in the base's container.
# Environment: QUORATE_OUT=<dir> (default out/), QUORATE_USE_CONTAINER=1 (container even on the right base),
#   QUORATE_BUILD_IMAGE=<image> (the build container), QUORATE_CA=<file> (a proxy's CA certificate),
#   QUORATE_DOCKERHUB_MIRROR=mirror.gcr.io (Docker Hub images, also the EL build container, from a mirror),
#   QUORATE_ALLOW_MISSING_FRAGMENTS=1 (build without fragments that do not exist yet), QUORATE_REFRESH_IMAGES=1,
#   QUORATE_EL_FIPS_MODULES=validated (EL: the certified minor release and FIPS kernel/OpenSSL; docs/decisions/build.md)
set -euo pipefail
ROOT=$(cd "$(dirname "$0")" && pwd)
EDITION=consumer-server
ARCH=$(uname -m)
INFO=
MASTER=
while [ $# -gt 0 ]; do
  case "$1" in
    --edition) EDITION=${2:?--edition needs an id}; shift ;;
    --edition=*) EDITION=${1#*=} ;;
    --arch) ARCH=${2:?--arch needs x86_64 or aarch64}; shift ;;
    --arch=*) ARCH=${1#*=} ;;
    --offline) export QUORATE_OFFLINE=1 ;;
    --no-nvidia) export QUORATE_NO_NVIDIA=1 ;;
    --with-cipher) export QUORATE_WITH_CIPHER=1 ;;
    --allow-cipher-kit) export QUORATE_ALLOW_CIPHER_KIT=1 ;;
    --dry-run) export QUORATE_DRY_RUN=1 ;;
    --emulate) export QUORATE_EMULATE=1 ;;
    --reuse-lorax) export QUORATE_REUSE_LORAX=1 ;;
    --info) INFO=1 ;;
    --master) MASTER=1 ;;
    -h|--help) awk 'NR > 1 && !/^#/ {exit} NR > 1 {sub(/^# ?/, ""); print}' "$0"; exit 0 ;;
    *) echo "Unknown option: $1 (see ./build.sh --help)"; exit 2 ;;
  esac
  shift
done
case "$ARCH" in x86_64|aarch64) ;; arm64) ARCH=aarch64 ;; amd64) ARCH=x86_64 ;;
  both) [ -n "$MASTER" ] || { echo "--arch both is for the Master only (--master)"; exit 2; } ;;
  *) echo "Unknown architecture: $ARCH (x86_64 or aarch64)"; exit 2 ;; esac
# The packages' release number: 1.<UTC time of the commit built> (the time of the build when the tree has changes
# not yet committed), so every build's packages are newer than the last one's and `dnf upgrade` / quorate-update
# take them (docs/decisions/updates.md). Set QUORATE_RELEASE to choose it.
if [ -z "${QUORATE_RELEASE:-}" ]; then
  stamp=
  if git -C "$ROOT" rev-parse --git-dir >/dev/null 2>&1 && [ -z "$(git -C "$ROOT" status --porcelain --untracked-files=no 2>/dev/null)" ]; then
    stamp=$(TZ=UTC git -C "$ROOT" log -1 --format=%cd --date=format-local:%Y%m%d%H%M%S 2>/dev/null || true)
  fi
  QUORATE_RELEASE="1.${stamp:-$(date -u +%Y%m%d%H%M%S)}"
fi
export QUORATE_RELEASE
if [ -n "$MASTER" ]; then
  # The Master is assembled from the editions' own installers and repositories (build them first); it needs xorriso,
  # mtools, cpio and grub2-mkfont, so it runs in the Fedora build container unless asked for a dry run.
  OUT=${QUORATE_OUT:-$ROOT/out}
  if [ -n "${QUORATE_DRY_RUN:-}" ]; then exec "$ROOT/build/master.sh" --arch "$ARCH" --dry-run; fi
  engine=$(command -v docker || command -v podman || true)
  [ -n "$engine" ] || { echo "The Master needs Docker or Podman (or run build/master.sh on Fedora with xorriso, mtools, cpio)"; exit 1; }
  IMAGE=${QUORATE_BUILD_IMAGE:-$(awk '/^fedora:/ {f=1} f && $1 == "container:" {print $2; exit}' "$ROOT/editions/bases.yaml")}
  margs=(run --rm --network host -v "$ROOT:/quorate:ro" -v "$(realpath "$OUT"):/quorate-out" -e QUORATE_OUT=/quorate-out
         -e QUORATE_MASTER_SUFFIX="${QUORATE_MASTER_SUFFIX:-}" -e QUORATE_WITH_CIPHER="${QUORATE_WITH_CIPHER:-}"
         -e QUORATE_RELEASE="$QUORATE_RELEASE")
  for v in http_proxy https_proxy HTTP_PROXY HTTPS_PROXY no_proxy NO_PROXY; do [ -n "${!v:-}" ] && margs+=(-e "$v=${!v}"); done
  [ -n "${QUORATE_CA:-}" ] && margs+=(-v "$(realpath "$QUORATE_CA"):/etc/pki/ca-trust/source/anchors/quorate-build-ca.crt:ro")
  exec "$engine" "${margs[@]}" "$IMAGE" bash -c "update-ca-trust; dnf -q -y --setopt=reposdir=/quorate/build/repos install \
      xorriso mtools dosfstools isomd5sum cpio rpm gzip gnupg2 curl python3-pyyaml grub2-tools-extra rsms-inter-fonts fontconfig \
      createrepo_c >/dev/null \
      && /quorate/build/master.sh --arch $ARCH"
fi
EFILE="$ROOT/editions/$EDITION.yaml"
[[ "$EDITION" =~ ^[a-z0-9-]+$ ]] && [ -f "$EFILE" ] \
  || { echo "No edition '$EDITION' (editions: $(cd "$ROOT/editions" && ls *.yaml | grep -v bases | sed 's/.yaml$//' | tr '\n' ' '))"; exit 2; }
export QUORATE_EDITION=$EDITION QUORATE_ARCH=$ARCH

# The base and its build container, from editions/<edition>.yaml and editions/bases.yaml (no YAML library needed).
yget() {  # yget FILE SECTION KEY: the value of "  KEY:" in the top-level SECTION
  awk -v s="$2:" -v k="$3:" '$0 ~ "^"s {f=1; next} /^[^ #]/ {f=0} f && $1 == k {sub(/^[^:]*:[ ]*/, ""); sub(/[ ]+#.*/, ""); print; exit}' "$1"
}
BASE=$(sed -n 's/^base:[[:space:]]*\([a-z]*\).*/\1/p' "$EFILE")
BASES="$ROOT/editions/bases.yaml"
if [ "$BASE" = fedora ]; then
  RELEASE=$(yget "$BASES" fedora release)
  IMAGE=$(yget "$BASES" fedora container)
  WANT_ID=fedora; WANT_VERSION=$RELEASE
else
  VENDOR=$(yget "$BASES" el vendor)
  MAJOR=$(yget "$BASES" el major)
  IMAGE=$(awk -v v="  $VENDOR:" '$0 == v {f=1; next} /^  [^ ]/ {f=0} f && $1 == "container:" {print $2; exit}' "$BASES")
  IMAGE=${IMAGE//\{major\}/$MAJOR}
  WANT_ID=$VENDOR; WANT_VERSION=$MAJOR
fi
IMAGE=${QUORATE_BUILD_IMAGE:-$IMAGE}
if [ -n "${QUORATE_DOCKERHUB_MIRROR:-}" ] && [[ "$IMAGE" == docker.io/* ]]; then
  IMAGE="${QUORATE_DOCKERHUB_MIRROR%/}/${IMAGE#docker.io/}"
fi
SHORT=$(cut -d. -f1,2 "$ROOT/VERSION")
ISO="Quorate-$SHORT-$EDITION-$ARCH${QUORATE_OFFLINE:+-offline}.iso"
if [ -n "$INFO" ]; then
  printf 'edition=%s\nbase=%s\narch=%s\nimage=%s\niso=%s\n' "$EDITION" "$BASE" "$ARCH" "$IMAGE" "$ISO"
  exit 0
fi

HOST_ARCH=$(uname -m)
. /etc/os-release 2>/dev/null || true
if [ "${ID:-}" = "$WANT_ID" ] && [ "${VERSION_ID%%.*}" = "$WANT_VERSION" ] \
   && { [ "$ARCH" = "$HOST_ARCH" ] || [ -n "${QUORATE_DRY_RUN:-}" ]; } \
   && [ -z "${QUORATE_USE_CONTAINER:-}" ]; then
  [ "$(id -u)" = 0 ] || exec sudo -E "$0" --edition "$EDITION" --arch "$ARCH" ${QUORATE_OFFLINE:+--offline} \
                                ${QUORATE_DRY_RUN:+--dry-run} ${QUORATE_REUSE_LORAX:+--reuse-lorax} ${QUORATE_NO_NVIDIA:+--no-nvidia} ${QUORATE_WITH_CIPHER:+--with-cipher} \
                                ${QUORATE_ALLOW_CIPHER_KIT:+--allow-cipher-kit}
  exec "$ROOT/build/inside.sh"
fi
engine=$(command -v docker || command -v podman || true)
[ -n "$engine" ] || { echo "Needs $WANT_ID $WANT_VERSION, or Docker or Podman to build in its container."; exit 1; }
OUT=${QUORATE_OUT:-$ROOT/out}
mkdir -p "$OUT"
args=(run --rm --privileged --network host -v "$ROOT:/quorate" -v "$(realpath "$OUT"):/quorate-out"
      -e QUORATE_IN_CONTAINER=1 -e QUORATE_OUT=/quorate-out)
if [ "$ARCH" != "$HOST_ARCH" ] && { [ -z "${QUORATE_DRY_RUN:-}" ] || [ -n "${QUORATE_EMULATE:-}" ]; }; then
  # Another architecture: an emulated container (qemu-user via binfmt_misc). Slow, but the same build.
  # (A dry run needs no emulation: it resolves the other architecture's packages with dnf --forcearch.)
  if [ ! -e /proc/sys/fs/binfmt_misc/qemu-aarch64 ] && [ "$ARCH" = aarch64 ]; then
    echo "Building for $ARCH on $HOST_ARCH needs qemu-user emulation. Turn it on once (as root):"
    echo "  mount -t binfmt_misc binfmt_misc /proc/sys/fs/binfmt_misc 2>/dev/null; docker run --privileged --rm tonistiigi/binfmt --install arm64"
    exit 1
  fi
  args+=(--platform "linux/$( [ "$ARCH" = aarch64 ] && echo arm64 || echo amd64 )")
fi
for v in http_proxy https_proxy HTTP_PROXY HTTPS_PROXY no_proxy NO_PROXY QUORATE_OFFLINE QUORATE_DRY_RUN \
         QUORATE_DOCKERHUB_MIRROR QUORATE_REUSE_LORAX QUORATE_REFRESH_IMAGES QUORATE_EDITION QUORATE_ARCH \
         QUORATE_ALLOW_MISSING_FRAGMENTS QUORATE_EL_FIPS_MODULES QUORATE_NO_NVIDIA QUORATE_NO_DRIVER_PACK QUORATE_WITH_CIPHER \
         QUORATE_ALLOW_CIPHER_KIT QUORATE_RELEASE; do
  [ -n "${!v:-}" ] && args+=(-e "$v=${!v}")
done
if [ -n "${QUORATE_CA:-}" ]; then args+=(-v "$(realpath "$QUORATE_CA"):/quorate-ca.crt:ro" -e QUORATE_CA=/quorate-ca.crt); fi
echo "Building $EDITION ($BASE, $ARCH) in a container ($engine, $IMAGE)"
exec "$engine" "${args[@]}" "$IMAGE" /quorate/build/inside.sh
