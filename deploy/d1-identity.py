"""Read-only D1 identity probe on Windows. No ROS command publisher."""
import ctypes as c
import getpass
import hashlib
import json
from pathlib import Path
import socket
import sys
import time

import paramiko

# Also used via runpy from tools/d1_measure.py.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from go2_remote.d1_config import ARM as IP, HOSTS_PIN as PIN, KEY_NAME, OVERLAY, WIRED, HOST_ALIAS
finally:
    sys.path.pop(0)

HOSTS = Path(__file__).resolve().parents[1] / 'artifacts/d1-check-20261216/arm_known_hosts'
SECRET = Path.home() / '.go2-remote' / 'd1-maintenance.dpapi'
EXPECTED = {
    'marm_communication_node': 'b0c170cb556487ad1f3013d482546f8e7e342b624fe7bc2d73f8d2a3e547fcc0',
    'marm_controller_node': '325dec3879a390b0622403104e1c19dbff96155fad2d1c484fe5b276434459a3',
}


class Blob(c.Structure):
    _fields_ = [('length', c.c_uint32), ('data', c.c_void_p)]


def dpapi(data, encrypt):
    fn = c.windll.crypt32.CryptProtectData if encrypt else c.windll.crypt32.CryptUnprotectData
    buf = c.create_string_buffer(data)
    raw = Blob(len(data), c.addressof(buf))
    result = Blob()
    # CRYPTPROTECT_UI_FORBIDDEN, current Windows user (no machine scope).
    if not fn(c.byref(raw), None, None, None, None, 1, c.byref(result)):
        raise c.WinError()
    try:
        return c.string_at(result.data, result.length)
    finally:
        c.memset(result.data, 0, result.length)
        c.windll.kernel32.LocalFree(c.c_void_p(result.data))


# Resolve the UDP socket of each running binary on the authenticated host.
PROBE = "D1_IP = " + repr(IP) + "\n" + r"""
import hashlib, json, os, pathlib, socket
p=pathlib.Path
out={}
for path in p('/proc').glob('[0-9]*/exe'):
 try:
  exe=os.readlink(str(path))
 except OSError:
  continue
 name=os.path.basename(exe)
 if exe not in ['/home/ubuntu/marm_code/build/marm_communication_node','/home/ubuntu/marm_code/build/marm_controller_node']:
  continue
 fds={os.readlink(str(f)) for f in (path.parent/'fd').iterdir()}
 ports=[]
 for line in open('/proc/net/udp').readlines()[1:]:
  v=line.split()
  ip,port=v[1].split(':')
  if 'socket:['+v[9]+']' in fds and socket.inet_ntoa(bytes.fromhex(ip)[::-1])==D1_IP:
   ports.append(int(port,16))
 if name in out or len(ports)!=1:
  raise RuntimeError('non-unique process')
 out[name]=[hashlib.sha256(path.read_bytes()).hexdigest(),ports[0],str(path.parent.name)]
print(json.dumps([p('/proc/sys/kernel/random/boot_id').read_text().strip(),out]))
"""


TIMING_IMAGE = '28492da6f04f6ace288fb8285c521ae87306d8660c3fb58db9615f9cd34a5c51'
TIMING_SOURCE = '7613c9b6da4392e781cc20acdeca3a00f11e1a2a7b1e8106b5c4b51a0414f40c'
COMM_SOURCE = '32f8843a7ecec70d6fc82f09335185f39c5451a71946c9ddb9306c909df963bd'


def inspect(client):
    _, out, _ = client.exec_command("python3 - <<'PY'\n" + PROBE + "\nPY", timeout=5)
    boot, processes = json.loads(out.read())
    images = {k: v[0] for k, v in processes.items()}
    if images not in (EXPECTED, dict(EXPECTED, marm_controller_node=TIMING_IMAGE)):
        raise ValueError('unexpected D1 executables')
    return boot, processes


# Only two named files under a fixed tree. No shell expansion, writes, globbing,
# running/building the inspected code, or use of a device-provided pathname.
J6_FILES = ('marm_communication_node.cpp', 'marm_controller_node.cpp')
READ_SOURCE = r"""
import os,stat,json,base64
flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
directory = os.open('/',flags|os.O_DIRECTORY)
for name in ('home','ubuntu','marm_code','src'):
 new = os.open(name,flags|os.O_DIRECTORY,dir_fd=directory)
 os.close(directory)
 directory = new
out = {}
for name in ('marm_communication_node.cpp','marm_controller_node.cpp'):
 try:
  with os.fdopen(os.open(name,flags,dir_fd=directory),'rb') as f:
   a=os.fstat(f.fileno())
   if not stat.S_ISREG(a.st_mode) or not 0<a.st_size<=524288 or a.st_nlink!=1: continue
   data=f.read(524289)
   b=os.fstat(f.fileno())
   if a.st_mtime_ns==b.st_mtime_ns and a.st_size==len(data)==b.st_size:
    out[name]=base64.b64encode(data).decode('ascii')
 except OSError: pass
os.close(directory)
print(json.dumps(out))
"""


def source_signals(raw):
    # Collect locations and a fixed vocabulary, never arbitrary source strings.
    # These are navigation hints, not proof that a branch runs in this binary.
    import re
    digest = hashlib.sha256(raw).hexdigest()
    if b'\x00' in raw:
        return {'readable':False,'sha256':digest}
    text = raw.decode('utf-8','replace')
    text = re.sub(r'/\*.*?\*/',lambda m:'\n'*m.group(0).count('\n'),text,flags=re.S)
    rx = {
        'joint6':r'angle_?6\b|servo_?6\b|servo6_data|\[\s*6\s*\]|\b(?:id|joint|index|i)\s*==\s*6\b|\b(?:gripper|claw|jaw)\b',
        'angle_vector':r'["\x27]angle["\x27]\s*\+|angle%[diu]|angle\[\w+\]|angles?\.at\(',
        'funcode2':r'\bcase\s+2\s*:|funcode.{0,48}(?:==|:)\s*2\b',
        'mode0':r'\bmode\b.{0,48}(?:==|:)\s*0\b|\bcase\s+0\s*:',
        'seven':r'\b(?:i|j|id|joint|idx|index)\s*(?:<\s*7|<=\s*6)\b',
        'six_only':r'\b(?:i|j|id|joint|idx|index)\s*(?:<\s*6|<=\s*5)\b',
        'feedback':r'current_servo_angle|arm_feedback|pubservoinfo|servo6_data',
        'write_path':r'set\w*angle|write\w*angle|move\w*servo|set\w*servo|arm_command',
        'recv_ack':r'recv_status',
        'transform':r'\b(?:abs|fabs|clamp|constrain|round|floor|ceil|min|max|limit)\s*\(|(?:ratio|offset|rad2deg|deg2rad|m_pi|180\s*/)',
        'sign_check':r'(?:[<>]=?\s*0(?:\.0*)?\b|\b0(?:\.0*)?\s*[<>]=?)',
    }
    patterns={k:re.compile(v,re.I) for k,v in rx.items()}
    locations={k:[] for k in patterns}
    warnings=set()
    relevant=[]
    for n,line in enumerate(text.splitlines(),1):
        code=line.split('//',1)[0][:2048].strip()
        if not code: continue
        keys={k for k,r in patterns.items() if r.search(code)}
        for key in keys:
            if len(locations[key])<32: locations[key].append(n)
        if keys & {'joint6','angle_vector'}:
            if 'transform' in keys or re.search(r'(?<!/)/(?!/)|\*\s*[-.0-9]|=\s*-\s*\w',code):
                warnings.add('conversion_or_limit')
            if 'sign_check' in keys and re.search('angle|servo|claw|gripper',code,re.I):
                warnings.add('sign_condition')
            if re.search(r'(?:angle_?6|\[\s*6\s*\])\s*=\s*[-+]?\d',code,re.I):
                warnings.add('fixed_value')
            if len(relevant)<24:
                relevant.append({'line':n,'tags':sorted(keys)})
    return dict(readable=True,sha256=digest,lines={k:v for k,v in locations.items() if v},
                warnings=sorted(warnings),joint_sites=relevant)


def j6_sources(client):
    import base64
    files={}
    try:
        _,stdout,_=client.exec_command("python3 -I -B - <<'PY'\n"+READ_SOURCE+"\nPY",timeout=4)
        payload=stdout.read(1500001)
        if len(payload)>1500000: raise ValueError()
        contents=json.loads(payload)
        if not isinstance(contents,dict):raise ValueError()
        for filename in J6_FILES:
            if filename not in contents: continue
            raw=base64.b64decode(contents[filename],validate=True)
            if 0<len(raw)<=524288: files[filename]=source_signals(raw)
    except Exception:
        # Failure to get optional evidence never provides a hold angle.
        files={}
    complete=all(files.get(f,{}).get('readable') for f in J6_FILES)
    return dict(files=files,complete=complete,
                missing=[f for f in J6_FILES if not files.get(f,{}).get('readable')],
                firmware_sha256=dict(EXPECTED),binding_proven=False,
                warnings=sorted({w for f in files.values() for w in f.get('warnings',[])}))


def confirm_timing(processes, source):
    # Rebuilt locally on the device and pinned at release time. A file
    # on disk, an application version or a browser assertion is insufficient.
    files = source.get('files', {})
    fixed = processes['marm_controller_node'][0] == TIMING_IMAGE
    if fixed and not (source.get('complete') is True
                      and files.get('marm_controller_node.cpp', {}).get('sha256') == TIMING_SOURCE
                      and files.get('marm_communication_node.cpp', {}).get('sha256') == COMM_SOURCE):
        raise ValueError('Controller source mismatch')
    source['firmware_sha256'] = {k:v[0] for k,v in processes.items()}
    source['timing_verified'] = fixed


def discover(local, ports):
    ids={}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(('', 7400))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                        socket.inet_aton('239.255.0.1') + socket.inet_aton(local))
        sock.settimeout(.3)
        end = time.monotonic() + 9
        while time.monotonic() < end and len(ids) < 2:
            try:
                data, (host, port) = sock.recvfrom(8192)
            except socket.timeout:
                continue
            if host == IP and port in ports and len(data) >= 20 and data[:4] == b'RTPS':
                guid = data[8:20].hex() + '000001c1'
                if ids.setdefault(port, guid) != guid:
                    raise ValueError('ambiguous DDS source')
    return [ids[p] for p in ports]


def remote_discover(jetson,ports):
    # Only the two numeric ports and this local listener go over the hop.
    from inspect import getsource
    if len(set(ports))!=2 or not all(type(x) is int and 0<x<65536 for x in ports):
        raise ValueError('invalid ports')
    code="import socket, time, json\nIP="+repr(IP)+"\n"+getsource(discover)
    code+="\nprint(json.dumps(discover("+repr(WIRED)+","+json.dumps(ports)+")))"
    _,out,_=jetson.exec_command("python3 -B - <<'PY'\n"+code+"\nPY",timeout=13)
    return json.loads(out.read())


def identify(password, audit=None, *, jetson=None):
    if not PIN or hashlib.sha256(HOSTS.read_bytes()).hexdigest() != PIN:
        raise ValueError('D1 host key file changed')
    with paramiko.SSHClient() as client:
        client.load_host_keys(str(HOSTS))
        tunnel=None
        if jetson is not None:
            tunnel=jetson.get_transport().open_channel('direct-tcpip',(IP,22),('127.0.0.1',0),timeout=4)
        client.connect(IP, username='ubuntu', password=password, timeout=4, auth_timeout=4,
                       banner_timeout=4, allow_agent=False, look_for_keys=False,sock=tunnel)
        boot, processes = inspect(client)
        if audit is not None:
            audit.update(j6_sources(client))
            confirm_timing(processes, audit)
        elif processes['marm_controller_node'][0] == TIMING_IMAGE:
            confirm_timing(processes, j6_sources(client))
        ports = [processes[k][1] for k in EXPECTED]
        ids=(remote_discover(jetson,ports) if jetson is not None else
             discover(client.get_transport().sock.getsockname()[0],ports))
        if not isinstance(ids,list) or len(ids)!=2 or len(set(ids))!=2 or inspect(client)!=(boot,processes):
            raise ValueError('D1 identity not stable')
        return ids


if __name__ == '__main__':
    enroll = sys.argv[1:] == ['--enroll']
    password = getpass.getpass('D1 SSH password: ') if enroll else dpapi(SECRET.read_bytes(), False).decode()
    via_jetson=sys.argv[1:]==['--j6-audit','--via-jetson']
    audit = {} if via_jetson or sys.argv[1:] == ['--j6-audit'] else None
    if via_jetson:
        with paramiko.SSHClient() as jump:
            jump.load_host_keys(str(Path.home()/'.ssh/known_hosts'))
            if not OVERLAY:
                raise ValueError('Missing overlay_ipv4')
            jump.connect(OVERLAY,username='unitree',timeout=4,banner_timeout=4,auth_timeout=4,
                         key_filename=str(Path.home()/'.ssh'/KEY_NAME),
                         allow_agent=False,look_for_keys=False)
            pair=identify(password,audit,jetson=jump)
    else:
        pair = identify(password, audit)
    if enroll:
        SECRET.parent.mkdir(parents=True, exist_ok=True)
        with SECRET.open('xb') as f:
            f.write(dpapi(password.encode(), True))
    print(json.dumps(pair if audit is None else dict(pair=pair,source=audit)))
