"""Browser check against a simulated D1. No SSH, DDS or physical devices.
Run with uv run --with playwright python -m tests.arm_browser_test (Chrome).
"""
import base64
import json
import math
import statistics
import threading
import time
from http.server import ThreadingHTTPServer

from playwright.sync_api import sync_playwright, expect

from go2_remote.arm import Arm
from go2_remote.d1_jog import Activation, Jog
from go2_remote.server import handler_for, load_config


class MockDisplay:
    def __init__(self):
        self.arm = Arm()
        self.policy = Jog()
        self.activation = Activation()
        self.startup_calls = []
        self.flags = [0, 0, 0]
        self.pose = [0., -91.2, 90.4, 8., 32., -6.6, -13.5]
        self.sent = []
        self.times = []
        self.lock = threading.Lock()
        self.ready = True
        self.delay = .14
        self.frame_delay = 0
        self.frame_age_ms = 0
        self.bad_frame = False
        self.frames_active = self.max_frames_active = 0
        self.respond = True
        self.residual = 0

    def feed(self, now):
        self.arm.receive(json.dumps(dict(address=2, funcode=1, data={
            'angle%d' % i: v for i, v in enumerate(self.pose)})), now)
        self.arm.receive(json.dumps(dict(address=2, funcode=3, data={
            'power_status': self.flags[0], 'enable_status': self.flags[1], 'error_status': 0})), now)
        self.arm.fixed_zero = True

    def frame(self):
        with self.lock:
            self.frames_active += 1
            self.max_frames_active = max(self.max_frames_active, self.frames_active)
        try:
            if self.frame_delay:
                time.sleep(self.frame_delay)
            if self.bad_frame:
                return b'not an image'
            return base64.b64decode('R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==')
        finally:
            with self.lock:
                self.frames_active -= 1

    def frame_packet(self):
        return self.frame(), self.frame_age_ms

    def state(self):
        with self.lock:
            now = time.monotonic()
            self.feed(now)
            a = self.activation
            return dict(self.arm.state(now), ready=self.ready, jog=self.policy.info(self.arm, now, ''),
                        activation=dict(status=a.status(self.arm,now),seq=a.seq,verified=True,
                                        sent=a.sent,received=a.received,executed=a.executed))

    def command(self, data):
        with self.lock:
            self.arm.command(data, time.monotonic())
            self.policy.cancel()
        return self.state()

    def jog(self, data):
        with self.lock:
            if data['action'] in ('power','enable'):
                stage = data['action']
                seq = 50+len(self.startup_calls)
                self.activation.check(self.arm,time.monotonic(),stage,seq,data['pose'])
                self.startup_calls.append(stage)
                self.activation.observe(dict(seq=seq,sent=True))
                self.activation.observe(dict(seq=seq,address=3,data={'recv_status':1}))
                if stage=='power':
                    self.activation.observe(dict(seq=seq,address=3,data={'exec_status':1}))
                self.flags[len(self.startup_calls)-1]=1
                return dict(seq=seq,stage=stage)
            old_count = len(self.sent)
            result = self.policy.command(data, self.arm, time.monotonic(), '', self.sent.append)
            if len(self.sent) != old_count:
                self.times.append(time.monotonic())
                msg = self.sent[-1]
                self.policy.result(dict(sent=True, seq=msg['seq']))
                if self.respond:
                    i = msg['joint']
                    delta = msg['target']-self.pose[i]
                    error = min(abs(delta), self.residual) if 'stream' in msg else 0
                    self.pose[i] = round(msg['target']-math.copysign(error, delta), 1)
        if data['action'] in ('prepare', 'begin'):
            time.sleep(self.delay)
        return result


def exercise(page, display):
    el = page.locator
    row = lambda i: el('.row').nth(i)
    click = lambda name: el('#'+name).click()
    expect(el('#hardware')).to_be_visible()
    expect(el('#jog')).to_have_attribute('aria-pressed','true')
    expect(el('#live')).to_have_count(0)
    expect(el('#cycleTab')).to_have_count(0)
    expect(el('#source')).to_contain_text('J6')
    click('lesson')
    expect(el('#tools')).to_be_visible()
    page.reload()
    expect(el('#hardware')).to_be_visible()
    assert not display.sent and not display.startup_calls
    click('lesson')
    row(5).click()
    expect(el('#lessonProgress')).to_contain_text('27秒')
    expect(el('#speed')).to_have_value('10')
    click('play')
    expect(el('#tryReal')).to_be_disabled()
    page.wait_for_timeout(1050)
    assert -126 < display.state()['pose'][5] < -120
    click('play')
    expect(el('#speed')).to_be_enabled()
    el('#speed').select_option('5')
    expect(el('#lessonProgress')).to_contain_text('54秒')
    el('#speed').select_option('10')
    click('reset')
    expect(el('#lessonActual')).to_contain_text('0.0°')
    click('demo')
    expect(el('#view')).to_contain_text('展示デモ')
    expect(el('#tryReal')).to_be_disabled()
    page.wait_for_timeout(800)
    assert display.state()['pose'][0]>0 and not display.sent and not display.startup_calls
    page.keyboard.press('Escape')
    expect(el('#demo')).to_be_enabled()
    click('tryReal')
    expect(el('#chosen')).to_contain_text('J5')
    expect(el('#plus')).to_be_disabled()
    click('activate')
    click('back')
    page.wait_for_timeout(1200)
    assert not display.startup_calls
    click('activate')
    click('accept')
    expect(el('#startup')).to_be_hidden(timeout=7000)
    assert display.startup_calls==['power','enable']
    click('stepTab')
    expect(el('#plus')).to_be_enabled()
    assert not display.sent
    click('plus')
    expect(el('#comparison')).to_contain_text('目標付近')
    expect(el('#plus')).to_be_enabled()
    display.delay=0
    click('minus')
    expect(el('#plus')).to_be_enabled()
    assert [m['delta'] for m in display.sent] == [1,-1]
    for i,delta in [(1,2),(2,-1)]:
        row(i).click()
        expect(el('#movement')).to_be_hidden()
        expect(el('#returnInside')).to_be_enabled()
        click('returnInside')
        expect(el('#nudge')).to_be_enabled()
        assert display.sent[-1]['joint']==i and display.sent[-1]['delta']==delta
        assert abs(display.sent[-1]['target'])<90
    row(4).click()
    expect(row(6)).to_be_hidden()
    expect(el('#nudge')).to_be_enabled()
    bounds=el('#nudge').bounding_box()
    x,y=bounds['x']+bounds['width']/2,bounds['y']+bounds['height']/2
    page.mouse.click(x+80,y)
    page.mouse.move(x,y)
    page.mouse.down()
    page.mouse.move(x+60,y,steps=4)
    page.wait_for_timeout(700)
    page.mouse.up()
    el('#angle').fill('140')
    expect(el('#follow')).to_be_disabled()
    el('#angle').fill('40')
    expect(el('#follow')).to_contain_text('40.0°')
    assert len(display.sent)==4
    # Force frame retrieval to take longer than a pulse. State + jog should
    # continue at ~125 ms while the last decoded image is still fresh.
    display.frame_delay=.21
    click('follow')
    expect(el('#follow')).to_contain_text('送信停止')
    page.wait_for_timeout(2100)
    click('cancel')
    page.wait_for_timeout(220)
    stopped = len(display.sent)
    assert stopped>=10, el('#error').inner_text()
    gaps=[(b-a)*1000 for a,b in zip(display.times[4:],display.times[5:])]
    print('210ms frames: %d commands, median gap %.1fms'%(stopped-4,statistics.median(gaps)))
    assert 95<=statistics.median(gaps)<180, gaps
    assert display.max_frames_active==1
    display.frame_delay=0
    page.wait_for_timeout(1100)
    assert len(display.sent)==stopped
    display.residual=.5
    el('#angle').fill('40')
    click('follow')
    expect(el('#reason')).to_contain_text('目標付近で停止（残差あり）',timeout=12000)
    assert display.pose[4]==39.5
    display.residual=0
    el('#angle').fill('41')
    click('follow')
    expect(el('#reason')).to_contain_text('目標付近で完了',timeout=8000)
    assert display.pose[4]==41
    before=len(display.sent)
    def start_move():
        el('#angle').fill('46')
        click('follow')
    start_move()
    page.keyboard.press('Escape')
    page.wait_for_timeout(550)
    start_move()
    page.evaluate("window.dispatchEvent(new Event('blur'))")
    page.wait_for_timeout(550)
    start_move()
    display.ready=False
    expect(el('#follow')).to_be_disabled()
    display.ready=True
    page.wait_for_timeout(650)
    assert len(display.sent)==before
    display.delay=.35
    start_move()
    expect(el('#reason')).to_contain_text('移動中')
    page.wait_for_timeout(470)
    page.wait_for_timeout(700)
    assert len(display.sent)==before
    display.delay=0
    display.respond=False
    frozen=display.pose[4]
    start_move()
    expect(el('#error')).to_contain_text('追従停止',timeout=5500)
    expect(el('#error')).to_contain_text('実測')
    stalled=[m['target'] for m in display.sent[before:]]
    assert stalled and all(0<t-frozen<=1.501 for t in stalled)
    assert stalled==sorted(set(stalled))
    stopped=len(display.sent)
    page.wait_for_timeout(1100)
    assert len(display.sent)==stopped
    display.respond=True
    # Neither a corrupt response nor a hung frame request may be mistaken
    # for a new picture. Restoring video must not resume the old operation.
    for failure in ('decode','age','timeout'):
        el('#angle').fill('75')
        click('follow')
        expect(el('#follow')).to_contain_text('送信停止')
        page.wait_for_timeout(950)
        assert len(display.sent)>stopped
        display.frame_age_ms=720 if failure=='age' else 0
        display.bad_frame=failure=='decode'
        display.frame_delay=.9 if failure=='timeout' else 0
        expect(el('#overlay')).to_be_visible(timeout=2000)
        expect(el('#follow')).to_be_disabled()
        expect(el('#error')).to_contain_text('映像')
        page.wait_for_timeout(200)
        stopped=len(display.sent)
        display.frame_age_ms=0
        display.bad_frame=False
        display.frame_delay=0
        expect(el('#overlay')).to_be_hidden(timeout=3000)
        page.wait_for_timeout(1150)
        assert len(display.sent)==stopped
    click('lesson')
    expect(row(4)).to_have_attribute('aria-pressed','true')
    click('all')
    expect(el('#tryReal')).to_be_disabled()
    assert len(display.sent)==stopped


class FoldDisplay(MockDisplay):
    def __init__(self):
        super().__init__()
        self.flags=[1,1,0]
        self.pose=[-1.,-91.1,90.4,-1.,1.,1.,-13.5]
        self.delay=0
        self.status='enabled'
        self.audit_verified=True
        self.overlap=''

    def command(self, data):
        if data['action']=='fold_preview':
            return dict(session='mock',origin=self.pose[:6],axis=data['index'],
                        target=data['value'],clear=not self.overlap,reason=self.overlap)
        return super().command(data)

    def state(self):
        s=super().state()
        s['activation'].update(status=self.status,verified=self.audit_verified)
        s['runtime']=dict(timing_verified=True,offline=False)
        s['sync']=dict(enabled=False,active=False,edges=[1,2],reason='確認のみ')
        s['j6']=dict(session='mock',status='review',reason='模擬照合',
                     telemetry=dict(last_deg=-13.5,last_servo_deg=-13.5,pairs=32))
        return s


def exercise_fold(page,display):
    page.set_viewport_size({'width':1280,'height':621})
    el=page.locator
    click=lambda name:el('#'+name).click()
    expect(el('#motorState')).to_contain_text('有効')
    for sel in ['#j6Diagnostic','#edgePanel','#syncPanel','footer','#powerNote','.note']:
        expect(el(sel)).to_be_hidden()
    expect(el('#nudge')).to_be_enabled()
    assert page.evaluate('document.documentElement.scrollHeight')<=621
    el('#advanced > summary').click()
    for sel in ['#j6Report','#edgePanel','#syncPanel']:
        expect(el(sel)).to_be_visible()
    el('#advanced > summary').click()
    click('lesson')
    click('foldExample')
    expect(el('#rows .row').nth(1).locator('output')).to_have_text('-85.0°')
    click('jog')
    expect(el('#nudge')).to_be_enabled()
    display.status='failed'
    expect(el('#startupStatus')).to_contain_text('PC')
    expect(el('#activate')).to_be_hidden()
    expect(el('#fold')).to_be_disabled()
    display.status='interrupted'
    expect(el('#startupStatus')).to_contain_text('静止')
    display.status='enabled'
    display.overlap='モデルの現在姿勢で重なり'
    click('fold')
    expect(el('#foldStatus')).to_contain_text('重なり')
    expect(el('#foldNext')).to_be_disabled()
    click('fold')
    display.overlap=''
    click('fold')
    expect(el('#movement')).to_be_hidden()
    expect(el('#foldNext')).to_be_enabled()
    el('#foldNext').evaluate('b=>b.click()')
    page.wait_for_timeout(500)
    assert not display.sent and not display.startup_calls
    for n,i in enumerate([2,1,2,4,3,5,1,0]):
        expect(el('#foldNext')).to_contain_text('J%d '%i,timeout=5500)
        expect(el('#foldNext')).to_be_enabled()
        old=len(display.sent)
        if i==5:
            click('foldNext')
            page.keyboard.press('Escape')
            page.wait_for_timeout(600)
            click('foldNext')
            page.evaluate("window.dispatchEvent(new Event('blur'))")
            page.wait_for_timeout(600)
            assert old==len(display.sent)
        click('foldNext')
        if n<2:
            expect(el('#foldNext')).to_be_disabled()
        else:
            expect(el('#foldNext')).to_contain_text('送信停止')
        page.wait_for_function('!motion && !waitingSeq && !busy && !state.jog.blocked',timeout=6500)
        page.wait_for_timeout(500)
        assert len(display.sent)>old
        assert all(x['joint']==i and abs(x['target'])<=[135,90,90,135,90,135][i] for x in display.sent[old:])
    expect(el('#foldStatus')).to_contain_text('折りたたみ姿勢です')
    assert display.pose==[0,-85,85,0,0,0,-13.5] and not display.startup_calls
    display.pose[1]=-93
    expect(el('#foldNext')).to_be_disabled()
    expect(el('#foldStatus')).to_contain_text('範囲外')
    click('fold')
    page.set_viewport_size({'width':390,'height':844})
    assert page.evaluate('document.documentElement.scrollWidth')<=390
    print('OK: fold preview, separate guarded legs, recovery, stop, no J6')


class SyncDisplay(MockDisplay):
    def __init__(self):
        super().__init__()
        self.flags=[1,1,0]
        self.pose=[0.]*7
        self.offline=True
        self.arm.command(dict(action='select',index=0),time.monotonic())
        self.active=False
        self.sync_calls=[]
        self.keep_times=[]
        self.start_delay=0
        self.result=''

    def state(self):
        s=super().state()
        if self.offline:
            s.update(angles=None,fresh=False,age=None)
        if self.active:
            s['jog']['blocked']='多軸同期中'
        return dict(s,runtime=dict(offline=self.offline),
                    sync=dict(enabled=not self.offline,active=self.active,reason='確認のみ' if self.offline else '',
                              result=self.result,max_speed=2,target=None,command=None,has_log=bool(self.result)))

    def jog(self,data):
        action=data['action']
        self.sync_calls.append(data)
        if action=='sync_preview':
            origin=self.state()['pose'] if self.offline else self.pose
            target=[round(a+d,1) for a,d in zip(origin,data['delta'])]
            return dict(origin=origin,target=target,duration=2.,path=[[0,*origin[:6]],[2,*target]],
                        peak=[abs(x) for x in data['delta']],ticket=None if self.offline or data['speed']>2 else 'preview')
        if action=='sync_start':
            assert not self.offline and data['ticket']=='preview'
            self.active=True
            self.result=''
            time.sleep(self.start_delay)
            return dict(token='run')
        if action=='sync_keep':
            assert data['token']=='run'
            self.keep_times.append(time.monotonic())
            return {}
        if action=='sync_stop':
            self.active=False
            self.result='停止済み'
            return {}
        if action=='sync_log':
            assert not self.active
            return dict(mock=True)
        raise ValueError('Unexpected jog action '+action)


def exercise_sync(page,display):
    el=page.locator
    def preview():
        el('#syncPreview').click()
        expect(el('#syncPlan')).to_be_visible()
    def arm():
        preview()
        expect(el('#syncHold')).to_be_disabled()
        el('#syncCheck').check()
        expect(el('#syncHold')).to_be_enabled()
        el('#syncHold').scroll_into_view_if_needed()
        b=el('#syncHold').bounding_box()
        page.mouse.move(b['x']+b['width']/2,b['y']+b['height']/2)
    def start_count():
        return sum(r['action']=='sync_start' for r in display.sync_calls)

    expect(el('#syncPanel')).to_be_hidden()
    el('#advanced > summary').click()
    expect(el('#syncPanel')).to_be_visible()
    el('#syncPanel summary').click()
    expect(el('#syncSpeed')).to_have_value('2')
    el('#syncJ0').fill('1')
    expect(el('#syncPreview')).to_be_disabled()
    for x in ('0.25','0.2','2.1'):
        el('#syncJ3').fill(x)
        expect(el('#syncPreview')).to_be_disabled()
    el('#syncJ3').fill('-1.2')
    preview()
    expect(el('#syncHold')).to_be_hidden()
    assert not start_count()
    display.offline=False
    display.command(dict(action='live',index=0))
    expect(el('#syncBadge')).to_contain_text('実機上限')
    expect(el('#overlay')).to_be_hidden()
    page.wait_for_function('!state.jog.blocked')
    el('#syncSpeed').select_option('10')
    preview()
    expect(el('#syncHold')).to_be_hidden()
    el('#syncSpeed').select_option('2')
    arm()
    el('#syncHold').dispatch_event('pointerdown',{'buttons':1,'pointerId':4,'isPrimary':True})
    el('#syncHold').evaluate('b=>b.click()')
    page.wait_for_timeout(250)
    assert not start_count()
    page.mouse.down()
    page.wait_for_timeout(750)
    assert display.active
    expect(el('#lesson')).to_be_disabled()
    expect(el('#follow')).to_be_disabled()
    page.mouse.up()
    expect(el('#syncResult')).to_contain_text('停止済み')
    assert not display.active and start_count()==1
    expect(el('#syncPlot polyline')).to_have_count(2)
    with page.expect_download() as download:
        el('#syncLog').click()
    assert download.value.suggested_filename.startswith('d1-sync-')
    assert json.loads(download.value.path().read_text())==dict(mock=True)
    keeps=[d['number'] for d in display.sync_calls if d['action']=='sync_keep']
    assert len(keeps)>=4 and keeps==list(range(1,len(keeps)+1)),keeps
    intervals=[(y-x)*1000 for x,y in zip(display.keep_times,display.keep_times[1:])]
    assert 70<=statistics.median(intervals)<140,intervals
    print('sync_keep median %.1f ms'%statistics.median(intervals))
    display.start_delay=.23
    arm()
    page.mouse.down()
    page.wait_for_timeout(40)
    page.mouse.up()
    page.wait_for_timeout(480)
    assert not display.active and len(display.keep_times)==len(keeps)
    assert any(x=={'action':'sync_stop'} for x in display.sync_calls)
    assert display.sync_calls[-1]=={'action':'sync_stop','token':'run'}
    display.start_delay=0
    for event in ('Escape','blur','stale'):
        arm()
        page.mouse.down()
        page.wait_for_timeout(330)
        assert display.active
        if event=='Escape': page.keyboard.press('Escape')
        if event=='blur': page.evaluate("window.dispatchEvent(new Event('blur'))")
        if event=='stale': display.frame_age_ms=750
        page.wait_for_timeout(350)
        assert not display.active,event
        page.mouse.up()
        display.frame_age_ms=0
        page.wait_for_timeout(300)
        assert not display.active
    assert not display.sent and not display.startup_calls


if __name__ == '__main__':
    display = MockDisplay()
    errors=[]
    with ThreadingHTTPServer(('127.0.0.1',0),handler_for(load_config(),arm=display)) as server, sync_playwright() as pw:
        threading.Thread(target=server.serve_forever,daemon=True).start()
        browser=pw.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page(viewport={'width':1440,'height':960})
        page.on('pageerror',lambda e: errors.append(str(e)))
        page.set_default_timeout(4000)
        try:
            page.goto('http://127.0.0.1:%d/arm'%server.server_port)
            expect(page.locator('#syncPanel')).to_be_hidden()
            exercise(page,display)
            other=SyncDisplay()
            with ThreadingHTTPServer(('127.0.0.1',0),handler_for(load_config(),arm=other)) as sync_server:
                threading.Thread(target=sync_server.serve_forever,daemon=True).start()
                try:
                    page.goto('http://127.0.0.1:%d/arm'%sync_server.server_port)
                    exercise_sync(page,other)
                finally:
                    sync_server.shutdown()
            folded=FoldDisplay()
            with ThreadingHTTPServer(('127.0.0.1',0),handler_for(load_config(),arm=folded)) as fold_server:
                threading.Thread(target=fold_server.serve_forever,daemon=True).start()
                try:
                    page.goto('http://127.0.0.1:%d/arm'%fold_server.server_port)
                    exercise_fold(page,folded)
                finally:
                    fold_server.shutdown()
            assert not errors,errors
            print('OK: simulated D1 browser controls')
        finally:
            browser.close()
            server.shutdown()
