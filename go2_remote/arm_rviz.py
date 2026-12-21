"""Private RViz2 display on a dedicated Xvfb screen. Run with deploy/run-arm.sh."""
import argparse
import hashlib
import io
import json
import math
import os
import signal
import secrets
import subprocess
import tempfile
import threading
import time
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import ImageGrab
import rclpy
import yaml
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import JointState
from tf2_msgs.msg import TFMessage
from visualization_msgs.msg import Marker
from .arm import Arm, FOLD_TARGET, StartLesson, joint_positions
from .d1_jog import (Activation, Jog, LIMITS, SyncPlan, SyncRun, SyncStages, sync_ready,
                     telemetry_error, verified_hold, SYNC_BLOCK, SYNC_LEASE,
                     activation_issue, same_angle_issue, sync_edges)
from .d1_config import HOST_ALIAS, KNOWN_TARGETS, OVERLAY
from .d1_transport import bridge_script, elapsed_clock, identify_d1, J6Audit, windows_command
from .server import handler_for, DEFAULT
from .d1_owner import LocalOwner
from .d1_program import build_inward
from .d1_local import inward_targets
from .d1_sequence import ProgramLesson, WristLesson, matches

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / 'artifacts/d1-check-20261216/d1_model.zip'
SHA = '76cbe7725b1640cf214a6aa97e27d995c33ad5e4a4e7f29d57ec7ff7346a7164'
LINKS = {'Link1', 'Link2', 'Link3', 'Link4', 'Link5', 'Link6', 'Link7_1', 'Link7_2'}


def model(directory):
    if hashlib.sha256(ARCHIVE.read_bytes()).hexdigest() != SHA:
        raise ValueError('Unexpected D1 archive')
    with zipfile.ZipFile(ARCHIVE) as z:
        tree = ET.fromstring(z.read('d1_description/urdf/d1_description.urdf'))
        for mesh in tree.iter('mesh'):
            name = Path(mesh.get('filename')).name
            path = directory / name
            path.write_bytes(z.read('d1_description/meshes/' + name))
            mesh.set('filename', path.as_uri())
        for i, color in enumerate(tree.iter('color')):
            color.set('rgba', '0.14 0.68 0.78 1' if i in (0, 3, 6) else '0.85 0.90 0.97 1')
        # KDL ignores root inertia. Omit it only in this display-only copy.
        base = tree.find("link[@name='base_link']")
        inertia = base.find('inertial')
        if inertia is not None:
            base.remove(inertia)
        file = directory / 'description.yaml'
        params = {'robot_description': ET.tostring(tree, encoding='unicode')}
        file.write_text(yaml.safe_dump({'robot_state_publisher': {'ros__parameters': params}}))
        return file


def valid_view(frame, initial):
    # With this dark theme, RViz draws unresolved links in solid white.
    hist = frame.convert('L').histogram()
    if sum(hist[245:]) > 100:
        return False
    # Don't accept an empty grid on startup. Later allow panning off screen.
    return not initial or (sum(hist[:55]) > 10000 and sum(hist[110:220]) > 500)


class Display(LocalOwner):
    @staticmethod
    def local_now():
        return elapsed_clock()

    def __init__(self, target=None, hold=None, *, observe_only=False):
        if observe_only and (hold is not None or not target):
            raise ValueError('観測専用モードでは接続先のみ指定してください')
        self.observe_only = observe_only
        if hold is not None and (not target or not verified_hold(hold)):
            raise ValueError('J6設定不正')
        self.hold = hold
        self.stages = SyncStages()
        self.preview = self.sync = self.sync_q = self.trace = None
        self.sync_result = ''
        self.target = target
        self.j6 = J6Audit(target)
        self.arm = Arm()
        if target is None:
            self.arm.command(dict(action='select',index=5),elapsed_clock())
        self.jogger = Jog()
        self.activation = Activation()
        self.matched = False
        self.remote_samples = {}
        self.last_remote = None
        self.offset = None
        self.lock = threading.Lock()
        self.view_epoch = 0
        self.image = None
        self.rendered = 0.
        self.wait_reason = 'RViz2 の起動を待っています'
        self.screen = threading.Lock()
        self.fold_lock = threading.Lock()
        self.meshes = None
        self.ssh = None
        self.done = threading.Event()
        self.last_client = elapsed_clock()

    def invalidate_view(self):
        self.checked_inward=None
        # Under lock. An in-flight screenshot belongs to the previous pose.
        self.end_sync('画面切替または実測途絶')
        self.view_epoch += 1
        self.image = None
        self.rendered = 0.
        self.wait_reason = '新しい姿勢の描画を待っています'

    def commit_view(self, epoch, captured, image, reason):
        with self.lock:
            if epoch != self.view_epoch:
                return
            self.wait_reason = reason
            self.rendered = 0. if reason else captured
            self.image = image
            if reason:
                self.end_sync(reason)
                self.jogger.cancel(reason)

    def j6_status(self,now):
        linked = bool(self.matched and self.arm.fixed_zero and self.ssh and
                      self.ssh.poll() is None and len(self.remote_samples)==2)
        return self.j6.report(now,linked,self.arm.flags_at if self.arm.flags else None,self.arm.motor_fault)

    def j6_report(self):
        # Snapshot only. Polling this endpoint cannot start the robot, extend
        # an operator lease, or update the viewer's inactivity timeout.
        with self.lock:
            return self.j6_status(elapsed_clock())

    def reset_feedback(self):
        self.local_end('Jetson切断',False)
        self.j6 = J6Audit(self.target)
        self.end_sync('Jetson接続終了',notify=False)
        self.stages = SyncStages()
        if self.arm.mode == 'live':
            self.invalidate_view()
        self.jogger.cancel('Jetsonの接続が切れました')
        self.remote_samples.clear()
        self.last_remote = self.offset = None
        self.arm.anchor = self.arm.stable_since = None
        self.arm.stamp = self.arm.flags_at = self.arm.flags = None
        self.arm.fixed_zero = self.matched = False
        self.arm.timing_verified = False

    def ingest(self, stamp, matched, packet, verified, now):
        # Called under lock. Preserve inter-packet gaps when SSH delivers a
        # burst. The minimum offset is a relative clock estimate, not a
        # measured one-way latency. Jetson checks the original stamps again.
        if (type(stamp) not in (float, int) or not math.isfinite(stamp)
                or not isinstance(packet, dict) or type(matched) is not bool
                or (self.last_remote is not None and stamp < self.last_remote)):
            self.reset_feedback()
            return
        self.last_remote = stamp
        delta = now - stamp
        self.offset = delta if self.offset is None else min(self.offset, delta)
        sample_at = min(now, stamp + self.offset)
        self.matched = matched
        self.arm.fixed_zero = verified is True
        previous = self.arm.count
        prior_stamp = self.arm.stamp
        self.arm.receive(json.dumps(packet), sample_at)
        if self.arm.count > previous:
            if self.arm.mode == 'live' and (prior_stamp is None or now-prior_stamp >= .45):
                self.invalidate_view()
            self.remote_samples[1] = stamp
        if (packet.get('address') == 2 and packet.get('funcode') == 3
                and self.arm.flags and self.arm.flags_at == sample_at):
            self.remote_samples[3] = stamp
        if not self.matched or not self.arm.fixed_zero:
            self.j6.invalidate('通信元の照合待ち')
            self.remote_samples.clear()
            self.stages = SyncStages()
            self.end_sync('通信元未確認')
            self.activation.disconnect()
            self.arm.anchor = self.arm.stable_since = None
        else:
            self.activation.observe(packet)
            if self.arm.count>previous:
                self.j6.observe(sample_at,self.arm.rx,packet.get('j6_evidence'))
                if self.sync and self.target in KNOWN_TARGETS and (
                        not self.j6.window or self.j6.last_servo is None or
                        sample_at-self.j6.last_pair_at >= .30):
                    self.end_sync('J6の照合が途絶えました')
        if self.arm.motor_fault or self.arm.flags not in ([1,1,0],[1,1,1]):
            self.stages = SyncStages()
            self.preview = None
        self.local_input(packet,stamp,now)
        self.sync_input(packet,now)
        self.jogger.result(packet)
        self.jogger.observe(self.arm, now, matched and self.arm.fixed_zero)

    def feedback(self, target, key):
        args = windows_command('ssh.exe') + ['-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
                '-o', 'ConnectTimeout=4', '-o', 'ServerAliveInterval=3',
                '-o', 'ServerAliveCountMax=2', '-o', 'StrictHostKeyChecking=yes',
                '-o', 'HostKeyAlias=' + HOST_ALIAS, '-i', key, 'unitree@' + target, 'bash -s']
        while not self.done.is_set():
            known=target in KNOWN_TARGETS
            pair,source = identify_d1(audit=True,via_jetson=target == OVERLAY) if known else ([],{})
            if self.done.is_set():
                break
            if known and not pair:
                # A cable address may still be coming up. Retry the identity
                # check before opening any bridge, never ingest unverified data.
                self.done.wait(4)
                continue
            timing = source.get('timing_verified') is True
            script = bridge_script(pair, self.hold, observe_only=self.observe_only, timing_verified=timing)
            unverified = None
            with self.lock:
                self.activation = Activation()
                self.j6 = J6Audit(target,source)
                self.arm.timing_verified = timing
            try:
                with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                    self.ssh = proc
                    proc.stdin.write(script)
                    proc.stdin.flush()
                    for line in proc.stdout:
                        try:
                            stamp, matched, packet, fixed_zero = json.loads(line)
                        except (ValueError, TypeError):
                            continue
                        with self.lock:
                            self.ingest(stamp, matched, packet, fixed_zero, elapsed_clock())
                        if fixed_zero is True:
                            unverified = None
                        elif unverified is None:
                            unverified = elapsed_clock()
                        elif elapsed_clock()-unverified > (8 if pair else 60):
                            # A D1 restart may change both DDS participants while
                            # the Jetson SSH connection remains open.
                            proc.terminate()
                            break
                        if self.done.is_set():
                            proc.terminate()
                            break
            except OSError as exc:
                print('D1 SSH:', exc, flush=True)
            finally:
                with self.lock:
                    self.reset_feedback()
                    self.ssh = None
            self.done.wait(4)

    def link_error(self, now):
        if self.observe_only:
            return '観測専用。実機への送信は無効です'
        if not self.matched or not self.ssh or self.ssh.poll() is not None:
            return 'D1の制御受信先を一意に確認できません'
        if not self.arm.fixed_zero or len(self.remote_samples) != 2:
            return 'D1の通信元を照合中です'
        activation = self.activation.status(self.arm, now)
        if activation == 'pending':
            return '有効化の応答待ち'
        if activation in ('interrupted', 'failed'):
            return '有効状態の再確認が必要です'
        if not self.rendered or now - self.rendered >= .65:
            return self.wait_reason or 'RViz2の表示待ち'
        return ''

    def sync_reason(self, now, plan=None):
        if not self.target or self.arm.mode != 'live':
            return '表示のみ。実機操作モードで確認してください'
        if self.local:
            return 'Jetsonで移動中'
        if self.observe_only:
            return '観測専用です'
        if not verified_hold(self.hold):
            return '試算のみ。J6の保持角が未確認です'
        if self.target in KNOWN_TARGETS:
            report=self.j6_status(now)
            if report['status']!='review' or not report['telemetry']['stable']:
                return report['reason']
        if (self.jogger.follow or self.jogger.token or now-self.jogger.sent_at < 1.
                or self.activation.status(self.arm,now) in ('failed','pending','interrupted')):
            return '別操作の終了・状態確認待ち'
        return (self.link_error(now) or ('映像更新待ち' if now-self.rendered >= .32 else '')
                or sync_ready(self.arm, now, self.hold, plan, self.stages))

    def sync_trace(self, now, event):
        if self.trace and len(self.trace['samples']) < 512:
            self.trace['samples'].append(dict(t_s=round(now-self.trace_at,5),
                event=event, measured=self.arm.rx[:] if self.arm.rx else None,
                command=self.sync_q, flags=self.arm.flags, sample=self.arm.count))

    def write_sync(self, message):
        if self.observe_only:
            raise ValueError('観測専用です')
        if not self.ssh or self.ssh.poll() is not None:
            raise ValueError('Jetson未接続')
        self.ssh.stdin.write((json.dumps(message,separators=(',',':'))+'\n').encode())
        self.ssh.stdin.flush()

    def end_sync(self, reason, completed=False, notify=True):
        run = self.sync
        self.preview = self.sync = None
        if not run:
            return
        self.jogger.sent_at = elapsed_clock()
        self.sync_result = reason
        if completed:
            self.stages.complete(run.plan)
        else:
            self.stages = SyncStages()
        self.sync_trace(elapsed_clock(),reason)
        self.trace['result'] = reason
        if notify:
            try:
                self.write_sync(dict(sync='stop',key=run.token))
            except (ValueError,OSError):
                self.sync_result = '停止要求の通信失敗。現物確認が必要です'
                self.trace['result'] = self.sync_result

    def sync_watch(self, now):
        run = self.sync
        if not run:
            return
        reason = self.link_error(now) or telemetry_error(self.arm,now,.20)
        if not reason and now-self.rendered >= .32:
            reason = '映像が遅れています'
        if not reason and now-run.keep_at >= SYNC_LEASE:
            reason = '押下確認が途絶えました'
        if not reason and now-self.sync_status_at > .36 and not run.final:
            reason = 'Jetsonからの同期応答が途絶えました'
        if not reason and now-run.started > run.plan.duration+2.2:
            reason = '多軸の完了確認待ち時間超過'
        if reason:
            self.end_sync(reason)

    def sync_input(self, packet, now):
        run = self.sync
        if not run:
            return
        if packet.get('sync_status') == run.token:
            self.sync_status_at = now
            q = packet.get('command')
            if q:
                self.sync_q = q
            self.sync_result = packet.get('result','同期応答不明')
            if self.sync_result == '停止確認中':
                run.final = now
            self.sync_trace(now,self.sync_result)
            if packet.get('active') is not True:
                completed = (self.sync_result=='多軸完了' and run.final is not None
                             and not self.link_error(now) and not telemetry_error(self.arm,now,.20)
                             and all(abs(x-y)<=.25 for x,y in zip(self.arm.rx,run.plan.target)))
                if self.sync_result=='多軸完了' and not completed:
                    self.sync_result = 'PCでの終点未確認'
                self.end_sync(self.sync_result, completed, notify=False)
        elif packet.get('address') == 2 and packet.get('funcode') == 1:
            self.sync_trace(now,'実測')
        self.sync_watch(now)

    def sync_request(self, data, now):
        action = data.get('action')
        if action == 'sync_stop':
            if self.sync is None or data.get('token') in (None,self.sync.token):
                self.end_sync('送信停止')
            return {}
        self.sync_watch(now)
        if action == 'sync_log':
            if self.sync or not self.trace:
                raise ValueError('停止後に記録を取得できます')
            return self.trace
        if action == 'sync_keep':
            run = self.sync
            if not run or data.get('token') != run.token:
                raise ValueError(self.sync_result or '同期終了')
            try:
                run.keep(data.get('number'), now)
                # Lower bound on the Jetson clock at PC receipt. Time spent
                # in the SSH pipe must not buy a fresh lease on delivery.
                self.write_sync(dict(sync='keep',key=run.token,number=run.number,issued=now-self.offset,
                                     stamp=min(self.remote_samples.values())))
            except (ValueError,OSError) as exc:
                self.end_sync('押下確認に失敗しました')
                raise ValueError(self.sync_result) from exc
            return dict(active=True)
        if self.sync:
            raise ValueError('多軸動作中です')
        if action == 'sync_preview':
            self.preview = None
            s = self.arm.state(now)
            if s['mode']=='live' and not s['fresh']:
                raise ValueError('実測待ち。表示のみの試算は練習モデルで行えます')
            origin = s['angles'] if s['mode']=='live' else s['pose']
            plan = SyncPlan(origin, data.get('delta'),data.get('speed'))
            reason = self.sync_reason(now,plan)
            ticket = None
            if not reason:
                ticket = secrets.token_hex(16)
                self.preview = (ticket,now,plan,self.view_epoch)
            path = [[round(i*.1,1)]+plan.at(i*.1)
                    for i in range(1+math.ceil(plan.duration*10))]
            return dict(origin=plan.origin,target=plan.target,peak=plan.peak,path=path,
                        duration=plan.duration,ticket=ticket,reason=reason)
        if action != 'sync_start' or not self.preview:
            raise ValueError('試算をやり直してください')
        ticket,at,plan,view = self.preview
        self.preview = None
        if ticket != data.get('ticket') or now-at >= 20 or view != self.view_epoch:
            raise ValueError('試算が無効です')
        reason = self.sync_reason(now,plan)
        if reason:
            raise ValueError(reason)
        seq = 100+(self.jogger.seq-99)%32000
        self.jogger.seq = 100+(seq-100+SYNC_BLOCK)%32000
        token = secrets.token_hex(16)
        self.sync = SyncRun(plan,token,seq,now)
        self.sync_q = plan.origin[:6]
        self.sync_status_at = self.trace_at = now
        self.trace = dict(build='20261217-v4',clock='PC CLOCK_MONOTONIC_RAW elapsed seconds',
                          started_unix_s=time.time() if hasattr(time,'time') else None,
                          units='degrees',origin=plan.origin,target=plan.target,
                          speed_deg_s=plan.speed,samples=[])
        self.sync_result = '開始確認中'
        self.sync_trace(now,self.sync_result)
        try:
            self.write_sync(dict(sync='begin',seq=seq,key=token,origin=plan.origin,
                                 delta=plan.delta,speed=plan.speed,stamp=min(self.remote_samples.values())))
        except (ValueError,OSError):
            self.end_sync('開始要求に失敗しました')
            raise
        return dict(token=token)

    def jog(self, data):
        if data.get('action')=='local_preview' and data.get('kind')=='program':
            return self.program_preview(data)
        if data.get('action')=='local_preview' and data.get('kind') in ('group','align'):
            with self.lock:
                plan=self.local_request(data,elapsed_clock())
                session=self.j6.session
            with self.fold_lock:
                reason=self.load_meshes().check_group(plan['origin'][:6],plan['target'])
            if reason:
                raise ValueError(reason)
            with self.lock:
                if self.j6.session!=session or self.local_request(data,elapsed_clock())!=plan:
                    raise ValueError('姿勢が変化しました。再確認してください')
                self.checked_group=(session,plan,elapsed_clock()+15.)
            return plan
        with self.lock:
            if self.observe_only:
                raise ValueError('観測専用です')
            def send(message):
                # An ACK or a status update cannot make an old angle fresh.
                message['stamp'] = min(self.remote_samples[1], self.remote_samples[3])
                self.ssh.stdin.write((json.dumps(message) + '\n').encode())
                self.ssh.stdin.flush()
            now = elapsed_clock()
            action = data.get('action')
            if isinstance(action,str) and action.startswith('local_'):
                return self.local_request(data,now)
            if self.arm.timing_verified and action in ('begin','pulse','prepare','step'):
                if self.arm.rx and abs(self.arm.rx[4])>LIMITS[4]:
                    raise ValueError('J4の復帰経路を確認してください')
                raise ValueError('画面を Ctrl+F5 で更新してください')
            if self.local:
                if action=='cancel':
                    self.local_end('手動停止')
                    return {}
                raise ValueError('Jetsonで移動中です')
            if isinstance(action,str) and action.startswith('sync_'):
                return self.sync_request(data,now)
            self.preview = None
            if self.sync:
                if action == 'cancel':
                    self.end_sync('手動停止')
                    return {}
                raise ValueError('多軸同期中です')
            if action in ('power', 'enable'):
                issue = activation_issue(self.arm)
                if issue:
                    raise ValueError(issue)
                sample = data.get('sample')
                if (self.link_error(now) or self.jogger.follow or self.jogger.token
                        or data.get('confirmed') is not True or type(sample) is not int
                        or not 0 <= self.arm.count - sample <= 2):
                    raise ValueError('有効化の確認または最新データが必要です')
                seq = 100 + (self.jogger.seq - 99) % 32000
                self.activation.check(self.arm, now, action, seq, data.get('pose'))
                self.jogger.seq = seq
                self.jogger.sent_at = now
                send(dict(seq=seq, activation=action, pose=self.arm.rx[:]))
                return dict(seq=seq, stage=action)
            return self.jogger.command(data, self.arm, now, self.link_error(now), send)

    def state(self):
        self.last_client = elapsed_clock()
        return self.snapshot()

    def snapshot(self):
        with self.lock:
            now = elapsed_clock()
            result = self.arm.state(now)
            result['flags_age_ms'] = (None if self.arm.flags_at is None or not self.arm.flags
                                      else round((now-self.arm.flags_at)*1000, 2))
            result['jog'] = self.jogger.info(self.arm, now, self.link_error(now))
            result['local']=self.local_info(now)
            if result['local']['available']:
                result['jog'].update(follow_speed=result['local']['speed'],track_wait=1.7,max_lead=3.2)
            if self.local:
                result['jog'].update(blocked='追従中',following=True,waiting_feedback=self.local['waiting'])
            elif result['local']['issue']:
                result['jog']['blocked']=result['local']['issue']
            self.sync_watch(now)
            audit=self.j6_status(now)
            result['j6']={k:audit[k] for k in ('session','status','ready','reason','telemetry','auto_authorized')}
            live = self.arm.mode == 'live'
            pose = result['angles'] if live and audit['telemetry']['fresh'] else None
            edges = sync_edges(pose) if pose else []
            model = None
            if edges and audit['telemetry']['stable']:
                try:
                    model = StartLesson(pose[:6]).target
                except ValueError:
                    pass
            issue = same_angle_issue(self.arm, 6, self.hold) if self.hold is not None else ''
            result['sync'] = dict(enabled=self.hold is not None and live and not issue,
                                  edges=edges, lesson_target=model,
                                  active=bool(self.sync),max_speed=self.stages.ceiling(),
                                  reason='' if self.sync else issue or self.sync_reason(now),
                                  result=self.sync_result,has_log=bool(self.trace),
                                  target=self.sync.plan.target if self.sync else None,
                                  command=self.sync_q)
            if self.sync:
                result['jog']['blocked'] = '多軸同期中'
            result['activation'] = dict(status=self.activation.status(self.arm, now),
                                        blocked=activation_issue(self.arm),
                                        stage=self.activation.stage, seq=self.activation.seq,
                                        sent=self.activation.sent, received=self.activation.received,
                                        executed=self.activation.executed,
                                        verified=self.arm.fixed_zero and self.matched)
            result['ready'] = bool(self.rendered and now - self.rendered < 1.)
            result['view_epoch'] = self.view_epoch
            result['view_wait'] = self.wait_reason
            result['runtime'] = dict(build='20261217-v4', revision=12, clock='CLOCK_MONOTONIC_RAW',
                                     timing_verified=bool(self.arm.timing_verified and audit['identity_matched']),
                                     observe_only=self.observe_only, offline=not self.target,
                                     target=self.target, sync_hold=self.hold)
            return result

    def fold_preview(self, data):
        # This query cannot change the display mode, arm a move or start
        # communication. Don't hold the telemetry lock during geometry work.
        axis, target = data.get('index'), data.get('value')
        with self.lock:
            now = elapsed_clock()
            if (type(axis) is not int or not 0 <= axis < 6 or type(target) not in (float,int)
                    or not math.isfinite(target) or not self.arm.timing_verified
                    or self.local or self.sync or self.jogger.follow or self.jogger.token
                    or self.link_error(now) or telemetry_error(self.arm,now,.25)):
                raise ValueError('折りたたみの実測待ち')
            q = self.arm.rx[:]
            pose = q[:6]
            inward = inward_targets(q).get(axis)==target
            if not inward and abs(pose[4])>LIMITS[4]:
                raise ValueError('折りたたむ前に多軸の準備でJ4を戻してください')
            session = self.j6.session
            epoch=self.view_epoch
            self.checked_inward=None
            ticket=self.inward_check=object()
            limit = LIMITS[axis]
            if not inward and target != FOLD_TARGET[axis] and not (
                    abs(pose[axis]) > limit and abs(target) <= limit
                    and abs(target-pose[axis]) <= 2.15):
                raise ValueError('折りたたみの目標を再確認してください')
        with self.fold_lock:
            if inward:
                try:
                    info=build_inward(q,axis,self.load_meshes())
                except ValueError as exc:
                    return dict(session=session,origin=pose,axis=axis,target=target,
                                clear=False,reason=str(exc))
                reason=''
            else:
                reason = self.load_meshes().check(pose,axis,target)
        if inward:
            with self.lock:
                if (self.inward_check is not ticket or session!=self.j6.session or epoch!=self.view_epoch
                        or self.local or self.sync or not matches(self.arm.rx,q,.25)):
                    raise ValueError('復帰姿勢が変わりました')
                self.checked_inward=(session,epoch,axis,elapsed_clock()+15.,info)
        return dict(session=session,origin=pose,axis=axis,target=target,clear=not reason,reason=reason)

    def load_meshes(self):
        if self.meshes is None:
            try:
                from .d1_fold import FoldMeshes
                if hashlib.sha256(ARCHIVE.read_bytes()).hexdigest() != SHA:
                    raise ValueError('unexpected D1 archive')
                self.meshes = FoldMeshes(ARCHIVE)
            except (ImportError, OSError, ValueError) as exc:
                raise ValueError('PCの干渉確認を利用できません') from exc
        return self.meshes

    def command(self, data):
        action = data.get('action')
        if action=='wrist_lesson':
            # Entirely display-side. Do not cancel any other operator's
            # request or turn an analysed recovery into a live preview.
            with self.lock:
                now=elapsed_clock()
                self.validate_start(data,now)
                lesson=WristLesson(self.arm.rx[:],data)
                self.planning=self.checked_group=self.checked_program=self.preview=None
                self.arm.current=lesson.origin+[0.]
                self.arm.mode,self.arm.selected='lesson',4
                self.arm.rehearsal,self.arm.demo_origin=lesson,None
                self.arm.running,self.arm.sequence=True,False
                self.arm.started=now
                self.invalidate_view()
            return self.state()
        if action == 'fold_preview':
            return self.fold_preview(data)
        if action in ('left', 'right', 'up', 'down', 'in', 'out', 'drag'):
            with self.screen:
                cmd = ['xdotool', 'mousemove', '530', '360']
                if action in ('in', 'out'):
                    cmd += ['click', '--delay', '10', '4' if action == 'in' else '5']
                else:
                    button = 1
                    if action == 'drag':
                        dx, dy, button = (data.get(k) for k in ('dx', 'dy', 'button'))
                        if (not all(type(v) is int for v in (dx, dy, button))
                                or button not in (1, 2, 3) or max(abs(dx), abs(dy)) > 180):
                            raise ValueError('invalid_drag')
                    else:
                        dx, dy = {'left': (-50, 0), 'right': (50, 0),
                                  'up': (0, -32), 'down': (0, 32)}[action]
                    cmd += ['mousedown', str(button), 'sleep', '0.005', 'mousemove',
                            str(530+dx), str(360+dy), 'sleep', '0.005', 'mouseup', str(button)]
                subprocess.run(cmd, timeout=1, check=True)
        else:
            with self.lock:
                if self.local:
                    self.local_end('画面の切り替え')
                if action == 'start_lesson' and (
                        self.sync or self.jogger.follow or self.jogger.token or
                        self.activation.status(self.arm, elapsed_clock()) == 'pending' or
                        not self.j6_status(elapsed_clock())['telemetry']['stable']):
                    raise ValueError('静止した実測の照合が必要です')
                self.end_sync('画面の切替')
                self.jogger.cancel('画面の切替')
                if action == 'live' and not self.target:
                    raise ValueError('オフライン練習中です')
                mode = self.arm.mode
                if action == 'program_lesson':
                    if mode!='lesson' or self.arm.running:
                        raise ValueError('練習モデルを停止してください')
                    self.arm.rehearsal=ProgramLesson(self.arm.current,data)
                    self.arm.demo_origin=None
                    self.arm.sequence=False
                    self.arm.running=True
                    self.arm.started=elapsed_clock()
                elif action == 'rehearse':
                    if mode != 'lesson' or self.arm.running:
                        raise ValueError('練習モデルを停止して試算してください')
                    plan = SyncPlan(self.arm.current,data.get('delta'),data.get('speed'))
                    if plan.origin != data.get('origin'):
                        raise ValueError('姿勢が変わりました。再確認してください')
                    self.arm.rehearsal = plan
                    self.arm.sequence = False
                    self.arm.running = True
                    self.arm.started = elapsed_clock()
                else:
                    self.arm.command(data, elapsed_clock())
                if self.arm.mode != mode:
                    self.invalidate_view()
        return self.state()

    def frame_packet(self):
        with self.lock:
            age = elapsed_clock() - self.rendered
            if self.rendered and 0 <= age < 1:
                return self.image, math.ceil(age * 1000)
            return None, None

    def frame(self):
        return self.frame_packet()[0]

    def render(self, node, rviz):
        pub = node.create_publisher(JointState, 'joint_states', 5)
        focus = node.create_publisher(Marker, 'd1_focus', 5)
        last_tf = first_tf = 0.
        epoch = None
        minimum_stamp = 0

        def on_tf(batch):
            nonlocal last_tf, first_tf
            if {t.child_frame_id for t in batch.transforms} == LINKS:
                stamp = batch.transforms[0].header.stamp
                age = node.get_clock().now().nanoseconds - (stamp.sec * 10**9 + stamp.nanosec)
                if (stamp.sec * 10**9 + stamp.nanosec >= minimum_stamp
                        and 0 <= age < 800_000_000):
                    last_tf = elapsed_clock()
                    first_tf = first_tf or last_tf

        node.create_subscription(TFMessage, '/tf', on_tf, qos_profile_sensor_data)
        msg = JointState()
        msg.name = ['Joint%d' % n for n in range(1, 7)] + ['Joint7_1', 'Joint7_2']
        start = elapsed_clock()
        next_frame = start + 5
        while not self.done.is_set() and rviz.poll() is None:
            if elapsed_clock() - self.last_client > 1200:
                break
            state = self.snapshot()
            msg.header.stamp = node.get_clock().now().to_msg()
            if epoch != state['view_epoch']:
                epoch = state['view_epoch']
                last_tf = first_tf = 0.
                minimum_stamp = msg.header.stamp.sec * 10**9 + msg.header.stamp.nanosec
            msg.position = joint_positions(state['pose'])
            pub.publish(msg)
            rclpy.spin_once(node, timeout_sec=0.)
            marker = Marker()
            marker.header.frame_id = 'Link%d' % min(state['selected'] + 1, 6)
            marker.frame_locked = True
            marker.type = Marker.SPHERE
            marker.action = Marker.ADD if state['mode'] == 'lesson' and not state['demo_remaining'] else Marker.DELETE
            marker.pose.orientation.w = 1.
            marker.scale.x = marker.scale.y = marker.scale.z = .098
            marker.color.r, marker.color.g, marker.color.b, marker.color.a = 1., .52, .08, .57
            if state['selected'] == 6:
                marker.pose.position.z = .085
            focus.publish(marker)
            now = elapsed_clock()
            active = now - self.last_client < 5
            if now >= next_frame:
                # Capture the latest pose. Never queue overdue frames.
                next_frame = now + .065
                reason = 'ROS 2 から全関節の位置情報を待っています'
                # Only capture after TF for this mode arrived and RViz has
                # had time to draw it. Also reject a late capture at commit.
                if last_tf and now - last_tf < .8 and now - first_tf >= .15:
                    with self.screen:
                        try:
                            frame = ImageGrab.grab(xdisplay=os.environ['DISPLAY']).crop((17, 64, 1043, 689))
                        except OSError:
                            self.commit_view(epoch, now, None, 'RViz2 の画面を取得できません')
                            if self.done.wait(.1) or rviz.poll() is not None:
                                break
                            raise
                    reason = 'RViz2 が各部品の位置と色を反映するのを待っています'
                    if valid_view(frame, self.image is None):
                        buf = io.BytesIO()
                        frame.save(buf, 'JPEG', quality=88)
                        reason = ''
                self.commit_view(epoch, now, None if reason else buf.getvalue(), reason)
            if active:
                self.done.wait(min(.032, max(.004, next_frame-elapsed_clock())))
            else:
                self.done.wait(.35)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--target')
    ap.add_argument('--key')
    ap.add_argument('--observe-only', action='store_true')
    ap.add_argument('--verified-j6-angle',type=float)
    ap.add_argument('--port', type=int, default=8096)
    args = ap.parse_args()
    expected_domain = '88' if args.port == 8097 else '87'
    if (os.environ.get('ROS_DOMAIN_ID') != expected_domain or os.environ.get('ROS_AUTOMATIC_DISCOVERY_RANGE') != 'LOCALHOST'
            or not os.environ.get('DISPLAY', '').startswith(':') or
            'xvfb-run.' not in os.environ.get('XAUTHORITY', '')):
        ap.error('Use deploy/run-arm.sh with its private Xvfb and ROS domain')
    if args.target and not args.key:
        ap.error('SSH key required')
    display = Display(args.target,args.verified_j6_angle,observe_only=args.observe_only)
    with ThreadingHTTPServer(('127.0.0.1', args.port), handler_for(DEFAULT, arm=display)) as http, \
            tempfile.TemporaryDirectory(prefix='rviz-d1-') as folder:
        params = model(Path(folder))
        rclpy.init()
        node = rclpy.create_node('d1_display_only')
        rsp = subprocess.Popen(['ros2', 'run', 'robot_state_publisher', 'robot_state_publisher',
                                '--ros-args', '--params-file', str(params)],
                               start_new_session=True)
        rviz = subprocess.Popen(['rviz2', '-d', str(ROOT / 'deploy/d1.rviz')], start_new_session=True)
        try:
            if args.target:
                threading.Thread(target=display.feedback, args=(args.target, args.key), daemon=True).start()
            threading.Thread(target=http.serve_forever, daemon=True).start()
            print('http://127.0.0.1:%d/arm' % args.port, flush=True)
            signal.signal(signal.SIGTERM, lambda *_: display.done.set())
            signal.signal(signal.SIGINT, lambda *_: display.done.set())
            display.render(node, rviz)
        finally:
            display.done.set()
            http.shutdown()
            if display.ssh and display.ssh.poll() is None:
                display.ssh.terminate()
            for child in [rviz, rsp]:
                if child.poll() is None:
                    os.killpg(child.pid, signal.SIGTERM)
            node.destroy_node()
            rclpy.try_shutdown()


if __name__ == '__main__':
    main()
