import json
import unittest
from go2_remote.arm import Arm
from go2_remote.d1_jog import Activation, Follow, Jog, blocked, segment_ms, target_for, verified_session


class JogTests(unittest.TestCase):
    def setUp(self):
        self.arm, self.jog, self.issued = Arm(), Jog(), []
        self.pose = [0, -91.1, 84., 8., 32., -6.6, -13.5]
        for i in range(11):
            self.feed(i / 10)
        self.prepare = dict(action='prepare', joint=5, step=.5, confirmed=True)
        self.move = dict(action='step', joint=5, step=.5, direction=1, sample=self.arm.count)

    def feed(self, t, flags=(1, 1, 1)):
        self.arm.receive(json.dumps(dict(address=2, funcode=1, data={
            'angle%d' % i: v for i, v in enumerate(self.pose)})), t)
        self.arm.receive(json.dumps(dict(address=2, funcode=3, data=dict(zip(
            ['power_status','enable_status','error_status'], flags)))), t)

    def request(self, q, t=1.1, link=''):
        return self.jog.command(q, self.arm, t, link, self.issued.append)

    def test_one_shot_and_feedback(self):
        self.move.update(self.request(self.prepare))
        self.assertFalse(self.issued)
        self.request(self.move)
        self.assertEqual(self.issued, [dict(joint=5, target=-6.1, delta=.5, seq=self.jog.seq)])
        self.jog.result(dict(sent=True, seq=self.jog.seq))
        self.pose[5] = -6.1
        self.feed(1.25)
        self.assertIn('目標付近', self.jog.info(self.arm, 1.27, '')['last']['result'])
        self.feed(2.1)
        self.feed(2.4)
        self.feed(2.7)
        self.move.update(sample=self.arm.count)
        with self.assertRaises(ValueError):
            self.request(self.move, 2.71)
        self.assertEqual(len(self.issued), 1)

    def begin(self):
        auth = self.request(dict(action='begin', joint=5, confirmed=True), 1)
        self.assertFalse(self.issued)
        return dict(auth, action='pulse', number=1, sample=self.arm.count, goal=2.)

    def test_follow_ramps_and_both_guards_accept(self):
        pulse = self.begin()
        guard = Follow(self.arm, 1, 5)
        sent = []
        for i in range(1, 65):
            now = 1+i*.105
            self.feed(now)
            pulse.update(number=i, sample=self.arm.count)
            count = len(self.issued)
            self.request(pulse, now)
            if len(self.issued)>count:
                m = self.issued[-1]
                guard.check(self.arm, now, m['joint'], m['target'])
                self.jog.result(dict(seq=m['seq'], sent=True))
                self.pose[5] = m['target']
                sent.append(m['target'])
        self.assertEqual(self.pose[5], 2.)
        self.assertGreater(len(sent), 35)
        self.assertAlmostEqual(sent[0], -5.7)
        self.assertGreaterEqual(segment_ms(-6.6,sent[0]),380)
        self.assertTrue(all(0 < b-a <= .301 for a,b in zip(sent,sent[1:])))
        self.request(dict(action='end', token=pulse['token']), now)
        with self.assertRaises(ValueError):
            self.request(dict(pulse, number=65), now)

    def test_follow_requires_fresh_ordered_requests(self):
        pulse = self.begin()
        self.feed(1.12)
        self.request(pulse,1.12)
        with self.assertRaises(ValueError):
            self.request(pulse,1.13)
        self.assertIsNone(self.jog.follow)
        self.assertEqual(len(self.issued),1)

    def test_follow_with_lag_and_irregular_browser_updates(self):
        pulse = self.begin()
        cmd = self.pose[5]
        steps = 0
        now = 1.
        for i in range(1, 85):
            # A new measurement every 100ms, one delayed measurement
            # after each send and a few missing browser updates.
            now = 1+i*.1
            self.feed(now)
            self.pose[5] = cmd
            if i % 9 == 0:
                continue
            pulse.update(number=pulse['number'] if i == 1 else pulse['number']+1,
                         sample=self.arm.count, goal=-2.)
            self.request(pulse, now+.01*(i%3))
            if len(self.issued) > steps:
                steps = len(self.issued)
                cmd = self.issued[-1]['target']
                self.jog.result(dict(seq=self.jog.seq, sent=True))
        self.assertEqual(cmd,-2.)
        self.assertGreaterEqual(steps,14)

    def test_residual_at_each_step_and_endpoint(self):
        pulse = self.begin()
        guard = Follow(self.arm, 1, 5)
        goal = -4.
        for i in range(1, 42):
            t = 1 + i/10
            self.feed(t)
            old = len(self.issued)
            r = self.request(dict(pulse,number=i,sample=self.arm.count,goal=goal),t)
            if len(self.issued) > old:
                target = self.issued[-1]['target']
                guard.check(self.arm,t,5,target)
                self.assertLessEqual(target-self.pose[5],1.501)
                self.jog.result(dict(seq=self.jog.seq,sent=True))
                self.pose[5] = max(self.pose[5],round(target-.5,1))
                if target == goal:
                    break
        else:
            self.fail('0.5 degree residual prevented progress')
        for dt,new,arrived in [(.1,True,False),(.15,False,False),(.2,True,False),
                               (.35,True,False),(.55,True,False),(.75,True,False),
                               (.95,True,False),(1.16,True,True)]:
            if new:
                self.feed(t+dt)
            i += 1
            r = self.request(dict(pulse,number=i,sample=self.arm.count,goal=goal),t+dt)
            self.assertEqual(r['arrived'],arrived)
            self.assertEqual(r['measured'],-4.5)
            self.assertEqual(r['near_only'],arrived)

    def test_delayed_response_restarts_with_fresh_jetson_guard(self):
        pulse = self.begin()
        guard = Follow(self.arm,1,5)
        for i in range(1, 25):
            now = 1+i*.1
            # The 0.9 degree start reaches the lead limit on the fifth pulse.
            if i == 10:
                # Catch up 600 ms after the last step. The Jetson now
                # requires another half second at rest before restarting.
                self.pose[5] = -5.1
            self.feed(now)
            old = len(self.issued)
            self.request(dict(pulse,number=i,sample=self.arm.count),now)
            if len(self.issued)>old:
                if now-guard.seen > .45:
                    guard = Follow(self.arm,now,5)
                m = self.issued[-1]
                guard.check(self.arm,now,5,m['target'])
                self.jog.result(dict(seq=self.jog.seq,sent=True))
                if i>5:
                    self.assertGreaterEqual(i,16)
                    self.assertGreater(m['target'],-5.1)
                    return
        self.fail('Did not resume with valid feedback')

    def test_deadband_and_segment_duration_on_each_axis(self):
        for axis in range(6):
            self.setUp()
            self.pose[1] = -87.5
            self.pose[2] = 88.9
            for i in range(11):
                self.feed(2+i/10)
            begin = self.request(dict(action='begin',joint=axis,confirmed=True),3)
            guard = Follow(self.arm,3,axis)
            start = self.pose[axis]
            sign = -1 if axis == 2 else 1
            for i in range(1,45):
                now = 3+i*.125
                self.feed(now)
                old = len(self.issued)
                r = self.request(dict(begin,action='pulse',number=i,sample=self.arm.count,
                                      goal=start+sign*3),now)
                if r['arrived']:
                    break
                if len(self.issued)>old:
                    target = self.issued[-1]['target']
                    guard.check(self.arm,now,axis,target)
                    self.assertLessEqual(abs(target-self.pose[axis]),1.501)
                    self.assertTrue(80<=segment_ms(self.pose[axis],target)<=650)
                    self.jog.result(dict(seq=self.jog.seq,sent=True))
                    if abs(target-self.pose[axis]) > .61:
                        self.pose[axis] = round(target-sign*.4,1)
            self.assertTrue(r['arrived'],axis)
            self.assertTrue(r['near_only'])
            self.assertGreaterEqual(sign*(self.pose[axis]-start),2.39)

    def test_stuck_short_goal_does_not_report_success(self):
        p = self.begin()
        with self.assertRaisesRegex(ValueError,'移動を確認'):
            for i in range(1,24):
                t = 1+i/10
                self.feed(t)
                r = self.request(dict(p,number=i,sample=self.arm.count,goal=-6.1),t)
                self.assertFalse(r['arrived'])
                self.jog.result(dict(seq=self.jog.seq,sent=True))
        self.assertIsNone(self.jog.follow)

    def test_late_data_holds_both_guards_then_expires(self):
        pulse = self.begin()
        self.feed(1.1)
        self.request(pulse,1.1)
        self.jog.result(dict(seq=self.jog.seq,sent=True))
        self.assertFalse(self.request(dict(pulse,number=2),1.36)['arrived'])
        self.assertTrue(self.jog.info(self.arm,1.36,'')['waiting_feedback'])
        with self.assertRaises(ValueError):
            self.jog.follow.check(self.arm,1.36,5,-5.5)
        with self.assertRaises(ValueError):
            self.request(dict(pulse,number=3),1.56)
        self.assertIsNone(self.jog.follow)
        self.assertEqual(len(self.issued),1)

    def test_j5_feedback_gap_then_stable_residual(self):
        self.pose[5] = 10.
        for i in range(11):
            self.feed(2+i/10)
        auth = self.request(dict(action='begin',joint=5,confirmed=True),3)
        # Synthetic dropout, then a stable half-degree residual at the 12° goal.
        points = [(0,10.),(.13,10.),(.26,10.2),(.4,10.4),(.53,None),
                  (.65,None),(.72,None),(.81,11.)]
        points.extend(((94+13*i)/100, 11.3 if i<6 else 11.5) for i in range(17))
        for i,(dt,actual) in enumerate(points,1):
            t = 3.125+dt
            if actual is not None:
                self.pose[5] = actual
                self.feed(t)
            self.jog.observe(self.arm,t,True)
            before=len(self.issued)
            r=self.request(dict(auth,action='pulse',goal=12.,number=i,sample=self.arm.count),t)
            if len(self.issued)>before:
                self.assertIsNotNone(actual)
                self.jog.result(dict(seq=self.jog.seq,sent=True))
            if r['arrived']:
                self.assertTrue(r['near_only'])
                self.assertGreaterEqual(dt,3.02)
                break
            if dt==.72:
                self.assertTrue(self.jog.info(self.arm,t,'')['waiting_feedback'])
        self.assertEqual(self.issued[-1]['target'],12.)
        self.assertTrue(r['arrived'])

    def test_gap_between_polls_never_auto_resumes(self):
        self.begin()
        self.feed(1.46)
        self.jog.observe(self.arm,1.46,True)
        self.assertIsNone(self.jog.follow)
        self.assertIn('途絶え',self.jog.stop_reason)

    def test_missing_send_ack_still_stops(self):
        pulse = self.begin()
        for i in range(1,7):
            t = 1+i*.1
            self.feed(t)
            self.request(dict(pulse,number=i,sample=self.arm.count),t)
        self.feed(1.7)
        with self.assertRaisesRegex(ValueError,'前回の追従指令'):
            self.request(dict(pulse,number=7,sample=self.arm.count),1.7)
        self.assertEqual(len(self.issued),1)

    def test_follow_expiry_and_disturbance(self):
        pulse = self.begin()
        self.feed(1.25)
        self.feed(1.49)
        with self.assertRaises(ValueError):
            self.request(pulse,1.49)
        self.assertFalse(self.issued)
        self.request(dict(action='begin', joint=5, confirmed=True), 1.49)
        self.pose[1] += .8
        self.feed(1.6)
        self.jog.observe(self.arm, 1.6, True)
        self.assertIsNotNone(self.jog.follow)
        self.pose[1] += .2
        self.feed(1.7)
        self.jog.observe(self.arm, 1.7, True)
        self.assertIsNone(self.jog.follow)
        self.assertFalse(self.issued)

    def test_follow_rejects_out_of_range_and_unhealthy(self):
        for joint in (1, 6, -1):
            with self.assertRaises(ValueError):
                self.request(dict(action='begin', joint=joint, confirmed=True))
        for goal in (136, float('nan'), False):
            with self.assertRaises(ValueError):
                self.request(dict(self.begin(),goal=goal),1.12)
        pulse = self.begin()
        self.feed(1.1,(1,0,0))
        with self.assertRaises(ValueError):
            self.request(pulse, 1.11)
        self.assertFalse(self.issued)

    def test_flags_and_stale(self):
        for flags in [(0,0,0),(1,0,1),(0,1,1),(1,1,0)]:
            self.feed(1, flags)
            with self.assertRaises(ValueError):
                self.request(self.prepare)
        self.feed(1)
        self.assertTrue(blocked(self.arm, 1.5))
        with self.assertRaises(ValueError):
            self.request(self.prepare, link='disconnected')
        self.assertFalse(self.issued)

    def test_expiry_and_unsafe_actions(self):
        for update in [dict(sample=-1),dict(joint=6),dict(direction=0),dict(step=3),
                       dict(token='bad'),dict(joint=2),dict(step=1)]:
            self.move.update(self.request(self.prepare))
            with self.assertRaises(ValueError):
                self.request(dict(self.move, **update))
        self.move.update(self.request(self.prepare))
        for i in range(1, 110):
            self.feed(1+i/10)
        self.move.update(sample=self.arm.count)
        with self.assertRaises(ValueError):
            self.request(self.move, 12)
        self.arm.mode = 'lesson'
        with self.assertRaises(ValueError):
            self.request(self.prepare, 12)
        self.assertFalse(self.issued)

    def test_limits(self):
        for i in range(6):
            self.assertEqual(target_for([0]*7, i, -.5), -.5)
        self.assertEqual(target_for(self.pose, 1, 2), -89.1)
        for i, d in [(1, -1), (1, 1), (6, 1), (-1, 1), (2, 0), (3, float('nan'))]:
            with self.assertRaises(ValueError):
                target_for(self.pose, i, d)

    def test_activation_needs_both_power_acks_and_current_pose(self):
        a = Activation()
        self.feed(1.1, (0,0,0))
        with self.assertRaises(ValueError):
            a.check(self.arm,1.1,'power',104,self.pose)
        self.arm.fixed_zero = True
        a.check(self.arm,1.1,'power',104,self.pose)
        with self.assertRaises(ValueError):
            a.check(self.arm,1.1,'power',105,self.pose)
        a.observe(dict(seq=104,sent=True))
        a.observe(dict(seq=104,address=3,data={'recv_status':1}))
        a.observe(dict(seq=103,address=3,data={'exec_status':1}))
        for i in range(12,37):
            self.feed(i/10,(1,0,0))
        with self.assertRaises(ValueError):
            a.check(self.arm,3.6,'enable',105,self.pose)
        a.observe(dict(seq=104,address=3,data={'exec_status':1}))
        self.assertEqual(a.status(self.arm,3.6),'powered')
        with self.assertRaises(ValueError):
            a.check(self.arm,3.6,'enable',105,[0]*7)
        self.assertEqual(a.check(self.arm,3.6,'enable',105,self.pose),-6.6)
        a.observe(dict(seq=105,sent=True))
        a.observe(dict(seq=105,address=3,data={'recv_status':1}))
        self.feed(3.7,(1,1,0))
        self.assertEqual(a.status(self.arm,3.7),'enabled')
        with self.assertRaises(ValueError):
            a.check(self.arm,3.7,'enable',106,self.pose)

    def test_activation_no_retry_on_timeout_or_rejection(self):
        for failure in ('timeout','rejected'):
            a = Activation()
            self.feed(1.1,(0,0,0))
            self.arm.fixed_zero = True
            a.check(self.arm,1.1,'power',107,self.pose)
            if failure=='rejected':
                a.observe(dict(seq=107,sent=False))
            self.assertEqual(a.status(self.arm,6.5 if failure=='timeout' else 1.15),'failed')
            with self.assertRaises(ValueError):
                a.check(self.arm,1.2,'power',108,self.pose)

    def test_verified_constant_zero_firmware(self):
        pair = ['comm', 'servo']
        for source in [('comm','other','comm'), ('comm','servo','new'), ('new','servo','comm')]:
            self.assertFalse(verified_session(pair, *source))
        self.arm.fixed_zero = verified_session(pair, 'comm','servo','comm')
        for flags in [(0,0,0), (1,0,0), (0,1,0)]:
            self.feed(1, flags)
            self.assertTrue(blocked(self.arm, 1.1))
        self.feed(1, (1,1,0))
        self.assertFalse(blocked(self.arm, 1.1))
        self.assertTrue(blocked(self.arm, 1.6))
        self.move.update(self.request(self.prepare))
        self.arm.motor_fault = True
        with self.assertRaises(ValueError):
            self.request(self.move)
        self.assertFalse(self.issued)
        self.arm.motor_fault = False
        self.arm.fixed_zero = False
        self.assertTrue(blocked(self.arm, 1.1))
