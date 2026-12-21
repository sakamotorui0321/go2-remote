"""Offline. No DDS, SSH, external processes or hardware."""
from go2_remote.d1_config import WIRED
from pathlib import Path
import runpy
import sys
import types
import unittest
from unittest.mock import Mock, patch

from go2_remote import arm, d1_jog, d1_transport, d1_local


def load_viewer():
    # Simulate only the imports. Exercise the actual display/clock logic.
    modules = {}
    for name in ('PIL', 'rclpy', 'rclpy.qos', 'sensor_msgs.msg', 'tf2_msgs.msg',
                 'visualization_msgs.msg', 'yaml'):
        modules[name] = types.ModuleType(name)
    modules['PIL'].ImageGrab = None
    modules['rclpy.qos'].qos_profile_sensor_data = None
    modules['sensor_msgs.msg'].JointState = None
    modules['tf2_msgs.msg'].TFMessage = None
    modules['visualization_msgs.msg'].Marker = None
    with patch.dict(sys.modules, modules):
        return runpy.run_module('go2_remote.arm_rviz')['Display']


Display = load_viewer()
with patch.dict(sys.modules, arm=arm, d1_jog=d1_jog, d1_local=d1_local):
    bridge = runpy.run_path(str(Path(__file__).resolve().parents[1]/'deploy/d1-channel.py'))


class D1ObservationTests(unittest.TestCase):
    def setUp(self):
        self.clock = 1000.
        self.timer = patch.dict(Display.__init__.__globals__, elapsed_clock=lambda: self.clock)
        self.timer.start()
        self.addCleanup(self.timer.stop)
        self.view = Display(WIRED)
        self.view.ssh = Mock()
        self.view.ssh.poll.return_value = None
        self.view.j6.source = {'complete': True}
        self.pose = list(arm.PARKED_EXAMPLE) + [-13.5]

    def receive(self, n=40, lag=0):
        for i in range(n):
            stamp = 10.+.11*i
            self.clock = 990.+stamp+lag
            ns = 1_000_000_000 + i*110_000_000
            flags = dict(power_status=0, enable_status=0, error_status=0)
            self.view.ingest(stamp, True, dict(address=2, funcode=3, data=flags), True, self.clock)
            angles = {'angle%d'%j: a for j, a in enumerate(self.pose)}
            evidence = dict(feedback_ns=ns, servo_ns=ns+100, topic=1, servo_deg=self.pose[-1])
            self.view.ingest(stamp, True, dict(address=2, funcode=1, data=angles,
                             j6_evidence=evidence), True, self.clock)

    def test_raw_clock(self):
        with patch.object(d1_transport, 'time') as timer:
            timer.clock_gettime.return_value = 123.
            self.assertEqual(d1_transport.elapsed_clock(), 123.)
            timer.clock_gettime.assert_called_once_with(timer.CLOCK_MONOTONIC_RAW)

    def test_clock_and_expiry(self):
        self.receive(1700)
        self.assertEqual(self.view.snapshot()['age'], 0)
        self.assertEqual(self.view.j6_report()['status'], 'review')
        self.clock += .26
        self.assertFalse(self.view.j6_report()['telemetry']['fresh'])
        self.assertEqual(self.view.j6_report()['status'], 'blocked')
        self.clock += .6
        self.assertFalse(self.view.snapshot()['fresh'])

    def test_late_packet_is_still_old(self):
        self.receive()
        p = dict(address=2, funcode=1, data={'angle%d'%j:v for j,v in enumerate(self.pose)})
        self.clock += .51
        self.view.ingest(14.4, True, p, True, self.clock)
        self.assertEqual(self.view.snapshot()['age'], 400)
        self.assertFalse(self.view.j6_report()['telemetry']['fresh'])

    def test_observer_rejects_inputs(self):
        v = Display(WIRED, observe_only=True)
        v.ssh = Mock()
        for op in ('power','enable','step','sync_start','begin','follow','sync_keep',
                   'local_start','local_keep','local_preview'):
            with self.assertRaises(ValueError):
                v.jog(dict(action=op))
        v.ssh.stdin.write.assert_not_called()
        self.assertIn(b'D1_OBSERVE_ONLY=1', d1_transport.bridge_script(observe_only=True))
        with self.assertRaises(ValueError):
            d1_transport.bridge_script(hold=1, observe_only=True)
        channel = Mock()
        with patch('select.select', return_value=([0],[],[])), patch('os.read', return_value=b'{}\n'):
            bridge['serve'](channel, 0, observe_only=True)
        channel.dispatch.assert_not_called()
        channel.tick_sync.assert_not_called()

    def test_controller_equality_guards(self):
        self.receive()
        ch = bridge['Channel'](Mock(), [])
        ch.arm = self.view.arm
        for stage in ('power','enable'):
            with self.assertRaisesRegex(ValueError, 'J5'):
                self.view.jog(dict(action=stage, confirmed=True, sample=40, pose=self.pose))
            with self.assertRaisesRegex(ValueError, 'J5'):
                ch.motion(dict(activation=stage, pose=self.pose), 153, self.clock, b'')
        with self.assertRaises(ValueError):
            ch.motion(dict(joint=1, target=self.pose[1]), 154, self.clock, b'')
        ch.dds.power_on.assert_not_called()
        ch.dds.step_joint.assert_not_called()
        self.view.ssh.stdin.write.assert_not_called()
        ch.arm.rx = list(arm.BASE[:6]) + [3.]
        ch.arm.flags = [1,1,0]
        self.assertIn('J6', d1_jog.sync_ready(ch.arm, self.clock, 3.))
        for x in (-20.1, 50.1, float('nan'), True):
            self.assertFalse(d1_jog.verified_hold(x))
        self.assertFalse(d1_jog.same_angle_issue(ch.arm, 1, -17.))

    def test_timing_image_requires_matching_sources(self):
        with patch.dict(sys.modules, paramiko=types.ModuleType('paramiko')):
            m = runpy.run_path(str(Path(__file__).resolve().parents[1]/'deploy/d1-identity.py'))
        hop=Mock()
        stream=Mock()
        stream.read.return_value=b'["a","b"]'
        hop.exec_command.return_value=(None,stream,None)
        self.assertEqual(m['remote_discover'](hop,[7401,7402]),['a','b'])
        code=hop.exec_command.call_args.args[0].split('\n',1)[1].rsplit('\nPY',1)[0]
        compile(code,'discovery','exec')
        self.assertNotIn('password',code)
        with self.assertRaises(ValueError):m['remote_discover'](hop,[7401,'unknown'])
        image = {'marm_controller_node': [m['TIMING_IMAGE']],
                 'marm_communication_node': [m['EXPECTED']['marm_communication_node']]}
        report = dict(complete=True, files={
            'marm_controller_node.cpp': dict(sha256=m['TIMING_SOURCE']),
            'marm_communication_node.cpp': dict(sha256=m['COMM_SOURCE'])})
        m['confirm_timing'](image, report)
        self.assertTrue(report['timing_verified'])
        for k in report['files']:
            bad = {**report, 'files': {**report['files'], k: dict(sha256='unknown')}}
            with self.assertRaises(ValueError):
                m['confirm_timing'](image, bad)
        image['marm_controller_node'][0] = m['EXPECTED']['marm_controller_node']
        m['confirm_timing'](image, report)
        self.assertFalse(report['timing_verified'])

    def test_fixed_timing_does_not_grant_motion(self):
        self.receive()
        self.view.arm.timing_verified = True
        s = self.view.snapshot()
        self.assertTrue(s['runtime']['timing_verified'])
        self.assertFalse(s['sync']['enabled'])
        self.assertFalse(self.view.j6_report()['hold_proven'])
        self.assertFalse(self.view.j6_report()['auto_authorized'])
        self.assertFalse(s['activation']['blocked'])
        with self.assertRaises(ValueError):
            self.view.jog(dict(action='power', sample=40, pose=self.pose))
        with self.assertRaises(ValueError):
            self.view.jog(dict(action='enable', confirmed=True, sample=40, pose=self.pose))
        self.view.ssh.stdin.write.assert_not_called()
        self.view.reset_feedback()
        self.assertFalse(self.view.arm.timing_verified)
        with self.assertRaises(ValueError):
            d1_transport.bridge_script([], timing_verified=True)
        with self.assertRaises(ValueError):
            d1_transport.bridge_script(['a'*32, 'a'*32], timing_verified=True)

    def test_simulated_ack_and_explicit_interval(self):
        self.receive()
        dds = Mock()
        dds.power_on.return_value = dds.step_joint.return_value = 0
        ch = bridge['Channel'](dds, ['a'*32, 'b'*32], timing_verified=True)
        self.assertTrue(ch.arm.timing_verified)
        ch.arm = self.view.arm
        ch.arm.timing_verified = True
        ch.motion(dict(activation='power', pose=self.pose), 200, self.clock, b'fake')
        dds.step_joint.assert_not_called()
        ch.activation.observe(dict(seq=200, address=3, data=dict(recv_status=1, exec_status=1)))
        ch.arm.flags = [1,0,0]
        with self.assertRaises(ValueError):
            ch.motion(dict(activation='enable', pose=self.pose), 201, self.clock+2.1, b'fake')
        ch.arm.stamp = ch.arm.flags_at = self.clock+2.2
        ch.motion(dict(activation='enable', pose=self.pose), 202, self.clock+2.2, b'fake')
        dds.step_joint.assert_called_once_with(202,5,self.pose[5],b'fake',525)
        dds.step_sync.assert_not_called()

    def test_confirmed_activation_still_requires_fresh_verified_rest_after_gap(self):
        self.receive()
        v = self.view
        v.arm.timing_verified = True
        v.rendered = self.clock
        a = v.activation
        a.stage, a.at, a.seq = 'enable', self.clock, 150
        a.observe(dict(seq=150, sent=True))
        a.observe(dict(seq=150, address=3, data={'recv_status':1}))
        v.arm.flags = [1,1,0]
        self.assertEqual(v.snapshot()['activation']['status'], 'enabled')
        self.clock += 10
        v.ingest(24.29, False, {}, False, self.clock)
        self.assertEqual(v.snapshot()['activation']['status'], 'interrupted')
        self.assertTrue(v.snapshot()['jog']['blocked'])
        for i in range(12):
            stamp = 24.39 + i/10
            self.clock = 990. + stamp
            v.rendered = self.clock
            v.ingest(stamp, True, dict(address=2, funcode=3,
                     data=dict(power_status=1,enable_status=1,error_status=0)), True, self.clock)
            v.ingest(stamp, True, dict(address=2, funcode=1,
                     data={'angle%d'%k:x for k,x in enumerate(self.pose)}), True, self.clock)
            if i < 10:
                self.assertTrue(v.snapshot()['jog']['blocked'])
        self.assertEqual(v.snapshot()['activation']['status'], 'enabled')
        self.assertFalse(v.snapshot()['jog']['blocked'])
        a.observe(dict(seq=150, address=3, data={'exec_status':0}))
        a.disconnect()
        self.assertEqual(v.snapshot()['activation']['status'], 'failed')
        with self.assertRaises(ValueError):
            v.jog(dict(action='begin', joint=0, confirmed=True))
        v.ssh.stdin.write.assert_not_called()

    def test_dropped_activation_and_fold_display_do_not_send(self):
        self.receive()
        v = self.view
        v.activation.stage = 'enable'
        v.activation.disconnect()
        self.assertEqual(v.snapshot()['activation']['status'], 'failed')
        with self.assertRaises(ValueError):
            v.command(dict(action='fold_example'))
        v.command(dict(action='set', index=6, value=16))
        state = v.command(dict(action='fold_example'))
        self.assertEqual(state['mode'], 'lesson')
        self.assertEqual(state['pose'], [0,-85,85,0,0,0,16])
        self.assertEqual(state['angles'], self.pose)
        self.assertEqual(state['fold_target'], (0,-85,85,0,0,0))
        v.ssh.stdin.write.assert_not_called()

    def test_fold_preview_is_a_read_only_mesh_query(self):
        self.receive()
        v = self.view
        v.arm.timing_verified = True
        v.arm.flags = [1,1,0]
        v.rendered = self.clock
        v.meshes = Mock()
        v.meshes.check.return_value = '重なり'
        req = dict(action='fold_preview', index=2, value=89.5)
        result = v.command(req)
        self.assertFalse(result['clear'])
        self.assertEqual(result['origin'], self.pose[:6])
        self.assertEqual(result['session'], v.j6.session)
        v.meshes.check.return_value = ''
        self.assertTrue(v.command(dict(req, index=0, value=0))['clear'])
        for bad in (dict(index=6),dict(value=90.1),dict(index=True),dict(value=float('nan'))):
            with self.assertRaises(ValueError):
                v.command({**req,**bad})
        self.clock += .3
        with self.assertRaises(ValueError):
            v.command(req)
        self.assertEqual(v.arm.mode, 'live')
        self.assertIsNone(v.jogger.token)
        v.ssh.stdin.write.assert_not_called()

    def test_model_only_from_measured(self):
        self.receive()
        self.assertEqual(self.view.snapshot()['sync']['edges'], [1,2])
        with self.assertRaisesRegex(ValueError, 'J1・J2'):
            d1_jog.SyncPlan(self.pose, [1,0,0,0,0,-1], 2)
        state = self.view.command({'action':'start_lesson'})
        self.assertTrue(state['preparing'])
        self.assertEqual(state['pose'], self.pose[:6]+[28.])
        self.clock += 4
        state = self.view.snapshot()
        self.assertEqual(state['pose'][1:3], [-89.,89.5])
        plan = self.view.jog(dict(action='sync_preview', speed=10, delta=[15,12,-9,-6,4,-2]))
        self.assertIsNone(plan['ticket'])
        self.assertEqual(max(plan['peak']), 10)
        self.assertEqual(self.view.arm.rx, self.pose)
        self.view.ssh.stdin.write.assert_not_called()

    def test_rehearsal_limits_and_stop(self):
        self.receive()
        self.clock += .31
        with self.assertRaises(ValueError):
            self.view.command({'action':'start_lesson'})
        with self.assertRaises(ValueError):
            arm.StartLesson([0, -94, 90, 0, 0, 0])
        a = arm.Arm()
        a.command(dict(action='select'), 0.)
        a.command(dict(action='parked_example'), 0.)
        before = a.state(0.)['pose']
        for i in range(1, 300):
            pose = a.state(i/100.)['pose']
            self.assertLessEqual(sum(abs(x-y) for x,y in zip(pose,before)), .020001)
            before = pose
        self.assertEqual(before[1:3], [-89.,89.5])
        a.command(dict(action='parked_example'), 3.)
        a.command(dict(action='stop'), 3.5)
        self.assertEqual(a.state(3.5)['pose'], a.state(8.)['pose'])
