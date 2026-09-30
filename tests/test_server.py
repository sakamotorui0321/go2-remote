import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from http.server import ThreadingHTTPServer

from go2_remote.server import load_config, handler_for


class ServerTests(unittest.TestCase):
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

    def test_static_files_and_no_path_traversal(self):
        for path in ('/', '/app.js', '/style.css'):
            with self.client.open(self.base + path) as response:
                self.assertEqual(response.status, 200)
        with self.assertRaises(urllib.error.HTTPError) as result:
            self.client.open(self.base + '/../config.local.json')
        self.assertEqual(result.exception.code, 404)

    def test_config_rejects_public_bind_and_embedded_password(self):
        for data in ({'bind': '0.0.0.0'}, {'stream_origin': 'http://user:secret@localhost'}):
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / 'config.json'
                path.write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    load_config(path)


if __name__ == '__main__':
    unittest.main()
