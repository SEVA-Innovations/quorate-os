#!/bin/bash
# Build the Quorate layer package for DGX OS 7 / Ubuntu 24.04: out/quorate-layer_<version>_all.deb (S6).
# Architecture "all": Python, JavaScript and CSS only (arm64 on the GB10; amd64 works too for trying it out).
# Self-contained: the setup engine, the Control Center, the stacks, the units and the layer's own command are all in
# it. Installing the .deb only puts files in place; `sudo quorate-layer install --edition ...` makes the changes
# (src/layer/README.md).
#
#   build/layer/build.sh            -> $QUORATE_OUT (default out/) /quorate-layer_<version>_all.deb
# Needs: bash, python3, dpkg-deb (any Debian/Ubuntu, or Fedora's dpkg package). No network, no root.
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
OUT=${QUORATE_OUT:-$ROOT/out}
VERSION=$(tr -d ' \n' < "$ROOT/VERSION")
NAME=quorate-layer
DEB="$OUT/${NAME}_${VERSION}_all.deb"
command -v dpkg-deb >/dev/null || { echo "dpkg-deb is needed (apt install dpkg / dnf install dpkg)" >&2; exit 1; }

STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
PKG="$STAGE/$NAME"
mkdir -p "$PKG/DEBIAN" "$PKG/usr/sbin" "$PKG/usr/lib/quorate/python" "$PKG/usr/lib/quorate/layer" \
         "$PKG/usr/libexec/quorate" "$PKG/usr/share/quorate/firewalld" "$PKG/usr/share/cockpit/branding" \
         "$PKG/usr/lib/systemd/system" "$PKG/usr/lib/tmpfiles.d" "$PKG/usr/share/doc/$NAME"

copy_tree() {   # copy_tree SRC DEST: a source tree without caches
  mkdir -p "$2"
  (cd "$1" && find . -type f ! -path '*/__pycache__/*' ! -name '*.pyc' -print0) | while IFS= read -r -d '' f; do
    install -D -m 0644 "$1/$f" "$2/$f"
  done
}

# The setup engine (blueprint 3.8a paths), its commands, the stacks, the Control Center, Cockpit's login look.
copy_tree "$ROOT/src/quorate" "$PKG/usr/lib/quorate/python/quorate"
copy_tree "$ROOT/src/layer/quorate_layer" "$PKG/usr/lib/quorate/layer/quorate_layer"
install -m 0755 "$ROOT/src/layer/quorate-layer" "$PKG/usr/sbin/quorate-layer"
# quorate-firstboot is the Fedora/EL first start (firewalld, watchdog): `quorate-layer install` does its work here.
for f in "$ROOT"/src/libexec/*; do
  [ -f "$f" ] && [ "$(basename "$f")" != quorate-firstboot ] && install -m 0755 "$f" "$PKG/usr/libexec/quorate/"
done
copy_tree "$ROOT/src/stacks" "$PKG/usr/share/quorate/stacks"
copy_tree "$ROOT/src/cockpit/quorate" "$PKG/usr/share/cockpit/quorate"
for d in "$ROOT"/src/cockpit/branding/quorate*; do copy_tree "$d" "$PKG/usr/share/cockpit/branding/$(basename "$d")"; done
echo "$VERSION" > "$PKG/usr/share/quorate/VERSION"
# Quorate's firewalld service (the app ports), read by the ufw adapter (no firewalld on DGX OS).
install -m 0644 "$ROOT/src/files/usr/lib/firewalld/services/quorate.xml" "$PKG/usr/share/quorate/firewalld/"
# Units: Heal, the public summary, the offline images, quiet fans. NOT quorate-firstboot (Fedora/EL first start),
# NOT Docker's drop-in or daemon.json (DGX OS's Docker stays as NVIDIA set it up), NOT the watchdog, panic or
# journald settings (a shared machine keeps its own).
for u in quorate-heal.service quorate-heal.timer quorate-summary.service quorate-images.service quorate-fans.service; do
  install -m 0644 "$ROOT/src/files/usr/lib/systemd/system/$u" "$PKG/usr/lib/systemd/system/$u"
done
install -m 0644 "$ROOT/src/files/usr/lib/tmpfiles.d/quorate.conf" "$PKG/usr/lib/tmpfiles.d/quorate.conf"
install -m 0644 "$ROOT/src/layer/README.md" "$PKG/usr/share/doc/$NAME/README.md"
cat > "$PKG/usr/share/doc/$NAME/copyright" <<'EOF'
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: Quorate OS

Files: *
License: MIT
 See /usr/share/doc/quorate-layer/README.md. Vendored web libraries (Preact, htm) are MIT; their licences are in
 /usr/share/cockpit/quorate/vendor/.

Files: usr/share/cockpit/branding/quorate/fonts/*
License: OFL-1.1
 Inter, by Rasmus Andersson; the licence is next to the font (Inter-OFL.txt).
EOF

# The Python must compile with the oldest Python the engine promises (3.9) and DGX OS 7's (3.12): byte-compile here
# as a check only; the package ships sources (Python writes its caches on the machine).
python3 - "$PKG" <<'EOF'
import pathlib, py_compile, sys, tempfile
root = pathlib.Path(sys.argv[1])
for path in list(root.glob("usr/lib/quorate/**/*.py")) + [root / "usr/sbin/quorate-layer"] \
        + list(root.glob("usr/libexec/quorate/*")):
    if path.is_file() and (path.suffix == ".py" or path.read_text(errors="replace").startswith("#!/usr/bin/python3")):
        py_compile.compile(str(path), cfile=tempfile.mktemp(suffix=".pyc"), doraise=True)
EOF

SIZE=$(du -sk --exclude=DEBIAN "$PKG" | cut -f1)
cat > "$PKG/DEBIAN/control" <<EOF
Package: $NAME
Version: $VERSION
Architecture: all
Maintainer: Quorate OS <quorate@localhost>
Installed-Size: $SIZE
Depends: python3 (>= 3.9)
Recommends: ufw
Suggests: tailscale
Section: admin
Priority: optional
Homepage: https://quorate.home.arpa/
Description: Quorate on top of NVIDIA DGX OS 7 (Ubuntu 24.04)
 The Quorate Control Center (Cockpit > Quorate), the setup engine, the app
 stacks and the gateway (nginx with this machine's own certificates) on a
 DGX Spark or another NVIDIA GB10 machine, without wiping it. DGX OS keeps its
 kernel, NVIDIA driver, Docker and container toolkit.
 .
 Installing this package only puts files in place. Run
 "sudo quorate-layer install --edition consumer-server" (or dod-server) to set
 it up; "--dry-run" first shows every change. An existing CIPHER is left as
 it is unless "--adopt-cipher" is given.
EOF
cat > "$PKG/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = configure ]; then
  if [ -d /run/systemd/system ]; then systemctl daemon-reload || true; fi
  if ! grep -q '"state": "installed"' /etc/quorate/layer.json 2>/dev/null; then
    echo "Quorate layer files are in place. Next (shows every change first, changes nothing):"
    echo "  sudo quorate-layer install --edition consumer-server --dry-run"
  fi
fi
exit 0
EOF
cat > "$PKG/DEBIAN/prerm" <<'EOF'
#!/bin/sh
set -e
# Removing the package while the layer is set up: take the layer off first (CIPHER back on its own ports when it was
# moved behind the gateway). Quorate's data in /etc/quorate stays; quorate-layer uninstall --purge deletes it.
if [ "$1" = remove ] && grep -q '"state": "installed"' /etc/quorate/layer.json 2>/dev/null; then
  /usr/sbin/quorate-layer uninstall --yes
fi
if [ "$1" = remove ] || [ "$1" = upgrade ]; then
  find /usr/lib/quorate/python /usr/lib/quorate/layer -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
fi
exit 0
EOF
cat > "$PKG/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = remove ] || [ "$1" = purge ]; then
  if [ -d /run/systemd/system ]; then systemctl daemon-reload || true; fi
fi
exit 0
EOF
chmod 0755 "$PKG/DEBIAN/postinst" "$PKG/DEBIAN/prerm" "$PKG/DEBIAN/postrm"
for s in postinst prerm postrm; do sh -n "$PKG/DEBIAN/$s"; done

mkdir -p "$OUT"
dpkg-deb --root-owner-group -Zxz --build "$PKG" "$DEB" >/dev/null
( cd "$OUT" && sha256sum "$(basename "$DEB")" > "$(basename "$DEB").sha256" )
echo "$DEB ($(du -h "$DEB" | cut -f1))"
