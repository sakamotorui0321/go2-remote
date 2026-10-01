#!/usr/bin/env bash
# Explicitly approved, bounded camera-owner switch. Always restores go2-map.
# Run locally on Go2 with sudo; never asks for or stores a password.
set -euo pipefail
[[ $EUID -eq 0 && $# -eq 1 && -f $1 ]] || {
  echo 'Usage: sudo bash deploy/try-rgbd-source.sh /absolute/prepared-source.py' >&2
  exit 2
}
project_dir=$(cd "$(dirname "$0")/.." && pwd)
source_script=$(realpath "$1")
duration=${GO2_RGBD_TRIAL_SECONDS:-180}
[[ $duration =~ ^[0-9]+$ && $duration -ge 30 && $duration -le 600 ]] || exit 2
systemctl is-active --quiet go2-map || { echo 'go2-map is not active; refusing ambiguous rollback' >&2; exit 1; }
expected=c1e07b660d055e4077e6cb2073ed937ed665fc0295cbb2f6020107d9a9c4d55c
actual=$(sha256sum /home/unitree/rs_map_mjpeg.py | cut -d ' ' -f 1)
[[ $actual == "$expected" ]] || { echo 'Original source changed; aborting' >&2; exit 1; }
python3 - <<'PY'
import socket
with socket.socket() as sock:
    sock.bind(('127.0.0.1', 8093))
PY
child=
stopped=0
restore() {
  trap - EXIT INT TERM HUP
  if [[ -n $child ]]; then
    kill -TERM -- "-$child" 2>/dev/null || true
    for _ in {1..20}; do
      kill -0 -- "-$child" 2>/dev/null || break
      sleep 0.25
    done
    kill -KILL -- "-$child" 2>/dev/null || true
    wait "$child" 2>/dev/null || true
  fi
  if [[ $stopped == 1 ]]; then
    systemctl start go2-map
    echo 'RESTORED: go2-map start requested; verify fresh camera data separately'
  fi
}
trap restore EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
stopped=1
systemctl stop go2-map
echo "TRIAL: original go2-map stopped; restoring automatically after ${duration}s"
setsid runuser -u unitree -- bash "$project_dir/deploy/run-rgbd-source.sh" "$source_script" &
child=$!
for ((second=0; second<duration; second++)); do
  kill -0 "$child" 2>/dev/null || { echo 'Candidate process exited' >&2; exit 1; }
  sleep 1
done
echo 'TRIAL COMPLETE: restoring original service'
