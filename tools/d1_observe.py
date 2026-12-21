"""Measure the local read-only viewer from Windows. No hardware requests."""
import argparse
from collections import Counter
import json
from pathlib import Path
import statistics
import subprocess
import time
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler


class LocalOnly(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('Redirect rejected')


def observe(port, seconds, output):
    client = build_opener(ProxyHandler({}), LocalOnly())

    def read():
        with client.open(f'http://127.0.0.1:{port}/api/arm', timeout=3) as response:
            a = json.load(response)
        runtime = a['runtime']
        if (runtime.get('observe_only') is not True or runtime['sync_hold'] is not None
                or runtime['offline'] or runtime['target'] != '192.168.123.18'
                or runtime['clock'] != 'CLOCK_MONOTONIC_RAW'
                or a['j6']['auto_authorized'] is not False or a['activation']['sent']
                or a['sync']['active'] or a['jog']['unlocked'] or a['jog']['following']):
            raise ValueError('Not an idle observation session')
        return a

    deadline = time.perf_counter() + 120
    while True:
        a = read()
        if a['j6']['status'] == 'review' and a['j6']['telemetry']['stable']:
            break
        if time.perf_counter() > deadline:
            raise TimeoutError('No stable J6 observation')
        time.sleep(.35)
    session = a['j6']['session']
    script = """import sys,time
for _ in range(int(sys.argv[1])*10+20):
    print(time.monotonic(), time.clock_gettime(time.CLOCK_MONOTONIC_RAW))
    time.sleep(.2)
"""
    rows = []
    with subprocess.Popen(['wsl.exe', '-d', 'Ubuntu-24.04', '--', 'python3', '-Bu', '-c', script, str(seconds)],
                          stdout=subprocess.PIPE) as proc:
        try:
            for line in proc.stdout:
                now = time.perf_counter()
                mono, raw = map(float, line.split())
                if not rows:
                    start = now, mono, raw
                a = read()
                j = a['j6']
                if j['session'] != session:
                    raise RuntimeError('Session changed, discard the measurement')
                t = j['telemetry']
                rows.append(dict(qpc=round(now-start[0], 6), mono=round(mono-start[1], 6),
                                 raw=round(raw-start[2], 6), age_ms=a['age'], count=a['count'],
                                 flags_age_ms=a['flags_age_ms'],
                                 ready=a['ready'], status=j['status'], fresh=t['fresh'],
                                 skew_ms=t['max_pair_skew_ms'], diff_deg=t['max_pair_difference_deg'],
                                 j6=t['last_deg'], servo=t['last_servo_deg'], flags=a['jog']['flags'],
                                 axes=[round(v, 2) for v in a['angles'][:6]] if a['angles'] else None))
                if now-start[0] >= seconds:
                    break
        finally:
            proc.terminate()
    if len(rows) < 2 or rows[-1]['qpc'] < seconds:
        raise RuntimeError('Clock stream incomplete')
    first, last = rows[0], rows[-1]
    age = [x['age_ms'] for x in rows if x['age_ms'] is not None]
    def maximum(key):
        return max((x[key] for x in rows if x[key] is not None), default=None)
    summary = dict(qpc_s=last['qpc'], mono_s=last['mono'], raw_s=last['raw'],
                   samples=last['count']-first['count'], polls=len(rows),
                   status=Counter(x['status'] for x in rows),
                   fresh=sum(x['fresh'] for x in rows), ready=sum(x['ready'] for x in rows),
                   max_age_ms=maximum('age_ms'), median_age_ms=statistics.median(age) if age else None,
                   max_flags_age_ms=maximum('flags_age_ms'),
                   delayed=sum(any(r[k] is None or r[k]>=200 for k in ('age_ms','flags_age_ms')) for r in rows),
                   max_skew_ms=maximum('skew_ms'), max_diff_deg=maximum('diff_deg'),
                   j6_values=sorted({x['j6'] for x in rows if x['j6'] is not None}),
                   flags=Counter(str(x['flags']) for x in rows))
    with output.open('x', encoding='utf-8') as f:
        json.dump(dict(summary=summary, observations=rows), f, ensure_ascii=False)
    print(json.dumps(summary))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path)
    p.add_argument('--port', type=int, choices=[8096, 8097], default=8096)
    p.add_argument('--seconds', type=int, default=180)
    args = p.parse_args()
    if args.output.exists() or not 1 <= args.seconds <= 1800:
        p.error('Use a new output file and 1 to 1800 seconds')
    observe(args.port, args.seconds, args.output)
