"""Offline browser integration. No real device connections or servo writes."""
from playwright.sync_api import expect
from tests.d1_local_browser import launch


def wrist_rehearsal(page,d):
    el=page.locator
    click=lambda name:el('#'+name).click()
    page.set_default_timeout(6000)
    click('groupTab')
    expect(el('#wristLesson')).to_be_hidden()
    before=len(d.sent),len(d.held),len(d.actions)
    pose=[-134.7,-89.8,37.,14.,115.2,13.,-12.]
    with d.lock:
        d.legs.clear()
        d.q[:]=pose
    expect(el('#reason')).to_contain_text('J4')
    expect(el('#groupGo')).to_be_disabled()
    for name in ['sweep','reach','wrist']:
        el('#programChoices [data-program="'+name+'"]').click()
        expect(el('#wristLesson')).to_be_visible()
        expect(el('#groupGo')).to_be_disabled()
    click('customPath')
    expect(el('#wristLesson')).to_be_hidden()
    click('directPath')
    expect(el('#wristLesson')).to_be_hidden()
    el('#programChoices [data-program="reach"]').click()
    el('#rate').select_option('5')
    expect(el('#wristLesson')).to_be_enabled()
    expect(el('#groupInfo')).to_contain_text('練習モデルのみ')
    expect(el('#groupGo')).to_be_disabled()
    posts=[]
    def record(request):
        if request.method=='POST':
            posts.append((request.url.split('/')[-1],request.post_data_json))
    page.on('request',record)
    try:
        click('wristLesson')
        expect(el('#lesson')).to_have_attribute('aria-pressed','true')
        expect(el('#hardware')).to_be_hidden()
        expect(el('#programStop')).to_be_visible()
        expect(el('#caption')).to_contain_text('実機には送信されません')
        assert posts==[('display',dict(action='wrist_lesson',program='reach',speed=5,pose=pose))],posts
        click('programStop')
        expect(el('#programStop')).to_be_hidden()
        expect(el('#lesson')).to_have_attribute('aria-pressed','true')
        assert all(endpoint=='display' for endpoint,request in posts),posts
    finally:
        page.remove_listener('request',record)
    assert before==(len(d.sent),len(d.held),len(d.actions))
    assert not d.dds.step_sync.called and not d.dds.power_on.called
    print('J4 +115.2° handed off to lesson only, no real program or hold')


def wrist_entry(page,d):
    el=page.locator
    with d.lock:
        d.legs.clear()
        d.q[:]=[-135.3,-89.9,37.,14.,91.5,13.,-12.]
    expect(el('#reason')).to_contain_text('J4')
    expect(el('#returnInside')).to_be_hidden()
    expect(el('#fold')).to_be_enabled()
    el('#groupTab').click()
    expect(el('#groupGo')).to_be_enabled()
    expect(el('#wristLesson')).to_be_hidden()
    el('#groupGo').click()
    expect(el('#groupSteps li').first).to_contain_text('J4を内側')
    assert not d.sent and not d.held
    el('#groupGo').click()
    expect(el('#groupGo')).to_contain_text('停止')
    expect(el('#reason')).to_contain_text('完了',timeout=65000)
    first,hold,next_motion=d.sent[:3]
    assert first[1:3]==hold[1:3]==(4,89.8) and hold[3]==525
    assert hold[0]-first[0]>1. and next_motion[0]-hold[0]>1.7
    assert next_motion[1]==4 and next_motion[2]<89.8
    assert all(abs(q-v)<=.25 for q,v in zip(d.q,[-115.,-55.,37.,14.,0.,13.,-12.]))
    assert not d.dds.step_sync.called and not d.dds.power_on.called
    print('Wrist entry, timed hold, straightening, alignment, preparation and demo completed')


def programs(page,d):
    el=page.locator
    click=lambda name:el('#'+name).click()
    page.set_default_timeout(5000)
    click('groupTab')
    click('customPath')
    fields=el('#groupFields input')
    fields.nth(0).fill('5')
    fields.nth(1).fill('-7')
    click('groupGo')
    expect(el('#groupSteps li').first).to_contain_text('手首')
    expect(el('#groupSteps li').last).to_contain_text('カスタム')
    assert not d.sent and not d.held
    click('groupEdit')
    el('#programChoices [data-program="wrist"]').click()
    click('groupGo')
    expect(el('#groupGo')).to_contain_text('実機を動かす')
    el('#rate').select_option('5')
    expect(el('#groupSteps')).to_be_hidden()
    el('#rate').select_option('10')
    click('groupGo')
    expect(el('#groupGo')).to_contain_text('実機を動かす')
    click('jog')
    click('groupTab')
    expect(el('#groupGo')).to_contain_text('動作順')
    assert not d.sent and not d.held
    print('Changing speed, editing or switching tabs invalidated program preview')

    click('lesson')
    expect(el('#lessonChoices button')).to_have_count(3)
    for name in ['sweep','reach','wrist']:
        el('#lessonChoices [data-program="'+name+'"]').click()
        expect(el('#programStop')).to_be_visible()
        expect(el('#view')).to_contain_text('練習')
        click('programStop')
        expect(el('#programStop')).to_be_hidden()
    assert not d.sent and not d.held
    print('Practice programs started and stopped using display only')
    click('groupTab')
    expect(el('#groupGo')).to_be_enabled()
    for name,a,b in [('sweep',0,5),('reach',1,2),('wrist',3,5)]:
        el('#programChoices [data-program="'+name+'"]').click()
        start=len(d.sent),len(d.held)
        click('groupGo')
        expect(el('#groupGo')).to_contain_text('実機を動かす')
        if name=='sweep':
            expect(el('#groupSteps li').first).to_contain_text('手首')
            expect(el('#groupSteps li').nth(1)).to_contain_text('肘')
            expect(el('#groupSteps li').nth(2)).to_contain_text('肩')
        expect(el('#groupSteps li').last).to_contain_text('戻す')
        assert start==(len(d.sent),len(d.held))
        click('groupGo')
        expect(el('#groupPhase')).to_contain_text('1 /')
        expect(el('#groupSafety')).to_contain_text('保持')
        expect(el('#groupGo')).to_contain_text('停止')
        expect(el('#reason')).to_contain_text('完了',timeout=45000)
        axes={i for _,i,_,_ in d.sent[start[0]:]}
        assert axes==({a,b,4,2,1} if name=='sweep' else {a,b}),axes
        assert len(d.held)>start[1]
        assert all(abs(q-v)<=.25 for q,v in zip(d.q,[-1.,-55.,35.,5.,0.,0.,-13.5])),d.q
        print(name,'completed, returned to prepared pose',d.q)

    click('groupGo')
    expect(el('#groupGo')).to_contain_text('実機を動かす')
    start=len(d.sent)
    click('groupGo')
    expect(el('#groupSafety')).to_contain_text('保持')
    page.keyboard.press('Escape')
    page.wait_for_timeout(250)
    stopped=len(d.held)
    page.wait_for_timeout(1500)
    assert len(d.held)==stopped and len(d.sent)==start and d.ch.local is None
    assert not d.dds.step_sync.called and not d.dds.power_on.called
    assert not any(i==6 for _,i,_,_ in d.held+d.sent)
    print('Escape aborted program at hold preamble with no subsequent motion')
    wrist_rehearsal(page,d)


if __name__=='__main__':
    launch(programs)
    launch(wrist_entry)
