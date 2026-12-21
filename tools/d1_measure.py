"""Read-only D1 sampler for Windows. No commands, control endpoint or DDS writer."""
import argparse
import csv
import hashlib
import http.client
import json
import re
import runpy
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import paramiko

ROOT = Path(__file__).resolve().parents[1]
ID = runpy.run_path(str(ROOT/'deploy/d1-identity.py'))
JOINTS = ['j%d' % i for i in range(7)]


def csv_out(f, header):
    writer = csv.writer(f)
    writer.writerow(header)
    return writer.writerow


def journals(folder, password):
    if hashlib.sha256(ID['HOSTS'].read_bytes()).hexdigest() != ID['PIN']:
        raise ValueError('D1 host key file changed')
    with paramiko.SSHClient() as c:
        c.load_host_keys(str(ID['HOSTS']))
        c.connect(ID['IP'], username='ubuntu', password=password, timeout=5,
                  auth_timeout=5, banner_timeout=5, allow_agent=False, look_for_keys=False)
        boot, processes = ID['inspect'](c)
        for name, comm in [('commands','marm_communicat'), ('servo','marm_controller')]:
            cmd = 'journalctl -q -b --no-pager -o short-monotonic _COMM='+comm
            _, out, err = c.exec_command(cmd,timeout=15)
            with (folder/(name+'.csv')).open('x',newline='') as f:
                cols = ['seq','joint','target_deg','delay_ms'] if name=='commands' else [
                    'joint','measured_deg','target_deg']
                put=csv_out(f,['boot_s',*cols])
                for line in out:
                    m=re.match(r'^\[\s*([\d.]+)\].*?\]: (.*)$',line)
                    if not m:
                        continue
                    t, msg=m.groups()
                    if name=='commands' and msg.startswith('armCommand_data:'):
                        p=json.loads(msg.split(':',1)[1])
                        if p.get('address')==1 and p.get('funcode')==1:
                            d=p['data']
                            put([t,p['seq'],d['id'],d['angle'],d['delay_ms']])
                    elif name=='servo':
                        v=re.fullmatch(r'id:(\d), curangle:([-\d.]+), tarangle:([-\d.]+)',msg)
                        if v:
                            put([t,*v.groups()])
            if out.channel.recv_exit_status():
                raise RuntimeError(err.read().decode())
        if ID['inspect'](c)!=(boot,processes):
            raise RuntimeError('process changed during export')
        return hashlib.sha256(boot.encode()).hexdigest()[:12]


def poll(folder, stop):
    conn = http.client.HTTPConnection('127.0.0.1',8097,timeout=1)
    with (folder/'viewer.csv').open('x',newline='',encoding='utf-8') as f:
        put = csv_out(f,['pc_ns','http_ms','count','age_ms','mode','ready','verified',
                         'flags','following','seq','joint','target_deg','result','stop_reason',*JOINTS])
        while not stop.is_set():
            start = time.perf_counter_ns()
            try:
                conn.request('GET','/api/arm')
                s = json.loads(conn.getresponse().read())
                now = time.perf_counter_ns()
                j=s['jog']
                last=j['last'] or {}
                put([now,round((now-start)/1e6,3),s['count'],s['age'],s['mode'],s['ready'],
                     s['activation']['verified'],''.join(map(str,j.get('flags') or [])),j['following'],
                     last.get('seq'),last.get('joint'),last.get('target'),last.get('result'),
                     j.get('stop_reason'),*(s['angles'] or ['']*7)])
            except (OSError,ValueError,http.client.HTTPException,KeyError):
                conn.close()
                put([time.perf_counter_ns(),'','','','offline']+['']*17)
            stop.wait(max(.005,.04-(time.perf_counter_ns()-start)/1e9))
        conn.close()


def sample(folder, seconds, pair):
    args=['ssh.exe','-o','BatchMode=yes','-o','ConnectTimeout=4',
          '-o','StrictHostKeyChecking=yes','-o','HostKeyAlias='+ID['HOST_ALIAS'],
          '-i',str(Path.home()/'.ssh'/ID['KEY_NAME']),'unitree@'+ID['WIRED'],'bash -s']
    script='export D1_TIMED=1 D1_READ_SECONDS=%d\n'%seconds
    script+=(ROOT/'deploy/d1-feedback.sh').read_text(encoding='utf8')
    stop=threading.Event()
    worker=threading.Thread(target=poll,args=(folder,stop))
    worker.start()
    received = 0
    try:
        with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE) as proc, \
                (folder/'feedback.csv').open('x',newline='') as f:
            put=csv_out(f,['pc_ns','jetson_ns','source_ns','type',*JOINTS,'power','enable','error'])
            proc.stdin.write(script.encode())
            proc.stdin.close()
            for line in proc.stdout:
                now=time.perf_counter_ns()
                try:
                    src,ts,jet,raw=line.split(maxsplit=3)
                    packet=json.loads(raw)
                    code=packet.get('funcode')
                    if packet.get('address')!=2 or code not in (1,3):
                        continue
                    if src.decode()!=pair[int(code==1)]:
                        continue
                    d=packet['data']
                    values=([d['angle%d'%i] for i in range(7)]+['']*3 if code==1 else
                            ['']*7+[d[k+'_status'] for k in ['power','enable','error']])
                    put([now,int(jet),int(ts),code,*values])
                    if code==1:
                        received+=1
                        if received==1 or received%100==0:
                            f.flush()
                            print('angle samples', received,flush=True)
                except (ValueError,KeyError,TypeError):
                    continue
            if proc.wait() or not received:
                raise RuntimeError('No verified samples or reader failed')
    finally:
        stop.set()
        worker.join()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--seconds',type=int,default=120)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    if not 0<=args.seconds<=3600:
        parser.error('expected 0..3600')
    folder=args.out
    folder.mkdir(parents=True,exist_ok=False)
    print('output',folder,flush=True)
    password=ID['dpapi'](ID['SECRET'].read_bytes(),False).decode()
    meta=dict(utc=datetime.now(timezone.utc).isoformat(),seconds=args.seconds,pc_clock='perf_counter_ns',
              firmware=ID['EXPECTED'],boot_hash=journals(folder,password))
    (folder/'session.json').write_text(json.dumps(meta,indent=2))
    print('saved controller logs',flush=True)
    if args.seconds:
        sample(folder,args.seconds,ID['identify'](password))


if __name__=='__main__':
    main()
