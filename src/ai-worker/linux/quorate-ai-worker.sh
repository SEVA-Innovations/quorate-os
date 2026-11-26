#!/bin/bash
# Quorate AI worker setup for Linux (Fedora, EL 9/10, Ubuntu and DGX OS).
#
#   sudo bash quorate-ai-worker.sh [--offline DIR] [--runtime vllm|lemonade|llama.cpp-vulkan|...] [--model NAME]
#   sudo bash quorate-ai-worker.sh scan | plan | status | leave
#
# It scans this machine, installs its GPU/NPU drivers and an AI runtime (from the internet, or from the Quorate
# driver pack next to this file), and joins the Quorate below with the join code from its Control Center
# (AI hardware > Add an AI device). The code is asked for once and never put on a command line. A file
# join-code.txt next to this one (the USB variant) is used instead of asking.
#
# The block below names the Quorate and the certificate it is known by (no secrets). The Python agent follows the
# last line of this script.
set -euo pipefail

# BEGIN quorate-join
QUORATE_SERVER=''
QUORATE_JOIN_HOST=''
QUORATE_DOMAIN=''
QUORATE_CA_SHA256=''
QUORATE_DOD='0'
QUORATE_ALLOW_ONLINE='1'
QUORATE_FIPS_REQUIRED='0'
QUORATE_WORKER_PORT='8443'
QUORATE_HEARTBEAT='30'
QUORATE_CA_PEM=''
# END quorate-join
export QUORATE_SERVER QUORATE_JOIN_HOST QUORATE_DOMAIN QUORATE_CA_SHA256 QUORATE_DOD QUORATE_ALLOW_ONLINE \
       QUORATE_FIPS_REQUIRED QUORATE_WORKER_PORT QUORATE_HEARTBEAT QUORATE_CA_PEM

if [ "$(id -u)" != 0 ]; then
  exec sudo bash "$0" "$@"
fi
if [ -z "$QUORATE_SERVER" ] || [ -z "$QUORATE_CA_PEM" ]; then
  echo "! This copy of the setup does not name a Quorate: download it from the Control Center (AI hardware)." >&2
  exit 2
fi
if ! command -v python3 >/dev/null; then
  echo "» Installing Python 3 (the setup needs it)"
  if command -v dnf >/dev/null; then dnf -y install python3; else apt-get update && apt-get install -y python3; fi
fi
for tool in openssl curl; do
  if ! command -v "$tool" >/dev/null; then
    if command -v dnf >/dev/null; then dnf -y install "$tool"; else apt-get install -y "$tool"; fi
  fi
done

here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d /tmp/quorate-ai-worker.XXXXXX)
trap 'rm -rf "$work"' EXIT
chmod 700 "$work"
sed -n '/^#__QUORATE_AGENT__$/,/^QUORATE_AGENT_END$/p' "$0" | sed '1d;$d' > "$work/quorate_ai_worker.py"
export QUORATE_SETUP_DIR="$here"

cmd=setup
case "${1:-}" in scan|plan|status|leave|heartbeat|install|join) cmd=$1; shift ;; esac
args=()
if [ "$cmd" = setup ] || [ "$cmd" = join ]; then
  if [ -f "$here/join-code.txt" ]; then
    cp "$here/join-code.txt" "$work/code"
  else
    read -rsp "Join code (Control Center: AI hardware > Add an AI device): " code
    echo
    printf '%s\n' "$code" > "$work/code"
    unset code
  fi
  chmod 600 "$work/code"
  args+=(--code-file "$work/code")
fi
python3 -I "$work/quorate_ai_worker.py" "$cmd" "${args[@]}" "$@"
exit $?
# The Python agent follows; bash never runs it (it is a here-document after exit), the sed above extracts it.
: <<'QUORATE_AGENT_END'
#__QUORATE_AGENT__
