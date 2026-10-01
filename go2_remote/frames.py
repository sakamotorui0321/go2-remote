"""Bounded snapshot reads from existing loopback MJPEG services."""
import time
import threading
import urllib.request

PATHS = {'front': (8080, '/stream'), 'rgb': (8086, '/color'),
         'depth': (8086, '/depth'), 'all': (8086, '/all'),
         'map': (8086, '/map'), '3d': (8086, '/3d')}


def read_jpeg(stream, deadline):
    buffer = bytearray()
    while time.monotonic() < deadline:
        chunk = stream.read1(16384)
        if not chunk:
            raise ValueError('MJPEG stream ended before a complete JPEG')
        buffer.extend(chunk)
        start = buffer.find(b'\xff\xd8')
        end = buffer.find(b'\xff\xd9', max(0, start + 2))
        if start >= 0 and end >= 0:
            return bytes(buffer[start:end + 2])
        if len(buffer) > 8 * 1024 * 1024:
            raise ValueError('MJPEG frame exceeds size limit')
    raise TimeoutError('MJPEG frame deadline exceeded')


def snapshot(source, quality):
    port, path = PATHS[source]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open('http://127.0.0.1:%d%s' % (port, path), timeout=2) as stream:
        jpeg = read_jpeg(stream, time.monotonic() + 3)
    return convert_jpeg(jpeg, quality)


def convert_jpeg(jpeg, quality):
    # cv2 is already installed on the Go2. The UI server also works without it.
    if quality != 'original':
        try:
            import cv2
            import numpy as np
        except ImportError:
            raise RuntimeError('Quality conversion requires the existing Go2 OpenCV installation')
        frame = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            raise ValueError('Invalid JPEG from upstream')
        width, jpeg_quality = {'low': (480, 50), 'balanced': (800, 70)}[quality]
        if frame.shape[1] > width:
            frame = cv2.resize(frame, (width, max(1, round(frame.shape[0] * width / frame.shape[1]))))
        ok, encoded = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality])
        if not ok:
            raise ValueError('JPEG encoding failed')
        jpeg = encoded.tobytes()
    return jpeg


class LatestStream:
    """Drain one local MJPEG stream, retaining just its newest complete frame.

    This timestamp is local HTTP receipt, NOT the camera exposure timestamp.
    No camera devices are opened and no robot commands are sent.
    """
    def __init__(self, url, idle=2.0, max_age=1.0):
        self.url, self.idle, self.max_age = url, idle, max_age
        self.condition = threading.Condition()
        self.encode_lock = threading.Lock()
        self.last_request = time.monotonic()
        self.jpeg = None
        self.received = 0
        self.sequence = 0
        self.cache = {}
        self.stopped = False
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            while not self.stopped and time.monotonic() - self.last_request < self.idle:
                try:
                    with client.open(self.url, timeout=.75) as stream:
                        buffer = bytearray()
                        while not self.stopped and time.monotonic() - self.last_request < self.idle:
                            chunk = stream.read1(65536)
                            if not chunk:
                                raise OSError('MJPEG disconnected')
                            buffer.extend(chunk)
                            latest = None
                            while True:
                                start = buffer.find(b'\xff\xd8')
                                end = buffer.find(b'\xff\xd9', max(0, start + 2))
                                if start < 0 or end < 0:
                                    break
                                latest = bytes(buffer[start:end + 2])
                                del buffer[:end + 2]
                            if len(buffer) > 8 * 1024 * 1024 or (latest and len(latest) > 8 * 1024 * 1024):
                                raise ValueError('Oversized MJPEG')
                            if latest:
                                with self.condition:
                                    self.jpeg, self.received = latest, time.monotonic()
                                    self.sequence += 1
                                    self.cache.clear()
                                    self.condition.notify_all()
                except (OSError, ValueError):
                    with self.condition:
                        self.jpeg = None
                        self.cache.clear()
                        self.condition.wait(.15)
        finally:
            with self.condition:
                self.stopped = True
                self.jpeg = None
                self.condition.notify_all()

    def get(self, quality, metadata=None):
        deadline = time.monotonic() + 1.25
        with self.condition:
            self.last_request = time.monotonic()
            while not self.jpeg or time.monotonic() - self.received > self.max_age:
                remaining = deadline - time.monotonic()
                if self.stopped or remaining <= 0:
                    raise RuntimeError('No fresh MJPEG frame')
                self.condition.wait(remaining)
        with self.encode_lock:
            with self.condition:
                jpeg, received, sequence = self.jpeg, self.received, self.sequence
                cached = self.cache.get(quality)
            if not jpeg:
                raise RuntimeError('MJPEG disconnected')
            output = cached if cached is not None else convert_jpeg(jpeg, quality)
            with self.condition:
                if self.stopped or self.jpeg is None or time.monotonic() - received > self.max_age:
                    raise RuntimeError('MJPEG frame expired')
                if self.sequence == sequence:
                    self.cache[quality] = output
            if metadata is not None:
                metadata.update({'X-Go2-Frame-Age-Ms': '%.1f' % ((time.monotonic()-received)*1000),
                                 'X-Go2-Source-Bytes': str(len(jpeg))})
            return output

    def close(self):
        with self.condition:
            self.stopped = True
            self.condition.notify_all()
        self.thread.join(timeout=1)


class LatestFrames:
    def __init__(self):
        self.lock = threading.Lock()
        self.streams = {}

    def get(self, source, quality, metadata=None):
        with self.lock:
            self.streams = {key: value for key, value in self.streams.items() if not value.stopped}
            if source not in self.streams:
                if len(self.streams) >= 3:
                    raise RuntimeError('Too many active video sources')
                port, path = PATHS[source]
                self.streams[source] = LatestStream('http://127.0.0.1:%d%s' % (port, path))
            stream = self.streams[source]
        return stream.get(quality, metadata)

    def close(self):
        for stream in self.streams.values():
            stream.close()
