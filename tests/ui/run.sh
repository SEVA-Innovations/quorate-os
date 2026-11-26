#!/bin/bash
# Run the Control Center's jsdom tests (Node 22). node_modules live outside the repository:
#   QUORATE_UI_NODE=/opt/quorate-dev/ui-node tests/ui/run.sh
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
export QUORATE_UI_NODE=${QUORATE_UI_NODE:-/opt/quorate-dev/ui-node}
if [ ! -d "$QUORATE_UI_NODE/node_modules/jsdom" ]; then
  mkdir -p "$QUORATE_UI_NODE"
  (cd "$QUORATE_UI_NODE" && { [ -f package.json ] || npm init -y >/dev/null; } && npm install --no-audit --no-fund jsdom@31.0.1 >/dev/null)
fi
exec node --test --test-reporter=spec "$HERE"/*.test.mjs
