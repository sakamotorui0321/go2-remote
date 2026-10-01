import io
import struct
import time
import unittest
from types import SimpleNamespace as NS
from go2_remote.sensors import xyz_points, SensorBridge
from go2_remote.frames import read_jpeg


class SensorTests(unittest.TestCase):
    def test_organized_big_endian_cloud_and_nan(self):
        message = NS(fields=[NS(name=n, offset=i*4, datatype=7) for i,n in enumerate('xyz')],
                     is_bigendian=True, width=2, height=2, point_step=12, row_step=28,
                     data=struct.pack('>ffffff',1,2,3,float('nan'),0,0) + b'PAD!'
                     + struct.pack('>ffffff',4,5,6,7,8,9) + b'PAD!')
        self.assertEqual(xyz_points(message), [[1,2,3],[4,5,6],[7,8,9]])
        self.assertLessEqual(len(xyz_points(message, 2)), 2)

    def test_stale_cloud_is_not_returned_as_live(self):
        bridge = SensorBridge()
        bridge.enabled = True
        bridge.clouds['external-lidar'] = {'received': time.monotonic()-3,
            'points': [[1,2,3]], 'sequence': 1}
        data = bridge.get_cloud('external-lidar', 100)
        self.assertEqual(data['state'], 'stale')
        self.assertEqual(data['points'], [])

    def test_partial_mjpeg_and_deadline(self):
        self.assertEqual(read_jpeg(io.BytesIO(b'headers\r\n\xff\xd8abc\xff\xd9tail'),
                                   time.monotonic()+1), b'\xff\xd8abc\xff\xd9')
        with self.assertRaises(ValueError):
            read_jpeg(io.BytesIO(b'not a frame'), time.monotonic()+1)
        with self.assertRaises(TimeoutError):
            read_jpeg(io.BytesIO(b''), time.monotonic()-1)
