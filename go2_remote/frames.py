"""Bounded snapshot reads from existing loopback MJPEG services."""
import time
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
