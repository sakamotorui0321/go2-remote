"""Browser -> PC -> simulated SSH -> real Jetson loop -> synthetic D1."""
from go2_remote.d1_config import WIRED
import base64
import json
import re
from http.server import ThreadingHTTPServer
from pathlib import Path
from queue import SimpleQueue
import threading
import time
from unittest.mock import Mock, patch

from playwright.sync_api import expect, sync_playwright
from go2_remote.server import handler_for, load_config
from go2_remote.d1_local import servo_seconds
from tests.test_d1_observation import Display, bridge


class Simulated(Display):
    def __init__(self):
        super().__init__(WIRED)
        self.j6.source=dict(complete=True,timing_verified=True)
        self.arm.timing_verified=True
        self.meshes=Mock()
        self.meshes.check.return_value=''
        self.meshes.check_group.return_value=''
        self.ssh=Mock()
        self.ssh.poll.return_value=None
        self.commands=SimpleQueue()
        self.ssh.stdin.write.side_effect=lambda b:self.commands.put(json.loads(b))
        self.blind=False
        self.dds=Mock()
        self.dds.command_peer.return_value=b'a'
        self.dds.matched.return_value=True
        self.dds.step_joint.side_effect=self.step
        self.ch=bridge['Channel'](self.dds,['a','b'],timing_verified=True)
        self.ch.sources={1:'b',3:'a'}
        self.ch.emit=self.receive
        self.q=[-1.,-80.8,25.,5.,10.,0.,-13.5]
        self.sent=[]
        self.held=[]
        self.legs={}
        self.acks=[]
        self.actions=[]
        self.j3_ceiling=None

    def frame_packet(self):
        if self.blind:
            return None,None
        return base64.b64decode('R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=='),20

    def receive(self,now,matched,packet):
        self.ingest(now,bool(matched),packet,True,time.monotonic())

    def step(self,seq,i,angle,peer,ms):
        now=time.monotonic()
        if not self.ch.local.hold_ready:
            assert i!=6 and angle==self.ch.arm.rx[i] and ms>0
            self.held.append((now,i,angle,ms))
        else:
            self.sent.append((now,i,angle,ms))
        self.legs[i]=(self.q[i],angle,now,servo_seconds(abs(self.ch.arm.rx[i]-angle),ms))
        self.acks.append(seq)
        return 0

    def loop(self):
        sample=0
        while not self.done.wait(.005):
            with self.lock:
                now=time.monotonic()
                for i,(y,x,t,d) in self.legs.items():
                    self.q[i]=y+(x-y)*min(1.,(now-t)/d)
                    if i==3 and self.j3_ceiling is not None:
                        self.q[i]=min(self.q[i],self.j3_ceiling)
                if now-sample>=.11:
                    sample=now
                    for packet in [dict(address=2,funcode=1,data={'angle%d'%i:round(q,1) for i,q in enumerate(self.q)}),
                                   dict(address=2,funcode=3,data=dict(power_status=1,enable_status=1,error_status=0))]:
                        self.ch.arm.receive(json.dumps(packet),now)
                        self.receive(now,True,packet)
                self.rendered=0. if self.blind else now
                self.ch.verify()
                for seq in self.acks:
                    msg=dict(seq=seq,address=3,data=dict(recv_status=1))
                    if self.ch.local:
                        self.ch.local.ack(msg)
                    self.receive(now,True,msg)
                self.acks.clear()
                while not self.commands.empty():
                    cmd=self.commands.get()
                    self.actions.append(cmd)
                    assert 'local' in cmd,cmd
                    self.ch.local_control(cmd,'a',time.monotonic())
                self.ch.tick_local()


def run(page,d):
    el=page.locator
    click=lambda name:el('#'+name).click()
    page.set_default_timeout(6000)
    expect(el('#rate')).to_have_value('10')
    expect(el('#groupTab')).to_be_visible()
    expect(el('header #groupTab')).to_have_count(1)
    expect(el('#movement #groupTab')).to_have_count(0)
    expect(el('#follow')).to_be_disabled()
    expect(el('#j6Diagnostic')).to_have_count(0)
    el('.row').nth(1).click()
    el('#angle').fill('-60')
    expect(el('#follow')).to_be_enabled()
    assert not d.sent
    click('follow')
    page.wait_for_timeout(2400)
    assert d.sent,el('body').inner_text()
    assert [i for t,i,x,ms in d.held]==[4,5,3,2,0],d.held
    d.blind=True
    before=len(d.sent)
    page.wait_for_timeout(1000)
    assert len(d.sent)>before+3,el('body').inner_text()
    d.blind=False
    expect(el('#reason')).to_contain_text('完了',timeout=6500)
    assert all(i==1 for t,i,x,ms in d.sent)
    assert abs(d.q[1]+60)<.26
    print('J1 reached',d.q[1],len(d.sent),'writes. frame loss did not control arm')
    before=len(d.sent)
    click('groupTab')
    expect(el('#axisTabs')).to_be_hidden()
    expect(el('#fold')).to_be_hidden()
    expect(el('#programChoices button')).to_have_count(3)
    expect(el('.row').first).to_be_disabled()
    expect(el('#groupGo')).to_contain_text('動作順')
    assert len(d.sent)==before and len(d.held)==5
    click('directPath')
    fields=el('#groupFields input')
    fields.nth(0).fill('6')
    fields.nth(2).fill('-8')
    click('groupGo')
    expect(el('#groupGo')).to_contain_text('動かす')
    assert len(d.sent)==before
    click('groupGo')
    expect(el('#groupGo')).to_contain_text('停止')
    expect(el('#reason')).to_contain_text('完了',timeout=6500)
    assert [i for t,i,x,ms in d.held[5:]]==[4,5,3,1],d.held
    assert {i for t,i,x,ms in d.sent[before:]}=={0,2}
    assert abs(d.q[0]-5)<.26 and abs(d.q[2]-17)<.26
    print('Group reached',d.q)
    # Simulate a J3 endpoint 0.9° short and verify independent signed speeds.
    before=len(d.sent)
    with d.lock:
        d.j3_ceiling=d.q[3]+11.1
    for i,value in enumerate((0,0,0,12,0,-12)):
        fields.nth(i).fill(str(value))
    click('groupGo')
    expect(el('#groupGo')).to_contain_text('動かす')
    assert len(d.sent)==before
    click('groupGo')
    expect(el('#groupInfo')).to_have_text('実測 J3 計測待ち J5 計測待ち')
    expect(el('#groupInfo')).to_have_text(re.compile(r'実測\s+J3 \+\d+\.\d°/秒\s+J5 -\d+\.\d°/秒'))
    expect(el('#reason')).to_contain_text('残差ありで停止 J3 0.9° / J5 0.0°',timeout=6500)
    expect(el('#reason')).not_to_contain_text('完了')
    assert {i for _,i,_,_ in d.sent[before:]}=={3,5}
    print('Signed J3/J5 speeds and endpoint residual shown separately')
    click('jog')
    expect(el('#angleTab')).to_have_attribute('aria-pressed','true')
    el('#angle').fill('-20')
    click('follow')
    page.wait_for_timeout(2350)
    page.keyboard.press('Escape')
    page.wait_for_timeout(170)
    before=len(d.sent)
    page.wait_for_timeout(1200)
    assert len(d.sent)==before and d.ch.local is None
    click('stepTab')
    expect(el('#plus')).to_be_enabled()
    held_before=len(d.held)
    click('plus')
    expect(el('#reason')).to_contain_text('完了',timeout=6500)
    assert [i for _,i,_,_ in d.held[held_before:]]==[4,5,3,2,0]
    assert len(d.sent)>before and all(i==1 for _,i,_,_ in d.sent[before:])
    before=len(d.sent)
    with d.lock:
        d.legs.clear()
        d.q[1:3]=[-91.1,90.5]
    click('groupTab')
    click('directPath')
    expect(el('#groupGo')).to_contain_text('補正量')
    click('groupGo')
    expect(el('#groupGo')).to_contain_text('補正する')
    assert len(d.sent)==before
    click('groupGo')
    expect(el('#groupGo')).to_contain_text('停止')
    expect(el('#reason')).to_contain_text('完了',timeout=6500)
    assert [i for t,i,x,ms in d.sent[before:]]==[1,2],d.sent[before:]
    assert not d.dds.step_sync.called and not d.dds.power_on.called
    assert not any(i==6 for t,i,x,ms in d.sent)
    assert not any(i==6 for t,i,x,ms in d.held)
    print('Alignment reached',d.q,'no J6 writes')
    before=len(d.sent),len(d.held)
    with d.lock:
        d.legs.clear()
        d.q[4]=115.2
    el('#programChoices button').first.click()
    expect(el('#reason')).to_contain_text('J4')
    expect(el('#groupGo')).to_be_disabled()
    assert (len(d.sent),len(d.held))==before
    print('J4 far outside range blocks all real programs, no writes')
    assert all('goal' not in x and 'path' not in x for x in d.actions if x['local']=='keep')
    click('jog')
    inward_moves(page,d)


def inward_moves(page,d):
    el=page.locator
    row=lambda i:el('.row').nth(i)
    button=el('#returnInside')
    posts=[]
    def record(request):
        if request.method=='POST':
            posts.append(request.post_data_json)
    page.on('request',record)
    def pose(q):
        with d.lock:
            d.legs.clear()
            d.q[:]=q
        page.wait_for_function('q=>state.angles.every((a,i)=>a===q[i])',arg=q)
    def starts():
        return [p for p in posts if p.get('action')=='local_start']

    before=len(d.sent),len(d.held)
    pose([-1.,-80.8,90.1,5.,115.2,0.,-13.5])
    row(2).click()
    expect(button).to_be_hidden()
    expect(el('#fold')).to_be_disabled()

    q=[-1.,-80.8,90.1,5.,10.,0.,-13.5]
    d.meshes.check_group.return_value='干渉テスト'
    pose(q)
    expect(el('#reason')).to_contain_text('干渉テスト')
    expect(button).to_be_disabled()
    d.meshes.check_group.return_value=''
    row(1).click()
    row(2).click()
    expect(button).to_be_enabled()
    expect(button).to_contain_text('-2.1° → 88.0°')
    expect(el('#actual')).to_contain_text('90.1°')
    expect(el('#rate')).to_be_hidden()
    expect(el('#reason')).to_contain_text('2°/秒')
    assert dict(action='fold_preview',index=2,value=88.) in posts
    button.evaluate('b=>b.click()')
    page.wait_for_timeout(450)
    assert not starts() and (len(d.sent),len(d.held))==before
    button.click()
    expect(button).to_contain_text('送信停止')
    expect(el('#reason')).to_contain_text('完了',timeout=8500)
    expect(button).to_be_hidden()
    expect(el('#nudge')).to_be_enabled()
    sent=d.sent[before[0]:]
    assert len(starts())==1 and starts()[0].items()>=dict(
        kind='inward',joint=2,speed=2,confirmed=True,pose=q,target=[*q[:2],88.,*q[3:6]]).items()
    assert len(sent)>=2 and all(i==2 for _,i,_,_ in sent) and sent[-1][2]==88.,sent

    pose([-1.,-91.1,25.,5.,10.,0.,-13.5])
    el('#fold').click()
    next_axis=el('#foldNext')
    expect(next_axis).to_be_enabled()
    expect(next_axis).to_contain_text('J1 を内側へ1回戻す　+3.1° → -88.0°')
    next_axis.click()
    expect(next_axis).to_contain_text('送信停止')
    page.wait_for_function('!!motion?.token && state.local.active')
    page.keyboard.press('Escape')
    page.wait_for_function('!motion && !state.local.active')
    expect(el('#fold')).to_be_enabled()
    assert len(starts())==2 and starts()[1]['kind']=='inward' and starts()[1]['target'][1]==-88.
    assert any(p['action']=='local_stop' for p in posts)
    assert not any(p['action'] in ('prepare','step','begin','pulse') for p in posts)
    # The simulated transport consumes local_stop after the HTTP response.
    for _ in range(40):
        if not d.ch.local:
            break
        page.wait_for_timeout(25)
    assert not d.ch.local
    # Both J0 and J4 lie beyond their limits. Only J4 can move first.
    before=len(d.sent)
    pose([-135.3,-89.9,37.,14.,91.5,13.,-12.])
    expect(next_axis).to_contain_text('J4 を内側へ1回戻す　-3.5° → 88.0°')
    el('#fold').click()
    row(0).click()
    expect(button).to_be_hidden()
    row(4).click()
    expect(button).to_be_enabled()
    expect(button).to_contain_text('-3.5° → 88.0°')
    assert len(d.sent)==before
    button.click()
    expect(el('#reason')).to_contain_text('完了',timeout=13000)
    sent=d.sent[before:]
    assert len(starts())==3 and starts()[2]['kind']=='inward' and starts()[2]['target'][4]==88.
    assert sent[0][2]==89.8 and all(i==4 for _,i,_,_ in sent) and abs(d.q[4]-88.)<.26,sent
    assert not any(p['action'] in ('prepare','step','begin','pulse') for p in posts)
    page.remove_listener('request',record)
    print('Inward: checked one-click 90.1° → 88.0°, folding with Esc and J4 priority 91.5° → 89.8° → 88.0°')


def launch(suite):
    with patch.dict(Display.__init__.__globals__,elapsed_clock=time.monotonic),patch.dict(Display.local_end.__globals__,save_trace=Mock()):
        d=Simulated()
        with ThreadingHTTPServer(('127.0.0.1',0),handler_for(load_config(),arm=d)) as server,sync_playwright() as pw:
            threading.Thread(target=server.serve_forever,daemon=True).start()
            threading.Thread(target=d.loop,daemon=True).start()
            browser=pw.chromium.launch(channel='chrome',headless=True)
            page=browser.new_page(viewport={'width':1280,'height':621})
            errors=[]
            page.on('pageerror',lambda e:errors.append(str(e)))
            try:
                page.goto('http://127.0.0.1:%d/arm'%server.server_port)
                page.wait_for_function('typeof state!=="undefined" && state?.fresh && frameFresh() && viewReady(state)')
                suite(page,d)
                assert not errors,errors
            except Exception:
                print(page.locator('body').inner_text(),errors,d.ch.local,d.sent[-4:])
                raise
            finally:
                d.done.set()
                browser.close()
                server.shutdown()


if __name__=='__main__':
    launch(run)
