#!/usr/bin/env bash
# Update only the viewer service command; preserve network, gait and control mode.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo 'Run with sudo' >&2; exit 1; }
root=$(cd "$(dirname "$0")/.." && pwd)
[[ $root =~ ^/home/unitree/go2-direct-[a-zA-Z0-9-]+$ ]] || exit 1
systemctl cat go2-remote.service >/dev/null
[[ -f /etc/go2-remote/control.env ]] || { echo 'Existing control.env is required' >&2; exit 1; }
python3 -m compileall -q "$root/go2_remote"
install -d -o unitree -g unitree /home/unitree/go2-recordings
directory=/etc/systemd/system/go2-remote.service.d
mkdir -p "$directory"
override=$directory/90-direct-recording.conf
backup=$root/previous-direct-recording.conf
if [[ -f $override ]]; then
  grep -q '^# Managed by go2-remote direct recording updater$' "$override" || { echo 'Unmanaged override; inspect before updating' >&2; exit 1; }
  cp "$override" "$backup"
fi
cat > "$override" <<EOF
# Managed by go2-remote direct recording updater
[Service]
WorkingDirectory=$root
ExecStart=
ExecStart=/bin/bash $root/deploy/run-sensors.sh --port 8090 --control \${GO2_CONTROL_MODE} --recording-dir /home/unitree/go2-recordings
TimeoutStopSec=40
EOF
systemctl daemon-reload
systemctl restart go2-remote.service || true
healthy=0
for attempt in {1..15}; do
  if python3 -c 'import json, urllib.request; c=urllib.request.build_opener(urllib.request.ProxyHandler({})); assert json.load(c.open("http://127.0.0.1:8090/api/recording",timeout=1))["available"]' 2>/dev/null; then
    healthy=1; break
  fi
  sleep 1
done
if [[ $healthy == 0 ]]; then
  if [[ -f $backup ]]; then cp "$backup" "$override"; else rm -f "$override"; fi
  systemctl daemon-reload
  systemctl restart go2-remote.service
  echo 'Health check failed; previous service configuration restored.' >&2
  exit 1
fi
echo "Updated: $root (API checked; verify sensors and control on the robot)"
echo "Previous override, if any: $backup"
