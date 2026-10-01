#!/usr/bin/env bash
# Run on the Go2 after its existing sensor services are healthy.
# No network edits, service restarts, or robot command publishers.
set -e
source /opt/ros/foxy/setup.bash
source /home/unitree/cyclonedds_ws/install/setup.bash
source /home/unitree/autonomy_stack_go2/install/setup.bash
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export CYCLONEDDS_URI=/home/unitree/cyclonedds_ws/cyclonedds.xml
cd "$(dirname "$0")/.."
exec python3 -m go2_remote --sensors "$@"
