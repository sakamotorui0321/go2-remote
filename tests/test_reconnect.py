"""Exercise the actual launcher with a failing fake SSH, never a real host."""
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path


@unittest.skipUnless(os.name == 'posix' and shutil.which('bash'), 'Linux launcher')
class ReconnectTests(unittest.TestCase):
    def test_http_survives_ssh_failures_and_ssh_retries(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            ssh = root / 'ssh'
            ssh.write_text('#!/bin/sh\necho attempt >> "$GO2_TEST_ATTEMPTS"\nexit 255\n')
            ssh.chmod(0o700)
            key = root / 'key'; key.touch()
            with socket.socket() as first, socket.socket() as second:
                first.bind(('127.0.0.1', 0)); second.bind(('127.0.0.1', 0))
                port, tunnel = first.getsockname()[1], second.getsockname()[1]
            env = dict(os.environ, PATH=folder+os.pathsep+os.environ['PATH'],
                GO2_DESKTOP_PORT=str(port), GO2_TUNNEL_PORT=str(tunnel), GO2_TEST_ATTEMPTS=str(root/'attempts'))
            process = subprocess.Popen(['bash','deploy/run-desktop.sh','unitree@fake',str(key)],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                deadline = time.monotonic()+7
                while time.monotonic() < deadline:
                    if (root/'attempts').exists() and len((root/'attempts').read_text().splitlines()) >= 2:
                        break
                    if process.poll() is not None:
                        self.fail(process.stderr.read().decode())
                    time.sleep(.05)
                self.assertGreaterEqual(len((root/'attempts').read_text().splitlines()), 2)
                with client.open('http://127.0.0.1:%d/api/status' % port, timeout=2) as response:
                    result = json.load(response)
                self.assertFalse(result['upstream']['reachable'])
                self.assertIsNone(process.poll())
            finally:
                process.terminate()
                process.wait(timeout=5)
                process.stderr.close()
