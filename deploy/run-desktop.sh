#!/usr/bin/env bash
# Run in WSL/Linux. Own only the SSH tunnel and server started by this script.
# Existing SSH sessions, Go2 services, and Tailscale configuration are untouched.
set -euo pipefail
if [[ $# -ne 2 ]]; then
  echo "Usage: bash deploy/run-desktop.sh user@go2-tailscale-ip /path/to/private-key" >&2
  exit 2
fi
host=$1
key=$2
[[ $host != -* && -f $key ]] || { echo 'Invalid host or missing key' >&2; exit 2; }
port=${GO2_DESKTOP_PORT:-8091}
tunnel_port=${GO2_TUNNEL_PORT:-19090}
cd "$(dirname "$0")/.."
python3 -c 'from PIL import Image' || { echo 'Install requirements-desktop.txt first' >&2; exit 1; }
python3 - "$port" "$tunnel_port" <<'PY'
import socket
import sys
ports = [int(value) for value in sys.argv[1:]]
if len(set(ports)) != 2 or any(not 1 <= port <= 65535 for port in ports):
    raise SystemExit('Choose two different ports between 1 and 65535')
for port in ports:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', port))
PY
ssh_pid=
app_pid=
cleanup() {
  trap - EXIT INT TERM
  for pid in "$app_pid" "$ssh_pid"; do
    if [[ -n $pid ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
  done
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
ssh -N -i "$key" -o IdentitiesOnly=yes -o BatchMode=yes \
  -o StrictHostKeyChecking=yes -o ConnectTimeout=8 -o ExitOnForwardFailure=yes \
  -o ServerAliveInterval=10 -o ServerAliveCountMax=3 \
  -L "127.0.0.1:${tunnel_port}:127.0.0.1:8090" "$host" &
ssh_pid=$!
python3 -m go2_remote --desktop-upstream "http://127.0.0.1:${tunnel_port}" --port "$port" &
app_pid=$!
# Stop the paired process on failure. Restart the script after reconnecting.
set +e
wait -n "$ssh_pid" "$app_pid"
status=$?
exit "$status"
