"""Offline planner regressions, including optional full D1 mesh checks."""
from pathlib import Path
import unittest
import zipfile

from go2_remote.d1_local import LocalPlan
from go2_remote.d1_program import _tool, build_program, check_step


FOLDED = [0, -85, 85, 0, 0, 0, -13.6]
READY = [0, -55, 50, 0, 0, 0, -13.6]
NEAR_LIMITS = [-134.7, -89.8, 37., 16., 14., 13., -12.]
ARCHIVE = Path(__file__).resolve().parents[1]/'artifacts/d1-check-20261216/d1_model.zip'


def request(name='sweep', speed=10, **kwargs):
    return dict(kind='program', program=name, speed=speed, **kwargs)


class MeshSpy:
    def __init__(self, reject=None):
        self.calls = []
        self.reject = reject

    def check_group(self, a, b):
        self.calls.append((a[:], b[:]))
        return 'モデルの移動経路で重なります' if self.reject == len(self.calls) else ''


class ProgramTests(unittest.TestCase):
    def test_demos_round_trip_at_every_speed(self):
        for speed, amplitude in ((2, 2), (5, 6), (10, 12)):
            for name, label, pair in (('sweep', '左右スイング', [0, 5]),
                                      ('reach', 'リーチ', [1, 2]),
                                      ('wrist', '手首の回転', [3, 5])):
                with self.subTest(name=name, speed=speed):
                    q = FOLDED[:]
                    steps = build_program(q, request(name, speed))
                    self.assertEqual(q, FOLDED)
                    self.assertEqual([s['path']['joint'] for s in steps[:-2]], [2, 1])
                    self.assertEqual(steps[-3]['target'], READY[:6])
                    self.assertEqual(steps[-2]['label'], label)
                    for step in steps:
                        plan = LocalPlan(q, step['path'])
                        self.assertEqual(step['target'], plan.target)
                        self.assertEqual(step['duration'], plan.duration)
                        self.assertEqual(len(step['target']), 6)
                        if plan.kind == 'group':
                            self.assertEqual(plan.axes, pair)
                            self.assertTrue(plan.paired)
                            self.assertEqual(max(map(abs, plan.delta)), amplitude)
                            self.assertEqual([plan.peak[i] for i in pair], [speed]*2)
                        q = step['target']+[q[-1]]
                    self.assertEqual(q, READY)

    def test_near_limits_wrist_first_base_after_shoulder(self):
        spy = MeshSpy()
        steps = build_program(NEAR_LIMITS, request('wrist'), spy)
        self.assertEqual([s['path'].get('joint', s['path']['kind']) for s in steps],
                         [4, 'align', 1, 0, 'group', 'group'])
        self.assertEqual(steps[1]['path']['speed'], 2)
        self.assertEqual(steps[-1]['target'], [-115., -55., 37., 16., 0., 13.])
        # Include both independent axis orders within the short alignment.
        self.assertEqual(len(spy.calls), len(steps)+4)
        self.assertIn(([-134.7, -89., 37., 16., 0., 13.], steps[1]['target']), spy.calls)
        self.assertIn(([-134., -89.8, 37., 16., 0., 13.], steps[1]['target']), spy.calls)
        for index in range(1, len(spy.calls)+1):
            with self.assertRaisesRegex(ValueError, '重なり'):
                build_program(NEAR_LIMITS, request('wrist'), MeshSpy(reject=index))

    def test_custom_relative_to_prepared_pose_no_return(self):
        delta = [5, 3, -3, 0, 0, 0]
        steps = build_program(FOLDED, request('custom', delta=delta))
        delta[0] = 9
        self.assertEqual(steps[-1]['path']['delta'][0], 5)
        self.assertEqual([s['path']['kind'] for s in steps], ['axis', 'axis', 'group'])
        self.assertEqual(steps[-1]['target'], [5, -52, 47, 0, 0, 0])
        self.assertEqual(len(build_program(READY, request('wrist'))), 2)

    def test_no_blind_correction_or_j6(self):
        for origin in (FOLDED[:-1], FOLDED+[0], [0, -85, 85, 0, 115.6, 0, 0],
                       [0, -92, 0, 0, 10, 0, 0], [0, 0, 0, 0, 90.2, 0, 0],
                       [0, 0, 0, False, 0, 0, 0], [0, 0, 0, 0, 0, 0, float('nan')]):
            spy = MeshSpy()
            with self.assertRaises(ValueError):
                build_program(origin, request(), spy)
            self.assertFalse(spy.calls)
        for value in (None, {}, request('bad'), request(speed=10.), request(speed=True),
                      request('custom'), request('custom', delta=[0.]*6),
                      request('custom', delta=[1, 1, 0, 0, 0, 0, 1]),
                      request('custom', delta=[1, 1, 0, 0, 0, True]),
                      request('custom', 5, delta=[1, 7, 0, 0, 0, 0]),
                      request('sweep', delta=[0.]*6)):
            with self.assertRaises(ValueError):
                build_program(READY, value)
        self.assertEqual(build_program(FOLDED, request()), build_program(FOLDED[:6]+[60], request()))

    def test_low_sweep_and_midpoint_are_blocked(self):
        q = [0, -85, 85, 0, 12, 0, -13]
        step = dict(kind='axis', joint=0, goal=3, speed=10)
        check_step(READY, step, MeshSpy())
        with self.assertRaisesRegex(ValueError, '台座'):
            check_step(q, step, MeshSpy())
        q = [0, -85, 73, 0, 40, -10, 0]
        self.assertGreater(_tool(q)[0], 65.)
        self.assertGreater(_tool(q[:5]+[130])[0], 65.)
        with self.assertRaisesRegex(ValueError, '移動経路で手先が低い'):
            check_step(q, dict(kind='axis', joint=5, goal=130, speed=5), MeshSpy())
        with self.assertRaisesRegex(ValueError, '手先が低い'):
            build_program([0, 60, 0, 0, 0, 0, 0], request())
        with self.assertRaisesRegex(ValueError, '手先が下'):
            build_program(READY, request('custom', delta=[0, 15, 15, 0, 15, 0]))

    def test_steep_start_exception_only_for_verified_rising_wrist(self):
        q = [0, 0, 0, 0, 45, 0, -13]
        plan = build_program(q, request(), MeshSpy())
        self.assertEqual(plan[0]['path'], dict(kind='axis', joint=4, goal=0., speed=10))
        with self.assertRaisesRegex(ValueError, '下を向き'):
            build_program(q, request())
        with self.assertRaisesRegex(ValueError, '重なり'):
            build_program(q, request(), MeshSpy(reject=1))
        for joint, goal in ((4, 10), (2, -20), (0, 10)):
            with self.assertRaisesRegex(ValueError, '下を向き'):
                check_step(q, dict(kind='axis', joint=joint, goal=goal, speed=2), MeshSpy())
        with self.assertRaisesRegex(ValueError, '手先が下がる'):
            build_program([0, -5, 30, 0, 60, 45, 0], request(), MeshSpy())
        with self.assertRaisesRegex(ValueError, '手先が低い'):
            build_program([0, -75, 75, 0, 40, 45, 0], request(), MeshSpy())


class ProgrammeMeshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not ARCHIVE.is_file():
            raise unittest.SkipTest('D1 model unavailable')
        try:
            import numpy as np
            from go2_remote.d1_fold import FoldMeshes
        except ModuleNotFoundError as exc:
            raise unittest.SkipTest(str(exc))
        cls.meshes, cls.np = FoldMeshes(ARCHIVE), np

    def test_real_meshes(self):
        for q in (FOLDED, NEAR_LIMITS, [0, -90, 90, 0, 0, 0, -13.6],
                  [0, -85, 85, 0, 12, 0, 0], [0, 0, 0, 0, 45, 0, 0]):
            for name in ('sweep', 'reach', 'wrist'):
                with self.subTest(q=q, name=name):
                    steps = build_program(q, request(name), self.meshes)
                    self.assertEqual(steps[-1]['target'], steps[-3]['target'])
        with self.assertRaisesRegex(ValueError, '重なり'):
            build_program([-5., -91., 90.5, -8., 10., 15., -12.], request(), self.meshes)

    def test_wrist_and_gravity_pose_clearance(self):
        q=[-135.3,-89.9,37.,14.,115.3,13.,-12.]
        with self.assertRaisesRegex(ValueError,'25.3'):
            build_program(q,request(),self.meshes)
        self.assertIn('重なり',self.meshes.check_group(q[:6],q[:4]+[89.8,q[5]]))
        for y in (91.5,90.1,90.,89.9):
            q[4]=y
            steps=build_program(q,request(),self.meshes)
            if y>90.:
                step=steps.pop(0)
                self.assertEqual(step['path'],dict(kind='wrist',speed=2))
                self.assertEqual(step['target'],q[:4]+[89.8,q[5]])
            self.assertEqual(steps[0]['path'],dict(kind='axis',joint=4,goal=0.,speed=10))
            self.assertEqual(steps[1]['path']['kind'],'align')
            self.assertEqual(steps[-1]['target'],[-115.,-55.,37.,14.,0.,13.])

    def test_height_envelope_against_actual_mesh_vertices_and_frames(self):
        np = self.np
        shapes = {}
        with zipfile.ZipFile(ARCHIVE) as z:
            for part in ('Link5', 'Link6', 'Link7_1', 'Link7_2'):
                data = z.read('d1_description/meshes/'+part+'.STL')
                rec = np.frombuffer(data, dtype=[('n','<f4',3), ('v','<f4',9), ('a','<u2')], offset=84)
                shapes[part] = rec['v'].reshape(-1, 3).astype(float)*1000.
        for q in (FOLDED, NEAR_LIMITS, [15, 0, 0, -20, 45, 90],
                  [-5, -25, 10, 125, -80, -33], [30, -32, 42, 45, 80, -90]):
            low, direction, tips = _tool(q)
            for width in (0, 30, 60):
                self.meshes.overlap(q, width)
                self.assertAlmostEqual(direction, self.meshes.parts['Link6'].getRotation()[2, 2])
                for name, vertices in shapes.items():
                    part = self.meshes.parts[name]
                    row = part.getRotation()[2]
                    z = part.getTranslation()[2]*1000.
                    self.assertLessEqual(low, (vertices @ row).min()+z)
                    if name.startswith('Link7'):
                        i = 0 if name == 'Link7_1' else 2
                        pad = [55, 6 if i == 0 else -6, 17]
                        height = tips[i]+(tips[i+1]-tips[i])*width/60
                        self.assertAlmostEqual(height, z+row @ pad)
