'use strict';
const $ = (id) => document.getElementById(id);
const sources = {
  front: {name: '本体 / 正面カメラ', origin: 'front_origin', path: '/stream', note: '本体の前面カメラ配信（8080番）を使用します。'},
  rgb: {name: '外付け / RealSense RGB', origin: 'stream_origin', path: '/color', note: '既存の花検出枠付きカラー映像です。未加工RGBの配信は今後追加します。'},
  depth: {name: '外付け / RealSense Depth', origin: 'stream_origin', path: '/depth', note: '深度の疑似カラー映像です。数値の深度データではありません。'},
  'body-lidar': {cloud: true, name: '本体 / LiDAR 点群', note: '本体LiDAR /utlidar/cloud（未更新時はcloud_deskewed）。実データを受信したときだけ表示します。ドラッグで回転、ホイールで拡大。'},
  'external-lidar': {cloud: true, name: '外付け / LiDAR 点群', note: 'L2点群：取付補正後は、自己位置で固定座標へ変換して設定時間だけ保持します。ドラッグで回転、ホイールで拡大。'},
  all: {name: '補助表示 / 6画面', origin: 'stream_origin', path: '/all', note: '既存の合成映像です。LiDAR点群は含まれません。'},
  map: {name: '補助表示 / 俯瞰マップ', origin: 'stream_origin', path: '/map', note: 'RealSenseの深度と自己位置から作ったマップです。'},
  '3d': {name: '補助表示 / RealSense 3D', origin: 'stream_origin', path: '/3d', note: 'RealSense由来の3D描画映像です。LiDAR点群ではありません。'},
};
let config = null, selected = 'front', active = false;
let image = $('stream');
const receiver = new SensorReceiver(() => image);
const supported = source => source.path || (source.cloud && config && config.sensor_bridge);
function event(message) { $('event-status').textContent = message; }
function releaseImage() {
  const old = image;
  old.onload = old.onerror = null;
  old.removeAttribute('src');
  image = document.createElement('img');
  image.id = 'stream'; image.alt = '選択したセンサーの映像'; image.hidden = true;
  old.replaceWith(image);
}
function stop(announce = true) {
  active = false; receiver.stop(); releaseImage();
  $('placeholder').hidden = false; $('disconnect').disabled = true;
  $('feed-state').textContent = supported(sources[selected]) ? '未接続' : '受信機能未起動';
  $('stream-status').textContent = 'センサー鮮度：未検証';
  if (announce) event('映像受信を切断しました（実機の停止操作ではありません）');
}
function start() {
  const source = sources[selected];
  if (!config || !supported(source)) return;
  stop(false); active = true;
  if (config.sensor_bridge) {
    $('placeholder').hidden = true; $('disconnect').disabled = false;
    $('feed-state').textContent = '受信要求中';
    receiver.start(selected, !!source.cloud);
    event(source.name + 'の受信を開始しました'); return;
  }
  const current = image;
  current.hidden = false; $('placeholder').hidden = true; $('disconnect').disabled = false;
  $('feed-state').textContent = '接続要求中';
  $('stream-status').textContent = '画像の更新継続は未検証です';
  current.onload = () => { if (current === image) $('feed-state').textContent = '画像読込 / 鮮度未検証'; };
  current.onerror = () => {
    if (current !== image) return;
    stop(false); $('feed-state').textContent = '読込失敗';
    $('empty-description').textContent = '配信元とSSHポート転送を確認し、再接続してください。';
    event('映像を読み込めませんでした');
  };
  current.src = config[source.origin] + source.path;
  event(source.name + 'への接続を要求しました');
}
function selectSource(key) {
  if (!Object.prototype.hasOwnProperty.call(sources, key)) return false;
  const resume = active;
  stop(false); selected = key;
  const source = sources[key];
  $('lidar-settings').hidden = key !== 'external-lidar';
  $('source-title').textContent = source.name; $('empty-title').textContent = source.name;
  $('empty-description').textContent = source.path ? '「映像に接続」で配信を表示します。' : source.note;
  $('source-note').textContent = source.note; $('connect').disabled = !config || !supported(source);
  $('feed-state').textContent = supported(source) ? '未接続' : '受信機能未起動';
  document.querySelectorAll('[data-source]').forEach((button) => {
    const chosen = button.dataset.source === key;
    button.classList.toggle('selected', chosen); button.setAttribute('aria-pressed', String(chosen));
  });
  $('extra-view').value = ['all', 'map', '3d'].includes(key) ? key : '';
  event(source.name + 'を選択しました');
  if (resume && supported(source)) start();
  return true;
}
 document.querySelectorAll('[data-source]').forEach((button) => button.addEventListener('click', () => selectSource(button.dataset.source)));
$('extra-view').addEventListener('change', () => selectSource($('extra-view').value));
$('quality').addEventListener('change', () => { if (active) start(); });
$('connect').addEventListener('click', start); $('disconnect').addEventListener('click', () => stop());
$('panel-toggle').addEventListener('click', () => {
  const expanded = $('panel-toggle').getAttribute('aria-expanded') === 'true';
  $('source-options').hidden = expanded; $('panel-toggle').setAttribute('aria-expanded', String(!expanded));
  $('panel-toggle').lastElementChild.textContent = expanded ? '⌄' : '⌃';
});
$('fullscreen').addEventListener('click', async () => {
  try { if (document.fullscreenElement) await document.exitFullscreen(); else await $('viewer').requestFullscreen(); }
  catch (_) { event('このブラウザでは全画面表示を利用できません'); }
});
function tab(name) {
  ['buttons', 'terminal'].forEach((item) => {
    $(item + '-panel').hidden = item !== name;
    $(item + '-tab').setAttribute('aria-selected', String(item === name));
    $(item + '-tab').tabIndex = item === name ? 0 : -1;
  });
}
['buttons', 'terminal'].forEach((name) => {
  $(name + '-tab').addEventListener('click', () => tab(name));
  $(name + '-tab').addEventListener('keydown', (e) => {
    if (['ArrowLeft', 'ArrowRight'].includes(e.key)) {
      e.preventDefault(); const next = name === 'buttons' ? 'terminal' : 'buttons'; tab(next); $(next + '-tab').focus();
    }
  });
});
function log(text) {
  $('terminal-log').textContent = ($('terminal-log').textContent + '\n' + text).split('\n').slice(-30).join('\n');
  $('terminal-log').scrollTop = $('terminal-log').scrollHeight;
}
$('command-form').addEventListener('submit', (e) => {
  e.preventDefault(); const command = $('command').value.trim(); $('command').value = '';
  if (!command) return;
  log('> ' + command); const words = command.split(/\s+/);
  if (command === 'help') log('help | status | view front/rgb/depth/body-lidar/external-lidar/all/map/3d | disconnect\n移動・停止コマンドとOSシェルは利用できません。');
  else if (command === 'status') log($('app-status').textContent + ' / ' + sources[selected].name + ' / ' + $('feed-state').textContent + ' / 操作無効');
  else if (command === 'disconnect') { stop(); log('映像受信を切断しました。'); }
  else if (words.length === 2 && words[0] === 'view' && selectSource(words[1])) log(sources[selected].name + 'を選択しました。');
  else log('未対応のコマンドです。実機への指令は送信していません。help を参照してください。');
});
async function health() {
  const controller = new AbortController(); const timer = setTimeout(() => controller.abort(), 5000); const begin = performance.now();
  try {
    const response = await fetch('/api/status', {signal: controller.signal}); if (!response.ok) throw new Error();
    const result = await response.json(); if (typeof result.control_enabled !== "boolean") throw new Error();
    $('app-status').textContent = '● アプリ接続中'; $('app-status').className = 'online';
    if (result.deployment === 'desktop') {
      const connected = result.upstream && result.upstream.reachable;
      $('app-status').textContent = connected === true ? '● PC・Go2接続中' : connected === false ? '● PC接続中 / Go2応答なし' : '● PC接続中 / Go2確認待ち';
      $('app-status').className = connected === true ? 'online' : 'offline';
    }
    $('latency').textContent = Math.round(performance.now() - begin) + ' ms';
  } catch (_) { $('app-status').textContent = '● アプリ応答なし'; $('app-status').className = 'offline'; $('latency').textContent = '—'; }
  finally { clearTimeout(timer); }
}
async function init() {
  try {
    const response = await fetch('/api/config'); if (!response.ok) throw new Error(); config = await response.json();
    $('quality').disabled = !config.sensor_bridge;
    if (config.deployment === 'go2') $('deployment').textContent = 'GO2直接配信';
    if (config.deployment === 'desktop') {
      $('deployment').textContent = 'デスクトップ配信';
      $('quality').title = 'Go2側で圧縮して転送します。自動は省通信画質で、通信の応答に合わせてFPSを調整します。';
    }
    if (config.rgbd_processor) {
      sources.rgb.note = 'PCで未描画RGBを受信し、花検出を重ねています。';
      sources.depth.note = '数値深度からPCで作成した疑似カラー表示です。';
      sources.map.note = 'PCで生成した点群の俯瞰表示です。自己位置の欠測・再接続時に地図をリセットします。';
      sources['3d'].note = 'PCで数値深度から生成した3D表示です。自己位置はyawのみの近似です。';
      $('extra-view').querySelector('option[value="all"]').disabled = true;
      delete sources.all.path;
    }
    selectSource('front');
  }
  catch (_) { event('設定を取得できません。ページを再読み込みしてください。'); }
  await health();
}
init(); setInterval(health, 5000);
