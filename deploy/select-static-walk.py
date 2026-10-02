"""One explicitly approved StaticWalk request; never sends Move or posture APIs.

Usage on Go2 in its ROS environment: python3 deploy/select-static-walk.py --apply
Capture stdout in the experiment record. A timeout does NOT prove rejection.
"""
import argparse
import json
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--wait-seconds', type=float, default=3)
    parser.add_argument('--once-directory', type=Path)
    args = parser.parse_args()
    if not args.apply:
        parser.error('Explicit --apply required after operator approval')
    if args.once_directory:
        if (args.once_directory / 'success').exists():
            print('StaticWalk already acknowledged in this boot; no request sent', flush=True)
            return
        if (args.once_directory / 'attempted').exists():
            raise RuntimeError('Previous request unconfirmed; refusing an automatic repeat')
    import rclpy
    from unitree_api.msg import Request, Response
    from unitree_go.msg import SportModeState
    from rclpy.qos import qos_profile_sensor_data
    rclpy.init()
    node = rclpy.create_node('go2_select_static_walk')
    publisher = node.create_publisher(Request, '/api/sport/request', 1)
    request_id = time.time_ns()
    replies = []
    latest = {}
    idle_since = [None]
    def reply(msg):
        if msg.header.identity.id == request_id and msg.header.identity.api_id == 1061:
            replies.append(msg)
    def state(msg):
        latest.update(mode=int(msg.mode), error_code=int(msg.error_code),
                      height=float(msg.body_height), received=time.monotonic(),
                      velocity=[float(v) for v in msg.velocity], yaw_speed=float(msg.yaw_speed))
        idle = all(abs(v) < .03 for v in latest['velocity'][:2]) and abs(latest['yaw_speed']) < .05
        idle_since[0] = (idle_since[0] if idle_since[0] is not None else latest['received']) if idle else None
    node.create_subscription(Response, '/api/sport/response', reply, 10)
    node.create_subscription(SportModeState, '/sportmodestate', state, qos_profile_sensor_data)
    def spin(seconds):
        end = time.monotonic()+seconds
        while time.monotonic()<end:
            rclpy.spin_once(node, timeout_sec=.05)
    try:
        started = time.monotonic()
        end = started + args.wait_seconds
        ready = False
        while time.monotonic() < end:
            spin(.1)
            now = time.monotonic()
            ready = (latest and now-latest['received'] <= .3 and publisher.get_subscription_count() >= 1
                     and idle_since[0] is not None and now-idle_since[0] >= .5 and now-started >= 2.5)
            if ready:
                break
        if not ready:
            raise RuntimeError('No fresh idle robot state or command receiver; no request sent')
        print(json.dumps(dict(event='before', unix=time.time(), state=latest)), flush=True)
        msg = Request()
        msg.header.identity.id = request_id
        msg.header.identity.api_id = 1061
        msg.parameter = '{}'
        if args.once_directory:
            # Exclusive creation also prevents concurrent startup helpers sending twice.
            with (args.once_directory / 'attempted').open('x') as marker:
                marker.write(str(request_id))
        publisher.publish(msg)
        print(json.dumps(dict(event='sent', unix=time.time(), api_id=1061)), flush=True)
        spin(4)
        print(json.dumps(dict(event='after', unix=time.time(), state=latest,
            response_codes=[int(m.header.status.code) for m in replies],
            response_received=bool(replies))), flush=True)
        if not replies or any(int(m.header.status.code) != 0 for m in replies):
            raise RuntimeError('StaticWalk acknowledgement missing or rejected; not retrying')
        if args.once_directory:
            (args.once_directory / 'success').write_text(str(request_id))
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
