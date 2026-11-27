#!/bin/bash
# Quorate - the build of one edition for one architecture. Runs as root on the edition's base (Fedora 45, or the
# EL vendor's container): in the container that ../build.sh starts, or directly on a machine of that base.
#   QUORATE_EDITION (consumer-server)  QUORATE_OFFLINE=1  QUORATE_DRY_RUN=1  QUORATE_REUSE_LORAX=1
#   QUORATE_OUT (out/)  QUORATE_CA  QUORATE_DOCKERHUB_MIRROR  QUORATE_REFRESH_IMAGES=1  QUORATE_EL_FIPS_MODULES
#   QUORATE_NO_NVIDIA=1 (offline: the driver pack without NVIDIA's driver)  QUORATE_NO_DRIVER_PACK=1
#   QUORATE_WITH_CIPHER=1 (a consumer image with the CIPHER package; DOD images always have it)
#   QUORATE_ALLOW_CIPHER_KIT=1 (a consumer build although src/cipher/kit/ holds a kit; CIPHER stays off the image)
# The plan (packages, repositories, kickstart, stacks) comes from build/editions.py; this script only runs it:
#   tools -> plan -> every spec in rpms/ -> Quorate repository -> dependency check -> [offline: every package and
#   app image] -> installer image (lorax) -> Quorate-<version>-<edition>-<arch>[-offline].iso (mkksiso).
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=${QUORATE_OUT:-$ROOT/out}
EDITION=${QUORATE_EDITION:-consumer-server}
HOST_ARCH=$(uname -m)
ARCH=${QUORATE_ARCH:-$HOST_ARCH}
OFFLINE=${QUORATE_OFFLINE:-}
DRY=${QUORATE_DRY_RUN:-}
step() { printf '\n==> %s\n' "$*"; }
fail() { echo "build: $*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || fail "run as root: lorax needs it (sudo $0)"
# A dry run resolves another architecture's package set here (dnf --forcearch); an image needs that architecture.
FORCEARCH=()
if [ "$ARCH" != "$HOST_ARCH" ]; then
  [ -n "$DRY" ] || fail "this machine is $HOST_ARCH; a $ARCH image is built in an emulated container (./build.sh --arch $ARCH)"
  FORCEARCH=(--forcearch="$ARCH")
fi
. /etc/os-release
if [ -n "${QUORATE_CA:-}" ] && [ -f "$QUORATE_CA" ]; then          # a proxy with its own CA (optional)
  cp "$QUORATE_CA" /etc/pki/ca-trust/source/anchors/quorate-build-ca.crt && update-ca-trust
fi
mkdir -p "$OUT/logs"
WORK=$(mktemp -d /var/tmp/quorate-build.XXXXXX)
trap 'rm -rf "$WORK"' EXIT
if dnf --version 2>/dev/null | grep -q dnf5; then DNF5=1; else DNF5=; fi

step "Build tools"
TOOLS=(python3-pyyaml lorax xorriso mtools dosfstools rpm-build createrepo_c cpio systemd-rpm-macros
       python3-rpm-macros)                    # and curl (EL containers have curl-minimal, which is enough)
[ -n "$OFFLINE" ] && TOOLS+=(skopeo zstd)
if [ "$ID" = fedora ]; then
  TOOLS+=(dnf5-plugins)                       # dnf builddep
  dnf --setopt=reposdir="$ROOT/build/repos" -y install "${TOOLS[@]}" curl > "$OUT/logs/tools.log" 2>&1 \
    || { tail -20 "$OUT/logs/tools.log"; fail "installing the build tools failed"; }
else
  # The build fetches over HTTPS only (some build networks allow nothing else): the vendor's CDN, not mirror lists.
  sed -i -e 's|^mirrorlist=|#mirrorlist=|' -e 's|^#[[:space:]]*baseurl=http://|baseurl=https://|' \
         -e 's|^#[[:space:]]*baseurl=https://|baseurl=https://|' /etc/yum.repos.d/*.repo
  dnf -y install "${TOOLS[@]}" dnf-plugins-core > "$OUT/logs/tools.log" 2>&1 \
    || { tail -20 "$OUT/logs/tools.log"; fail "installing the build tools failed"; }
fi
rpm -q lorax xorriso python3-pyyaml | tr '\n' ' '; echo

step "Plan: $EDITION for $ARCH${OFFLINE:+ (offline)}"
PLAN="$WORK/plan"
python3 "$ROOT/build/editions.py" plan "$EDITION" --arch "$ARCH" ${OFFLINE:+--offline} --out "$PLAN"
# shellcheck disable=SC1091
. "$PLAN/env.sh"
case "$BASE" in
  fedora) [ "$ID" = fedora ] && [ "$VERSION_ID" = "$BASE_RELEASE" ] || fail "$EDITION builds on Fedora $BASE_RELEASE (this is $PRETTY_NAME)" ;;
  el)     [[ " ${ID_LIKE:-} " == *" rhel "* ]] && [ "${VERSION_ID%%.*}" = "$BASE_MAJOR" ] \
            || fail "$EDITION builds on EL $BASE_MAJOR ($VENDOR_NAME; this is $PRETTY_NAME)" ;;
esac
DNF_PLAN=(dnf --setopt=reposdir="$PLAN/repos" --releasever="$BASE_RELEASE" -y)
mapfile -t PKGS < "$PLAN/packages.txt"
mapfile -t EXCL < "$PLAN/excludes.txt"
mapfile -t ADDS < "$PLAN/installer-adds.txt"
EXARGS=(); for e in "${EXCL[@]}"; do [ -n "$e" ] && EXARGS+=(--exclude="$e"); done
TAG="$BASE_TAG-$ARCH"
# CIPHER (SEVA Innovations' proprietary software) only goes on the media of the editions that carry it: the DOD
# editions, or a consumer build made with --with-cipher (QUORATE_WITH_CIPHER=1) for SEVA's own use (review R1-012).
# A consumer build next to a CIPHER kit in the tree stops, unless that is meant: --allow-cipher-kit
# (QUORATE_ALLOW_CIPHER_KIT=1; the image still leaves CIPHER out) or --with-cipher.
KITS=$( (ls "$ROOT"/src/cipher/kit/*.zip 2>/dev/null || true) | sed "s|$ROOT/||" | tr '\n' ' ')
if [ "$FAMILY" != dod ] && [ -n "$KITS" ] && [ -z "${QUORATE_WITH_CIPHER:-}" ] && [ -z "${QUORATE_ALLOW_CIPHER_KIT:-}" ]; then
  fail "a CIPHER kit is in the tree ($KITS) and $EDITION does not carry CIPHER: move the kit out of src/cipher/kit/, or build with --allow-cipher-kit (CIPHER stays off the image) or --with-cipher (SEVA's own images only, never published)"
fi

step "Quorate packages (every spec in rpms/)"
TOP="$WORK/rpmbuild"
mkdir -p "$TOP"/{SOURCES,SPECS,RPMS,SRPMS,BUILD} "$WORK/base-rpms" "$WORK/base-root"
# The base's release files (Fedora: generic-release-common; EL: the vendor's release, repos and keys), the base of
# quorate-release; and the key of Docker's repository for this base, for quorate-os.
( cd "$WORK/base-rpms" && "${DNF_PLAN[@]}" -q download $RELEASE_BASE_PKGS >/dev/null )
for rpm in "$WORK"/base-rpms/*.rpm; do ( cd "$WORK/base-root" && rpm2cpio "$rpm" | cpio -idm --quiet ); done
tar -C "$WORK/base-root" -cf "$TOP/SOURCES/base-root.tar" .
VENDOR_VERSION=
if [ "$BASE" = el ]; then
  VENDOR_VERSION=$(rpm -qp --qf '%{VERSION}' "$WORK"/base-rpms/"$VENDOR_RELEASE_PKG"-[0-9]*.rpm 2>/dev/null)
  echo "base release files: $VENDOR_NAME $VENDOR_VERSION ($RELEASE_BASE_PKGS)"
fi
curl -fsSL "$DOCKER_GPG" -o "$TOP/SOURCES/quorate-docker-ce.gpg"
DEFS=(--define "_topdir $TOP" --define "quorate_version $QUORATE_VERSION" --define "quorate_release ${QUORATE_RELEASE:-1}")
echo "package release: ${QUORATE_RELEASE:-1}"
[ "$BASE" = el ] && DEFS+=(--define "el_vendor $VENDOR" --define "el_vendor_version $VENDOR_VERSION"
                           --define "el_anaconda_product $ANACONDA_PRODUCT" --define "el_efi_dir $EFI_DIR")
for spec in "$ROOT"/rpms/*.spec; do
  python3 "$ROOT/build/editions.py" spec-tar "$spec" "$TOP/SOURCES" >/dev/null
  # Each spec's BuildRequires (librsvg2-tools for the artwork, Qt 6 and a compiler for the DOD banner, ...), from
  # the edition's own repositories (EPEL and CRB on EL).
  "${DNF_PLAN[@]}" builddep "${DEFS[@]}" "$spec" >> "$OUT/logs/builddep-$TAG.log" 2>&1 \
    || { tail -20 "$OUT/logs/builddep-$TAG.log"; fail "the build dependencies of $(basename "$spec") do not install on $BASE_TAG"; }
  rpmbuild --quiet "${DEFS[@]}" -bb "$spec" || fail "$(basename "$spec") does not build on $BASE_TAG"
done
# rpmlint: errors fail the build (warnings are written to the log). Rules that do not fit Quorate's packages are
# switched off, with the reason, in build/rpmlint.toml.
if "${DNF_PLAN[@]}" install rpmlint > "$OUT/logs/rpmlint-tool.log" 2>&1; then
  LINT="$OUT/logs/rpmlint-$TAG.log"
  set +e
  rpmlint -c "$ROOT/build/rpmlint.toml" $(find "$TOP/RPMS" -name '*.rpm') > "$LINT" 2>&1
  set -e
  tail -1 "$LINT"
  if grep -qE '^[^ ]+: E: ' "$LINT"; then grep -E '^[^ ]+: E: ' "$LINT" | head -20; fail "rpmlint found errors ($LINT)"; fi
else
  echo "rpmlint is not available on $BASE_TAG: packages not linted ($OUT/logs/rpmlint-tool.log)"
fi
REPO_PARENT="$OUT/repos/$TAG"
REPO="$REPO_PARENT/quorate-repo"                 # added to the image as /quorate-repo
# Every package this build made, for the Master and the live test to choose from; never put on an image as it is.
ALL_RPMS="$REPO_PARENT/all-rpms"
rm -rf "$REPO" "$ALL_RPMS" && mkdir -p "$REPO" "$ALL_RPMS"
find "$TOP/RPMS" -name '*.rpm' -exec cp {} "$ALL_RPMS/" \;
createrepo_c -q "$ALL_RPMS"
# The image's repository: only the Quorate packages the edition names (and the Quorate packages they need); not the
# other editions' identities or desktops, no debuginfo, CIPHER only where the edition carries it (review R1-012).
python3 "$ROOT/build/editions.py" repo-select "$EDITION" --arch "$ARCH" --plan "$PLAN/plan.json" \
  ${QUORATE_WITH_CIPHER:+--with-cipher} --rpms "$ALL_RPMS" > "$WORK/image-rpms.txt" \
  || fail "choosing the image's Quorate packages failed"
xargs -a "$WORK/image-rpms.txt" -d '\n' cp -t "$REPO/"
if [ -n "$GENERIC_LOGOS_FROM_FEDORA" ] && ! ls "$REPO" | grep -qE '^quorate-logos-'; then
  # No logos without marks on EL: Fedora's generic-logos (noarch), checked against Fedora's keys.
  step "generic-logos from Fedora $FEDORA_RELEASE (no quorate-logos for $BASE_TAG yet)"
  FED="https://dl.fedoraproject.org/pub/fedora/linux/releases/$FEDORA_RELEASE/Everything/x86_64/os/"
  ( cd "$REPO" && dnf -q --setopt=reposdir=/dev/null --repofrompath="fedora-$FEDORA_RELEASE,$FED" \
      --repo="fedora-$FEDORA_RELEASE" download generic-logos >/dev/null )
  rpm --dbpath "$WORK/fedora-keys" --initdb
  curl -fsSL https://fedoraproject.org/fedora.gpg -o "$WORK/fedora.gpg"      # a binary keyring: one key at a time
  GH="$WORK/gnupg"; mkdir -m 700 "$GH"
  gpg -q --homedir "$GH" --import "$WORK/fedora.gpg" 2>/dev/null
  for fpr in $(gpg --homedir "$GH" --with-colons --list-keys 2>/dev/null | awk -F: '$1 == "fpr" {print $10}'); do
    gpg --homedir "$GH" --export --armor "$fpr" > "$WORK/key.asc" 2>/dev/null
    rpm --dbpath "$WORK/fedora-keys" --import "$WORK/key.asc"
  done
  rpmkeys --dbpath "$WORK/fedora-keys" --checksig "$REPO"/generic-logos-*.rpm | grep -q 'signatures OK' \
    || fail "generic-logos from Fedora: signature check failed"
fi
createrepo_c -q "$REPO"
ls -1 "$REPO"/*.rpm | sed "s|$OUT/||" | tee "$OUT/logs/quorate-repo-$EDITION-$ARCH.txt"

step "Check that the edition's package set resolves ($BASE_TAG, $ARCH)"
LOG="$OUT/logs/resolve-$EDITION-$ARCH.log"
RESOLVE=(dnf --setopt=reposdir="$PLAN/repos" --repofrompath="quorate,file://$REPO" --setopt=quorate.gpgcheck=0
         --installroot="$WORK/resolve" --releasever="$BASE_RELEASE" "${FORCEARCH[@]}" --assumeno "${EXARGS[@]}")
[ -n "$DNF5" ] && RESOLVE+=(--use-host-config)
set +e
"${RESOLVE[@]}" install "${PKGS[@]}" > "$LOG" 2>&1
set -e
grep -q "^Transaction Summary" "$LOG" || { tail -30 "$LOG"; fail "the package set does not resolve ($LOG)"; }
grep -qE "^ +quorate-release-$EDITION " "$LOG" || fail "quorate-release-$EDITION missing from the install"
for pat in $(sed 's/\*/.*/g' "$PLAN/excludes.txt"); do
  if grep -qE "^ +$pat " "$LOG"; then fail "excluded package would be installed: $(grep -E "^ +$pat " "$LOG" | head -3)"; fi
done
if [ "$FAMILY" = dod ] && grep -qE '^ +tailscale ' "$LOG"; then fail "Tailscale would be installed on $EDITION"; fi
grep -A6 "^Transaction Summary" "$LOG" | grep -v '^Operation aborted'

if [ -n "$DRY" ]; then
  step "Dry run: what the ${OFFLINE:+offline }image of $EDITION ($ARCH) would carry"
  if [ -n "$OFFLINE" ]; then
    LOG2="$OUT/logs/offline-plan-$EDITION-$ARCH.log"
    set +e
    "${RESOLVE[@]}" install "${PKGS[@]}" "${ADDS[@]}" > "$LOG2" 2>&1
    set -e
    grep -q "^Transaction Summary" "$LOG2" || { tail -30 "$LOG2"; fail "the offline package set does not resolve ($LOG2)"; }
    echo "packages (with what the installer adds): $(grep -A3 '^Transaction Summary' "$LOG2" | grep -oE '[0-9]+ [Pp]ackages?' | head -1)"
    grep -E "^(Total size|Total download size|Installed size|Total size of inbound packages)" "$LOG2" || :
    echo "app images for $ARCH ($IMAGE_COUNT), stacks: $(tr '\n' ' ' < "$PLAN/stacks.txt")"
    cut -f1 "$PLAN/images.tsv" | sed 's/^/  /'
  fi
  cp "$PLAN/quorate.ks" "$OUT/logs/$EDITION-$ARCH${OFFLINE:+-offline}.ks"
  echo "kickstart: $OUT/logs/$EDITION-$ARCH${OFFLINE:+-offline}.ks; no image built (dry run)"
  exit 0
fi

KS="$PLAN/quorate.ks"
MEDIA_REPO="$REPO"
EXTRA_DIRS=()
if [ -n "$OFFLINE" ]; then
  step "Offline: every package of the install into one repository"
  OFF="$OUT/offline-$EDITION-$ARCH"
  MEDIA_REPO="$OFF/quorate-repo"
  rm -rf "$MEDIA_REPO" && mkdir -p "$MEDIA_REPO"
  DL=("${RESOLVE[@]/--assumeno/-y}")
  if [ -n "$DNF5" ]; then
    "${DL[@]}" --setopt=cachedir="$WORK/dnfcache" --setopt=keepcache=True install --downloadonly \
      "${PKGS[@]}" "${ADDS[@]}" > "$OUT/logs/offline-download-$EDITION-$ARCH.log" 2>&1 \
      || { tail -30 "$OUT/logs/offline-download-$EDITION-$ARCH.log"; fail "downloading the packages failed"; }
  else
    "${DL[@]}" --setopt=cachedir="$WORK/dnfcache" --setopt=keepcache=True install --downloadonly \
      --downloaddir="$WORK/download" "${PKGS[@]}" "${ADDS[@]}" > "$OUT/logs/offline-download-$EDITION-$ARCH.log" 2>&1 \
      || { tail -30 "$OUT/logs/offline-download-$EDITION-$ARCH.log"; fail "downloading the packages failed"; }
  fi
  find "$WORK/dnfcache" "$WORK/download" "$WORK/resolve" -name '*.rpm' -exec mv -n {} "$MEDIA_REPO/" \; 2>/dev/null || :
  cp -n "$REPO"/*.rpm "$MEDIA_REPO/"
  # Anaconda installs the groups (@core, @standard) from the same comps the build resolved them with.
  i=0
  while read -r comps; do
    i=$((i + 1))
    case "$comps" in
      *.zst) zstd -q -d -c "$comps" > "$WORK/comps-$i.xml" ;;
      *.gz)  gzip -d -c "$comps" > "$WORK/comps-$i.xml" ;;
      *.xz)  xz -d -c "$comps" > "$WORK/comps-$i.xml" ;;
      *)     cp "$comps" "$WORK/comps-$i.xml" ;;
    esac
  done < <(find "$WORK/dnfcache" "$WORK/resolve" -name '*comps*.xml*' 2>/dev/null | sort)
  [ "$i" -gt 0 ] || fail "the package groups (comps) were not downloaded"
  python3 "$ROOT/build/editions.py" merge-comps "$WORK/comps.xml" "$WORK"/comps-*.xml
  find "$WORK/dnfcache" -name '*.rpm' -delete 2>/dev/null || :
  createrepo_c -q -g "$WORK/comps.xml" "$MEDIA_REPO"
  echo "$(ls "$MEDIA_REPO"/*.rpm | wc -l) packages, $(du -sh "$MEDIA_REPO" | cut -f1)"
  # The offline repository must hold the whole install by itself: resolve it again from it alone.
  OFFRES=(dnf --setopt=reposdir=/dev/null --repofrompath="media,file://$MEDIA_REPO" --setopt=media.gpgcheck=0
          --installroot="$WORK/resolve-offline" --releasever="$BASE_RELEASE" --assumeno "${EXARGS[@]}")
  [ -n "$DNF5" ] && OFFRES+=(--use-host-config)
  set +e
  "${OFFRES[@]}" install "${PKGS[@]}" "${ADDS[@]}" > "$OUT/logs/offline-resolve-$EDITION-$ARCH.log" 2>&1
  set -e
  grep -q "^Transaction Summary" "$OUT/logs/offline-resolve-$EDITION-$ARCH.log" \
    || { tail -30 "$OUT/logs/offline-resolve-$EDITION-$ARCH.log"; fail "the offline repository is not complete"; }

  step "Offline: the app images for $ARCH (zstd docker archives, loaded by quorate-images on the server)"
  # One archive cache per architecture, shared by the editions (hard links; Quorate 1's x86_64 archives count).
  CACHE="$OUT/image-cache-$ARCH"
  IMG="$OFF/quorate-images"
  mkdir -p "$CACHE" && rm -rf "$IMG" && mkdir -p "$IMG"
  DARCH=$(case "$ARCH" in x86_64) echo amd64 ;; aarch64) echo arm64 ;; esac)
  printf '{\n  "images": {\n' > "$WORK/index.json.part"
  first=1
  while IFS=$'\t' read -r ref src file; do
    if [ -z "${QUORATE_REFRESH_IMAGES:-}" ] && [ ! -s "$CACHE/$file" ] && [ "$ARCH" = x86_64 ] \
       && [ -s "$OUT/offline/quorate-images/$file" ]; then
      ln "$OUT/offline/quorate-images/$file" "$CACHE/$file" 2>/dev/null || cp "$OUT/offline/quorate-images/$file" "$CACHE/$file"
    fi
    if [ ! -s "$CACHE/$file" ] || [ -n "${QUORATE_REFRESH_IMAGES:-}" ]; then
      tar="$WORK/image.tar"; ok=
      for from in "$src" "$ref"; do
        rm -f "$tar"
        if skopeo copy -q --retry-times 3 --override-os linux --override-arch "$DARCH" \
             "docker://$from" "docker-archive:$tar:$ref" >/dev/null 2>"$WORK/skopeo.err"; then ok=1; break; fi
        [ "$from" = "$ref" ] && break
      done
      [ -n "$ok" ] || { cat "$WORK/skopeo.err"; fail "could not fetch $ref for $DARCH"; }
      zstd -q -T0 -6 --rm -f -o "$CACHE/$file.part" "$tar" && mv "$CACHE/$file.part" "$CACHE/$file"
    fi
    ln "$CACHE/$file" "$IMG/$file" 2>/dev/null || cp "$CACHE/$file" "$IMG/$file"
    sha=$(sha256sum "$IMG/$file" | cut -d' ' -f1)
    bytes=$(stat -c %s "$IMG/$file")
    [ -n "$first" ] || printf ',\n' >> "$WORK/index.json.part"
    first=
    printf '    "%s": {"file": "%s", "sha256": "%s", "bytes": %s}' "$ref" "$file" "$sha" "$bytes" >> "$WORK/index.json.part"
    printf '  %-55s %6s MB\n' "$ref" "$((bytes / 1000000))"
  done < "$PLAN/images.tsv"
  printf '\n  }\n}\n' >> "$WORK/index.json.part"
  python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$WORK/index.json.part"
  mv "$WORK/index.json.part" "$IMG/index.json"
  echo "$(du -sh "$IMG" | cut -f1) of app images"
  EXTRA_DIRS=(-a "$IMG")

  if [ -n "$DRIVER_PACK_PROFILES" ] && [ -z "${QUORATE_NO_DRIVER_PACK:-}" ]; then
    # S7's AI driver pack for the hardware this image may meet (editions/fragments/ai-drivers.yaml x-driver-pack:
    # consumer x86_64 AMD Halo + NVIDIA, DOD x86_64 AMD Halo, aarch64 GB10), on the image as quorate-driver-pack/
    # (the fragment copies it to the new system). NVIDIA's driver, where the fragment wants it, is unmodified and
    # comes with NVIDIA's licence text (Jim, 26 Nov); QUORATE_NO_NVIDIA=1 leaves it out.
    NVOPT=--include-nvidia
    { [ -z "$DRIVER_PACK_NVIDIA" ] || [ -n "${QUORATE_NO_NVIDIA:-}" ]; } && NVOPT=--no-nvidia
    step "Offline: the AI driver pack ($DRIVER_PACK_PROFILES, ${NVOPT#--})"
    DP="$OFF/quorate-driver-pack"
    rm -rf "$DP"
    for f in "$MEDIA_REPO"/*.rpm; do rpm -qp --qf '%{NAME}\n' "$f" 2>/dev/null; done | sort -u > "$WORK/on-image.txt"
    bash "$ROOT/build/driver-pack.sh" --here --base "$BASE" --release "$VERSION_ID" --arch "$ARCH" \
        --profile "$DRIVER_PACK_PROFILES" --out "$DP" --exclude-from "$WORK/on-image.txt" "$NVOPT" \
        > "$OUT/logs/driver-pack-$EDITION-$ARCH.log" 2>&1 \
      || { tail -20 "$OUT/logs/driver-pack-$EDITION-$ARCH.log"; fail "the AI driver pack was not made"; }
    echo "$(du -sh "$DP" | cut -f1) of drivers"
    EXTRA_DIRS+=(-a "$DP")
  fi

  if [ "$FAMILY" = dod ]; then
    # Keycloak's FIPS mode needs the Bouncy Castle FIPS jars (S2): pinned in the identity module (name, Maven
    # Central URL, SHA-256); the identity fragment copies quorate-bcfips/ to the new system.
    step "Offline: the Bouncy Castle FIPS jars for Keycloak (quorate-bcfips/)"
    BC="$OFF/quorate-bcfips"
    rm -rf "$BC" && mkdir -p "$BC"
    PYTHONPATH="$ROOT/src" python3 -c 'from quorate.modules.identity import BCFIPS
for name, url, sha in BCFIPS: print(name, url, sha)' | while read -r name url sha; do
      curl -fsSL --retry 3 -o "$BC/$name" "$url" || fail "could not fetch $url"
      echo "$sha  $BC/$name" | sha256sum -c --quiet - || fail "$name: SHA-256 does not match the identity module's pin"
      echo "  $name"
    done
    EXTRA_DIRS+=(-a "$BC")
  fi
  # Folders made elsewhere, put on the image as they are when present (the kickstart's %post copies them):
  #   $OUT/quorate-ai-pack/ (with quorate-ai-pack.json)  (S3: models and agents for the first setup)
  #   $OUT/gb10/<base>-aarch64/gb10-repo                   (S6: build/aarch64/build-gb10.sh, aarch64 images)
  if [ -f "$OUT/quorate-ai-pack/quorate-ai-pack.json" ]; then
    rm -rf "$OFF/quorate-ai-pack" && cp -al "$OUT/quorate-ai-pack" "$OFF/quorate-ai-pack" 2>/dev/null \
      || cp -a "$OUT/quorate-ai-pack" "$OFF/quorate-ai-pack"
    EXTRA_DIRS+=(-a "$OFF/quorate-ai-pack")
    echo "AI pack: $(du -sh "$OFF/quorate-ai-pack" | cut -f1)"
  fi
  GB10_REPO="$OUT/gb10/$BASE-$ARCH/gb10-repo"
  if [ "$ARCH" = aarch64 ] && [ -f "$GB10_REPO/repodata/repomd.xml" ]; then
    EXTRA_DIRS+=(-a "$GB10_REPO")
    echo "GB10 repository: $(du -sh "$GB10_REPO" | cut -f1)"
  fi
fi

step "Installer image (lorax: $PRODUCT $SHORT_VERSION on $BASE_TAG)"
# In a container the FAT EFI image is made with mtools (lorax and mkksiso both make one; no vfat loop mounts there).
[ -n "${QUORATE_IN_CONTAINER:-}" ] && python3 "$ROOT/build/lorax-mtools.py"
# One installer per edition: it carries the edition's identity (quorate-release-<edition>: the installer's name,
# its Anaconda profile) and look (quorate-logos or quorate-logos-dod).
LORAX="$OUT/lorax-$TAG-$EDITION"
STAMP="$PRODUCT $SHORT_VERSION $TAG $EDITION"
if [ -n "${QUORATE_REUSE_LORAX:-}" ] && [ -f "$LORAX/images/boot.iso" ]; then
  echo "Reusing $LORAX/images/boot.iso, made for: $(cat "$LORAX/quorate-stamp" 2>/dev/null || echo unknown)"
  [ "$(cat "$LORAX/quorate-stamp" 2>/dev/null)" = "$STAMP" ] \
    || echo "  (its boot menu and installer identity are that build's; this edition's packages come from the kickstart)"
else
  rm -rf "$LORAX"
  LORAX_ARGS=(-p "$PRODUCT" -v "$SHORT_VERSION" -r "$SHORT_VERSION" --isfinal --skip-branding --volid "$VOLID"
              -s "file://$REPO" --tmp "$WORK" --logfile "$OUT/logs/lorax-$TAG.log")
  [ "$ARCH" = x86_64 ] && LORAX_ARGS+=(--nomacboot)
  for r in "$PLAN"/lorax-repos/*.repo; do LORAX_ARGS+=(--repo "$r"); done
  for p in $INSTALLER_PKGS; do LORAX_ARGS+=(--installpkgs "$p"); done
  lorax "${LORAX_ARGS[@]}" "$LORAX" || fail "lorax failed ($OUT/logs/lorax-$TAG.log, program.log, pylorax.log)"
  echo "$STAMP" > "$LORAX/quorate-stamp"
  rm -rf "$LORAX/images/install.img" "$LORAX/images/pxeboot"     # inside boot.iso already; mkksiso needs only that
fi

step "Quorate install image (mkksiso: kickstart + Quorate packages${OFFLINE:+ + every package and app image})"
ISO="$OUT/$ISO_NAME"
rm -f "$ISO" "$ISO.sha256"
cp "$KS" "$OUT/logs/${ISO_NAME%.iso}.ks"
MK=(mkksiso --ks "$KS" -a "$MEDIA_REPO" "${EXTRA_DIRS[@]}" -V "$VOLID")
# The installer gets the arguments that matter to it (fips=1, the GB10's); not "rhgb": the installer's initrd has no
# Quorate splash (plymouth-theme-quorate is installed on the system, not in the installer), and its default theme
# without the vendor's artwork draws rows of '#' until Anaconda starts.
INSTALLER_ARGS=$( (printf '%s\n' $BOOT_ARGS | grep -vx rhgb || true) | tr '\n' ' ' | sed 's/ *$//')
[ -n "$INSTALLER_ARGS" ] && MK+=(-c "$INSTALLER_ARGS")
"${MK[@]}" "$LORAX/images/boot.iso" "$ISO"
( cd "$OUT" && sha256sum "$ISO_NAME" > "$ISO_NAME.sha256" )
ls -lh "$ISO"
[ -n "$MISSING_FRAGMENTS" ] && echo "Built without the fragments that do not exist yet: $MISSING_FRAGMENTS"
echo "Write it to a USB stick (Fedora Media Writer, balenaEtcher, or: sudo dd if=$ISO of=/dev/sdX bs=4M status=progress oflag=sync)"
