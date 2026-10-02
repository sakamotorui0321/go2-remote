#!/usr/bin/env bash
# Run after approval of boot-time StaticWalk. Default velocity control is dry-run.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo 'Run with sudo on Go2' >&2; exit 1; }
root=$(cd "$(dirname "$0")/.." && pwd)
[[ $root == /home/unitree/* && $root != *' '* && -f $root/go2_remote/control.py ]] || exit 1
for unit in go2-remote-network.service go2-remote.service go2-remote-network-guard.service go2-remote-network-guard.timer go2-remote-gait.service; do
  existing=/etc/systemd/system/$unit
  if [[ -e $existing ]] && ! grep -q '^# Managed by go2-remote startup installer$' "$existing"; then
    echo "Existing unmanaged $existing; inspect before installation" >&2
    exit 1
  fi
done
mkdir -p /etc/go2-remote
if [[ ! -f /etc/go2-remote/control.env ]]; then
  echo 'GO2_CONTROL_MODE=dry-run' > /etc/go2-remote/control.env
fi
cat > /etc/systemd/system/go2-remote-network.service <<EOF
# Managed by go2-remote startup installer
[Unit]
Description=Late Go2 sensor network recovery
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=0
Before=go2-remote.service
[Service]
Type=oneshot
ExecStart=/bin/bash $root/deploy/wait-go2-network.sh
TimeoutStartSec=420
RemainAfterExit=yes
Restart=on-failure
RestartSec=15
[Install]
WantedBy=multi-user.target
EOF
cat > /etc/systemd/system/go2-remote-gait.service <<EOF
# Managed by go2-remote startup installer
[Unit]
Description=Select approved StaticWalk once per Go2 boot (no velocity command)
After=go2-remote-network.service
Requires=go2-remote-network.service
Before=go2-remote.service
[Service]
Type=oneshot
User=unitree
WorkingDirectory=$root
RuntimeDirectory=go2-remote-gait
RuntimeDirectoryPreserve=yes
ExecStart=/bin/bash $root/deploy/run-startup-gait.sh
TimeoutStartSec=60
RemainAfterExit=yes
[Install]
WantedBy=multi-user.target
EOF
cat > /etc/systemd/system/go2-remote.service <<EOF
# Managed by go2-remote startup installer
[Unit]
Description=Go2 remote viewer and supervised velocity bridge
After=go2-remote-network.service go2-remote-gait.service
Requires=go2-remote-network.service
Wants=go2-remote-gait.service
StartLimitIntervalSec=0
[Service]
User=unitree
WorkingDirectory=$root
EnvironmentFile=/etc/go2-remote/control.env
ExecStart=/bin/bash $root/deploy/run-sensors.sh --port 8090 --control \${GO2_CONTROL_MODE}
Restart=always
RestartSec=3
TimeoutStopSec=5
KillSignal=SIGINT
[Install]
WantedBy=multi-user.target
EOF
cat > /etc/systemd/system/go2-remote-network-guard.service <<EOF
# Managed by go2-remote startup installer
[Unit]
Description=Restore missing approved auxiliary sensor IP after NetworkManager changes
After=NetworkManager.service
[Service]
Type=oneshot
WorkingDirectory=$root
ExecStart=/usr/bin/python3 -m go2_remote.network_recovery --apply
TimeoutStartSec=40
EOF
cat > /etc/systemd/system/go2-remote-network-guard.timer <<EOF
# Managed by go2-remote startup installer
[Unit]
Description=Check the approved Go2 auxiliary sensor address
[Timer]
OnActiveSec=2
OnUnitActiveSec=30
AccuracySec=2
[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable go2-remote-network.service go2-remote.service go2-remote-gait.service
systemctl enable --now go2-remote-network-guard.timer
systemctl start go2-remote.service
systemctl --no-pager --full status go2-remote.service
