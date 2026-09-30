'use strict';
const image = document.getElementById('stream');
const status = document.getElementById('stream-status');
const connect = document.getElementById('connect');
const disconnect = document.getElementById('disconnect');
const view = document.getElementById('view');
let origin = null;
let active = false;
function stop() {
  active = false;
  image.removeAttribute('src');
  image.hidden = true;
  disconnect.disabled = true;
  status.textContent = '映像を切断しました。';
}
function start() {
  if (!origin) return;
  active = true;
  image.hidden = false;
  image.src = origin + view.value;
  disconnect.disabled = false;
  status.textContent = '映像接続を要求しました。更新状態は画面でも確認してください。';
}
image.addEventListener('error', () => {
  status.textContent = '映像を読み込めません。配信サービスとSSH転送を確認してください。';
});
connect.addEventListener('click', start);
disconnect.addEventListener('click', stop);
view.addEventListener('change', () => { if (active) start(); });
async function init() {
  try {
    const response = await fetch('/api/config');
    if (!response.ok) throw new Error('configuration unavailable');
    origin = (await response.json()).stream_origin;
    connect.disabled = false;
    await health();
  } catch (_) {
    document.getElementById('app-status').textContent = 'アプリに接続できません。';
  }
}
async function health() {
  try {
    const response = await fetch('/api/status');
    if (!response.ok) throw new Error('app unavailable');
    document.getElementById('app-status').textContent = 'アプリ応答あり / センサー鮮度は未検証 / 操作無効';
  } catch (_) {
    document.getElementById('app-status').textContent = 'アプリとの通信が途切れています。';
  }
}
init();
setInterval(health, 5000);
