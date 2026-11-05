(() => {
  const state = document.querySelector('#motion-state');
  const unlock = document.querySelector('#motion-unlock');
  const buttons = [...document.querySelectorAll('[data-motion]')];
  let enabled = false, active = null;
  async function post(data) {
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), data.action === 'hold' ? 300 : 1000);
    try {
      const response = await fetch('/api/control', {method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-Go2-Control': '1'},
        body: JSON.stringify(data), signal: abort.signal});
      const result = await response.json();
      if (!response.ok || result.error) throw new Error(result.error || '通信断');
      return result;
    } finally { clearTimeout(timer); }
  }
  function lock(message) {
    enabled = false; unlock.textContent = '操作を有効にする';
    buttons.forEach(button => button.disabled = true);
    state.textContent = message;
  }
  function stop(relock = false) {
    const held = active; active = null;
    if (held) {
      held.cancelled = true; clearTimeout(held.timer);
      held.button.classList.remove('held');
      if (held.token) post({action: 'stop', token: held.token}).catch(() => { if (!active && enabled) state.textContent = '停止要求の応答なし / 通信復帰後に押し直してください'; });
    }
    if (relock) lock('ロック中');
    else if (enabled) state.textContent = '停止要求済み / 長押しで操作';
  }
  async function hold(event, button) {
    if (!enabled || active || event.button !== 0) return;
    event.preventDefault(); button.setPointerCapture(event.pointerId);
    const held = {button, cancelled: false}; active = held;
    button.classList.add('held');
    try {
      let reply = await post({action: 'arm'});
      held.token = reply.token;
      if (held.cancelled) { await post({action: 'stop', token: held.token}); return; }
      const pump = async () => {
        if (held.cancelled) return;
        try {
          reply = await post({action: 'hold', token: held.token,
            nonce: reply.nonce, direction: button.dataset.motion});
          if (held.cancelled) return;
          if (reply.done) { stop(true); state.textContent = '往復完了 / 停止'; return; }
          if (reply.stage) state.textContent = (reply.mode === 'dry-run' ? '模擬 / ' : '') + reply.stage;
          else state.textContent = reply.mode === 'dry-run' ? '模擬操作中 / 実機には送信しません' : '速度指令送信中 / 離すと停止';
          held.timer = setTimeout(pump, 50);
        } catch (err) { if (active !== held) return; stop(); state.textContent = button.dataset.motion === 'round-trip' ? '経路中止 / ' + err.message : '通信遅延で停止 / ボタンを離して押し直してください'; }
      };
      await pump();
    } catch (_) { if (active !== held) return; stop(); state.textContent = '操作接続不可 / 少し待って押し直してください'; }
  }
  unlock.addEventListener('click', async () => {
    if (enabled) { stop(true); return; }
    unlock.disabled = true;
    try {
      const result = await post({action: 'status'});
      if (result.busy || result.error) throw new Error();
      enabled = true;
      buttons.forEach(button => {
        button.disabled = button.dataset.motion === 'round-trip' && !result.round_trip;
        if (button.dataset.motion === 'round-trip') button.title = result.round_trip ? '' : 'Go2側の経路対応版が必要です';
      });
      unlock.textContent = '操作をロック';
      state.textContent = result.mode === 'dry-run' ? '模擬モード / 実機には送信しません' : '低速操作 / 長押し中だけ移動';
    } catch (_) { lock('操作接続不可 / Go2の復帰を待って再試行'); }
    finally { unlock.disabled = false; }
  });
  buttons.forEach(button => {
    button.addEventListener('pointerdown', event => hold(event, button));
    ['pointerup', 'pointercancel', 'lostpointercapture'].forEach(name => button.addEventListener(name, () => {if (active?.button === button) stop();}));
    button.addEventListener('contextmenu', event => event.preventDefault());
  });
  document.querySelectorAll('[data-motion-stop]').forEach(button => button.addEventListener('click', () => stop(true)));
  window.addEventListener('blur', () => stop());
  window.addEventListener('pagehide', () => stop(true));
  document.addEventListener('visibilitychange', () => {if (document.hidden) stop(true);});
  document.addEventListener('keydown', event => {if (event.key === 'Escape') stop(true);});
  for (const id of ['route-tab','buttons-tab']) document.querySelector('#'+id).addEventListener('click', () => stop(true));
  document.addEventListener('fullscreenchange', () => stop(true));
})();
