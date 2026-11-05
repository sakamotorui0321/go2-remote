"""Low-speed supervised out-and-back preset in local odometry coordinates."""
import math


def wrap(angle):
    return math.atan2(math.sin(angle), math.cos(angle))


class RoundTrip:
    def __init__(self, pose, now, distance=3.5, return_trip=True):
        self.distance = distance
        self.return_trip = return_trip
        self.origin = self.previous = pose
        self.started = self.previous_time = now
        self.phase = 0
        self.best = float('inf')
        self.progress_time = now

    def step(self, pose, now):
        x, y, yaw = pose
        ox, oy, heading = self.origin
        dt = now - self.previous_time
        px, py, pa = self.previous
        if (math.hypot(x-px, y-py) > .08 + .4*dt or
                abs(wrap(yaw-pa)) > .12 + .7*dt or now-self.started > 100):
            raise ValueError('自己位置の飛びまたは時間超過')
        self.previous, self.previous_time = pose, now
        along = (x-ox)*math.cos(heading) + (y-oy)*math.sin(heading)
        side = -(x-ox)*math.sin(heading) + (y-oy)*math.cos(heading)
        if abs(side) > .30 or not -.15 <= along <= self.distance + .2:
            raise ValueError('経路から逸脱')
        if self.phase == 1:
            err = wrap(heading + math.pi - yaw)
            remaining = abs(err)
            speed = min(.30, max(.07, remaining))
            velocity = (0., 0., speed if remaining > 3.0 else math.copysign(speed, err))
            reached = remaining < .035
        else:
            distance = (self.distance-along) if self.phase == 0 else along
            lateral = -side if self.phase == 0 else side
            remaining = math.hypot(distance, lateral)
            err = wrap(heading + (math.pi if self.phase else 0) +
                       math.atan2(lateral, max(.15, distance)) - yaw)
            reached = remaining <= .06
            if not reached and (distance < -.01 or abs(err) > .7):
                raise ValueError('進行方向のずれ')
            velocity = (min(.15, max(.035, distance*.7)), 0., max(-.22,min(.22,err)))
        if remaining < self.best - .015:
            self.best, self.progress_time = remaining, now
        if now-self.progress_time > 3:
            raise ValueError('自己位置の進展なし')
        if reached:
            self.phase = self.phase + 1 if self.return_trip else 3
            self.best, self.progress_time = float('inf'), now
            velocity = (0., 0., 0.)
        return velocity, (f'前進 {self.distance:g} m', '左旋回 180°', '出発位置へ復帰', '往復完了')[self.phase]


# id -> (selector label, operator description, controller factory)
ROUTES = {
    'round-trip': ('3.5 m 往復', '前進 3.5 m → 左に180° → 出発位置まで前進', RoundTrip),
    'straight-1m': ('1 m 直進', '前進 1 m → 停止', lambda pose, now: RoundTrip(pose, now, 1., False)),
}


class PoseUnavailable(ValueError):
    pass
