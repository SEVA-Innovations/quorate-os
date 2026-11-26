#!/bin/bash
# Quorate - build an offline AI driver pack (S7). docs/decisions/ai-drivers.md, section 5.
#
#   build/driver-pack.sh --base fedora|el --arch x86_64|aarch64 --profile amd-halo|amd|nvidia|nvidia-gb10[,...] \
#                        [--release 45|10.3] [--out DIR] [--rocm-source distribution|amd] [--nvidia-source almalinux|cuda]
#                        [--no-nvidia] [--with-worker linux|windows] [--sign KEY.pem] [--exclude-from FILE] [--here]
#                        [--dry-run]
#     --profile a,b     several hardware profiles in one pack (the offline image: amd-halo,nvidia on x86_64)
#     --no-nvidia       leave NVIDIA's driver out (it is in by default where a profile needs it)
#     --here            resolve and download on this machine (it must be the base: the offline build's container)
#                       instead of in the base's container through Docker
#   build/driver-pack.sh --profile windows --arch x86_64 [--out DIR] [--dry-run]     the Windows worker pack
#
# What it makes (a folder; copy it to a USB drive, or the offline build puts it on the image as quorate-driver-pack/):
#   quorate-driver-pack.json   manifest: id, base, release, arch, profiles, components, every file with size + SHA-256
#   quorate-driver-pack.json.sig  (with --sign) ECDSA/RSA signature over the manifest, SHA-384, checked on install
#   SHA256SUMS                 the same checksums for people (sha256sum -c SHA256SUMS)
#   rpms/                      a dnf repository (createrepo_c): the components' packages and the dependencies the
#                              edition's own image does not carry (--exclude-from FILE: package names already there)
#   keys/                      the vendors' RPM signing keys (dnf checks every package against them)
#   windows/                   (Windows pack) Lemonade's MSI, nginx for Windows, the worker setup
#   worker/                    (--with-worker) the AI worker setup files (src/ai-worker)
#   LICENSES/                  every package's licence; NOTICE.txt says what may be redistributed and why
#   rpms/NVIDIA-LICENSE.txt    NVIDIA's licence text, unmodified, taken from NVIDIA's own driver package (also in
#   LICENSES/NVIDIA-LICENSE.txt and, as text, in the manifest's "licences")
#
# Licences: NVIDIA's driver is redistributable only unmodified (NVIDIA licence 2.1.2, the Linux exception): the pack
# carries NVIDIA's packages as NVIDIA (or AlmaLinux / RPM Fusion) signed them, with NVIDIA's licence next to them
# (Jim's decision, 26 Nov 2026: the driver goes on offline media). --no-nvidia leaves it out. The CUDA toolkit is never
# packed (the AI containers carry their own CUDA).
# Everything else is open source (ROCm, Mesa, XRT, amdxdna) or redistributable firmware (linux-firmware).
#
# Rules: the real build runs in the base's container (docker), downloads from the vendors' HTTPS repositories and
# checks their signatures; --dry-run prints the plan and downloads nothing. Owner: S7.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/.." && pwd)
BASE=fedora ARCH=x86_64 PROFILE=amd-halo RELEASE="" OUT="" DRY=0 INCLUDE_NVIDIA=1 ROCM_SOURCE=distribution
NVIDIA_SOURCE=almalinux WORKER="" SIGN="" EXCLUDE_FROM="" HERE_MODE=0
NGINX_WIN_VERSION=1.30.8
NGINX_WIN_SHA256=ccd0c03ff665d4534e6595e455624ededc9eeb11a81a6a128920fcc928be1151   # nginx.org, 2026-11-26
LEMONADE_MSI=https://github.com/lemonade-sdk/lemonade/releases/download/v11.9.0/lemonade-server-minimal.msi

die() { echo "driver-pack: $*" >&2; exit 2; }
say() { echo "» $*"; }
detail() { echo "· $*"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --base) BASE=$2; shift 2 ;;
    --arch) ARCH=$2; shift 2 ;;
    --profile) PROFILE=$2; shift 2 ;;
    --release) RELEASE=$2; shift 2 ;;
    --out) OUT=$2; shift 2 ;;
    --rocm-source) ROCM_SOURCE=$2; shift 2 ;;
    --nvidia-source) NVIDIA_SOURCE=$2; shift 2 ;;
    --include-nvidia) INCLUDE_NVIDIA=1; shift ;;       # the default now; kept so older command lines still work
    --no-nvidia) INCLUDE_NVIDIA=0; shift ;;
    --here) HERE_MODE=1; shift ;;
    --with-worker) WORKER=$2; shift 2 ;;
    --sign) SIGN=$2; shift 2 ;;
    --exclude-from) EXCLUDE_FROM=$2; shift 2 ;;
    --dry-run) DRY=1; shift ;;
    -h|--help) sed -n '2,38p' "$0"; exit 0 ;;
    *) die "unknown option $1 (see --help)" ;;
  esac
done

case "$ARCH" in x86_64|aarch64) ;; *) die "--arch is x86_64 or aarch64" ;; esac
for prof in ${PROFILE//,/ }; do
  case "$prof" in amd-halo|amd|nvidia|nvidia-gb10|windows) ;; *) die "--profile: amd-halo, amd, nvidia, nvidia-gb10 or windows" ;; esac
done
[ "$PROFILE" = windows ] || [[ ",$PROFILE," != *,windows,* ]] || die "the Windows pack is a pack of its own (--profile windows)"
if [ "$PROFILE" = windows ]; then BASE=windows; fi
case "$BASE" in
  fedora) RELEASE=${RELEASE:-45}; IMAGE="registry.fedoraproject.org/fedora:${RELEASE}" ;;
  el) RELEASE=${RELEASE:-10.3}; IMAGE="docker.io/library/almalinux:${RELEASE%%.*}" ;;
  windows) RELEASE=${RELEASE:-11}; IMAGE="" ;;
  *) die "--base is fedora or el" ;;
esac
STAMP=$(date -u +%Y%m%d)
ID="${BASE}${RELEASE}-${ARCH}-${PROFILE//,/+}-${STAMP}"
OUT=${OUT:-"${QUORATE_OUT:-$REPO/out}/driver-packs/$ID"}

VARIANT=""
if [ "$BASE" = el ] && [ "$ROCM_SOURCE" = amd ]; then VARIANT=el-amd; fi

# ------------------------------------------------------------------------------------------------- the plan
catalog() {
  PYTHONPATH="$REPO/src" python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1])
from quorate.modules import ai_drivers as ad
import json
base, profiles, variant, nvsrc = sys.argv[2:6]
cat = {}
for profile in profiles.split(","):
    cat.update(ad.catalog_for(base, profile, variant))
if base == "el" and "nvidia-driver" in cat and nvsrc == "cuda":
    cat["nvidia-driver"] = {**cat["nvidia-driver"], "packages": ad.CATALOG["nvidia-driver"]["packages"]["el-cuda"],
                            "repo": "cuda"}
print(json.dumps(cat))' "$REPO/src" "$1" "$2" "$3" "$4"
}

if [ "$PROFILE" = windows ]; then
  CATALOG='{}'
else
  CATALOG=$(catalog "$BASE" "$PROFILE" "$VARIANT" "$NVIDIA_SOURCE")
fi
COMPONENTS=$(python3 -c 'import json,sys; print(" ".join(json.loads(sys.argv[1])))' "$CATALOG")
if [ "$INCLUDE_NVIDIA" != 1 ] && [[ " $COMPONENTS " == *" nvidia-driver "* ]]; then
  SKIP_NVIDIA=1
else
  SKIP_NVIDIA=0
fi

say "Driver pack $ID"
detail "base $BASE $RELEASE, $ARCH, profile $PROFILE -> $OUT"
python3 - "$CATALOG" "$SKIP_NVIDIA" <<'EOF'
import json, sys
cat, skip = json.loads(sys.argv[1]), sys.argv[2] == "1"
for cid, c in cat.items():
    note = "  (left out: --no-nvidia)" if skip and cid == "nvidia-driver" else ""
    if cid == "nvidia-driver" and not skip:
        note = "  (unmodified, with NVIDIA's licence text: rpms/NVIDIA-LICENSE.txt)"
    print(f"· {cid}: {' '.join(c['packages']) or '-'}  [repo {c['repo']}; {c['licence']}]{note}")
EOF

REPOS_PLAN=()
case "$BASE" in
  fedora) REPOS_PLAN+=("fedora, updates (Fedora's signed repositories)")
          [[ " $COMPONENTS " == *" nvidia-driver "* ]] && [ "$SKIP_NVIDIA" = 0 ] && REPOS_PLAN+=("RPM Fusion free + nonfree") ;;
  el) REPOS_PLAN+=("AlmaLinux BaseOS, AppStream, CRB; EPEL 10")
      [ "$VARIANT" = el-amd ] && REPOS_PLAN+=("AMD ROCm 10.2 (stable.repo.amd.com)")
      [[ " $COMPONENTS " == *" nvidia-driver "* ]] && [ "$SKIP_NVIDIA" = 0 ] && REPOS_PLAN+=("AlmaLinux NVIDIA ($NVIDIA_SOURCE)") ;;
esac
[[ " $COMPONENTS " == *" nvidia-container-toolkit "* ]] && REPOS_PLAN+=("NVIDIA Container Toolkit (nvidia.github.io)")
for r in "${REPOS_PLAN[@]}"; do detail "repository: $r"; done
if [[ " $COMPONENTS " == *" xrt "* ]]; then
  detail "XRT: rebuilt from Fedora 46 / EPEL 10.4's xrt source package for $BASE $RELEASE (rpmbuild --rebuild)"
fi
if [ "$BASE" = el ] && [[ " $COMPONENTS " == *" npu-driver "* ]] && [ "${RELEASE#*.}" -lt 4 ] 2>/dev/null; then
  detail "amdxdna: AMD's xdna-driver (DKMS plug-in RPM) built for EL $RELEASE (its kernel has no amdxdna)"
fi
if [ "$PROFILE" = windows ]; then
  detail "windows: Lemonade Server MSI ($LEMONADE_MSI; Authenticode checked on the PC)"
  detail "windows: nginx for Windows $NGINX_WIN_VERSION (sha256 $NGINX_WIN_SHA256)"
  WORKER=${WORKER:-windows}
fi
[ -n "$WORKER" ] && detail "worker: AI worker setup for $WORKER (src/ai-worker)"
[ -n "$SIGN" ] && detail "signature: openssl dgst -sha384 -sign $SIGN"
if [ "$DRY" = 1 ]; then
  say "Dry run: nothing downloaded"
  exit 0
fi

# ------------------------------------------------------------------------------------------------- the build
command -v docker >/dev/null || [ "$PROFILE" = windows ] || [ "$HERE_MODE" = 1 ] || die "docker is needed (the packages are resolved in the base's own container)"
mkdir -p "$OUT/rpms" "$OUT/keys" "$OUT/LICENSES"
PACKAGES=$(python3 -c 'import json,sys
cat = json.loads(sys.argv[1]); skip = sys.argv[2] == "1"
print(" ".join(p for cid, c in cat.items() if not (skip and cid == "nvidia-driver") for p in c["packages"]))' "$CATALOG" "$SKIP_NVIDIA")

if [ "$PROFILE" != windows ] && [ -n "$PACKAGES" ]; then
  NV_PACKAGES=$(python3 -c 'import json,sys; c = json.loads(sys.argv[1]).get("nvidia-driver"); print(" ".join(c["packages"]) if c else "")' "$CATALOG")
  INNER='
      dnf -y install dnf-plugins-core createrepo_c rpm-build cpio >/dev/null
      if [ "$BASE" = el ]; then
        dnf config-manager --set-enabled crb; dnf -y install epel-release >/dev/null
        if [ "$VARIANT" = el-amd ]; then
          printf "[amdrocm-stable]\nname=AMD ROCm 10.2\nbaseurl=https://stable.repo.amd.com/rocm/core/packages/rhel10/\$basearch\nenabled=1\ngpgcheck=1\ngpgkey=https://stable.repo.amd.com/rocm/gpg/packages.gpg\n" > /etc/yum.repos.d/amd-rocm.repo
        fi
        if [ "$SKIP_NVIDIA" = 0 ] && echo " $PACKAGES " | grep -q nvidia; then dnf -y install almalinux-release-nvidia-driver >/dev/null; fi
      elif [ "$SKIP_NVIDIA" = 0 ] && echo " $PACKAGES " | grep -q nvidia; then
        dnf -y install "https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-${RELEASE}.noarch.rpm" \
                       "https://mirrors.rpmfusion.org/nonfree/fedora/rpmfusion-nonfree-release-${RELEASE}.noarch.rpm" >/dev/null
      fi
      if echo " $PACKAGES " | grep -q nvidia-container-toolkit; then
        curl -fsSL https://nvidia.github.io/libnvidia-container/stable/rpm/nvidia-container-toolkit.repo -o /etc/yum.repos.d/nvidia-container-toolkit.repo
      fi
      want=""
      for p in $PACKAGES; do
        if [ "$p" = xrt ] || [ "$p" = xrt-plugin-amdxdna ]; then continue; fi    # built below
        want="$want $p"
      done
      dnf download --resolve --destdir $PACK/rpms $want
      if [ -f $EXCL ]; then
        for f in $PACK/rpms/*.rpm; do n=$(rpm -qp --qf "%{NAME}" "$f"); grep -qx "$n" $EXCL && rm -f "$f"; done
      fi
      if echo " $PACKAGES " | grep -q " xrt "; then
        src=fedora; [ "$BASE" = el ] && src=epel10.4
        dnf download --source --repofrompath=srpms,https://dl.fedoraproject.org/pub/$([ "$BASE" = el ] && echo epel/10.4/Everything/source/tree || echo fedora/linux/development/rawhide/Everything/source/tree) --repo=srpms xrt --destdir /tmp
        dnf -y builddep /tmp/xrt-*.src.rpm >/dev/null
        rpmbuild --rebuild /tmp/xrt-*.src.rpm --define "_rpmdir /tmp/built"
        find /tmp/built -name "*.rpm" -exec cp {} $PACK/rpms/ \;
      fi
      # NVIDIA'"'"'s licence, unmodified, from NVIDIA'"'"'s own driver package: next to the packages and in LICENSES/.
      if [ "$SKIP_NVIDIA" = 0 ] && [ -n "$NV_PACKAGES" ]; then
        lic=""
        for f in "$PACK"/rpms/*.rpm; do
          n=$(rpm -qp --qf "%{NAME}" "$f")
          case "$n" in nvidia-driver|nvidia-driver-libs|xorg-x11-drv-nvidia|xorg-x11-drv-nvidia-libs|xorg-x11-drv-nvidia-cuda) ;; *) continue ;; esac
          for l in $(rpm -qpL "$f" 2>/dev/null); do
            case "$(basename "$l")" in LICENSE|LICENSE.txt|NVIDIA-LICENSE*) ;; *) continue ;; esac
            tmp=$(mktemp -d); (cd "$tmp" && rpm2cpio "$f" | cpio -idm --quiet ".$l")
            if [ -s "$tmp$l" ]; then
              cp "$tmp$l" "$PACK/rpms/NVIDIA-LICENSE.txt"; cp "$tmp$l" "$PACK/LICENSES/NVIDIA-LICENSE.txt"
              printf "%s\n%s\n" "$(basename "$f")" "$l" > "$PACK/LICENSES/NVIDIA-LICENSE.origin"; lic=1
            fi
            rm -rf "$tmp"; [ -n "$lic" ] && break
          done
          [ -n "$lic" ] && break
        done
        [ -n "$lic" ] || { echo "driver-pack: NVIDIA'"'"'s licence text was not found in its driver packages" >&2; exit 3; }
      fi
      cp /etc/pki/rpm-gpg/RPM-GPG-KEY-* $PACK/keys/ 2>/dev/null || true
      for f in $PACK/rpms/*.rpm; do rpm -qp --qf "%{NAME}: %{LICENSE}\n" "$f"; done | sort -u > $PACK/LICENSES/packages.txt
      createrepo_c -q $PACK/rpms'
  if [ "$HERE_MODE" = 1 ]; then
    say "Resolving and downloading on this machine ($(. /etc/os-release; echo "$PRETTY_NAME"))"
    BASE="$BASE" RELEASE="$RELEASE" VARIANT="$VARIANT" NVSRC="$NVIDIA_SOURCE" PACKAGES="$PACKAGES" \
      SKIP_NVIDIA="$SKIP_NVIDIA" NV_PACKAGES="$NV_PACKAGES" PACK="$OUT" EXCL="${EXCLUDE_FROM:-/nonexistent}" \
      bash -euo pipefail -c "$INNER"
  else
    say "Resolving and downloading in $IMAGE"
    PLATFORM=linux/amd64; [ "$ARCH" = aarch64 ] && PLATFORM=linux/arm64
    docker run --rm --platform "$PLATFORM" -v "$OUT:/pack:Z" ${EXCLUDE_FROM:+-v "$EXCLUDE_FROM:/exclude.txt:ro,Z"} \
      -e BASE="$BASE" -e RELEASE="$RELEASE" -e VARIANT="$VARIANT" -e NVSRC="$NVIDIA_SOURCE" -e PACKAGES="$PACKAGES" \
      -e SKIP_NVIDIA="$SKIP_NVIDIA" -e NV_PACKAGES="$NV_PACKAGES" -e PACK=/pack -e EXCL=/exclude.txt \
      "$IMAGE" bash -euo pipefail -c "$INNER"
  fi
  if [ "$BASE" = el ] && [[ " $COMPONENTS " == *" npu-driver "* ]] && [ "${RELEASE#*.}" -lt 4 ] 2>/dev/null; then
    say "Building AMD's amdxdna DKMS plug-in for EL $RELEASE (github.com/amd/xdna-driver)"
    detail "not automated yet: build it with xdna-driver's build/build.sh -release in $IMAGE and copy the RPM to $OUT/rpms"
  fi
fi

if [ "$PROFILE" = windows ]; then
  mkdir -p "$OUT/windows"
  say "Windows worker files"
  curl -fsSL -o "$OUT/windows/nginx-$NGINX_WIN_VERSION.zip" "https://nginx.org/download/nginx-$NGINX_WIN_VERSION.zip"
  echo "$NGINX_WIN_SHA256  $OUT/windows/nginx-$NGINX_WIN_VERSION.zip" | sha256sum -c -
  curl -fsSL -o "$OUT/windows/lemonade-server-minimal.msi" "$LEMONADE_MSI"
fi
if [ -n "$WORKER" ]; then
  mkdir -p "$OUT/worker"
  cp -a "$REPO/src/ai-worker/$WORKER/." "$OUT/worker/"
fi

cat > "$OUT/LICENSES/NOTICE.txt" <<EOF
Quorate AI driver pack $ID
Every file is unmodified from its publisher's signed repository or download page (see quorate-driver-pack.json for
where each came from). Open-source packages carry their own licences (LICENSES/packages.txt). Firmware from
linux-firmware is redistributable under its licence files. NVIDIA's driver packages, when present, are redistributed
unmodified under section 2.1.2 of the NVIDIA software licence, whose text is NVIDIA-LICENSE.txt (unmodified, from
NVIDIA's own package; also rpms/NVIDIA-LICENSE.txt next to the packages). The CUDA toolkit is not included.
EOF

say "Writing the manifest"
META=$(mktemp)
python3 - "$CATALOG" "$ID" "$BASE" "$RELEASE" "$ARCH" "$PROFILE" "$SKIP_NVIDIA" "$OUT" > "$META" <<'EOF'
import json, os, sys
cat, pid, base, release, arch, profile, skip, out = sys.argv[1:]
comps = [{"id": cid, "packages": c["packages"], "repo": c["repo"], "licence": c["licence"]}
         for cid, c in json.loads(cat).items() if not (skip == "1" and cid == "nvidia-driver")]
if profile == "windows":
    comps = [{"id": "windows-worker", "packages": [], "repo": "download", "licence": "Apache-2.0 (Lemonade), BSD-2-Clause (nginx)"}]
meta = {"id": pid, "base": base, "release": release, "arch": arch, "profiles": profile.split(","),
        "components": comps, "made_by": "build/driver-pack.sh", "nvidia_driver": skip != "1" and any(
            c["id"] == "nvidia-driver" for c in comps)}
lic = os.path.join(out, "LICENSES", "NVIDIA-LICENSE.txt")
if os.path.isfile(lic):
    origin = open(os.path.join(out, "LICENSES", "NVIDIA-LICENSE.origin")).read().split("\n") \
        if os.path.isfile(os.path.join(out, "LICENSES", "NVIDIA-LICENSE.origin")) else ["", ""]
    text = open(lic, encoding="utf-8", errors="surrogateescape").read()
    meta["licences"] = {"nvidia-driver": {"files": ["rpms/NVIDIA-LICENSE.txt", "LICENSES/NVIDIA-LICENSE.txt"],
                                          "from_package": origin[0], "path_in_package": origin[1],
                                          "text": text}}
    for c in comps:
        if c["id"] == "nvidia-driver":
            c["licence_file"] = "rpms/NVIDIA-LICENSE.txt"
    info = {"licence": "NVIDIA software licence (unmodified)", "component": "nvidia-driver", "origin": origin[0]}
    meta["file_info"] = {"rpms/NVIDIA-LICENSE.txt": info, "LICENSES/NVIDIA-LICENSE.txt": info}
print(json.dumps(meta))
EOF
PYTHONPATH="$REPO/src" python3 -m quorate.modules.ai_drivers manifest "$OUT" "$META"
rm -f "$META"
if [ -n "$SIGN" ]; then
  openssl dgst -sha384 -sign "$SIGN" -out "$OUT/quorate-driver-pack.json.sig" "$OUT/quorate-driver-pack.json"
  detail "signed with $SIGN"
fi
PYTHONPATH="$REPO/src" python3 -m quorate.modules.ai_drivers verify "$OUT" --strict >/dev/null
say "Done: $OUT ($(du -sh "$OUT" | cut -f1))"
