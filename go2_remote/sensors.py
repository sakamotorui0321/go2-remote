"""Optional read-only ROS bridge. Never creates publishers or service clients."""
import math
import struct
import threading
import time
from .cloud_pose import PoseHistory

TOPICS = {'external-lidar': '/unilidar/cloud', 'body-lidar': '/utlidar/cloud'}
BODY_TOPICS = ('/utlidar/cloud', '/utlidar/cloud_deskewed')


def xyz_points(message, limit=6000):
    """Decode organized PointCloud2 data including row padding and endianness."""
    fields = {f.name: f for f in message.fields}
    formats = {7: 'f', 8: 'd'}
    decoders = []
    for name in ('x', 'y', 'z'):
        field = fields[name]
        decoder = struct.Struct(('>' if message.is_bigendian else '<') + formats[field.datatype])
        if field.offset < 0 or field.offset + decoder.size > message.point_step:
            raise ValueError('Invalid point field offset')
        decoders.append((field.offset, decoder))
    total = message.width * message.height
    stride = 1 if limit is None else max(1, math.ceil(total / limit))
    result = []
    for index in range(0, total, stride):
        row, col = divmod(index, message.width)
        offset = row * message.row_step + col * message.point_step
        point = [d.unpack_from(message.data, offset + o)[0] for o, d in decoders]
        if all(math.isfinite(v) for v in point):
            result.append(point if limit is None else [round(v, 3) for v in point])
    return result


class SensorBridge:
    def __init__(self, enabled=False):
        self.lock = threading.Lock()
        self.enabled = enabled
        self.error = None
        self.wanted = None
        self.requested_at = 0
        self.clouds = {}
        self.requests = {}
        self.full_l2_until = 0
        self.thread = None
        self.closed = threading.Event()
        if enabled:
            self.thread = threading.Thread(target=self.run, daemon=True)
            self.thread.start()

    def get_cloud(self, source, limit):
        now = time.monotonic()
        with self.lock:
            self.wanted, self.requested_at = source, now
            self.requests[source] = now
            if limit is None and source == 'external-lidar':
                self.full_l2_until = now + 3
            data = self.clouds.get(source)
            if limit is None and data and not data.get('full_scan'):
                data = None
            base = {'source': source, 'topic': TOPICS[source], 'bridge_enabled': self.enabled,
                    'error': self.error, 'age_seconds': None, 'points': [], 'state': 'waiting'}
            if not self.enabled or self.error:
                base['state'] = 'unavailable'
            elif data:
                age = now - data['received']
                base.update({k: v for k, v in data.items() if k not in ('received', 'points')})
                base['age_seconds'] = round(age, 3)
                base['state'] = 'fresh' if age < 2 else 'stale'
                if age < 2:
                    step = 1 if limit is None else max(1, math.ceil(len(data['points']) / limit))
                    base['points'] = data['points'][::step]
            return base

    def run(self):
        context = node = executor = None
        try:
            import rclpy
            from rclpy.context import Context
            from rclpy.executors import SingleThreadedExecutor
            from rclpy.qos import qos_profile_sensor_data
            from sensor_msgs.msg import PointCloud2
            from unitree_go.msg import SportModeState
            context = Context()
            rclpy.init(context=context)
            node = rclpy.create_node('go2_remote_readonly', context=context)
            executor = SingleThreadedExecutor(context=context)
            executor.add_node(node)
            subscriptions = []
            poses = PoseHistory(frame='sport_odom')
            def odometry(message):
                # SportModeState stays available without the body-LiDAR odom publisher.
                # Its position and WXYZ IMU quaternion matched robot_odom in the probe.
                q = message.imu_state.quaternion
                received = time.monotonic()
                try:
                    poses.add(received, received, message.position, [q[1],q[2],q[3],q[0]])
                except ValueError:
                    pass
            active = set()
            def callback(message, source, topic):
                now = time.monotonic()
                with self.lock:
                    last = self.clouds.get(source)
                # Prefer the raw body scan while it remains live.
                if (source == 'body-lidar' and topic != BODY_TOPICS[0] and last
                        and last.get('topic') == BODY_TOPICS[0] and now-last['received'] < 2):
                    return
                if last and now - last['received'] < 0.18:
                    return
                try:
                    full = source == 'external-lidar' and now < self.full_l2_until
                    points = xyz_points(message, None if full else 6000)
                    pose = None
                    if source == 'external-lidar' and message.header.frame_id == 'unilidar_lidar':
                        stamp = message.header.stamp.sec + message.header.stamp.nanosec/1e9
                        delay = time.time() - stamp
                        if 0 <= delay <= .25:
                            pose = poses.at(now-delay)
                    with self.lock:
                        self.clouds[source] = {'points': points, 'received': now, 'topic': topic,
                            'pose': pose, 'header_unix': message.header.stamp.sec + message.header.stamp.nanosec / 1e9,
                            'received_unix': time.time(), 'frame': message.header.frame_id,
                            'full_scan': full, 'input_points': message.width * message.height,
                            'sequence': (last['sequence'] + 1) if last else 1}
                except (ValueError, KeyError, struct.error) as exc:
                    with self.lock:
                        self.error = 'PointCloud2 decode: ' + str(exc)
            while not self.closed.is_set():
                with self.lock:
                    wanted = {source for source, stamp in self.requests.items()
                              if time.monotonic() - stamp < 3}
                if wanted != active:
                    for subscription in subscriptions:
                        node.destroy_subscription(subscription)
                    subscriptions = []
                    active = wanted
                    if active:
                        if 'external-lidar' in active:
                            subscriptions.append(node.create_subscription(SportModeState, '/sportmodestate',
                                                                          odometry, qos_profile_sensor_data))
                        for source in active:
                            topics = BODY_TOPICS if source == 'body-lidar' else (TOPICS[source],)
                            for topic in topics:
                                subscriptions.append(node.create_subscription(PointCloud2, topic,
                                    lambda message, source=source, topic=topic: callback(message, source, topic),
                                    qos_profile_sensor_data))
                executor.spin_once(timeout_sec=0.1)
        except Exception as exc:
            with self.lock:
                self.error = type(exc).__name__ + ': ' + str(exc)
        finally:
            if executor:
                executor.shutdown()
            if node:
                node.destroy_node()
            if context and context.ok():
                context.shutdown()

    def close(self):
        self.closed.set()
        if self.thread:
            self.thread.join(timeout=3)
