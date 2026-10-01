import time
import unittest
import urllib.error
import urllib.request

try:
    import numpy as np
    import cv2
except ImportError:
    np = cv2 = None

from go2_remote.rgbd_export import RgbdExporter
from go2_remote.rgbd_wire import pack
from go2_remote.desktop import UpstreamUnavailable
from go2_remote.processor import RgbdProcessor


@unittest.skipIf(np is None or cv2 is None, 'RGB-D integration requires NumPy and OpenCV')
class RgbdHttpTests(unittest.TestCase):
    def test_export_processor_pipeline_disconnect_and_recovery(self):
        source = RgbdExporter(dict(x=0,y=0,z=0,yaw=0,pitch=0), port=0)
        url = 'http://127.0.0.1:%d' % source.server.server_port
        class Detector:
            device = 'test'
            def detect(self, _):
                return []
        processor = RgbdProcessor(url, Detector())
        calibration = {'session':source.session,'depth_scale':.001,'mount':source.mount}
        source.calibration = pack(calibration, {'rays':np.zeros((24,32,2),dtype='<f4')})
        arrays = {'color':np.zeros((24,32,3),np.uint8), 'depth':np.ones((24,32),dtype='<u2')*1000}
        metadata = {'session':source.session,'sequence':1,'pose':None}
        def receive():
            end = time.monotonic()+3
            while time.monotonic() < end:
                try:
                    return processor.request_frame('rgb','original')
                except UpstreamUnavailable:
                    time.sleep(.05)
            self.fail('processor did not produce a frame')
        try:
            source.last = (time.monotonic(),metadata,arrays)
            self.assertTrue(receive().startswith(b'\xff\xd8'))
            source.last = (time.monotonic()-5,metadata,arrays)
            end = time.monotonic()+3
            while time.monotonic() < end and processor.status()['fresh']:
                time.sleep(.05)
            with self.assertRaises(UpstreamUnavailable):
                processor.request_frame('map','low')
            self.assertEqual(len(processor.map.points),0)
            source.last = (time.monotonic(),dict(metadata,sequence=2),arrays)
            self.assertTrue(receive())
            self.assertEqual(processor.status()['sequence'],2)
            client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with self.assertRaises(urllib.error.HTTPError) as result:
                client.open(urllib.request.Request(url+'/api/control',data=b'{}'))
            self.assertEqual(result.exception.code,403)
        finally:
            processor.close()
            source.server.shutdown()
            source.server.server_close()


if __name__ == '__main__':
    unittest.main()
