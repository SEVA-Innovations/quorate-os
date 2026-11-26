#!/bin/bash
# Quorate - CIPHER for the install images (owner: S5; docs/decisions/cipher.md, "Air gap").
#   build/cipher-images.sh --kit <CIPHER zip|folder> [--arch x86_64|aarch64] [--variant cpu|nvidia]
#                          [--models REPO,REPO] [--no-images] [--dry-run]
# 1. Puts the kit into src/cipher/kit/ (git-ignored), where rpms/quorate-cipher.spec packages it.
# 2. Unless --no-images: builds CIPHER's own images from the kit with CIPHER's compose files (the ones its Linux start
#    script uses for that variant), pulls the two it does not build (postgres, redis), makes cipher-models:<version>
#    (the Whisper models CIPHER's live captions download at the first start, as a Hugging Face cache, labelled with
#    the variant), and saves every image of src/stacks/cipher/compose.yaml as a zstd docker archive into the offline
#    build's image cache, $QUORATE_OUT/image-cache-<arch>/ - under the names build/offline-images.py gives them, so
#    ./build.sh --offline takes them from there instead of a registry (the DOD fragment lists the "cipher" stack).
# Run it BEFORE ./build.sh --edition dod-server --offline, on a machine with Docker and the internet (CIPHER's builds
# download Python, Node and CUDA packages and the models). Another architecture needs qemu-user emulation (slow).
# Sizes (estimates, not measured here): x86_64 cpu about 19 GB of images, 12-14 GB as archives; aarch64 nvidia (GB10)
# 30-40 GB. Never run it on a CIPHER host: it builds into this machine's Docker.
# CIPHER is SEVA Innovations' proprietary software: these archives and the images made from them are for SEVA
# Innovations' own use only.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=${QUORATE_OUT:-$ROOT/out}
KIT=""; ARCH=$(uname -m); VARIANT=""; MODELS=""; IMAGES=1; DRY=""
while [ $# -gt 0 ]; do
  case "$1" in
    --kit) KIT=${2:?--kit needs a CIPHER zip or folder}; shift ;;
    --arch) ARCH=${2:?}; shift ;;
    --variant) VARIANT=${2:?}; shift ;;
    --models) MODELS=${2:?}; shift ;;
    --no-images) IMAGES="" ;;
    --dry-run) DRY=1 ;;
    -h|--help) awk 'NR > 1 && !/^#/ {exit} NR > 1 {sub(/^# ?/, ""); print}' "$0"; exit 0 ;;
    *) echo "Unknown option: $1 (see $0 --help)" >&2; exit 2 ;;
  esac
  shift
done
fail() { echo "cipher-images: $*" >&2; exit 1; }
run() { if [ -n "$DRY" ]; then printf '+ %s\n' "$*"; else "$@"; fi; }
[ -n "$KIT" ] || fail "--kit <CIPHER zip or folder> is needed"
[ -e "$KIT" ] || fail "no such kit: $KIT"
case "$ARCH" in x86_64|amd64) ARCH=x86_64; DARCH=amd64 ;; aarch64|arm64) ARCH=aarch64; DARCH=arm64 ;;
  *) fail "--arch: x86_64 or aarch64" ;; esac
# x86_64: the processor images (AMD Halo machines run CIPHER's AI in Lemonade on the host); aarch64: the GB10 (NVIDIA)
[ -n "$VARIANT" ] || VARIANT=$([ "$ARCH" = aarch64 ] && echo nvidia || echo cpu)
case "$VARIANT" in cpu|nvidia) ;; *) fail "--variant: cpu or nvidia" ;; esac
if [ -z "$MODELS" ]; then
  MODELS="Systran/faster-whisper-medium"                     # LIVE_ASR_MODEL / WORKER_TRANSCRIBE_MODEL default
  [ "$VARIANT" = nvidia ] && [ "$ARCH" = aarch64 ] && MODELS="$MODELS,Systran/faster-whisper-large-v3"
fi

WORK=$(mktemp -d /var/tmp/quorate-cipher.XXXXXX)
trap 'rm -rf "$WORK"' EXIT
# The kit: version, and a zip of it for the package
python3 - "$KIT" "$WORK" <<'PY'
import sys, zipfile, pathlib, shutil
kit, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
need = ("VERSION", "docker-compose.yml", ".env.example", "scripts/linux-amd64.sh", "scripts/kit-lib.sh", "scripts/gen-secrets.sh")
dest = work / "CIPHER"
if kit.is_dir():
    roots = [p for p in [kit, *kit.glob("*"), *kit.glob("*/*")] if p.is_dir() and all((p / n).is_file() for n in need)]
    if len(roots) != 1:
        sys.exit(f"cipher-images: {kit} is not one CIPHER kit")
    shutil.copytree(roots[0], dest, ignore=shutil.ignore_patterns(".git", "node_modules", "__pycache__", ".env", "PASSWORDS.txt", "logs", "backups", "local_recordings"))
else:
    with zipfile.ZipFile(kit) as z:
        names = z.namelist()
        if any(n.startswith("/") or ".." in pathlib.PurePosixPath(n).parts for n in names):
            sys.exit(f"cipher-images: {kit} holds files outside its folder")
        prefixes = sorted({n[:-len("VERSION")] for n in names if n == "VERSION" or n.endswith("/VERSION")}, key=len)
        prefix = next((p for p in prefixes if all(p + n in names for n in need)), None)
        if prefix is None:
            sys.exit(f"cipher-images: {kit} is not a CIPHER kit")
        for info in z.infolist():
            if info.filename.startswith(prefix) and not info.is_dir() and info.filename != prefix:
                target = dest / info.filename[len(prefix):]
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
(work / "version").write_text((dest / "VERSION").read_text().strip().splitlines()[0].strip() + "\n")
PY
VERSION=$(cat "$WORK/version")
[[ "$VERSION" =~ ^[0-9]+(\.[0-9]+){1,3}$ ]] || fail "the kit's VERSION ($VERSION) is not a version number"
echo "CIPHER $VERSION for $ARCH ($VARIANT)"

# 1. the kit for rpms/quorate-cipher.spec
mkdir -p "$ROOT/src/cipher/kit"
if [ -f "$KIT" ]; then run cp "$KIT" "$ROOT/src/cipher/kit/CIPHER-$VERSION.zip"
else run python3 -c 'import shutil,sys; shutil.make_archive(sys.argv[1], "zip", sys.argv[2], "CIPHER")' \
       "$ROOT/src/cipher/kit/CIPHER-$VERSION" "$WORK"; fi
echo "kit: src/cipher/kit/CIPHER-$VERSION.zip (quorate-cipher $VERSION)"
[ -n "$IMAGES" ] || exit 0

# 2. the images: they must be the ones src/stacks/cipher/compose.yaml names
MANIFEST="$ROOT/src/stacks/cipher/compose.yaml"
mapfile -t REFS < <(python3 -c 'import re,sys; print("\n".join(dict.fromkeys(re.findall(r"^\s*image:\s*[\"\x27]?([^\s\"\x27#]+)", open(sys.argv[1]).read(), re.M))))' "$MANIFEST")
for ref in "${REFS[@]}"; do
  case "$ref" in cipher-*:*) [ "${ref##*:}" = "$VERSION" ] \
    || fail "src/stacks/cipher/compose.yaml names $ref, the kit is $VERSION: change its tags (and stack.json kit_version) first" ;; esac
done
command -v docker >/dev/null || fail "Docker is needed to build CIPHER's images"
command -v zstd >/dev/null || [ -n "$DRY" ] || fail "zstd is needed (the offline build's archives are zstd)"
KITDIR="$WORK/CIPHER"
( umask 077 && tr -d '\r' < "$KITDIR/.env.example" > "$KITDIR/.env" )   # compose needs it; placeholders only
FILES=(-f docker-compose.yml -f docker-compose.local.yml)
if [ "$VARIANT" = nvidia ]; then
  FILES+=(-f docker-compose.local.gpu.yml)
  [ "$ARCH" = aarch64 ] && FILES+=(-f docker-compose.local.gpu-arm64.yml)
fi
export COMPOSE_PROJECT_NAME=cipher CIPHER_IMAGE_PREFIX=cipher CIPHER_IMAGE_TAG="$VERSION" \
       DOCKER_DEFAULT_PLATFORM="linux/$DARCH" BUILDKIT_PROGRESS=plain CIPHER_GPU="$VARIANT"
echo "==> Building CIPHER's images (docker compose ${FILES[*]} build)"
( cd "$KITDIR" && run docker compose "${FILES[@]}" build )
( cd "$KITDIR" && run docker compose "${FILES[@]}" pull cipher-db cipher-redis )
echo "==> cipher-models:$VERSION ($MODELS)"
mkdir -p "$WORK/models/hf-cache"
run docker run --rm --network host -e HF_HOME=/opt/hf-cache -e MODELS="$MODELS" -v "$WORK/models/hf-cache:/opt/hf-cache" \
  --entrypoint python3 "cipher-api:$VERSION" -c 'import os
from huggingface_hub import snapshot_download
for repo in os.environ["MODELS"].split(","):
    snapshot_download(repo.strip())
    print("model:", repo.strip())'
cat > "$WORK/models/Dockerfile" <<EOF
FROM cipher-setup:$VERSION
LABEL com.quorate.cipher.version="$VERSION" com.quorate.cipher.variant="$VARIANT" com.quorate.cipher.models="$MODELS"
COPY hf-cache /models/hf-cache
EOF
run docker build --platform "linux/$DARCH" -t "cipher-models:$VERSION" "$WORK/models"

echo "==> Saving them into the offline build's image cache"
CACHE="$OUT/image-cache-$ARCH"
[ -n "$DRY" ] || mkdir -p "$CACHE"
for ref in "${REFS[@]}"; do
  file=$(python3 -c 'import re,sys; print(re.sub(r"[^A-Za-z0-9._-]+", "_", sys.argv[1]) + ".tar.zst")' "$ref")
  if [ -n "$DRY" ]; then printf '+ docker save %s | zstd -T0 -6 > %s\n' "$ref" "$CACHE/$file"; continue; fi
  docker image inspect "$ref" >/dev/null 2>&1 || fail "$ref was not built"
  docker save "$ref" | zstd -q -T0 -6 -o "$CACHE/$file.part" && mv "$CACHE/$file.part" "$CACHE/$file"
  printf '  %-40s %6s MB\n' "$ref" "$(( $(stat -c %s "$CACHE/$file") / 1000000 ))"
done
[ -n "$DRY" ] || echo "cipher $VERSION $VARIANT" > "$CACHE/cipher-variant.txt"
[ -n "$DRY" ] || du -ch "$CACHE"/cipher-*.tar.zst "$CACHE"/postgres_16.tar.zst "$CACHE"/redis_7.tar.zst | tail -1
echo "Now: ./build.sh --edition dod-server --arch $ARCH --offline (the archives are taken from $CACHE)"
