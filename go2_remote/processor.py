"""Demand-driven desktop inference and mapping. No robot command interfaces."""
import math
import os
import threading
import time
from pathlib import Path

from .desktop import DesktopBridge, UpstreamUnavailable, resize_jpeg
from .rgbd_wire import unpack, MAX_RAW, MAX_HEADER


class FlowerDetector:
    def __init__(self, weights, device='cpu'):
        if not Path(weights).is_file():
            raise ValueError('Local flower weights are required')
        os.environ['YOLO_AUTOINSTALL'] = 'False'
        from ultralytics import YOLO
        import torch
        torch.set_num_threads(2)
        self.model = YOLO(str(Path(weights).resolve()), task='detect')
        self.device = device

    def detect(self, image):
        result = self.model.predict(source=image, conf=0.25, imgsz=640,
                                    device=self.device, verbose=False, save=False)[0]
        return result.boxes.data.cpu().numpy().tolist()


def validate_calibration(meta, arrays):
    import numpy as np
    rays = arrays.get('rays')
    if rays is None or rays.dtype.str != '<f4' or rays.ndim != 3 or rays.shape[2] != 2:
        raise ValueError('Invalid calibration rays')
    if rays.shape[0] > 720 or rays.shape[1] > 1280 or not np.isfinite(rays).all():
        raise ValueError('Invalid calibration dimensions')
    if np.max(np.abs(rays)) > 100:
        raise ValueError('Invalid calibration projection')
    scale, mount = meta.get('depth_scale'), meta.get('mount')
    if type(scale) not in (int, float) or not math.isfinite(scale) or not 0 < scale < 0.1:
        raise ValueError('Invalid depth scale')
    if not isinstance(meta.get('session'), str) or not meta['session']:
        raise ValueError('Missing session identity')
    if not isinstance(mount, dict) or set(mount) != {'x', 'y', 'z', 'yaw', 'pitch'}:
        raise ValueError('Invalid mount')
    if any(type(v) not in (int, float) or not math.isfinite(v) or abs(v) > 100 for v in mount.values()):
        raise ValueError('Invalid mount value')
    return rays


class RgbdProcessor:
    SOURCES = ('rgb', 'depth', 'map', '3d')

    def __init__(self, upstream, detector):
        from .reconstruction import VoxelMap
        self.client = DesktopBridge(upstream)
        self.detector = detector
        self.map = VoxelMap()
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.wanted = 0
        self.outputs = {}
        self.deadline = 0
        self.last_id = None
        self.calibration = None
        self.error = 'waiting_for_rgbd'
        self.details = {}
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def request_frame(self, source, quality):
        with self.lock:
            self.wanted = time.monotonic()
            jpeg = self.outputs.get(source) if time.monotonic() < self.deadline else None
        if jpeg is None:
            raise UpstreamUnavailable('desktop_rgbd_waiting')
        return resize_jpeg(jpeg, quality)

    def status(self):
        with self.lock:
            return dict(self.details, enabled=True, fresh=time.monotonic() < self.deadline,
                        error=self.error, detector_device=getattr(self.detector, 'device', 'test'))

    def fetch(self, path):
        body, _ = self.client._read(path, MAX_RAW + MAX_HEADER + 65536, 'application/octet-stream')
        return unpack(body)

    def process(self, meta, arrays, request_start):
        import cv2
        import numpy as np
        from .reconstruction import deproject, transform, render_map
        if not self.calibration or meta.get('session') != self.calibration[0]['session']:
            calibration = self.fetch('/api/calibration')
            validate_calibration(*calibration)
            if meta.get('session') != calibration[0]['session']:
                raise ValueError('Acquisition session changed')
            self.calibration = calibration
            self.map.reset()
        calibration, calibration_arrays = self.calibration
        age, sequence = meta.get('age_seconds'), meta.get('sequence')
        if type(age) not in (int, float) or not math.isfinite(age) or age < 0:
            raise ValueError('Invalid frame age')
        if type(sequence) is not int or sequence < 1:
            raise ValueError('Invalid frame sequence')
        # Entire HTTP/processing duration consumes the remaining freshness budget.
        deadline = request_start + 2 - age
        if time.monotonic() >= deadline:
            raise UpstreamUnavailable('rgbd_stale')
        identity = (meta['session'], sequence)
        if identity == self.last_id:
            return  # Do not integrate the same frame or refresh its expiry.
        rays = calibration_arrays['rays']
        color, depth = arrays.get('color'), arrays.get('depth')
        if (color is None or depth is None or color.dtype != np.uint8 or depth.dtype.str != '<u2'
                or color.shape != rays.shape[:2] + (3,) or depth.shape != rays.shape[:2]):
            raise ValueError('Mismatched RGB-D dimensions')
        pose, pose_age = meta.get('pose'), meta.get('pose_age_seconds')
        if pose is not None:
            if (not isinstance(pose, list) or len(pose) != 4
                    or any(type(v) not in (int, float) or not math.isfinite(v) or abs(v) > 10000 for v in pose)
                    or type(pose_age) not in (int, float) or not math.isfinite(pose_age) or pose_age < 0):
                raise ValueError('Invalid odometry')
            if pose_age + age + (time.monotonic() - request_start) >= 1:
                pose = None
        detections = self.detector.detect(color)
        annotated = color.copy()
        depth_m = depth.astype(np.float32) * calibration['depth_scale']
        flowers = []
        for box in detections:
            x1, y1, x2, y2 = [int(v) for v in box[:4]]
            x1, x2 = max(0, x1), min(color.shape[1], x2)
            y1, y2 = max(0, y1), min(color.shape[0], y2)
            if x2 <= x1 or y2 <= y1:
                continue
            patch = depth_m[y1+(y2-y1)//3:y2-(y2-y1)//3,
                            x1+(x2-x1)//3:x2-(x2-x1)//3]
            valid = patch[(patch > 0.3) & (patch < 4)]
            if valid.size >= 5:
                distance = float(np.median(valid))
                u, v = (x1+x2)//2, (y1+y2)//2
                camera = np.array([[*(rays[v, u] * distance), distance]])
                flowers.append(transform(camera, calibration['mount'], pose)[0].tolist())
            cv2.rectangle(annotated, (x1, y1), (x2, y2), (0, 0, 255), 2)
            cv2.putText(annotated, 'flower %.2f' % box[4], (x1, max(14, y1-4)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 255), 1)
        points, valid = deproject(depth, rays, calibration['depth_scale'])
        points = transform(points, calibration['mount'], pose)
        frame = 'world-yaw' if pose is not None else 'body'
        if time.monotonic() >= deadline:
            raise UpstreamUnavailable('processing_exceeded_freshness_budget')
        self.map.add(points, color[::4, ::4][valid], (meta['session'], frame))
        normalized = (255 - np.clip(depth_m / 4, 0, 1) * 255).astype(np.uint8)
        depth_view = cv2.applyColorMap(normalized, cv2.COLORMAP_JET)
        depth_view[depth == 0] = 0
        views = {'rgb': annotated, 'depth': depth_view,
                 'map': render_map(self.map.points, self.map.colors),
                 '3d': render_map(self.map.points, self.map.colors, True)}
        outputs = {}
        for name, view in views.items():
            ok, jpeg = cv2.imencode('.jpg', view, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if not ok:
                raise ValueError('JPEG encoding failed')
            outputs[name] = jpeg.tobytes()
        with self.lock:
            self.outputs, self.deadline, self.error = outputs, deadline, None
            self.last_id = identity
            self.details = {'sequence': sequence, 'session': meta['session'], 'frame': frame,
                            'map_points': len(self.map.points), 'flowers': flowers,
                            'capture_color_ms': meta.get('color_timestamp_ms'),
                            'capture_clock': meta.get('color_clock'),
                            'processing_seconds': time.monotonic() - request_start}

    def run(self):
        while not self.stop_event.is_set():
            start = time.monotonic()
            with self.lock:
                wanted = start - self.wanted < 3
            if wanted:
                try:
                    meta, arrays = self.fetch('/api/rgbd')
                    self.process(meta, arrays, start)
                except Exception as exc:
                    with self.lock:
                        self.outputs = {}
                        self.deadline = 0
                        self.error = type(exc).__name__
                    self.map.reset()
                    self.last_id = None
            else:
                self.map.reset()
                self.last_id = None
                with self.lock:
                    self.outputs = {}
                    self.deadline = 0
            self.stop_event.wait(max(0.05, 0.5 - (time.monotonic() - start)))

    def close(self):
        self.stop_event.set()
        self.thread.join(timeout=6)
