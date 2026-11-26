#!/bin/bash
# Refresh the Control Center's vendored, offline web assets from the npm registry (dev tool, not shipped).
#   tests/ui/tools/vendor.sh            uses $QUORATE_UI_NODE (default /opt/quorate-dev/ui-node) as the scratch npm folder
# Pinned versions below; every package keeps its licence in vendor/licenses/. Then run tests/ui/tools/make-icons.mjs.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
NODE_DIR=${QUORATE_UI_NODE:-/opt/quorate-dev/ui-node}
V="$REPO/src/cockpit/quorate/vendor"
PKGS="preact@11.2.0 htm@3.1.1 uqr@0.1.3 @fontsource-variable/inter@5.3.0 @fontsource-variable/jetbrains-mono@5.3.0 lucide-static@1.80.0"
mkdir -p "$NODE_DIR" && cd "$NODE_DIR"
[ -f package.json ] || npm init -y >/dev/null
npm install --no-audit --no-fund $PKGS jsdom@31.0.1 >/dev/null
M="$NODE_DIR/node_modules"
rm -rf "$V" && mkdir -p "$V/fonts" "$V/licenses"
# ES modules; bare "preact" imports become relative paths (no import map: Cockpit's CSP blocks inline scripts)
cp "$M/preact/dist/preact.mjs" "$V/preact.js"
sed 's#from"preact"#from"./preact.js"#g; s#from "preact"#from "./preact.js"#g' "$M/preact/hooks/dist/hooks.mjs" > "$V/hooks.js"
cp "$M/htm/dist/htm.mjs" "$V/htm.js"
cp "$M/uqr/dist/index.mjs" "$V/uqr.js"
grep -q 'from"preact"\|from "preact"' "$V"/*.js && { echo "bare import left"; exit 1; }
F="$M/@fontsource-variable"
cp "$F/inter/files/inter-latin-wght-normal.woff2" "$V/fonts/inter-latin.woff2"
cp "$F/inter/files/inter-latin-ext-wght-normal.woff2" "$V/fonts/inter-latin-ext.woff2"
cp "$F/jetbrains-mono/files/jetbrains-mono-latin-wght-normal.woff2" "$V/fonts/jetbrains-mono-latin.woff2"
cp "$F/jetbrains-mono/files/jetbrains-mono-latin-ext-wght-normal.woff2" "$V/fonts/jetbrains-mono-latin-ext.woff2"
cp "$M/preact/LICENSE" "$V/licenses/preact-LICENSE.txt"
cp "$M/htm/LICENSE" "$V/licenses/htm-LICENSE.txt"
cp "$M/uqr/LICENSE" "$V/licenses/uqr-LICENSE.txt"
cp "$F/inter/LICENSE" "$V/licenses/Inter-OFL.txt"
cp "$F/jetbrains-mono/LICENSE" "$V/licenses/JetBrainsMono-OFL.txt"
cp "$M/lucide-static/LICENSE" "$V/licenses/lucide-LICENSE.txt"
cat > "$V/VERSIONS.txt" <<TXT
Vendored for the Quorate Control Center (offline, no build step). Source: the npm registry.
preact 11.2.0                       MIT        vendor/preact.js (dist/preact.mjs), vendor/hooks.js (hooks/dist/hooks.mjs, import path made relative)
htm 3.1.1                           Apache-2.0 vendor/htm.js (dist/htm.mjs)
uqr 0.1.3                           MIT        vendor/uqr.js (dist/index.mjs) - QR code encoder (based on Project Nayuki's, MIT)
@fontsource-variable/inter 5.3.0    OFL-1.1    vendor/fonts/inter-latin*.woff2 (Inter 4, variable wght)
@fontsource-variable/jetbrains-mono 5.3.0 OFL-1.1 vendor/fonts/jetbrains-mono-latin*.woff2 (variable wght)
lucide-static 1.80.0                ISC        ui/icons.js (a subset of icon-nodes.json, made by tests/ui/tools/make-icons.mjs)
TXT
echo "vendored into $V"; du -sh "$V"
