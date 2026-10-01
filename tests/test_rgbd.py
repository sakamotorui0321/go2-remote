import struct
import threading
import time
import unittest
from unittest.mock import patch

try:
    import numpy as np
    import cv2
except ImportError:
    np = cv2 = None

from go2_remote.rgbd_wire import pack, unpack
from go2_remote.desktop import UpstreamUnavailable
from tools.prepare_rgbd_source import prepare


@unittest.skipIf(np is None or cv2 is None, 'RGB-D tests require NumPy and OpenCV')
class RgbdTests(unittest.TestCase):
    def arrays(self):
        color = np.zeros((24, 32, 3), np.uint8)
        color[:, :, 1] = 150
        depth = np.full((24, 32), 1000, dtype='<u2')
        v, u = np.mgrid[:24, :32]
        rays = np.stack(((u-16)/20, (v-12)/20), axis=2).astype('<f4')
        return color, depth, rays

    def test_lossless_rgb_depth_and_ray_roundtrip(self):
        color, depth, rays = self.arrays()
        body = pack({'session': 'test'}, {'color': color, 'depth': depth, 'rays': rays})
        meta, arrays = unpack(body)
        self.assertEqual(meta['session'], 'test')
        for name, expected in [('color', color), ('depth', depth), ('rays', rays)]:
            np.testing.assert_array_equal(arrays[name], expected)

    def test_corruption_trailing_bytes_and_inflate_limit(self):
        body = pack({}, {'depth': np.ones((3, 3), dtype='<u2')})
        for bad in (body[:-2], body+b'extra', b'xxxx'+body[4:], b'G2D1'+struct.pack('!I',999999)+body[8:]):
            with self.assertRaises(ValueError):
                unpack(bad)
        import json, zlib
        header = json.dumps({'version':1,'metadata':{},'arrays':{'color':{'shape':[1],'dtype':'|u1'}}}).encode()
        bomb = b'G2D1'+struct.pack('!I',len(header))+header+zlib.compress(b'x'*100000)
        with self.assertRaises(ValueError):
            unpack(bomb)
        with self.assertRaises(ValueError):
            pack({}, {'x': np.array(['untrusted'], dtype=object)})

    def test_deprojection_uses_scale_and_discards_invalid_depth(self):
        from go2_remote.reconstruction import deproject
        _, depth, rays = self.arrays()
        depth[0,0], depth[0,4] = 0, 6000
        points, valid = deproject(depth, rays, .001)
        self.assertEqual(len(points), 46)
        np.testing.assert_allclose(points[:,2], 1)
        self.assertFalse(valid[0,0])
        self.assertFalse(valid[0,1])

    def test_mount_and_yaw_transform_includes_z_translation(self):
        from go2_remote.reconstruction import transform
        mount = dict(x=0,y=0,z=.4,yaw=0,pitch=0)
        point = np.array([[0,0,1]], dtype=np.float32)
        np.testing.assert_allclose(transform(point,mount), [[1,0,.4]], atol=1e-6)
        np.testing.assert_allclose(transform(point,mount,[10,20,3,np.pi/2]), [[10,21,3.4]], atol=1e-6)

    def test_voxel_bound_and_reset_on_frame_change(self):
        from go2_remote.reconstruction import VoxelMap
        grid = VoxelMap(limit=10)
        points = np.arange(90,dtype=np.float32).reshape(-1,3)
        colors = np.full(points.shape,100,np.uint8)
        grid.add(points,colors,('session','world'))
        self.assertLessEqual(len(grid.points),10)
        grid.add(np.array([[0.,0.,0.]]),np.array([[1,2,3]],np.uint8),('session','body'))
        self.assertEqual(len(grid.points),1)
        np.testing.assert_array_equal(grid.colors,[[1,2,3]])

    def processor(self):
        from go2_remote.processor import RgbdProcessor
        from go2_remote.reconstruction import VoxelMap
        class Detector:
            device='test'
            def detect(self,image):
                return [[4,4,24,20,.9,0]]
        obj = object.__new__(RgbdProcessor)
        obj.detector = Detector()
        obj.map = VoxelMap()
        obj.lock = threading.Lock()
        obj.outputs, obj.details = {}, {}
        obj.last_id, obj.error = None, 'waiting'
        obj.deadline = obj.wanted = 0
        color, depth, rays = self.arrays()
        obj.calibration = ({'session':'test','depth_scale':.001,
                            'mount':dict(x=0,y=0,z=0,pitch=0,yaw=0)}, {'rays':rays})
        meta = {'session':'test','sequence':1,'age_seconds':.1,
                'pose':[0,0,0,0], 'pose_age_seconds':.1}
        return obj, meta, {'color':color,'depth':depth}

    def test_processor_renders_and_does_not_refresh_duplicate_expiry(self):
        obj,meta,arrays = self.processor()
        obj.process(meta,arrays,time.monotonic())
        self.assertEqual(set(obj.outputs), {'rgb','depth','map','3d'})
        self.assertEqual(obj.status()['frame'],'world-yaw')
        self.assertEqual(len(obj.status()['flowers']),1)
        for jpeg in obj.outputs.values():
            self.assertIsNotNone(cv2.imdecode(np.frombuffer(jpeg,np.uint8),cv2.IMREAD_COLOR))
        deadline, points = obj.deadline, obj.map.points.copy()
        obj.process(meta,arrays,time.monotonic())
        self.assertEqual(obj.deadline,deadline)
        np.testing.assert_array_equal(obj.map.points,points)
        obj.deadline = 0
        with self.assertRaises(UpstreamUnavailable):
            obj.request_frame('rgb','low')

    def test_stale_pose_switches_to_body_and_clears_world_map(self):
        obj,meta,arrays = self.processor()
        obj.process(meta,arrays,time.monotonic())
        meta.update(sequence=2,pose_age_seconds=3)
        obj.process(meta,arrays,time.monotonic())
        self.assertEqual(obj.status()['frame'],'body')
        self.assertEqual(obj.map.identity,('test','body'))

    def test_expired_or_invalid_frames_are_rejected(self):
        for change in ({'age_seconds':3},{'age_seconds':float('nan')},
                       {'pose':[1,2,3]}, {'sequence':False}):
            obj,meta,arrays = self.processor()
            meta.update(change)
            with self.assertRaises((ValueError,UpstreamUnavailable)):
                obj.process(meta,arrays,time.monotonic())
        obj,meta,arrays = self.processor()
        arrays['depth'] = np.ones((1,1),dtype='<u2')
        with self.assertRaises(ValueError):
            obj.process(meta,arrays,time.monotonic())

    def test_slow_inference_does_not_publish_stale_output(self):
        obj,meta,arrays = self.processor()
        with patch('go2_remote.processor.time.monotonic', side_effect=[10,10,13]):
            with self.assertRaises(UpstreamUnavailable):
                obj.process(meta,arrays,10)
        self.assertEqual(obj.outputs,{})

    def test_calibration_rejects_bad_units_or_dimensions(self):
        from go2_remote.processor import validate_calibration
        obj,_,_ = self.processor()
        meta,arrays = obj.calibration
        validate_calibration(meta,arrays)
        for bad in (0,-1,float('nan'),100):
            with self.assertRaises(ValueError):
                validate_calibration(dict(meta,depth_scale=bad),arrays)


class PatchTests(unittest.TestCase):
    def test_unknown_go2_program_is_not_patched(self):
        with self.assertRaises(ValueError):
            prepare(b'print("different source")')


if __name__ == '__main__':
    unittest.main()
