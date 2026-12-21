"""PC side of finite Jetson motion. No PC-side position loop."""
import json
from pathlib import Path
import secrets
import threading
import time

from .d1_local import LEASE, LocalPlan, correction, inward_targets, local_ready, telemetry_error
from .d1_sequence import Sequences, matches, path_spec, wrist_example


def save_trace(trace):
    folder=Path(__file__).resolve().parents[1]/'artifacts/d1-runs'
    try:
        folder.mkdir(parents=True,exist_ok=True)
        with (folder/(str(time.time_ns())+'.json')).open('x',encoding='utf8') as f:
            json.dump(trace,f,ensure_ascii=False,allow_nan=False)
    except (ValueError,OSError) as exc:
        print('D1 log:',exc,flush=True)


class LocalOwner(Sequences):
    """All methods are called under Display.lock."""
    local=None
    local_result=''
    local_trace=None
    checked_group=None
    checked_inward=None

    def local_end(self, note, notify=True, final=None):
        run,self.local=self.local,None
        if not run:
            return
        if notify and run['wire_key']:
            try:
                self.write_sync(dict(local='stop',key=run['wire_key']))
            except (ValueError,OSError):
                note+='・Jetsonの停止応答なし'
        self.local_result=note
        self.jogger.sent_at=self.local_now()
        self.jogger.stop_reason=note
        self.local_trace['result']=note
        self.local_trace['final']=self.arm.rx if final is None else final
        threading.Thread(target=save_trace,args=(self.local_trace,),daemon=True).start()

    def local_watch(self,now):
        run=self.local
        if not run:
            return
        if (not self.matched or not self.arm.fixed_zero or not self.arm.timing_verified
                or run['session']!=self.j6.session or self.arm.mode!='live'
                or self.arm.motor_fault or self.activation.status(self.arm,now) in ('failed','interrupted','pending')):
            self.local_end('通信元またはモーター状態が変化しました')
        elif now-run['keep']>=LEASE:
            self.local_end('操作信号の期限切れ')
        elif run['between'] is not None:
            if (now-run['between']>8 or now>run['until'] or telemetry_error(self.arm,now)
                    or not matches(self.arm.rx,run['boundary'],.25)):
                self.local_end('区間の切り替え中に姿勢または通信状態が変化しました')
        elif now-run['update']>=.55:
            self.local_end('Jetsonの応答待ち時間を超えました')
        elif now>run['until']:
            self.local_end('予定時間を超えました')

    def local_input(self,packet,stamp,now):
        run=self.local
        if not run:
            return
        event=dict(jetson_s=stamp,pc_s=now,measured=self.arm.rx,flags=self.arm.flags)
        terminal=False
        if run['wire_key'] and packet.get('local_status')==run['wire_key']:
            run['update']=now
            terminal=packet.get('active') is not True
            for k in ('result','command','count','phase','step','waiting','feedback_at','flags_at','velocity','wrist_held'):
                event[k]=packet.get(k)
            event.update(segment=run['index']+1,holding=packet.get('holding',[]),
                         hold_ready=packet.get('hold_ready',False),settled=packet.get('settled',False))
            # When the triggering frame causes a stop, the Jetson emits this
            # event before forwarding that frame to the PC.
            if packet.get('measured') is not None:
                event['measured']=packet['measured']
            run.update(holding=event['holding'],hold_ready=event['hold_ready'])
            run['waiting']=bool(packet.get('waiting'))
            run['velocity']=packet.get('velocity')
            run['command']=packet.get('command')
        elif packet.get('address')==3:
            data=packet.get('data',{})
            event.update(seq=packet.get('seq'),received=data.get('recv_status'),executed=data.get('exec_status'))
        elif packet.get('address')==2:
            event['feedback']=packet.get('funcode')
        else:
            return
        if len(self.local_trace['samples'])<45000:
            self.local_trace['samples'].append(event)
        if terminal:
            if not self.finish_segment(run,packet,now):
                self.local_end(packet.get('result') or 'Jetsonが経路を終了しました',False,event['measured'])
        else:
            self.local_watch(now)

    def local_info(self,now):
        self.local_watch(now)
        run=self.local
        align={}
        inward={}
        issue=''
        if self.arm.rx and self.arm.stamp is not None and 0<=now-self.arm.stamp<.25:
            try:
                align=correction(self.arm.rx)
                inward=inward_targets(self.arm.rx)
            except ValueError as exc:
                issue=str(exc)
        program=None
        if run and run['program']:
            steps=run['program']['steps']
            label=steps[run['index']]['label'] if run['between'] is None else '次の区間を確認中'
            program=dict(label=label,index=run['index']+1,total=len(steps),axes=run['plan'].axes)
        rehearsal=bool(issue and not run and not self.sync and self.arm.mode=='live'
                       and not self.jogger.follow and not self.jogger.token
                       and not local_ready(self.arm,now) and wrist_example(self.arm.rx))
        return dict(active=bool(run),result=self.local_result,align=align,issue=issue,program=program,
                    wrist_rehearsal=rehearsal,inward=inward,
                    holding=run['holding'] if run else [],hold_ready=bool(run and run['hold_ready']),
                    available=bool(self.target and not self.observe_only and self.arm.timing_verified),
                    speed=run['plan'].speed if run else 10,
                    velocity=run.get('velocity') if run else None,
                    command=run['command'] if run else None,
                    waiting=bool(run and run['waiting']),has_log=bool(self.local_trace and not run))

    def local_request(self,data,now):
        op=data['action']
        self.local_watch(now)
        run=self.local
        if op=='local_stop':
            self.checked_inward=None
            self.planning=self.checked_program=self.checked_group=None
            if run and data.get('token') in (None,run['key']):
                self.local_end('手動停止')
            return {}
        if op=='local_log':
            if run or not self.local_trace:
                raise ValueError('停止後に記録を取得できます')
            return self.local_trace
        if op=='local_keep':
            if not run or data.get('token')!=run['key']:
                raise ValueError(self.local_result or '経路終了')
            number=data.get('number')
            try:
                if type(number) is not int or number!=run['number']+1 or not self.remote_samples:
                    raise ValueError('操作信号の順序不正')
                # Echo a time actually received from this Jetson. A minimum
                # clock offset can drift into the future over a long session.
                # If no newer packet arrived, do not extend the on-board lease.
                issued=self.last_remote if self.last_remote is not None else max(self.remote_samples.values())
                if run['between'] is not None:
                    self.advance_program(run,now)
                elif run['echo'] is None or issued>run['echo']:
                    self.write_sync(dict(local='keep',key=run['wire_key'],number=run['wire']+1,issued=issued))
                    run.update(echo=issued,wire=run['wire']+1)
            except (ValueError,OSError) as exc:
                self.local_end(str(exc) if isinstance(exc,ValueError) else '操作信号の転送失敗')
                raise
            run.update(keep=now,number=number)
            return dict(active=True)
        if op not in ('local_preview','local_start') or run or self.sync:
            raise ValueError('別の操作中です')
        pose=self.validate_start(data,now)
        path=path_spec(data)
        if path.get('kind')=='wrist':
            raise ValueError('J4の復帰は多軸の準備経路専用です')
        program=None
        if path.get('kind')=='inward':
            ticket,self.checked_inward=self.checked_inward,None
            axis=path.get('joint')
            if (op!='local_start' or not ticket or type(axis) is not int
                    or type(path.get('speed')) is not int
                    or path!=dict(kind='inward',joint=axis,speed=2)
                    or ticket[:3]!=(self.j6.session,self.view_epoch,axis)
                    or now>=ticket[3] or not matches(pose,ticket[4]['origin'],.25)
                    or inward_targets(pose).get(axis)!=ticket[4]['target'][axis]):
                raise ValueError('内側に戻す経路を再確認してください')
            program=dict(ticket[4],origin=pose,target=[round(x,1) for x in pose[:6]])
            program['target'][axis]=ticket[4]['target'][axis]
            path=program['steps'][0]['path']
        if path.get('kind')=='program':
            if op!='local_start':
                raise ValueError('プログラムの経路確認が必要です')
            program=self.consume_program(pose,path,now)
            path=program['steps'][0]['path']
        plan=LocalPlan(pose,path)
        if op=='local_preview':
            return plan.preview()
        checked,self.checked_group=self.checked_group,None
        if not program and plan.kind!='axis' and (not checked or checked[0]!=self.j6.session or
                                  checked[1]!=plan.preview() or now>=checked[2]):
            raise ValueError('多軸の目標角と経路を確認してください')
        sample=data.get('sample')
        if (data.get('confirmed') is not True or type(sample) is not int or
                not 0<=self.arm.count-sample<=2 or data.get('target')!=(program or plan.preview())['target']):
            raise ValueError('開始角と目標角を再確認してください')
        self.planning=self.checked_program=self.preview=None
        self.checked_inward=None
        key=secrets.token_hex(16)
        info=program or plan.preview()
        self.local_trace=dict(plan=info,started_unix_s=time.time(),samples=[],segments=[])
        self.local=dict(key=key,keep=now,number=0,program=program,index=0,session=self.j6.session,
                        until=now+info['duration']*2+6.)
        self.local_result=self.jogger.stop_reason=''
        self.start_segment(self.local,plan,pose,path,now)
        return dict(token=key,duration=info['duration'])

    def validate_start(self,data,now):
        j=self.jogger
        reason=(self.link_error(now) or local_ready(self.arm,now) or j.info(self.arm,now,'')['blocked'])
        if (reason or self.local or self.sync or j.follow or j.token or not self.remote_samples
                or self.observe_only):
            raise ValueError(reason or '実測または先行操作の終了待ち')
        pose=data.get('pose')
        if not matches(self.arm.rx,pose,.25):
            raise ValueError('開始姿勢が変わりました')
        return pose

    def start_segment(self,run,plan,pose,path,now):
        j=self.jogger
        key=run['key'] if run['index']==0 else secrets.token_hex(16)
        seq=100+(j.seq-99)%32000
        j.seq=100+(seq-100+plan.reserve-1)%32000
        run.update(plan=plan,wire_key=key,update=now,between=None,echo=None,wire=0,
                   command=plan.origin[:6],waiting=False,holding=[],hold_ready=False,velocity=None)
        self.local_trace['segments'].append(dict(plan=plan.preview(),hold_axes=plan.hold_axes))
        try:
            self.write_sync(dict(local='start',key=key,seq=seq,origin=pose,path=path,
                                 stamp=min(self.remote_samples.values())))
        except (ValueError,OSError):
            self.local_end('開始要求の送信失敗')
            raise
