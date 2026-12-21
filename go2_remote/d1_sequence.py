"""Preflight and supervised step transitions. No robot I/O in this module."""
import math
import threading

from .d1_local import LocalPlan, WRIST_ENTRY, local_ready, wrist_issue
from .d1_jog import LIMITS, idle_degrees
from .d1_program import build_program, check_step


def matches(q,ref,limit):
    return (isinstance(q,list) and isinstance(ref,list) and len(q)==len(ref)
            and all(type(a) in (int,float) and type(b) in (int,float)
                    and abs(a-b)<=limit+1e-6 for a,b in zip(q,ref)))


def path_spec(data):
    kind=data.get('kind')
    path={k:data[k] for k in ('kind','speed','joint','goal','delta','program') if k in data}
    if kind=='program':
        name=path.get('program')
        keys={'kind','speed','program'}
        if name=='custom':
            keys.add('delta')
        if (name not in ('sweep','reach','wrist','custom') or set(path)!=keys
                or type(path.get('speed')) is not int or path['speed'] not in (2,5,10)):
            raise ValueError('多軸プログラムの指定が不正です')
    return path


class ProgramLesson:
    def __init__(self,origin,request):
        if request.get('program') not in ('sweep','reach','wrist'):
            raise ValueError('デモを選択してください')
        spec=path_spec(dict(kind='program',program=request['program'],speed=request.get('speed')))
        steps=build_program(origin,spec)
        self.plans=[]
        self.duration=0.
        q=origin[:]
        for step in steps:
            plan=LocalPlan(q,step['path'])
            self.duration+=plan.duration
            self.plans.append(plan)
            q=plan.target+[origin[6]]

    def at(self,t):
        for plan in self.plans:
            if t<plan.duration:
                return plan.at(t)
            t-=plan.duration
        return self.plans[-1].target[:]


def wrist_example(q):
    return (isinstance(q,list) and len(q)==7 and bool(wrist_issue(q[4]))
            and all(abs(x)<= (180 if i==4 else LIMITS[i]+1.50001) for i,x in enumerate(q[:6])))


class WristLesson:
    """Display only. Two J4 arcs and pauses, then the ordinary model demo.

    No physical plan, transport, servo targets or clearance certificate for
    the out-of-range arc. The only output is the model state at time t.
    """
    def __init__(self,origin,request):
        if not wrist_example(origin) or type(request.get('speed')) is not int or request['speed'] not in (2,5,10):
            raise ValueError('手首の練習再生条件が変わりました')
        self.origin=[round(v,1) for v in origin[:6]]
        self.arcs=[]
        self.duration=0.
        q=self.origin[:]
        for y,speed in ((math.copysign(WRIST_ENTRY,q[4]),2.),(0.,request['speed'])):
            distance=abs(q[4]-y)
            travel=distance/speed
            ramp=min(travel,.4)
            self.arcs.append((q[:],y,travel,ramp))
            self.duration+=travel+ramp+1.
            q[4]=y
        self.demo=ProgramLesson(q+[origin[6]],request)
        self.duration+=self.demo.duration

    def at(self,t):
        for q,y,travel,ramp in self.arcs:
            duration=travel+ramp
            if t<duration+1.:
                out=q[:]
                u=max(0.,min(t,duration-t))
                f=min(1.,u/ramp)
                a=(ramp*f**4*(2.5-3*f+f*f)+max(0.,u-ramp))/travel
                out[4]=q[4]+(y-q[4])*(a if t<=duration/2 else 1.-a)
                return out
            t-=duration+1.
        return self.demo.at(t)


class Sequences:
    checked_program=None

    def program_preview(self,data):
        # Slow geometry checks never hold up feedback or the stop button.
        with self.lock:
            self.checked_program=self.checked_group=None
            spec=path_spec(data)
            pose=self.validate_start(data,self.local_now())
            session,epoch=self.j6.session,self.view_epoch
            ticket=self.planning=object()
        with self.fold_lock:
            steps=build_program(pose,spec,self.load_meshes())
        if not 1<=len(steps)<=32:
            raise ValueError('準備経路を作成できません')
        info=dict(kind='program',program=spec['program'],origin=pose,
                  target=steps[-1]['target'],speed=spec['speed'],steps=steps,
                  duration=round(sum(step['duration']+3. for step in steps),2))
        with self.lock:
            now=self.local_now()
            self.validate_start(data,now)
            if (ticket is not self.planning or self.j6.session!=session or self.view_epoch!=epoch):
                raise ValueError('接続または画面が変わりました')
            self.checked_program=(session,epoch,now+30.,spec,info)
            return info

    def consume_program(self,pose,spec,now):
        checked,self.checked_program=self.checked_program,None
        if (not checked or checked[:2]!=(self.j6.session,self.view_epoch)
                or now>=checked[2] or checked[3]!=spec or checked[4]['origin']!=pose):
            raise ValueError('多軸プログラムの全経路を再確認してください')
        return checked[4]

    def finish_segment(self,run,packet,now):
        # Only a trusted, normally settled terminal event from this exact
        # Jetson run can schedule another segment. Never parse human text.
        info=run['program']
        if not info or packet.get('settled') is not True:
            return False
        q=packet.get('measured')
        index=run['index']
        goal=info['steps'][index]['target']
        # A settled shortfall can only lead into the already planned
        # return, never to an extra push. Recompute that shorter return
        # from the actual angle and keep every stationary axis guarded.
        plan=run['plan']
        if plan.kind=='wrist' and (packet.get('wrist_held') is not True or
                not isinstance(q,list) or len(q)!=7 or type(q[4]) not in (int,float)
                or not abs(q[4])<=LIMITS[4] or not abs(q[4]-goal[4])<=.20001):
            self.local_end('J4の復帰後の保持を確認できないため停止',False,q)
            return True
        returning=(plan.kind=='group' and info['program']!='custom'
                   and index+2==len(info['steps']))
        if (not isinstance(q,list) or len(q)!=7 or not matches(q[6:],info['origin'][6:],.5)
                or any(type(y) not in (int,float) or not -360<=y<=360 for y in q)
                or any(idle_degrees(q[i],goal[i]) for i in range(6) if i not in plan.axes)
                or any(abs(q[i]-goal[i])>.650001 and not (
                    returning and i in plan.axes and (goal[i]-q[i])*plan.delta[i]>0
                    and abs(q[i]-goal[i])<=1.110001 and abs(q[i]-plan.target[i])<=1.110001)
                    for i in plan.axes)):
            self.local_end('区間の到達誤差が大きいため停止',False,q)
            return True
        if index+1==len(info['steps']):
            return False
        run.update(between=now,boundary=q[:],checking=False,prepared=None,
                   waiting=True,velocity=None,hold_ready=False,holding=[],wire_key=None)
        return True

    def check_transition(self,run):
        # Worker may only produce a candidate. It cannot start any motion.
        q=run['boundary'][:]
        info=run['program']
        step=info['steps'][run['index']+1]
        path=step['path']
        try:
            nominal=LocalPlan(info['steps'][run['index']]['target']+[info['origin'][6]],path)
            if (nominal.kind=='group' and info['program']!='custom'
                    and run['index']+2==len(info['steps'])):
                delta=nominal.delta[:]
                for i in nominal.axes:
                    d=round(nominal.target[i]-q[i],1)
                    if d*delta[i]<=0:
                        raise ValueError('戻り方向が変化しました')
                    if abs(d)<abs(delta[i]):
                        delta[i]=d
                path=dict(path,delta=delta)
            plan=LocalPlan(q,path)
            if (plan.axes!=nominal.axes or plan.hold_axes!=nominal.hold_axes
                    or any(plan.delta[i]*nominal.delta[i]<=0 for i in plan.axes)
                    or any(abs(plan.target[i]-step['target'][i])>.650001 if i in plan.axes else
                           idle_degrees(plan.target[i],step['target'][i]) for i in range(6))):
                raise ValueError('次の目標が確認時の位置と異なります')
            with self.fold_lock:
                check_step(q,path,self.load_meshes())
            result=(q,plan,path)
        except ValueError as exc:
            result=str(exc) or '次の区間を検証できません'
        except Exception:
            result='次の区間の干渉判定に失敗しました'
        with self.lock:
            if self.local is run:
                run['prepared']=result

    def advance_program(self,run,now):
        # Called only by a fresh operator keep. Segment time and feedback
        # control stay on the Jetson. The PC sends no servo samples.
        if not run['checking']:
            run['checking']=True
            threading.Thread(target=self.check_transition,args=(run,),daemon=True).start()
            return
        prepared=run['prepared']
        if isinstance(prepared,str):
            raise ValueError(prepared)
        if not prepared or now-run['between']<1.1:
            return
        q,plan,path=prepared
        error=self.link_error(now) or local_ready(self.arm,now)
        if error or not matches(self.arm.rx,q,.25):
            raise ValueError(error or '静止姿勢が変わったため次の動作を中止')
        run['index']+=1
        self.start_segment(run,plan,q,path,now)
