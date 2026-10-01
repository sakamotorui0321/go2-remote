'use strict';
// One outstanding sensor request per viewer; abort/release when changing sources.
window.SensorReceiver = class {
  constructor(getImage) {
    this.getImage = getImage; this.epoch = 0; this.controller = null; this.timer = null;
    this.blob = null; this.cloud = new CloudView(document.getElementById('cloud'));
  }
  stop() {
    this.epoch++; clearTimeout(this.timer); if (this.controller) this.controller.abort();
    if (this.blob) URL.revokeObjectURL(this.blob); this.blob = null;
    document.getElementById('cloud').hidden = true; this.cloud.set([]);
    document.getElementById('bandwidth').textContent = '—';
  }
  start(key, isCloud) {
    this.stop(); const epoch = this.epoch;
    const $ = id => document.getElementById(id);
    const presets = {low: {fps: 2, points: 1000}, balanced: {fps: 4, points: 2500}, original: {fps: 6, points: 6000}};
    const preset = presets[$('quality').value];
    let samples = [];
    $('cloud').hidden = !isCloud; this.getImage().hidden = isCloud;
    const tick = async () => {
      if (epoch !== this.epoch) return;
      const controller = new AbortController(); this.controller = controller;
      const timeout = setTimeout(() => controller.abort(), 5000);
      const start = performance.now();
      try {
        const path = isCloud ? `/api/cloud?source=${key}&limit=${preset.points}` : `/api/frame?source=${key}&quality=${$('quality').value}`;
        const response = await fetch(path, {signal: controller.signal, cache:'no-store'});
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.blob();
        if (epoch !== this.epoch) return;
        const now = performance.now(); samples.push({time:now, bytes:data.size});
        while (samples.length > 2 && samples[0].time < now - 5000) samples.shift();
        const elapsed = (now - samples[0].time) / 1000;
        const bytes = samples.slice(1).reduce((sum, sample) => sum + sample.bytes, 0);
        const fps = elapsed >= 1 ? ((samples.length - 1) / elapsed).toFixed(1) + ' fps' : '計測中';
        $('bandwidth').textContent = elapsed >= 1 ? (bytes * 8 / elapsed / 1000000).toFixed(2) + ' Mbps' : '計測中';
        if (isCloud) {
          const cloud = JSON.parse(await data.text());
          if (epoch !== this.epoch) return;
          this.cloud.set(cloud.points || []);
          $('feed-state').textContent = cloud.state === 'fresh' ? '点群受信中' : cloud.state === 'stale' ? '点群更新停止' : '点群受信待ち';
          $('stream-status').textContent = cloud.age_seconds == null ? `${cloud.topic} / まだ受信していません` :
            `${cloud.points.length} 点 / ${cloud.frame} / ROS受信から ${cloud.age_seconds.toFixed(1)} 秒`;
          if (cloud.error) $('stream-status').textContent = '受信処理エラー：' + cloud.error;
        } else {
          const previous = this.blob; this.blob = URL.createObjectURL(data);
          const img = this.getImage(); img.src = this.blob; img.hidden = false;
          if (previous) URL.revokeObjectURL(previous);
          $('feed-state').textContent = '配信受信中';
          $('stream-status').textContent = `最終受信 ${new Date().toLocaleTimeString()} / ${fps} / 撮影時刻は未取得`;
        }
      } catch (error) {
        if (epoch !== this.epoch) return;
        this.cloud.set([]); this.getImage().hidden = true;
        $('feed-state').textContent = '受信停止';
        $('stream-status').textContent = 'データを受信できません。配信元と通信経路を確認してください。';
        $('bandwidth').textContent = '受信なし'; samples = [];
      } finally {
        clearTimeout(timeout);
        if (epoch === this.epoch) this.timer = setTimeout(tick, Math.max(50, 1000 / preset.fps - (performance.now() - start)));
      }
    };
    tick();
  }
};
