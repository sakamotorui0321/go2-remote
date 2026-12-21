"""Offline tests for the deployed path, using no DDS writer or SSH."""
from go2_remote.d1_config import WIRED
import json
import unittest
from unittest.mock import Mock, patch

from go2_remote.arm import Arm
from go2_remote.d1_local import (LocalPlan, LocalRun, LEASE, command_ms, servo_seconds)
from go2_remote.d1_transport import bridge_script
from tests.test_d1_observation import Display, bridge


def sample(q, now=1.):
    a=Arm()
    a.fixed_zero=a.timing_verified=True
    a.flags=[1,1,0]
    a.rx=q[:]
    a.stamp=a.flags_at=now
    a.stable_since=0.
    return a


def simulate(q,req,*,feedback=.111,frozen=False,lag=0.,noise=0.,gaps=None):
    a=sample(q)
    p=LocalPlan(q,req)
    r=LocalRun(p,'k',200,1.)
    servo=q[:]
    pending=[None]*6
    trace=[]
    due=0.
    idx=0
    for n in range(int((p.timeout+1)/.005)):
        t=n*.005
        now=1+t
        for i,act in enumerate(pending):
            if act and not frozen:
                start,goal,at,duration=act
                servo[i]=start+(goal-start)*min(1.,max(0.,(t-at)/duration))
        if t+1e-8>=due:
            a.stamp=a.flags_at=now
            a.count+=1
            a.rx=[round(v+(noise if a.count%2 else -noise),1) for v in servo]
            due+=feedback if gaps is None else gaps[idx%len(gaps)]
            idx+=1
        if n%23==0:
            r.keep(n//23+1,now-.015,now)
        step=r.next(a,now)
        if step=='done':
            return trace,a.rx,r
        if not step:
            continue
        seq,i,x,ms=step
        gap=abs(a.rx[i]-x)
        pending[i]=(servo[i],x,t+lag,servo_seconds(gap,ms))
        trace.append((round(t,4),i,x,round(servo[i],4),ms,a.rx[i]))
        r.ack(dict(seq=seq,address=3,data=dict(recv_status=1)))
    raise AssertionError('no terminal event')


class LocalTests(unittest.TestCase):
    def setUp(self):
        self.q=[0.,-80.8,0.,0.,0.,0.,-13.5]
        self.req=dict(kind='axis',joint=1,speed=10,goal=6.2)

    def test_all_joints_ramp_and_rate(self):
        for i in range(6):
            for sign in (-1,1):
                req=dict(self.req,joint=i,goal=40*sign)
                rows,y,r=simulate([0.]*7,req)
                mid=[x for x in rows if 8<abs(x[2])<32]
                rate=abs((mid[-1][2]-mid[0][2])/(mid[-1][0]-mid[0][0]))
                self.assertAlmostEqual(rate,10,delta=.08)
                self.assertTrue(all(x[1]==i for x in rows))
                self.assertLessEqual(abs(y[i]-req['goal']),.25)
                self.assertTrue(all(b[0]-a[0]>=.09999 for a,b in zip(rows,rows[1:])))

    def test_j1_stall(self):
        with self.assertRaisesRegex(ValueError,'停滞'):
            simulate(self.q,self.req,frozen=True)
        rows,angles,run=simulate(self.q,self.req)
        self.assertAlmostEqual(angles[1],6.2,delta=.25)
        self.assertLessEqual(max(abs(c-y) for t,i,c,z,ms,y in rows),3.21)
        self.assertTrue(all(ms>=80 for t,i,c,z,ms,y in rows))

    def test_group_and_align(self):
        for count in range(2,7):
            request=dict(kind='group',speed=10,delta=[10.]*count+[0.]*(6-count))
            rows,angles,r=simulate([0.]*7,request)
            self.assertEqual(r.plan.speed,10)
            self.assertTrue(all(b[0]-a[0]>=r.plan.write_spacing-1e-6 for a,b in zip(rows,rows[1:])))
            for i in range(count):
                times=[r[0] for r in rows if r[1]==i]
                self.assertTrue(all(b-a>=.1-1e-6 for a,b in zip(times,times[1:])))
            self.assertLessEqual(max(abs(c-y) for t,i,c,z,ms,y in rows),3.21)
            self.assertEqual(set(a[1] for a in rows),set(range(count)))
            self.assertTrue(all(abs(x-10)<=.25 for x in angles[:count]))
        q=[-4.9,-91.1,90.5,0.,0.,0.,-13.5]
        rows,angles,r=simulate(q,dict(kind='align',speed=2))
        self.assertEqual([row[1] for row in rows],[1,2])
        self.assertEqual(angles[1:3],[-89.1,89.0])
        self.assertEqual(angles[6],-13.5)

    def test_merged_keep_stop_without_write(self):
        channel=Mock()
        channel.local.key='e'*32
        messages=[dict(local=k,key=channel.local.key) for k in ('keep','stop')]
        data=b''.join((json.dumps(m)+'\n').encode() for m in messages)
        with patch('select.select',return_value=([0],[],[])),patch('os.read',side_effect=[data,b'']):
            bridge['serve'](channel,0)
        self.assertEqual([json.loads(x.args[0]) for x in channel.dispatch.call_args_list],messages)
        channel.tick_local.assert_not_called()

    def new_pair(self):
        q=[0.,-88.,87.,60.,10.,40.,-12.]
        p=LocalPlan(q,dict(kind='group',delta=[0,0,0,12,0,-12],speed=10))
        run=LocalRun(p,'k',200,1.)
        run.keep(1,1.,1.)
        a=sample(q,1.2)
        a.count=1
        return run,a

    def test_same_measured_frame_and_shared_phase(self):
        run,a=self.new_pair()
        first=run.next(a,1.2)
        # The very small first ramp point may quantize to zero.
        if first is None and run.pair_due is None:
            a.stamp=a.flags_at=1.31
            a.count+=1
            first=run.next(a,1.31)
        t=a.stamp
        self.assertEqual(first[1],3)
        phase=run.phase
        self.assertIsNone(run.next(a,t+.021))
        run.ack(dict(address=3,seq=first[0]-1,data=dict(recv_status=1)))
        self.assertIsNone(run.next(a,t+.022))
        run.ack(dict(address=3,seq=first[0],data=dict(recv_status=1)))
        second=run.next(a,t+.023)
        self.assertEqual(second[1],5)
        self.assertEqual(run.phase,phase)
        self.assertAlmostEqual(first[2]-60.,40.-second[2])
        run.ack(dict(address=3,seq=second[0],data=dict(recv_status=1)))
        run.keep(2,t+.04,t+.04)
        self.assertIsNone(run.next(a,t+.11))
        self.assertIsNone(run.next(a,t+.20))
        self.assertEqual(run.count,2)

    def test_pair_waits_when_j3_reaches_lead_limit(self):
        run,a=self.new_pair()
        run.phase=.9334
        run.command[3],run.command[5]=67.3,32.7
        a.rx[3],a.rx[5]=64.9,33.8
        self.assertEqual(run.plan.at(run.phase+.1)[3],68.3)
        target=run.advance_group(a,.1)
        self.assertEqual(target[3:6:2],[68.1,31.9])
        self.assertLessEqual(target[3]-a.rx[3],3.20001)
        run.command=target[:]
        self.assertEqual(run.advance_group(a,.1),target)
        self.assertTrue(run.waiting)

    def test_pair_late_ack_and_source_change(self):
        for case in ('late','feedback','motor','identity','lease'):
            run,a=self.new_pair()
            run.phase=.12
            cmd=run.next(a,1.2)
            self.assertEqual(cmd[1],3)
            if case!='late':
                run.ack(dict(address=3,seq=cmd[0],data=dict(recv_status=1)))
            if case=='feedback':a.count+=1
            if case=='motor':a.motor_fault=True
            if case=='identity':a.fixed_zero=False
            if case=='lease':run.keep_at=.8
            with self.assertRaises(ValueError):
                run.next(a,1.28 if case=='late' else 1.225)
            self.assertEqual(run.count,1)

    def test_pair_stuck_axis_blankets_both(self):
        for frozen in (3,5):
            run,a=self.new_pair()
            with self.assertRaisesRegex(ValueError,'停滞'):
                for tick in range(800):
                    now=1.20+.005*tick
                    if tick%22==0:
                        run.keep(tick//22+2,now,now)
                        a.count+=1
                        a.stamp=a.flags_at=now
                        for i in (3,5):
                            if i!=frozen:a.rx[i]=run.command[i]
                    step=run.next(a,now)
                    if step:
                        run.ack(dict(address=3,seq=step[0],data=dict(recv_status=1)))
            for i in (3,5):
                self.assertLessEqual(abs(run.command[i]-run.plan.origin[i]),3.21)

    def finish_pair(self):
        r,a=self.new_pair()
        r.command=r.plan.target[:]
        r.finished_at=1.
        r.progress_at[3]=r.progress_at[5]=1.
        a.rx[:6]=r.command
        a.rx[5]+=.1
        return r,a

    def test_pair_stable_residual_requires_last_command_and_no_resend(self):
        for residual in (.1,.9,1.2):
            r,a=self.finish_pair()
            a.rx[3]-=residual
            result=None
            for n in range(1,23):
                now=1.+n*.111
                r.keep(n+1,now,now)
                a.stamp=a.flags_at=now
                a.count+=1
                if now>1.111+1.7 and residual==1.2:
                    with self.assertRaisesRegex(ValueError,'停滞'):
                        r.next(a,now)
                    break
                result=r.next(a,now)
                self.assertEqual(r.count,0)
                if result is not None:
                    self.assertEqual(result,'done')
                    if residual>.25:self.assertGreaterEqual(now-r.finished_at,1.35)
                    break
            self.assertEqual(result=='done',residual<1.2)
            self.assertEqual(r.residual,residual==.9)
            if r.residual:self.assertEqual(r.residuals,{3:.9,5:.1})

    def test_pair_terminal_drift_and_small_moves(self):
        r,a=self.finish_pair()
        for n in range(3):
            now=2.2+n*.111
            a.stamp=a.flags_at=r.keep_at=now
            a.count+=1
            a.rx[3]=r.plan.target[3]-.9+n*.1
            self.assertIsNone(r.next(a,now))
        self.assertEqual(r.stable,0)
        for dist in (.5,1.,2.):
            p=LocalPlan(a.rx,dict(kind='group',speed=10,delta=[0,0,0,dist,0,-dist]))
            r=LocalRun(p,'k',100,1.)
            self.assertFalse(r.endpoint_near(3,p.target[3]-.3))
            self.assertTrue(r.endpoint_near(5,p.target[5]+.1))

    def test_pair_forearm_duration_not_position(self):
        def duration(v,sign=1,last=False):
            r,a=self.new_pair()
            if sign<0:
                p=LocalPlan(a.rx,dict(kind='group',speed=10,delta=[0,0,0,-12,0,12]))
                r=LocalRun(p,'k',200,1.)
            r.phase=1.1
            r.velocity[3]=v*sign
            goal=r.plan.target[3] if last else round(a.rx[3]+sign*8,1)
            r.command[3]=goal-sign*1.1
            a.rx[3]=goal-sign*2.9
            step=r.issue(a,a.stamp,3,goal)
            self.assertEqual(step[1:3],(3,goal))
            return step[-1]
        steady=duration(8.)
        self.assertLess(steady,duration(8.,-1))
        self.assertLess(steady,duration(8.,last=True))
        self.assertGreaterEqual(steady,command_ms(2.9,10/.60))
        for v in (0.,-8.,12.):
            self.assertEqual(duration(v),command_ms(2.9,10.))

    def test_pair_timestamps_with_210ms_gaps(self):
        run,a=self.new_pair()
        rows,q,r=simulate(a.rx,dict(kind='group',delta=run.plan.delta,speed=10),
                          gaps=[.111]*6+[.209,.210]+[.111]*15)
        self.assertLessEqual(max(abs(x-y) for x,y in zip(q,r.plan.target)),.25)
        for a,b in zip(rows[::2],rows[1::2]):
            self.assertEqual((a[1],b[1]),(3,5))
            self.assertAlmostEqual(a[2]-60.,40.-b[2])
            self.assertLessEqual(b[0]-a[0],.075)
        self.assertTrue(all(abs(y-c)<=3.21 for t,i,c,z,ms,y in rows))

    def test_multi_preview_checks_model_and_rejects_changed_plan(self):
        with patch.dict(Display.__init__.__globals__,elapsed_clock=lambda:1.):
            v=Display(WIRED)
            v.ssh=Mock()
            v.ssh.poll.return_value=None
            v.matched=True
            v.rendered=1.
            v.remote_samples={1:1.,3:1.}
            v.arm=sample(self.q)
            v.meshes=Mock()
            v.meshes.check_group.return_value='モデルの重なり'
            req=dict(action='local_preview',pose=self.q,kind='group',speed=10,delta=[4,5,0,0,0,0])
            with self.assertRaisesRegex(ValueError,'重なり'):v.jog(req)
            v.meshes.check_group.return_value=''
            preview=v.jog(req)
            with self.assertRaisesRegex(ValueError,'経路'):
                v.jog(dict(req,action='local_start',delta=[3,4,0,0,0,0],confirmed=True,
                           sample=0,target=preview['target']))
            v.ssh.stdin.write.assert_not_called()

    def test_multiaxis_ack_backpressure(self):
        p=LocalPlan([0.]*7,dict(kind='group',delta=[10.]*6,speed=10))
        a=sample([0.]*7)
        run=LocalRun(p,'k',120,1.)
        run.keep(1,1.,1.)
        for n in range(1,12):
            now=1+n*.04
            a.stamp=a.flags_at=now
            a.count+=1
            if n==8: run.keep(2,now,now)
            run.next(a,now)
        self.assertEqual(run.count,1)
        a.stamp=a.flags_at=1.65
        with self.assertRaisesRegex(ValueError,'受信応答'): run.next(a,1.65)

    def test_input_limits(self):
        for req in [dict(self.req,joint=6),dict(self.req,speed=20),dict(self.req,goal=91),
                    dict(self.req,goal=float('nan')),dict(self.req,kind='align')]:
            with self.assertRaises(ValueError):LocalPlan(self.q,req)
        self.q[4]=115.6
        for req in (self.req,dict(kind='align',speed=2)):
            with self.assertRaisesRegex(ValueError,'J4'): LocalPlan(self.q,req)

    def test_lease_and_ack(self):
        p=LocalPlan(self.q,self.req)
        a=sample(self.q)
        r=LocalRun(p,'k',120,1.)
        self.assertIsNone(r.next(a,1.1))
        r.keep(1,1.1,1.1)
        with self.assertRaises(ValueError): r.keep(1,1.2,1.2)
        a.stamp=a.flags_at=1.6
        with self.assertRaisesRegex(ValueError,'操作信号'): r.next(a,1.6)
        r=LocalRun(p,'k',120,1.6)
        r.keep(1,1.6,1.6)
        r.next(a,1.71)
        a.count+=1
        step=r.next(a,1.82)
        self.assertTrue(step)
        with self.assertRaises(ValueError):r.ack(dict(address=3,seq=120,data={'recv_status':0}))
        a.stamp=a.flags_at=2.12
        r.keep(2,1.91,1.91)
        with self.assertRaisesRegex(ValueError,'受信応答'): r.next(a,2.24)

    def test_jetson_writer_limits_and_stop(self):
        dds=Mock()
        dds.step_joint.return_value=0
        dds.command_peer.return_value=b'a'
        ch=bridge['Channel'](dds,['a','b'],timing_verified=True)
        ch.emit=Mock()
        ch.sources={1:'b',3:'a'}
        ch.arm=sample(self.q)
        key='e'*32
        cmd=dict(local='start',origin=self.q,path=self.req,key=key,seq=100,stamp=1.)
        ch.local_control(cmd,'a',1.)
        self.assertFalse(dds.step_joint.called)
        ch.local_control(dict(local='keep',key=key,issued=1.01,number=1),'a',1.01)
        with patch('time.monotonic',return_value=1.11):
            ch.arm.stamp=ch.arm.flags_at=1.11
            ch.tick_local()
            ch.arm.count+=1
        with patch('time.monotonic',return_value=1.21):
            ch.tick_local()
            ch.local_control(dict(local='stop',key=key),'a',1.21)
            ch.tick_local()
        dds.step_joint.assert_called_once()
        self.assertEqual(dds.step_joint.call_args.args,(100,4,self.q[4],b'a',525))
        dds.step_sync.assert_not_called()
        dds.power_on.assert_not_called()
        with self.assertRaises(ValueError): ch.local_control(cmd,'a',1.22)

    @patch('go2_remote.d1_owner.save_trace')
    def test_pc_no_per_frame_command(self,save):
        with patch.dict(Display.__init__.__globals__,elapsed_clock=lambda:1.):
            v=Display(WIRED)
        v.ssh=Mock()
        v.ssh.poll.return_value=None
        v.matched=True
        v.rendered=1.
        v.remote_samples={1:1.,3:1.}
        v.offset=0.
        v.arm=sample(self.q)
        target=LocalPlan(self.q,self.req).target
        request=dict(action='local_start',**self.req,sample=0,pose=self.q,target=target,confirmed=True)
        with patch.dict(Display.__init__.__globals__,elapsed_clock=lambda:1.):
            with self.assertRaises(ValueError): v.jog(dict(request,confirmed=False))
            token=v.jog(request)['token']
            v.commit_view(v.view_epoch,0,None,'映像遅れ')
            v.last_remote=1.
            v.offset=-.015
            v.jog(dict(action='local_keep',token=token,number=1))
            v.jog(dict(action='local_keep',token=token,number=2))
            v.last_remote=1.04
            v.jog(dict(action='local_keep',token=token,number=3))
            self.assertTrue(v.snapshot()['local']['active'])
            v.local_watch(1.+LEASE+.01)
        calls=[json.loads(c.args[0]) for c in v.ssh.stdin.write.call_args_list]
        self.assertEqual([c['local'] for c in calls],['start','keep','keep','stop'])
        self.assertEqual([(c['number'],c['issued']) for c in calls[1:3]],[(1,1.),(2,1.04)])
        ch=LocalRun(LocalPlan(self.q,self.req),'k',300,1.)
        with self.assertRaisesRegex(ValueError,'操作信号'):
            ch.keep(1,1.015,1.009)
        ch.keep(1,calls[1]['issued'],1.009)
        ch.keep(2,calls[2]['issued'],1.052)
        self.assertNotIn('goal',calls[1])
        self.assertIsNone(v.local)
        self.assertIn(b'd1_local.py',bridge_script(['a'*32,'b'*32]))

    def test_actual_data_gap_and_foreign_joint(self):
        r=LocalRun(LocalPlan(self.q,self.req),'k',111,1.)
        r.keep(1,1.,1.)
        a=sample(self.q)
        self.assertIsNone(r.next(a,1.28))
        self.assertTrue(r.waiting)
        r.keep(2,1.28,1.28)
        with self.assertRaisesRegex(ValueError,'角度データ'): r.next(a,1.47)
        a.stamp=a.flags_at=1.5
        a.rx[4]=1.5
        with self.assertRaisesRegex(ValueError,'対象外'): r.next(a,1.5)
