"""One explicitly approved StaticWalk request; never sends Move or posture APIs.

Usage on Go2 in its ROS environment: python3 deploy/select-static-walk.py --apply
Capture stdout in the experiment record. A timeout does NOT prove rejection.
"""
import argparse
import json
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if not args.apply:
        parser.error('Explicit --apply required after operator approval')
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
    def reply(msg):
        if msg.header.identity.id == request_id and msg.header.identity.api_id == 1061:
            replies.append(msg)
    def state(msg):
        latest.update(mode=int(msg.mode), error_code=int(msg.error_code),
                      height=float(msg.body_height), received=time.monotonic())
    node.create_subscription(Response, '/api/sport/response', reply, 10)
    node.create_subscription(SportModeState, '/sportmodestate', state, qos_profile_sensor_data)
    def spin(seconds):
        end = time.monotonic()+seconds
        while time.monotonic()<end:
            rclpy.spin_once(node, timeout_sec=.05)
    try:
        spin(3)
        if not latest or time.monotonic()-latest['received']>.3 or publisher.get_subscription_count()<1:
            raise RuntimeError('No fresh robot state or command receiver; no request sent')
        print(json.dumps(dict(event='before', unix=time.time(), state=latest)), flush=True)
        msg = Request()
        msg.header.identity.id = request_id
        msg.header.identity.api_id = 1061
        msg.parameter = '{}'
        publisher.publish(msg)
        print(json.dumps(dict(event='sent', unix=time.time(), api_id=1061)), flush=True)
        spin(4)
        print(json.dumps(dict(event='after', unix=time.time(), state=latest,
            response_codes=[int(m.header.status.code) for m in replies],
            response_received=bool(replies))), flush=True)
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
