"""Exercise the actual launcher with a failing fake SSH, never a real host."""
import json
import os
import shutil
import socket
import signal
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
            with socket.socket() as first, socket.socket() as second, socket.socket() as third:
                first.bind(('127.0.0.1', 0)); second.bind(('127.0.0.1', 0))
                third.bind(('127.0.0.1', 0))
                port, tunnel = first.getsockname()[1], second.getsockname()[1]
                control = third.getsockname()[1]
            env = dict(os.environ, PATH=folder+os.pathsep+os.environ['PATH'],
                GO2_DESKTOP_PORT=str(port), GO2_TUNNEL_PORT=str(tunnel),
                GO2_CONTROL_TUNNEL_PORT=str(control), GO2_TEST_ATTEMPTS=str(root/'attempts'))
            process = subprocess.Popen(['bash','deploy/run-desktop.sh','unitree@fake',str(key)],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                deadline = time.monotonic()+7
                while time.monotonic() < deadline:
                    if (root/'attempts').exists() and len((root/'attempts').read_text().splitlines()) >= 4:
                        break
                    if process.poll() is not None:
                        self.fail(process.stderr.read().decode())
                    time.sleep(.05)
                self.assertGreaterEqual(len((root/'attempts').read_text().splitlines()), 4)
                with client.open('http://127.0.0.1:%d/api/status' % port, timeout=2) as response:
                    result = json.load(response)
                self.assertFalse(result['upstream']['reachable'])
                self.assertIsNone(process.poll())
                def viewer_child(parent):
                    children = Path('/proc/%d/task/%d/children' % (parent, parent))
                    for value in children.read_text().split():
                        pid = int(value)
                        try:
                            command = Path('/proc/%d/cmdline' % pid).read_bytes()
                            if b'-m\x00go2_remote\x00' in command:
                                return pid
                            found = viewer_child(pid)
                            if found:
                                return found
                        except FileNotFoundError:
                            continue
                original = viewer_child(process.pid)
                self.assertIsNotNone(original)
                os.kill(original, signal.SIGTERM)  # Only this test's fake-upstream viewer.
                recovered = False
                deadline = time.monotonic()+7
                while time.monotonic()<deadline:
                    try:
                        with client.open('http://127.0.0.1:%d/api/config' % port, timeout=.5) as response:
                            recovered = json.load(response)['deployment'] == 'desktop' and viewer_child(process.pid) != original
                            if recovered:
                                break
                    except OSError:
                        pass
                    time.sleep(.1)
                self.assertTrue(recovered, 'viewer must restart after its own process exits')
            finally:
                process.terminate()
                process.wait(timeout=5)
                process.stderr.close()
