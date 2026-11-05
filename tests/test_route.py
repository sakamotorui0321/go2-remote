import math
import unittest

from go2_remote.control import MotionLease, ZERO
from go2_remote.route import RoundTrip, PoseUnavailable


class RoundTripTests(unittest.TestCase):
    def test_closed_loop_and_final_heading(self):
        now = 100.
        sent = []
        lease = MotionLease(sent.append, clock=lambda: now, start=False)
        lease.sim_pose = (1., 2., 2.8)
        reply = lease.command({'action':'arm'})
        phases = set()
        for _ in range(1800):
            reply = lease.command(dict(action='hold', direction='round-trip', **reply))
            if reply.get('done'):
                break
            phases.add(reply['stage'])
            lease.tick()
            now += .05
        self.assertTrue(reply.get('done'))
        self.assertEqual(len(phases), 3)
        x,y,yaw = lease.sim_pose
        self.assertLess(math.hypot(x-1.,y-2.), .061)
        self.assertLess(abs(math.remainder(yaw-2.8-math.pi,2*math.pi)), .08)
        self.assertEqual(sent[-1], ZERO)

    def test_loss_of_pose_revokes_lease(self):
        class Output(list):
            __call__ = list.append
            def route_pose(self, now):
                if now > 10.2:
                    raise ValueError('stale')
                return (0.,0.,0.)
        out = Output()
        now = 10.
        lease = MotionLease(out, clock=lambda: now, start=False, mode='live')
        reply = lease.command({'action':'arm'})
        reply = lease.command(dict(action='hold', direction='round-trip', **reply))
        lease.tick()
        now += .25
        with self.assertRaisesRegex(ValueError,'stale'):
            lease.command(dict(action='hold', direction='round-trip', **reply))
        self.assertIsNone(lease.token)
        self.assertEqual(out[-1], ZERO)

    def test_no_progress_or_pose_jump_aborts(self):
        for pose, t in [((0.,0.,0.),4.), ((1.,0.,0.), .1)]:
            route = RoundTrip((0.,0.,0.),0.)
            route.step((0.,0.,0.),0.)
            with self.assertRaises(ValueError):
                route.step(pose,t)


class SelectedRouteTests(unittest.TestCase):
    def setUp(self):
        class Output(list):
            __call__ = list.append
            sample = (0.,0.,0.)
            def route_pose(self, now):
                if self.sample is None:
                    raise PoseUnavailable()
                return self.sample
        self.out = Output()
        self.now = 10.
        self.lease = MotionLease(self.out, clock=lambda:self.now, start=False, mode='live')
        self.reply = self.lease.command({'action':'arm'})

    def pump(self, sample):
        self.now += .1
        self.out.sample = sample
        self.reply = self.lease.command(dict(self.reply, action='hold', direction='route', route='straight-1m'))
        self.lease.tick()

    def pause(self):
        for i in range(11):
            self.pump((i*.05,0.,0.))
        for _ in range(50):
            self.pump(None)
            self.assertEqual(self.lease.velocity, ZERO)

    def test_resume_remaining_distance(self):
        self.pause()
        for i in range(10,21):
            self.pump((i*.05,0.,0.))
            if self.reply.get('done'):
                break
        self.assertTrue(self.reply.get('done'))
        self.assertEqual(self.out[-1], ZERO)

    def test_explicit_stop_during_pause_cannot_resume(self):
        self.pause()
        self.lease.command({'action':'stop','token':self.reply['token']})
        with self.assertRaisesRegex(ValueError,'lease_expired'):
            self.pump((.5,0.,0.))

    def test_odom_reset_on_recovery_aborts(self):
        self.pause()
        with self.assertRaises(ValueError):
            self.pump((0.,0.,0.))
        self.assertIsNone(self.lease.token)
