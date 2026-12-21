import http.client
import json
import tempfile
import threading
import socket
import contextlib
import io
import unittest
from unittest.mock import Mock
import urllib.error
import urllib.request
from pathlib import Path
from http.server import ThreadingHTTPServer

from go2_remote.server import load_config, handler_for


class ServerTests(unittest.TestCase):
    def test_arm_link_redirects_without_enabling_remote_control(self):
        with self.client.open(self.base + '/') as response:
            self.assertIn(b'href="/arm"', response.read())
        with contextlib.closing(http.client.HTTPConnection(*self.server.server_address, timeout=3)) as client:
            client.request('GET', '/arm')
            with client.getresponse() as response:
                self.assertEqual(response.status, 302)
                self.assertEqual(response.getheader('Location'), 'http://127.0.0.1:8096/arm')
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.client.open(self.base + '/api/arm/jog', data=b'{}')
        self.assertEqual(err.exception.code, 403)

    def test_arm_browser_disconnect_before_request(self):
        cls = handler_for(load_config(), arm=object())
        for exc in (ConnectionResetError(), TimeoutError()):
            handler = cls.__new__(cls)
            handler.rfile = Mock()
            handler.rfile.readline.side_effect = exc
            handler.log_message = Mock()
            handler.raw_requestline = b'GET /arm HTTP/1.1\r\n'
            handler.handle_one_request()
            self.assertTrue(handler.close_connection)
            handler.log_message.assert_not_called()

    def test_idle_connection_times_out_before_path_without_traceback(self):
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            with socket.create_connection(self.server.server_address,timeout=4) as connection:
                self.assertEqual(connection.recv(1),b'')
        self.assertNotIn('Traceback',errors.getvalue())
        self.assertIn('Request timed out',errors.getvalue())

    def setUp(self):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), handler_for(load_config()))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = 'http://127.0.0.1:%d' % self.server.server_port
        self.client = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def test_app_health_does_not_claim_sensor_health(self):
        with self.client.open(self.base + '/api/status') as response:
            data = json.load(response)
        self.assertFalse(data['control_enabled'])
        self.assertEqual(data['sensors']['odometry'], 'unknown')

    def test_commands_rejected(self):
        req = urllib.request.Request(self.base + '/api/control', data=b'{"vx":1}')
        with self.assertRaises(urllib.error.HTTPError) as result:
            self.client.open(req)
        self.assertEqual(result.exception.code, 403)
        self.assertEqual(json.load(result.exception)['error'], 'control_disabled')

    def test_front_and_realsense_have_separate_origins(self):
        with self.client.open(self.base + '/api/config') as response:
            data = json.load(response)
        self.assertEqual(data['front_origin'], 'http://127.0.0.1:8080')
        self.assertEqual(data['stream_origin'], 'http://127.0.0.1:8086')

    def test_static_files_and_no_path_traversal(self):
        for path in ('/', '/architecture', '/app.js', '/style.css', '/cloud.js', '/receiver.js'):
            with self.client.open(self.base + path) as response:
                self.assertEqual(response.status, 200)
        with self.assertRaises(urllib.error.HTTPError) as result:
            self.client.open(self.base + '/../config.local.json')
        self.assertEqual(result.exception.code, 404)

    def test_sensor_endpoints_validate_and_require_explicit_enable(self):
        for path, status in (('/api/cloud?source=unknown',400),
                             ('/api/cloud?limit=99999999',400),
                             ('/api/frame?source=http://example.com',400),
                             ('/api/frame?quality=bad',400),
                             ('/api/frame?source=front',503),
                             ('/api/cloud?source=external-lidar',503)):
            with self.assertRaises(urllib.error.HTTPError) as result:
                self.client.open(self.base+path)
            self.assertEqual(result.exception.code,status)

    def test_config_rejects_public_bind_and_embedded_password(self):
        for data in ({'bind': '0.0.0.0'}, {'stream_origin': 'http://user:secret@localhost'},
                     {'front_origin': 'javascript:alert(1)'},
                     {'front_origin': 'http://user:secret@localhost'}):
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / 'config.json'
                path.write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    load_config(path)


if __name__ == '__main__':
    unittest.main()
