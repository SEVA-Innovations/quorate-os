#!/bin/bash
# Test the quorate-layer .deb in Ubuntu 24.04 containers (S6). Never on a real machine.
#   build/layer/test-in-containers.sh [amd64] [arm64]     (default: both)
#     amd64: install the .deb and the layer for real against a fake DGX OS and a fake CIPHER that serves port 80;
#            the gateway (real openssl and nginx), a failed adoption that rolls back, an adoption, uninstall.
#     arm64: under emulation (binfmt, qemu-user): the .deb, a dry run, the arm64 package set resolved by apt, the
#            engine's platform detection (aarch64).
# Each container has its own network namespace (ports 80/443 are its own); a small relay lets it reach a proxy that
# listens on the host's loopback (HTTPS_PROXY=http://127.0.0.1:...). QUORATE_CA=<file>: the proxy's CA.
# Image: ubuntu:24.04 (~30 MB) from QUORATE_DOCKERHUB_MIRROR (default mirror.gcr.io). Containers are removed after.
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
OUT=${QUORATE_OUT:-$ROOT/out}
IMAGE=${QUORATE_DOCKERHUB_MIRROR:-mirror.gcr.io}/library/ubuntu:24.04
ARCHES=("$@"); [ ${#ARCHES[@]} -gt 0 ] || ARCHES=(amd64 arm64)
CA=${QUORATE_CA:-}
[ -z "$CA" ] && [ -f /root/.ccr/ca-bundle.crt ] && CA=/root/.ccr/ca-bundle.crt

bash "$ROOT/build/layer/build.sh"
DEB=$(ls -t "$OUT"/quorate-layer_*_all.deb | head -1)
mkdir -p "$OUT/logs"

PROXY=${HTTPS_PROXY:-${https_proxy:-}}
RELAY_PID=
cleanup() { [ -n "$RELAY_PID" ] && kill "$RELAY_PID" 2>/dev/null || true; }
trap cleanup EXIT
if [[ "$PROXY" =~ ^http://(127\.0\.0\.1|localhost):([0-9]+)/?$ ]]; then
  BRIDGE=$(ip -4 -o addr show docker0 | awk '{print $4}' | cut -d/ -f1)
  RELAY_PORT=$((BASH_REMATCH[2] + 1))
  python3 "$ROOT/build/layer/proxy-forward.py" "$BRIDGE" "$RELAY_PORT" 127.0.0.1 "${BASH_REMATCH[2]}" &
  RELAY_PID=$!
  PROXY="http://$BRIDGE:$RELAY_PORT"
  sleep 0.5
fi

rc=0
for arch in "${ARCHES[@]}"; do
  mode=full; [ "$arch" = arm64 ] && mode=resolve
  if [ "$arch" = arm64 ] && [ ! -e /proc/sys/fs/binfmt_misc/qemu-aarch64 ]; then
    echo "arm64 needs emulation first:"
    echo "  mount -t binfmt_misc binfmt_misc /proc/sys/fs/binfmt_misc; docker run --privileged --rm tonistiigi/binfmt --install arm64"
    rc=1; continue
  fi
  args=(run --rm --platform "linux/$arch" --sysctl net.ipv4.ip_unprivileged_port_start=0
        -v "$DEB:/pkg/quorate-layer.deb:ro" -v "$ROOT/build/layer/container-test.sh:/container-test.sh:ro")
  [ -n "$PROXY" ] && args+=(-e "HTTPS_PROXY=$PROXY" -e "https_proxy=$PROXY")
  [ -n "$CA" ] && args+=(-v "$CA:/quorate-ca.crt:ro")
  log="$OUT/logs/layer-container-$arch.log"
  echo "== $arch ($mode): $log"
  if docker "${args[@]}" "$IMAGE" bash /container-test.sh "$mode" > "$log" 2>&1; then
    grep -E "^(PASS|ALL PASSED)" "$log" | tail -n 1
  else
    rc=1; tail -n 30 "$log"
  fi
done
exit $rc
