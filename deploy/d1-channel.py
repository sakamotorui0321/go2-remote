"""One SSH connection. Check local telemetry again before each explicit request."""
import ctypes as c
import json
import math
import os
import select
import re
import sys
import time

from arm import Arm
from d1_local import LocalPlan, LocalRun, local_ready, MAX_SAMPLE
from d1_jog import (Activation, Follow, FOLLOW_TTL, SEND_MAX_AGE, blocked,
                    segment_ms, target_for, verified_session, SyncPlan, SyncStages,
                    activation_issue, same_angle_issue, MIN_SEGMENT_MS,
                    SyncRun, SYNC_BLOCK, sync_ready, SYNC_LEASE, LIMITS)


def open_channels():
    dds = c.CDLL('./d1.so')
    dds.servo6.argtypes = [c.POINTER(c.c_double), c.c_char_p]
    dds.servo_time.restype = dds.feedback_time.restype = c.c_int64
    dds.sample.argtypes = [c.c_char_p, c.c_size_t]
    dds.step_joint.argtypes = [c.c_int, c.c_int, c.c_double, c.c_char_p, c.c_int]
    dds.step_sync.argtypes = [c.c_int, c.POINTER(c.c_double), c.c_double, c.c_char_p]
    dds.power_on.argtypes = [c.c_int, c.c_char_p]
    dds.command_peer.restype = dds.sample_source.restype = c.c_char_p
    if dds.init_channels() < 0:
        sys.exit(1)
    return dds


class Channel:
    def __init__(self, dds, pair, hold=None, *, timing_verified=False):
        self.dds = dds
        self.pair = pair
        self.buf = c.create_string_buffer(4096)
        self.arm = Arm()
        self.arm.timing_verified = (timing_verified is True and isinstance(pair, list)
                                    and len(pair) == 2 and len(set(pair)) == 2)
        self.activation = Activation()
        self.last_step = self.last_manual = -10.
        self.sources = {1: '', 3: ''}
        self.guard = self.stream = None
        self.closed = set()
        self.seen = set()
        self.pending = set()
        self.hold = hold
        self.j6_pair_at = self.j6_stamp = self.j6_raw_stamp = self.j6_topic = None
        self.sync = None
        self.local = None
        self.stages = SyncStages()

    def local_event(self, run, active, note, step=None, *, settled=False):
        now=time.monotonic()
        self.emit(now,self.dds.matched(),dict(local_status=run.key,active=active,
                  result=note,command=run.command,step=step,count=run.count,
                  phase=round(run.phase,4),waiting=run.waiting,feedback_at=self.arm.stamp,
                  flags_at=self.arm.flags_at,progress=run.progress,
                  velocity=run.measured_speed, measured=self.arm.rx,
                  holding=list(run.held),hold_ready=run.hold_ready,settled=settled,
                  wrist_held=run.wrist_held))

    def end_local(self, reason, *, settled=False):
        run,self.local=self.local,None
        if run:
            self.closed.add(run.key)
            self.last_step=self.last_manual=time.monotonic()
            self.local_event(run,False,reason,settled=settled)

    def local_control(self, req, peer, now):
        op,key=req['local'],req.get('key')
        if not isinstance(key,str) or not re.fullmatch('[a-f0-9]{32}',key):
            raise ValueError('経路ID不正')
        if op=='stop':
            if self.local and self.local.key==key:
                self.end_local('送信停止')
            self.closed.add(key)
            return
        if not peer or peer!=self.sources[3] or not self.arm.fixed_zero or not self.arm.timing_verified:
            raise ValueError('通信元未確認')
        if op=='keep':
            if not self.local or self.local.key!=key:
                raise ValueError('経路終了')
            self.local.keep(req['number'],req['issued'],now)
            return
        if (op!='start' or self.local or self.sync or key in self.closed or
                now-self.last_step<1 or self.guard and now-self.guard.seen<FOLLOW_TTL
                or type(req.get('stamp')) not in (int,float) or not 0<=now-req['stamp']<MAX_SAMPLE):
            raise ValueError('重複または古い開始要求')
        problem=local_ready(self.arm,now)
        if problem:
            raise ValueError(problem)
        plan=LocalPlan(req['origin'],req['path'])
        if any(abs(x-y)>.25 for x,y in zip(self.arm.rx,plan.origin)):
            raise ValueError('開始角が変わりました')
        checked=LocalPlan(self.arm.rx,req['path'])
        if (plan.axes!=checked.axes or plan.hold_axes!=checked.hold_axes
                or any(abs(x-y)>.25 for x,y in zip(plan.target,checked.target))):
            raise ValueError('補正対象が変わりました')
        seq=req['seq']
        if type(seq) is not int or not 100<=seq<32100:
            raise ValueError('指令番号不正')
        reserved={100+(seq-100+i)%32000 for i in range(plan.reserve)}
        if self.seen & reserved:
            raise ValueError('指令番号重複')
        self.stop_stream()
        self.seen.update(reserved)
        self.local=LocalRun(plan,key,seq,now,prepare_hold=True)
        self.local_event(self.local,True,'操作信号待ち')

    def tick_local(self):
        peer=self.verify()
        run=self.local
        if not run:
            return
        try:
            now=time.monotonic()
            if not peer or peer!=self.sources[3]:
                raise ValueError('通信元の変化')
            step=run.next(self.arm,now)
            if step=='done':
                note='目標付近で完了'
                if run.residual:
                    note='目標付近で停止（残差あり）'
                    if run.plan.paired:
                        note='目標付近で停止　残差 '+' / '.join(
                            f'J{i} {v:.1f}°' for i,v in run.residuals.items())
                self.end_local(note,settled=True)
                return
            if step:
                seq,joint,angle,ms=step
                if (self.dds.step_joint(seq,joint,angle,peer.encode(),ms)!=0):
                    raise ValueError('D1への送信失敗')
                self.last_step=now
            # Keep reporting while waiting for the last servo move to settle.
            if step or now-getattr(run,'reported',0)>=.10:
                run.reported=now
                note='保持準備' if not run.hold_ready else '実測待ち' if run.waiting else '移動中'
                self.local_event(run,True,note,step)
        except ValueError as exc:
            self.end_local(str(exc))

    def check_j6(self, now, evidence):
        # Every packet is authenticated locally before reaching this check.
        # Don't wait for the PC to receive an invalid reading and request a stop.
        ns = evidence['feedback_ns']
        raw_ns = evidence.get('servo_ns')
        topic = evidence.get('topic')
        valid = (not evidence.get('invalid') and 0 < ns < 2**63-1 and
                 (self.j6_stamp is None or ns > self.j6_stamp))
        if raw_ns is not None:
            valid = (valid and topic in (1,2) and self.j6_topic in (None,topic)
                     and 0 < raw_ns < 2**63-1 and abs(raw_ns-ns) <= 120000000
                     and (self.j6_raw_stamp is None or raw_ns > self.j6_raw_stamp)
                     and abs(evidence['servo_deg']-self.arm.rx[6]) <= .110001)
        if not valid:
            self.j6_pair_at = self.j6_stamp = self.j6_raw_stamp = self.j6_topic = None
            if self.sync:
                self.end_sync('J6の通信元・角度・時刻が一致しません')
            return
        self.j6_stamp = ns
        if raw_ns is not None:
            self.j6_topic = topic
            self.j6_pair_at = now
            self.j6_raw_stamp = raw_ns

    def j6_current(self, now):
        return self.j6_pair_at is not None and 0 <= now-self.j6_pair_at < .30

    def sync_event(self, run, note, active):
        self.emit(time.monotonic(), self.dds.matched(), dict(
            sync_status=run.token, active=active, result=note, command=run.command,
            count=run.count, speed=run.plan.speed, max_speed=self.stages.ceiling()))

    def end_sync(self, reason, completed=False):
        run = self.sync
        self.sync = None
        if run:
            self.closed.add(run.token)
            self.last_step = self.last_manual = time.monotonic()
            if completed:
                self.stages.complete(run.plan)
            else:
                self.stages = SyncStages()
            self.sync_event(run, reason, False)

    def sync_control(self, req, peer, now):
        op, token = req['sync'], req['key']
        if not isinstance(token,str) or not re.fullmatch('[a-f0-9]{32}',token):
            raise ValueError('同期ID不正')
        if op == 'stop':
            if self.sync and self.sync.token == token:
                self.end_sync('送信停止')
            self.closed.add(token)
            return
        if (not peer or not self.arm.fixed_zero or peer != self.sources[3] or
                type(req['stamp']) not in (int,float) or not 0 <= now-req['stamp'] < .20):
            raise ValueError('実測または通信元の確認待ち')
        if op == 'keep':
            if not self.sync or token != self.sync.token:
                raise ValueError('同期終了')
            self.sync.check(self.arm,now,self.hold)
            issued = req['issued']
            if (type(issued) not in (int,float) or not 0 <= now-issued < SYNC_LEASE
                    or self.sync.number and issued <= self.sync.keep_at):
                raise ValueError('押下確認が古くなりました')
            self.sync.keep(req['number'], now)
            self.sync.keep_at = issued
            return
        if (op != 'begin' or self.sync or token in self.closed or now-self.last_step < 1 or
                self.guard and now-self.guard.seen < FOLLOW_TTL):
            raise ValueError('ほかの操作中です')
        if not self.j6_current(now):
            raise ValueError('J6の照合待ち')
        seq = req['seq']
        if type(seq) is not int or not 100 <= seq < 32100:
            raise ValueError('同期番号不正')
        reserved = {100+(seq-100+i)%32000 for i in range(SYNC_BLOCK+1)}
        if self.seen & reserved:
            raise ValueError('同期番号重複')
        plan = SyncPlan(req['origin'], req['delta'], req['speed'])
        reason = sync_ready(self.arm, now, self.hold, plan, self.stages)
        if reason:
            raise ValueError(reason)
        self.stop_stream()
        self.seen.update(reserved)
        self.sync = SyncRun(plan, token, seq, now)
        self.sync_event(self.sync, '押下確認待ち', True)

    def tick_sync(self):
        if not self.sync:
            return
        peer = self.verify()
        if not self.sync:
            return
        now = time.monotonic()
        try:
            if not self.j6_current(now):
                raise ValueError('J6の照合が途絶えました')
            frame = self.sync.next_frame(self.arm, now, self.hold)
            if frame == 'done':
                self.end_sync('多軸完了', True)
            elif frame is not None:
                seq,q = frame
                if any(same_angle_issue(self.arm, i, x) for i, x in enumerate(q)):
                    raise ValueError('同一角度の再送を防ぐため停止しました')
                raw = (c.c_double*7)(*q)
                if self.dds.step_sync(seq, raw, self.hold, peer.encode()) != 0:
                    raise ValueError('多軸指令の書き込み失敗')
                self.last_step = now
                self.sync_event(self.sync, '停止確認中' if self.sync.final else '同期移動中', True)
        except ValueError as exc:
            self.end_sync(str(exc))

    def stop_stream(self):
        if self.stream is not None:
            self.closed.add(self.stream)
        self.stream = self.guard = None
        self.pending.clear()

    def lose_feedback(self):
        self.end_local('角度・状態または通信元の途絶')
        self.j6_pair_at = self.j6_stamp = self.j6_raw_stamp = self.j6_topic = None
        # A stale or mismatched stream cannot resume on a burst of fresh-looking
        # samples. Require both participants again and restart the rest check.
        self.stop_stream()
        self.end_sync('角度・状態または通信元を確認できません')
        self.stages = SyncStages()
        self.sources = {1: '', 3: ''}
        self.arm.fixed_zero = False
        self.arm.stamp = self.arm.flags_at = self.arm.flags = None
        self.arm.anchor = self.arm.stable_since = None
        if self.activation.stage is not None:
            self.activation.failed = True

    def expire(self, now):
        if any(stamp is not None and now - stamp >= FOLLOW_TTL
               for stamp in (self.arm.stamp, self.arm.flags_at)):
            self.lose_feedback()

    def verify(self):
        peer = self.dds.command_peer().decode()
        verified = verified_session(self.pair, self.sources[3], self.sources[1], peer)
        if self.arm.fixed_zero and not verified:
            self.lose_feedback()
        self.arm.fixed_zero = verified
        return peer

    def emit(self, stamp, matched, packet):
        print(json.dumps([stamp, bool(matched), packet, self.arm.fixed_zero],
                         separators=(',', ':')), flush=True)

    def receive(self):
        self.expire(time.monotonic())
        if self.sync:
            try:
                self.sync.check(self.arm,time.monotonic(),self.hold)
            except ValueError as exc:
                self.end_sync(str(exc))
        # The reader uses KEEP_LAST 32. Never approve a move on a saturated
        # batch where the newest angle/status may still be in the queue.
        for _ in range(32):
            n = self.dds.sample(self.buf, len(self.buf))
            if n < 0:
                sys.exit(1)
            if not n:
                return True
            now = time.monotonic()
            self.expire(now)
            try:
                packet = json.loads(self.buf.value)
            except ValueError:
                continue
            if not isinstance(packet, dict):
                continue
            address = packet.get('address')
            if type(address) is not int or address not in (2, 3):
                continue
            # Only the bridge can acknowledge a local write to DDS.
            packet.pop('sent', None)
            packet.pop('sync_status', None)
            packet.pop('local_status', None)
            packet.pop('j6_evidence', None)
            source = self.dds.sample_source().decode()
            if address == 3:
                if not self.sources[3] or source != self.sources[3]:
                    continue
                data = packet.get('data')
                if not isinstance(data, dict):
                    continue
                self.activation.observe(packet)
                seq = packet.get('seq')
                if self.sync and type(seq) is int and seq in self.sync.sent:
                    if any(data.get(k) == 0 for k in ('recv_status','exec_status')):
                        self.end_sync('D1が多軸指令を拒否')
                    elif (packet.get('funcode') == 1 and type(data.get('recv_status')) is int
                          and data['recv_status'] == 1):
                        self.sync.pending.pop(seq, None)
                if (type(seq) is int and seq in self.pending and
                        any(data.get(k) == 0 for k in ('recv_status', 'exec_status'))):
                    self.stop_stream()
            if address == 2:
                previous = self.arm.count
                self.arm.receive(self.buf.value, now)
                kind = packet.get('funcode')
                if kind == 1:
                    self.sources[1] = source if self.arm.count > previous else ''
                elif kind == 3:
                    self.sources[3] = source if self.arm.flags else ''
                if self.arm.motor_fault:
                    self.stop_stream()
            peer = self.verify()
            if self.local:
                try:
                    self.local.ack(packet)
                    self.local.check(self.arm,now)
                except ValueError as exc:
                    self.end_local(str(exc))
            if (address == 2 and kind == 1 and self.arm.fixed_zero and
                    self.arm.count > previous and hasattr(self.dds,'servo6')):
                # Independent reader. Never consume J6 evidence from the JSON sender.
                evidence=dict(feedback_ns=self.dds.feedback_time())
                value=c.c_double()
                rc=self.dds.servo6(c.byref(value),self.sources[1].encode())
                if rc==1 and math.isfinite(value.value):
                    evidence.update(servo_deg=value.value,servo_ns=self.dds.servo_time(),
                                    topic=self.dds.servo_topic())
                    if evidence['topic'] not in (1,2):
                        evidence['invalid']=True
                elif rc!=0:
                    evidence['invalid']=True
                self.check_j6(now,evidence)
                packet['j6_evidence']=evidence
            # Do not let a newer sample hide a transient fault observed
            # between two requests. Command silence alone is handled below.
            if (self.guard and now-self.guard.seen <= FOLLOW_TTL
                    and self.guard.fault(self.arm, now)):
                self.stop_stream()
            if self.sync:
                try:
                    self.sync.check(self.arm,now,self.hold)
                except ValueError as exc:
                    self.end_sync(str(exc))
            if self.arm.motor_fault or self.arm.flags not in ([1,1,0],[1,1,1]):
                self.stages = SyncStages()
            self.emit(time.monotonic(), peer, packet)
        self.lose_feedback()
        return False

    def motion(self, req, seq, now, peer):
        if 'activation' in req:
            issue = activation_issue(self.arm)
            if issue:
                raise ValueError(issue)
            if 'stream' in req or 'delta' in req or now - self.last_step < 1:
                raise ValueError()
            stage = req['activation']
            angle = self.activation.check(self.arm, now, stage, seq, req['pose'])
            self.last_step = self.last_manual = now
            self.stop_stream()
            rc = (self.dds.power_on(seq, peer) if stage == 'power'
                  else self.dds.step_joint(seq, 5, angle, peer, MIN_SEGMENT_MS))
            event = dict(seq=seq, sent=rc == 0, activation=stage,
                         held_angle=angle if stage == 'enable' else None)
            self.activation.observe(event)
            return event

        joint, target = req['joint'], req['target']
        if not self.arm.rx or abs(self.arm.rx[4])>LIMITS[4]:
            raise ValueError('J4の復帰が必要です')
        if self.arm.timing_verified:
            raise ValueError('Jetsonの経路確認済み操作を使用してください')
        if type(target) not in (int, float) or not math.isfinite(target):
            raise ValueError()
        if type(joint) is not int or not 0 <= joint < 6 or same_angle_issue(self.arm, joint, target):
            raise ValueError()
        duration = 0
        if 'stream' in req:
            key = req['stream']
            if (not isinstance(key, str) or len(key) != 32 or key in self.closed
                    or 'delta' in req or now-self.last_manual < 1 or now-self.last_step < .085
                    or (self.stream == key and self.guard and joint != self.guard.joint)):
                raise ValueError()
            if key != self.stream:
                self.stop_stream()
                self.stream = key
            if not self.guard or now-self.guard.seen >= FOLLOW_TTL:
                # A pause in commands with *continuous* telemetry still
                # requires a fresh start-from-rest check, never a catch-up.
                self.guard = Follow(self.arm, now, joint)
            self.guard.check(self.arm, now, joint, target)
            duration = segment_ms(self.arm.rx[joint], target)
            self.pending.add(seq)
        else:
            if now-self.last_step < 1 or blocked(self.arm, now):
                raise ValueError()
            expected = target_for(self.arm.rx, joint, req['delta'])
            if abs(expected-target) > .15:
                raise ValueError()
            self.last_manual = now
            self.stop_stream()
        self.last_step = now
        sent = self.dds.step_joint(seq, joint, target, peer, duration) == 0
        if not sent:
            self.stop_stream()
        return dict(seq=seq, sent=sent)

    def dispatch(self, line):
        # Read after stdin becomes ready as well, in case a new DDS sample
        # arrived during select. All stamps below use the Jetson clock.
        drained = self.receive()
        peer = self.verify()
        now = time.monotonic()
        self.expire(now)
        seq = key = None
        try:
            req = json.loads(line)
            if not isinstance(req,dict):
                raise ValueError()
            if 'local' in req:
                key=req.get('key')
                try:
                    if not drained:
                        raise ValueError('受信滞留')
                    self.local_control(req,peer,now)
                except (ValueError, KeyError, TypeError, OverflowError) as exc:
                    self.end_local(str(exc) or '経路更新失敗')
                    if isinstance(key,str) and len(key)==32:
                        self.closed.add(key)
                        self.emit(time.monotonic(),self.dds.matched(),dict(
                            local_status=key,active=False,result=str(exc) or '経路を開始できません'))
                return
            if self.local:
                self.end_local('別の操作を検出')
                return
            if 'sync' in req:
                key = req.get('key')
                if not drained:
                    raise ValueError('受信滞留')
                try:
                    self.sync_control(req, peer, now)
                except (ValueError,KeyError,TypeError,OverflowError) as exc:
                    self.end_sync('多軸の更新失敗')
                    if isinstance(key,str) and len(key)==32:
                        self.closed.add(key)
                        self.emit(time.monotonic(), self.dds.matched(), dict(
                            sync_status=key,active=False,result=str(exc) or '多軸の更新失敗',max_speed=2))
                return
            if self.sync:
                raise ValueError()
            seq = req['seq']
            key = req.get('stream')
            if type(seq) is not int or not 100 <= seq < 32100 or seq in self.seen:
                raise ValueError()
            self.seen.add(seq)
            if (not drained or not peer or not self.arm.fixed_zero or peer != self.sources[3]
                    or type(req['stamp']) not in (int, float)
                    or not 0 <= now - req['stamp'] < SEND_MAX_AGE):
                raise ValueError()
            event = self.motion(req, seq, now, peer.encode())
        except (ValueError, KeyError, TypeError, OverflowError):
            self.end_sync('同期中の指令競合')
            self.stop_stream()
            if isinstance(key, str) and len(key) == 32:
                self.closed.add(key)
            event = dict(seq=seq, sent=False)
        self.emit(time.monotonic(), self.dds.matched(), event)


def serve(channel, fd, *, observe_only=False):
    # Read only available bytes. A fragmented line must not suspend the DDS
    # loop. The PC waits for acceptance before sending another segment.
    line = b''
    while True:
        channel.receive()
        if not select.select([fd], [], [], .005)[0]:
            if not observe_only and not line:
                if channel.local and channel.receive():
                    channel.tick_local()
                elif channel.sync and channel.receive():
                    channel.tick_sync()
            continue
        data = os.read(fd, 512)
        # Observation sessions have no command protocol. Any input,
        # including an otherwise valid command, closes the bridge.
        if not data or observe_only:
            return
        line += data
        if channel.local and len(line)<=512 and b'\n' in line[:-1]:
            # SSH can merge lease messages. Drain these only during a
            # running path, with no intervening writes, and stop on a cancel.
            while b'\n' in line:
                raw,line=line.split(b'\n',1)
                try:
                    msg=json.loads(raw)
                except ValueError:
                    return
                if (not isinstance(msg,dict) or not channel.local or
                        msg.get('key')!=channel.local.key or msg.get('local') not in ('keep','stop')):
                    return
                channel.dispatch(raw)
            continue
        if len(line) > 512 or b'\n' in line[:-1]:
            # Oversized or queued requests are ambiguous. Close this session
            # without forwarding any of the backlog.
            return
        if line.endswith(b'\n'):
            channel.dispatch(line)
            line = b''


if __name__ == '__main__':
    tested_pair = json.loads(os.environ.get('D1_TESTED_PAIR', '[]'))
    hold = json.loads(os.environ.get('D1_SYNC_HOLD','null'))
    observe_only = os.environ.get('D1_OBSERVE_ONLY') != '0'
    if observe_only and hold is not None:
        raise SystemExit('Invalid observation configuration')
    timing = os.environ.get('D1_TIMING_VERIFIED') == '1'
    serve(Channel(open_channels(), tested_pair, hold, timing_verified=timing),
          sys.stdin.fileno(), observe_only=observe_only)
