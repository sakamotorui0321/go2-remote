"""Read-only odometry alignment using host reception time, not mismatched clocks.

This is odometry, not globally localized SLAM. Reception timestamps cannot remove
unknown transport latency. Never invent a pose when samples are missing.
"""
import math
from collections import deque
import uuid


def quaternion(values):
    values = [float(v) for v in values]
    norm = math.sqrt(sum(v*v for v in values))
    if len(values) != 4 or not math.isfinite(norm) or not .5 < norm < 1.5:
        raise ValueError('Invalid quaternion')
    return [v/norm for v in values]


class PoseHistory:
    def __init__(self, frame='odom'):
        self.frame = frame
        self.samples = deque(maxlen=800)
        self.session = uuid.uuid4().hex

    def add(self, received, stamp, xyz, q):
        xyz, q = [float(v) for v in xyz], quaternion(q)
        if len(xyz) != 3 or not all(math.isfinite(v) for v in xyz + [received, stamp]):
            raise ValueError('Invalid pose')
        if self.samples:
            last = self.samples[-1]
            if stamp == last[1]:
                return
            distance = math.sqrt(sum((a-b)**2 for a,b in zip(xyz,last[2])))
            angle = 2*math.acos(min(1,abs(sum(a*b for a,b in zip(q,last[3])))))
            gap = received-last[0]
            reset = (stamp < last[1] or gap > 5 or distance > .5 or angle > math.pi/3
                     or abs((stamp-last[1])-gap) > .5)
            if reset or gap > .1:
                self.samples.clear()
            if reset:
                self.session = uuid.uuid4().hex
        self.samples.append((received,stamp,xyz,q))

    def at(self, target):
        if len(self.samples) < 2:
            return None
        # No extrapolation: the cloud timestamp must be bracketed by fresh poses.
        for left, right in zip(self.samples, list(self.samples)[1:]):
            if left[0] <= target <= right[0] and 0 < right[0]-left[0] <= .1:
                t = (target-left[0])/(right[0]-left[0])
                xyz = [a+(b-a)*t for a,b in zip(left[2],right[2])]
                a,b = left[3],right[3]
                if sum(x*y for x,y in zip(a,b)) < 0:
                    b = [-v for v in b]
                q = quaternion([x+(y-x)*t for x,y in zip(a,b)])
                return dict(xyz=xyz, quaternion=q, frame=self.frame, session=self.session,
                            host_monotonic=target, sync='host_receive_time', sample_gap=right[0]-left[0])
        return None
