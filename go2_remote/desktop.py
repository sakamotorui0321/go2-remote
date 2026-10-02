"""Read-only desktop processing of the existing Go2 sensor HTTP protocol.

The upstream is an explicitly configured loopback SSH forward. No ROS imports,
robot commands, camera ownership, redirect following, or environment proxies.
"""
import io
import http.client
import json
import math
import threading
import time
import urllib.request
from concurrent.futures import Future, TimeoutError as FutureTimeout
from urllib.parse import urlencode, urlsplit

from .frames import PATHS
from .sensors import TOPICS, BODY_TOPICS


class UpstreamUnavailable(RuntimeError):
    pass


def validate_upstream(value):
    try:
        origin = urlsplit(value)
        if (origin.scheme != 'http' or origin.hostname not in ('127.0.0.1', '::1')
                or not origin.port or origin.username or origin.password
                or origin.query or origin.fragment or origin.path not in ('', '/')):
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise ValueError('Desktop upstream must be a loopback HTTP origin with a port')
    return value.rstrip('/')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def resize_jpeg(jpeg, quality):
    from PIL import Image
    try:
        with Image.open(io.BytesIO(jpeg)) as frame:
            if frame.format != 'JPEG' or frame.width * frame.height > 16000000:
                raise ValueError('Invalid or oversized JPEG')
            frame.load()
            if quality == 'original':
                return jpeg
            width, level = {'low': (480, 50), 'balanced': (800, 70)}[quality]
            frame = frame.convert('RGB')
            if frame.width > width:
                frame = frame.resize((width, max(1, round(frame.height * width / frame.width))),
                                     Image.Resampling.BILINEAR)
            output = io.BytesIO()
            frame.save(output, format='JPEG', quality=level)
            return output.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise UpstreamUnavailable('invalid_upstream_jpeg') from exc


class DesktopBridge:
    def __init__(self, upstream, timeout=3.5):
        self.processor = None
        self.upstream = validate_upstream(upstream)
        self.timeout = timeout
        self.client = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(2)
        self.last_success = None
        self.last_failure = None
        self.input_bytes = 0
        self.output_bytes = 0
        self.pending_lock = threading.Lock()
        self.pending_frames = {}

    def _read(self, path, max_bytes, kind, metadata=None):
        start = time.monotonic()
        try:
            with self.client.open(self.upstream + path, timeout=min(1.0, self.timeout)) as response:
                if response.headers.get_content_type() != kind:
                    raise ValueError('Unexpected content type')
                length = response.headers.get('Content-Length')
                if length is not None and not 0 <= int(length) <= max_bytes:
                    raise ValueError('Response too large')
                chunks, size = [], 0
                while True:
                    if time.monotonic() - start >= self.timeout:
                        raise TimeoutError('Upstream deadline')
                    chunk = response.read1(min(65536, max_bytes + 1 - size))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > max_bytes:
                        raise ValueError('Response too large')
                if time.monotonic() - start >= self.timeout:
                    raise TimeoutError('Upstream deadline')
                if length is not None and size != int(length):
                    raise ValueError('Incomplete response')
                if metadata is not None:
                    age = response.headers.get('X-Go2-Frame-Age-Ms')
                    if age is not None:
                        age = float(age) + (time.monotonic() - start) * 1000
                        if not math.isfinite(age) or not 0 <= age < 1500:
                            raise ValueError('Expired frame')
                        metadata['X-Go2-Frame-Age-Ms'] = '%.1f' % age
                    original_size = response.headers.get('X-Go2-Source-Bytes')
                    if original_size is not None and 0 < int(original_size) <= max_bytes:
                        metadata['X-Go2-Source-Bytes'] = str(int(original_size))
            with self.lock:
                self.input_bytes += size
            return b''.join(chunks), time.monotonic() - start
        except (OSError, ValueError, http.client.HTTPException) as exc:
            raise UpstreamUnavailable('upstream_unavailable') from exc

    def _success(self, output_bytes=0):
        with self.lock:
            self.last_success = time.monotonic()
            self.output_bytes += output_bytes

    def _failure(self):
        with self.lock:
            self.last_failure = time.monotonic()

    def _acquire(self):
        if not self.slots.acquire(blocking=False):
            raise UpstreamUnavailable('desktop_reader_busy')

    def get_frame(self, source, quality, metadata=None):
        # Simultaneous viewers share one in-flight request. No completed-frame
        # cache: a failed/disconnected upstream must not replay an older frame.
        key = (source, quality)
        with self.pending_lock:
            future = self.pending_frames.get(key)
            owner = future is None
            if owner:
                future = Future()
                self.pending_frames[key] = future
        if owner:
            try:
                headers = {}
                body = self._get_frame(source, quality, headers)
                future.set_result((body, headers))
            except Exception as exc:
                future.set_exception(exc)
            finally:
                with self.pending_lock:
                    del self.pending_frames[key]
        try:
            body, headers = future.result(timeout=self.timeout)
        except FutureTimeout as exc:
            raise UpstreamUnavailable('shared_frame_deadline') from exc
        if metadata is not None:
            metadata.update(headers)
        return body

    def _get_frame(self, source, quality, metadata=None):
        if source not in PATHS or quality not in ('low', 'balanced', 'original'):
            raise ValueError('Invalid frame parameters')
        if self.processor:
            if source in self.processor.SOURCES:
                return self.processor.request_frame(source, quality)
            if source == 'all':
                raise UpstreamUnavailable('legacy_mosaic_disabled_in_processing_mode')
        self._acquire()
        try:
            body, _ = self._read('/api/frame?' + urlencode({'source': source, 'quality': quality}),
                                 8 * 1024 * 1024, 'image/jpeg', metadata)
            # Compress before crossing the robot's Wi-Fi. Validate without
            # decoding/re-encoding an already compressed image on the PC.
            from PIL import Image
            try:
                with Image.open(io.BytesIO(body)) as frame:
                    if frame.format != 'JPEG' or frame.width * frame.height > 16000000:
                        raise ValueError('Invalid or oversized JPEG')
                    frame.verify()
                if not body.endswith(b'\xff\xd9'):
                    raise ValueError('Incomplete JPEG')
            except (OSError, ValueError, Image.DecompressionBombError) as exc:
                raise UpstreamUnavailable('invalid_upstream_jpeg') from exc
            output = body
            self._success(len(output))
            return output
        except UpstreamUnavailable:
            self._failure()
            raise
        finally:
            self.slots.release()

    def get_cloud(self, source, limit):
        if source not in TOPICS or not 100 <= limit <= 6000:
            raise ValueError('Invalid cloud parameters')
        self._acquire()
        try:
            body, elapsed = self._read('/api/cloud?' + urlencode({'source': source, 'limit': limit}),
                                      2 * 1024 * 1024, 'application/json')
            data = json.loads(body)
            if not isinstance(data, dict) or data.get('source') != source:
                raise ValueError('Invalid cloud source')
            state, age, points = data.get('state'), data.get('age_seconds'), data.get('points')
            if state not in ('fresh', 'stale', 'waiting', 'unavailable'):
                raise ValueError('Invalid cloud state')
            if age is not None and (type(age) not in (float, int) or not math.isfinite(age) or age < 0):
                raise ValueError('Invalid age')
            if state in ('fresh', 'stale') and age is None:
                raise ValueError('Missing cloud age')
            if not isinstance(points, list) or len(points) > 6000:
                raise ValueError('Invalid cloud points')
            for point in points:
                if (not isinstance(point, list) or len(point) != 3
                        or any(type(v) not in (int, float) or not math.isfinite(v) for v in point)):
                    raise ValueError('Invalid point')
            # Add the entire request duration conservatively; do not compare
            # wall clocks on separate machines or reset age at the desktop.
            age = age + elapsed if age is not None else None
            if state == 'fresh' and age >= 2:
                state = 'stale'
            step = max(1, math.ceil(len(points) / limit))
            result = {k: data[k] for k in ('frame', 'sequence', 'input_points', 'received_unix') if k in data}
            pose = data.get('pose')
            if pose is not None:
                if not isinstance(pose, dict) or pose.get('frame') not in ('odom', 'sport_odom') or pose.get('sync') != 'host_receive_time':
                    raise ValueError('Invalid cloud pose')
                for name, size in (('xyz',3), ('quaternion',4)):
                    values = pose.get(name)
                    if not isinstance(values,list) or len(values) != size or any(type(v) not in (int,float) or not math.isfinite(v) for v in values):
                        raise ValueError('Invalid cloud pose values')
                if not isinstance(pose.get('session'),str) or len(pose['session']) != 32:
                    raise ValueError('Invalid pose session')
                if type(pose.get('sample_gap')) not in (int,float) or not 0 < pose['sample_gap'] <= .1:
                    raise ValueError('Invalid pose gap')
                if not .99 < sum(v*v for v in pose['quaternion']) < 1.01:
                    raise ValueError('Invalid pose quaternion')
                result['pose'] = {k:pose[k] for k in ('xyz','quaternion','session','frame','sync','sample_gap')}
            topic = data.get('topic', TOPICS[source])
            allowed_topics = BODY_TOPICS if source == 'body-lidar' else (TOPICS[source],)
            if topic not in allowed_topics:
                raise ValueError('Unexpected cloud topic')
            result.update(source=source, topic=topic, bridge_enabled=True,
                          state=state, age_seconds=age,
                          points=points[::step] if state == 'fresh' else [],
                          error='upstream_sensor_unavailable' if data.get('error') else None)
            self._success(len(json.dumps(result).encode()))
            return result
        except (ValueError, TypeError, OverflowError, UpstreamUnavailable) as exc:
            self._failure()
            raise UpstreamUnavailable('upstream_cloud_unavailable') from exc
        finally:
            self.slots.release()

    def status(self):
        self._acquire()
        try:
            body, _ = self._read('/api/status', 16384, 'application/json')
            data = json.loads(body)
            if (not isinstance(data, dict) or data.get('app') != 'go2-remote'
                    or type(data.get('control_enabled')) is not bool):
                raise ValueError('Unexpected upstream')
            reachable = True
        except (ValueError, UpstreamUnavailable):
            reachable = False
        finally:
            self.slots.release()
        with self.lock:
            return {'reachable': reachable,
                    'last_data_age_seconds': (time.monotonic() - self.last_success
                                               if self.last_success is not None else None),
                    'input_bytes': self.input_bytes, 'output_bytes': self.output_bytes}

    def close(self):
        if self.processor:
            self.processor.close()
