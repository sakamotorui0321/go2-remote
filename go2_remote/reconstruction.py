"""Desktop RGB-D geometry. Coordinates: camera right/down/forward, body FLU.

Mount rotations follow the existing Go2 program. World mode uses full XYZ
translation and yaw only; roll/pitch are not inferred from missing telemetry.
"""
import math
import numpy as np


def transform(points, mount, pose=None):
    f, left, up = points[:, 2], -points[:, 0], -points[:, 1]
    cp, sp = math.cos(mount['pitch']), math.sin(mount['pitch'])
    f, up = f * cp + up * sp, -f * sp + up * cp
    cy, sy = math.cos(mount['yaw']), math.sin(mount['yaw'])
    body = np.column_stack((f * cy - left * sy + mount['x'],
                            f * sy + left * cy + mount['y'], up + mount['z']))
    if pose is not None:
        c, s = math.cos(pose[3]), math.sin(pose[3])
        x, y = body[:, 0].copy(), body[:, 1].copy()
        body[:, 0], body[:, 1] = x * c - y * s + pose[0], x * s + y * c + pose[1]
        body[:, 2] += pose[2]
    return body


def deproject(depth, rays, scale, stride=4):
    z = depth[::stride, ::stride].astype(np.float32) * scale
    valid = (z > 0.3) & (z < 4.0)
    xy = rays[::stride, ::stride][valid] * z[valid, None]
    return np.column_stack((xy, z[valid])), valid


class VoxelMap:
    def __init__(self, voxel=0.05, limit=100000):
        self.voxel, self.limit = voxel, limit
        self.reset()

    def reset(self):
        self.points = np.empty((0, 3), np.float32)
        self.colors = np.empty((0, 3), np.uint8)
        self.identity = None

    def add(self, points, colors, identity):
        # Reset on acquisition restart, odometry loss/recovery, or reconnect.
        if self.identity != identity:
            self.reset()
            self.identity = identity
        points = np.concatenate((self.points, points))
        colors = np.concatenate((self.colors, colors))
        if not len(points):
            return
        keys = np.floor(points / self.voxel).astype(np.int64)
        _, indexes = np.unique(keys, axis=0, return_index=True)
        if len(indexes) > self.limit:
            indexes = indexes[::math.ceil(len(indexes) / self.limit)]
        self.points, self.colors = points[indexes], colors[indexes]


def render_map(points, colors, perspective=False):
    import cv2
    image = np.zeros((640, 640, 3), np.uint8)
    if len(points):
        # Center on current map extent; this is an overview, not a navigation map.
        center = np.median(points, axis=0)
        p = points - center
        horizontal = (p[:, 0] - p[:, 1]) * 0.707 if perspective else p[:, 1]
        vertical = p[:, 2] - (p[:, 0] + p[:, 1]) * 0.35 if perspective else p[:, 0]
        u, v = (320 + horizontal * 65).astype(int), (320 - vertical * 65).astype(int)
        good = (u >= 0) & (u < 640) & (v >= 0) & (v < 640)
        image[v[good], u[good]] = colors[good]
    cv2.putText(image, 'Desktop %s | %d points' % ('3D' if perspective else 'map', len(points)),
                (12, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)
    return image
