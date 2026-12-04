#!/bin/bash
# Quorate - the packages branch: what quorate-update fetches from GitHub (docs/decisions/updates.md).
#   build/release-packages.sh [--out DIR] [--commit] [--branch packages]
# Takes every Quorate package the last builds made (out/repos/<base tag>-<arch>/all-rpms: run ./build.sh for a
# consumer and a DOD edition of each architecture first, from the same commit, so both bases carry the same
# release number), leaves out CIPHER's kit package (SEVA's proprietary software never goes to GitHub) and debug
# packages, and writes one dnf repository per base and architecture:
#   DIR/fedora45-x86_64/  DIR/el10-x86_64/  (and -aarch64 when built)   + editions/<edition>.txt (what it installs)
# --commit makes DIR the only content of the branch (one commit, no history: each release replaces the last, so
# old packages do not pile up in the repository). Push it with `git push --force origin packages`.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=${QUORATE_OUT:-$ROOT/out}
DIR="$OUT/packages-branch"; COMMIT=""; BRANCH=packages
while [ $# -gt 0 ]; do
  case "$1" in
    --out) DIR=${2:?}; shift ;;
    --commit) COMMIT=1 ;;
    --branch) BRANCH=${2:?}; shift ;;
    -h|--help) awk 'NR > 1 && !/^#/ {exit} NR > 1 {sub(/^# ?/, ""); print}' "$0"; exit 0 ;;
    *) echo "Unknown option: $1"; exit 2 ;;
  esac
  shift
done
command -v createrepo_c >/dev/null || { echo "needs createrepo_c"; exit 1; }
rm -rf "$DIR" && mkdir -p "$DIR"
found=0; releases=""
# The newest build's release number: architectures or bases built from an older commit are left out (they would
# put stale packages next to new ones).
relof() { local f; f=$(ls "$1"/quorate-os-[0-9]*.rpm 2>/dev/null | head -1); [ -n "$f" ] && rpm -qp --qf '%{RELEASE}\n' "$f" 2>/dev/null | sed 's/\.\(fc\|el\)[0-9_]*$//'; }
# (`|| :`: under pipefail, a missing architecture's folder, the last one tried, would end the script silently)
NEWEST=$(for s in "$OUT"/repos/*-x86_64/all-rpms "$OUT"/repos/*-aarch64/all-rpms; do [ -d "$s" ] && relof "$s" || :; done | sort -V | tail -1)
for src in "$OUT"/repos/*-x86_64/all-rpms "$OUT"/repos/*-aarch64/all-rpms; do
  [ -d "$src" ] || continue
  if [ "$(relof "$src")" != "$NEWEST" ]; then
    echo "  skipped $(basename "$(dirname "$src")"): built from an older commit (release $(relof "$src"), newest $NEWEST)"
    continue
  fi
  tag=$(basename "$(dirname "$src")")              # fedora45-x86_64, almalinux10-x86_64, ...
  arch=${tag##*-}; btag=${tag%-*}
  case "$btag" in
    fedora*) base=$btag; family=fedora ;;
    almalinux*|rocky*|rhel*|el*) base="el$(echo "$btag" | tr -dc 0-9)"; family=el ;;
    *) continue ;;
  esac
  # only this generation's packages (almalinux9 builds are older experiments)
  grep -q "^  major: *$(echo "$btag" | tr -dc 0-9)\b" "$ROOT/editions/bases.yaml" 2>/dev/null || [ "$family" = fedora ] || continue
  dest="$DIR/$base-$arch"; mkdir -p "$dest/editions"
  n=0
  # only what this base's editions install (editions.py repo-select, as each image's repository; never CIPHER)
  sel=$(mktemp)
  for ef in "$ROOT"/editions/*.yaml; do
    ed=$(basename "$ef" .yaml); [ "$ed" = bases ] && continue
    grep -qE "^base:[[:space:]]*$family\b" "$ef" || continue
    python3 "$ROOT/build/editions.py" repo-select "$ed" --arch "$arch" --rpms "$src" >> "$sel" \
      || { echo "repo-select failed for $ed $arch"; exit 1; }
  done
  for rpm in $(sort -u "$sel"); do
    case "$rpm" in /*) ;; *) rpm="$src/$rpm" ;; esac
    name=$(rpm -qp --qf '%{NAME}' "$rpm" 2>/dev/null)
    case "$name" in quorate-cipher*|*-debuginfo|*-debugsource) continue ;; esac
    cp -p "$rpm" "$dest/"; n=$((n + 1))
    releases="$releases $(rpm -qp --qf '%{RELEASE}' "$rpm" 2>/dev/null | sed 's/\.\(fc\|el\)[0-9_]*$//')"
  done
  rm -f "$sel"
  [ "$n" -gt 0 ] || { rmdir "$dest/editions" "$dest"; continue; }
  createrepo_c -q "$dest"
  for ef in "$ROOT"/editions/*.yaml; do
    ed=$(basename "$ef" .yaml); [ "$ed" = bases ] && continue
    grep -qE "^base:[[:space:]]*$family\b" "$ef" || continue
    plan=$(mktemp -d)
    if python3 "$ROOT/build/editions.py" plan "$ed" --arch "$arch" --allow-missing --out "$plan" >/dev/null 2>&1; then
      { echo "# $ed ($base $arch): the packages the edition installs (quorate-update adds the missing ones)"
        grep -vE '^(quorate-cipher)$' "$plan/packages.txt"; } > "$dest/editions/$ed.txt"
    fi
    rm -rf "$plan"
  done
  echo "  $base-$arch: $n packages, editions: $(ls "$dest/editions" | sed 's/.txt$//' | tr '\n' ' ')"
  found=$((found + 1))
done
[ "$found" -gt 0 ] || { echo "No built packages in $OUT/repos/*/all-rpms: build the editions first (./build.sh)"; exit 1; }
distinct=$(echo $releases | tr ' ' '\n' | sort -u | grep -c . || true)
[ "$distinct" -le 1 ] || echo "  WARNING: the packages carry $distinct different release numbers (built from different commits?)"
SHA=${QUORATE_SOURCE_SHA:-$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)}   # the commit on GitHub, when released from an export
VERSION=$(cat "$ROOT/VERSION")
REL=$(echo $releases | tr ' ' '\n' | sort -u | tail -1)
cat > "$DIR/README.md" <<EOF
# Quorate packages

Quorate $VERSION-$REL, built from \`$SHA\` (branch main). One dnf repository per base and architecture
(\`fedora45-*\`: the consumer editions; \`el10-*\`: the DOD editions), with \`editions/<edition>.txt\`: the packages
each edition installs. Installed Quorate machines fetch this branch with \`quorate-update\` (daily check:
quorate-update.timer) and upgrade from it with \`sudo quorate-update\` or \`sudo dnf upgrade\`.

This branch is made by \`build/release-packages.sh --commit\` and replaced at every release (no history). CIPHER's
kit package is never here: CIPHER comes from a Quorate stick or the Control Center's kit upload.
EOF
echo "packages: $DIR (Quorate $VERSION-$REL from $SHA)"
if [ -n "$COMMIT" ]; then
  idx=$(mktemp); rm -f "$idx"
  export GIT_INDEX_FILE="$idx"
  git -C "$ROOT" --work-tree="$DIR" add -A .
  tree=$(git -C "$ROOT" write-tree)
  unset GIT_INDEX_FILE; rm -f "$idx"
  commit=$(git -C "$ROOT" commit-tree "$tree" -m "Quorate packages $VERSION-$REL (main $SHA)")
  git -C "$ROOT" update-ref "refs/heads/$BRANCH" "$commit"
  echo "branch $BRANCH: $(git -C "$ROOT" log -1 --format='%h %s' "$BRANCH")"
fi
