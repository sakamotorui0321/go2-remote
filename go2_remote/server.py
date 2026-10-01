"""Standard-library viewer shell for the existing Go2 MJPEG service.

No ROS dependency, robot command publisher, service restart, or camera access.
The browser connects to the configured stream origin directly.
"""
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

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


def handler_for(config):
    class Handler(BaseHTTPRequestHandler):
        def send_bytes(self, status, body, kind):
            self.send_response(status)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'DENY')
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, status, value):
            self.send_bytes(status, json.dumps(value).encode(), 'application/json')

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == '/api/status':
                self.send_json(200, {
                    'app': 'go2-remote', 'mode': 'read-only',
                    'control_enabled': False,
                    'sensors': {'front': 'unknown', 'realsense': 'unknown',
                                'lidar': 'not-integrated', 'odometry': 'unknown'},
                    'note': 'App health does not prove sensor freshness',
                })
                return
            if path == '/api/config':
                self.send_json(200, {key: config[key] for key in
                                     ('stream_origin', 'front_origin')})
                return
            files = {'/': ('index.html', 'text/html; charset=utf-8'),
                     '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                     '/style.css': ('style.css', 'text/css; charset=utf-8')}
            if path not in files:
                self.send_json(404, {'error': 'not_found'})
                return
            name, kind = files[path]
            self.send_bytes(200, (WEB / name).read_bytes(), kind)

        def do_POST(self):
            # Deliberately no actuation backend, even if a client bypasses UI.
            self.send_json(403, {'error': 'control_disabled',
                                 'message': 'Robot control is not implemented'})

    return Handler


def main():
    parser = argparse.ArgumentParser(description='Go2 read-only viewer scaffold')
    parser.add_argument('--config', help='Path to a local JSON configuration')
    args = parser.parse_args()
    config = load_config(args.config)
    # IPv4 loopback is the supported deployment path for this initial scaffold.
    if config['bind'] == '::1':
        import socket
        class Server(ThreadingHTTPServer):
            address_family = socket.AF_INET6
    else:
        Server = ThreadingHTTPServer
    with Server((config['bind'], config['port']), handler_for(config)) as server:
        print('Go2 viewer: http://%s:%s (read-only)' %
              (config['bind'], config['port']), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
