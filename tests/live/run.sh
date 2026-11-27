#!/bin/bash
# Quorate live test (opt-in; NOT part of the default pytest run): the built Quorate packages installed in a systemd
# container of each base, Quorate Setup run for real, then the real Cockpit and Control Center driven with
# Playwright + Chrome. No hardware and no VM needed.
#   tests/live/run.sh [fedora|el|all] [--keep] [--reuse] [--no-apply] [--no-browser] [--docker]
#     fedora  Quorate Server (consumer-server) on Fedora 45      el  Quorate DOD Server (dod-server) on AlmaLinux 10
#     --keep  leave the container running afterwards (Cockpit stays at https://127.0.0.1:<port>)
#     --reuse use the kept container as it is (no new image, no restart): to repeat the apply or the browser walk
#     --docker  also start Docker CE inside (its storage on a volume) and run a small container: on EL with
#             fapolicyd enforcing, this checks that Docker and its containers still run
# Needs: Docker, the build's Quorate packages ($QUORATE_OUT/repos/<base-tag>-x86_64/all-rpms or quorate-repo, made by
# ./build.sh or ./build.sh --dry-run), python3 with PyYAML and Playwright, /usr/bin/google-chrome.
# Environment: QUORATE_OUT (out/), QUORATE_LIVE_OUT (screenshots and reports; default
#   /opt/quorate-dev/shots/quorate2/live), QUORATE_CA (a proxy's CA for the image build), QUORATE_DOCKERHUB_MIRROR
#   (mirror.gcr.io: Docker Hub images from a mirror), QUORATE_LIVE_IMAGE_FEDORA / QUORATE_LIVE_IMAGE_EL (base images).
# Safety: the container is NOT --privileged: it gets CAP_SYS_ADMIN (cgroup2 mount for systemd), CAP_NET_ADMIN
# (firewalld in its own network namespace) and what fapolicyd needs (DAC_READ_SEARCH, SYS_NICE), sees no host disks (/dev is Docker's minimal one) and cannot change
# the host's kernel settings (/proc/sys is read-only except its own network namespace's net.*). Docker inside the
# container is therefore not available: the modules that need it are left out of the apply (run.sh says which).
# A throwaway account (quorate-test, random password, kept in memory only) is made inside the container.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
OUT=${QUORATE_OUT:-$ROOT/out}
SHOTS=${QUORATE_LIVE_OUT:-/opt/quorate-dev/shots/quorate2/live}
WHICH=all; KEEP=; APPLY=1; BROWSER=1; REUSE=; DOCKER=
for a in "$@"; do
  case "$a" in
    fedora|el|all) WHICH=$a ;;
    --keep) KEEP=1 ;;
    --reuse) REUSE=1; KEEP=1 ;;
    --docker) DOCKER=1 ;;
    --no-apply) APPLY= ;;
    --no-browser) BROWSER= ;;
    -h|--help) awk 'NR > 1 && !/^#/ {exit} NR > 1 {sub(/^# ?/, ""); print}' "$0"; exit 0 ;;
    *) echo "unknown argument: $a"; exit 2 ;;
  esac
done
step() { printf '\n==> %s\n' "$*"; }
WORKS=()
cleanup() { for w in "${WORKS[@]}"; do rm -rf "$w"; done; }
trap cleanup EXIT
die() { echo "live: $*" >&2; exit 1; }
command -v docker >/dev/null || die "needs Docker"

run_base() {
  local base=$1 edition port name
  case "$base" in
    fedora) edition=consumer-server; port=19090 ;;
    el)     edition=dod-server; port=19091 ;;
  esac
  name=quorate-live-$base
  local logs="$SHOTS/$base" work
  mkdir -p "$logs"
  work=$(mktemp -d /var/tmp/quorate-live.XXXXXX)
  WORKS+=("$work")

  step "$edition ($base): the edition's plan"
  python3 "$ROOT/build/editions.py" plan "$edition" --arch x86_64 --out "$work/plan" > "$logs/plan.txt"
  # shellcheck disable=SC1091
  . "$work/plan/env.sh"
  # every package the base's last build made (an image's own repository holds only its edition's: R1-012)
  local repo="$OUT/repos/$BASE_TAG-x86_64/all-rpms"
  [ -f "$repo/repodata/repomd.xml" ] || repo="$OUT/repos/$BASE_TAG-x86_64/quorate-repo"
  [ -f "$repo/repodata/repomd.xml" ] || die "no Quorate repository for $BASE_TAG at $repo (./build.sh --edition $edition [--dry-run])"
  local image=$CONTAINER
  [ "$base" = fedora ] && image=${QUORATE_LIVE_IMAGE_FEDORA:-$image}
  [ "$base" = el ] && image=${QUORATE_LIVE_IMAGE_EL:-$image}
  if [ -n "${QUORATE_DOCKERHUB_MIRROR:-}" ] && [[ "$image" == docker.io/* ]]; then
    image="${QUORATE_DOCKERHUB_MIRROR%/}/${image#docker.io/}"
  fi
  # The kickstart's package list, without what a container cannot use: groups (@core, @standard bring the boot
  # chain), kernel headers, firmware, firmware updates.
  local ctx="$work/ctx"
  mkdir -p "$ctx/ca" "$ctx/repos"
  grep -vE '^(@|kernel-devel$|amd-gpu-firmware$|linux-firmware$|fwupd$|dracut$)' "$work/plan/packages.txt" > "$ctx/packages.txt"
  cp "$work/plan/excludes.txt" "$ctx/excludes.txt"
  cp "$work/plan/repos/"*.repo "$ctx/repos/"
  [ -n "${QUORATE_CA:-}" ] && [ -f "$QUORATE_CA" ] && cp "$QUORATE_CA" "$ctx/ca/quorate-live-ca.crt"
  cp "$ROOT/tests/live/live-init" "$ctx/"
  echo "$(wc -l < "$ctx/packages.txt") packages from the plan, Quorate packages from $repo"

  if [ -n "$REUSE" ] && [ "$(docker inspect -f '{{.State.Running}}' "$name" 2>/dev/null)" = true ]; then
    echo "reusing the running container $name"
  else
  step "$edition ($base): image (base $image, packages installed as the installer would)"
  docker rm -f "$name" >/dev/null 2>&1 || :
  docker build --network host --progress=plain -t "$name" -f "$ROOT/tests/live/Containerfile" \
      --build-context repo="$repo" --build-arg BASE_IMAGE="$image" --build-arg RELEASEVER="$BASE_RELEASE" \
      "$ctx" > "$logs/image.log" 2>&1 || { tail -40 "$logs/image.log"; die "the image did not build"; }

  step "$edition ($base): start systemd"
  docker run -d --name "$name" --hostname quorate -e QUORATE_LIVE_NAME="$name" \
      --cap-add SYS_ADMIN --cap-add NET_ADMIN --cap-add NET_RAW --cap-add SYS_PTRACE --cap-add AUDIT_CONTROL \
      --cap-add AUDIT_WRITE --cap-add DAC_READ_SEARCH --cap-add SYS_NICE \
      --security-opt seccomp=unconfined --security-opt apparmor=unconfined \
      --tmpfs /run --tmpfs /run/lock --tmpfs /tmp ${DOCKER:+-v "$name-docker:/var/lib/docker" -v "$name-containerd:/var/lib/containerd"} \
      -p "127.0.0.1:$port:9090" "$name" > /dev/null
  local state=
  for _ in $(seq 1 90); do
    state=$(docker exec "$name" systemctl is-system-running 2>/dev/null || :)
    case "$state" in running|degraded) break ;; esac
    sleep 2
  done
  echo "systemd: $state"
  fi
  docker exec "$name" systemctl --failed --no-legend --plain > "$logs/failed-units.txt" 2>&1 || :
  [ -s "$logs/failed-units.txt" ] && { echo "failed units:"; sed 's/^/  /' "$logs/failed-units.txt"; }
  x() { docker exec -i "$name" "$@"; }

  step "$edition ($base): what the installer's %post does, a test account, Cockpit"
  x sh -c "install -d -m 0755 /etc/quorate; echo $edition > /etc/quorate/edition"
  x sh -c '. /etc/os-release; echo "os-release: $PRETTY_NAME (ID=$ID VARIANT_ID=$VARIANT_ID LOGO=$LOGO)"'
  local password
  password=${QUORATE_LIVE_PASSWORD:-$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 20)Aa1!}
  x useradd -m -G wheel -c "Quorate live test" quorate-test 2>/dev/null || :
  # explicit method and rounds: after the DOD compliance apply a plain chpasswd took minutes of CPU here
  # (docs/decisions/release-testing.md)
  printf 'quorate-test:%s\n' "$password" | x chpasswd -c SHA512 -s 100000
  x systemctl start cockpit.socket
  x systemctl is-active firstboot 2>/dev/null || :
  x sh -c 'systemctl is-active quorate-firstboot.service; journalctl -u quorate-firstboot --no-pager -o cat | tail -5' \
    > "$logs/firstboot.txt" 2>&1 || :
  x rpm -qa --qf '%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}\n' 'quorate*' 'plymouth-theme-quorate*' | sort > "$logs/quorate-packages.txt"
  sed 's/^/  /' "$logs/quorate-packages.txt"

  step "$edition ($base): quorate-setup status and schema"
  x /usr/libexec/quorate/quorate-setup status > "$logs/status.json" 2> "$logs/status.err" || echo "! status failed: $(tail -3 "$logs/status.err")"
  x /usr/libexec/quorate/quorate-setup schema > "$logs/schema.json" 2> "$logs/schema.err" || echo "! schema failed: $(tail -3 "$logs/schema.err")"
  python3 - "$logs/status.json" "$logs/schema.json" <<'PY'
import json, sys
st, sc = json.load(open(sys.argv[1])), json.load(open(sys.argv[2]))
print(f"status: edition={st.get('edition')} base={st.get('base')} version={st.get('version')} done={st.get('done')} "
      f"hardware={st.get('hardware', {}).get('profile')} broken={st.get('broken') or '-'}")
print("schema: " + ", ".join(m["id"] + ("" if m.get("enabled") else "(off)") for m in sc["modules"]))
PY

  if [ -n "$APPLY" ]; then
    step "$edition ($base): apply the modules that need no Docker (a real apply)"
    "$ROOT/tests/live/choices.py" "$base" > "$work/apply.json"
    local only
    only=$(python3 -c 'import json,sys; print(",".join(json.load(open(sys.argv[1]))["modules"]))' "$work/apply.json")
    echo "modules: $only"
    set +e
    x /usr/libexec/quorate/quorate-setup apply --only "$only" < "$work/apply.json" > "$logs/apply.txt" 2>&1
    set -e
    grep -E '^(»|!)' "$logs/apply.txt" | sed 's/^/  /' | head -60
    tail -1 "$logs/apply.txt"
    step "$edition ($base): identity in a dry run (its stacks need Docker)"
    "$ROOT/tests/live/choices.py" "$base" identity > "$work/identity.json"
    x sh -c "rm -rf /var/tmp/quorate-dry && mkdir -p /var/tmp/quorate-dry"
    x /usr/libexec/quorate/quorate-setup --dry-run --root /var/tmp/quorate-dry --edition "$edition" apply \
      --only identity < "$work/identity.json" > "$logs/apply-identity-dry.txt" 2>&1 || :
    grep -E '^(»|!)' "$logs/apply-identity-dry.txt" | sed 's/^/  /' | head -20
    tail -1 "$logs/apply-identity-dry.txt"
    x /usr/libexec/quorate/quorate-setup status > "$logs/status-after.json" 2>/dev/null || :
    x sh -c 'cat /var/log/quorate/setup.log 2>/dev/null | tail -200' > "$logs/setup.log" || :
    x sh -c 'nginx -t 2>&1; systemctl is-active nginx firewalld cockpit.socket' > "$logs/services.txt" 2>&1 || :
    sed 's/^/  /' "$logs/services.txt"
    # passwd goes through PAM (pwquality, faillock, the compliance module's settings): it must not hang after the
    # apply. A second throwaway account, a random password, a time limit; the account is removed again.
    step "$edition ($base): passwd (PAM) after the apply"
    local pw2 t0 rc
    pw2="$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 20)Bb2#"
    x useradd -m quorate-pamtest 2>/dev/null || :
    t0=$(date +%s)
    set +e
    printf '%s\n%s\n' "$pw2" "$pw2" | docker exec -i "$name" timeout 120 passwd quorate-pamtest > "$logs/passwd.txt" 2>&1
    rc=$?
    set -e
    echo "passwd: exit $rc after $(( $(date +%s) - t0 )) s (124 = still running after 120 s)" | tee -a "$logs/passwd.txt" | sed 's/^/  /'
    x userdel -r quorate-pamtest 2>/dev/null || :
  fi

  if [ "$base" = el ]; then
    step "$edition ($base): fapolicyd (the compliance module's mode) and Quorate's programs under it"
    for _ in $(seq 1 60); do [ "$(x systemctl is-active fapolicyd 2>/dev/null)" = active ] && break; sleep 2; done
    {
      set +e
      echo "fapolicyd: $(x systemctl is-active fapolicyd 2>&1); mode: $(x sh -c "grep -E '^permissive' /etc/fapolicyd/fapolicyd.conf" 2>&1)"
      x fapolicyd-cli --check-config 2>&1 | tail -3
      x fapolicyd-cli --check-trustdb 2>&1 | tail -2
      for c in "/usr/libexec/quorate/quorate-setup status" "/usr/libexec/quorate/quorate-heal --summary-only" \
               "/usr/bin/python3 -c 'print(1)'" "/usr/sbin/nginx -t" "/usr/bin/openssl version"; do
        if x sh -c "$c" > /dev/null 2>&1; then echo "runs: $c"; else echo "BLOCKED or failed: $c"; fi
      done
      x journalctl --no-pager -o cat -u fapolicyd --since -30min 2>/dev/null | grep -iE 'deny|rule=' | tail -15
      true                                  # no denials is no failure (the group's status ends the run otherwise)
    } 2>&1 | tee "$logs/fapolicyd.txt" | sed 's/^/  /'
  fi
  if [ -n "$DOCKER" ]; then
    step "$edition ($base): Docker CE inside, a container run"
    {
      set +e
      x systemctl start docker 2>&1 | tail -2
      echo "docker: $(x systemctl is-active docker 2>&1)"
      img=mirror.gcr.io/library/alpine:3.19
      docker image inspect "$img" > /dev/null 2>&1 || docker pull -q "$img" > /dev/null
      docker save "$img" | x docker load 2>&1 | tail -1
      x docker run --rm "$img" echo "a container ran" 2>&1 | tail -3
      x docker network create quorate 2>&1 | tail -1
      x journalctl --no-pager -o cat -u fapolicyd --since -10min 2>/dev/null | grep -iE 'deny|rule=' | tail -10
      true
    } 2>&1 | tee "$logs/docker.txt" | sed 's/^/  /'
  fi
  if [ -n "$BROWSER" ]; then
    step "$edition ($base): the real Cockpit and Control Center in Chrome"
    set +e
    QUORATE_LIVE_PASSWORD="$password" python3 "$ROOT/tests/live/drive.py" --url "https://127.0.0.1:$port" \
      --user quorate-test --edition "$edition" --schema "$logs/schema.json" --out "$logs" | tee "$logs/drive.txt"
    local rc=${PIPESTATUS[0]}
    set -e
    x journalctl --no-pager -o short-iso -u cockpit -u cockpit.socket --since -30min > "$logs/cockpit-journal.txt" 2>&1 || :
    [ "$rc" = 0 ] || echo "! the Control Center walk reported problems ($logs/report.json)"
  fi
  if [ -z "$KEEP" ]; then
    docker rm -f "$name" > /dev/null
    docker volume rm "$name-docker" "$name-containerd" > /dev/null 2>&1 || :
    find "/sys/fs/cgroup/unified/$name" -depth -type d -exec rmdir {} \; 2>/dev/null || :
  else
    echo "kept: $name, Cockpit at https://127.0.0.1:$port (account quorate-test; password not stored)"
  fi
}

case "$WHICH" in
  all) run_base fedora; run_base el ;;
  *) run_base "$WHICH" ;;
esac
