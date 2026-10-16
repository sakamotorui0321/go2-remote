"""Managed sensor-only rosbag2 capture and isolated local replay (ROS 2 Foxy)."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import threading
from datetime import datetime, timezone
from uuid import uuid4

TOPICS = ('/unilidar/cloud', '/unilidar/imu', '/sportmodestate', '/tf', '/tf_static',
          '/camera/image/raw', '/utlidar/cloud', '/utlidar/cloud_deskewed')
ID = re.compile(r'^bag-[0-9]{8}T[0-9]{6}-[a-f0-9]{12}$')


def replay_environment():
    env = dict(os.environ)
    env.pop('CYCLONEDDS_URI', None)
    env['ROS_DOMAIN_ID'] = '77'
    env['ROS_LOCALHOST_ONLY'] = '1'
    # Foxy's CycloneDDS player crashed on the full camera/point-cloud bag.
    # Fast DDS completed the same split bag on the robot. Localhost isolation
    # is passed by rcl to the middleware; avoid inherited profile overrides.
    env.pop('FASTRTPS_DEFAULT_PROFILES_FILE', None)
    env.pop('FASTDDS_DEFAULT_PROFILES_FILE', None)
    env['RMW_IMPLEMENTATION'] = 'rmw_fastrtps_cpp'
    return env


class BagManager:
    def __init__(self, root, reserve_bytes=1024**3):
        self.root = Path(root).expanduser() / 'rosbags'
        self.reserve = reserve_bytes
        self.lock = threading.RLock()
        self.process = None
        self.current = None
        self.log = None
        self.closed = threading.Event()
        self.watcher = threading.Thread(target=self._watch, daemon=True)
        self.watcher.start()

    def _folder(self, name):
        if not isinstance(name, str) or not ID.fullmatch(name):
            raise ValueError('invalid_bag_id')
        folder = self.root / name
        if folder.is_symlink() or folder.resolve().parent != self.root.resolve():
            raise ValueError('invalid_bag_path')
        return folder

    def _save(self):
        folder = self._folder(self.current['id'])
        temp = folder / 'session.tmp'
        temp.write_text(json.dumps(self.current, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(folder / 'session.json')

    def _finish(self, error=None, requested=False):
        code = self.process.poll()
        if self.log:
            self.log.close()
            self.log = None
        normal = code == 0 or (requested and code in (-signal.SIGINT, 2, 130))
        self.current['state'] = 'stopped' if normal and not error else 'error'
        self.current['exit_code'] = code
        self.current['error'] = error or (None if normal else 'process_exit_%s_see_log' % code)
        if self.current['mode'] == 'record' and not (self._folder(self.current['id']) / 'data' / 'metadata.yaml').is_file():
            self.current.update(state='error', error=error or 'bag_metadata_missing')
        self.process = None
        self._save()

    def _stop(self, error=None):
        if not self.process:
            return
        if self.process.poll() is None:
            try:
                os.killpg(self.process.pid, signal.SIGINT)
            except ProcessLookupError:
                pass
            try:
                self.process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
                self.process.wait(timeout=3)
                error = 'forced_stop_bag_may_be_incomplete'
        self._finish(error, requested=True)

    def _watch(self):
        while not self.closed.wait(.5):
            with self.lock:
                try:
                    if self.process:
                        if self.process.poll() is not None:
                            self._finish()
                        elif self.current['mode'] == 'record' and shutil.disk_usage(self.root).free < self.reserve:
                            self._stop('disk_reserve_reached')
                except OSError as exc:
                    if self.current:
                        self.current['error'] = str(exc)

    def status(self):
        with self.lock:
            sessions = []
            if self.root.exists():
                for folder in sorted(self.root.glob('bag-*'), reverse=True)[:100]:
                    if not ID.fullmatch(folder.name) or folder.is_symlink():
                        continue
                    try:
                        row = json.loads((folder / 'session.json').read_text())
                        if row.get('state') in ('recording', 'playing') and not (self.process and self.current['id'] == folder.name):
                            row['state'] = 'interrupted'
                        row['playable'] = (folder / 'data' / 'metadata.yaml').is_file()
                        sessions.append(row)
                    except (OSError, ValueError):
                        continue
            return {'available': shutil.which('ros2') is not None, 'root': str(self.root),
                    'topics': TOPICS, 'session': dict(self.current) if self.current else None,
                    'bags': sessions, 'replay_domain': 77, 'replay_localhost_only': True}

    def inspect(self, name):
        folder = self._folder(name)
        if (folder / 'data').is_symlink():
            raise ValueError('invalid_bag_path')
        if not folder.is_dir():
            raise ValueError('bag_not_found')
        if self.process and self.current['id'] == name:
            raise ValueError('stop_bag_before_inspection')
        topics = {}
        first = last = None
        for db in sorted((folder / 'data').glob('*.db3')):
            if db.is_symlink():
                raise ValueError('invalid_bag_path')
            with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as con:
                for topic, kind, count in con.execute('SELECT t.name,t.type,count(m.id) FROM topics t LEFT JOIN messages m ON m.topic_id=t.id GROUP BY t.id'):
                    row = topics.setdefault(topic, {'topic': topic, 'type': kind, 'messages': 0})
                    row['messages'] += count
                a, b = con.execute('SELECT min(timestamp),max(timestamp) FROM messages').fetchone()
                if a is not None:
                    first = a if first is None else min(first, a)
                    last = b if last is None else max(last, b)
        return {'id': name, 'topics': list(topics.values()),
                'messages': sum(r['messages'] for r in topics.values()),
                'duration_seconds': (last - first) / 1e9 if first is not None else 0,
                'metadata_present': (folder / 'data' / 'metadata.yaml').is_file()}

    def command(self, data):
        with self.lock:
            action = data.get('action')
            if action == 'stop':
                self._stop()
                return self.status()
            if action == 'info':
                try:
                    return self.inspect(data.get('id'))
                except sqlite3.DatabaseError as exc:
                    raise ValueError('bag_database_corrupt') from exc
            if action not in ('record', 'play'):
                raise ValueError('invalid_bag_action')
            if self.process:
                raise ValueError('bag_busy_stop_first')
            ros2 = shutil.which('ros2')
            if not ros2:
                raise ValueError('rosbag2_not_installed')
            env = dict(os.environ)
            if action == 'record':
                topics = data.get('topics', list(TOPICS))
                if not isinstance(topics, list) or not topics or any(t not in TOPICS for t in topics) or len(set(topics)) != len(topics):
                    raise ValueError('invalid_sensor_topics')
                self.root.mkdir(parents=True, exist_ok=True)
                if shutil.disk_usage(self.root).free < self.reserve:
                    raise ValueError('disk_reserve_reached')
                name = 'bag-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S-') + uuid4().hex[:12]
                folder = self._folder(name)
                folder.mkdir()
                # Best-effort subscribers accept both reliable and sensor-data publishers.
                qos = folder / 'qos.yaml'
                qos.write_text(''.join(t + ':\n  history: keep_last\n  depth: 10\n  reliability: best_effort\n  durability: ' + ('transient_local' if t == '/tf_static' else 'volatile') + '\n' for t in topics))
                args = [ros2, 'bag', 'record', '-o', str(folder / 'data'), '-b', '536870912',
                        '--qos-profile-overrides-path', str(qos)] + topics
                row = {'id': name, 'topics': topics, 'created_utc': datetime.now(timezone.utc).isoformat()}
            else:
                name = data.get('id')
                try:
                    info = self.inspect(name)
                except sqlite3.DatabaseError as exc:
                    raise ValueError('bag_database_corrupt') from exc
                if not info['metadata_present'] or not info['messages']:
                    raise ValueError('bag_empty_or_incomplete')
                topics = [r['topic'] for r in info['topics'] if r['messages']]
                if any(t not in TOPICS for t in topics):
                    raise ValueError('bag_contains_non_sensor_topics')
                rate = data.get('rate', 1)
                if type(rate) not in (float, int) or not .1 <= rate <= 2:
                    raise ValueError('invalid_playback_rate')
                folder = self._folder(name)
                row = json.loads((folder / 'session.json').read_text())
                env = replay_environment()
                args = [ros2, 'bag', 'play', str(folder / 'data'), '-r', str(rate), '--read-ahead-queue-size', '100', '--topics'] + topics
            row.update(mode=action, state='recording' if action == 'record' else 'playing', error=None, exit_code=None)
            self.current = row
            self.log = (folder / ('record.log' if action == 'record' else 'play.log')).open('ab')
            try:
                self.process = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL,
                                                stdout=self.log, stderr=subprocess.STDOUT, start_new_session=True)
                self._save()
            except OSError:
                if self.process:
                    self._stop('start_failed')
                else:
                    self.log.close()
                    self.log = None
                    self.current.update(state='error', error='start_failed')
                    self._save()
                raise
            return self.status()

    def close(self):
        self.closed.set()
        with self.lock:
            self._stop()
        self.watcher.join(timeout=2)
