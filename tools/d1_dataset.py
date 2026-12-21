"""Prepare offline inputs from a local D1 session. Standard library only."""
import csv
import json
import math
import statistics as stats
import sys
from pathlib import Path


def rows(path):
    with path.open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))


def save(path, records):
    with path.open('w',encoding='utf-8',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


def delta(values):
    return [b-a for a,b in zip(values,values[1:])]


def profile(values):
    x=sorted(values)
    return dict(n=len(x),min=round(x[0],4),median=round(stats.median(x),4),
                p95=round(x[math.ceil(.95*len(x))-1],4),max=round(x[-1],4))


def sample_stats(folder):
    values=rows(folder/'feedback.csv')
    viewer=rows(folder/'viewer.csv')
    result={}
    for code,name in [('1','angles'),('3','status')]:
        data=[r for r in values if r['type']==code]
        result[name]={'count':len(data)}
        for clock in ('source_ns','jetson_ns','pc_ns'):
            d=delta([int(r[clock]) for r in data])
            assert min(d)>=0
            result[name][clock[:-3]+'_interval_ms']=profile([v/1e6 for v in d])
        if code=='1':
            result['angles']['hz']=round((len(data)-1)*1e9/(int(data[-1]['source_ns'])-int(data[0]['source_ns'])),4)
        else:
            result['status']['flags']=sorted(set(r['power']+r['enable']+r['error'] for r in data))
    result['viewer_age_ms']=profile([int(r['age_ms']) for r in viewer if r['age_ms']])
    result['viewer_verified']=all(r['verified']=='True' for r in viewer)
    if json.loads((folder/'session.json').read_text()).get('pc_clock')=='perf_counter_ns':
        result['local_http_ms']=profile([float(r['http_ms']) for r in viewer if r['http_ms']])
    return result


def pair_logs(root):
    journal=[json.loads(l) for l in (root/'journal.jsonl').read_text().splitlines()]
    pairs=[]
    for boot in ('current','other'):
        commands=[p for p in journal if p['boot']==boot and 'seq' in p]
        actual=[p for p in journal if p['boot']==boot and 'measured' in p]
        assert len(commands)==len(actual)
        last=None
        run=0
        for c,a in zip(commands,actual):
            assert c['joint']==a['joint'] and a['target']==c['target']
            gap=(a['mono_us']-c['mono_us'])/1000
            assert 0<=gap<100
            dt=(c['mono_us']-last['mono_us'])/1000 if last else None
            if last is None or dt>=450 or last['joint']!=c['joint']:
                run+=1
                dt=None
            pairs.append(dict(boot=boot,segment=run,seq=c['seq'],joint=c['joint'],
                              command_us=c['clock_us'],servo_us=a['clock_us'],
                              interval_ms=dt,log_gap_ms=gap,delay_ms=c['delay_ms'],
                              target_deg=c['target'],measured_at_command_deg=a['measured'],
                              command_minus_measured_deg=round(c['target']-a['measured'],3)))
            last=c
    save(root/'paired.csv',pairs)
    return [x for x in pairs if x['boot']=='current']


def trial(root, pairs, first):
    cmds=[p for p in pairs if first<=p['seq']<first+5 and p['joint']==5]
    assert [c['seq'] for c in cmds]==list(range(first,first+5))
    t0=cmds[0]['command_us']*1000
    angles=[r for r in rows(root/'feedback.csv') if r['type']=='1']
    def rel(r):
        return round((int(r['source_ns'])-t0)/1e6,4)
    before=[a for a in angles if rel(a)<-2000]
    after=[a for a in angles if rel(a)>5000]
    t=[a for a in angles if -2000<=rel(a)<=5000]
    tab=[]
    for a in t:
        active=[c for c in cmds if c['command_us']*1000<=int(a['source_ns'])]
        c=active[-1] if active else {}
        tab.append(dict(t_ms=rel(a),seq=c.get('seq'),command_deg=c.get('target_deg'),
                        delay_ms=c.get('delay_ms'),**{'j%d'%k:round(float(a['j%d'%k]),3) for k in range(7)}))
    save(root/'j5_feedback.csv',tab)
    save(root/'j5_commands.csv',[dict(t_ms=(c['command_us']-cmds[0]['command_us'])/1000,
                                          seq=c['seq'],target_deg=c['target_deg'],delay_ms=c['delay_ms'],
                                          measured_at_command_deg=c['measured_at_command_deg']) for c in cmds])
    noise=[]
    for period,window in [('pre',before),('post',after)]:
        for i in range(7):
            x=[round(float(r['j%d'%i]),3) for r in window]
            noise.append(dict(period=period,joint=i,mean_deg=round(stats.mean(x),5),
                              sd_deg=round(stats.pstdev(x),5),span_deg=round(max(x)-min(x),3),**profile(x)))
    save(root/'stationary.csv',noise)
    initial=noise[5]['median']
    final=noise[12]['median']
    goal=cmds[-1]['target_deg']
    def first(threshold):
        return next((r['t_ms'] for r in tab if r['t_ms']>=0 and r['j5']-initial>=threshold-1e-5),None)
    events=json.loads((root/'trial_result.json').read_text(encoding='utf8'))['events']
    pulses=[r['qpc_ns'] for r in events if r['action']=='pulse']
    other=[[r['j%d'%k] for r in tab] for k in range(7) if k!=5]
    return dict(start_deg=initial,goal_deg=goal,final_median_deg=final,final_error_deg=round(goal-final,3),
                first_0_1_deg_ms=first(.1),first_0_2_deg_ms=first(.2),first_90pct_goal_ms=first(.9*(goal-initial)),
                first_final_value_ms=first(final-initial),last_command_ms=(cmds[-1]['command_us']*1000-t0)/1e6,
                browser_pulse_interval_ms=profile([d/1e6 for d in delta(pulses)]),
                max_other_joint_span_deg=round(max(max(x)-min(x) for x in other),3))


def practice(root):
    logs=rows(root/'practice.csv')
    output=[]
    for i in range(6):
        r=[a for a in logs if a['axis']==str(i)]
        elapsed=(int(r[-1]['pc_perf_ns'])-int(r[0]['pc_perf_ns']))/1e9
        changes=sum(a['frame_hash']!=b['frame_hash'] for a,b in zip(r,r[1:]))
        output.append(dict(joint=i,frames=len(r),duration_s=round(elapsed,3),
                           observed_deg_s=round((float(r[-1]['pose_deg'])-float(r[0]['pose_deg']))/elapsed,3),
                           received_fps=round((len(r)-1)/elapsed,3),changed_fps=round(changes/elapsed,3),
                           repeats=len(r)-1-changes))
    save(root/'practice_summary.csv',output)
    return output


def main(root, first):
    assert len({json.loads((folder/'session.json').read_text())['boot_hash']
                for folder in [root,root/'after',root/'idle-qpc']})==1
    # Keep the original ordering including bunching of status and angle samples.
    for folder in [root,root/'idle-qpc']:
        data=rows(folder/'feedback.csv')
        times=[]
        for row in data:
            times.append(dict(kind='angle' if row['type']=='1' else 'flags',
                              **{key[:-3]+'_ms':round((int(row[key])-int(data[0][key]))/1e6,4)
                                 for key in ['source_ns','jetson_ns','pc_ns']}))
        save(folder/'timing.csv',times)
    pairs=pair_logs(root)
    base=[r for r in pairs if r['joint']==0]
    report=dict(main=sample_stats(root),idle=sample_stats(root/'idle-qpc'),j5=trial(root,pairs,first),
                j0=dict(count=len(base),segments=base[-1]['segment']-base[0]['segment']+1,
                        interval_ms=profile([p['interval_ms'] for p in base if p['interval_ms'] is not None]),
                        abs_setpoint_lead_deg=profile([abs(p['command_minus_measured_deg']) for p in base])),
                practice=practice(root))
    (root/'summary.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))


if __name__=='__main__':
    if len(sys.argv) != 3:
        sys.exit('Usage: python tools/d1_dataset.py DIRECTORY FIRST_J5_SEQUENCE')
    main(Path(sys.argv[1]), int(sys.argv[2]))
