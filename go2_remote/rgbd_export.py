"""Hook for a copied rs_map_mjpeg process. Does not open a second camera."""
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .rgbd_wire import pack


class RgbdExporter:
    def __init__(self, mount, port=8093):
        self.mount = mount
        self.session = uuid.uuid4().hex
        self.lock = threading.Lock()
        self.last = None
        self.calibration = None
        self.wanted = 0
        self.sequence = 0
        self.last_capture = 0
        self.server = ThreadingHTTPServer(('127.0.0.1', port), self.handler())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def capture(self, color_frame, depth_frame, intr, scale, pose, pose_received, received_unix):
        now = time.monotonic()
        with self.lock:
            wanted = now - self.wanted < 3
        if not wanted or now - self.last_capture < 0.5:
            return
        import numpy as np
        import pyrealsense2 as rs
        # Rays include the actual RealSense distortion model; computed once.
        # No pinhole approximation or Jazzy/RealSense dependency on the PC.
        if self.calibration is None:
            rays = np.empty((intr.height, intr.width, 2), dtype='<f4')
            for v in range(intr.height):
                for u in range(intr.width):
                    rays[v, u] = rs.rs2_deproject_pixel_to_point(intr, [u, v], 1.0)[:2]
            calibration = pack({'session': self.session, 'intrinsics': {
                'width': intr.width, 'height': intr.height, 'fx': intr.fx, 'fy': intr.fy,
                'ppx': intr.ppx, 'ppy': intr.ppy, 'model': str(intr.model),
                'coeffs': list(intr.coeffs)}, 'depth_scale': scale,
                'serial': self.serial, 'aligned_to': 'color', 'color_format': 'bgr8',
                'color_to_depth_rotation_column_major': list(self.color_to_depth.rotation),
                'color_to_depth_translation_m': list(self.color_to_depth.translation), 'mount': self.mount}, {'rays': rays})
            with self.lock:
                self.calibration = calibration
            # Calibration construction can take time; this frame must retain
            # its original reception time and may correctly expire.
        self.sequence += 1
        metadata = {'session': self.session, 'sequence': self.sequence,
                    'received_unix': received_unix,
                    'color_timestamp_ms': color_frame.get_timestamp(),
                    'depth_timestamp_ms': depth_frame.get_timestamp(),
                    'color_clock': str(color_frame.get_frame_timestamp_domain()),
                    'depth_clock': str(depth_frame.get_frame_timestamp_domain()),
                    'color_number': color_frame.get_frame_number(),
                    'depth_number': depth_frame.get_frame_number(),
                    'pose': list(pose) if pose is not None and now - pose_received < 1 else None,
                    'pose_age_seconds': now - pose_received if pose_received else None}
        # Copy before the legacy loop draws boxes in-place on the RGB array.
        arrays = {'color': np.asanyarray(color_frame.get_data()).copy(),
                  'depth': np.asanyarray(depth_frame.get_data()).astype('<u2', copy=True)}
        with self.lock:
            self.last = (now, metadata, arrays)
            self.last_capture = now

    def handler(self):
        exporter = self
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path not in ('/api/rgbd', '/api/calibration'):
                    self.send_error(404)
                    return
                with exporter.lock:
                    exporter.wanted = time.monotonic()
                    latest, calibration = exporter.last, exporter.calibration
                if self.path == '/api/calibration':
                    body = calibration
                elif latest and time.monotonic() - latest[0] < 1.5:
                    received, metadata, arrays = latest
                    body = pack(dict(metadata, age_seconds=time.monotonic() - received), arrays)
                else:
                    body = None
                if body is None:
                    self.send_error(503, 'Waiting for fresh RGB-D')
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'application/octet-stream')
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_POST(self):
                self.send_error(403, 'Read only')

            def log_message(self, *_):
                pass
        return Handler
