"""Read-only viewer with legacy, Go2 sensor, and desktop processing modes."""
import argparse
import json
import threading
import ipaddress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from .sensors import SensorBridge, TOPICS
from .frames import snapshot, PATHS, LatestFrames
from .desktop import DesktopBridge, UpstreamUnavailable

WEB = Path(__file__).with_name('web')
DEFAULT = {'bind': '127.0.0.1', 'port': 8090,
           'stream_origin': 'http://127.0.0.1:8086',
           'front_origin': 'http://127.0.0.1:8080'}


def load_config(path=None):
    config = dict(DEFAULT)
    if path:
        supplied = json.loads(Path(path).read_text(encoding='utf-8-sig'))
        if not isinstance(supplied, dict) or set(supplied) - set(DEFAULT):
            raise ValueError('Configuration contains unknown keys or is not an object')
        config.update(supplied)
    if config['bind'] not in ('127.0.0.1', '::1'):
        raise ValueError('This scaffold only binds to loopback; use an SSH tunnel')
    if type(config['port']) is not int or not 1 <= config['port'] <= 65535:
        raise ValueError('port must be an integer from 1 to 65535')
    for key in ('stream_origin', 'front_origin'):
        origin = urlsplit(config[key])
        if (origin.scheme not in ('http', 'https') or not origin.hostname
                or origin.username or origin.password or origin.query
                or origin.fragment or origin.path not in ('', '/')):
            raise ValueError(key + ' must be an HTTP(S) origin without credentials')
        config[key] = config[key].rstrip('/')
    return config


def handler_for(config, sensors=None, desktop=None, control=None, frames=None, recorder=None, bags=None, arm=None):
    if sensors is not None and desktop is not None:
        raise ValueError('Choose either local sensors or desktop upstream')
    backend = desktop if desktop is not None else sensors
    frame_slots = threading.BoundedSemaphore(2)
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        disable_nagle_algorithm = True

        def setup(self):
            super().setup()
            self.connection.settimeout(2)

        def handle_one_request(self):
            # A browser can close a speculative or idle keep-alive connection
            # before sending the next request line.
            self.raw_requestline = None
            try:
                super().handle_one_request()
            except ConnectionResetError:
                if self.raw_requestline is not None:
                    raise
                self.close_connection = True

        def log_error(self, fmt, *args):
            if (arm is not None and getattr(self, 'raw_requestline', None) is None
                    and fmt.startswith('Request timed out')):
                return
            super().log_error(fmt, *args)

        def send_bytes(self, status, body, kind, metadata=None):
            self.send_response(status)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'DENY')
            if status >= 400:
                # A rejected POST may still have an unread body.
                self.close_connection = True
                self.send_header('Connection', 'close')
            for name, value in (metadata or {}).items():
                self.send_header(name, value)
            try:
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.close_connection = True
                pass  # The viewer may cancel a request when changing sources.

        def send_json(self, status, value):
            self.send_bytes(status, json.dumps(value).encode(), 'application/json')

        def do_GET(self):
            path = urlsplit(self.path).path
            query = parse_qs(urlsplit(self.path).query)
            if path == '/arm' and arm is None:
                self.send_response(302)
                self.send_header('Location', 'http://127.0.0.1:8096/arm')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            if arm and path == '/api/arm':
                self.send_json(200, arm.state())
                return
            if arm and path == '/api/arm/j6' and hasattr(arm,'j6_report'):
                # This diagnostic is only for local viewers and the laptop collector.
                if self.client_address[0] not in ('127.0.0.1','::1') or urlsplit(
                        'http://'+self.headers.get('Host','')).hostname not in ('127.0.0.1','localhost','::1'):
                    self.send_json(403,{'error':'local_only'})
                    return
                self.send_json(200,arm.j6_report())
                return
            if arm and path == '/api/arm/frame':
                if hasattr(arm, 'frame_packet'):
                    image, age = arm.frame_packet()
                else:
                    image, age = arm.frame(), None
                if image:
                    metadata = {'X-D1-Frame-Age-Ms': str(age)} if age is not None else {}
                    self.send_bytes(200, image, 'image/jpeg', metadata)
                else:
                    self.send_json(503, {'error': 'rviz_unavailable'})
                return
            if path == '/api/bags':
                self.send_json(200, bags.status() if bags else {'available': False})
                return
            if path == '/api/recording':
                self.send_json(200, recorder.status() if recorder else {'available': False})
                return
            if path == '/api/cloud':
                source = query.get('source', ['external-lidar'])[0]
                try:
                    limit = int(query.get('limit', ['2000'])[0])
                    if source not in TOPICS or not 100 <= limit <= 6000:
                        raise ValueError()
                except ValueError:
                    self.send_json(400, {'error': 'invalid_cloud_parameters'})
                    return
                if backend is None:
                    self.send_json(503, {'error': 'sensor_bridge_disabled'})
                else:
                    try:
                        self.send_json(200, backend.get_cloud(source, limit))
                    except UpstreamUnavailable:
                        self.send_json(502, {'error': 'upstream_cloud_unavailable'})
                return
            if path == '/api/frame':
                source = query.get('source', ['front'])[0]
                quality = query.get('quality', ['balanced'])[0]
                if source not in PATHS or quality not in ('low', 'balanced', 'original'):
                    self.send_json(400, {'error': 'invalid_frame_parameters'})
                    return
                if backend is None:
                    self.send_json(503, {'error': 'sensor_bridge_disabled'})
                    return
                if not frame_slots.acquire(blocking=False):
                    self.send_json(503, {'error': 'frame_reader_busy'})
                    return
                try:
                    metadata = {}
                    if desktop:
                        body = desktop.get_frame(source, quality, metadata)
                    elif frames:
                        body = frames.get(source, quality, metadata)
                    else:
                        body = snapshot(source, quality)
                    self.send_bytes(200, body, 'image/jpeg', metadata)
                except (OSError, ValueError, RuntimeError):
                    self.send_json(502, {'error': 'upstream_frame_unavailable'})
                finally:
                    frame_slots.release()
                return
            if path == '/api/status':
                upstream = None
                if desktop:
                    try:
                        upstream = desktop.status()
                    except UpstreamUnavailable:
                        upstream = {'reachable': None, 'state': 'busy'}
                self.send_json(200, {
                    'app': 'go2-remote', 'mode': 'hold-control' if control else 'read-only',
                    'control_enabled': control is not None,
                    'sensors': {'front': 'unknown', 'realsense': 'unknown',
                                'lidar': 'on-demand' if backend else 'disabled', 'odometry': 'unknown'},
                    'deployment': 'desktop' if desktop else 'go2' if sensors else 'legacy',
                    'upstream': upstream,
                    'processor': desktop.processor.status() if desktop and desktop.processor else None,
                    'note': 'App health does not prove sensor freshness',
                })
                return
            if path == '/api/config':
                result = {key: config[key] for key in ('stream_origin', 'front_origin')}
                result['sensor_bridge'] = backend is not None
                result['deployment'] = 'desktop' if desktop else 'go2' if sensors else 'legacy'
                result['rgbd_processor'] = bool(desktop and desktop.processor)
                self.send_json(200, result)
                return
            files = {'/': ('index.html', 'text/html; charset=utf-8'),
                     '/arm': ('arm.html', 'text/html; charset=utf-8'),
                     '/arm.js': ('arm.js', 'text/javascript; charset=utf-8'),
                     '/arm.css': ('arm.css', 'text/css; charset=utf-8'),
                     '/architecture': ('architecture.html', 'text/html; charset=utf-8'),
                     '/recording.js': ('recording.js', 'text/javascript; charset=utf-8'),
                     '/bags.js': ('bags.js', 'text/javascript; charset=utf-8'),
                     '/control.js': ('control.js', 'text/javascript; charset=utf-8'),
                     '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                     '/style.css': ('style.css', 'text/css; charset=utf-8'),
                     '/cloud.js': ('cloud.js', 'text/javascript; charset=utf-8'),
                     '/cloud-map.js': ('cloud-map.js', 'text/javascript; charset=utf-8'),
                     '/receiver.js': ('receiver.js', 'text/javascript; charset=utf-8')}
            if path not in files:
                self.send_json(404, {'error': 'not_found'})
                return
            name, kind = files[path]
            self.send_bytes(200, (WEB / name).read_bytes(), kind)

        def do_POST(self):
            arm_request = arm is not None and self.path in ('/api/arm/display', '/api/arm/jog')
            recording = self.path in ('/api/recording', '/api/bags')
            manager = bags if self.path == '/api/bags' else recorder
            if recording and manager is None:
                self.send_json(503, {'error': 'recording_requires_go2_direct_connection'})
                return
            if not recording and not arm_request and control is None:
                self.send_json(403, {'error': 'control_disabled'})
                return
            if not arm_request and self.path not in ('/api/control', '/api/recording', '/api/bags'):
                self.send_json(404, {'error': 'not_found'})
                return
            # Cross-origin forms/fetch cannot send commands, including on the tailnet.
            try:
                hostname = urlsplit('http://' + self.headers.get('Host', '')).hostname
                ip = ipaddress.ip_address(hostname) if hostname != 'localhost' else None
                allowed_host = hostname == 'localhost' or ip.is_loopback or ip in ipaddress.ip_network('100.64.0.0/10')
            except ValueError:
                allowed_host = False
            if (not allowed_host or self.headers.get('X-Go2-Control') != '1' or
                    self.headers.get('Origin') != 'http://' + self.headers.get('Host', '') or
                    self.headers.get('Content-Type') != 'application/json' or
                    self.headers.get('Transfer-Encoding')):
                self.send_json(403, {'error': 'origin_rejected'})
                return
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 1 <= length <= 2048:
                    raise ValueError('invalid_length')
                self.connection.settimeout(.5)
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError('invalid_command')
                if arm_request and self.path == '/api/arm/jog':
                    self.send_json(200, arm.jog(data))
                    return
                target = arm if arm_request else manager if recording else control
                self.send_json(200, target.command(data))
            except (ValueError, TypeError) as exc:
                self.send_json(409, {'error': str(exc)})
            except (OSError, RuntimeError):
                self.send_json(503, {'error': 'control_unavailable'})

        def log_message(self, fmt, *args):
            if urlsplit(getattr(self, 'path', '')).path not in ('/api/frame', '/api/cloud', '/api/status', '/api/control', '/api/arm', '/api/arm/frame','/api/arm/j6'):
                super().log_message(fmt, *args)

    return Handler


def main():
    parser = argparse.ArgumentParser(description='Go2 read-only viewer scaffold')
    parser.add_argument('--config', help='Path to a local JSON configuration')
    parser.add_argument('--control', choices=('dry-run', 'live'), help='Explicitly enable hold controls; live publishes velocity')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--sensors', action='store_true', help='Enable local MJPEG reads and read-only ROS point clouds')
    modes.add_argument('--desktop-upstream', help='Process data from a Go2 viewer through a loopback SSH forward')
    parser.add_argument('--port', type=int, help='Override the local loopback listening port')
    parser.add_argument('--control-upstream', help='Separate loopback SSH transport for control')
    parser.add_argument('--rgbd-upstream', help='Optional raw RGB-D exporter over a separate loopback SSH forward')
    parser.add_argument('--flower-weights', help='Local YOLO tomato flower weights for RGB-D processing')
    parser.add_argument('--detector-device', default='cpu', help='Explicit Ultralytics device (default: cpu)')
    parser.add_argument('--recording-dir', default='~/go2-recordings', help='Robot-local recording directory (sensor mode only)')
    args = parser.parse_args()
    config = load_config(args.config)
    if args.port is not None:
        if not 1 <= args.port <= 65535:
            parser.error('--port must be 1..65535')
        config['port'] = args.port
    desktop = None
    if args.control_upstream:
        from .desktop import validate_upstream
        if not args.desktop_upstream or not args.control:
            parser.error('--control-upstream requires --desktop-upstream and --control')
        try:
            validate_upstream(args.control_upstream)
            if urlsplit(args.control_upstream).port == config['port']:
                raise ValueError('Control upstream must use a different port')
        except ValueError as exc:
            parser.error(str(exc))
    if args.rgbd_upstream and (not args.desktop_upstream or not args.flower_weights):
        parser.error('--rgbd-upstream requires --desktop-upstream and --flower-weights')
    if args.desktop_upstream:
        try:
            from PIL import Image  # Verify the optional desktop dependency before binding.
            desktop = DesktopBridge(args.desktop_upstream)
            if urlsplit(desktop.upstream).port == config['port']:
                parser.error('Desktop upstream must use a different port')
        except (ImportError, ValueError) as exc:
            parser.error(str(exc))
        if args.rgbd_upstream:
            from .desktop import validate_upstream
            from .processor import FlowerDetector, RgbdProcessor
            validate_upstream(args.rgbd_upstream)
            if urlsplit(args.rgbd_upstream).port == config['port']:
                parser.error('RGB-D upstream must use a different port')
            desktop.processor = RgbdProcessor(args.rgbd_upstream,
                                               FlowerDetector(args.flower_weights, args.detector_device))
    # IPv4 loopback is the supported deployment path for this initial scaffold.
    if config['bind'] == '::1':
        import socket
        class Server(ThreadingHTTPServer):
            address_family = socket.AF_INET6
    else:
        Server = ThreadingHTTPServer
    sensors = SensorBridge(enabled=True) if args.sensors else None
    frames = LatestFrames() if args.sensors else None
    from .recording import Recorder
    from .rosbag import BagManager
    bags = BagManager(args.recording_dir) if args.sensors else None
    recording_frames = LatestFrames() if args.sensors else None
    recorder = Recorder(args.recording_dir, recording_frames, sensors) if args.sensors else None
    control = output = None
    if args.control:
        from .control import MotionLease, ControlRelay, RosVelocity
        if desktop:
            control = ControlRelay(args.control_upstream or args.desktop_upstream)
        else:
            output = RosVelocity() if args.control == 'live' else None
            control = MotionLease(output or (lambda velocity: None), mode=args.control)
    with Server((config['bind'], config['port']), handler_for(config, sensors, desktop, control, frames, recorder, bags)) as server:
        print('Go2 viewer: http://%s:%s (%s)' %
              (config['bind'], config['port'], 'control relay' if desktop and control else args.control or 'read-only'), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if bags:
                bags.close()
            if recorder:
                recorder.close()
                recording_frames.close()
            if frames:
                frames.close()
            if control:
                control.close()
            if output:
                output.close()
            if sensors:
                sensors.close()
            if desktop:
                desktop.close()


if __name__ == '__main__':
    main()
