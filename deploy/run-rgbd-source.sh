#!/usr/bin/env bash
# Start only after the existing go2-map camera owner has been stopped.
# This script does not stop services or kill any process.
set -euo pipefail
[[ $# -eq 1 && -f $1 ]] || { echo 'Usage: run-rgbd-source.sh /absolute/prepared-source.py' >&2; exit 2; }
source_script=$(realpath "$1")
project_dir=$(cd "$(dirname "$0")/.." && pwd)
set +u
source /opt/ros/foxy/setup.bash
source /home/unitree/cyclonedds_ws/install/setup.bash
source /home/unitree/unilidar_sdk2/unitree_lidar_ros2/install/setup.bash
source /home/unitree/autonomy_stack_go2/install/setup.bash
set -u
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export CYCLONEDDS_URI=/home/unitree/cyclonedds_ws/cyclonedds.xml
export PYTHONPATH="$project_dir:/home/unitree/librealsense/build/Release:${PYTHONPATH:-}"
export LD_LIBRARY_PATH="/home/unitree/librealsense/build/Release:${LD_LIBRARY_PATH:-}"
export GO2_REMOTE_OFFLOAD="${GO2_REMOTE_OFFLOAD:-1}"
export PORT=8086
exec python3 -u "$source_script"
