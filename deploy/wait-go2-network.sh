#!/usr/bin/env bash
# Root-only late boot recovery. Never flush addresses or activate NM profiles.
set -euo pipefail
[[ $EUID -eq 0 ]] || exit 1
# Serialize with the small periodic repair job.
exec 9>/run/go2-remote-network.lock
flock 9
# Unitree configures eth0 asynchronously. Allow its normal startup first.
uptime_s=$(cut -d. -f1 /proc/uptime)
if (( uptime_s < 90 )); then sleep "$((90-uptime_s))"; fi
for attempt in $(seq 1 30); do
  ip link show eth0 >/dev/null 2>&1 && break
  sleep 2
done
# NetworkManager can retry DHCP before selecting the static profile, well
# after the original 90-second delay. Wait for its activation to finish.
if command -v nmcli >/dev/null && systemctl is-active --quiet NetworkManager; then
  stable=0
  for attempt in $(seq 1 120); do
    state=$(timeout 5s nmcli -g GENERAL.STATE device show eth0 || true)
    if [[ $state == 100* ]]; then stable=$((stable+1)); else stable=0; fi
    (( stable >= 5 )) && break
    sleep 2
  done
  (( stable >= 5 )) || { echo 'eth0 did not finish NetworkManager activation'; exit 1; }
fi
addresses=$(ip -4 -o addr show dev eth0)
if ! grep -q '192.168.123.18/24' <<<"$addresses"; then
  if [[ -n $addresses ]]; then
    echo 'Unexpected eth0 IPv4 addresses; refusing to change ordering' >&2
    exit 1
  fi
  ip addr add 192.168.123.18/24 dev eth0
fi
# Require the MCU address to remain present before adding the L2 subnet.
sleep 5
ip -4 -o addr show dev eth0 | grep -q '192.168.123.18/24'
if ! ip -4 -o addr show dev eth0 | grep -q '192.168.1.2/24'; then
  ip addr add 192.168.1.2/24 dev eth0
fi
systemctl try-restart go2-l2 go2-camera go2-mjpeg go2-map
