#!/bin/bash
# Runs INSIDE an ubuntu:24.04 container (build/layer/test-in-containers.sh starts it): installs the quorate-layer
# .deb and exercises it against a fake DGX OS and a fake CIPHER kit that really serves /api/health on port 80.
#   container-test.sh full      amd64: install, the gateway, a failed adoption (rolled back), adoption, uninstall
#   container-test.sh resolve   arm64 (emulated): the .deb, a dry run, the arm64 package set resolved by apt
# No systemd in the container: a small systemctl shim starts/stops nginx; everything else is a no-op.
set -euo pipefail
MODE=${1:-full}
PASS=0
pass() { PASS=$((PASS + 1)); echo "PASS: $*"; }
fail() { echo "FAIL: $*"; echo "--- last output:"; tail -40 /tmp/last.log 2>/dev/null || true; exit 1; }
step() { echo; echo "== $*"; }
KIT=/home/sevadev/cipher
kit_hash() { (cd "$KIT" && find . -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -c1-16); }
status_of() { python3 -c "import json,sys; d=json.load(open('/etc/quorate/layer.json')); print(eval(sys.argv[1]))" "$1"; }
code() { curl -s -o /dev/null -w '%{http_code}' --noproxy '*' "$@" || true; }

step "apt over HTTPS through the build host's proxy"
echo 'Acquire::Retries "3";' > /etc/apt/apt.conf.d/99quorate-test
if [ -f /quorate-ca.crt ]; then
  echo 'Acquire::https::CAInfo "/quorate-ca.crt";' >> /etc/apt/apt.conf.d/99quorate-test
  export CURL_CA_BUNDLE=/quorate-ca.crt SSL_CERT_FILE=/quorate-ca.crt
fi
[ -n "${HTTPS_PROXY:-}" ] && echo "Acquire::https::Proxy \"$HTTPS_PROXY\";" >> /etc/apt/apt.conf.d/99quorate-test
sed -i 's|http://|https://|g' /etc/apt/sources.list.d/ubuntu.sources
for try in 1 2 3; do apt-get update -q > /tmp/last.log 2>&1 && ! grep -q '^E:' /tmp/last.log && break; sleep 5; done
grep -q '^E:' /tmp/last.log && fail "apt-get update"
echo "$(dpkg --print-architecture), $(. /etc/os-release; echo "$PRETTY_NAME")"

step "the package (only files; it pulls python3)"
cp /pkg/quorate-layer.deb /tmp/quorate-layer.deb
DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends /tmp/quorate-layer.deb curl iproute2 \
  > /tmp/last.log 2>&1 || fail "apt-get install ./quorate-layer.deb"
grep -q "quorate-layer install --edition consumer-server --dry-run" /tmp/last.log && pass "postinst says what to do next" || fail "postinst says what to do next"
[ -x /usr/sbin/quorate-layer ] && [ -f /usr/lib/quorate/python/quorate/engine.py ] && [ ! -e /etc/quorate/edition ] \
  && pass "files in place, nothing set up yet" || fail "package files"
! dpkg -s nginx >/dev/null 2>&1 && ! dpkg -s cockpit-ws >/dev/null 2>&1 && pass "the package itself installs no nginx/Cockpit" || fail "the package itself installs no nginx/Cockpit"
quorate-layer --version

step "a fake DGX OS (GB10 driver, Docker with the NVIDIA runtime) and a fake CIPHER kit on port 80"
cat > /etc/dgx-release <<'EOF'
DGX_NAME="DGX Spark"
DGX_PRETTY_NAME="NVIDIA DGX Spark"
DGX_SWBUILD_VERSION="7.4.0"
EOF
cat > /usr/local/bin/nvidia-smi <<'EOF'
#!/bin/sh
echo "GPU 0: NVIDIA GB10 (UUID: GPU-00000000-0000-0000-0000-000000000000)"
EOF
cat > /usr/local/bin/docker <<'EOF'
#!/bin/bash
# fake Docker: what the layer reads (it never changes Docker)
echo "$*" >> /tmp/docker-calls.log
case "$1 ${2:-}" in
  "version --format") echo 29.1.2 ;;
  "compose version") echo 2.40.3 ;;
  "info --format") echo '{"io.containerd.runc.v2":{},"nvidia":{"path":"nvidia-container-runtime"}}' ;;
  "ps -a")
    port=$(sed -n 's/^CIPHER_HTTP_PORT=//p' /home/sevadev/cipher/.env 2>/dev/null | tail -1); port=${port:-80}
    case "$port" in *:*) pub=$port ;; *) pub=0.0.0.0:$port ;; esac
    lab="com.docker.compose.project=cipher,com.docker.compose.project.working_dir=/home/sevadev/cipher"
    echo "{\"Names\":\"cipher-cipher-proxy-1\",\"State\":\"running\",\"Status\":\"Up 2 hours\",\"Ports\":\"$pub->80/tcp\",\"Labels\":\"$lab,com.docker.compose.service=cipher-proxy,com.docker.compose.oneoff=False\"}" ;;
  *) exit 0 ;;
esac
EOF
cat > /usr/local/bin/systemctl <<'EOF'
#!/bin/bash
# test shim (no systemd in this container): nginx is really started and stopped, the rest is a no-op
verb=${1:-}; shift || true
all=" $* "
units=(); for a in "$@"; do case $a in -*) ;; *) units+=("${a%.service}") ;; esac; done
up() { [ -s /run/nginx.pid ] && kill -0 "$(cat /run/nginx.pid)" 2>/dev/null; }
stop_nginx() { if up; then nginx -s stop; for _ in $(seq 1 30); do up || break; sleep 0.2; done; fi; }
case "$verb" in
  is-active) case "${units[0]:-}" in nginx) up && { echo active; exit 0; } ;; docker) echo active; exit 0 ;; esac
             echo inactive; exit 3 ;;
  is-enabled) echo enabled ;;
  enable|start|restart|reload|stop|disable)
    for u in "${units[@]}"; do
      [ "$u" = nginx ] || continue
      case "$verb" in
        enable) [[ $all == *" --now "* ]] && { up || nginx; } ;;
        start) up || nginx ;;
        restart) stop_nginx; nginx ;;
        reload) up && nginx -s reload ;;
        stop) stop_nginx ;;
        disable) [[ $all == *" --now "* ]] && stop_nginx ;;
      esac
    done ;;
esac
exit 0
EOF
chmod 0755 /usr/local/bin/nvidia-smi /usr/local/bin/docker /usr/local/bin/systemctl
cat > /opt/fake-cipher-server.py <<'EOF'
import http.server, sys
class H(http.server.BaseHTTPRequestHandler):
    server_version = "FakeCIPHER"
    def do_GET(self):
        body = b'{"status":"ok","app":"fake-cipher"}' if self.path.startswith("/api/health") else b"CIPHER"
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer((sys.argv[1], int(sys.argv[2])), H).serve_forever()
EOF
useradd -m -s /bin/bash sevadev
mkdir -p "$KIT/scripts" "$KIT/backups"
cat > "$KIT/docker-compose.yml" <<'EOF'
services:
  cipher-proxy:
    image: caddy:2
    ports:
      - "${CIPHER_HTTP_PORT:-80}:80"
EOF
printf '# CIPHER settings (fake kit)\nPOSTGRES_PASSWORD=not-a-real-one\nCIPHER_GPU=nvidia\n' > "$KIT/.env"
chmod 600 "$KIT/.env"
echo 0.20.1 > "$KIT/VERSION"
cat > "$KIT/scripts/linux-amd64.sh" <<'EOF'
#!/usr/bin/env bash
# fake CIPHER kit: "start" serves /api/health where CIPHER_HTTP_PORT says (port, or address:port)
cd "$(dirname "$0")/.."
value=$(sed -n 's/^CIPHER_HTTP_PORT=//p' .env | tail -1); value=${value:-80}
addr=0.0.0.0; port=$value
case "$value" in *:*) addr=${value%:*}; port=${value##*:} ;; esac
if [ -e /tmp/cipher-broken ] && [ "$port" != 80 ]; then echo "ERROR: CIPHER did not come up (made to fail)"; exit 1; fi
pkill -f fake-cipher-server.py || true
for _ in $(seq 1 25); do pgrep -f fake-cipher-server.py >/dev/null || break; sleep 0.2; done
nohup python3 /opt/fake-cipher-server.py "$addr" "$port" > /tmp/fake-cipher.log 2>&1 < /dev/null &
for _ in $(seq 1 50); do
  if curl -fsS --noproxy '*' -o /dev/null "http://127.0.0.1:$port/api/health"; then echo "CIPHER is up"; exit 0; fi
  sleep 0.2
done
exit 1
EOF
chmod 0755 "$KIT/scripts/linux-amd64.sh"
chown -R sevadev:sevadev "$KIT"
runuser -u sevadev -- bash -c "cd $KIT && ./scripts/linux-amd64.sh start" > /tmp/last.log 2>&1 || fail "fake CIPHER start"
[ "$(code http://127.0.0.1/api/health)" = 200 ] && pass "fake CIPHER answers on port 80" || fail "fake CIPHER answers on port 80"
ENV_BEFORE=$(sha256sum "$KIT/.env" | cut -c1-16)
KIT_BEFORE=$(kit_hash)

step "dry run"
quorate-layer install --edition consumer-server --dry-run > /tmp/last.log 2>&1 || fail "dry run"
grep -E "^» |^! |port 80|would run apt-get install" /tmp/last.log | head -12
[ ! -e /etc/quorate/layer.json ] && ! dpkg -s nginx >/dev/null 2>&1 && pass "dry run changed nothing" || fail "dry run changed nothing"
grep -q "port 80 belongs to CIPHER" /tmp/last.log && pass "dry run: port 80 stays CIPHER's" || fail "dry run: port 80 stays CIPHER's"

if [ "$MODE" = resolve ]; then
  step "the arm64 package set, resolved by apt (with Tailscale's repository)"
  curl -fsSL https://pkgs.tailscale.com/stable/ubuntu/noble.noarmor.gpg -o /usr/share/keyrings/tailscale-archive-keyring.gpg
  echo "deb [signed-by=/usr/share/keyrings/tailscale-archive-keyring.gpg] https://pkgs.tailscale.com/stable/ubuntu noble main" \
    > /etc/apt/sources.list.d/tailscale.list
  apt-get update -q > /tmp/last.log 2>&1 || fail "apt-get update (tailscale)"
  apt-get -s install --no-install-recommends --no-remove cockpit-ws cockpit-system cockpit-bridge nginx openssl \
    smartmontools lm-sensors tailscale > /tmp/sim.log 2>&1 || { cp /tmp/sim.log /tmp/last.log; fail "resolve"; }
  echo "$(grep -c '^Inst' /tmp/sim.log) packages; $(grep -E '^Inst (cockpit-ws|nginx|tailscale) ' /tmp/sim.log | \
    sed -E 's/^Inst ([^ ]+) \(([^ ]+).*/\1 \2/' | tr '\n' ' ')"
  ! grep -E '^(Remv|Inst (linux-|nvidia|libnvidia|cuda|docker))' /tmp/sim.log && pass "arm64 set resolves; nothing removed, no kernel/NVIDIA/Docker package" || fail "arm64 set resolves; nothing removed, no kernel/NVIDIA/Docker package"
  rm -f /etc/apt/sources.list.d/tailscale.list
  /usr/libexec/quorate/quorate-setup status > /tmp/status.json 2>/dev/null || true
  python3 - <<'EOF' && pass "engine on arm64: base ubuntu-layer, arch aarch64" || fail "engine on arm64: base ubuntu-layer, arch aarch64"
import json; d = json.load(open("/tmp/status.json")); assert d["base"] == "ubuntu-layer" and d["arch"] == "aarch64", d["base"]
EOF
  echo; echo "ALL PASSED ($PASS checks, $MODE)"; exit 0
fi

step "install (CIPHER keeps port 80)"
rm -f /usr/sbin/policy-rc.d     # Docker's Ubuntu image ships one; DGX OS does not: test the layer's own guard
quorate-layer install --edition consumer-server --yes > /tmp/last.log 2>&1 || fail "install"
grep -E "^» |^! " /tmp/last.log
[ "$(status_of 'd["state"]')" = installed ] && [ "$(status_of 'd["gateway"]["http_port"]')" = None ] \
  && pass "installed; the gateway leaves port 80 alone" || fail "installed; the gateway leaves port 80 alone"
for p in cockpit-ws cockpit-bridge nginx tailscale; do dpkg -s "$p" >/dev/null 2>&1 || fail "$p not installed"; done
pass "cockpit, nginx, tailscale installed"
[ ! -e /usr/sbin/policy-rc.d ] && pass "policy-rc.d gone again" || fail "policy-rc.d gone again"
[ ! -e /etc/nginx/sites-enabled/default ] && [ -e /etc/nginx/sites-available/default ] && pass "nginx default site off" || fail "nginx default site off"
grep -q 'Quorate <b>Server</b>' /etc/cockpit/branding/branding.css && pass "Cockpit login look in /etc/cockpit/branding" || fail "Cockpit login look in /etc/cockpit/branding"
[ "$(kit_hash)" = "$KIT_BEFORE" ] && pass "CIPHER's folder unchanged (byte for byte)" || fail "CIPHER's folder unchanged (byte for byte)"
curl -sI --noproxy '*' http://127.0.0.1/api/health | grep -q FakeCIPHER && pass "port 80 still answered by CIPHER" || fail "port 80 still answered by CIPHER"
! grep -qvE '^(version|compose version|info|ps -a)' /tmp/docker-calls.log && pass "Docker only read, never changed" || fail "Docker only read, never changed"

step "the engine on the layer, and its gateway on 443 only"
/usr/libexec/quorate/quorate-setup status > /tmp/status.json
python3 - <<'EOF' && pass "quorate-setup status: base ubuntu-layer, edition consumer-server" || fail "quorate-setup status: base ubuntu-layer, edition consumer-server"
import json; d = json.load(open("/tmp/status.json")); assert d["base"] == "ubuntu-layer" and d["edition"] == "consumer-server"
EOF
echo '{"modules": {"gateway": {"enabled": true}}}' | /usr/libexec/quorate/quorate-setup apply --only gateway \
  > /tmp/last.log 2>&1 || fail "gateway apply"
tail -1 /tmp/last.log | grep -q DONE && pass "gateway apply DONE (real openssl, nginx -t)" || fail "gateway apply DONE (real openssl, nginx -t)"
grep -q 'listen 80' /etc/nginx/conf.d/quorate.conf && fail "gateway took port 80"
ss -Hltnp | grep -q ':443 .*nginx' && pass "nginx on 443" || fail "nginx on 443"
curl -sk --noproxy '*' https://127.0.0.1/quorate-ca.crt | grep -q "BEGIN CERTIFICATE" && pass "CA certificate on https://<machine>/quorate-ca.crt" || fail "CA certificate on https://<machine>/quorate-ca.crt"
curl -sI --noproxy '*' http://127.0.0.1/api/health | grep -q FakeCIPHER && pass "port 80 still CIPHER's" || fail "port 80 still CIPHER's"

step "--adopt-cipher that fails: rolled back by itself"
touch /tmp/cipher-broken
if quorate-layer install --edition consumer-server --yes --adopt-cipher > /tmp/last.log 2>&1; then fail "a broken adoption succeeded"; fi
grep -E "^» |^! " /tmp/last.log | tail -6
rm -f /tmp/cipher-broken
[ "$(sha256sum "$KIT/.env" | cut -c1-16)" = "$ENV_BEFORE" ] && pass "rollback: CIPHER's .env byte for byte as before" || fail "rollback: CIPHER's .env byte for byte as before"
curl -sI --noproxy '*' http://127.0.0.1/api/health | grep -q FakeCIPHER && pass "rollback: CIPHER answers on port 80 again" || fail "rollback: CIPHER answers on port 80 again"
[ "$(status_of 'd["cipher"]["history"][-1]["result"]')" = "rolled back" ] && pass "rollback recorded" || fail "rollback recorded"

step "--adopt-cipher: CIPHER behind the gateway"
quorate-layer install --edition consumer-server --yes --adopt-cipher > /tmp/last.log 2>&1 || fail "adopt"
grep -E "^» |^! " /tmp/last.log | tail -8
grep -qx 'CIPHER_HTTP_PORT=127.0.0.1:8190' "$KIT/.env" && pass "CIPHER_HTTP_PORT=127.0.0.1:8190" || fail "CIPHER_HTTP_PORT=127.0.0.1:8190"
ss -Hltn | grep -q '127.0.0.1:8190' && pass "CIPHER listens on loopback 8190 only" || fail "CIPHER listens on loopback 8190 only"
curl -sI --noproxy '*' http://127.0.0.1/api/health | grep -qi 'server: nginx' && \
  [ "$(code http://127.0.0.1/api/health)" = 200 ] && pass "the machine's own address reaches CIPHER through nginx" || fail "the machine's own address reaches CIPHER through nginx"
[ "$(code -k --resolve cipher.quorate.home.arpa:443:127.0.0.1 https://cipher.quorate.home.arpa/api/health)" = 200 ] \
  && pass "https://cipher.quorate.home.arpa answers" || fail "https://cipher.quorate.home.arpa answers"
[ "$(code -k --resolve jellyfin.quorate.home.arpa:80:127.0.0.1 http://jellyfin.quorate.home.arpa/)" = 301 ] \
  && pass "app names on port 80 go to HTTPS" || fail "app names on port 80 go to HTTPS"
ls "$KIT"/backups/quorate-adopt-*.env >/dev/null && pass "a copy of .env in CIPHER's backups folder" || fail "a copy of .env in CIPHER's backups folder"
quorate-layer status > /tmp/last.log 2>&1 && grep -q "behind the gateway" /tmp/last.log && pass "status says so" || fail "status says so"

step "uninstall: CIPHER back on its own port"
quorate-layer uninstall --yes --remove-packages > /tmp/last.log 2>&1 || fail "uninstall"
grep -E "^» |^! " /tmp/last.log | tail -6
! grep -q CIPHER_HTTP_PORT "$KIT/.env" && pass "CIPHER's port setting gone again (it had none)" || fail "CIPHER's port setting gone again (it had none)"
[ "$(sha256sum "$KIT/.env" | cut -c1-16)" = "$ENV_BEFORE" ] && pass ".env exactly as before adoption" || fail ".env exactly as before adoption"
curl -sI --noproxy '*' http://127.0.0.1/api/health | grep -q FakeCIPHER && pass "CIPHER answers on port 80" || fail "CIPHER answers on port 80"
[ ! -e /etc/quorate/edition ] && [ ! -e /etc/cockpit/branding ] && [ -L /etc/nginx/sites-enabled/default ] \
  && pass "Quorate's changes taken back" || fail "Quorate's changes taken back"
! dpkg -s nginx 2>/dev/null | grep -q "install ok installed" && pass "--remove-packages removed nginx" || fail "--remove-packages removed nginx"
DEBIAN_FRONTEND=noninteractive apt-get remove -y -q quorate-layer > /tmp/last.log 2>&1 || fail "apt remove"
[ ! -e /usr/sbin/quorate-layer ] && [ ! -d /usr/lib/quorate/python/quorate ] && pass "apt remove quorate-layer: files gone" || fail "apt remove quorate-layer: files gone"
echo; echo "ALL PASSED ($PASS checks, $MODE)"
