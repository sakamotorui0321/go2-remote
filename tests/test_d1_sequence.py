"""Offline verification of same-position preparation and sequence interlocks."""
from go2_remote.d1_config import WIRED
import json
import unittest
from unittest.mock import Mock,patch
from go2_remote.d1_local import LocalPlan,LocalRun,servo_seconds
from go2_remote.d1_sequence import WristLesson
from tests.test_d1_local import sample
from tests.test_d1_observation import Display


class HoldTests(unittest.TestCase):
    def setup_run(self,q=None):
        q=q or [-134.8,-89.7,37.,87.,14.,13.,-12.]
        p=LocalPlan(q,dict(kind='axis',joint=3,speed=10,goal=50.))
        r=LocalRun(p,'k',32099,1.,prepare_hold=True)
        a=sample(q)
        return r,a

    def tick(self,r,a,n):
        t=1+n*.111
        a.stamp=a.flags_at=t
        a.count+=1
        r.keep(n,t,t)
        return r.next(a,t)

    def test_hold_then_motion_with_distinct_acks(self):
        r,a=self.setup_run()
        self.assertIsNone(r.next(a,1.01))
        holds=[]
        for n in range(1,18):
            step=self.tick(r,a,n)
            if not step:continue
            seq,i,x,ms=step
            if r.hold_ready:
                self.assertEqual(i,3)
                self.assertGreater(n,10)
                break
            self.assertNotIn(i,(3,6))
            self.assertEqual((x,ms),(a.rx[i],525))
            holds.append((seq,i))
            r.ack(dict(address=3,seq=seq,data=dict(recv_status=1)))
            self.assertIsNone(r.next(a,a.stamp+.05))
        else:self.fail('movement never started')
        self.assertEqual(holds,[(32099,4),(100,5),(101,2),(102,1),(103,0)])

    def test_recovery_is_one_inward_write_then_verified_hold(self):
        for sign in (-1,1):
            for fault in ('','freeze','jump','drift','lost_ack','rejected','stale','outside','lease'):
                with self.subTest(sign=sign,fault=fault):
                    q=[-135.3,-89.9,37.,14.,91.5*sign,13.,-12.]
                    p=LocalPlan(q,dict(kind='wrist',speed=2))
                    r=LocalRun(p,'k',32098,1.,prepare_hold=True)
                    a=sample(q)
                    commands=[]
                    self.assertIsNone(r.next(a,1.01))
                    failure=''
                    for n in range(1,65):
                        try:
                            if commands and fault!='freeze':
                                a.rx[4]=sign*(89.9 if fault=='jump' else max(89.9,round(abs(a.rx[4])-.2,1)))
                            if len(commands)==2:
                                if fault=='drift':a.rx[4]=sign*89.7
                                if fault=='outside':a.rx[4]=sign*90.1
                                if fault=='stale':a.timing_verified=False
                                if fault=='lease':r.next(a,a.stamp+.41)
                            step=self.tick(r,a,n)
                            if step=='done':break
                            if not step:continue
                            seq,i,goal,ms=step
                            self.assertNotIn(i,(0,6))
                            if i==4:
                                commands.append((goal,ms))
                                if len(commands)==2 and fault=='lost_ack':continue
                            ok=0 if len(commands)==2 and fault=='rejected' else 1
                            r.ack(dict(address=3,seq=seq,data=dict(recv_status=ok)))
                        except ValueError as exc:
                            failure=str(exc)
                            break
                    else:self.fail('no terminal state')
                    self.assertEqual(bool(failure),bool(fault),failure)
                    self.assertEqual(r.wrist_held,not fault)
                    self.assertEqual(len(commands),1 if fault in ('freeze','jump') else 2)
                    self.assertEqual(commands[0][0],sign*89.8)
                    self.assertGreaterEqual(servo_seconds(1.7,commands[0][1]),.85)
                    if len(commands)==2:
                        self.assertEqual(commands[1],(sign*89.9,525))
                        self.assertGreaterEqual(r.wrist_hold_at-r.wrist_due,.2)
                    if not fault:self.assertGreaterEqual(a.stamp-r.wrist_hold_at,.725)

    def test_entry_fixed_limits_and_latest_sample(self):
        q=[0.,-89.,35.,10.,91.5,12.,-13.]
        req=dict(kind='wrist',speed=2)
        for bad in (dict(req,speed=10),dict(req,goal=91.),dict(req,joint=3),dict(kind='align',speed=2)):
            with self.assertRaises(ValueError):LocalPlan(q,bad)
        for y in (90.,91.6,115.3,-115.3):
            with self.assertRaises(ValueError):LocalPlan(q[:4]+[y]+q[5:],req)
        p=LocalPlan(q,req)
        r=LocalRun(p,'k',100,1.)
        a=sample(q)
        a.rx[4]=91.6
        with self.assertRaises(ValueError):self.tick(r,a,1)
        self.assertFalse(r.count)
        q[4]=90.
        p=LocalPlan(q,dict(kind='axis',joint=4,speed=10,goal=0.))
        r=LocalRun(p,'k',100,1.,prepare_hold=True)
        a=sample(q)
        a.rx[4]=90.1
        with self.assertRaises(ValueError):self.tick(r,a,1)
        self.assertFalse(r.count)

    def test_missing_ack_or_disturbance_never_advances(self):
        for case in ('no_ack','drift','disconnect','negative_ack','lease','bad_sample'):
            r,a=self.setup_run()
            seq,*_=self.tick(r,a,1)
            with self.assertRaises(ValueError):
                if case=='negative_ack':
                    r.ack(dict(address=3,seq=seq,data=dict(recv_status=0)))
                if case!='no_ack':r.ack(dict(address=3,seq=seq,data=dict(recv_status=1)))
                if case=='drift':a.rx[4]+=1.
                if case=='disconnect':a.fixed_zero=False
                if case=='lease':r.next(a,1.6)
                if case=='bad_sample':a.rx[5]+=.01
                for n in range(2,8):self.tick(r,a,n)
            self.assertEqual(r.count,1)

    def test_outside_pose_never_clamped(self):
        with self.assertRaisesRegex(ValueError,'J4'):
            self.setup_run([0,0,0,0,115.2,0,-13.5])
        r,a=self.setup_run([0,-90.5,0,0,12.,4.,-13.5])
        self.assertNotIn(1,r.plan.hold_axes)
        self.assertNotIn(6,r.plan.hold_axes)

    def test_held_joint_limit_and_short_post_hold_wait(self):
        r,a=self.setup_run([0.,0.,0.,87.,89.9,13.7,-13.6])
        first=self.tick(r,a,1)
        self.assertEqual(first[1],4)
        a.rx[4]=90.1
        with self.assertRaisesRegex(ValueError,'可動範囲外'):self.tick(r,a,2)
        r,a=self.setup_run()
        for n in range(1,12):
            s=self.tick(r,a,n)
            if s:r.ack(dict(address=3,seq=s[0],data=dict(recv_status=1)))
            self.assertFalse(r.hold_ready)
        self.assertEqual(r.hold_stable,2)
        self.tick(r,a,12)
        self.assertTrue(r.hold_ready)


class SequenceTests(unittest.TestCase):
    def setUp(self):
        self.t=10.
        for p in (patch.dict(Display.__init__.__globals__,elapsed_clock=lambda:self.t),
                  patch.dict(Display.local_end.__globals__,save_trace=Mock())):
            p.start()
            self.addCleanup(p.stop)
        v=self.v=Display(WIRED)
        v.ssh=Mock()
        v.ssh.poll.return_value=None
        v.matched=True
        v.rendered=self.t
        v.remote_samples={1:self.t,3:self.t}
        v.meshes=Mock()
        v.meshes.check_group.return_value=''
        self.q=[0.,-55.,50.,0.,0.,0.,-13.5]
        v.arm=sample(self.q,self.t)
        self.req=dict(action='local_preview',kind='program',program='sweep',speed=10,pose=self.q)

    def begin(self):
        preview=self.v.jog(self.req)
        self.v.ssh.stdin.write.assert_not_called()
        self.go=dict(self.req,action='local_start',confirmed=True,sample=0,target=preview['target'])
        self.token=self.v.jog(self.go)['token']
        self.target=preview['steps'][0]['target']+[self.q[6]]

    def finish(self,settled=True):
        self.v.arm.rx=self.target[:]
        self.v.local_input(dict(local_status=self.token,active=False,settled=settled,
                         result='test',measured=self.target),self.t,self.t)

    def sent(self):
        return [json.loads(c.args[0]) for c in self.v.ssh.stdin.write.call_args_list]

    def tick(self,n):
        self.t+=.125
        v=self.v
        v.arm.stamp=v.arm.flags_at=v.rendered=self.t
        v.remote_samples={1:self.t,3:self.t}
        v.jog(dict(action='local_keep',number=n,token=self.token))

    def test_preview_changed_expired_or_collision(self):
        v=self.v
        v.meshes.check_group.return_value='モデルの重なり'
        with self.assertRaisesRegex(ValueError,'重なり'):v.jog(self.req)
        v.meshes.check_group.return_value=''
        plan=v.jog(self.req)
        go=dict(self.req,action='local_start',confirmed=True,sample=0,target=plan['target'])
        with self.assertRaisesRegex(ValueError,'全経路'):v.jog(dict(go,program='wrist'))
        v.jog(self.req)
        self.t+=31.
        v.arm.stamp=v.arm.flags_at=v.rendered=self.t
        with self.assertRaisesRegex(ValueError,'全経路'):v.jog(go)
        v.ssh.stdin.write.assert_not_called()

    def test_no_transition_after_stop_or_fault(self):
        self.begin()
        self.finish(False)
        self.assertIsNone(self.v.local)
        self.assertEqual(len(self.sent()),1)

    def test_wrist_hold_proof_required_to_advance(self):
        q=[-135.3,-89.9,37.,14.,91.5,13.,-12.]
        self.v.arm.rx=q[:]
        self.req['pose']=q
        with self.assertRaises(ValueError):
            self.v.jog(dict(self.req,kind='wrist',speed=2))
        self.begin()
        self.assertEqual(self.sent()[0]['path'],dict(kind='wrist',speed=2))
        self.finish(True)
        self.assertIsNone(self.v.local)
        self.assertIn('保持',self.v.local_result)
        self.assertEqual(len(self.sent()),1)

    def test_legacy_steps_cannot_skip_recovery(self):
        from tests.test_d1_observation import bridge
        q=[-135.3,-89.9,37.,14.,91.5,13.,-12.]
        self.v.arm.rx=q
        dds=Mock()
        ch=bridge['Channel'](dds,['a','b'],timing_verified=True)
        ch.arm=self.v.arm
        for i in (3,4):
            with self.assertRaisesRegex(ValueError,'J4'):
                self.v.jog(dict(action='prepare',confirmed=True,joint=i,step=2))
            with self.assertRaisesRegex(ValueError,'J4'):
                ch.motion(dict(joint=i,delta=-2.,target=q[i]-2.),100,self.t,b'a')
        self.assertFalse(self.sent())
        dds.step_joint.assert_not_called()

    def test_dropped_wrist_display_is_never_a_live_plan(self):
        q=[-135.3,-89.9,37.,14.,115.3,13.,-12.]
        self.v.arm.rx=q[:]
        self.req['pose']=q
        self.assertTrue(self.v.state()['local']['wrist_rehearsal'])
        with self.assertRaisesRegex(ValueError,'25.3'):self.v.jog(self.req)
        req=dict(self.req,action='wrist_lesson')
        with self.assertRaises(ValueError):self.v.command(dict(req,pose=self.q))
        for name in ('sweep','wrist','reach'):
            lesson=WristLesson(q,dict(req,program=name))
            self.assertEqual(lesson.at(0),q[:6])
            self.assertAlmostEqual(lesson.at(13.5)[4],89.8)
            self.assertAlmostEqual(lesson.at(14.)[4],89.8)
            self.assertEqual(lesson.at(24.)[:4],q[:4])
            self.assertEqual(lesson.at(lesson.duration),[-115.,-55.,37.,14.,0.,13.])
        self.v.command(req)
        self.assertEqual(self.v.arm.mode,'lesson')
        self.assertIsNone(self.v.checked_program)
        self.assertEqual(self.v.arm.rx,q)
        self.assertFalse(self.sent())

    def test_terminal_measurement_precedes_pc_update(self):
        self.begin()
        q=self.q[:]
        q[4]=1.4
        self.v.local_input(dict(local_status=self.token,active=False,settled=False,
                               result='J4',measured=q),self.t,self.t)
        self.assertEqual(self.v.local_trace['final'],q)
        self.assertEqual(self.v.local_trace['samples'][-1]['measured'],q)
        self.assertEqual(self.v.arm.rx[4],0.)

    def test_no_start_on_late_geometry_return(self):
        self.begin()
        self.finish()
        run=self.v.local
        self.v.jog(dict(action='local_stop',token=self.token))
        self.v.check_transition(run)
        self.assertIsNone(self.v.local)
        self.assertEqual(len(self.sent()),1)

    def test_each_segment_requires_geometry_and_renewed_keep(self):
        self.begin()
        self.finish()
        r=self.v.local
        r['checking']=True
        self.v.check_transition(r)
        for n in range(1,9):self.tick(n)
        self.assertEqual(len(self.sent()),1)
        self.tick(9)
        self.assertEqual(len(self.sent()),2)
        self.assertNotEqual(self.sent()[1]['key'],self.token)
        self.assertEqual(self.sent()[1]['origin'],self.target)
        self.assertEqual(self.sent()[1]['local'],'start')
        self.tick(10)
        self.assertEqual(self.sent()[2]['number'],1)
        self.assertEqual(self.sent()[2]['key'],self.sent()[1]['key'])

    def test_step_geometry_cannot_be_skipped(self):
        self.begin()
        self.finish()
        self.v.meshes.check_group.return_value='モデルの重なり'
        r=self.v.local
        r['checking']=True
        self.v.check_transition(r)
        with self.assertRaisesRegex(ValueError,'重なり'):self.tick(1)
        self.assertIsNone(self.v.local)
        self.assertEqual(len(self.sent()),1)

    def test_nonmoving_axis_drift_applies_across_planned_segments(self):
        self.begin()
        self.target[4]=.9
        self.finish()
        run=self.v.local
        self.assertIsNotNone(run)
        self.v.check_transition(run)
        self.assertNotIsInstance(run['prepared'],str)

    def test_nonmoving_axis_drift_reaches_one_degree(self):
        self.begin()
        self.target[4]=1.
        self.finish()
        self.assertIsNone(self.v.local)
        self.assertEqual(len(self.sent()),1)

    def test_shorter_wrist_return_only_after_settling(self):
        self.req['program']='wrist'
        self.begin()
        self.target[3]-=.9
        self.target[5]+=.1
        self.finish()
        r=self.v.local
        self.v.check_transition(r)
        q,plan,path=r['prepared']
        self.assertEqual(plan.axes,[3,5])
        self.assertEqual(plan.delta[3::2],[-11.1,11.9])
        self.assertEqual(plan.target,self.q[:6])
        self.assertEqual(len(self.sent()),1)

    def test_align_axis_cannot_be_added_after_preview(self):
        q=[0.,-55.,50.,134.4,10.,134.9,-13.5]
        self.v.arm.rx=q[:]
        self.req.update(program='wrist',pose=q)
        self.begin()
        self.target[3]=134.6
        self.finish()
        r=self.v.local
        self.v.check_transition(r)
        self.assertIn('確認時',r['prepared'])
        self.assertEqual(len(self.sent()),1)

    def test_drift_or_missing_lease_between_segments(self):
        self.begin()
        self.finish()
        self.v.arm.rx[4]+=.4
        self.v.local_watch(self.t+.1)
        self.assertIsNone(self.v.local)
        self.assertEqual(len(self.sent()),1)

    def test_practice_is_separate(self):
        v=self.v
        with self.assertRaises(ValueError):
            v.command(dict(action='program_lesson',program='sweep',speed=10))
        v.command(dict(action='select',index=3))
        for name in ('sweep','reach','wrist'):
            v.command(dict(action='program_lesson',program=name,speed=10))
            self.assertIsInstance(v.arm.rehearsal,Display.command.__globals__['ProgramLesson'])
            self.assertTrue(v.arm.running)
            self.t+=v.arm.rehearsal.duration+1
            self.assertFalse(v.snapshot()['running'])
            self.assertEqual(v.arm.rx,self.q)
        v.ssh.stdin.write.assert_not_called()
