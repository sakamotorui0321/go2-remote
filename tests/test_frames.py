import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from go2_remote.frames import LatestStream


class LatestFrameTests(unittest.TestCase):
    def test_latest_only_shared_connection_idle_stop_and_disconnect(self):
        owner = self
        self.connections, self.value, self.online = 0, 0, True
        class Source(BaseHTTPRequestHandler):
            def do_GET(self):
                owner.connections += 1
                self.send_response(200)
                self.end_headers()
                try:
                    while owner.online:
                        owner.value += 1
                        self.wfile.write(b'\xff\xd8' + str(owner.value).encode() + b'\xff\xd9')
                        self.wfile.flush()
                        time.sleep(.01)
                except (BrokenPipeError, ConnectionResetError):
                    pass
            def log_message(self, *_):
                pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Source)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        stream = LatestStream('http://127.0.0.1:%d/' % server.server_port, idle=.3)
        try:
            first = int(stream.get('original')[2:-2])
            time.sleep(.1)
            latest = int(stream.get('original')[2:-2])
            self.assertGreater(latest, first + 3)
            self.assertLessEqual(self.value - latest, 2)
            self.assertEqual(self.connections, 1)
            self.online = False
            time.sleep(.05)
            with self.assertRaises(RuntimeError):
                stream.get('original')
            stream.thread.join(timeout=1)
            self.assertTrue(stream.stopped)
        finally:
            self.online = False
            stream.close()
            server.shutdown()
            server.server_close()

    def test_timestamp_is_receipt_age_and_expired_frames_rejected(self):
        # Exercise age enforcement without a camera or robot.
        stream = LatestStream.__new__(LatestStream)
        stream.condition = threading.Condition()
        stream.encode_lock = threading.Lock()
        stream.jpeg = b'\xff\xd8test\xff\xd9'
        stream.received = time.monotonic() - .1
        stream.sequence, stream.cache, stream.stopped, stream.max_age = 1, {}, False, 1
        meta = {}
        self.assertEqual(stream.get('original', meta), stream.jpeg)
        self.assertGreaterEqual(float(meta['X-Go2-Frame-Age-Ms']), 100)
        stream.received -= 2
        stream.stopped = True
        with self.assertRaises(RuntimeError):
            stream.get('original')
