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
control_port=${GO2_CONTROL_TUNNEL_PORT:-19091}
cd "$(dirname "$0")/.."
python3 -c 'from PIL import Image' || { echo 'Install requirements-desktop.txt first' >&2; exit 1; }
python3 - "$port" "$tunnel_port" "$control_port" <<'PY'
import socket
import sys
ports = [int(value) for value in sys.argv[1:]]
if len(set(ports)) != 3 or any(not 1 <= port <= 65535 for port in ports):
    raise SystemExit('Choose three different ports between 1 and 65535')
for port in ports:
    with socket.socket() as sock:
        # Match HTTPServer/sshd reuse behavior after a clean restart. An active
        # listener still prevents this bind, but TIME_WAIT must not block it.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(('127.0.0.1', port))
PY
ssh_pid=
control_pid=
app_pid=
tunnel_loop() {
  local forward_port=$1
  child=
  trap 'if [[ -n $child ]]; then kill "$child" 2>/dev/null || true; wait "$child" 2>/dev/null || true; fi; exit 0' TERM INT
  while true; do
    ssh -N -i "$key" -o IdentitiesOnly=yes -o BatchMode=yes \
      -o StrictHostKeyChecking=yes -o ConnectTimeout=8 -o ExitOnForwardFailure=yes \
      -o ServerAliveInterval=2 -o ServerAliveCountMax=2 \
      -o ControlMaster=no -o ControlPath=none \
      -L "127.0.0.1:${forward_port}:127.0.0.1:8090" "$host" &
    child=$!
    wait "$child" || true
    child=
    sleep 2 & child=$!
    wait "$child" || true
    child=
  done
}
app_loop() {
  child=
  trap 'if [[ -n $child ]]; then kill "$child" 2>/dev/null || true; wait "$child" 2>/dev/null || true; fi; exit 0' TERM INT
  while true; do
    python3 -m go2_remote --desktop-upstream "http://127.0.0.1:${tunnel_port}" \
      --control-upstream "http://127.0.0.1:${control_port}" --port "$port" --control dry-run &
    child=$!
    wait "$child" || true
    child=
    sleep 2 & child=$!
    wait "$child" || true
    child=
  done
}
cleanup() {
  trap - EXIT INT TERM
  for pid in "$app_pid" "$ssh_pid" "$control_pid"; do
    if [[ -n $pid ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
  done
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
tunnel_loop "$tunnel_port" &
ssh_pid=$!
tunnel_loop "$control_port" &
control_pid=$!
app_loop &
app_pid=$!
# Keep the website available during Go2 reboots; only the tunnel retries.
set +e
wait -n "$ssh_pid" "$control_pid" "$app_pid"
status=$?
exit "$status"
