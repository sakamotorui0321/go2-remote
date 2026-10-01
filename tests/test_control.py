import json
import threading
import unittest
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from go2_remote.control import MotionLease, ControlRelay, ZERO
from go2_remote.server import handler_for, load_config


class LeaseTests(unittest.TestCase):
    def setUp(self):
        self.now = 10
        self.sent = []
        self.lease = MotionLease(self.sent.append, clock=lambda: self.now, start=False)

    def hold(self, reply, direction='forward'):
        return self.lease.command(dict(action='hold', direction=direction, **reply))

    def test_no_output_at_startup_and_arm_alone(self):
        self.lease.tick()
        self.lease.command({'action': 'arm'})
        self.lease.tick()
        self.assertEqual(self.sent, [])

    def test_ramp_caps_and_expiry_zero_then_rejects_old_hold(self):
        reply = self.lease.command({'action': 'arm'})
        for _ in range(15):
            self.now += .05
            reply = self.hold(reply)
            self.lease.tick()
        self.assertEqual(self.sent[0], (.025, 0, 0))
        self.assertEqual(self.sent[-1], (.15, 0, 0))
        self.now += .401
        self.lease.tick()
        self.assertEqual(self.sent[-1], ZERO)
        with self.assertRaises(ValueError): self.hold(reply)
        self.assertFalse(self.lease.command({'action': 'status'})['busy'])

    def test_replay_revokes_and_stops(self):
        first = self.lease.command({'action': 'arm'})
        self.hold(first)
        self.lease.tick()
        with self.assertRaises(ValueError): self.hold(first)
        self.lease.tick()
        self.assertEqual(self.sent[-1], ZERO)

    def test_stop_wins_against_delayed_hold(self):
        reply = self.hold(self.lease.command({'action': 'arm'}))
        self.lease.tick()
        self.lease.command({'action': 'stop', 'token': reply['token']})
        with self.assertRaises(ValueError): self.hold(reply)
        self.assertEqual(self.sent[-1], ZERO)

    def test_exclusive_owner_and_old_stop_cannot_stop_new_owner(self):
        first = self.lease.command({'action': 'arm'})
        with self.assertRaises(ValueError): self.lease.command({'action': 'arm'})
        self.now += .401
        second = self.lease.command({'action': 'arm'})
        self.lease.command({'action': 'stop', 'token': first['token']})
        self.hold(second)

    def test_delayed_first_hold_never_moves(self):
        reply = self.lease.command({'action': 'arm'})
        self.now += .401
        with self.assertRaises(ValueError): self.hold(reply)
        self.lease.tick()
        self.assertTrue(all(v == ZERO for v in self.sent))

    def test_invalid_direction_and_shutdown(self):
        reply = self.lease.command({'action': 'arm'})
        with self.assertRaises(ValueError): self.hold(reply, 'jump')
        self.lease.close()
        self.assertFalse(self.lease.token)


class ControlHttpTests(unittest.TestCase):
    def test_failed_transport_never_replays_a_command(self):
        relay = ControlRelay('http://127.0.0.1:19091')
        with patch('go2_remote.control.http.client.HTTPConnection') as factory:
            connection = factory.return_value
            connection.request.side_effect = TimeoutError('lost response')
            with self.assertRaises(OSError):
                relay.command({'action': 'status'})
            self.assertEqual(connection.request.call_count, 1)
            connection.close.assert_called_once()
            self.assertTrue(relay.connections.empty())

    def setUp(self):
        self.lease = MotionLease(lambda v: None, start=False)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0),
            handler_for(load_config(), control=self.lease))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = 'http://127.0.0.1:%s' % self.server.server_port
        self.client = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join()
        self.lease.close()

    def test_cross_origin_and_form_rejected(self):
        for origin in ('http://evil.invalid', ''):
            req = urllib.request.Request(self.base+'/api/control', data=b'{"action":"arm"}',
                headers={'Content-Type':'application/json','X-Go2-Control':'1','Origin':origin})
            with self.assertRaises(urllib.error.HTTPError) as result: self.client.open(req)
            self.assertEqual(result.exception.code, 403)
        self.assertFalse(self.lease.token)

    def test_loopback_relay_and_no_auto_arm_after_restart(self):
        relay = ControlRelay(self.base)
        self.assertEqual(relay.command({'action':'status'})['mode'], 'dry-run')
        reply = relay.command({'action':'arm'})
        reply = relay.command(dict(action='hold',direction='turn-left',**reply))
        relay.command({'action':'stop','token':reply['token']})
        self.assertFalse(relay.command({'action':'status'})['busy'])
        self.assertEqual(relay.connections.qsize(), 1)
        relay.close()
        replacement = MotionLease(lambda v: None, start=False)
        with self.assertRaises(ValueError): replacement.command(dict(action='hold',direction='forward',**reply))

    def test_dns_rebinding_hostname_rejected(self):
        req = urllib.request.Request(self.base+'/api/control', data=b'{"action":"arm"}',
            headers={'Content-Type':'application/json','X-Go2-Control':'1',
                     'Host':'evil.invalid','Origin':'http://evil.invalid'})
        with self.assertRaises(urllib.error.HTTPError) as result: self.client.open(req)
        self.assertEqual(result.exception.code, 403)


if __name__ == '__main__': unittest.main()
