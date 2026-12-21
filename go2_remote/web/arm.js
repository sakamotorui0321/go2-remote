'use strict';
const $ = id => document.getElementById(id);
const joints = [
  ['台座の旋回', '台座を左右に回します。肩から先が一緒に動き、手先が水平に弧を描きます。'],
  ['肩の曲げ伸ばし', '長いリンクが根元から傾きます。手先の高さと前後位置が大きく変わります。'],
  ['肘の曲げ伸ばし', '肩の角度を保ちながら肘を曲げ、手先を近づけたり遠ざけたりします。'],
  ['前腕の回転', '前腕の軸まわりに手首を回します。曲がった手首の先が描く軌跡に注目してください。'],
  ['手首の曲げ', '手首から先を傾けます。対象物に爪を近づける角度を調整する関節です。'],
  ['手首のひねり', '手首の軸を中心に爪を回転させます。つかむ物の向きに合わせる動きです。'],
  ['爪の開閉', '左右の爪が反対方向に動きます。数値はモデルでの左右の移動量の合計で、実機の開口幅とは異なります。']
];
let state, editing = false, revision = 0, pending = Promise.resolve(), imageUrl;
let physical=true, joint=5, busy=false, epoch=0, switching=false, folding=false;
const PULSE_MS=125, IMAGE_MS=80, MAX_IMAGE_MS=650, MAX_STATE_MS=400;
let stateAt=null, lastFrame=null, frameEpoch=0, frameIssue='';
const rows = joints.map(([name], i) => {
  const b = document.createElement('button');
  b.className = 'row';
  b.innerHTML = '<b>J'+i+'</b><span>'+name+'</span><span class="track"><i></i></span><output>—</output>';
  b.onclick = () => {
    if(singleUnavailable() || folding || physical && operation==='group') return;
    if (!physical) {joint=i;return send('select', i);}
    if(busy || switching || motion || activationRun) return;
    lockJog();
    message='';
    joint=i;
    operation='angle';
    render(state);
  };
  $('rows').appendChild(b);
  return b;
});
function render(s) {
  if(state && (state.view_epoch!==s.view_epoch || state.j6?.session!==s.j6?.session)){
    folding=false; lockJog(); clearFrame();
  }else if(!motion && state?.local?.active && !s.local?.active && s.local?.result?.includes('残差')){
    // The viewer can also be observing a motion started by another client.
    message=motionResult(s.local.result);
  }
  state = s;
  const live = s.mode === 'live';
  if(live!==physical){folding=false;lockJog(); clearFrame(); physical=live;operation='angle';}
  const group=physical && operation==='group';
  document.body.classList.toggle('groupView',group);
  const k = physical ? (folding && !motion && !busy && !waitingSeq ? foldPlan(s)?.axis : joint) : s.selected;
  document.body.classList.toggle('physical', physical);
  const offline=s.runtime?.offline===true;
  const observe=s.runtime?.observe_only===true;
  const j6=s.j6;
  $('j6Report').hidden=offline || !live || !j6;
  $('motionLog').hidden=!s.local?.has_log || !live;
  renderSync(s);
  const multi=syncActive();
  const edges=s.sync?.edges || [], trial=s.sync?.lesson_target;
  $('edgePanel').hidden=!!s.local || !live || !edges.length || !s.angles;
  $('startLesson').hidden=observe;
  $('startLesson').disabled=observe || !trial || multi || singleBusy() || !s.ready;
  if(!$('edgePanel').hidden){
    $('edgeAngles').textContent=edges.map(i=>'J'+i+'　実測 '+format(s.angles[i])+
      '　開始範囲 ±'+(s.jog.limits[i]-.5)+'°'+(trial?'　モデル '+format(trial[i]):'')).join('\n');
  }
  $('jog').disabled=offline || multi || group && singleBusy();
  $('groupTab').hidden=offline || observe || !s.local;
  $('groupTab').disabled=multi || singleBusy();
  if(!group) $('wristLesson').disabled=$('wristLesson').hidden=true;
  $('lesson').disabled=multi;
  $('tools').inert=$('hardware').inert=$('canvas').inert=multi;
  $('tryReal').hidden=offline || observe;
  $('status').textContent = offline?'オフライン練習':s.fresh ? '接続中　'+s.age+' ms' : '実機未接続';
  $('status').classList.toggle('ok', s.fresh);
  document.body.classList.add('selecting');
  $('jog').setAttribute('aria-pressed', physical && !group);
  $('groupTab').setAttribute('aria-pressed', group);
  $('cancel').hidden=!physical && !multi;
  $('tryReal').disabled=s.selected===6 || s.running || !s.fresh || !s.ready;
  $('tryReal').textContent=s.selected===6?'J6 は練習専用です':s.running?'再生を止めてから実機で試す':
    !s.fresh?'実機未接続':'J'+k+' を実機で試す →';
  $('hardware').hidden = !physical || observe;
  $('diagnostics').hidden=!live;
  $('foldExample').hidden=!s.fold_target;
  $('foldExample').disabled=s.running || singleUnavailable();
  $('lesson').setAttribute('aria-pressed', !live);
  $('tools').hidden = live;
  $('view').textContent = group?'実機　/　多軸操作':physical ? k==null?'実機　/　折りたたみ':'実機　/　J'+k+' '+joints[k][0] : '練習モデル　/　J'+k;
  $('caption').textContent = live ? s.activation?.verified ? '通信元確認済み' : '受信 '+s.count.toLocaleString()+' 件' : '実機には送信されません';
  $('caption').textContent+=frameFresh()?'　映像 '+Math.round(performance.now()-lastFrame)+' ms':'　映像待ち';
  $('overlay').hidden = s.ready && (!live || s.fresh) && frameFresh();
  $('overlay').textContent = live && !s.fresh ? '実機の関節データを待っています\n未接続でも関節チュートリアルを試せます' : s.view_wait || frameIssue || 'RViz2 の映像を待っています…';
  $('source').textContent = live ? 'J6 爪　'+(s.angles?format(s.angles[6]):'—')+'（表示のみ）' : '練習モデル';
  $('jointTitle').textContent = group?'各軸の実測値':folding ? '現在の角度' : '関節を選択';
  rows.forEach((b,i) => {
    const v = live ? s.angles?.[i] : s.pose[i], jaw = !live && i===6;
    b.disabled = group || singleUnavailable() || folding || s.demo_remaining>0 || live && (i===6 || busy || !!motion || !!activationRun);
    b.classList.toggle('active',group?s.local?.program?.axes?.includes(i)===true:k===i);
    b.classList.toggle('beyond',group && i<6 && v!=null && Math.abs(v)>s.jog?.limits?.[i]);
    b.setAttribute('aria-pressed', !group && k===i);
    b.querySelector('output').textContent = v == null ? '—' : v.toFixed(1)+(jaw?' mm':'°');
    const mark=b.querySelector('i'), span = [135,90,90,135,90,135,90][i];
    mark.hidden=v==null;
    mark.style.left=Math.min(100,Math.max(0,jaw?v/60*100:50+50*v/span))+'%';
  });
  showActivation(s);
  $('fold').hidden=group || !live || observe || !s.fold_target;
  $('fold').disabled=singleBusy() || singleUnavailable() || !$('startup').hidden ||
    (!folding && Math.abs(s.angles?.[4])>90 && !inwardPlan(s,4));
  if (physical) renderJog(s);
  $('lessonPrograms').hidden=live || !(s.runtime?.revision>=10);
  if (!live) {
    const unavailable=s.running || singleUnavailable() || switching || programStarting;
    for(const b of $('lessonChoices').children) b.disabled=unavailable;
    $('programSpeed').disabled=unavailable;
    $('programStop').hidden=!s.running || !s.rehearsing;
    if(!$('programStop').hidden) $('programStop').textContent='■ 練習を停止　残り '+Math.ceil(s.demo_remaining)+' 秒';
    const slider = $('value'), unit = k===6?' mm':'°';
    $('description').textContent = joints[k][1];
    const speed=$('speed'), supported=!!s.lesson_min;
    slider.min=supported?s.lesson_min[k]:s.base[k]-s.amplitude[k];
    slider.max=supported?s.lesson_max[k]:s.base[k]+s.amplitude[k];
    $('lessonJoint').textContent='J'+k+'　'+joints[k][0];
    $('lessonActual').textContent=s.pose[k].toFixed(1)+unit;
    for(const option of speed.options){
      const label=option.value+unit+'/秒';
      if(option.textContent!==label) option.textContent=label;
    }
    if(s.running && supported) speed.value=s.lesson_speed;
    speed.disabled=$('all').disabled=s.running || !supported;
    slider.disabled=s.running;
    if (!editing) slider.value=s.pose[k];
    $('min').textContent=slider.min+unit;
    $('max').textContent=slider.max+unit;
    $('play').disabled=!supported && !s.running;
    $('play').textContent=s.running?'■ 再生停止':'▶ J'+k+' を端から端まで';
    $('demo').hidden=s.demo_remaining===undefined;
    $('demo').disabled=s.running;
    $('parkedExample').hidden=s.preparing===undefined;
    $('parkedExample').disabled=s.running;
    if(s.rehearsing){
      $('view').textContent=s.preparing?'開始姿勢の練習　/　モデルのみ':'多軸同期の練習　/　表示専用';
      if(s.preparing) $('description').textContent='実測を参考にモデルだけを1軸ずつ動かします。上限 2°/秒。実機への送信はありません。';
      $('lessonProgress').textContent='残り '+s.demo_remaining.toFixed(1)+' 秒';
      return;
    }
    if(s.demo_remaining>0){
      $('view').textContent='展示デモ　/　表示専用';
      $('lessonProgress').textContent='滑らかに加減速　残り '+Math.ceil(s.demo_remaining)+'秒';
      $('description').textContent='腕を伸ばし、爪を閉じて反対側へ運び、初期姿勢に戻ります。';
      return;
    }
    const seconds=(slider.max-(s.running?s.pose[k]:slider.min))/Number(speed.value);
    $('lessonProgress').textContent=!supported?'練習の更新にはアーム用サーバーを再起動してください':
      (s.running?(s.sequence?'全軸 '+(k+1)+'/7　':'')+'この軸の残り ':'最小 → 最大　片道 ')+Math.ceil(seconds)+'秒';
  }
}
function send(action, index, value) {
  if(syncActive()) return;
  revision++;
  pending = pending.then(async () => {
    if(syncActive()) return;
    const r = await fetch('/api/arm/display',{method:'POST', headers:{'Content-Type':'application/json','X-Go2-Control':'1'},
      body:JSON.stringify({action,index,value}),signal:AbortSignal.timeout(2000)});
    if (!r.ok) throw Error();
    const data=await r.json();
    if(!switching) render(data);
    $('error').textContent='';
  }).catch(()=>{$('error').textContent='表示を変更できません。接続を確認してください。';});
}
async function changeMode(mode, tab='angle') {
  if(switching || syncActive()) return;
  folding=false;
  $('advanced').open=false;
  panel.open=false;
  if(motion || busy) lockJog();
  if(busy) return;
  if(!state) return;
  let index=state.mode==='lesson' ? state.selected : joint;
  if(mode==='jog' && index===6) index=5;
  switching=true;
  revision++;
  clearTimeout(deferred);
  editing=false;
  deferred=null;
  lockJog();
  clearFrame();
  try {
    await pending;
    const result=await post('display',{action:mode==='lesson'?'select':mode==='start_lesson'?'start_lesson':'live',index});
    physical=mode==='jog' && result.mode==='live';
    operation=physical ? tab : 'angle';
    message='';
    joint=index;
    render(result);
    $('error').textContent='';
  }catch{
    $('error').textContent='表示の切り替えに失敗しました。接続を確認してください。';
  }finally{
    switching=false;
    revision++;
  }
}
$('lesson').onclick=()=>changeMode('lesson');
$('startLesson').onclick=()=>{if(physical && !$('startLesson').disabled) changeMode('start_lesson');};
function openLiveTab(tab){
  if(!state || syncActive() || singleBusy()) return;
  if(!physical) return changeMode('jog',tab);
  if(tab==='group' && (!state.local || operation==='group') || tab==='angle' && operation!=='group') return;
  folding=false;
  $('advanced').open=panel.open=false;
  lockJog();
  operation=tab;
  message=$('error').textContent='';
  render(state);
}
$('jog').onclick=$('tryReal').onclick=()=>openLiveTab('angle');
$('groupTab').onclick=()=>openLiveTab('group');
$('play').onclick=()=>send(state.running?'stop':'play',state.selected,Number($('speed').value));
$('speed').onchange=()=>render(state);
$('reset').onclick=()=>send('reset');
$('foldExample').onclick=()=>{if(!physical && !state.running) send('fold_example');};
$('parkedExample').onclick=()=>{if(!physical && !state.running) send('parked_example');};
$('demo').onclick=()=>{if(!physical && !state.running) send('demo',state.selected,Number($('speed').value));};
$('all').onclick=()=>send('all',0,Number($('speed').value));
document.querySelectorAll('[data-view]').forEach(b=>{b.onclick=()=>send(b.dataset.view);});
let deferred;
$('value').oninput=e=>{
  editing=true;
  if(!deferred) deferred=setTimeout(()=>{
    deferred=null;
    if(editing) send('set',state.selected,Number($('value').value));
  },70);
};
$('value').onchange=e=>{editing=false;send('set',state.selected,Number(e.target.value));};
document.addEventListener('keydown', e=>{
  if(e.repeat && (e.key==='Enter' || e.key===' ') && physical) e.preventDefault();
  if(e.key==='Escape'){
    if(physical || syncActive()) stopByUser();
    if(state?.running) send('stop');
  }
});
function frameFresh(){
  return lastFrame!==null && performance.now()-lastFrame<MAX_IMAGE_MS;
}
function clearFrame(reason=''){
  frameEpoch++;
  lastFrame=null;
  frameIssue=reason;
}
function frameLost(reason){
  clearFrame(reason);
  if(physical && !motion?.local){
    if(motion || activationRun) $('error').textContent='送信停止　'+reason;
    lockJog('画面の更新遅れ');
  }
  $('overlay').hidden=false;
  $('overlay').textContent=reason;
}
// One image in flight. Count capture, request and decode time against the
// freshness window. Discard a late image from a previous mode or connection.
async function imageTick(){
  const ticket=frameEpoch, started=performance.now();
  let url;
  try{
    if(document.hidden || switching || stateAt===null || !state?.ready ||
        (physical && !state.fresh)) return;
    const frame=await fetch('/api/arm/frame',{signal:AbortSignal.timeout(MAX_IMAGE_MS)});
    const age=Number(frame.headers.get('X-D1-Frame-Age-Ms') ?? 0);
    if(!frame.ok || !Number.isFinite(age) || age<0) throw Error();
    url=URL.createObjectURL(await frame.blob());
    const image=new Image();
    image.src=url;
    await image.decode();
    if(ticket!==frameEpoch || switching || document.hidden) return;
    if(performance.now()-started+age>=MAX_IMAGE_MS) throw Error();
    if(lastFrame!==null && !frameFresh()) frameLost('映像の更新が遅れました');
    const old=imageUrl;
    $('rviz').src=imageUrl=url;
    url=null;
    lastFrame=started-age;
    frameIssue='';
    if(old) URL.revokeObjectURL(old);
  }catch{
    if(ticket===frameEpoch) frameLost('映像の更新を確認できません');
  }finally{
    if(url) URL.revokeObjectURL(url);
    setTimeout(imageTick,document.hidden?700:Math.max(25,IMAGE_MS-(performance.now()-started)));
  }
}
// New state per pulse. A slow image may be reused only within MAX_IMAGE_MS.
// Never overlap state requests or drain delayed pulses in a burst.
async function tick(){
  const rev=revision;
  const started=performance.now();
  try {
    const r=await fetch('/api/arm',{signal:AbortSignal.timeout(MAX_STATE_MS)});
    if(!r.ok) throw Error();
    const s=await r.json();
    if(rev!==revision || switching) return;
    if(performance.now()-started>=MAX_STATE_MS) throw Error();
    stateAt=started;
    if(!state && !s.runtime?.offline && s.mode==='lesson' && !s.running){
      state=s;
      await changeMode('jog');
      return;
    }
    if(!s.ready || (s.mode==='live' && !s.fresh)) clearFrame();
    else if(lastFrame!==null && !frameFresh()) frameLost('映像の更新が遅れました');
    render(s);
    if(run) keepSync();
    if(physical && motion) advance();
    if(physical && activationRun) advanceActivation();
  } catch {
    if(rev!==revision || switching) return;
    stateAt=null;
    clearFrame();
    if(physical) lockJog('通信エラー');
    $('overlay').hidden=false;
    $('overlay').textContent='RViz2 との接続が切れました。再接続中…';
    $('status').textContent='切断';
    $('status').classList.remove('ok');
    if(physical) {
      $('source').textContent='J6 爪　—';
      $('motorState').textContent='通信待ち';
      $('actual').textContent='現在 —';
    }
    rows.forEach(b=>{b.querySelector('output').textContent='—';b.querySelector('i').hidden=true;});
  } finally {
    const interval=run ? Math.max(80,90-(performance.now()-started)) :
      motion || activationRun ? Math.max(105,PULSE_MS-(performance.now()-started)) : 95;
    setTimeout(tick, document.hidden ? 700 : interval);
  }
}
const post = async (path, data, timeout=1500) => {
  const response=await fetch('/api/arm/'+path,{method:'POST',
    headers:{'Content-Type':'application/json','X-Go2-Control':'1'},
    body:JSON.stringify(data),signal:AbortSignal.timeout(timeout)});
  const result=await response.json();
  if(!response.ok) throw Error(result.error || '操作できません');
  return result;
};
// A restart only verifies identity. Activation needs an explicit confirmation.
const activate=$('activate');
let activationRun=null, confirmUntil=0;
function endActivation(){
  activationRun=null;
  confirmUntil=0;
  $('confirmPanel').hidden=true;
  activate.hidden=false;
}
function showActivation(s){
  const motor=$('motorState');
  motor.textContent=physical?'確認中':'モデルのみ';
  motor.classList.remove('on');
  if(s.runtime?.observe_only){motor.textContent='観測専用';endActivation(); $('startup').hidden=true; return;}
  const a=s.activation, flags=s.jog?.flags?.join('');
  const active=a?.verified && flags==='110' && ['enabled','idle'].includes(a.status);
  if(physical && active){
    motor.textContent='モーター有効';
    motor.classList.add('on');
  }
  $('startup').hidden=!physical || !a || active;
  if(!physical || !a || active){endActivation();return;}
  folding=false;
  if(a.blocked){
    endActivation();
    activate.hidden=activate.disabled=true;
    $('startupStatus').textContent='有効化を保留　'+a.blocked;
    return;
  }
  const valid=!singleUnavailable() && viewReady(s) && a.verified && s.age<250 && !busy && !motion && !s.jog.unlocked;
  const available=(a.status==='idle' && flags==='000') || (a.status==='powered' && flags==='100');
  if(!valid || ['failed','interrupted'].includes(a.status) ||
      (confirmUntil && (!available || performance.now()>confirmUntil))) endActivation();
  $('confirmPanel').hidden=!confirmUntil;
  activate.hidden=!!confirmUntil || !available;
  activate.disabled=!valid || !!activationRun || !available;
  activate.textContent=activationRun?'有効化しています…':'モーターを有効にする';
  const lost=a.status==='interrupted' || a.status==='failed';
  motor.textContent=available?'未有効':lost?'操作保留':'確認中';
  $('startupStatus').textContent=!a.verified?'通信元を照合中':
    !flags?'モーター状態を受信中':
    s.jog.blocked==='モーター異常を検出'?'モーター異常・操作停止':
    a.status==='interrupted' && flags==='110'?'通信復旧後の静止を確認中':
    lost && flags==='110'?'実機は有効です。静止を確認し、PCのアーム用アプリだけ再起動してください':
    flags==='100' && (lost || a.status==='idle')?'通電済み・有効化未完了。再試行には安全確保後にGo2・D1の再起動が必要です':
    lost?'有効化未確認。静止を確認し、PCのアーム用アプリを再起動してください':
    a.status==='pending'?'D1の応答待ち':
    available?'':'モーター状態を確認中';
}
activate.onclick=e=>{
  if(singleUnavailable() || !e.isTrusted || activate.disabled || activationRun || !viewReady(state)) return;
  confirmUntil=performance.now()+15000;
  showActivation(state);
};
$('back').onclick=endActivation;
$('accept').onclick=e=>{
  const now=performance.now();
  if(singleUnavailable() || !e.isTrusted || e.detail>1 || !confirmUntil || now>confirmUntil || activationRun ||
    !viewReady(state) || !state.activation?.verified || busy || motion) return;
  confirmUntil=0;
  activationRun={start:now,poll:now,pose:state.angles.slice(),
    powered:state.activation.status==='powered',sent:false,pending:false};
  $('error').textContent='';
  showActivation(state);
};
async function advanceActivation(){
  const h=activationRun, a=state.activation, now=performance.now();
  if(!h) return;
  if(singleUnavailable() || !viewReady(state) || !a?.verified ||
     now-h.poll>=MAX_STATE_MS || now-h.start>9500 || h.pose.some((v,i)=>Math.abs(v-state.angles[i])>.25)){
    endActivation(); return;
  }
  h.poll=now;
  if(h.pending || now-h.start<350) return;
  const power=!h.powered && !h.sent && a.status==='idle';
  const enable=(h.powered || (h.seq===a.seq && now-h.powerAt>=2250)) &&
    a.status==='powered' && a.received && a.executed && a.sent;
  if(!power && !enable) return;
  h.pending=true;
  h.sent=true;
  try{
    const ack=await post('jog',{action:power?'power':'enable',sample:state.count,pose:h.pose,confirmed:true});
    h.seq=ack.seq;
    h.powerAt=performance.now();
    if(!power && activationRun===h) endActivation();
  }catch(e){
    endActivation();
    $('error').textContent='有効化を中断しました。'+e.message;
  }finally{ h.pending=false; }
}
const nudge=$('nudge'), follow=$('follow');
const roundAngle=a=>Math.round(a*10)/10;
const format=a=>roundAngle(a).toFixed(1)+'°';
const transient=['次の操作までお待ちください','前回の動作を確認中','アームの静止待ち'];
let goal=null, motion=null, waitingSeq=null, message='', operation='angle';
function motionResult(note){
  return note.replace(/^目標付近で停止　残差 /,'残差ありで停止　');
}
function stopMotion(note='',cause='画面の状態変化'){
  epoch++;
  if(motion?.token) post('jog',{action:motion.local?'local_stop':'end',token:motion.token,cause}).catch(()=>{});
  if(motion?.local){goal=null;groupDraft=null;}
  motion=null;
  message=motionResult(note);
  document.body.classList.remove('running');
  if(physical) $('reason').textContent=message || '送信停止';
}
function stopByUser(){
  if(!run && state?.sync?.active) requestStop();
  if(!motion && physical && state?.jog?.following) {
    post('jog',{action:'cancel'}).catch(()=>{$('error').textContent='送信停止を確認できません';});
  }
  lockJog('手動停止');
  if(state && physical) render(state);
}
function lockJog(cause){
  groupRequest=null;
  groupDraft=null;
  foldCheck=null;
  if(run) stopSync('送信停止');
  if(planRequest || plan?.ticket) clearPlan('再確認してください');
  endActivation();
  stopMotion('送信停止',typeof cause==='string'?cause:'画面の切替');
  goal=null;
  for(const id of ['nudge','follow','minus','plus','returnInside','foldNext']) $(id).disabled=true;
}
function viewReady(s){
  const visual=motion?.local && motion.token ? s?.local?.available : s?.ready && frameFresh();
  return physical && !switching && s?.mode==='live' && visual && s.fresh &&
    s.angles && s.jog && stateAt!==null && performance.now()-stateAt<MAX_STATE_MS &&
    document.hasFocus() && !document.hidden;
}
function ready(s){
  return !singleUnavailable() && viewReady(s) && !s.runtime?.observe_only &&
    !activationRun && $('startup').hidden && !busy && !waitingSeq && !s.jog.blocked && !s.jog.unlocked;
}
// Keep every requested endpoint within the configured limit, including recovery.
function inward(a,limit){
  if(Math.abs(a)<=limit) return null;
  const steps=[.5,1,2];
  const d=steps.find(d=>Math.abs(roundAngle(a))-d<=limit-.25) ??
          steps.find(d=>Math.abs(roundAngle(a))-d<=limit);
  return d ? -Math.sign(a)*d : null;
}
const localInward=s=>s.runtime?.revision>=12 || s.local?.inward!==undefined;
function inwardPlan(s,axis){
  const a=s.angles?.[axis], limit=s.jog?.limits?.[axis];
  if(!Number.isFinite(a) || !Number.isFinite(limit) || Math.abs(a)<=limit ||
     (axis!==4 && Math.abs(s.angles[4])>90)) return null;
  if(localInward(s)){
    const end=s.local?.inward?.[axis];
    if(!s.local?.available || !Number.isFinite(end) || end!==roundAngle(end) ||
       Math.abs(end)>limit || Math.abs(a-end)>3.50001) return null;
    return {axis,end,delta:roundAngle(end-a),local:true};
  }
  const delta=axis===4?null:inward(a,limit);
  return delta?{axis,end:roundAngle(a+delta),delta}:null;
}
function inwardLabel(p){
  return 'J'+p.axis+' を内側へ1回戻す　'+(p.delta>0?'+':'')+format(p.delta)+' → '+format(p.end);
}
function startInward(p,e){
  if(!p.local) return jog(p.delta,e);
  const origin=state.angles.slice(), target=origin.slice(0,6).map(roundAngle);
  target[p.axis]=p.end;
  startLocal({kind:'inward',joint:p.axis,speed:2},target,origin);
}
// A preview never starts motion. Each deliberate click can request just
// one guarded single-axis move. No command queue, J6 or automatic retry.
const foldCells=rows.slice(0,6).map((_,i)=>{
  const cell=document.createElement('div');
  cell.innerHTML='<b>J'+i+'</b><span></span>';
  $('foldAngles').appendChild(cell);
  return cell;
});
function foldPlan(s){
  const q=s.angles, target=s.fold_target, limits=s.jog?.limits;
  if(!q || !limits || !Array.isArray(target) || target.length!==6 || !s.runtime?.timing_verified ||
     target.some((x,i)=>!Number.isFinite(x) || Math.abs(x)>limits[i]-1 || !Number.isFinite(q[i]))) return null;
  const outside=target.map((x,i)=>Math.abs(q[i])>limits[i]);
  const done=target.map((x,i)=>!outside[i] && Math.abs(q[i]-x)<=.65);
  // Only the wrist may return first when J4 is outside. Otherwise give
  // the elbow clearance before the remaining fold movements.
  const edge=outside[4]?4:outside[2]?2:outside.findIndex(Boolean);
  const axis=edge>=0?edge:q[2]>target[2]+.65?2:[4,3,5,2,1,0].find(i=>!done[i]);
  if(edge<0) return {target,done,axis,end:target[axis]};
  const plan=inwardPlan(s,axis);
  return {target,done,axis,...plan,blocked:!plan};
}
let foldCheck=null;
function sameFold(s,p,c){
  return !!(c && p && c.session===s.j6?.session && c.axis===p.axis &&
    c.target===p.end && Array.isArray(c.origin) && c.origin.length===6 &&
    c.origin.every((v,i)=>Number.isFinite(v) && Math.abs(v-s.angles[i])<.25));
}
function currentFold(s,p){
  return sameFold(s,p,foldCheck) && performance.now()<foldCheck.until;
}
function checkFold(s,p){
  if(currentFold(s,p)) return;
  const ticket=foldCheck={session:s.j6?.session,axis:p.axis,target:p.end,
    origin:s.angles.slice(0,6),until:performance.now()+10000};
  post('display',{action:'fold_preview',index:p.axis,value:p.end},9000).then(r=>{
    if(foldCheck!==ticket) return;
    if(!sameFold(s,p,r)){foldCheck=null;return;}
    foldCheck={...r,until:ticket.until,clear:r.clear===true && r.reason===''};
    if(!foldCheck.clear && !foldCheck.reason) foldCheck.reason='干渉を確認できません';
  }).catch(e=>{
    if(foldCheck===ticket) ticket.reason=e.message || '干渉を確認できません';
  });
}
function renderFold(s){
  const p=foldPlan(s), b=$('foldNext'), moving=!!motion;
  const i=p?.axis, count=p?.done.filter(Boolean).length;
  const waiting=busy || waitingSeq || s.jog.following || s.jog.unlocked;
  const done=p && i===undefined && !moving && !waiting && ready(s);
  const inspect=!moving && !waiting && i!==undefined && !p.blocked && ready(s);
  if(inspect) checkFold(s,p);
  else if(!viewReady(s) || moving || waiting) foldCheck=null;
  const checked=inspect && currentFold(s,p) && foldCheck.clear===true;
  const warning=inspect && foldCheck?.reason;
  $('foldStatus').classList.toggle('warn',!!warning);
  $('foldCount').textContent=p?count+' / 6 軸が目標付近':'';
  foldCells.forEach((c,k)=>{
    c.lastChild.textContent=p?format(p.target[k]):'—';
    c.classList.toggle('reached',!!p?.done[k]);
    c.classList.toggle('next',k===(moving?joint:i));
  });
  $('foldStatus').textContent=!p?'実測と制御版の確認待ち':
    moving?'J'+joint+'　'+joints[joint][0]+'　→　'+format(motion.target):
    p.blocked?'J'+i+' が復帰可能な範囲外です':
    done?'折りたたみ姿勢です（各軸 ±0.65° 以内）':
    waiting || i===undefined?'実測を確認中':
    warning || (!checked?'モデルの経路を確認中':
    'J'+i+'　'+joints[i][0]+'　'+format(s.angles[i])+' → '+format(p.end)+(p.local?'　2°/秒':''));
  b.hidden=!!done;
  b.disabled=!moving && (!checked || !s.jog.follow_speed);
  b.classList.toggle('stopping',moving);
  b.textContent=moving?'■ 送信停止':waiting || i===undefined?'確認中…':
    p.blocked || warning?'折りたたみ保留':!checked?'確認中…':p.delta?inwardLabel(p):'J'+i+' を '+format(p.end)+' へ動かす';
  b.dataset.axis=String(i);
  b.dataset.target=String(p?.end);
}
$('fold').onclick=()=>{
  if(!physical || $('fold').disabled || singleBusy() || singleUnavailable()) return;
  folding=!folding;
  foldCheck=null;
  goal=null; message='';
  $('advanced').open=false;
  render(state);
};
$('foldNext').onkeydown=e=>{if(e.repeat) e.preventDefault();};
$('foldNext').onclick=e=>{
  if(!e.isTrusted || !folding) return;
  if(motion) return stopByUser();
  if(e.detail>1 || $('foldNext').disabled || !ready(state) || singleBusy()) return;
  const p=foldPlan(state);
  if(!p || p.blocked || p.axis===undefined || String(p.axis)!==$('foldNext').dataset.axis ||
      String(p.end)!==$('foldNext').dataset.target || !currentFold(state,p) || foldCheck.clear!==true) return;
  foldCheck=null;
  joint=p.axis;
  message='';
  goal=null;
  if(p.delta) return startInward(p,e);
  startFollow(p.end);
};
function renderJog(s){
  const j=s.jog, a=s.angles?.[joint], step=Number($('step').value);
  if(!j){ lockJog(); $('reason').textContent='実機操作に対応したサーバーを起動してください';return; }
  const last=j.last, limit=j.limits[joint];
  if(waitingSeq && !busy){
    if(last?.seq!==waitingSeq || !['目標付近の角度を受信','送信確認待ち','送信済み・反映待ち'].includes(last.result)){
      waitingSeq=null;
      lockJog();
      $('error').textContent='操作結果を確認できません。実機を確認してください。';
    }else if(last.result==='目標付近の角度を受信') waitingSeq=null;
  }
  const outside=a!=null && Math.abs(a)>limit;
  const local=!!s.local?.available;
  const group=operation==='group' && !folding;
  if(motion?.local && motion.token && !s.local?.active && !motion.pending){
    const note=s.local?.result || 'Jetson応答待ち';
    motion.token=null;
    stopMotion(note);
    if(!note.startsWith('目標付近')) $('error').textContent=note;
  }
  const ours=motion && (motion.pending || motion.token) && j.following;
  const returning=motion?.local && motion.path.kind==='inward' && motion.axis===joint;
  const fault=syncActive() || !viewReady(s) || !$('startup').hidden || (outside && !group && !returning) || (j.blocked && !ours && !transient.includes(j.blocked)) ||
    (!busy && j.unlocked);
  if(motion && (fault || (motion.token && !motion.pending && !j.following))){
    const why=!s.fresh ? '実測の更新を確認できません' :
      !s.ready || !frameFresh() ? '映像の更新を確認できません' :
      j.stop_reason || (j.blocked!=='追従中' && j.blocked) || '画面の状態変化';
    stopMotion(why);
    $('error').textContent='追従停止　'+why;
  }
  if(!viewReady(s)) goal=null;
  const disabled=!ready(s);
  $('chosen').textContent='J'+joint+'　'+joints[joint][0];
  $('jointHelp').textContent=joints[joint][1];
  $('flags').textContent=j.flags?(s.activation?.verified?'通信元確認済み　':'')+'電源指令 '+j.flags[0]+'　有効 '+j.flags[1]+
    (j.fixed_zero && j.flags[2]===0?'　故障判定なし（この版は0固定）':'　正常フラグ '+j.flags[2]):'モーター状態を受信していません';
  $('comparison').textContent=last?'J'+last.joint+'　'+last.before+'° → 指令 '+last.target+
    '° ／ 実測 '+(s.angles?format(s.angles[last.joint]):'—')+'　'+last.result:'';
  $('lastStop').textContent=j.stop_reason?'前回の追従終了　'+j.stop_reason:'';
  $('actual').textContent=a==null?'—':'現在 '+format(a);
  const idle=!singleUnavailable() && !motion && !busy && !activationRun;
  const inwardMove=!!(returning && motion);
  $('rate').hidden=!local || operation==='step' || (!group && (outside || inwardMove)) ||
    group && program==='direct' && !!Object.keys(s.local.align).length;
  $('rate').disabled=!idle;
  if(group){
    $('chosen').textContent=groupDraft || motion?(presets.find(([id])=>id===program)?.[1] || '多軸の移動量指定'):'多軸デモ・移動量指定';
    $('actual').textContent='';
  }
  $('step').disabled=!idle || outside;
  const canShow=$('startup').hidden;
  $('movement').hidden=(!group && (outside || inwardMove)) || !canShow || folding;
  $('axisTabs').hidden=group;
  $('selectedJoint').hidden=folding || !canShow;
  $('foldPanel').hidden=!folding;
  $('fold').setAttribute('aria-expanded',String(folding));
  $('fold').textContent=folding?'操作に戻る':'折りたたむ';
  if(folding) renderFold(s);
  const wristOutside=Math.abs(s.angles?.[4])>90;
  const back=outside && !group && !folding && !motion?inwardPlan(s,joint):null;
  const inspect=back?.local && canShow && !disabled && !singleBusy();
  if(inspect) checkFold(s,back);
  else if(!folding) foldCheck=null;
  const verified=inspect && currentFold(s,back) && foldCheck.clear===true;
  const recover=$('returnInside');
  recover.hidden=(!back && !inwardMove) || !canShow || folding || group;
  recover.disabled=!inwardMove && (disabled || !back || !idle || (back.local && !verified));
  recover.classList.toggle('stopping',inwardMove);
  recover.textContent=inwardMove?'■ 送信停止':back?inwardLabel(back):'範囲内へ戻す';
  recover.dataset.axis=String(back?.axis);
  recover.dataset.target=String(back?.end);
  $('progress').hidden=!motion || group;
  if(motion && !group && a!=null){
    const distance=Math.abs(motion.expected[joint]-motion.target);
    $('progressBar').value=1-Math.min(1,Math.abs(motion.target-a)/Math.max(.1,distance));
    $('destination').textContent=format(a)+' → '+format(motion.target);
  }
  $('reason').textContent=!canShow?'':!viewReady(s)?'実測値と映像を確認中':
    back?.local?(!inspect?j.blocked || '静止を確認中':foldCheck.reason || (!verified?'モデルの経路を確認中':'2°/秒で分割移動　他軸は範囲内で保持')):
    wristOutside && !group && !folding && !motion?(s.local?.issue || (inwardPlan(s,4)?'先にJ4を選択して内側へ戻してください':'「実機・多軸」でJ4の復帰手順を確認してください')):
    outside && !folding && !group && !motion?
    (back?'現在値が範囲外のため、内側だけ操作できます':'範囲外です。原点を確認してください'):
    motion ? (j.waiting_feedback?'実測の更新待ち　送信を保留中':group?'':holdingText(s) || '移動中　送信停止 または Esc で中断') :
    busy?'送信を確認中':j.blocked || (waitingSeq?'動作を確認中':j.unlocked?'別の操作を確認中':
    message || (!j.follow_speed?'PCのアーム画面を起動し直してください':''));
  for(const key of ['angle','step']){
    $(key+'Tab').setAttribute('aria-pressed',key===operation);
    $(key+'Tab').disabled=!idle;
    $((key==='angle'?'target':key)+'Panel').hidden=key!==operation || (outside && !group);
  }
  $('groupPanel').hidden=!group;
  if(group){renderGroup(s);return;}
  if(a==null || outside || inwardMove || wristOutside || !viewReady(s) || !canShow || (folding && !motion)){
    $('angle').disabled=nudge.disabled=follow.disabled=$('minus').disabled=$('plus').disabled=true;
    return;
  }
  const input=$('angle');
  input.min=nudge.min=-limit;
  input.max=nudge.max=limit;
  $('lower').textContent=-limit+'°';
  $('upper').textContent='+'+limit+'°';
  const target=motion?.target ?? goal ?? roundAngle(a);
  const valid=Number.isFinite(target) && Math.abs(target)<=limit && Math.abs(target-roundAngle(target))<.0001;
  if(valid) nudge.value=target;
  if(document.activeElement!==input && valid) input.value=format(target).slice(0,-1);
  const diff=target-a;
  $('preview').textContent=!valid?'±'+limit+'°の範囲で0.1°単位で入力してください':
    motion?.local && s.local?.velocity?'実測 '+Math.abs(s.local.velocity[joint]).toFixed(1)+'°/秒':
    local ? (goal===null?'':'移動量 '+(diff>0?'+':'')+format(diff)+'　')+'他軸は範囲内で保持':
    goal===null?'速度 '+j.follow_speed+'°/秒':
    '移動量 '+(diff>0?'+':'')+format(diff)+'　速度 '+j.follow_speed+'°/秒';
  input.disabled=nudge.disabled=!idle || !j.follow_speed;
  follow.disabled=!motion && (!j.follow_speed || disabled || !valid || goal===null || Math.abs(diff)<=.16);
  follow.textContent=motion?'■ 送信停止':valid && goal!==null?'J'+joint+' を '+format(target)+' へ動かす':'目標まで動かす';
  follow.classList.toggle('stopping',!!motion);
  for(const d of [-1,1]){
    const b=$(d<0?'minus':'plus'), next=roundAngle(a+d*step);
    b.textContent=(d<0?'−':'＋')+step+'° → '+(Math.abs(next)>limit?'範囲外':format(next));
    b.disabled=!!motion || disabled || Math.abs(next)>limit;
  }
}
// The same three presets are available for practice, through display only.
// A real program requires a fresh path preview and another trusted click.
const presets=[
  ['sweep','左右スイング','M3 16Q12 2 21 16 M3 11V16H8 M16 16H21V11'],
  ['reach','リーチ','M3 20H10 M6 20V16L12 10L17 15L22 5 M17 6L22 5L23 10'],
  ['wrist','手首の回転','M20 10A8 8 0 1 0 18 18 M16 9L20 11L22 7 M12 9V15']
];
let program='sweep',programStarting=false,groupDraft=null,groupRequest=null;
function chooseProgram(name){
  if(!physical || operation!=='group' || singleBusy() || singleUnavailable()) return;
  program=name;
  groupRequest=groupDraft=null;
  message=$('error').textContent='';
  renderJog(state);
}
for(const [name,label,path] of presets){
  for(const practice of [false,true]){
    const b=document.createElement('button');
    b.dataset.program=name;
    b.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+path+'"/></svg>'+label;
    b.onclick=practice?()=>practiceProgram(name):()=>chooseProgram(name);
    $(practice?'lessonChoices':'programChoices').append(b);
  }
}
$('customPath').onclick=()=>chooseProgram('custom');
$('directPath').onclick=()=>chooseProgram('direct');
$('groupEdit').onclick=()=>chooseProgram(program);
$('programStop').onclick=()=>{if(!physical && state.running) send('stop');};
async function practiceProgram(name){
  if(physical || singleBusy() || singleUnavailable() || programStarting) return;
  const speed=Number($('programSpeed').value);
  programStarting=true;
  editing=false;
  clearTimeout(deferred);
  deferred=null;
  revision++;
  render(state);
  try{
    await pending;
    if(physical || switching || state.running) return;
    const s=await post('display',{action:'program_lesson',program:name,speed});
    if(!switching && !physical) render(s);
    $('error').textContent='';
  }catch(e){$('error').textContent=e.message;}
  finally{programStarting=false;revision++;}
}
function canRehearseWrist(s){
  // This is a one-way handoff to the display. Never prepare an arm path.
  return physical && operation==='group' && !folding && !programStarting &&
    !singleBusy() && !singleUnavailable() && !groupRequest && !groupDraft &&
    presets.some(([name])=>name===program) && s?.local?.wrist_rehearsal===true &&
    s.local.available && !s.local.active && !s.runtime?.observe_only && !s.runtime?.offline &&
    s.activation?.verified && $('startup').hidden && viewReady(s) &&
    s.angles.length===7 && s.angles.every(Number.isFinite);
}
$('wristLesson').onclick=async e=>{
  if(!e.isTrusted || e.detail>1 || $('wristLesson').disabled || !canRehearseWrist(state)) return;
  const speed=Number($('rate').value);
  const request={action:'wrist_lesson',program,speed,pose:state.angles.slice()};
  switching=programStarting=true;
  revision++;
  $('wristLesson').disabled=true;
  $('groupGo').disabled=true;
  try{
    const result=await post('display',request,5000);
    if(result.mode!=='lesson') throw Error('練習モデルに切り替えられません');
    $('programSpeed').value=String(speed);
    message=$('error').textContent='';
    render(result);
  }catch(err){$('error').textContent='練習モデルの再生を保留　'+err.message;}
  finally{switching=programStarting=false;revision++;}
};
function holdingText(s){
  const axes=s.local?.holding;
  return axes?.length?(s.local.hold_ready?'保持指令済み　':'保持準備　')+axes.map(i=>'J'+i).join('・'):'';
}
const groupInputs=joints.slice(0,6).map(([name],i)=>{
  const label=document.createElement('label');
  label.textContent='J'+i;
  const input=document.createElement('input');
  Object.assign(input,{type:'number',min:'-15',max:'15',step:'.1',value:'0',autocomplete:'off'});
  input.setAttribute('aria-label','J'+i+' '+name+'の相対移動量');
  input.oninput=()=>{groupRequest=groupDraft=null;message='';renderJog(state);};
  input.onfocus=()=>input.select();
  label.append(input);
  $('groupFields').append(label);
  return input;
});
$('rate').onchange=()=>{groupRequest=groupDraft=null;renderJog(state);};
function groupPath(s){
  const speed=Number($('rate').value);
  const delta=groupInputs.map(b=>b.valueAsNumber);
  if(program==='direct'){
    if(Object.keys(s.local?.align || {}).length) return {kind:'align',speed:2};
    return {kind:'group',speed,delta};
  }
  return {kind:'program',program,speed,...(program==='custom'?{delta}:{})};
}
function groupVelocity(local,h){
  const axes=h.path.kind==='program'?local.program?.axes || []:
    h.targets.map((v,i)=>i).filter(i=>Math.abs(h.targets[i]-h.expected[i])>.1);
  const velocity=local.active && !local.waiting ? local.velocity : null;
  if(axes.length===2){
    return '実測　'+axes.map(i=>{
      const v=velocity?.[i];
      return 'J'+i+' '+(Number.isFinite(v)?(v>0?'+':'')+v.toFixed(1)+'°/秒':'計測待ち');
    }).join('　');
  }
  const rates=axes.map(i=>velocity?.[i]);
  return rates.length && rates.every(Number.isFinite)?
    '実測の最大 '+Math.max(...rates.map(Math.abs)).toFixed(1)+'°/秒':'実測　計測待ち';
}
function stepSummary(target,start){
  return target.map((v,i)=>Math.abs(v-start[i])>.12?'J'+i+' → '+format(v):'').filter(Boolean).join('　');
}
function showProgramSteps(draft){
  const steps=$('groupSteps');
  steps.replaceChildren();
  let from=draft.origin;
  for(const step of draft.steps){
    const li=document.createElement('li');
    const target=document.createElement('span');
    li.textContent=step.label;
    target.textContent=stepSummary(step.target,from);
    target.classList.toggle('multiTarget',target.textContent.includes('　'));
    li.append(target);
    steps.append(li);
    from=step.target;
  }
  steps.scrollTop=0;
}
function renderGroup(s){
  const request=groupPath(s), b=$('groupGo'), aligning=request.kind==='align';
  const limit={2:2,5:6,10:15}[request.speed];
  const prepared=request.kind==='program';
  const invalid=request.delta && (request.delta.filter(x=>x).length<2 ||
    request.delta.some(x=>!Number.isFinite(x) || x!==roundAngle(x) || Math.abs(x)>limit || x && Math.abs(x)<.5));
  if(groupDraft && (!s.angles || performance.now()>=groupDraft.until || !s.local?.available ||
       JSON.stringify(groupDraft.path)!==JSON.stringify(request) ||
       groupDraft.origin.some((v,i)=>Math.abs(v-s.angles[i])>.25))){
    groupDraft=null;
    message='姿勢の変化または期限切れ。再確認してください';
  }
  const draft=groupDraft;
  $('groupEdit').hidden=!draft && !groupRequest;
  $('groupEdit').textContent=groupRequest?'中断':'変更';
  const choiceLocked=singleBusy() || singleUnavailable();
  for(const option of $('programChoices').children){
    option.setAttribute('aria-pressed',program===option.dataset.program);
    option.disabled=choiceLocked;
  }
  for(const name of ['direct','custom']){
    const option=$(name+'Path');
    option.setAttribute('aria-pressed',program===name);
    option.disabled=choiceLocked;
  }
  $('directPath').textContent=Object.keys(s.local?.align || {}).length?'端の角度を補正':'現在角から指定';
  $('groupFields').hidden=!request.delta || !!motion;
  groupInputs.forEach(input=>input.disabled=choiceLocked);
  $('groupSteps').hidden=!prepared || !draft;
  const status=s.local?.program;
  $('groupStatus').hidden=!motion || !prepared;
  if(motion && prepared){
    const progress=$('groupProgress');
    if(status){
      progress.max=status.total;
      progress.value=status.index;
    }else progress.removeAttribute('value');
    $('groupPhase').textContent=status?status.index+' / '+status.total+'　'+status.label:'開始確認中';
  }
  const issue=s.local?.issue || (program==='direct' && Math.abs(s.angles?.[4])>90?'デモまたは初期姿勢から指定でJ4を先に戻します':
    s.local?.wrist_rehearsal===true?'J4の実機復帰は保留中です':
    !s.local?.available?'通信元の照合待ち':'');
  const rehearse=canRehearseWrist(s);
  $('wristLesson').hidden=$('wristLesson').disabled=!rehearse;
  const help=request.delta?'2軸以上　各軸 ±0.5〜'+limit+'°'+(prepared?'　初期姿勢から':'　現在角から'):
    '初期姿勢へ順に移動 → '+presets.find(([id])=>id===program)?.[1];
  $('groupInfo').textContent=motion?groupVelocity(s.local,motion):
    rehearse?'練習モデルのみ　実機への指令はありません':
    !draft && !issue && prepared && Math.abs(s.angles?.[4])>90?'J4を内側へ → 保持確認 → 初期姿勢 → 多軸動作':
    groupRequest?'移動経路を確認中…':
    draft?(prepared?draft.steps.length+' 段階　動作 約'+Math.ceil(draft.duration)+'秒':stepSummary(draft.target,draft.origin))+
      '　設定 '+draft.speed+'°/秒':
    aligning?Object.entries(s.local.align).map(([i,x])=>'J'+i+' '+format(s.angles[i])+' → '+format(x)).join('　'):
    help;
  $('groupSafety').textContent=motion?holdingText(s):issue?($('reason').textContent===issue?'':issue):
    draft?'他軸の保持を含む実機動作。周囲・配線の空きと即時電源断を確認':'動作前に範囲内の他軸に保持指令を送ります';
  b.textContent=motion?'■ 送信停止':groupRequest?'経路を確認中…':
    draft?(aligning?'開始位置を補正する':prepared?'実機を動かす　全'+draft.steps.length+'段階':'選択した軸を動かす'):
    issue?'実機操作を保留':aligning?'補正量を確認':prepared?'動作順を確認':'目標角度を確認';
  b.disabled=!motion && (invalid || issue || groupRequest || !ready(s) || busy);
  b.classList.toggle('stopping',!!motion);
}
$('groupGo').onclick=async e=>{
  if(!e.isTrusted || e.detail>1 || operation!=='group' || folding) return;
  if(motion) return stopByUser();
  if(!ready(state) || $('groupGo').disabled || !state.local?.available || state.local.wrist_rehearsal===true) return;
  const draft=groupDraft;
  renderGroup(state);
  if(draft && draft===groupDraft) return startLocal(draft.path,draft.target,draft.origin);
  if(groupRequest || draft || !ready(state) || $('groupGo').disabled) return;
  const path=groupPath(state), ticket=groupRequest={}, prepared=path.kind==='program';
  message=$('error').textContent='';
  renderJog(state);
  try{
    const result=await post('jog',{action:'local_preview',...path,pose:state.angles.slice()},prepared?30000:8000);
    if(ticket!==groupRequest || !physical || operation!=='group') return;
    const vector=(q,n)=>Array.isArray(q) && q.length===n && q.every(Number.isFinite);
    if(result.kind!==path.kind || result.speed!==path.speed || !vector(result.origin,7) ||
        !vector(result.target,6) || !Number.isFinite(result.duration) || result.duration<=0 ||
        prepared && (result.program!==path.program || !Array.isArray(result.steps) || !result.steps.length ||
          result.steps.some(step=>typeof step.label!=='string' || !vector(step.target,6))))
      throw Error('確認結果が入力と一致しません');
    if(prepared) showProgramSteps(result);
    groupDraft={...result,path,until:performance.now()+(prepared?30000:15000)};
  }catch(e){if(ticket===groupRequest) $('error').textContent=e.message;}
  finally{if(ticket===groupRequest){groupRequest=null;renderJog(state);}}
};
function startLocal(path,target,origin=state.angles.slice()){
  if(!ready(state) || !state.local?.available || motion || !Array.isArray(target)) return;
  const now=performance.now();
  motion={local:true,path,axis:joint,target:target[joint],targets:target,expected:origin.slice(),
    seq:state.jog.last?.seq,start:now,poll:now,deadline:now+8000,number:0};
  document.body.classList.add('running');
  groupDraft=null;
  $('error').textContent='';
  render(state);
}
async function advanceLocal(h){
  h.pending=true;
  try{
    if(!h.token){
      if(!ready(state) || state.jog.last?.seq!==h.seq ||
          h.expected.some((v,i)=>Math.abs(state.angles[i]-v)>.25))
        return stopMotion('姿勢が変わりました');
      const reply=await post('jog',{action:'local_start',confirmed:true,...h.path,
        pose:h.expected,target:h.targets,sample:state.count});
      if(!reply.token || !runningHere(h) || performance.now()-h.poll>300){
        if(reply.token) post('jog',{action:'local_stop',token:reply.token}).catch(()=>{});
        if(motion===h) stopMotion('開始確認の期限切れ');
        return;
      }
      h.token=reply.token;
      h.deadline=performance.now()+1000*(reply.duration*2+6);
      return;
    }
    await post('jog',{action:'local_keep',token:h.token,number:++h.number},350);
  }catch(e){
    if(motion===h){
      stopMotion(e.message);
      if(!e.message.startsWith('目標付近')) $('error').textContent=e.message;
    }
  }finally{h.pending=false;}
}
$('motionLog').onclick=async()=>{
  if(motion || syncActive()) return;
  try{
    const log=await post('jog',{action:'local_log'},5000);
    const link=document.createElement('a');
    link.href=URL.createObjectURL(new Blob([JSON.stringify(log)],{type:'application/json'}));
    link.download='d1-motion-'+Date.now()+'.json';
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),5000);
  }catch(e){$('error').textContent=e.message;}
};
function runningHere(h){
  return motion===h && h.axis===joint && viewReady(state) && performance.now()<h.deadline;
}
// Exactly one request at a time. Stop and mode changes invalidate late replies.
async function advance(){
  const h=motion;
  if(!h || h.pending) return;
  const now=performance.now();
  if(!runningHere(h) || now-h.poll>=MAX_STATE_MS) return stopMotion('追従停止　画面の更新遅れ','画面の更新遅れ');
  h.poll=now;
  if(now-h.start<350) return;
  if(h.local) return advanceLocal(h);
  const goalNow=h.target;
  if(goalNow==null) return;
  h.pending=true;
  try{
    if(!h.token){
      if(!ready(state) || state.jog.last?.seq!==h.seq ||
          state.angles.some((a,i)=>Math.abs(a-h.expected[i])>.3))
        return stopMotion('姿勢が変わったため停止しました');
      const result=await post('jog',{action:'begin',confirmed:true,joint:h.axis});
      if(motion!==h || !runningHere(h) || performance.now()-now>300){
        if(result.token) post('jog',{action:'end',token:result.token,cause:'画面の更新遅れ'}).catch(()=>{});
        if(motion===h) stopMotion('開始応答が遅れたため停止しました');
        return;
      }
      h.token=result.token;
      return;
    }
    const r=await post('jog',{action:'pulse',token:h.token,number:++h.number,
      sample:state.count,goal:goalNow});
    if(motion!==h || !r.arrived) return;
    const near='目標付近で停止（残差あり）';
    const label=r.near_only ? near : '目標付近で完了';
    stopMotion(label+'　目標 '+format(goalNow)+' ／ 実測 '+format(r.measured ?? state.angles[joint]),
      r.near_only ? near : '完了');
  }catch(e){
    if(motion===h){
      lockJog('通信エラー');
      $('error').textContent='追従停止　'+e.message+'。実機の状態を確認してください。';
    }
  }finally{h.pending=false;}
}
async function jog(delta,gesture){
  if(!ready(state) || !delta || !gesture || motion || Math.abs(state.angles?.[4])>90) return;
  const ticket=++epoch, axis=joint, step=Math.abs(delta), sample=state.count;
  const start=state.angles.slice(), limit=state.jog.limits[axis];
  const next=roundAngle(start[axis]+delta);
  if(Math.abs(next)>limit || (Math.abs(start[axis])>limit &&
      delta!==inward(start[axis],limit))) return;
  if(state.local?.available && Math.abs(start[axis])<=limit){
    const target=start.slice(0,6).map(roundAngle);
    target[axis]=next;
    return startLocal({kind:'axis',joint:axis,goal:next,speed:2},target,start);
  }
  if(localInward(state)) return;
  busy=true;
  revision++;
  render(state);
  try {
    const {token}=await post('jog',{action:'prepare',joint:axis,step,confirmed:true});
    if(!token || ticket!==epoch || axis!==joint || !viewReady(state) || state.jog.blocked ||
        start.some((a,i)=>Math.abs(a-state.angles[i])>.3)){
      if(token) await post('jog',{action:'cancel'});
      if(ticket===epoch) stopMotion('目標または実機の状態が変わったため停止しました');
      return;
    }
    const result=await post('jog',{action:'step',joint:axis,step,token,direction:Math.sign(delta),sample});
    waitingSeq=result.seq;
    $('error').textContent='';
  }catch(e){
    lockJog();
    $('error').textContent='実機操作　'+e.message+'。再送せず、実機の状態を確認してください。';
  }finally{
    revision++;
    busy=false;
  }
}
// The slider only edits a draft. Starting a finite move snapshots the goal.
function editGoal(value){
  if(motion || busy) return;
  goal=value;
  message='';
  renderJog(state);
}
nudge.oninput=()=>editGoal(nudge.valueAsNumber);
$('angle').oninput=()=>editGoal($('angle').valueAsNumber);
$('angle').onfocus=e=>e.target.select();
$('step').onchange=()=>renderJog(state);
$('cancel').onclick=stopByUser;
for(const key of ['angle','step']){
  $(key+'Tab').onclick=()=>{
    if(motion || busy || activationRun) return;
    operation=key;
    groupDraft=null;
    message='';
    goal=null;
    renderJog(state);
  };
}
follow.onclick=e=>{
    if(!e.isTrusted) return;
    if(motion) return stopByUser();
    if(folding || e.detail>1 || !ready(state) || follow.disabled || !state.jog.follow_speed) return;
    if(operation!=='angle' || !Number.isFinite(goal) ||
        Math.abs(goal)>state.jog.limits[joint]) return;
    startFollow(goal);
};
function startFollow(target){
    if(state.local?.available){
      const q=state.angles.slice(0,6).map(roundAngle);
      q[joint]=target;
      return startLocal({kind:'axis',joint,goal:target,speed:folding?2:Number($('rate').value)},q);
    }
    const now=performance.now();
    const distance=Math.abs(target-state.angles[joint]);
    motion={axis:joint,seq:state.jog.last?.seq,expected:state.angles.slice(),target,
      start:now,poll:now,number:0,deadline:now+1000*(8+distance*1.5)};
    document.body.classList.add('running');
    $('error').textContent='';
    render(state);
}
$('returnInside').onkeydown=e=>{if(e.repeat) e.preventDefault();};
$('returnInside').onclick=e=>{
  const button=$('returnInside');
  if(!e.isTrusted || folding || operation==='group' || button.hidden || button.disabled) return;
  if(motion?.path?.kind==='inward') return stopByUser();
  if(e.detail>1 || singleBusy() || !ready(state)) return;
  const p=inwardPlan(state,joint);
  if(!p || String(joint)!==button.dataset.axis || String(p.end)!==button.dataset.target ||
     (p.local && (!currentFold(state,p) || foldCheck.clear!==true))) return;
  foldCheck=null;
  goal=null;
  message='';
  startInward(p,e);
};
for(const id of ['minus','plus']){
  const b=$(id);
  b.onkeydown=e=>{if(e.repeat) e.preventDefault();};
  b.onclick=e=>{
    if(folding || !e.isTrusted || e.detail>1 || busy || motion || !ready(state)) return;
    goal=null;
    message='';
    const delta=(id==='minus'?-1:1)*Number($('step').value);
    jog(delta,e);
  };
}
window.addEventListener('blur',lockJog);
window.addEventListener('pagehide',lockJog);
document.addEventListener('visibilitychange',()=>{if(document.hidden) lockJog();});

// Coalesce pointer motion. Never send a mouse event to the real-arm endpoint.
const viewport=$('rviz');
let pointer=null, dx=0, dy=0, wheel=0, moving=false, button=1;
async function moveCamera(){
  if(moving) return;
  moving=true;
  const clip=n=>Math.max(-180,Math.min(180,Math.round(n)));
  try{
    while(dx || dy || wheel){
      if(syncActive()){dx=dy=wheel=0;break;}
      let msg;
      if(wheel){
        msg={action:wheel>0?'out':'in'};
        wheel-=Math.sign(wheel);
      }else{
        msg={action:'drag',button,dx:clip(dx),dy:clip(dy)};
        dx=dy=0;
      }
      await post('display',msg);
    }
  }catch{dx=dy=wheel=0;$('error').textContent='RViz2の視点を変更できません。';}
  finally{moving=false;}
}
viewport.oncontextmenu=viewport.onauxclick=e=>e.preventDefault();
viewport.onpointerdown=e=>{
  if(pointer || e.button>2) return;
  e.preventDefault();
  viewport.setPointerCapture(e.pointerId);
  pointer=e;
  button=e.shiftKey?2:e.button+1;
  viewport.classList.add('dragging');
};
viewport.onpointermove=e=>{
  if(!pointer || pointer.pointerId!==e.pointerId) return;
  const scale=1026/viewport.clientWidth;
  dx+=(e.clientX-pointer.clientX)*scale;
  dy+=(e.clientY-pointer.clientY)*scale;
  pointer=e;
  moveCamera();
};
viewport.onlostpointercapture=()=>{pointer=null;viewport.classList.remove('dragging');};
viewport.addEventListener('wheel',e=>{
  e.preventDefault();
  wheel=Math.max(-3,Math.min(3,wheel+Math.sign(e.deltaY)));
  moveCamera();
},{passive:false});
// Multi-axis preview is non-actuating. Only a live, trusted primary pointer
// can redeem the short-lived preview ticket; there is no click-to-run path.
const panel=$('syncPanel'), hold=$('syncHold'), check=$('syncCheck');
const speedLimit={2:2,5:6,10:15};
const syncInputs=joints.slice(0,6).map(([name],i)=>{
  const label=document.createElement('label');
  label.textContent='J'+i;
  label.title=name;
  const input=document.createElement('input');
  Object.assign(input,{id:'syncJ'+i,type:'number',step:'.1',min:'-15',max:'15',
    value:'0',autocomplete:'off',required:true});
  input.setAttribute('aria-label','J'+i+' '+name+'の移動量（度）');
  label.appendChild(input);
  $('syncInputs').appendChild(label);
  return input;
});
let plan=null, run=null, planRequest=null, syncNote='', safetyChecked=false, stopping=0;
const syncActive=()=>!!(run || stopping || state?.sync?.active);
const syncOpen=()=>!panel.hidden && panel.open && $('advanced').open;
const singleUnavailable=()=>syncOpen() || syncActive();
const singleBusy=()=>!!(busy || switching || motion || activationRun || confirmUntil ||
  waitingSeq || state?.running || state?.jog?.following || state?.jog?.unlocked);
const deltaAngles=()=>syncInputs.map(input=>input.valueAsNumber);
function syncError(){
  const values=deltaAngles(), limit=speedLimit[$('syncSpeed').value];
  if(!limit || values.some(x=>!Number.isFinite(x) || Math.abs(roundAngle(x)-x)>1e-6 ||
      Math.abs(x)>limit || (x!==0 && Math.abs(x)<.5)))
    return '0° または ±0.5〜'+limit+'° を0.1°刻みで入力してください';
  if(values.filter(x=>x!==0).length<2) return '2軸以上に移動量を入力してください';
  return '';
}
function clearPlan(note=''){
  plan=null;
  planRequest=null;
  safetyChecked=check.checked=false;
  hold.disabled=true;
  syncNote=note;
}
function syncView(s){
  return syncOpen() && s?.sync?.enabled===true && !s.runtime?.offline && viewReady(s) &&
    s.activation?.verified && !singleBusy() && s.age>=0 && s.age<250;
}
function canRun(s){
  return plan?.ticket && syncView(s) && !syncActive() && !s.sync.reason &&
    !s.jog.blocked && performance.now()<plan.until && plan.speed<=s.sync.max_speed &&
    plan.speed===Number($('syncSpeed').value) && deltaAngles().every((x,i)=>x===plan.delta[i]) &&
    plan.origin.every((a,i)=>Math.abs(a-s.angles[i])<=.25);
}
function renderSync(s){
  panel.hidden=!s.sync || !!s.runtime?.observe_only || (physical && !!s.local && !s.sync.enabled);
  if(run && !syncHeld(run)) stopSync(run.seen && s.sync && !s.sync.active && s.sync.result ?
    '' : '姿勢・通信・操作状態を確認してください');
  if(!s.sync){
    if(plan || planRequest) clearPlan();
    return;
  }
  const a=s.sync, active=syncActive(), blocked=active || singleBusy();
  const speed=Number($('syncSpeed').value);
  const real=physical && !s.runtime?.offline && a.enabled;
  $('syncBadge').textContent=active?'送信中・Esc で中断':
    real?'実機上限 '+a.max_speed+'°/秒':'確認のみ';
  if(!panel.open) return;
  for(const input of syncInputs) input.disabled=blocked;
  $('syncSpeed').disabled=$('syncReset').disabled=blocked;
  const error=syncError();
  $('syncHint').textContent=error || '各軸 最大 ±'+speedLimit[speed]+'°　・　2軸以上を同時に移動';
  $('syncPreview').disabled=!!error || blocked || !!planRequest;
  $('syncLog').hidden=!a.has_log || active;
  $('syncCommand').hidden=!a.active || !Array.isArray(a.command);
  if(!$('syncCommand').hidden){
    $('syncCommand').textContent='指令　'+a.command.slice(0,6).map((x,i)=>'J'+i+' '+format(x)).join('　');
  }
  $('syncPlan').hidden=!plan;
  $('syncRehearse').hidden=physical || !plan;
  $('syncRehearse').disabled=blocked || !plan ||
    plan.origin.some((a,i)=>Math.abs(a-s.pose[i])>.051);
  if(!physical && plan && !blocked && $('syncRehearse').disabled)
    syncNote='姿勢が変わりました。次の動きは軌道を再確認してください';
  if(plan){
    const now=physical?s.angles:s.pose;
    $('syncNow').textContent=physical?'実測°':'モデル°';
    plan.cells.forEach((cell,i)=>cell.textContent=Number.isFinite(now?.[i])?now[i].toFixed(1):'—');
    if(!run && plan.ticket && !canRun(s)){
      syncNote=performance.now()>=plan.until?'確認期限が切れました。再確認してください':
        '実機の状態が変わりました。再確認してください';
      plan.ticket=null;
      safetyChecked=check.checked=false;
    }
  }
  const eligible=!!canRun(s);
  $('syncReal').hidden=!run && !eligible;
  check.disabled=!eligible;
  hold.disabled=!run && !(eligible && safetyChecked && check.checked);
  hold.classList.toggle('stopping',!!run);
  hold.textContent=run?'離すと送信停止':'押している間だけ実機を動かす';
  const reason=a.reason || (!real?'軌道の確認のみ。実機への送信はできません':
    speed>a.max_speed?'この速度では確認のみです':'');
  $('syncResult').textContent=run?'実機を直接確認してください':stopping?'送信停止を確認中':
    a.active?'別の操作で多軸同期中。送信停止または Esc で中断':
    planRequest?'軌道を計算中…':eligible?'実機操作　確認期限まで '+Math.ceil((plan.until-performance.now())/1000)+' 秒':
    [...new Set([syncNote,reason,a.result].filter(Boolean))].join('　');
}
function editSync(){
  if(run) stopSync('入力の変更で中断しました');
  clearPlan();
  renderSync(state);
}
panel.querySelector('summary').onclick=e=>{
  if((folding || singleBusy()) && !panel.open) e.preventDefault();
};
$('advanced').ontoggle=()=>{
  if(!$('advanced').open && panel.open){
    if(run) stopSync('詳細を閉じました');
    panel.open=false;
    clearPlan();
  }
  if(state) render(state);
};
panel.ontoggle=()=>{
  if(!state) return;
  if(run) stopSync('パネルを閉じました');
  clearPlan();
  if(panel.open){
    if(folding || singleBusy() || !$('advanced').open){ panel.open=false; return; }
    goal=null;
    $('syncSpeed').value='2';
  }
  render(state);
};
for(const input of syncInputs) input.oninput=editSync;
$('syncSpeed').onchange=editSync;
$('syncReset').onclick=()=>{
  for(const input of syncInputs) input.value='0';
  editSync();
};
check.onchange=e=>{
  safetyChecked=e.isTrusted && check.checked && !!canRun(state);
  renderSync(state);
};
$('syncPreview').onclick=async()=>{
  if(!syncOpen() || singleBusy() || syncActive() || planRequest || syncError()) return;
  clearPlan();
  const delta=deltaAngles(), speed=Number($('syncSpeed').value);
  const req=planRequest={until:performance.now()+20000};
  renderSync(state);
  try{
    const data=await post('jog',{action:'sync_preview',delta,speed});
    if(planRequest!==req || !syncOpen()) return;
    const {origin,target,peak,duration}=data;
    const vector=(v,n)=>Array.isArray(v) && v.length===n && v.every(Number.isFinite);
    if(!vector(origin,7) || !vector(target,6) || !vector(peak,6) || !Number.isFinite(duration) ||
        duration<=0 || target.some((x,i)=>Math.abs(x-origin[i]-delta[i])>.101))
      throw Error('確認結果が入力と一致しません');
    const ticket=typeof data.ticket==='string' ? data.ticket : null;
    $('syncTime').textContent='設定 '+speed+'°/秒　・　予定 '+duration.toFixed(2)+' 秒';
    const body=$('syncAxes');
    body.replaceChildren();
    const cells=target.map((x,i)=>{
      const row=body.insertRow();
      row.classList.toggle('changed',delta[i]!==0);
      const axis=document.createElement('th');
      axis.scope='row';
      axis.textContent='J'+i;
      row.appendChild(axis);
      for(const value of [origin[i],x,peak[i]]) row.insertCell().textContent=value.toFixed(1);
      return row.insertCell();
    });
    plan={origin,delta,speed,ticket,cells,until:req.until,duration};
    drawPlan(data.path,origin,delta);
    if(!ticket) syncNote=data.reason || '確認のみ';
  }catch(e){
    if(planRequest===req) syncNote='確認できません。'+e.message;
  }finally{
    if(planRequest===req){planRequest=null;renderSync(state);}
  }
};

function drawPlan(path,origin,delta){
  const plot=$('syncPlot'), svg=plot.querySelector('svg');
  svg.replaceChildren();
  plot.hidden=true;
  if(!Array.isArray(path) || path.length<2 ||
      !path.every(row=>Array.isArray(row) && row.length===7 && row.every(Number.isFinite))) return;
  const duration=path[path.length-1][0], scale=Math.max(...delta.map(Math.abs));
  if(duration<=0 || scale<=0) return;
  const colors=['#62d9e6','#ffb669','#bbacff','#8be6a1','#ff95bc','#98c0ff'];
  delta.forEach((d,i)=>{
    if(!d) return;
    const curve=document.createElementNS('http://www.w3.org/2000/svg','polyline');
    curve.setAttribute('points',path.map(row=>
      300*row[0]/duration+','+(24-22*(row[i+1]-origin[i])/scale)).join(' '));
    curve.setAttribute('fill','none');
    curve.setAttribute('stroke',colors[i]);
    curve.setAttribute('stroke-width','2');
    svg.appendChild(curve);
    $('syncAxes').rows[i].cells[0].style.color=colors[i];
  });
  plot.hidden=false;
}
$('syncRehearse').onclick=async()=>{
  if(physical || !plan || singleBusy() || syncActive()) return;
  try{
    const {delta,speed,origin}=plan;
    const s=await post('display',{action:'rehearse',delta,speed,origin});
    if(!switching) render(s);
  }catch(e){syncNote=e.message;}
};
$('syncLog').onclick=async e=>{
  if(!e.isTrusted || syncActive() || !state.sync?.has_log) return;
  $('syncLog').disabled=true;
  try{
    const result=await post('jog',{action:'sync_log'});
    const link=document.createElement('a');
    link.href=URL.createObjectURL(new Blob([JSON.stringify(result,null,2)],{type:'application/json'}));
    link.download='d1-sync-'+Date.now()+'.json';
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),5000);
  }catch(e){
    syncNote='記録を取得できません。'+e.message;
  }finally{ $('syncLog').disabled=false; }
};
function syncHeld(h){
  if(run!==h || !hold.hasPointerCapture(h.id) || !syncView(state) ||
      h.speed>state.sync.max_speed || performance.now()>h.deadline) return false;
  if(state.sync.active) h.seen=true;
  return h.seen ? state.sync.active : performance.now()-h.start<350;
}
async function requestStop(token){
  stopping++;
  try{
    await post('jog',token?{action:'sync_stop',token}:{action:'sync_stop'});
  }catch{
    $('error').textContent='多軸同期の停止を確認できません。実機を確認してください';
  }finally{ stopping--; }
}
function stopSync(note){
  const h=run;
  if(!h) return;
  run=null;
  clearTimeout(h.timer);
  if(hold.hasPointerCapture(h.id)) hold.releasePointerCapture(h.id);
  if(plan) plan.ticket=null;
  syncNote=note;
  safetyChecked=check.checked=false;
  hold.disabled=true;
  document.body.classList.remove('running');
  requestStop(h.token);
}
// Drive one keep per fresh state poll. A stalled ACK or state stream cuts the
// lease instead of queuing requests. The server also expires an absent owner.
async function keepSync(){
  const h=run;
  if(!h?.token || h.pending) return;
  if(!syncHeld(h)) return stopSync(h.seen && state.sync && !state.sync.active && state.sync.result ?
    '' : '状態の変化で中断しました');
  h.pending=true;
  clearTimeout(h.timer);
  h.timer=setTimeout(()=>{if(run===h) stopSync('応答が遅れたため中断しました');},220);
  try{
    await post('jog',{action:'sync_keep',token:h.token,number:++h.number});
  }catch(e){
    if(run===h) stopSync(e.message);
  }finally{h.pending=false;}
}
hold.onpointerdown=async e=>{
  if(!e.isTrusted || !e.isPrimary || e.button!==0 || e.buttons!==1 || hold.disabled ||
     !safetyChecked || !check.checked || !canRun(state)) return;
  e.preventDefault();
  try{ hold.setPointerCapture(e.pointerId); }catch{ return; }
  if(!hold.hasPointerCapture(e.pointerId)) return;
  const start=performance.now();
  const h=run={start,id:e.pointerId,number:0,speed:plan.speed,
    deadline:start+1000*(plan.duration+3)};
  h.timer=setTimeout(()=>{if(run===h) stopSync('開始応答が遅れました');},350);
  document.body.classList.add('running');
  $('error').textContent='';
  const ticket=plan.ticket;
  plan.ticket=null;
  render(state);
  if(run!==h) return;
  stopping++;
  try{
    const {token}=await post('jog',{action:'sync_start',ticket});
    if(typeof token!=='string' || !token) throw Error('開始を確認できません');
    // Release may arrive before the start reply. Revoke this exact token
    // even if a prior tokenless stop reached the server before the start.
    if(run!==h) return requestStop(token);
    h.token=token;
    if(!syncHeld(h) || performance.now()-start>=350) return stopSync('開始を中断しました');
  }catch(e){
    if(run===h) stopSync(e.message);
  }finally{ stopping--; }
};
for(const name of ['pointerup','pointercancel','lostpointercapture']){
  window.addEventListener(name,e=>{
    if(run?.id===e.pointerId) stopSync('送信停止');
  },true);
}
hold.onpointermove=e=>{
  if(run?.id!==e.pointerId) return;
  const r=hold.getBoundingClientRect();
  if(e.buttons!==1 || e.clientX<r.left || e.clientX>r.right || e.clientY<r.top || e.clientY>r.bottom)
    stopSync('送信停止');
};
hold.oncontextmenu=e=>{e.preventDefault();stopSync('送信停止');};

tick();
imageTick();
