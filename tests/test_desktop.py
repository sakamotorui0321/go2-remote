import io
import json
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

try:
    from PIL import Image
except ImportError:
    Image = None

from go2_remote.desktop import DesktopBridge, UpstreamUnavailable, validate_upstream
from go2_remote.server import handler_for, load_config


@contextmanager
def serve(handler):
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield 'http://127.0.0.1:%s' % server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@unittest.skipIf(Image is None, 'Desktop tests require requirements-desktop.txt')
class DesktopTests(unittest.TestCase):
    def test_health_accepts_enabled_control_without_calling_it(self):
        bridge = DesktopBridge('http://127.0.0.1:19090')
        for enabled in (False, True):
            payload = json.dumps(dict(app='go2-remote', control_enabled=enabled)).encode()
            with patch.object(bridge, '_read', return_value=(payload, 0)):
                self.assertTrue(bridge.status()['reachable'])
        with patch.object(bridge, '_read', return_value=(b'{"app":"go2-remote","control_enabled":"true"}', 0)):
            self.assertFalse(bridge.status()['reachable'])

    def setUp(self):
        image = io.BytesIO()
        Image.new('RGB', (1280, 720), (30, 80, 120)).save(image, 'JPEG')
        self.jpeg = image.getvalue()
        self.paths = []
        self.fail = False
        self.redirect = False
        self.cloud = dict(source='external-lidar', state='fresh', age_seconds=0.05,
                          frame='unilidar_lidar', points=[[1, 2, i/1000] for i in range(3000)])
        owner = self

        class Source(BaseHTTPRequestHandler):
            def do_GET(self):
                owner.paths.append(self.path)
                if owner.fail:
                    self.send_error(503)
                    return
                if owner.redirect:
                    self.send_response(302)
                    self.send_header('Location', '/must-not-follow')
                    self.end_headers()
                    return
                if self.path.startswith('/api/frame'):
                    kind, body = 'image/jpeg', owner.jpeg
                elif self.path.startswith('/api/cloud'):
                    kind, body = 'application/json', json.dumps(owner.cloud).encode()
                else:
                    kind, body = 'application/json', b'{"app":"go2-remote","control_enabled":false}'
                self.send_response(200)
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        self.context = serve(Source)
        self.bridge = DesktopBridge(self.context.__enter__())

    def tearDown(self):
        self.context.__exit__(None, None, None)

    def test_body_cloud_preserves_actual_topic_and_rejects_wrong_sensor(self):
        self.cloud.update(source='body-lidar', topic='/utlidar/cloud_deskewed')
        self.assertEqual(self.bridge.get_cloud('body-lidar', 100)['topic'], '/utlidar/cloud_deskewed')
        self.cloud['topic'] = '/unilidar/cloud'
        with self.assertRaises(UpstreamUnavailable):
            self.bridge.get_cloud('body-lidar', 100)

    def test_only_explicit_loopback_origins(self):
        for url in ('https://127.0.0.1:8090', 'http://localhost:8090',
                    'http://100.1.2.3:8090', 'http://127.0.0.1:8090/api',
                    'http://user:password@127.0.0.1:8090', 'http://127.0.0.1:8090?x=1',
                    'http://127.0.0.1', 'http://[::1]:99999'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_upstream(url)
        self.assertEqual(validate_upstream('http://[::1]:18090/'), 'http://[::1]:18090')

    def test_desktop_resizes_original_jpeg_and_original_preserves_bytes(self):
        for quality, size in (('low', (480, 270)), ('balanced', (800, 450))):
            body = self.bridge.get_frame('front', quality)
            with Image.open(io.BytesIO(body)) as frame:
                self.assertEqual(frame.size, size)
        self.assertEqual(self.bridge.get_frame('front', 'original'), self.jpeg)
        self.assertTrue(all('quality=original' in path for path in self.paths))

    def test_failed_source_never_returns_previous_frame_and_recovers(self):
        self.bridge.get_frame('rgb', 'low')
        self.fail = True
        with self.assertRaises(UpstreamUnavailable):
            self.bridge.get_frame('rgb', 'low')
        self.assertFalse(self.bridge.status()['reachable'])
        self.fail = False
        self.assertTrue(self.bridge.status()['reachable'])
        self.assertTrue(self.bridge.get_frame('rgb', 'low'))

    def test_point_limit_runs_on_desktop_and_preserves_source_frame(self):
        result = self.bridge.get_cloud('external-lidar', 1000)
        self.assertEqual(len(result['points']), 1000)
        self.assertEqual(result['frame'], 'unilidar_lidar')
        self.assertEqual(result['state'], 'fresh')
        self.assertGreaterEqual(result['age_seconds'], 0.05)
        self.assertIn('limit=6000', self.paths[-1])

    def test_network_time_can_expire_a_cloud(self):
        with patch.object(self.bridge, '_read', return_value=(json.dumps(self.cloud).encode(), 2.1)):
            result = self.bridge.get_cloud('external-lidar', 1000)
        self.assertEqual(result['state'], 'stale')
        self.assertEqual(result['points'], [])

    def test_invalid_clouds_fail_closed(self):
        for change in ({'age_seconds': None}, {'age_seconds': float('nan')},
                       {'age_seconds': -1}, {'state': 'bogus'}, {'source': 'body-lidar'},
                       {'points': [[float('inf'), 0, 0]]}, {'points': [[True, 0, 0]]},
                       {'points': [[1, 2]]}, {'points': [[0, 0, 0]] * 6001}):
            with self.subTest(change=list(change)):
                body = json.dumps(dict(self.cloud, **change)).encode()
                with patch.object(self.bridge, '_read', return_value=(body, 0.1)):
                    with self.assertRaises(UpstreamUnavailable):
                        self.bridge.get_cloud('external-lidar', 1000)

    def test_waiting_and_stale_clouds_hide_points(self):
        for state in ('waiting', 'unavailable', 'stale'):
            self.cloud['state'] = state
            self.assertEqual(self.bridge.get_cloud('external-lidar', 100)['points'], [])

    def test_redirects_are_not_followed(self):
        self.redirect = True
        with self.assertRaises(UpstreamUnavailable):
            self.bridge.get_frame('front', 'original')
        self.assertEqual(len(self.paths), 1)

    def test_response_size_and_jpeg_validity(self):
        with self.assertRaises(UpstreamUnavailable):
            self.bridge._read('/api/frame', 10, 'image/jpeg')
        self.jpeg = b'not a JPEG'
        with self.assertRaises(UpstreamUnavailable):
            self.bridge.get_frame('front', 'original')

    def test_reader_limit_is_bounded_and_released_on_failure(self):
        self.bridge.slots.acquire()
        self.bridge.slots.acquire()
        with self.assertRaises(UpstreamUnavailable):
            self.bridge.get_frame('front', 'low')
        self.bridge.slots.release()
        self.bridge.slots.release()
        self.jpeg = b'bad'
        for _ in range(3):
            with self.assertRaises(UpstreamUnavailable):
                self.bridge.get_frame('front', 'low')
        self.assertTrue(self.bridge.status()['reachable'])

    def test_desktop_http_integration_and_control_rejection(self):
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with serve(handler_for(load_config(), desktop=self.bridge)) as base:
            with client.open(base + '/api/config') as response:
                config = json.load(response)
            self.assertEqual(config['deployment'], 'desktop')
            self.assertTrue(config['sensor_bridge'])
            with client.open(base + '/api/frame?source=depth&quality=low') as response:
                with Image.open(io.BytesIO(response.read())) as frame:
                    self.assertEqual(frame.width, 480)
            request = urllib.request.Request(base + '/api/control', data=b'{"vx":1}')
            with self.assertRaises(urllib.error.HTTPError) as error:
                client.open(request)
            self.assertEqual(error.exception.code, 403)
            self.fail = True
            with client.open(base + '/api/status') as response:
                self.assertFalse(json.load(response)['upstream']['reachable'])
            with self.assertRaises(urllib.error.HTTPError) as error:
                client.open(base + '/api/frame?source=depth')
            self.assertEqual(error.exception.code, 502)


if __name__ == '__main__':
    unittest.main()
