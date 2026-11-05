"""Short, non-renewable-without-a-fresh-ack motion leases on the Go2."""
import math
import json
import secrets
import threading
import time
import http.client
import queue
from urllib.parse import urlsplit

from .route import RoundTrip, ROUTES, PoseUnavailable
from .desktop import validate_upstream

DIRECTIONS = {'forward': (.15, 0., 0.), 'back': (-.15, 0., 0.),
              'left': (0., .15, 0.), 'right': (0., -.15, 0.),
              'turn-left': (0., 0., .30), 'turn-right': (0., 0., -.30)}
ZERO = (0., 0., 0.)


class MotionLease:
    """All output and lease mutations share a lock; stop cannot race a tick.

    Every response issues a single-use challenge expiring on the robot clock.
    Buffered/replayed requests cannot keep renewing a disconnected operator.
    Expiry revokes the entire session; recovery requires a new pointer press.
    """
    ttl = .4

    def __init__(self, output, clock=time.monotonic, start=True, mode='dry-run'):
        self.output, self.clock, self.mode = output, clock, mode
        self.lock = threading.RLock()
        self.token = self.nonce = None
        self.deadline = 0
        self.target = self.velocity = ZERO
        self.route_id = self.paused_at = None
        self.route = None
        self.sim_pose = (0., 0., 0.)
        self.stop_until = 0
        self.error = None
        self.closed = threading.Event()
        self.thread = None
        if start:
            self.thread = threading.Thread(target=self.run, daemon=True)
            self.thread.start()

    def revoke(self):
        self.route_id = self.paused_at = None
        self.route = None
        if self.token or self.velocity != ZERO:
            self.stop_until = self.clock() + .5
        self.token = self.nonce = None
        self.target = self.velocity = ZERO

    def expire(self):
        if self.token and self.clock() >= self.deadline:
            self.revoke()

    def command(self, data):
        with self.lock:
            self.expire()
            action = data.get('action')
            if action == 'status':
                return {'mode': self.mode, 'busy': bool(self.token), 'error': self.error,
                        'ttl_ms': 400, 'publish_hz': 20, 'round_trip': True,
                        'routes': [{'id': key, 'name': spec[0], 'description': spec[1]}
                                   for key, spec in ROUTES.items()],
                        'speeds': {'forward_mps': DIRECTIONS['forward'][0],
                                   'lateral_mps': DIRECTIONS['left'][1],
                                   'yaw_radps': DIRECTIONS['turn-left'][2]}}
            if self.error:
                raise ValueError('publisher_failed')
            if action == 'arm':
                if self.token:
                    raise ValueError('operator_busy')
                self.token = secrets.token_urlsafe(24)
                self.deadline = self.clock() + self.ttl
            elif action == 'stop':
                if self.token and secrets.compare_digest(str(data.get('token', '')), self.token):
                    self.revoke()
                    self.output(ZERO)
                return {'stopped': True}
            elif action == 'hold':
                if not self.token or data.get('token') != self.token:
                    raise ValueError('lease_expired')
                direction = data.get('direction')
                if data.get('nonce') != self.nonce or direction not in (*DIRECTIONS, 'round-trip', 'route') or (self.route_id and (direction != 'route' or self.route_id != data.get('route'))) or (self.route and not self.route_id and direction != 'round-trip'):
                    self.revoke()
                    raise ValueError('invalid_command')
                if direction in ('route', 'round-trip'):
                    try:
                        now = self.clock()
                        if direction == 'route':
                            self.route_id = data.get('route')
                            if self.route_id not in ROUTES:
                                raise ValueError('未登録の経路')
                        try:
                            pose = self.sim_pose if self.mode == 'dry-run' else self.output.route_pose(now)
                        except PoseUnavailable:
                            if not self.route_id:
                                raise
                            if self.paused_at is None:
                                self.paused_at = now
                            self.target = self.velocity = ZERO
                            self.output(ZERO)
                            self.deadline = now + self.ttl
                            self.nonce = secrets.token_urlsafe(24)
                            return {'token': self.token, 'nonce': self.nonce, 'mode': self.mode,
                                    'stage': '一時停止：自己位置の復帰待ち'}
                        if self.paused_at is not None:
                            if self.route:
                                pause = now - self.paused_at
                                self.route.started += pause
                                self.route.progress_time += pause
                                self.route.previous_time += pause
                            self.paused_at = None
                        if self.route is None:
                            factory = ROUTES[self.route_id][2] if self.route_id else RoundTrip
                            self.route = factory(pose, now)
                        self.target, stage = self.route.step(pose, now)
                        if self.route.phase == 3:
                            self.revoke()
                            self.output(ZERO)
                            return {'done': True, 'mode': self.mode}
                        if self.target == ZERO:
                            self.velocity = ZERO
                            self.output(ZERO)
                    except Exception:
                        self.revoke()
                        self.output(ZERO)
                        raise
                else:
                    self.target = DIRECTIONS[direction]
                self.deadline = self.clock() + self.ttl
            else:
                raise ValueError('invalid_action')
            self.nonce = secrets.token_urlsafe(24)
            return {'token': self.token, 'nonce': self.nonce, 'mode': self.mode, 'ttl_ms': 400,
                    **({'stage': stage} if self.route else {})}

    def tick(self):
        with self.lock:
            self.expire()
            if self.token and self.target != ZERO:
                # Fixed 20 Hz; ramp up over ~0.3 s. Stop bypasses the ramp.
                self.velocity = tuple(v + max(-s, min(s, t-v)) for v, t, s in
                                      zip(self.velocity, self.target, (.025, .025, .05)))
                self.output(self.velocity)
                if self.mode == 'dry-run' and self.route:
                    x,y,a = self.sim_pose
                    self.sim_pose = (x+.05*self.velocity[0]*math.cos(a),
                                     y+.05*self.velocity[0]*math.sin(a), a+.05*self.velocity[2])
            elif self.clock() < self.stop_until:
                self.output(ZERO)

    def run(self):
        while not self.closed.wait(.05):
            try:
                self.tick()
            except Exception as exc:
                with self.lock:
                    self.revoke()
                    self.error = type(exc).__name__

    def close(self):
        with self.lock:
            active = bool(self.token) or self.velocity != ZERO
            self.revoke()
            if active:
                self.output(ZERO)
        self.closed.set()
        if self.thread:
            self.thread.join(timeout=1)


class ControlRelay:
    """Separate HTTP lane; no retries, command queue or image semaphore."""
    def __init__(self, upstream):
        self.upstream = validate_upstream(upstream)
        self.origin = urlsplit(self.upstream)
        self.connections = queue.LifoQueue(maxsize=4)
        self.slots = threading.BoundedSemaphore(4)

    def command(self, data):
        if not self.slots.acquire(blocking=False):
            raise RuntimeError('control_busy')
        connection = None
        try:
            try:
                used, connection = self.connections.get_nowait()
                if time.monotonic() - used > .2:
                    connection.close()
                    connection = None
            except queue.Empty:
                pass
            if connection is None:
                connection = http.client.HTTPConnection(self.origin.hostname, self.origin.port, timeout=.3)
            # Reuse the SSH channel for frequent heartbeats. Never retry a
            # failed command: it may already have executed on the robot.
            connection.request('POST', '/api/control', body=json.dumps(data).encode(),
                headers={'Content-Type': 'application/json', 'X-Go2-Control': '1', 'Origin': self.upstream})
            response = connection.getresponse()
            body = response.read(4097)
            if response.status != 200 or len(body) > 4096:
                raise RuntimeError('control_response_rejected')
            result = json.loads(body)
            if not isinstance(result, dict):
                raise RuntimeError('invalid_control_response')
            self.connections.put_nowait((time.monotonic(), connection))
            connection = None
            return result
        except (http.client.HTTPException, ValueError) as exc:
            raise RuntimeError('control_unavailable') from exc
        finally:
            if connection:
                connection.close()
            self.slots.release()

    def close(self):
        while True:
            try:
                _, connection = self.connections.get_nowait()
                connection.close()
            except queue.Empty:
                return


class RosVelocity:
    """Only Move(1008), never posture, gait, service switching or recovery."""
    def __init__(self):
        import rclpy
        from rclpy.context import Context
        from rclpy.duration import Duration
        from rclpy.qos import QoSProfile, ReliabilityPolicy
        from unitree_api.msg import Request
        self.rclpy, self.Request = rclpy, Request
        self.context = Context()
        rclpy.init(context=self.context)
        self.node = rclpy.create_node('go2_remote_velocity', context=self.context)
        self.publisher = self.node.create_publisher(Request, '/api/sport/request',
            QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                       lifespan=Duration(seconds=.15)))

        self.latest_pose = None
        self.executor = None
        self.pose_thread = None
        try:
            from unitree_go.msg import SportModeState
            from rclpy.executors import SingleThreadedExecutor
            from rclpy.qos import qos_profile_sensor_data
            def receive(msg):
                w,x,y,z = msg.imu_state.quaternion
                norm = w*w+x*x+y*y+z*z
                px, py = msg.position[:2]
                if .98 < norm < 1.02 and math.isfinite(px) and math.isfinite(py):
                    self.latest_pose = (time.monotonic(), (px,py,math.atan2(2*(w*z+x*y),norm-2*(y*y+z*z))))
                else:
                    self.latest_pose = None
            self.node.create_subscription(SportModeState,'/sportmodestate',receive,qos_profile_sensor_data)
            self.executor = SingleThreadedExecutor(context=self.context)
            self.executor.add_node(self.node)
            self.pose_thread = threading.Thread(target=self.executor.spin, daemon=True)
            self.pose_thread.start()
        except ImportError:
            pass  # Manual control remains available without the optional pose messages.

    def route_pose(self, now):
        sample = self.latest_pose
        if not sample or now-sample[0] > .25:
            raise PoseUnavailable('新しい自己位置を取得できません')
        return sample[1]

    def __call__(self, velocity):
        msg = self.Request()
        msg.header.identity.id = time.time_ns()
        msg.header.identity.api_id = 1008
        msg.header.policy.noreply = True
        msg.parameter = json.dumps(dict(zip(('x', 'y', 'z'), velocity)))
        self.publisher.publish(msg)

    def close(self):
        if self.executor:
            self.executor.shutdown()
            self.pose_thread.join(timeout=1)
        self.node.destroy_node()
        self.rclpy.shutdown(context=self.context)
