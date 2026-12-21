"""D1 telemetry and display-only joint lessons. No robot command transport."""
import json
import math
import time

BASE = (0., -18., 22., 0., 10., 0., 28.)  # J6 uses combined finger travel in mm
# Controller's nominal angular limits. J6 is the combined travel of the
# two 30 mm prismatic joints in the model, not a servo angle.
LESSON_MIN = (-135., -90., -90., -135., -90., -135., 0.)
LESSON_MAX = (135., 90., 90., 135., 90., 135., 60.)
LESSON_SPEEDS = (5, 10, 15, 20)
# Synthetic boundary case for the display-only lesson.
PARKED_EXAMPLE = (-5., -91., 90.5, -8., 10., 15.)
# Local six-axis fold preset. Independent of boot measurements and of J6.
FOLD_TARGET = (0., -85., 85., 0., 0., 0.)


class StartLesson:
    """Display only. Rehearse each boundary joint separately at up to 2 deg/s."""
    def __init__(self, angles):
        if (not isinstance(angles, (tuple, list)) or len(angles) != 6 or
                any(type(x) not in (int, float) or not math.isfinite(x)
                    or abs(x) > limit + 1.5 for x, limit in zip(angles, LESSON_MAX))):
            raise ValueError('実測値が開始姿勢の練習範囲を外れています')
        self.origin = [round(x, 1) for x in angles]
        self.target = self.origin[:]
        self.legs = []
        self.duration = 0.
        for i, (angle, limit) in enumerate(zip(self.origin, LESSON_MAX)):
            if abs(angle) <= limit - .5:
                continue
            amount = next(step for step in (.5, 1., 2.) if abs(angle)-step <= limit-.5)
            self.target[i] = round(angle - math.copysign(amount, angle), 1)
            # Quintic position, peak derivative 1.875.
            duration = amount * 1.875 / 2.
            self.legs.append((i, duration))
            self.duration += duration
        if not self.legs:
            raise ValueError('開始角はすでに多軸の範囲内です')

    def at(self, elapsed):
        pose = self.origin[:]
        for i, duration in self.legs:
            if elapsed < duration:
                t = max(0., elapsed/duration)
                pose[i] += (self.target[i]-pose[i])*t**3*(10.-15.*t+6.*t*t)
                break
            pose[i] = self.target[i]
            elapsed -= duration
        return pose


# Display coordinates only. These poses are neither calibrated nor
# reachable targets for the physical arm and never enter the jog protocol.
DEMO = ((18., -28., 34., 10., 15., 18., 38.),
        (18., -34., 42., 10., 18., 20., 12.),
        (-18., -22., 24., -10., 8., -16., 12.),
        (-18., -30., 36., -10., 14., -18., 38.), BASE)


def demo_pose(origin, speed, elapsed):
    # Integrate the quintic smoothstep velocity, then mirror the ramp.
    # Use the longest axis time (degrees or mm) to synchronize endpoints.
    legs = []
    for a,b in zip((origin,)+DEMO, DEMO):
        travel = max(abs(x-y)/speed for x,y in zip(a,b))
        if travel > 0:
            ramp = min(.65,travel)
            legs.append((a,b,travel,ramp))
    remaining = max(0., sum(d+r for _,_,d,r in legs)-elapsed)
    for a,b,d,r in legs:
        if elapsed >= d+r:
            elapsed -= d+r
            continue
        t = min(elapsed, d+r-elapsed)
        if t < r:
            u = t/r
            progress = r*u**4*(2.5-3*u+u*u)/d
        else:
            progress = (t-.5*r)/d
        if elapsed > (d+r)*.5:
            progress = 1-progress
        return [x+progress*(y-x) for x,y in zip(a,b)], remaining
    return list(BASE), 0.


class Arm:
    def __init__(self):
        self.rx = None
        self.stamp = None
        self.flags = None
        self.flags_at = None
        self.motor_fault = False
        self.fixed_zero = False
        self.timing_verified = False
        self.stable_since = None
        self.anchor = None
        self.count = 0
        self.mode = 'live'
        self.selected = 0
        self.running = False
        self.sequence = False
        self.current = list(BASE)
        self.started = 0.
        self.lesson_speed = 10
        self.demo_origin = None
        self.rehearsal = None

    def receive(self, line, now):
        try:
            packet = json.loads(line)
            if packet['address'] != 2:
                return
            if packet['funcode'] == 3:
                self.flags = None
                flags = [packet['data'][k] for k in ('power_status', 'enable_status', 'error_status')]
                if all(type(v) is int and v in (0, 1) for v in flags):
                    self.flags, self.flags_at = flags, now
                return
            if packet['funcode'] == 4:
                self.motor_fault = True
                self.motor_fault = not all(packet['data']['motor%d_status' % i] == 1
                                           for i in range(7))
                return
            if packet['funcode'] != 1:
                return
            a = [packet['data']['angle%d' % i] for i in range(7)]
            if not all(type(v) in (int, float) and -360 <= v <= 360 for v in a):
                return
        except (KeyError, TypeError, ValueError):
            return
        if (self.anchor is None or self.stamp is None or now - self.stamp > .35
                or any(abs(x-y) > .25 for x, y in zip(self.anchor, a))):
            self.anchor, self.stable_since = a, now
        self.rx, self.stamp = a, now
        self.count += 1

    def command(self, data, now):
        action = data.get('action')
        index = data.get('index', self.selected)
        if type(index) is not int or not 0 <= index < 7:
            raise ValueError('invalid_joint')
        if action in ('start_lesson', 'parked_example'):
            if self.running:
                raise ValueError('再生を停止してください')
            if action == 'parked_example':
                if self.mode != 'lesson':
                    raise ValueError('練習画面で選択してください')
                lesson = StartLesson(PARKED_EXAMPLE)
            else:
                if (self.mode != 'live' or not self.fixed_zero or not self.rx or
                        self.stamp is None or not 0 <= now-self.stamp < .25):
                    raise ValueError('開始姿勢の実測を待っています')
                lesson = StartLesson(self.rx[:6])
            self.current = lesson.origin + [BASE[6]]
            self.rehearsal = lesson
            self.mode, self.selected = 'lesson', lesson.legs[0][0]
            self.sequence, self.demo_origin = False, None
            self.started, self.running = now, True
            return
        if action == 'fold_example':
            if self.mode != 'lesson' or self.running:
                raise ValueError('練習モデルを停止してください')
            self.current = [*FOLD_TARGET, self.current[6]]
            self.demo_origin = self.rehearsal = None
            self.sequence = False
            return
        if action in ('live','reset','select','set','play','all'):
            self.rehearsal = None
        if action == 'demo':
            if self.mode != 'lesson' or self.running:
                raise ValueError('demo_requires_idle_lesson')
            speed = data.get('value', 10)
            if type(speed) not in (int,float) or speed not in LESSON_SPEEDS:
                raise ValueError('invalid_lesson_speed')
            self.lesson_speed = speed
            self.demo_origin = tuple(self.current)
            self.sequence = False
            self.started = now
            self.running = True
            return
        if action == 'live':
            self.demo_origin = None
            self.mode = 'live'
            self.running = False
            self.sequence = False
            return
        if action == 'stop':
            self.state(now)
            self.rehearsal = None
            self.demo_origin = None
            self.running = False
            return
        if action not in ('select', 'play', 'all', 'reset', 'set'):
            raise ValueError('invalid_action')
        if action == 'set':
            value = data.get('value')
            if (type(value) not in (int, float)
                    or not LESSON_MIN[index] <= value <= LESSON_MAX[index]):
                raise ValueError('outside_lesson_range')
        if action in ('play', 'all'):
            speed = data.get('value', self.lesson_speed)
            if type(speed) not in (int,float) or speed not in LESSON_SPEEDS:
                raise ValueError('invalid_lesson_speed')
            self.lesson_speed = speed
        self.demo_origin = None
        self.mode = 'lesson'
        self.selected = 0 if action == 'all' else index
        self.current = list(BASE)
        self.sequence = action == 'all'
        self.running = action in ('play', 'all')
        self.started = now
        if action == 'set':
            self.current[index] = value
        if self.running:
            self.current[self.selected] = LESSON_MIN[self.selected]

    def state(self, now=None):
        now = time.monotonic() if now is None else now
        age = None if self.stamp is None else round(1000 * (now - self.stamp))
        fresh = age is not None and 0 <= age < 800
        remaining = 0.
        if self.mode == 'live':
            if self.rx:
                # No calibrated servo-angle to finger-travel conversion yet.
                self.current = self.rx[:6] + [0.]
        elif self.running and self.rehearsal is not None:
            elapsed = max(0.,now-self.started)
            remaining = max(0.,self.rehearsal.duration-elapsed)
            self.current[:6] = self.rehearsal.at(elapsed)
            if not remaining:
                self.running = False
                self.rehearsal = None
        elif self.running and self.demo_origin is not None:
            self.current, remaining = demo_pose(self.demo_origin, self.lesson_speed,
                                                max(0., now-self.started))
            if remaining <= 0:
                self.running = False
                self.demo_origin = None
        elif self.running:
            # One linear pass, timed on the server independently of RViz FPS.
            distance = max(0., now-self.started)*self.lesson_speed
            self.current = list(BASE)
            i = 0 if self.sequence else self.selected
            while self.sequence and i < 6 and distance >= LESSON_MAX[i]-LESSON_MIN[i]:
                distance -= LESSON_MAX[i]-LESSON_MIN[i]
                i += 1
            self.selected = i
            self.current[i] = min(LESSON_MAX[i], LESSON_MIN[i]+distance)
            self.running = self.current[i] < LESSON_MAX[i]
        return dict(mode=self.mode, selected=self.selected, running=self.running,
                    sequence=self.sequence, fresh=fresh, age=age, count=self.count,
                    angles=self.rx if fresh else None, pose=self.current[:],
                    base=BASE, fold_target=FOLD_TARGET, lesson_min=LESSON_MIN, lesson_max=LESSON_MAX,
                    lesson_speed=self.lesson_speed, demo_remaining=remaining,
                    rehearsing=self.rehearsal is not None,
                    preparing=isinstance(self.rehearsal, StartLesson))


# Model boundary only. J0 increases clockwise as seen from above on this
# D1, while Joint1 rotates about +Z. J1..J5 retain the original mapping
# until confirmed independently. Do not apply these signs to DDS or plans.
MODEL_SIGNS = (-1, 1, 1, 1, 1, 1)


def joint_positions(pose):
    """D1 degrees and model opening in mm -> URDF radians and metres.

    Shared by RViz and mesh checks. The seventh value is never a servo angle.
    URDF axes, including their local signs, are applied by the model itself.
    """
    if len(pose) != 7:
        raise ValueError('expected six D1 angles and a model gripper width')
    half = pose[6] / 2000
    return [math.radians(sign*a) for sign,a in zip(MODEL_SIGNS,pose[:6])] + [half,-half]
