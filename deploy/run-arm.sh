#!/usr/bin/env bash
set -e
cd "$(dirname "$0")/.."
source /opt/ros/jazzy/setup.bash
export PYTHONPATH="$HOME/.local/share/go2-rviz/d1-mesh-check${PYTHONPATH:+:$PYTHONPATH}"
export PATH="$HOME/.local/share/go2-rviz/usr/bin:$PATH" LD_LIBRARY_PATH="$HOME/.local/share/go2-rviz/usr/lib/x86_64-linux-gnu:${LD_LIBRARY_PATH:-}"
export ROS_DOMAIN_ID=87 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
if [[ " $* " == *" --port 8097 "* ]]; then export ROS_DOMAIN_ID=88; fi
unset ROS_LOCALHOST_ONLY ROS_STATIC_PEERS ROS_DISCOVERY_SERVER CYCLONEDDS_URI WAYLAND_DISPLAY
export QT_QPA_PLATFORM=xcb LIBGL_ALWAYS_SOFTWARE=1 LP_NUM_THREADS=4
# Limit the private RViz graph to loopback, including on mirrored WSL.
# This PC uses locally unpacked Jazzy packages. Also accept a system install.
cyclone="$HOME/.local/share/go2-rviz/cyclone/opt/ros/jazzy"
if [[ -f "$cyclone/lib/librmw_cyclonedds_cpp.so" ]]; then
    export LD_LIBRARY_PATH="$cyclone/lib:$cyclone/lib/x86_64-linux-gnu:$LD_LIBRARY_PATH"
    export AMENT_PREFIX_PATH="$cyclone:$AMENT_PREFIX_PATH"
elif [[ ! -f /opt/ros/jazzy/lib/librmw_cyclonedds_cpp.so ]]; then
    echo "D1 viewer requires ros-jazzy-rmw-cyclonedds-cpp. See docs/d1-arm.md." >&2
    exit 1
fi
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export CYCLONEDDS_URI='<CycloneDDS><Domain><General><Interfaces><NetworkInterface name="lo"/></Interfaces><AllowMulticast>false</AllowMulticast></General></Domain></CycloneDDS>'
exec xvfb-run -a -s "-screen 0 1060x720x24 -nolisten tcp" python3 -m go2_remote.arm_rviz "$@"
