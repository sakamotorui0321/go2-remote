import json
import math
import unittest

from go2_remote.arm import Arm, BASE, LESSON_MIN, LESSON_MAX, joint_positions


class ArmTests(unittest.TestCase):
    def setUp(self):
        self.arm = Arm()
        self.angles = [-1., -91, 84., 3., 31., -6., -12.]
        self.packet = dict(address=2, funcode=1, data={
            'angle%d' % i: v for i, v in enumerate(self.angles)})
        self.arm.receive(json.dumps(self.packet), 10)

    def test_stale_and_invalid_readings(self):
        self.assertEqual(self.arm.state(10.1)['angles'], self.angles)
        for bad in [b'garbage', '[]', '{}', json.dumps(dict(self.packet, address=1)),
                    json.dumps(dict(self.packet, funcode=3))]:
            self.arm.receive(bad, 11)
        self.packet['data']['angle0'] = float('nan')
        self.arm.receive(json.dumps(self.packet), 11)
        self.assertEqual(self.arm.count, 1)
        self.assertIsNone(self.arm.state(11)['angles'])

    def test_tutorial_changes_one_joint_at_a_time(self):
        self.arm.command({'action': 'all'}, 10)
        t = 10
        for i, duration in enumerate([27,18,18,27,18,27,6]):
            state = self.arm.state(t + 1)
            self.assertEqual(state['selected'], i)
            self.assertEqual(state['pose'][i], LESSON_MIN[i]+10)
            self.assertEqual([j for j, v in enumerate(state['pose']) if v != BASE[j]], [i])
            t += duration
        self.assertFalse(self.arm.state(t)['running'])
        self.assertEqual(self.arm.current, list(BASE[:6])+[60])

    def test_each_axis_one_way_at_selectable_speed(self):
        for i,(lo,hi) in enumerate(zip(LESSON_MIN,LESSON_MAX)):
            for speed in [5,10,15,20]:
                self.arm.command(dict(action='play',index=i,value=speed),10)
                self.assertEqual(self.arm.state(10)['pose'][i],lo)
                self.assertEqual(self.arm.state(10.5)['pose'][i],lo+speed/2)
                end = 10+(hi-lo)/speed
                self.assertFalse(self.arm.state(end)['running'])
                self.assertEqual(self.arm.state(end+5)['pose'][i],hi)
                self.assertEqual(self.arm.rx,self.angles)
        for speed in (True,0,-5,float('nan'),100):
            with self.assertRaises(ValueError):
                self.arm.command(dict(action='all',value=speed),10)

    def test_return_to_live_with_unmapped_gripper(self):
        self.arm.command({'action': 'play', 'index': 4}, 10)
        self.arm.state(10.2)
        self.arm.command({'action': 'stop'}, 10.2)
        self.assertEqual(self.arm.state(10.3)['pose'], self.arm.state(10.4)['pose'])
        self.arm.command({'action': 'live'}, 10.5)
        p = joint_positions(self.arm.state(10.5)['pose'])
        self.assertAlmostEqual(p[1], math.radians(-91))
        self.assertEqual(p[6:], [0., 0.])
        self.assertEqual(self.arm.rx, self.angles)

    def test_model_signs_do_not_change_live_angles_or_practice_targets(self):
        for j0 in (-134.6,-30.,0.,30.,134.7):
            self.packet['data']['angle0'] = j0
            self.arm.receive(json.dumps(self.packet),11)
            pose=self.arm.state(11.1)['pose']
            raw=[j0,*self.angles[1:]]
            expected=[math.radians(q) for q in [-j0,*raw[1:6]]]
            self.assertEqual(joint_positions(pose),expected+[0.,0.])
            self.assertEqual(pose,raw[:6]+[0.])
            self.assertEqual(self.arm.state(11.1)['angles'],raw)
            self.arm.command(dict(action='set',index=0,value=j0),11.2)
            practice=self.arm.state(11.3)['pose']
            self.assertEqual(joint_positions(practice)[0],expected[0])
            self.assertEqual(practice[0],j0)
            self.assertEqual(self.arm.rx,raw)
            self.arm.command(dict(action='live'),11.4)
        with self.assertRaises(ValueError):
            joint_positions([0.]*6)

    def test_gripper_and_input_validation(self):
        self.arm.command({'action': 'set', 'index': 6, 'value': 50}, 10)
        self.assertEqual(joint_positions(self.arm.current)[6:], [.025, -.025])
        for bad in [dict(action='set', value=1000), dict(action='set', value=float('nan')),
                    dict(action='select', index=-1), dict(action='play', index=True),
                    dict(action='enable')]:
            with self.assertRaises(ValueError):
                self.arm.command(bad, 10)


    def test_display_demo_bounds_speed_and_isolation(self):
        with self.assertRaises(ValueError):
            self.arm.command(dict(action='demo'),11)
        self.arm.command(dict(action='select',index=5),11)
        with self.assertRaises(ValueError):
            self.arm.command(dict(action='demo',value=40),11)
        self.arm.command(dict(action='demo',value=10),11)
        first = self.arm.state(11)
        self.assertEqual(first['pose'],list(BASE))
        previous = first['pose']
        for i in range(1,2001):
            s = self.arm.state(11+i*.01)
            for a,b,lo,hi in zip(previous,s['pose'],LESSON_MIN,LESSON_MAX):
                self.assertLessEqual(abs(a-b),.100001)
                self.assertTrue(lo<=b<=hi)
            previous = s['pose']
        self.assertFalse(s['running'])
        self.assertEqual(previous,list(BASE))
        self.assertEqual(self.arm.rx,self.angles)
        self.arm.command(dict(action='demo',value=5),40)
        self.arm.command(dict(action='stop'),41)
        self.assertEqual(self.arm.state(41)['pose'], self.arm.state(43)['pose'])
        self.arm.command(dict(action='live'),44)
        self.assertEqual(self.arm.state(44)['pose'][:6],self.angles[:6])
