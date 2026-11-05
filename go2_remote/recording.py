"""Robot-local, bounded-rate recordings of the existing viewer feeds."""
from concurrent.futures import ThreadPoolExecutor
import json
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from .desktop import DesktopBridge
from .rgbd_wire import MAX_HEADER, MAX_RAW, unpack

SOURCES = ('front', 'rgb', 'depth', 'external-lidar', 'body-lidar', 'rgbd')


class Recorder:
    def __init__(self, root, frames, sensors, reserve_bytes=1024**3):
        self.raw_client = DesktopBridge('http://127.0.0.1:8093', timeout=2)
        self.root = Path(root).expanduser()
        self.frames, self.sensors = frames, sensors
        self.reserve_bytes = reserve_bytes
        self.lock = threading.RLock()
        self.event = threading.Event()
        self.thread = None
        self.current = None

    def status(self):
        with self.lock:
            return json.loads(json.dumps({'available': True, 'root': str(self.root),
                                         'session': self.current}))

    def command(self, data):
        with self.lock:
            action = data.get('action')
            if action == 'stop':
                self._stop()
            elif action in ('start', 'restart'):
                sources = data.get('sources', list(SOURCES))
                if (not isinstance(sources, list) or not sources or
                        any(s not in SOURCES for s in sources) or len(set(sources)) != len(sources)):
                    raise ValueError('invalid_recording_sources')
                if self.thread and self.thread.is_alive():
                    if action == 'start':
                        return self.status()  # Retries never create duplicate sessions.
                    self._stop()
                self.root.mkdir(parents=True, exist_ok=True)
                if shutil.disk_usage(self.root).free < self.reserve_bytes:
                    raise ValueError('recording_disk_reserve_reached')
                name = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ_') + uuid4().hex[:8]
                self.folder = self.root / name
                self.folder.mkdir()
                self.rgbd_session = None
                self.current = {'id': name, 'state': 'recording', 'started_utc': self._utc(),
                                'sources': sources, 'counts': {s: 0 for s in sources},
                                'errors': {}, 'fps_max': 4,
                                'format': 'MJPEG video + timestamps; sampled XYZ JSONL (6000 points max)',
                                'note': 'RGB includes upstream YOLO overlay; depth is pseudocolor, not metric depth. Receipt times are not exposure times.'}
                if 'rgbd' in sources:
                    self.current['format'] += '; rgbd lossless BGR8 + aligned Z16 NPZ; full finite XYZ per saved L2 scan'
                    self.current['note'] += ' rgbd.jsonl indexes pre-overlay frames and device timestamps.'
                try:
                    self._save()
                except OSError as exc:
                    self.current['state'] = 'error'
                    self.current['errors']['writer'] = str(exc)
                    raise
                self.event.clear()
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()
            else:
                raise ValueError('invalid_recording_action')
            return self.status()

    @staticmethod
    def _utc():
        return datetime.now(timezone.utc).isoformat()

    def _save(self):
        temp = self.folder / 'manifest.tmp'
        temp.write_text(json.dumps(self.current, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(self.folder / 'manifest.json')

    def _stop(self):
        self.event.set()
        if self.thread:
            self.thread.join(timeout=10)
            if self.thread.is_alive():
                raise RuntimeError('recording_stop_pending')

    def _run(self):
        # Only this thread writes session data. Commands wait for it before rotation.
        seen = {}
        last_save = 0
        pool = ThreadPoolExecutor(max_workers=5)
        try:
            while not self.event.is_set():
                tick = time.monotonic()
                if shutil.disk_usage(self.root).free < self.reserve_bytes:
                    self.current['errors']['storage'] = 'disk_reserve_reached'
                    self.current['state'] = 'error'
                    break
                futures = {source: pool.submit(self._sample, source)
                           for source in self.current['sources']}
                for source, future in futures.items():
                    try:
                        sample = future.result()
                    except (OSError, ValueError, RuntimeError) as exc:
                        self.current['errors'][source] = str(exc)
                        continue
                    if source == 'rgbd':
                        import numpy as np
                        meta, arrays, calibration = sample
                        key = (meta['session'], meta['sequence'])
                        if seen.get(source) == key:
                            continue
                        if calibration is not None:
                            cal_meta, rays = calibration
                            prefix = 'intrinsics-' + meta['session']
                            np.save(self.folder / (prefix + '.npy'), rays['rays'])
                            (self.folder / (prefix + '.json')).write_text(json.dumps(cal_meta))
                            self.rgbd_session = meta['session']
                        filename = 'rgbd-%08d.npz' % self.current['counts'][source]
                        np.savez_compressed(self.folder / filename, color=arrays['color'], depth=arrays['depth'])
                        seen[source] = key
                        row = dict(meta, file=filename)
                    elif source.endswith('lidar'):
                        if seen.get(source) == sample.get('sequence'):
                            continue
                        seen[source] = sample.get('sequence')
                        row = sample
                    else:
                        jpeg, meta = sample
                        filename = source + '_' + self.current['id'] + '.mjpeg'
                        with (self.folder / filename).open('ab') as video:
                            offset = video.tell()
                            video.write(jpeg)
                        row = {'saved_utc': self._utc(), 'file': filename, 'offset': offset,
                               'bytes': len(jpeg), 'metadata': meta}
                    with (self.folder / (source + '.jsonl')).open('a', encoding='utf-8') as output:
                        output.write(json.dumps(row) + '\n')
                    self.current['counts'][source] += 1
                    self.current['errors'].pop(source, None)
                if time.monotonic() - last_save >= 1:
                    self._save()
                    last_save = time.monotonic()
                self.event.wait(max(0, .25 - (time.monotonic() - tick)))
        except Exception as exc:
            self.current['state'] = 'error'
            self.current['errors']['writer'] = str(exc)
        finally:
            pool.shutdown(wait=True)
            if self.current['state'] != 'error':
                self.current['state'] = 'stopped'
            self.current['ended_utc'] = self._utc()
            try:
                self._save()
            except OSError as exc:
                self.current['errors']['manifest'] = str(exc)

    def _packet(self, name):
        body, _ = self.raw_client._read('/api/' + name, MAX_RAW + MAX_HEADER + 65536,
                                        'application/octet-stream')
        return unpack(body)

    def _sample(self, source):
        if source == 'rgbd':
            import re
            meta, arrays = self._packet('rgbd')
            session = meta.get('session', '')
            if not re.fullmatch('[0-9a-f]{32}', session):
                raise ValueError('Invalid RGB-D session')
            calibration = None
            if self.rgbd_session != session:
                calibration = self._packet('calibration')
                if calibration[0].get('session') != session or calibration[0].get('aligned_to') != 'color':
                    raise ValueError('Missing matching RGB-aligned calibration')
            return meta, arrays, calibration
        if source.endswith('lidar'):
            full = source == 'external-lidar' and 'rgbd' in self.current['sources']
            cloud = self.sensors.get_cloud(source, None if full else 6000)
            if cloud['state'] != 'fresh':
                raise RuntimeError(cloud.get('error') or cloud['state'])
            return dict(cloud, saved_utc=self._utc())
        meta = {}
        return self.frames.get(source, 'original', meta), meta

    def close(self):
        with self.lock:
            self._stop()
