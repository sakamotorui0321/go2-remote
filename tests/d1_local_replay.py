"""Replay Jetson feedback timestamps offline. The servo is synthetic."""
import argparse
import csv
import statistics
from collections import Counter
from pathlib import Path
from tests.test_d1_local import simulate
from go2_remote.d1_local import servo_seconds


def read(path):
    with path.open(encoding='utf-8-sig',newline='') as src:
        return list(csv.DictReader(src))


def replay(root):
    commands=read(root/'later/commands.csv')
    measured=read(root/'later/servo.csv')
    assert len(commands)==len(measured)
    for a,b in zip(commands,measured):
        assert a['joint']==b['joint'] and float(a['target_deg'])==float(b['target_deg'])
        assert abs(float(a['boot_s'])-float(b['boot_s']))<.1
    print('Previous command/feedback pairs',len(commands),Counter(a['joint'] for a in commands))
    for a,b in zip(commands[:4],measured[:4]):
        gap=abs(float(a['target_deg'])-float(b['measured_deg']))
        print('J'+a['joint'],a['target_deg'],b['measured_deg'],a['delay_ms'],int(1000*servo_seconds(gap,int(a['delay_ms']))))
    stamps=[int(r['jetson_ns']) for r in read(root/'feedback.csv') if r['type']=='1']
    gaps=[(b-a)*1e-9 for a,b in zip(stamps,stamps[1:])]
    assert min(gaps)>0
    print('Real sample count, median, P99 and max gaps in ms',len(stamps),
          *[round(x*1000,2) for x in (statistics.median(gaps),sorted(gaps)[int(.99*len(gaps))],max(gaps))])
    scenarios=[]
    for count in range(1,7):
        for sign in (-1,1):
            for joint in (range(6) if count==1 else [0]):
                req=(dict(kind='axis',joint=joint,goal=sign*80,speed=10) if count==1 else
                     dict(kind='group',delta=[sign*15*(-1)**i for i in range(count)]+[0]*(6-count),speed=10))
                for lag_ms in (0,10,20,40):
                    for offset in (0,len(gaps)//2,(gaps.index(max(gaps))-6)%len(gaps)):
                        result=dict(axes=count,first_joint=joint,direction=sign,lag_ms=lag_ms,offset=offset)
                        scenarios.append(result)
                        try:
                            rows,y,run=simulate([0.]*7,req,lag=.001*lag_ms,gaps=gaps[offset:]+gaps[:offset])
                            assert all(b[0]-a[0]+1e-7>=run.plan.write_spacing for a,b in zip(rows,rows[1:]))
                            rates=[]
                            for i in run.plan.axes:
                                mid=[r for r in rows if r[1]==i and 2<=abs(r[2])<=(78 if count==1 else 13)]
                                dt=mid[-1][0]-mid[0][0]
                                rates.append(abs((mid[-1][3]-mid[0][3])/dt))
                            err=max(abs(y[i]-run.plan.target[i]) for i in run.plan.axes)
                            result.update(status='completed',writes=len(rows),max_error=round(err,2),
                                min_speed=round(min(rates),3),max_speed=round(max(rates),3),
                                max_lead=round(max(abs(a[2]-a[5]) for a in rows),2))
                        except ValueError as exc:
                            result.update(status=str(exc))
    with (root/'offline-replay.csv').open('w',newline='',encoding='utf-8-sig') as dst:
        w=csv.DictWriter(dst,fieldnames=list(dict.fromkeys(k for s in scenarios for k in s)))
        w.writeheader()
        w.writerows(scenarios)
    print('Simulated',len(scenarios),Counter(x['status'] for x in scenarios))
    print('Axes, lag ms, median simulated slowest-axis speed (excluding forced gap), max lead')
    for count in range(1,7):
        for lag in (0,10,20,40):
            data=[x for x in scenarios if x['axes']==count and x['lag_ms']==lag and
                  x['status']=='completed' and x['offset'] in (0,len(gaps)//2)]
            if data:
                print(count,lag,round(statistics.median(x['min_speed'] for x in data),2),max(x['max_lead'] for x in data))


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('directory', type=Path)
    replay(p.parse_args().directory)
