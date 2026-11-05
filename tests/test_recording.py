import json
import tempfile
import time
import unittest
import threading
import urllib.request
import urllib.error
from pathlib import Path
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from go2_remote.recording import Recorder
from go2_remote.server import handler_for, load_config


class Frames:
    def get(self, source, quality, metadata):
        if source == 'depth':
            raise RuntimeError('camera disconnected')
        return b'\xff\xd8test\xff\xd9'


class Sensors:
    def get_cloud(self, source, limit):
        return {'state': 'fresh', 'points': [[1, 2, 3]], 'sequence': 1}


class RecordingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.recorder = Recorder(self.temp.name, Frames(), Sensors(), reserve_bytes=0)

    def tearDown(self):
        self.recorder.close()
        self.temp.cleanup()

    def wait_samples(self):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            session = self.recorder.status()['session']
            if session['counts'].get('front', 0) and session['errors'].get('depth'):
                return
            time.sleep(.02)
        self.fail('recording did not produce samples')

    def test_record_rotate_and_preserve_old_files(self):
        first = self.recorder.command({'action': 'start'})['session']['id']
        self.wait_samples()
        self.assertIn('rgbd', self.recorder.status()['session']['sources'])
        self.assertEqual(self.recorder.command({'action': 'start'})['session']['id'], first)
        self.recorder.command({'action': 'stop'})
        folder = Path(self.temp.name) / first
        manifest = json.loads((folder / 'manifest.json').read_text())
        self.assertEqual(manifest['state'], 'stopped')
        self.assertEqual(manifest['counts']['external-lidar'], 1)
        self.assertIn('depth', manifest['errors'])
        row = json.loads((folder / 'front.jsonl').read_text().splitlines()[0])
        self.assertEqual((folder / row['file']).read_bytes()[row['offset']:row['offset']+row['bytes']], Frames().get('front', '', {}))
        before = (folder / row['file']).read_bytes()
        second = self.recorder.command({'action': 'restart', 'sources': ['rgb']})['session']['id']
        self.assertNotEqual(first, second)
        self.recorder.command({'action': 'stop'})
        self.assertEqual((folder / row['file']).read_bytes(), before)

    def test_metric_frames_are_lossless_and_deduplicated(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest('requires numpy')
        session = 'a'*32
        bgr = np.array([[[12,34,56]]],dtype=np.uint8)
        z16 = np.array([[3210]],dtype='<u2')
        def packet(name):
            if name == 'rgbd':
                return dict(session=session,sequence=7),dict(color=bgr,depth=z16)
            return dict(session=session,aligned_to='color'),dict(rays=np.zeros((1,1,2),dtype='<f4'))
        with patch.object(self.recorder,'_packet',side_effect=packet):
            state = self.recorder.command(dict(action='start',sources=['rgbd']))
            folder = Path(self.temp.name) / state['session']['id']
            deadline = time.monotonic()+3
            while not (folder/'rgbd.jsonl').exists() and time.monotonic()<deadline:
                time.sleep(.02)
            time.sleep(.3)
            self.recorder.command(dict(action='stop'))
        rows = (folder/'rgbd.jsonl').read_text().splitlines()
        self.assertEqual(len(rows),1)
        self.assertTrue((folder/('intrinsics-'+session+'.npy')).exists())
        with np.load(folder/json.loads(rows[0])['file']) as frame:
            np.testing.assert_array_equal(frame['color'],bgr)
            np.testing.assert_array_equal(frame['depth'],z16)

    def test_invalid_restart_keeps_current_recording(self):
        first = self.recorder.command({'action': 'start', 'sources': ['rgb']})['session']['id']
        for sources in ([], ['../../bad'], ['rgb', 'rgb'], 'rgb', [None]):
            with self.assertRaises(ValueError):
                self.recorder.command({'action': 'restart', 'sources': sources})
            self.assertEqual(self.recorder.status()['session']['id'], first)
            self.assertEqual(self.recorder.status()['session']['state'], 'recording')

    def test_disk_full_stops_without_deleting_data(self):
        self.recorder.command({'action': 'start'})
        self.wait_samples()
        with patch('go2_remote.recording.shutil.disk_usage') as usage:
            usage.return_value.free = -1
            self.recorder.thread.join(3)
        self.assertFalse(self.recorder.thread.is_alive())
        self.assertEqual(self.recorder.status()['session']['state'], 'error')
        self.assertEqual(self.recorder.status()['session']['errors']['storage'], 'disk_reserve_reached')

    def test_write_failure_is_reported(self):
        self.recorder.command({'action': 'start'})
        self.wait_samples()
        with patch.object(Path, 'open', side_effect=OSError('disk failed')):
            self.recorder.thread.join(3)
        self.assertFalse(self.recorder.thread.is_alive())
        self.assertEqual(self.recorder.status()['session']['state'], 'error')

    def test_recording_http_without_movement_and_origin_guard(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler_for(load_config(), recorder=self.recorder))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = 'http://127.0.0.1:%d' % server.server_port
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            headers = {'Content-Type': 'application/json', 'Origin': base, 'X-Go2-Control': '1'}
            request = urllib.request.Request(base + '/api/recording', data=b'{"action":"start","sources":["rgb"]}', headers=headers)
            with client.open(request) as response:
                self.assertEqual(json.load(response)['session']['state'], 'recording')
            request.headers['Origin'] = 'http://evil.example'
            with self.assertRaises(urllib.error.HTTPError) as error:
                client.open(request)
            self.assertEqual(error.exception.code, 403)
            with client.open(base + '/api/recording') as response:
                self.assertTrue(json.load(response)['available'])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
