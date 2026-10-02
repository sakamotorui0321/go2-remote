#!/usr/bin/env bash
# Approved boot-time StaticWalk only. Never starts walking or acquires a lease.
set -e
source /opt/ros/foxy/setup.bash
source /home/unitree/cyclonedds_ws/install/setup.bash
source /home/unitree/autonomy_stack_go2/install/setup.bash
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export CYCLONEDDS_URI=/home/unitree/cyclonedds_ws/cyclonedds.xml
cd "$(dirname "$0")/.."
exec python3 deploy/select-static-walk.py --apply --wait-seconds 45 --once-directory /run/go2-remote-gait
