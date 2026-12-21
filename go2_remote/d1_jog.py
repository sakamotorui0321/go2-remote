"""Single-joint D1 jog policy. Shared by the viewer and Jetson."""
import math
import secrets

LIMITS = (135, 90, 90, 135, 90, 135)
STEPS = (.5, 1., 2.)
SYNC_MARGIN = .5


def idle_degrees(value, reference):
    """Whole degrees of displacement, not the difference of two integers.

    Wire angles are float32 tenths. Remove representation error at the
    integer boundary, without rounding either position to a whole degree.
    """
    return math.floor(abs(value-reference)+1e-5)


def same_angle_issue(arm, joint, target):
    """The pinned controller divides by acceleration even at zero distance.

    Check at the precision sent over DDS. Never invent a non-zero movement
    to avoid this case. This is an interlock, not proof of the motor state.
    """
    if (arm.fixed_zero and not arm.timing_verified and arm.rx
            and round(arm.rx[joint], 1) == round(target, 1)):
        return f'J{joint} の現在角と同じ指令は、この制御版で移動時間が未定義になるため送信できません'
    return ''


def activation_issue(arm):
    # Power and the same-angle J5 command are a single UI operation. Do
    # not start it if the second command cannot be issued on this build.
    if arm.fixed_zero and arm.rx:
        return same_angle_issue(arm, 5, arm.rx[5])
    return ''


def sync_edges(angles):
    """All six axes matter even when only two are selected."""
    return [i for i, limit in enumerate(LIMITS)
            if abs(angles[i]) > limit - SYNC_MARGIN]


def verified_session(pair, status_source, angle_source, receiver):
    # Only a locally verified D1 process pair may report this firmware quirk.
    return bool(receiver and angle_source and status_source == receiver
                and receiver != angle_source and pair == [receiver, angle_source])


def telemetry_error(arm, now, max_age=.35):
    if arm.mode != 'live':
        return '練習中は実機を操作できません'
    if (arm.stamp is None or not 0 <= now - arm.stamp < max_age
            or not isinstance(arm.rx, (list, tuple)) or len(arm.rx) != 7
            or any(type(x) not in (float, int) or not -360 <= x <= 360 for x in arm.rx)):
        return '角度データ待ち'
    if (not isinstance(arm.flags, list) or len(arm.flags) != 3
            or any(type(x) is not int or x not in (0, 1) for x in arm.flags)
            or arm.flags_at is None or not 0 <= now - arm.flags_at < max_age):
        return 'モーター状態待ち'
    if arm.motor_fault:
        return 'モーター異常を検出'
    if arm.flags != [1, 1, 1] and not (arm.fixed_zero and arm.flags == [1, 1, 0]):
        return '・'.join(reason for flag, reason in zip(arm.flags, (
            '電源ON未確認', '有効化未確認', '正常状態未確認')) if flag != 1)
    return ''


def blocked(arm, now):
    reason = telemetry_error(arm, now)
    if reason:
        return reason
    if arm.stable_since is None or not now - arm.stable_since >= .5:
        return 'アームの静止待ち'
    return ''


def target_for(angles, joint, delta):
    if type(joint) is not int or not 0 <= joint < len(LIMITS):
        raise ValueError('J0〜J5を選んでください')
    if type(delta) not in (int, float) or abs(delta) not in STEPS:
        raise ValueError('無効な刻み幅')
    target = round(angles[joint] + delta, 1)
    if abs(target) > LIMITS[joint]:
        raise ValueError('可動範囲を超える目標角度です')
    return target


# All targets are degrees. Each browser update can produce at most one
# single-axis command. No command runs on a timer or survives as a waypoint.
FOLLOW_TTL = .45
SEND_MAX_AGE = .25
MAX_STEP = .3
START_SEGMENT = 1.0
FOLLOW_SPEED = 2.0
MAX_LEAD = 1.5
PATH_LIMIT = 1.7  # allow for sampling skew between PC and Jetson
GOAL_TOLERANCE = .25
SETTLE_S = .23
NEAR_LIMIT = .65
# A stationary residual must not truncate an in-flight timed segment.
RESIDUAL_WAIT_S = 1.15
# Low-speed calibration only. No setting is accepted from a remote client.
MIN_SEGMENT_MS = 525
DURATION_FACTOR = 1.27
RAMP_S = .250
BRAKE_DEG = 1.8
START_RATIO = .63
TRACK_WAIT = 1.6


def segment_ms(measured, target):
    # The long minimum dampens the initial impulse and eases the last
    # segment as the error shrinks. Only the shared low-speed path uses it.
    gap = abs(target - measured)
    if not math.isfinite(gap):
        raise ValueError('角度が無効です')
    return max(MIN_SEGMENT_MS, math.ceil(gap*1000/(DURATION_FACTOR*FOLLOW_SPEED)))


def smooth_fraction(value):
    x = max(0., min(1., value))
    return x*x*(3.-2.*x)


class Follow:
    def __init__(self, arm, now, joint):
        if type(joint) is not int or not 0 <= joint < 6:
            raise ValueError('無効な追従軸')
        error = blocked(arm, now)
        if error or abs(arm.rx[joint]) > LIMITS[joint]:
            raise ValueError(error or '追従開始位置が範囲外です')
        self.joint = joint
        self.origin = arm.rx[:]
        self.target = round(arm.rx[joint], 1)
        self.at = now
        self.sample = -1
        self.velocity = 0.
        self.ramp_time = 0.
        self.near_since = None
        self.credit = 0.
        self.seen = now
        self.number = 0
        self.token = secrets.token_hex(16)
        self.moving = False
        self.near_count = 0
        self.near_sample = -1
        self.goal = None
        self.progress = 0.
        self.progress_at = now
        self.near_angle = None
        self.near_only = False
        self.last_feedback = (arm.stamp, arm.flags_at)

    def waiting(self, arm, now):
        return (arm.stamp is None or arm.flags_at is None or
                now-min(arm.stamp,arm.flags_at) >= SEND_MAX_AGE)

    def fault(self, arm, now):
        reason = telemetry_error(arm, now, FOLLOW_TTL)
        if reason:
            return reason
        if now - self.seen > FOLLOW_TTL:
            return '追従の更新が途絶えました'
        if abs(arm.rx[self.joint]) > LIMITS[self.joint]:
            return '現在値が範囲外です'
        if (abs(arm.rx[6]-self.origin[6])>.5 or any(
                idle_degrees(v,self.origin[i]) for i,v in enumerate(arm.rx[:6]) if i!=self.joint)):
            return '別の関節が動いたため停止しました'
        if abs(arm.rx[self.joint]-self.target) > PATH_LIMIT:
            return '指令と実測が離れたため停止しました'
        if self.goal is not None and self.travelled(arm) < self.progress-.55:
            return '実測が移動方向と逆に変化したため停止しました'
        return ''

    def travelled(self, arm):
        return (arm.rx[self.joint]-self.origin[self.joint])*self.direction

    def check(self, arm, now, joint, target):
        # Independent final checks on both the PC and the Jetson.
        if (self.fault(arm, now) or self.waiting(arm, now)
                or type(joint) is not int or joint != self.joint
                or type(target) not in (int, float) or not math.isfinite(target)
                or abs(target) > LIMITS[joint] or round(target, 1) != target
                or arm.count <= self.sample or (self.moving and now-self.at < .085)
                or abs(target-self.target) > (MAX_STEP if self.moving else START_SEGMENT)+.001
                or abs(target-arm.rx[joint]) > MAX_LEAD+.101):
            raise ValueError('追従の指令または測定値が範囲外です')
        self.sample = arm.count
        self.target = target
        self.at = self.seen = now
        self.moving = True

    def plan(self, arm, now, goal):
        if (type(goal) not in (int, float) or not math.isfinite(goal)
                or abs(goal) > LIMITS[self.joint]):
            raise ValueError('目標角度が範囲外です')
        goal = round(goal, 1)
        if self.goal is None:
            self.goal = goal
            self.direction = 1 if goal > self.target else -1
            self.progress_at = now
        elif goal != self.goal:
            raise ValueError('移動中の目標変更はできません')
        self.seen = now
        if self.waiting(arm, now):
            # A late encoder sample is not permission to advance or arrive.
            self.near_count = 0
            self.near_since = None
            self.credit = self.ramp_time = 0.
            return None, False
        current = arm.rx[self.joint]
        if arm.count <= self.sample or now-self.at < .099:
            return None, False
        # Measure net progress, independent of how many packets were sent.
        # Oscillation by one encoder tick must not reset the stall timer.
        moved = self.travelled(arm)
        if moved >= self.progress+.19:
            self.progress, self.progress_at = moved, now
        distance = goal-self.target
        error = abs(current-goal)
        residual = error > GOAL_TOLERANCE
        if (abs(distance) < .051 and error <= NEAR_LIMIT
                and moved >= min(.19, abs(goal-self.origin[self.joint])*.6)):
            if self.near_sample != arm.count:
                if (self.near_only != residual or
                        (self.near_angle is not None and abs(current-self.near_angle) > .15)):
                    self.near_count = 0
                self.near_only = residual
                if not self.near_count:
                    self.near_since = arm.stamp
                self.near_count += 1
                self.near_sample = arm.count
                self.near_angle = current
                if (self.near_count >= 3 and arm.stamp-self.near_since >= SETTLE_S
                        and (not residual or arm.stamp-self.at >= RESIDUAL_WAIT_S)):
                    # End the stream without pushing past the requested target.
                    # A residual stop is explicitly distinct from reaching it.
                    return None, True
        else:
            self.near_count = 0
        if now-self.progress_at > TRACK_WAIT or (self.moving and now-self.at > TRACK_WAIT):
            raise ValueError(self.lag_message(arm))
        if abs(distance) < .051:
            return None, False
        # A reading queued on the PC at the previous send may have already
        # been consumed on the Jetson. Wait for another pulse, never retry
        # a rejected command or weaken the Jetson's own sample gate.
        if self.moving and arm.stamp - self.at < .075 and arm.count <= self.sample + 1:
            return None, False
        # Never accumulate catch-up motion across a delayed frame.
        dt = min(.15, now-self.at)
        # Slow the next step instead of stacking setpoints ahead of the servo.
        lag = (self.target-round(current, 1)) * (1 if distance > 0 else -1)
        # After a pause the Jetson may have expired its local guard. Allow
        # for transport jitter and meet the start-from-rest checks again.
        restarting = self.moving and now-self.at >= FOLLOW_TTL-.07
        if restarting and now-arm.stable_since < .55:
            return None, False
        lead = START_SEGMENT if restarting else MAX_LEAD
        room = round(lead - max(0., lag), 1)
        if room < .1:
            return None, False
        if not self.moving:
            # Start with a timed segment large enough for the servo to
            # resolve. The Jetson derives its duration from the latest angle.
            # Leave one encoder tick for skew between the two start angles.
            delta = min(abs(distance), START_SEGMENT - .1, room)
        else:
            if restarting or now-self.at >= SEND_MAX_AGE:
                self.ramp_time = self.credit = 0.
            self.ramp_time = min(RAMP_S, self.ramp_time + dt)
            ease = min(smooth_fraction(self.ramp_time / RAMP_S),
                       smooth_fraction(abs(distance) / BRAKE_DEG))
            speed = FOLLOW_SPEED * (START_RATIO + (1.-START_RATIO)*ease)
            self.velocity = math.copysign(speed, distance)
            travel = speed*dt + self.credit
            delta = min(abs(distance), MAX_STEP, room, max(.1, round(travel, 1)))
            self.credit = max(-.05, min(.05, travel-delta))
        target = round(self.target + math.copysign(delta, distance), 1)
        if (target-current)*self.direction < -.15:
            raise ValueError('実測が予定位置を越えたため停止しました')
        self.check(arm, now, self.joint, target)
        return target, False

    def lag_message(self, arm):
        return (f'J{self.joint} の移動を確認できません'
                f'（目標 {self.goal:.1f}°、指令 {self.target:.1f}°、実測 {arm.rx[self.joint]:.1f}°）')


class Activation:
    """Explicit, non-retrying power and J5 hold. Shared by PC and Jetson."""
    def __init__(self):
        self.stage = None
        self.seq = None
        self.failed = False
        self.confirmed = self.interrupted = False
        self.received = self.executed = self.sent = False
        self.at = 0.

    def observe(self, packet):
        if self.seq is None or packet.get('seq') != self.seq:
            return
        if 'sent' in packet:
            self.sent = packet['sent'] is True
            self.failed |= not self.sent
        if packet.get('address') == 3:
            data = packet.get('data', {})
            for key in ('recv_status', 'exec_status'):
                if key in data:
                    self.failed |= data[key] != 1
                    if key == 'recv_status':
                        self.received = data[key] == 1
                    else:
                        self.executed = data[key] == 1

    def disconnect(self):
        # A lost stream after a successful hold is a telemetry interruption,
        # not a missing ACK. Never retry or clear a failed transaction.
        if self.confirmed:
            self.interrupted = True
        elif self.stage is not None:
            self.failed = True

    def status(self, arm, now):
        if self.stage is None:
            return 'idle'
        if self.failed:
            return 'failed'
        if self.confirmed:
            if not arm.fixed_zero or arm.flags != [1, 1, 0] or arm.motor_fault:
                self.interrupted = True
            if self.interrupted:
                if (not arm.fixed_zero or arm.flags != [1, 1, 0] or arm.motor_fault
                        or arm.stamp is None or not 0 <= now-arm.stamp < .25
                        or arm.flags_at is None or not 0 <= now-arm.flags_at < .25
                        or arm.stable_since is None or now-arm.stable_since < 1.):
                    return 'interrupted'
                self.interrupted = False
            return 'enabled'
        if self.sent and self.received and (self.executed or self.stage == 'enable'):
            if self.stage == 'power' and arm.flags == [1, 0, 0]:
                return 'powered'
            if self.stage == 'enable' and arm.flags == [1, 1, 0]:
                self.confirmed = True
                return 'enabled'
        if now-self.at > 5:
            self.failed = True
            return 'failed'
        return 'pending'

    def check(self, arm, now, action, seq, pose):
        if (action not in ('power', 'enable') or not arm.fixed_zero or arm.mode != 'live'
                or arm.motor_fault or arm.stamp is None or not 0 <= now-arm.stamp < .25
                or arm.flags_at is None or not 0 <= now-arm.flags_at < .25
                or arm.stable_since is None or now-arm.stable_since < 1 or abs(arm.rx[5]) > LIMITS[5]
                or not isinstance(pose, list) or len(pose) != 7
                or not all(type(x) in (int,float) and abs(x-y) <= .25
                           for x,y in zip(pose,arm.rx))):
            raise ValueError('通信元・静止・モーター状態を確認してください')
        if action == 'power':
            if self.stage is not None or arm.flags != [0, 0, 0]:
                raise ValueError('電源指令は送信できません')
            self.start = arm.rx[:]
        elif (self.status(arm, now) != 'powered' or now-self.at < 2
              or any(abs(a-b) > .25 for a,b in zip(self.start,arm.rx))):
            raise ValueError('電源応答と静止姿勢の確認が必要です')
        self.stage, self.seq, self.at = action, seq, now
        self.sent = self.received = self.executed = False
        return round(arm.rx[5], 1)


class Jog:
    def __init__(self):
        self.follow = None
        self.stop_reason = ''
        self.stream_seqs = set()
        self.cancel()
        self.seq = secrets.randbelow(30000) + 100
        self.last = None
        self.sent_at = -math.inf

    def cancel(self, reason=''):
        if self.follow:
            self.stop_reason = reason
            print('D1 J%d follow end: %s' % (self.follow.joint, reason or 'end'), flush=True)
        self.token = None
        self.follow = None
        self.until = 0.

    def observe(self, arm, now, matched):
        if self.follow:
            reason = self.follow.fault(arm, now) if matched else 'D1の接続が切れました'
            # Catch long gaps even when the next packet comes in before the
            # browser's next poll and has already replaced the old timestamp.
            stamps = (arm.stamp, arm.flags_at)
            if not reason and any(t-u >= FOLLOW_TTL for t,u in zip(stamps,self.follow.last_feedback)):
                reason = '実測または状態の更新が途絶えました'
            self.follow.last_feedback = stamps
            if reason:
                self.cancel(reason)
        elif not matched or blocked(arm, now):
            self.cancel()

    def pulse(self, request, arm, now, link, send):
        f = self.follow
        if not f or request.get('token') != f.token:
            raise ValueError(self.stop_reason or '追従が終了しました')
        try:
            sample, number = request.get('sample'), request.get('number')
            reason = link or f.fault(arm, now)
            if (reason or type(number) is not int or number != f.number + 1
                    or type(sample) is not int or not 0 <= arm.count-sample <= 2):
                raise ValueError(reason or '追従データの順序または時刻を確認してください')
            f.number = number
            if f.moving and self.last['result'] == '送信確認待ち':
                if now-self.sent_at > .5:
                    raise ValueError('前回の追従指令を確認できません')
                f.seen = now
                return dict(arrived=False)
            if f.moving and self.last['result'] not in ('目標付近の角度を受信','送信済み・反映待ち'):
                raise ValueError('前回の追従指令を確認できません')
            target, arrived = f.plan(arm, now, request.get('goal'))
            if target is not None:
                self.issue(arm, now, f.joint, target, send, dict(stream=f.token))
            if arrived and f.near_only and self.last:
                self.last['result'] = '目標付近で停止（残差あり）'
            return dict(arrived=arrived, near_only=arrived and f.near_only,
                        measured=arm.rx[f.joint])
        except Exception as exc:
            self.cancel(str(exc))
            raise

    def issue(self, arm, now, joint, target, send, extra):
        reason = same_angle_issue(arm, joint, target)
        if reason:
            raise ValueError(reason)
        self.seq = 100 + (self.seq - 99) % 32000
        self.last = dict(seq=self.seq, joint=joint, before=round(arm.rx[joint], 1),
                         target=target, result='送信確認待ち')
        self.sent_at = now
        if self.follow:
            self.stream_seqs.add(self.seq)
        send(dict(seq=self.seq, joint=joint, target=target, **extra))
        return dict(self.last)

    def info(self, arm, now, link):
        reason = link or (self.follow.fault(arm, now) if self.follow else blocked(arm, now))
        if reason:
            self.cancel(reason)
        waiting = bool(self.follow and self.follow.waiting(arm, now))
        if self.last and self.last['result'] in ('送信確認待ち', '送信済み・反映待ち'):
            if now - self.sent_at > 3:
                self.last['result'] = '結果不明・実機を確認してください'
            elif (not waiting and self.last['result'] == '送信済み・反映待ち' and arm.stamp
                    and arm.stamp > self.sent_at and now - arm.stamp < .35
                    and abs(arm.rx[self.last['joint']] - self.last['target'])
                    <= (GOAL_TOLERANCE if self.follow else .25)):
                self.last['result'] = '目標付近の角度を受信'
            else:
                reason = reason or '前回の動作を確認中'
        if now - self.sent_at < 1:
            reason = reason or '次の操作までお待ちください'
        if self.follow:
            reason = '追従中'
        elif reason or now >= self.until:
            self.cancel()
        flags = arm.flags if arm.flags_at is not None and now - arm.flags_at < .35 else None
        return dict(blocked=reason, flags=flags, fixed_zero=arm.fixed_zero,
                    last=self.last and dict(self.last),
                    limits=LIMITS, steps=STEPS, unlocked=bool(self.token),
                    follow_speed=FOLLOW_SPEED, following=self.follow is not None,
                    track_tolerance=GOAL_TOLERANCE, track_wait=TRACK_WAIT, max_lead=MAX_LEAD,
                    stop_reason=self.stop_reason, start_segment=START_SEGMENT,
                    waiting_feedback=waiting)

    def command(self, request, arm, now, link, send):
        action = request.get('action')
        if action == 'end':
            if self.follow and request.get('token') == self.follow.token:
                cause = request.get('cause')
                self.cancel(cause if cause in ('完了','目標付近で停止（残差あり）','手動停止','画面の切替','画面の更新遅れ',
                                               '画面の状態変化','通信エラー') else 'ブラウザから停止')
            return {}
        if action == 'cancel':
            self.cancel('手動停止')
            return {}
        reason = self.info(arm, now, link)['blocked']
        if arm.rx and abs(arm.rx[4])>LIMITS[4]:
            self.cancel('J4の復帰が必要です')
            raise ValueError('J4の復帰は多軸の準備から確認してください')
        if action == 'pulse':
            return self.pulse(request, arm, now, link, send)
        if reason:
            raise ValueError(reason)
        joint, step = request.get('joint'), request.get('step')
        if action == 'begin' and request.get('confirmed') is True and not self.token:
            self.follow = Follow(arm, now, joint)
            self.stream_seqs.clear()
            self.stop_reason = ''
            return dict(token=self.follow.token)
        if type(joint) is not int or not 0 <= joint < 6 or type(step) not in (float, int) or step not in STEPS:
            raise ValueError('関節または刻み幅を確認してください')
        if action == 'prepare' and request.get('confirmed') is True:
            self.token = secrets.token_hex(16)
            self.until = now + 10
            self.selection = joint, step
            self.start = arm.rx[:]
            return dict(token=self.token)
        if (action != 'step' or not self.token or self.token != request.get('token')
                or (joint, step) != self.selection):
            raise ValueError('操作はロックされています')
        self.cancel()
        sample = request.get('sample')
        if type(sample) is not int or not 0 <= arm.count - sample <= 3:
            raise ValueError('ブラウザの角度表示が古くなりました')
        direction = request.get('direction')
        if type(direction) is not int or direction not in (-1, 1):
            raise ValueError('方向が無効です')
        if any(abs(v - ref) > .3 for v, ref in zip(arm.rx, self.start)):
            raise ValueError('確認後に姿勢が変わりました')
        delta = direction * step
        target = target_for(arm.rx, joint, delta)
        return self.issue(arm, now, joint, target, send, dict(delta=delta))

    def result(self, event):
        # A negative acknowledgement for an earlier segment can arrive
        # after the next command. Never let a later success mask it.
        seq = event.get('seq')
        if (self.follow and type(seq) is int and seq in self.stream_seqs
                and self.last and seq != self.last['seq']):
            data = event.get('data')
            if (event.get('sent') is False or
                    (event.get('address') == 3 and isinstance(data, dict)
                     and any(data.get(k) == 0 for k in ('recv_status','exec_status')))):
                self.last['result'] = '途中の指令が拒否されました'
                self.cancel(self.last['result'])
            return
        if self.last and self.last['seq'] == event.get('seq'):
            if '拒否' in self.last['result']:
                return
            if event.get('sent') is True:
                self.last['result'] = '送信済み・反映待ち'
            elif event.get('sent') is False:
                self.last['result'] = 'Jetsonが送信を拒否しました'
                self.cancel(self.last['result'])
            elif event.get('address') == 3 and isinstance(event.get('data'), dict):
                if any(event['data'].get(k) == 0 for k in ('recv_status', 'exec_status')):
                    self.last['result'] = 'D1が指令を拒否しました'
                    self.cancel(self.last['result'])


# Synchronized absolute joint targets, built independently on PC and Jetson.
# J6 uses a *verified servo hold angle*, never the simulated aperture.
SYNC_RANGES = {2: 2, 5: 6, 10: 15}
SYNC_PERIOD = .100
SYNC_LEASE = .180
SYNC_BLOCK = 64  # reserve unique seq numbers for one short move


def tenth(value):
    return (type(value) in (float, int) and -360 <= value <= 360 and
            abs(value-round(value, 1)) < 1e-6)


def verified_hold(value):
    return tenth(value) and -20 <= value <= 50


class SyncPlan:
    """One straight segment in joint space with common, jerk-limited ramps."""
    def __init__(self, origin, delta, speed):
        if (type(speed) is not int or speed not in SYNC_RANGES or
                not isinstance(origin, list) or len(origin) != 7 or
                any(type(x) not in (int, float) or not -360 <= x <= 360 for x in origin)
                or not isinstance(delta, list) or len(delta) != 6
                or not all(tenth(x) for x in delta)):
            raise ValueError('多軸の入力値を確認してください')
        self.origin = [round(x, 1) for x in origin]
        self.delta = [round(x, 1) for x in delta]
        self.speed = speed
        self.axes = [(i, 1 if d > 0 else -1) for i,d in enumerate(self.delta) if d]
        if len(self.axes) < 2:
            raise ValueError('同時に動かす関節を2軸以上選択してください')
        self.target = [round(a+d, 1) for a,d in zip(self.origin, self.delta)]
        edges = sync_edges(origin)
        if edges:
            raise ValueError('・'.join(f'J{i}' for i in edges)+' の開始角に端から0.5°以上の余裕が必要です')
        for i,(d,limit) in enumerate(zip(self.delta, LIMITS)):
            if d and not .5 <= abs(d) <= SYNC_RANGES[speed]:
                raise ValueError(f'J{i} の移動量は0.5〜{SYNC_RANGES[speed]}°です')
            if abs(self.target[i]) > limit-SYNC_MARGIN:
                raise ValueError(f'J{i} の端から0.5°以上の余裕が必要です')
        self.travel = max(map(abs, self.delta))/speed
        self.ramp = min(.45, self.travel)
        self.duration = self.travel+self.ramp
        self.peak = [round(abs(d)/self.travel, 3) for d in self.delta]

    def at(self, elapsed):
        if elapsed >= self.duration:
            return self.target[:]
        if elapsed <= 0:
            return self.origin[:6]
        t = min(elapsed, self.duration-elapsed)
        u = min(1., t/self.ramp)
        # Integral of 10u^3 - 15u^4 + 6u^5, then symmetric braking.
        area = self.ramp*u**4*(2.5-3*u+u*u) + max(0., t-self.ramp)
        f = area/self.travel
        if elapsed > self.duration/2:
            f = 1-f
        # Round the *relative* distance consistently at half ticks. Rounding
        # signed absolute angles can turn 0.2 into 0.3 on a decimal tie.
        return [round(a+math.copysign(math.floor(abs(d)*f*10+.500000001)/10,d),1)
                for a,d in zip(self.origin,self.delta)]


class SyncStages:
    """Advance only axes and directions that have actually tracked a test."""
    def __init__(self):
        self.rates = {}

    def ceiling(self, plan=None):
        if plan is None:
            return max(self.rates.values(), default=2)
        return min(self.rates.get(axis, 2) for axis in plan.axes)

    def complete(self, plan):
        # Require a substantial measured stroke before increasing the rate.
        for axis in plan.axes:
            if abs(plan.delta[axis[0]]) >= {2: 1., 5: 3., 10: 6.}[plan.speed]:
                self.rates[axis] = max(self.rates.get(axis, 2), {2:5, 5:10, 10:10}[plan.speed])


def sync_ready(arm, now, hold, plan=None, stages=None):
    if not verified_hold(hold):
        return '多軸は試算のみ。J6の保持角が未確認です'
    reason = telemetry_error(arm, now, .20) or blocked(arm, now)
    if reason or not arm.fixed_zero:
        return reason or '通信元未確認'
    if abs(arm.rx[6]-hold) > .051:
        return 'J6の実測が確認済み保持角と異なります'
    if sync_edges(arm.rx):
        return '開始姿勢が多軸の範囲外です'
    reason = same_angle_issue(arm, 6, hold)
    if reason:
        return reason
    if plan is not None:
        if plan.speed > stages.ceiling(plan):
            return '同じ関節・同じ方向で低速から確認してください'
        if (abs(plan.origin[6]-hold) > .001 or
                max(abs(x-y) for x,y in zip(arm.rx, plan.origin)) > .16):
            return '開始姿勢が変化しました。もう一度試算してください'
    return ''


class SyncRun:
    """Jetson only. Never catch up by sending late samples in a burst."""
    def __init__(self, plan, token, seq, now):
        self.plan, self.token, self.seq = plan, token, seq
        self.keep_at = self.last_tick = self.started = now
        self.number = self.count = 0
        self.phase = 0.
        self.rate = 1.
        self.command = plan.origin[:6]
        self.pending = {}
        self.sent = set()
        self.final = self.settle = self.sample = None
        self.stable = 0
        self.prev = None
        self.last_pose = None
        self.progress = [0.]*6
        self.progress_at = [now]*6

    def keep(self, number, now):
        if (type(number) is not int or number != self.number+1 or
                now-self.keep_at >= SYNC_LEASE):
            raise ValueError('押下確認が途絶えました')
        if not self.number:
            self.started = self.last_tick = now
            self.progress_at = [now]*6
        self.keep_at, self.number = now, number

    def check(self, arm, now, hold):
        reason = telemetry_error(arm, now, .20)
        if reason or not arm.fixed_zero:
            raise ValueError(reason or '通信元が変わりました')
        if now-self.keep_at >= SYNC_LEASE:
            raise ValueError('押下確認が途絶えました')
        if self.pending and now-min(self.pending.values()) >= .22:
            raise ValueError('多軸指令の受信応答なし')
        if abs(arm.rx[6]-hold) > .21:
            raise ValueError('J6の変位を検出')
        for i,(a,d,y,c) in enumerate(zip(self.plan.origin, self.plan.delta, arm.rx, self.command)):
            if abs(y) > LIMITS[i] or (not d and idle_degrees(y,a)):
                raise ValueError(f'J{i} の範囲外または保持ずれ')
            if not d:
                continue
            sign = 1 if d > 0 else -1
            moved = sign*(y-a)
            if (moved < self.progress[i]-.31 or sign*(y-c) > .41
                    or abs(c-y) > min(2.5, .75+.2*self.plan.peak[i])):
                raise ValueError(f'J{i} の追従ずれ')
            if moved >= self.progress[i]+.09:
                self.progress[i], self.progress_at[i] = moved, now
            if abs(c-y) > .45 and now-self.progress_at[i] > .75:
                raise ValueError(f'J{i} の移動を確認できません')
        if self.last_pose and arm.stamp > self.last_pose[0]:
            dt = arm.stamp - self.last_pose[0]
            if any(abs(y-a)>1.6*self.plan.speed*dt+.31 if d else idle_degrees(y,a)
                   for y,a,d in zip(arm.rx[:6],self.last_pose[1],self.plan.delta)):
                raise ValueError('急な変位を検出')
        self.last_pose = (arm.stamp, arm.rx[:6])

    def next_frame(self, arm, now, hold):
        self.check(arm, now, hold)
        if not self.number:
            return None
        if self.final is not None:
            if now-self.final > 1.5:
                raise ValueError('目標に未到達')
            if self.sample != arm.count and arm.stamp > self.final:
                self.sample = arm.count
                ok = all(abs(y-g)<=.25 if d else not idle_degrees(y,g)
                         for y,g,d in zip(arm.rx,self.plan.target,self.plan.delta))
                if not ok or self.prev and any(
                        abs(x-y)>.15 if i==6 or self.plan.delta[i] else idle_degrees(x,y)
                        for i,(x,y) in enumerate(zip(arm.rx,self.prev))):
                    self.stable = 0
                if ok:
                    if not self.stable:
                        self.settle = arm.stamp
                    self.stable += 1
                self.prev = arm.rx[:]
            if self.stable >= 3 and arm.stamp-self.settle >= .20 and not self.pending:
                return 'done'
            return None
        if now-self.last_tick < SYNC_PERIOD-1e-8:
            return None
        if now-self.last_tick > .16 or self.count >= SYNC_BLOCK:
            raise ValueError('多軸の送信周期異常')
        # Advance a common trajectory clock. The axis with the least
        # feedback headroom governs all joints. Never drain lost time.
        self.last_tick = now
        self.count += 1
        room = [min(2.45,.70+.20*v) for v in self.plan.peak]
        def fits(q):
            return all(abs(a-x) <= self.plan.speed*SYNC_PERIOD+.001 and
                       abs(x-y) <= room[i]+1.e-8
                       for i,(a,y,x) in enumerate(zip(self.command,arm.rx,q)))
        advance = min(1., self.rate+.10)
        for _ in range(11):
            elapsed = self.phase+SYNC_PERIOD*advance
            q = self.plan.at(elapsed)
            if fits(q):
                break
            advance = max(0., round(advance-.1, 4))
        else:
            raise ValueError('多軸の指令先行が大きすぎます')
        self.rate = advance
        self.phase = elapsed
        if now-self.started > self.plan.duration+1.:
            raise ValueError('多軸の追従が遅れています')
        self.command = q
        if elapsed >= self.plan.duration-1e-8:
            self.final = now
        seq = 100+(self.seq-100+self.count)%32000
        self.pending[seq] = now
        self.sent.add(seq)
        return seq, q+[hold]
