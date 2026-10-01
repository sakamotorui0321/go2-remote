#!/usr/bin/env bash
# Explicit operator-approved mode change; no motion/posture commands.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo 'Run with sudo on Go2' >&2; exit 1; }
[[ $# -eq 1 && ( $1 == live || $1 == dry-run ) ]] || {
  echo 'Usage: sudo bash deploy/set-control-mode.sh live|dry-run' >&2; exit 2;
}
grep -q '^# Managed by go2-remote startup installer$' /etc/systemd/system/go2-remote.service || {
  echo 'Unmanaged service; refusing to change it' >&2; exit 1;
}
printf 'GO2_CONTROL_MODE=%s\n' "$1" > /etc/go2-remote/control.env
systemctl restart go2-remote.service
echo "Control mode: $1. New sessions start without a motion lease."
systemctl --no-pager --full status go2-remote.service
