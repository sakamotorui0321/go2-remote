"""Assemble a temporary Jetson bridge; stdin after startup is JSON, not shell."""
from pathlib import Path
import json
import secrets
from collections import deque
from datetime import datetime, timezone
import re
import os
import shutil
import subprocess
import time

from .d1_config import KNOWN_TARGETS

ROOT = Path(__file__).resolve().parents[1]


def elapsed_clock():
    # WSL's disciplined clock can slew by seconds while the Jetson keeps
    # normal time. Keep the whole viewer on one clock, including leases.
    return time.clock_gettime(time.CLOCK_MONOTONIC_RAW)


def windows_command(name):
    """Use WSL's own interop entry point if the binfmt entry is absent."""
    if name not in ('ssh.exe', 'uv.exe'):
        raise ValueError('Unexpected Windows tool')
    if (os.environ.get('WSL_INTEROP') and Path('/init').is_file()
            and not Path('/proc/sys/fs/binfmt_misc/WSLInterop').exists()):
        program = shutil.which(name)
        if not program:
            raise FileNotFoundError(name)
        return ['/init', program, name]
    return [name]


def identify_d1(audit=False, *, via_jetson=False):
    try:
        args=windows_command('uv.exe')+['run','--offline','--no-project','--python','3.12',
              '--with','paramiko','python','-B','deploy/d1-identity.py']
        if audit:
            args.append('--j6-audit')
        if via_jetson:
            if not audit:
                raise ValueError()
            args.append('--via-jetson')
        result=subprocess.run(args,cwd=ROOT,capture_output=True,timeout=40,check=True)
        doc=json.loads(result.stdout)
        ids=doc.get('pair') if audit and isinstance(doc,dict) else doc
        if (not isinstance(ids,list) or len(ids)!=2 or
                not all(isinstance(x,str) and re.fullmatch('[0-9a-f]{32}',x) for x in ids)
                or ids[0]==ids[1]):
            raise ValueError()
        if not audit:
            return ids
        if not isinstance(doc.get('source'),dict):
            raise ValueError()
        return ids,doc['source']
    except (OSError,subprocess.SubprocessError,ValueError):
        print('D1 identity verification unavailable. Control stays locked.',flush=True)
        return ([],{}) if audit else []


class J6Audit:
    """One session only. Passive observation cannot certify motor commands."""
    def __init__(self, target, source=None):
        self.session=secrets.token_hex(8)
        self.target=target
        self.source=source or {}
        self.window=deque(maxlen=96)
        self.started=None
        self.problem=''
        self.last_stamp=self.last_servo=self.last_pair_at=self.topic=None

    def invalidate(self,reason):
        self.window.clear()
        self.problem=reason
        self.last_stamp=self.last_servo=self.last_pair_at=self.topic=None

    def observe(self, sample_at, q, evidence):
        if self.started is None:
            self.started=sample_at
        if not isinstance(evidence,dict):
            self.invalidate('J6の照合データなし')
            return
        stamp=evidence.get('feedback_ns')
        if (type(stamp) is not int or not 0<stamp<2**63-1 or not isinstance(q,list) or len(q)!=7
                or any(type(x) not in (int,float) or not -360<=x<=360 for x in q)):
            self.invalidate('実測の形式または時刻が不正')
            return
        if self.last_stamp is not None and stamp<=self.last_stamp:
            self.invalidate('角度の時刻が重複または逆行')
            return
        if self.window and (sample_at-self.window[-1][0]>.35 or
                stamp-self.last_stamp>350000000 or sample_at < self.window[-1][0]):
            self.invalidate('角度更新の間隔が長すぎます')
        self.last_stamp=stamp
        raw=evidence.get('servo_deg')
        remote=evidence.get('servo_ns')
        diff=None
        if evidence.get('invalid'):
            self.invalidate('サーボの通信元またはデータが不正')
            return
        if raw is not None:
            topic=evidence.get('topic')
            if type(topic) is not int or topic not in (1,2) or self.topic not in (None,topic):
                self.invalidate('J6のサーボ角の配信元が不明または切り替わりました')
                return
            self.topic=topic
            if (type(raw) not in (int,float) or not -360<=raw<=360 or
                    type(remote) is not int or not 0<remote<2**63-1 or
                    self.last_servo is not None and remote<=self.last_servo):
                self.invalidate('サーボ角の形式または時刻が不正')
                return
            if abs(remote-stamp)>120000000:
                self.invalidate('J6の計測時刻の差が120 msを超えました')
                return
            diff=abs(raw-q[6])
            if diff>.110001:
                self.invalidate('J6の角度とサーボ角が不一致')
                return
            self.last_servo=remote
            self.last_pair_at=sample_at
            self.problem=''
        self.window.append((sample_at,tuple(q),stamp,diff,raw,remote))
        while self.window and sample_at-self.window[0][0]>3.5:
            self.window.popleft()

    def report(self,now,linked,flags_at,fault):
        stable=False
        complete=False
        rows=list(self.window)
        pairs=[x for x in rows if x[3] is not None]
        fresh=bool(linked and rows and 0<=now-rows[-1][0]<.25 and
                   flags_at is not None and 0<=now-flags_at<.25)
        wait=self.started is not None and now-self.started>=5.
        span=rows[-1][0]-rows[0][0] if rows else 0.
        source_span=(rows[-1][2]-rows[0][2])/1e9 if rows else 0.
        spread=[max(col)-min(col) for col in zip(*(x[1] for x in rows))]
        servo_span=(max(x[4] for x in pairs)-min(x[4] for x in pairs)) if pairs else None
        flags=self.source.get('warnings',[])
        observed=bool(fresh and len(rows)>=20 and min(span,source_span)>=2.)
        if not self.target:
            status,note='offline','オフライン練習。機体の検査は行いません'
        elif self.target not in KNOWN_TARGETS:
            status,note='blocked','照合対象外の接続先です'
        elif not linked:
            status,note='disconnected','D1の版・通信元の照合待ち'
        elif fault:
            status,note='blocked','モーター異常を検出'
            complete=True
        elif not fresh:
            status,note='collecting',self.problem or '新しい角度・状態を待っています'
        elif not observed:
            status,note='collecting',self.problem or '静止した実測を収集中'
        elif (max(spread)>.250001 or spread[6]>.110001 or
              (servo_span is not None and servo_span>.110001)):
            status,note='collecting','アームまたは爪が静止するまでお待ちください'
        elif (len(pairs)<12 or now-pairs[-1][0]>=.3 or
                (pairs[-1][5]-pairs[0][5])<1500000000):
            status,note='collecting','同じ通信元のサーボ角が不足しています'
        else:
            stable=complete=True
            if not self.source.get('complete'):
                status,note='blocked','実測は安定。D1側のソース不足で判定保留'
            elif flags:
                status,note='review','実測は安定。符号・変換・制限の候補箇所を要確認'
            else:
                status,note='review','実測は安定。全軸指令での保持仕様は要確認'
        if status=='collecting' and wait:
            status,complete='blocked',True
        return dict(runtime=dict(build='20261217-v4',offline=not self.target,target=self.target),
                    session=self.session,status=status,ready=complete,reason=note,
                    auto_authorized=False,hold_proven=False,
                    checked_at_utc=datetime.now(timezone.utc).isoformat(timespec='milliseconds'),
                    source=self.source,identity_matched=bool(linked),
                    telemetry=dict(servo_topic={1:'current_servo_angle',2:'rt/current_servo_angle'}.get(self.topic),
                        stable=stable,samples=len(rows),pairs=len(pairs),
                        last_deg=round(rows[-1][1][6],4) if fresh else None,
                        last_servo_deg=round(pairs[-1][4],4) if fresh and pairs and now-pairs[-1][0]<.30 else None,
                        span_s=round(span,4),source_span_s=round(source_span,4),
                        servo_spread_deg=round(servo_span,5) if pairs else None,
                        spread_deg=round(spread[6],5) if rows else None,
                        max_pair_difference_deg=round(max(x[3] for x in pairs),5) if pairs else None,
                        max_pair_skew_ms=round(max(abs(x[5]-x[2]) for x in pairs)/1e6,3) if pairs else None,
                        fresh=fresh,issue=self.problem if not stable else ''),
                    limits=dict(min_samples=20,min_span_s=2,min_pairs=12,max_skew_ms=120,
                                max_difference_deg=.11,max_spread_deg=.11),
                    scope='read_only; feedback agreement does not prove mode 0 command semantics')


def bridge_script(pair=None, hold=None, *, observe_only=False, timing_verified=False):
    if observe_only and hold is not None:
        raise ValueError('Observation cannot specify a hold angle')
    files = ('go2_remote/arm.py', 'go2_remote/d1_jog.py','go2_remote/d1_local.py',
             'deploy/d1-channel.c', 'deploy/d1-channel.py')
    if not isinstance(pair, list) or len(pair) != 2 or not all(
            isinstance(x, str) and re.fullmatch('[a-f0-9]{32}', x) for x in pair):
        pair = []
    if timing_verified and (timing_verified is not True or len(set(pair)) != 2):
        raise ValueError('Missing verified timing identity')
    body = ["export D1_TESTED_PAIR='" + json.dumps(pair) + "'",
            'export D1_TIMING_VERIFIED=' + ('1' if timing_verified else '0'),
            'export D1_OBSERVE_ONLY=' + ('1' if observe_only else '0')]
    if hold is not None:
        if type(hold) not in (int,float) or not -20 <= hold <= 50 or round(hold,1) != hold:
            raise ValueError('invalid J6 calibration')
        body.append("export D1_SYNC_HOLD='" + json.dumps(hold) + "'")
    else:
        body.append('unset D1_SYNC_HOLD')
    for name in files:
        source = (ROOT / name).read_text(encoding='utf-8')
        body.append("cat > %s <<'D1_END'\n%s\nD1_END" % (Path(name).name, source))
    return ("""set -e
start_d1() {
source ~/go2_env.sh
dir=$(mktemp -d /tmp/go2-d1-channel.XXXXXXXX)
cd "$dir"
trap 'rm -f Arm.idl Arm.c Arm.h d1-channel.c d1-channel.py arm.py d1_jog.py d1_local.py d1.so; rmdir "$dir"' EXIT
printf '%s\\n' 'module unitree_arm { module msg { module dds_ { @final struct ArmString_ { string data_; }; @final struct PubServoInfo_ { float servo0_data_; float servo1_data_; float servo2_data_; float servo3_data_; float servo4_data_; float servo5_data_; float servo6_data_; }; }; }; };' > Arm.idl
idlc Arm.idl
""" + '\n'.join(body) + """
prefix=$HOME/cyclonedds_ws/install/cyclonedds
gcc -shared -fPIC -Wall -Werror -I"$prefix/include" -L"$prefix/lib" d1-channel.c Arm.c -lddsc -o d1.so
timeout 3600 python3 -B d1-channel.py
}
start_d1; exit
""").encode()
