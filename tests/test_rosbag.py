from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import threading
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer
from go2_remote.rosbag import BagManager, replay_environment
from go2_remote.server import handler_for, load_config


class BagTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = BagManager(self.temp.name, reserve_bytes=0)

    def tearDown(self):
        self.manager.close()
        self.temp.cleanup()

    def fixture(self, topic='/unilidar/cloud'):
        name = 'bag-20261016T120000-123456abcdef'
        folder = self.manager.root / name
        (folder / 'data').mkdir(parents=True)
        (folder / 'data/metadata.yaml').write_text('test')
        (folder / 'session.json').write_text(json.dumps({'id': name, 'state': 'recording'}))
        with closing(sqlite3.connect(folder / 'data/test.db3')) as db:
            db.executescript('CREATE TABLE topics(id INTEGER,name TEXT,type TEXT); CREATE TABLE messages(id INTEGER,topic_id INTEGER,timestamp INTEGER);')
            db.execute('INSERT INTO topics VALUES(1,?,?)', (topic, 'sensor_msgs/msg/PointCloud2'))
            db.executescript('INSERT INTO messages VALUES(1,1,1000000000); INSERT INTO messages VALUES(2,1,3000000000);')
        return name

    def test_inspection_counts_and_interrupted_session(self):
        name = self.fixture()
        result = self.manager.inspect(name)
        self.assertEqual(result['messages'], 2)
        self.assertEqual(result['duration_seconds'], 2)
        self.assertEqual(self.manager.status()['bags'][0]['state'], 'interrupted')

    def test_no_path_escape_or_control_replay(self):
        for name in ('../x', '/tmp', None):
            with self.assertRaises(ValueError):
                self.manager.inspect(name)
        name = self.fixture('/api/sport/request')
        with patch('go2_remote.rosbag.shutil.which', return_value='/bin/ros2'):
            with self.assertRaisesRegex(ValueError, 'non_sensor'):
                self.manager.command({'action': 'play', 'id': name})

    def test_replay_uses_isolated_domain_and_loopback(self):
        with patch.dict(os.environ, {'ROS_DOMAIN_ID': '0', 'CYCLONEDDS_URI': '/robot.xml'}):
            env = replay_environment()
        self.assertEqual(env['ROS_DOMAIN_ID'], '77')
        self.assertEqual(env['ROS_LOCALHOST_ONLY'], '1')
        self.assertNotIn('CYCLONEDDS_URI', env)
        self.assertEqual(env['RMW_IMPLEMENTATION'], 'rmw_fastrtps_cpp')

    def test_invalid_topics_and_rate_never_start_process(self):
        name = self.fixture()
        with patch('go2_remote.rosbag.shutil.which', return_value='/bin/ros2'), patch('go2_remote.rosbag.subprocess.Popen') as spawn:
            for topics in ([], ['/cmd_vel'], ['/tf', '/tf'], 'all'):
                with self.assertRaises(ValueError):
                    self.manager.command({'action': 'record', 'topics': topics})
            for rate in (0, 3, '1', True, float('nan')):
                with self.assertRaises(ValueError):
                    self.manager.command({'action': 'play', 'id': name, 'rate': rate})
            spawn.assert_not_called()

    def test_disk_reserve_rejects_record(self):
        with patch('go2_remote.rosbag.shutil.which', return_value='/bin/ros2'), patch('go2_remote.rosbag.shutil.disk_usage') as usage:
            usage.return_value.free = -1
            with self.assertRaisesRegex(ValueError, 'disk_reserve'):
                self.manager.command({'action': 'record'})

    def test_bag_api_origin_guard_and_inspection_without_control(self):
        name = self.fixture()
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler_for(load_config(), bags=self.manager))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = 'http://127.0.0.1:%s' % server.server_port
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            req = urllib.request.Request(base + '/api/bags',
                data=json.dumps({'action': 'info', 'id': name}).encode(),
                headers={'Origin': base, 'Content-Type': 'application/json', 'X-Go2-Control': '1'})
            with client.open(req) as response:
                self.assertEqual(json.load(response)['messages'], 2)
            req.headers['Origin'] = 'http://elsewhere.invalid'
            with self.assertRaises(urllib.error.HTTPError) as exc:
                client.open(req)
            self.assertEqual(exc.exception.code, 403)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == '__main__':
    unittest.main()
