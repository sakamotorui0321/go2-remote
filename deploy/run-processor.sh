#!/usr/bin/env bash
# Isolated preview; keep the existing 8091 viewer running during preparation.
set -euo pipefail
[[ $# -eq 3 && $1 != -* && -f $2 && -f $3 ]] || {
  echo 'Usage: run-processor.sh user@go2 /path/to/ssh-key /path/to/flower.pt' >&2
  exit 2
}
host=$1
key=$(realpath "$2")
weights=$(realpath "$3")
python_bin=${GO2_PROCESSOR_PYTHON:-python3}
port=${GO2_PROCESSOR_PORT:-8094}
raw_port=${GO2_RGBD_TUNNEL_PORT:-19093}
upstream=${GO2_VIEWER_UPSTREAM:-http://127.0.0.1:19090}
cd "$(dirname "$0")/.."
export PYTHONNOUSERSITE=1
export YOLO_AUTOINSTALL=False
"$python_bin" - "$port" "$raw_port" <<'PY'
import socket, sys
import numpy, cv2, torch, ultralytics
ports = [int(p) for p in sys.argv[1:]]
if len(set(ports)) != 2 or any(not 1 <= p <= 65535 for p in ports):
    raise SystemExit('Choose two distinct valid ports')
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
ssh -N -i "$key" -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes \
  -o ConnectTimeout=8 -o ExitOnForwardFailure=yes -o ServerAliveInterval=10 -o ServerAliveCountMax=3 \
  -L "127.0.0.1:${raw_port}:127.0.0.1:8093" "$host" &
ssh_pid=$!
"$python_bin" -m go2_remote --desktop-upstream "$upstream" --port "$port" \
  --rgbd-upstream "http://127.0.0.1:${raw_port}" --flower-weights "$weights" \
  --detector-device "${GO2_DETECTOR_DEVICE:-cpu}" &
app_pid=$!
set +e
wait -n "$ssh_pid" "$app_pid"
status=$?
exit "$status"
