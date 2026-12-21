"""Offline whole-degree drift and timed inward return regression tests."""
from go2_remote.d1_config import WIRED
from ctypes import c_float
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from go2_remote.d1_jog import LIMITS, idle_degrees
from go2_remote.d1_local import LocalPlan, LocalRun, inward_targets, servo_seconds
from go2_remote.d1_program import build_inward
from tests.test_d1_local import sample
from tests.test_d1_observation import Display


Q=[134.8,0.,90.1,15.,-75.,13.,-12.]


def tick(run,arm,n):
    now=1.+n*.111
    arm.stamp=arm.flags_at=now
    arm.count+=1
    run.keep(n,now,now)
    return run.next(arm,now)


def ack(run,cmd):
    run.ack(dict(address=3,seq=cmd[0],data=dict(recv_status=1)))


class IdleTests(unittest.TestCase):
    def test_quantise_distance_after_subtraction(self):
        for a in (-134.9,-90.1,-1.,-.6,.9,75.4,134.9):
            for sign in (-1,1):
                for n in (0,1,3,4,6,7,8,9,10,11,19,20):
                    y=c_float(a+sign*n/10).value
                    self.assertEqual(idle_degrees(y,c_float(a).value),n//10)
        self.assertEqual(idle_degrees(-.1,-1.),0)
        self.assertEqual(idle_degrees(1.1,.9),0)

    def test_prior_preparation_drift_and_cumulative_stop(self):
        q=[134.,-1.5,89.,15.,-76.,13.,-12.]
        p=LocalPlan(q,dict(kind='axis',joint=3,speed=10,goal=30.))
        r=LocalRun(p,'sim',100,1.,prepare_hold=True)
        a=sample(q)
        moved=False
        for n in range(1,19):
            a.rx[4]=round(q[4]+min(.9,(n-1)*.1),1)
            a.rx[1]=round(q[1]+min(.3,(n-1)*.1),1)
            cmd=tick(r,a,n)
            if cmd:
                ack(r,cmd)
                if r.hold_ready:
                    self.assertEqual(cmd[1],3)
                    moved=True
                    break
        self.assertTrue(moved)
        a.rx[4]=q[4]+1.
        with self.assertRaisesRegex(ValueError,'J4.*1°'):tick(r,a,n+1)

    def test_held_is_an_independent_reference(self):
        q=[0.,0.,0.,0.,-.4,0.,-13.]
        r=LocalRun(LocalPlan(q,dict(kind='axis',joint=0,speed=10,goal=10.)),'sim',100,1.,prepare_hold=True)
        a=sample(q)
        a.rx[4]=-.6
        cmd=tick(r,a,1)
        self.assertEqual(cmd[1:3],(4,-.6))
        ack(r,cmd)
        a.rx[4]=.4
        with self.assertRaisesRegex(ValueError,'J4'):tick(r,a,2)

    def test_active_joint_and_gripper_are_not_rounded(self):
        for i in (0,6):
            q=[0.]*7
            r=LocalRun(LocalPlan(q,dict(kind='axis',joint=0,speed=10,goal=10.)),'s',100,1.,prepare_hold=True)
            a=sample(q)
            a.rx[i]=.3
            with self.assertRaises(ValueError):tick(r,a,1)
            self.assertEqual(r.count,0)


class InwardTests(unittest.TestCase):
    req=dict(kind='inward',joint=2,speed=2)

    def test_fixed_target_and_guarded_wrist(self):
        self.assertEqual(inward_targets(Q),{2:88.})
        q=Q[:]
        q[4]=91.5
        self.assertEqual(inward_targets(q),{4:88.})
        for req in (self.req,dict(self.req,joint=4),dict(self.req,goal=88.),
                    dict(self.req,speed=10),dict(self.req,joint=6),dict(self.req,joint=True)):
            with self.assertRaises(ValueError):LocalPlan(q,req)
        for y in (89.9,90.,91.6,115.3):
            with self.assertRaises(ValueError):LocalPlan(Q[:2]+[y]+Q[3:],self.req)

    def simulate(self,i,signed,offset=0.,freeze=False):
        q=[0.,0.,0.,0.,0.,0.,-13.6]
        q[i]=c_float(signed).value
        p=LocalPlan(q,dict(self.req,joint=i))
        r=LocalRun(p,'s',100,1.,prepare_hold=True)
        a=sample(q)
        issued=[]
        for n in range(1,100):
            now=1.+n*.111
            if issued and not freeze:
                start,target,at,dt=issued[-1]
                residual=offset if start>0 else -offset
                a.rx[i]=c_float(round(start+(target+residual-start)*min(1.,(now-at)/dt),1)).value
            try:
                cmd=tick(r,a,n)
            except ValueError as exc:
                if not freeze:raise
                self.assertEqual(len(issued),1)
                self.assertIn('停滞',str(exc))
                return
            if cmd=='done':
                self.assertFalse(freeze)
                self.assertGreaterEqual(len(issued),2)
                self.assertEqual(abs(issued[-1][1]),LIMITS[i]-2.)
                self.assertLess(abs(a.rx[i]),LIMITS[i]-.5)
                return
            if not cmd:continue
            ack(r,cmd)
            _,j,y,ms=cmd
            self.assertNotEqual(j,6)
            if not r.hold_ready:
                self.assertNotEqual(i,j)
                continue
            self.assertEqual(j,i)
            self.assertGreater(y*a.rx[i],0.)
            self.assertLessEqual(abs(y),LIMITS[i])
            self.assertLess(abs(y),abs(a.rx[i]))
            gap=abs(a.rx[i]-y)
            self.assertLessEqual(gap,1.70001)
            dt=servo_seconds(gap,ms)
            self.assertGreaterEqual(dt,gap/2.)
            if issued:self.assertGreaterEqual(now,issued[-1][2]+issued[-1][3])
            issued.append((a.rx[i],y,now,dt))
        self.fail('no terminal state')

    def test_each_side_all_non_wrist_axes(self):
        for i in (0,1,2,3,5):
            for sign in (-1,1):
                for excess in (.1,.5,1.1,1.5):
                    for residual in (0.,.5):
                        with self.subTest(axis=i,sign=sign,excess=excess,residual=residual):
                            self.simulate(i,(LIMITS[i]+excess)*sign,residual)
        self.simulate(2,90.1,freeze=True)

    def test_preflight_one_use_and_rejection(self):
        with patch.dict(Display.__init__.__globals__,elapsed_clock=lambda:10.):
            v=Display(WIRED)
        v.arm=sample(Q,10.)
        v.ssh=Mock()
        v.ssh.poll.return_value=None
        v.matched=True
        v.rendered=10.
        v.remote_samples={1:10.,3:10.}
        v.meshes=Mock()
        req=dict(action='fold_preview',index=2,value=88.)
        go=dict(self.req,action='local_start',confirmed=True,pose=Q,sample=0,
                target=Q[:2]+[88.]+Q[3:6])
        with patch.dict(Display.__init__.__globals__,elapsed_clock=lambda:10.):
            with self.assertRaises(ValueError):v.jog(go)
            v.meshes.check_group.return_value='重なり'
            self.assertFalse(v.command(req)['clear'])
            with self.assertRaises(ValueError):v.jog(go)
            v.meshes.check_group.return_value=''
            self.assertTrue(v.command(req)['clear'])
            with self.assertRaises(ValueError):
                v.jog(dict(action='prepare',joint=2,step=2,confirmed=True))
            with self.assertRaises(ValueError):v.jog(dict(go,joint=0))
            with self.assertRaises(ValueError):v.jog(go)
            self.assertTrue(v.command(req)['clear'])
            v.ssh.stdin.write.assert_not_called()
            self.assertTrue(v.jog(go)['token'])
            self.assertIsNone(v.checked_inward)
            self.assertEqual(v.local['plan'].axes,[2])

    def test_edge_pose_and_wrist_with_real_meshes(self):
        archive=Path(__file__).resolve().parents[1]/'artifacts/d1-check-20261216/d1_model.zip'
        if not archive.is_file():
            self.skipTest('D1 model unavailable')
        try:
            from go2_remote.d1_fold import FoldMeshes
        except ModuleNotFoundError as exc:
            self.skipTest(str(exc))
        mesh=FoldMeshes(archive)
        self.assertEqual(build_inward(Q,2,mesh)['target'][2],88.)
        q=[-135.3,-89.9,37.,14.,91.5,13.,-12.]
        self.assertEqual([s['target'][4] for s in build_inward(q,4,mesh)['steps']],[89.8,88.])
        with self.assertRaisesRegex(ValueError,'重なり'):
            build_inward([0.,-91.1,90.4,0.,0.,0.,-13.6],2,mesh)
