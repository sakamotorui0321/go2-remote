"""Standard-library viewer shell for the existing Go2 MJPEG service.

No ROS dependency, robot command publisher, service restart, or camera access.
The browser connects to the configured stream origin directly.
"""
import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from .sensors import SensorBridge, TOPICS
from .frames import snapshot, PATHS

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


def handler_for(config, sensors=None):
    frame_slots = threading.BoundedSemaphore(2)
    class Handler(BaseHTTPRequestHandler):
        def send_bytes(self, status, body, kind):
            self.send_response(status)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'DENY')
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass  # The viewer may cancel a request when changing sources.

        def send_json(self, status, value):
            self.send_bytes(status, json.dumps(value).encode(), 'application/json')

        def do_GET(self):
            path = urlsplit(self.path).path
            query = parse_qs(urlsplit(self.path).query)
            if path == '/api/cloud':
                source = query.get('source', ['external-lidar'])[0]
                try:
                    limit = int(query.get('limit', ['2000'])[0])
                    if source not in TOPICS or not 100 <= limit <= 6000:
                        raise ValueError()
                except ValueError:
                    self.send_json(400, {'error': 'invalid_cloud_parameters'})
                    return
                if sensors is None:
                    self.send_json(503, {'error': 'sensor_bridge_disabled'})
                else:
                    self.send_json(200, sensors.get_cloud(source, limit))
                return
            if path == '/api/frame':
                source = query.get('source', ['front'])[0]
                quality = query.get('quality', ['balanced'])[0]
                if source not in PATHS or quality not in ('low', 'balanced', 'original'):
                    self.send_json(400, {'error': 'invalid_frame_parameters'})
                    return
                if sensors is None:
                    self.send_json(503, {'error': 'sensor_bridge_disabled'})
                    return
                if not frame_slots.acquire(blocking=False):
                    self.send_json(503, {'error': 'frame_reader_busy'})
                    return
                try:
                    self.send_bytes(200, snapshot(source, quality), 'image/jpeg')
                except (OSError, ValueError, RuntimeError):
                    self.send_json(502, {'error': 'upstream_frame_unavailable'})
                finally:
                    frame_slots.release()
                return
            if path == '/api/status':
                self.send_json(200, {
                    'app': 'go2-remote', 'mode': 'read-only',
                    'control_enabled': False,
                    'sensors': {'front': 'unknown', 'realsense': 'unknown',
                                'lidar': 'on-demand' if sensors else 'disabled', 'odometry': 'unknown'},
                    'note': 'App health does not prove sensor freshness',
                })
                return
            if path == '/api/config':
                result = {key: config[key] for key in ('stream_origin', 'front_origin')}
                result['sensor_bridge'] = sensors is not None
                self.send_json(200, result)
                return
            files = {'/': ('index.html', 'text/html; charset=utf-8'),
                     '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                     '/style.css': ('style.css', 'text/css; charset=utf-8'),
                     '/cloud.js': ('cloud.js', 'text/javascript; charset=utf-8'),
                     '/receiver.js': ('receiver.js', 'text/javascript; charset=utf-8')}
            if path not in files:
                self.send_json(404, {'error': 'not_found'})
                return
            name, kind = files[path]
            self.send_bytes(200, (WEB / name).read_bytes(), kind)

        def do_POST(self):
            # Deliberately no actuation backend, even if a client bypasses UI.
            self.send_json(403, {'error': 'control_disabled',
                                 'message': 'Robot control is not implemented'})

        def log_message(self, fmt, *args):
            if urlsplit(self.path).path not in ('/api/frame', '/api/cloud', '/api/status'):
                super().log_message(fmt, *args)

    return Handler


def main():
    parser = argparse.ArgumentParser(description='Go2 read-only viewer scaffold')
    parser.add_argument('--config', help='Path to a local JSON configuration')
    parser.add_argument('--sensors', action='store_true', help='Enable local MJPEG reads and read-only ROS point clouds')
    args = parser.parse_args()
    config = load_config(args.config)
    # IPv4 loopback is the supported deployment path for this initial scaffold.
    if config['bind'] == '::1':
        import socket
        class Server(ThreadingHTTPServer):
            address_family = socket.AF_INET6
    else:
        Server = ThreadingHTTPServer
    sensors = SensorBridge(enabled=True) if args.sensors else None
    with Server((config['bind'], config['port']), handler_for(config, sensors)) as server:
        print('Go2 viewer: http://%s:%s (read-only)' %
              (config['bind'], config['port']), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if sensors:
                sensors.close()


if __name__ == '__main__':
    main()
