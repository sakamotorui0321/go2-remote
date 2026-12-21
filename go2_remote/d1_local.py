"""Finite J0..J5 paths, evaluated on the Jetson's monotonic clock.

No I/O. Each iteration can issue at most one timed funcode=1 command.
Network messages renew operator presence only; they never advance position.
"""
import math

if __package__:
    from .d1_jog import LIMITS, SyncPlan, blocked, telemetry_error, sync_edges, tenth, idle_degrees
else:  # temporary Jetson bridge
    from d1_jog import LIMITS, SyncPlan, blocked, telemetry_error, sync_edges, tenth, idle_degrees

PERIOD = .100
# Two addressed servo writes fit in the quiet portion of one feedback cycle.
# Neither a fresh measurement alone nor expiry of the spacing replaces the ACK.
PAIR_SPACING = .020
PAIR_START_AGE = .035
PAIR_END_AGE = .075
# Estimated J3/J5 hand-off delays in seconds.
# Use only for duration prediction, never extrapolate a measured position
# for a limit, a watchdog, an endpoint or the next commanded position.
PAIR_LAG = {3:.070, 5:.045}
PAIR_CYCLE = .111  # per-axis scheduling interval in seconds
LEASE = .40
MAX_SAMPLE = .25
GAP = .45
SPEEDS = (2, 5, 10)
HOLD_MS = 525
HOLD_TIMEOUT = 3.
WRIST_ENTRY = 89.8
WRIST_GAP = 1.7  # servo_seconds(1.7,650) >= 1.7/2, request only in range


def wrist_issue(angle):
    gap = abs(angle) - LIMITS[4]
    if gap > 0 and abs(angle)-WRIST_ENTRY > WRIST_GAP+1e-5:
        return (f'J4 {angle:.1f}°　範囲内まで最低{gap:.1f}°。'
                'このD1では最初の移動を分割・途中停止できません')
    return ''


def correction(q):
    """Calculate only. Never clamp a distant reading into a legal command."""
    if not isinstance(q, list) or len(q)!=7:
        raise ValueError('角度待ち')
    moves = {}
    for i in sync_edges(q):
        limit, angle = LIMITS[i], q[i]
        if i == 4 and wrist_issue(angle):
            raise ValueError(wrist_issue(angle))
        if abs(angle) > limit+1.50001:
            raise ValueError(f'J{i} {angle:.1f}° は±{limit}°から離れすぎています。自動補正の対象外です')
        moves[i] = math.copysign(max(limit-1.,round(abs(angle)-2.,1)),angle)
    return moves


def local_ready(arm, now):
    return (blocked(arm, now) or telemetry_error(arm, now, MAX_SAMPLE)
            or ('' if arm.fixed_zero and arm.timing_verified else 'D1制御版の照合待ち'))


def inward_targets(q):
    """One fixed destination per eligible axis. Never use the gripper."""
    correction(q)
    return {i:math.copysign(limit-2.,q[i]) for i,limit in enumerate(LIMITS)
            if abs(q[i])>limit and abs(round(q[i],1))>limit
            and (i==4 or abs(q[4])<=LIMITS[4])}


def servo_seconds(gap, ms):
    # The installed controller converts delay_ms again before setRawAngle.
    # Estimate that interval only. It is not a measured motor speed.
    dt = ms/1000.
    w = min(gap/dt, 28.64789*4)
    alpha = min(w/dt, 286.4789/4)
    return 3.6*gap/(math.sqrt(w*w+2*gap*alpha)+w) if gap else dt


def command_ms(gap, speed):
    # Solve the pinned controller's timing equation. Do not drive a small
    # residual with an impulsive zero-duration command.
    lo, hi = 80, 650
    while lo < hi:
        mid = (lo+hi)//2
        if servo_seconds(gap,mid) < max(.12,gap/speed):
            lo = mid+1
        else:
            hi = mid
    return lo


def forearm_advance(gap, previous_gap, velocity, cruise, predicted):
    """J3 positive, with equal J5 negative travel at 10 deg/s only.

    With a static offset the full gap is not the distance the servo covers.
    Start with two feedback periods and shorten that horizon gradually.
    The 0.10 slope comes from ~0.88 deg accumulated over 8 deg of travel.
    Do not add an estimated offset to the position or push past the goal.
    """
    horizon=max(.14,2*PAIR_CYCLE-.10*cruise)
    trim=min(previous_gap,.40*gap,max(0.,gap-10.*horizon))
    # Fade the extra trim to zero around cruise speed. The caller also
    # rejects compensation on stale feedback, reversal and overspeed.
    gain=min(1.,max(0.,(11.-velocity)/2.))
    return min(trim,predicted+gain*max(0.,trim-predicted))


class LocalPlan:
    def __init__(self, origin, request):
        if (not isinstance(origin,list) or len(origin)!=7 or
                not all(type(x) in (int,float) and -360<=x<=360 for x in origin)):
            raise ValueError('開始角が不正です')
        self.origin = [round(x,1) for x in origin]
        self.kind = request.get('kind')
        speed = request.get('speed')
        if type(speed) is not int or speed not in SPEEDS:
            raise ValueError('速度は2、5、10°/秒です')
        edges = correction(origin)
        self.target = self.origin[:6]
        if self.kind=='wrist':
            # Internal, fixed first segment of a mesh-checked programme only.
            if (set(request)!={'kind','speed'} or speed!=2 or
                    abs(self.origin[4])<=LIMITS[4] or abs(origin[4])<=LIMITS[4]):
                raise ValueError('J4の復帰条件が変わりました')
            self.target[4]=math.copysign(WRIST_ENTRY,self.origin[4])
        elif abs(origin[4])>LIMITS[4]:
            raise ValueError('多軸デモの準備で先にJ4を戻してください')
        elif self.kind=='inward':
            i=request.get('joint')
            targets=inward_targets(origin)
            if (set(request)!={'kind','speed','joint'} or speed!=2 or type(i) is not int
                    or i==4 or i not in targets):
                raise ValueError('内側に戻す軸または開始角が変わりました')
            self.target[i]=targets[i]
        elif self.kind=='axis':
            i, goal = request.get('joint'), request.get('goal')
            if (type(i) is not int or not 0<=i<6 or not tenth(goal)
                    or abs(goal)>LIMITS[i] or abs(origin[i])>LIMITS[i]
                    or abs(goal-self.origin[i])<.19):
                raise ValueError('軸・現在角・目標角を確認してください')
            self.target[i] = round(goal,1)
        elif self.kind=='align':
            if not edges or speed!=2:
                raise ValueError('開始位置の補正は不要です')
            for i, goal in edges.items():
                self.target[i]=goal
        elif self.kind=='group':
            if edges:
                raise ValueError('先に開始位置を補正してください')
            self.target = SyncPlan(origin,request.get('delta'),speed).target
        else:
            raise ValueError('経路種別が不正です')
        self.delta = [round(b-a,1) for a,b in zip(self.origin,self.target)]
        self.axes = [i for i,d in enumerate(self.delta) if d]
        if not self.axes:
            raise ValueError('補正済みです')
        # Two axes share a single time sample. Larger sets retain their bus
        # budget. All modes wait for the previous receiver acknowledgement.
        self.paired = self.kind=='group' and len(self.axes)==2
        self.speed = speed
        self.period = min(PERIOD,.2/len(self.axes)) if self.kind=='group' else PERIOD
        self.write_spacing = PAIR_SPACING if self.paired else self.period
        self.travel = max(map(abs,self.delta))/self.speed
        self.ramp = min(self.travel,.4)
        self.duration = self.travel+self.ramp
        self.peak = [round(abs(d)/self.travel,2) for d in self.delta]
        self.timeout = self.duration*2+5
        # Reserve separate sequence numbers for stationary position requests.
        self.hold_axes = [i for i in (4,5,3,2,1,0) if i not in self.axes
                          and abs(origin[i])<=LIMITS[i]]
        self.reserve = min(3000,math.ceil(self.timeout/self.period)*(2 if self.paired else 1)+4+len(self.hold_axes))

    def at(self, elapsed):
        return SyncPlan.at(self,elapsed)

    def preview(self):
        return dict(origin=self.origin,target=self.target,speed=self.speed,
                    peak=self.peak,duration=self.duration,kind=self.kind)


class LocalRun:
    def __init__(self, plan, key, seq, now, *, prepare_hold=False):
        self.plan, self.key, self.seq = plan, key, seq
        self.command = plan.origin[:6]
        self.started = self.last_tick = self.keep_at = now
        self.number = self.count = self.cursor = 0
        self.phase = 0.
        self.pending = {}
        self.progress = [0.]*6
        self.progress_at = [None]*6
        self.sample = self.previous = self.finished_at = self.settled = None
        self.last_feedback = [None]*6
        self.last_write = [None]*6
        self.pair_due = None
        self.pair_sample = None
        self.previous_sample = None
        self.speed_window = []
        self.measured_speed = None
        self.velocity = [0.]*6
        self.stable = 0
        self.stable_start = None
        self.waiting = False
        self.residual = False
        self.residuals = {}
        self.sent = set()
        # The Jetson explicitly enables this phase. No commands on connect,
        # preview or receipt of start alone. Never use the gripper input.
        self.hold_ready = not prepare_hold or not plan.hold_axes
        self.hold_sample = self.hold_last = None
        self.held = {}
        self.hold_stable = 0
        self.hold_anchor = None
        self.wrist_hold_at = None
        self.wrist_held = False
        self.wrist_due = self.wrist_start = None
        self.inward_due = self.inward_start = None

    def keep(self, number, issued, now):
        if (type(number) is not int or number!=self.number+1 or type(issued) not in (int,float)
                or not 0<=now-issued<LEASE or now-self.keep_at>=LEASE
                or self.number and issued<=self.keep_at):
            raise ValueError('操作信号が途絶えました')
        if not self.number:
            self.started = self.last_tick = now
        self.keep_at, self.number = issued, number

    def ack(self, packet):
        seq = packet.get('seq')
        if type(seq) is not int or seq not in self.sent or packet.get('address')!=3:
            return
        data = packet.get('data')
        if not isinstance(data,dict) or any(k in data and data[k]!=1 for k in ('recv_status','exec_status')):
            raise ValueError('D1が指令を拒否しました')
        if type(data.get('recv_status')) is int and data['recv_status']==1:
            self.pending.pop(seq,None)

    def check(self, arm, now):
        reason = telemetry_error(arm,now,GAP)
        if reason or not arm.fixed_zero or not arm.timing_verified:
            raise ValueError(reason or '通信元が変わりました')
        if now-self.keep_at>=LEASE:
            raise ValueError('操作信号が途絶えました')
        if not self.hold_ready and now-self.started>HOLD_TIMEOUT:
            raise ValueError('保持の応答・静止を確認できません')
        if now-self.started>self.plan.timeout:
            raise ValueError('予定時間を超えました')
        if self.pending and now-min(self.pending.values())>=.38:
            raise ValueError('D1の受信応答が途絶えました')
        self.waiting = now-min(arm.stamp,arm.flags_at)>=MAX_SAMPLE
        if self.waiting:
            self.stable=0
            self.hold_stable=0
            self.previous_sample=None
            self.speed_window.clear()
            self.measured_speed=None
            self.velocity=[0.]*6
            return
        p = self.plan
        previous=self.previous_sample
        if not previous or previous[0]!=arm.count:
            dt=arm.stamp-previous[1] if previous else 0.
            self.velocity=[(y-x)/dt for x,y in zip(previous[2][:6],arm.rx)] if .075<=dt<=.18 else [0.]*6
            self.previous_sample=(arm.count,arm.stamp,arm.rx[:])
            self.speed_window.append((arm.stamp,arm.rx[:6]))
            while arm.stamp-self.speed_window[0][0]>.6:
                self.speed_window.pop(0)
            t,q=self.speed_window[0]
            self.measured_speed=([round((y-x)/(arm.stamp-t),1) for x,y in zip(q,arm.rx)]
                                 if arm.stamp-t>=.30 else None)
        if abs(arm.rx[6]-p.origin[6])>.5:
            raise ValueError('爪の変位を検出しました')
        if p.kind!='wrist' and abs(arm.rx[4])>LIMITS[4]:
            raise ValueError('J4が可動範囲外です')
        if p.kind=='wrist':
            y=arm.rx[4]
            if abs(round(y,1)-y)>.001:
                raise ValueError('J4の角度精度が変わりました')
            if self.wrist_hold_at is not None:
                if abs(y-self.held[4])>.16 or not self.endpoint_near(4,y):
                    raise ValueError('J4の保持中に角度が変わりました')
            elif self.wrist_due is None:
                if (abs(y)<=LIMITS[4] or abs(y-p.target[4])>WRIST_GAP+1e-5
                        or abs(y-p.origin[4])>.25):
                    raise ValueError('J4の復帰開始位置が変わりました')
            elif abs(y-self.wrist_start)>.25+4.*max(0.,arm.stamp-self.last_write[4]):
                raise ValueError('J4の復帰中に急な変位を検出しました')
        for i in self.held:
            if abs(arm.rx[i])>LIMITS[i]:
                raise ValueError(f'保持中のJ{i}が可動範囲外です')
        if not self.hold_ready:
            for i,(y,a) in enumerate(zip(arm.rx,p.origin)):
                if i in p.hold_axes and abs(y)>LIMITS[i]:
                    raise ValueError(f'保持予定のJ{i}が可動範囲外です')
                if (i==6 or i in p.axes) and abs(y-a)>.25:
                    raise ValueError(f'保持準備中にJ{i}が変位　開始 {a:.1f}° / 実測 {y:.1f}°')
        for i,(a,d,y,c) in enumerate(zip(p.origin,p.delta,arm.rx,self.command)):
            if not d:
                # Never move the reference to the preceding sample. Small
                # changes adding up to one degree still stop the run.
                drift=max(idle_degrees(y,a),idle_degrees(y,self.held.get(i,a)))
                if drift:
                    raise ValueError(f'指令対象外のJ{i}が{drift}°以上変位　開始 {a:.1f}° / 実測 {y:.1f}°')
                if abs(a)>LIMITS[i] and abs(y)>min(LIMITS[i]+1.50001,abs(a)+.25):
                    raise ValueError(f'J{i}が可動範囲の外側へ変位しました')
                continue
            if p.kind=='inward':
                if abs(y-round(y,1))>.001 or abs(y)>LIMITS[i]+1.50001:
                    raise ValueError('復帰位置または角度精度が変わりました')
                if self.inward_due is None:
                    if abs(y)<=LIMITS[i] or abs(y-a)>.25:
                        raise ValueError('復帰開始位置が変わりました')
                elif abs(y-self.inward_start)>.25+4.*max(0.,arm.stamp-self.last_write[i]):
                    raise ValueError('復帰中に急な変位を検出しました')
            direction = 1 if d>0 else -1
            moved = (y-a)*direction
            if abs(y)>max(LIMITS[i],abs(a) if p.kind in ('align','wrist','inward') else 0)+.11:
                raise ValueError(f'J{i} が可動範囲外です')
            if moved<self.progress[i]-.6 or (y-c)*direction>.65:
                raise ValueError(f'J{i} が逆行または目標を通過しました')
            if abs(y-c)>self.lead(i)+.35:
                raise ValueError(f'J{i} 指令と実測の差が拡大しました')
            if moved>=self.progress[i]+.18:
                self.progress[i],self.progress_at[i]=moved,now
            if (self.progress_at[i] is not None and now-self.progress_at[i]>1.7 and
                    (abs(y-c)>.65 or (c!=p.target[i] and abs(c-a)>.65))):
                if self.finished_at is not None and self.endpoint_near(i,y):
                    continue
                raise ValueError(f'J{i} 停滞　指令 {c:.1f}° / 実測 {y:.1f}°')

    def endpoint_near(self,i,measured):
        # Final assessment only. Never relax the movement envelope, advance
        # a target or send a corrective push based on an endpoint residual.
        p=self.plan
        residual=abs(measured-p.target[i])
        if p.kind=='wrist':
            return abs(measured)<=LIMITS[4] and residual<=.20001
        if not p.paired:
            return residual<=.65
        # Never mistake a stationary short move for completion. Scope the
        # wider residual classification to the measured J3/J5 combination.
        tolerance=.65
        if p.axes==[3,5] and p.delta[3]>0 and p.delta[5]<0:
            tolerance=max(tolerance,PAIR_CYCLE*p.peak[i])
        limit=min(tolerance,max(.10,.10*abs(p.delta[i])))
        return residual<=limit+1e-6

    def lead(self,i):
        if self.plan.kind=='inward':
            return WRIST_GAP
        if self.plan.kind in ('align','wrist'):
            return 2.11
        return min(3.2,1.25+.20*self.plan.peak[i])

    def advance_group(self, arm, elapsed):
        """Maximal shared phase inside every measured lead budget, including
        the 0.1° rounding in SyncPlan.at. No catch-up after a delayed sample.
        """
        p=self.plan
        lo=self.phase
        hi=min(p.duration,lo+min(elapsed,1.25*p.period))
        def fits(q):
            return all(abs(q[i]-arm.rx[i])<=self.lead(i)+1e-6 for i in p.axes)
        target=p.at(hi)
        if fits(target):
            self.phase=hi
            return target
        if not fits(p.at(lo)):
            self.waiting=True
            return None
        # Per-axis positions are monotone on this path. An all-or-nothing
        # tick could stall forever with usable distance left on every axis.
        for _ in range(14):
            mid=(lo+hi)*.5
            if fits(p.at(mid)):
                lo=mid
            else:
                hi=mid
        self.phase=lo
        target=p.at(lo)
        self.waiting=all(target[i]==self.command[i] for i in p.axes)
        return target

    def next_pair(self, arm, now):
        p=self.plan
        first,second=p.axes
        age=now-arm.stamp
        if self.pair_due is not None:
            due,targets=self.pair_due
            if arm.count!=self.pair_sample or age>PAIR_END_AGE:
                raise ValueError('2軸目の送信期限を過ぎました')
            if self.pending or now+1e-9<due:
                return None
            if self.last_write[second] is not None and now-self.last_write[second]+1e-9<PERIOD:
                return None
            self.pair_due=None
            self.last_feedback[second]=arm.count
            return self.issue(arm,now,second,targets[second])

        elapsed=now-self.last_tick
        if (arm.count==self.pair_sample or elapsed+1e-9<PERIOD or self.pending
                or age>PAIR_START_AGE):
            return None
        self.pair_sample=arm.count
        self.last_tick=now
        if elapsed>.24:
            self.waiting=True
            return None
        targets=self.advance_group(arm,elapsed)
        if targets is None or self.waiting:
            return None
        # Stage both goals against this same sample before the first write.
        # The second is never issued in this call. The normal stop, identity,
        # lease, feedback and error guards run again before it is eligible.
        for i in p.axes:
            self.validate_segment(arm,i,targets[i])
        self.last_feedback[first]=arm.count
        if targets[second]!=self.command[second]:
            self.pair_due=(now+PAIR_SPACING,targets)
        return self.issue(arm,now,first,targets[first])

    def prepare_hold(self,arm,now):
        # One acknowledged, positive-duration request per in-range idle
        # joint. Read the actual position again for each individual write.
        if (self.pending or self.hold_sample==arm.count or now-arm.stamp>.075
                or self.hold_last is not None and now-self.hold_last<PERIOD):
            return None
        self.hold_sample=arm.count
        if len(self.held)<len(self.plan.hold_axes):
            i=self.plan.hold_axes[len(self.held)]
            y=arm.rx[i]
            goal=round(y,1)
            if abs(y)>LIMITS[i] or abs(y-goal)>.001 or self.count>=self.plan.reserve:
                raise ValueError(f'J{i}の現在角で保持できません')
            seq=100+(self.seq-100+self.count)%32000
            self.held[i]=goal
            self.hold_last=now
            self.sent.add(seq)
            self.pending[seq]=now
            self.count+=1
            return seq,i,goal,HOLD_MS
        if arm.stamp-self.hold_last<HOLD_MS/1000:
            return None
        if not self.hold_stable or any(
                abs(x-y)>.16 if i in self.plan.axes or i==6 else idle_degrees(x,y)
                for i,(x,y) in enumerate(zip(arm.rx,self.hold_anchor))):
            self.hold_anchor=arm.rx[:]
            self.hold_stable=0
        self.hold_stable+=1
        if self.hold_stable>=3:
            if self.plan.kind=='group' and sync_edges(arm.rx):
                raise ValueError('保持中に多軸の開始範囲を外れました')
            self.hold_ready=True
            self.started=self.last_tick=now
            self.previous_sample=None
            self.speed_window.clear()
            self.velocity=[0.]*6
            self.measured_speed=None
        return None

    def secure_wrist(self,arm,now):
        # Re-read after settling. No extrapolation, retries or holding a
        # clamped target. This is a separate write with its own ACK.
        y=arm.rx[4]
        if not self.endpoint_near(4,y) or abs(y-round(y,1))>.001:
            raise ValueError('J4が復帰位置からずれました')
        if self.wrist_hold_at is None:
            if (self.pending or now-arm.stamp>.075 or self.count>=self.plan.reserve
                    or self.last_write[4] is None):
                raise ValueError('J4の復帰後の保持を確認できません')
            self.held[4]=round(y,1)
            self.wrist_hold_at=now
            self.hold_stable=0
            seq=100+(self.seq-100+self.count)%32000
            self.count+=1
            self.pending[seq]=now
            self.sent.add(seq)
            return seq,4,self.held[4],HOLD_MS
        if abs(y-self.held[4])>.16:
            raise ValueError('J4の保持中に角度が変わりました')
        if now-self.wrist_hold_at>HOLD_TIMEOUT:
            raise ValueError('J4の保持後の静止待ちがタイムアウトしました')
        if self.pending or arm.stamp-self.wrist_hold_at<HOLD_MS/1000 or self.sample==arm.count:
            return None
        self.sample=arm.count
        if not self.hold_stable or any(
                abs(v-w)>.16 if i in (4,6) else idle_degrees(v,w)
                for i,(v,w) in enumerate(zip(arm.rx,self.hold_anchor))):
            self.hold_anchor=arm.rx[:]
            self.settled=arm.stamp
            self.hold_stable=0
        self.hold_stable+=1
        if self.hold_stable>=3 and arm.stamp-self.settled>=.2:
            self.wrist_held=True
            return 'done'
        return None

    def next_inward(self,arm,now):
        # Positive duration, one ACK and fresh *measured* progress for
        # each leg. A frozen joint cannot earn a second command.
        p=self.plan
        i=p.axes[0]
        if (self.pending or now-arm.stamp>.075 or self.last_feedback[i]==arm.count
                or now-self.last_tick+1e-9<PERIOD):
            return None
        a,y,c=p.origin[i],arm.rx[i],self.command[i]
        if self.inward_due is not None:
            if (arm.stamp<self.inward_due or abs(y-c)>.65
                    or abs(self.inward_start)-abs(y)<.18):
                return None
        magnitude=max(abs(p.target[i]),abs(c)-1.6,abs(round(y,1))-WRIST_GAP)
        goal=math.copysign(round(magnitude,1),a)
        if (abs(goal)>LIMITS[i] or abs(goal)>=abs(c) or abs(goal)>=abs(y)
                or abs(y-goal)>WRIST_GAP+1e-5 or a*y<=0):
            raise ValueError('内側への移動量を確認できません')
        self.last_feedback[i]=arm.count
        self.last_tick=now
        step=self.issue(arm,now,i,goal)
        if not step:
            raise ValueError('内側への移動を確認できません')
        self.inward_start=y
        self.inward_due=now+servo_seconds(abs(y-goal),step[-1])
        self.phase=p.duration*abs(a-goal)/abs(p.delta[i])
        return step

    def next(self, arm, now):
        self.check(arm,now)
        if not self.number or self.waiting:
            if self.pair_due is not None:
                raise ValueError('2軸の実測更新が途絶えました')
            self.last_tick=now
            return None
        p=self.plan
        if not self.hold_ready:
            return self.prepare_hold(arm,now)
        if self.wrist_hold_at is not None:
            return self.secure_wrist(arm,now)
        if self.finished_at is not None:
            if now-self.finished_at>2.4:
                raise ValueError('終点に未到達です')
            if p.kind=='wrist' and (self.wrist_due is None or arm.stamp<self.wrist_due):
                return None
            if p.kind=='inward' and arm.stamp<self.inward_due:
                return None
            if self.sample!=arm.count and arm.stamp>self.finished_at:
                self.sample=arm.count
                error=max(abs(arm.rx[i]-p.target[i]) for i in p.axes)
                still=self.previous is None or all(
                    abs(x-y)<=.16 if i in p.axes or i==6 else not idle_degrees(x,y)
                    for i,(x,y) in enumerate(zip(self.previous,arm.rx)))
                self.previous=arm.rx[:]
                if (p.paired or p.kind=='wrist') and self.stable:
                    still=still and all(abs(self.stable_start[i]-arm.rx[i])<=.16 for i in p.axes)
                near=(all(self.endpoint_near(i,arm.rx[i]) for i in p.axes)
                      and (error<=.25 or now-self.finished_at>=1.15))
                if p.kind=='align' and sync_edges(arm.rx):
                    near=False
                if not near or not still:
                    self.stable=0
                else:
                    if not self.stable:
                        self.settled=arm.stamp
                        self.stable_start=arm.rx[:]
                    self.stable+=1
                    if self.stable>=3 and arm.stamp-self.settled>=.2 and not self.pending:
                        if p.kind=='wrist':
                            return self.secure_wrist(arm,now)
                        self.residual=error>.25
                        self.residuals={i:round(abs(arm.rx[i]-p.target[i]),1) for i in p.axes}
                        return 'done'
            return None
        if p.kind=='inward':
            return self.next_inward(arm,now)
        if p.paired:
            return self.next_pair(arm,now)
        if p.kind=='wrist' and now-arm.stamp>.075:
            return None
        elapsed=now-self.last_tick
        i=p.axes[self.cursor%len(p.axes)]
        if (elapsed+1e-9<p.period or arm.count==self.last_feedback[i] or
                self.last_write[i] is not None and now-self.last_write[i]+1e-9<PERIOD):
            return None
        self.last_tick=now
        if self.count>=p.reserve:
            raise ValueError('Jetsonの送信周期が乱れました')
        if self.pending or elapsed>.24:
            self.waiting=True
            return None
        self.last_feedback[i]=arm.count
        self.cursor+=1
        # Advance only if every axis has enough feedback headroom. No
        # replay after a gap. Repeated samples cannot create new credit.
        if p.kind=='group':
            desired=self.advance_group(arm,elapsed)
            if desired is None:
                return None
        else:
            phase=p.duration if p.kind in ('align','wrist') else min(p.duration,self.phase+min(elapsed,1.25*p.period))
            desired=p.at(phase)
            if all(abs(desired[k]-arm.rx[k])<=self.lead(k)+1e-6 for k in p.axes):
                self.phase=phase
            else:
                desired=p.at(self.phase)
        return self.issue(arm,now,i,desired[i])

    def validate_segment(self,arm,i,goal):
        p=self.plan
        y,c=arm.rx[i],self.command[i]
        if p.kind=='wrist' and (
                i!=4 or goal!=p.target[4] or self.last_write[4] is not None
                or abs(y)<=LIMITS[4] or abs(y-goal)>WRIST_GAP+1e-5
                or y*goal<=0 or abs(y-p.origin[4])>.25):
            raise ValueError('J4の復帰距離または方向が変わりました')
        if (abs(goal)>LIMITS[i] or abs(y-goal)>self.lead(i)+1e-5 or
                abs(goal-c)>(1.36 if p.paired else max(2.01,1.25*p.peak[i]*p.period*len(p.axes)+.11))):
            raise ValueError(f'J{i} 区間の移動量が過大です')

    def issue(self,arm,now,i,goal):
        p=self.plan
        self.validate_segment(arm,i,goal)
        step=None
        y,c=arm.rx[i],self.command[i]
        if goal!=c and (goal-y)*p.delta[i]>0 and round(y,1)!=goal:
            if self.count>=p.reserve or self.pending:
                raise ValueError('指令番号または応答を確認できません')
            if self.progress_at[i] is None:
                self.progress_at[i]=now
            seq=100+(self.seq-100+self.count)%32000
            self.sent.add(seq)
            self.pending[seq]=now
            self.last_write[i]=now
            self.count+=1
            # A group slot can land between two feedback frames. Only for
            # duration estimation, account for already measured forward travel
            # up to the previous command. Never change the position envelope.
            gap=abs(y-goal)
            rate=max(2.,p.peak[i])
            if (p.speed==10 and (c-y)*self.velocity[i]>0 and (c-y)*p.delta[i]>0 and
                    .4*rate<=abs(self.velocity[i])<=rate+1.):
                # Trim the next duration as lag builds beyond one nominal
                # slot. No compensation at rest, on reversal or on overspeed.
                if p.paired and p.axes==[3,5] and rate>=5:
                    # Baseline handoff prediction is capped at 30%.
                    dt=min(.075,now-arm.stamp+PAIR_LAG[i])
                    advance=min(abs(c-y),dt*min(rate,abs(self.velocity[i])),.30*gap)
                    if (i==3 and p.delta[3]==-p.delta[5] and p.delta[3]>=8.
                            and self.phase>=p.ramp and goal-c>=.8-1e-6 and goal!=p.target[i]):
                        advance=forearm_advance(gap,c-y,self.velocity[i],
                                                 self.phase-p.ramp,advance)
                else:
                    nominal=max(.12,p.period*(1 if p.paired else len(p.axes)))*rate
                    advance=min(abs(c-y),.20*gap,max(min(.11,now-arm.stamp)*min(rate,abs(self.velocity[i])),
                                                     .5*(gap-nominal)))
                rate*=gap/(gap-advance)
            step=(seq,i,goal,command_ms(gap,rate))
            if p.kind=='wrist':
                self.wrist_start=y
                self.wrist_due=now+servo_seconds(gap,step[-1])
        self.command[i]=goal
        if self.command==p.target:
            self.finished_at=now
        return step
