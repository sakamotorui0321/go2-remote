'use strict';
window.VideoPacing = class {
  constructor(mode) { this.mode = mode; this.slow = 0; this.fast = 0; this.reduced = false; }
  get quality() { return this.mode === 'auto' ? 'low' : this.mode; }
  get fps() { return this.mode === 'auto' ? (this.reduced ? 3 : 6) : {low:2, balanced:4, original:6}[this.mode]; }
  record(ms, failed = false) {
    if (this.mode !== 'auto') return;
    this.slow = ms > 180 || failed ? this.slow + 1 : 0;
    this.fast = ms < 100 && !failed ? this.fast + 1 : 0;
    if (failed || this.slow >= 2) { this.reduced = true; this.fast = 0; }
    if (this.fast >= 12) { this.reduced = false; this.slow = 0; }
  }
};
// One outstanding sensor request per viewer; abort/release when changing sources.
window.SensorReceiver = class {
  constructor(getImage) {
    this.getImage = getImage; this.epoch = 0; this.controller = null; this.timer = null;
    this.blob = null; this.cloud = new CloudView(document.getElementById('cloud'));
    this.map = new window.CloudMap(); this.mount = null; this.key = null; this.latestCloud = null;
    const $ = id => document.getElementById(id);
    const fields=['mount-x','mount-y','mount-z','mount-roll','mount-pitch','mount-yaw'];
    try {
      const saved=JSON.parse(localStorage.getItem('go2-l2-mount-v1'));
      if(Array.isArray(saved) && saved.length===6 && saved.every(Number.isFinite) &&
          saved.every((v,i)=>Math.abs(v)<=(i<3?2:180))) {
        this.mount=saved; fields.forEach((id,i)=>$(id).value=saved[i]);
        $('mount-state').textContent='取付補正：このブラウザーに保存済み';
      }
    } catch (_) { /* A browser may disallow local storage. */ }
    if (!this.mount) {
      this.mount=window.CloudMap.defaultMount;
      fields.forEach((id,i)=>$(id).value=this.mount[i]);
      $('mount-state').textContent='共通初期値：前20cm・上11cm / 写真と概測（未精密校正）';
    }
    $('mount-save').addEventListener('click',()=>{
      const values=fields.map(id=>$(id).value.trim());
      const mount=values.map(Number);
      if(values.some(v=>!v) || mount.some((v,i)=>!Number.isFinite(v) || Math.abs(v)>(i<3?2:180))) {
        $('mount-state').textContent='位置 ±2 m、角度 ±180°の数値を全項目に入力してください'; return;
      }
      this.mount=mount; this.map.clear();
      try { localStorage.setItem('go2-l2-mount-v1',JSON.stringify(mount));
        $('mount-state').textContent='取付補正を保存しました';
      } catch (_) { $('mount-state').textContent='取付補正：今回のみ有効（保存できません）'; }
      this.renderCloud();
    });
    $('cloud-clear').addEventListener('click',()=>{this.map.clear(); this.latestCloud=null; this.renderCloud();});
    $('cloud-retention').addEventListener('change',()=>{this.map.clear(); this.renderCloud();});
    this.mapTimer=setInterval(()=>this.renderCloud(),500);
  }
  renderCloud() {
    if(this.key!=='external-lidar') return;
    const seconds=Number(document.getElementById('cloud-retention').value);
    const cloud=this.latestCloud;
    if(!seconds || !this.mount) {
      this.cloud.set(cloud && performance.now()-this.cloudAt<2000 ? cloud.points||[] : []);
      document.getElementById('map-state').textContent=seconds ? '保持停止：取付補正を設定してください（現在は瞬時点群）' : '瞬時表示 / センサー座標';
      return;
    }
    const now=performance.now();
    const valid=cloud && now-this.cloudAt<2000 && this.map.add(cloud,this.mount,this.cloudAt);
    this.cloud.set(this.map.points(now,seconds));
    document.getElementById('map-state').textContent=`固定座標：${this.cloud.points.length}点 / ${seconds}秒保持 / ${valid?'自己位置受信中':'追加停止・既存点のみ'}（推定odom）`;
  }
  stop() {
    this.epoch++; clearTimeout(this.timer); if (this.controller) this.controller.abort();
    if (this.blob) URL.revokeObjectURL(this.blob); this.blob = null;
    document.getElementById('cloud').hidden = true; this.cloud.set([]);
    this.key=null; this.latestCloud=null; this.map.clear();
    document.getElementById('map-state').textContent='保持停止 / 蓄積点群なし';
    document.getElementById('bandwidth').textContent = '—';
  }
  start(key, isCloud) {
    this.stop(); const epoch = this.epoch;
    this.key=key;
    const $ = id => document.getElementById(id);
    const presets = {auto: {fps: 4, points: 1500}, low: {fps: 2, points: 1000}, balanced: {fps: 4, points: 2500}, original: {fps: 6, points: 6000}};
    const preset = presets[$('quality').value];
    const pacing = new window.VideoPacing($('quality').value);
    let samples = [];
    $('cloud').hidden = !isCloud; this.getImage().hidden = isCloud;
    const tick = async () => {
      if (epoch !== this.epoch) return;
      if (document.hidden) {
        this.getImage().hidden = true;
        this.timer = setTimeout(tick, 500); return;
      }
      const controller = new AbortController(); this.controller = controller;
      const timeout = setTimeout(() => controller.abort(), isCloud ? 2000 : 1200);
      const start = performance.now();
      try {
        const path = isCloud ? `/api/cloud?source=${key}&limit=${preset.points}` : `/api/frame?source=${key}&quality=${pacing.quality}`;
        const response = await fetch(path, {signal: controller.signal, cache:'no-store'});
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.blob();
        if (epoch !== this.epoch) return;
        const requestMs = performance.now() - start;
        pacing.record(requestMs);
        const ageHeader = response.headers.get('X-Go2-Frame-Age-Ms');
        const age = ageHeader === null ? null : Number(ageHeader) + requestMs;
        if (!isCloud && age !== null && (!Number.isFinite(age) || age > 1500)) throw new Error('Expired frame');
        const now = performance.now(); samples.push({time:now, bytes:data.size});
        while (samples.length > 2 && samples[0].time < now - 5000) samples.shift();
        const elapsed = (now - samples[0].time) / 1000;
        const bytes = samples.slice(1).reduce((sum, sample) => sum + sample.bytes, 0);
        const fps = elapsed >= 1 ? ((samples.length - 1) / elapsed).toFixed(1) + ' fps' : '計測中';
        $('bandwidth').textContent = elapsed >= 1 ? (bytes * 8 / elapsed / 1000000).toFixed(2) + ' Mbps' : '計測中';
        if (isCloud) {
          const cloud = JSON.parse(await data.text());
          if (epoch !== this.epoch) return;
          this.latestCloud=cloud; this.cloudAt=performance.now();
          if(key==='external-lidar') this.renderCloud(); else this.cloud.set(cloud.points || []);
          $('feed-state').textContent = cloud.state === 'fresh' ? '点群受信中' : cloud.state === 'stale' ? '点群更新停止' : '点群受信待ち';
          $('stream-status').textContent = cloud.age_seconds == null ? `${cloud.topic} / まだ受信していません` :
            `${cloud.points.length} 点 / ${cloud.frame} / ROS受信から ${cloud.age_seconds.toFixed(1)} 秒`;
          if (cloud.error) $('stream-status').textContent = '受信処理エラー：' + cloud.error;
        } else {
          const previous = this.blob; this.blob = URL.createObjectURL(data);
          const img = this.getImage(); img.src = this.blob; img.hidden = false;
          if (previous) URL.revokeObjectURL(previous);
          $('feed-state').textContent = '配信受信中';
          const ageText = age === null ? '撮影時刻は未取得' : `Go2受信後 約${Math.round(age)}ms（撮影遅延は未計測）`;
          const adjustment = pacing.mode === 'auto' ? ` / 自動：省通信 ${pacing.fps}fps上限` : '';
          $('stream-status').textContent = `${fps} / 応答 ${Math.round(requestMs)}ms / ${ageText}${adjustment}`;
        }
      } catch (error) {
        if (epoch !== this.epoch) return;
        pacing.record(performance.now() - start, true);
        this.latestCloud=null;
        if(key==='external-lidar') this.renderCloud(); else this.cloud.set([]);
        this.getImage().hidden = true;
        $('feed-state').textContent = '受信停止';
        $('stream-status').textContent = 'データを受信できません。配信元と通信経路を確認してください。';
        $('bandwidth').textContent = '受信なし'; samples = [];
      } finally {
        clearTimeout(timeout);
        if (epoch === this.epoch) this.timer = setTimeout(tick, Math.max(50, 1000 / (isCloud ? preset.fps : pacing.fps) - (performance.now() - start)));
      }
    };
    tick();
  }
};
