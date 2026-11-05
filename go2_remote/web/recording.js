(() => {
  const status = document.querySelector('#recording-status');
  const error = document.querySelector('#recording-error');
  const buttons = ['start', 'stop', 'restart'].map(a => document.querySelector(`#record-${a}`));
  let busy = false;
  function render(data) {
    const session = data.session;
    const running = session?.state === 'recording';
    buttons.forEach((button, i) => { button.disabled = busy || !data.available || (i === 0 ? running : !running); });
    if (!data.available) {
      status.textContent = 'Go2への直接接続が必要です';
      return;
    }
    status.textContent = running ? '● 録画中' : session?.state === 'error' ? '保存エラーで停止' : session ? '停止済み' : '待機中';
    document.querySelector('#recording-detail').textContent = `保存先: ${data.root}\n` + (session
      ? `${session.state === 'recording' ? '● 録画中' : session.state === 'error' ? '保存エラーで停止' : '停止済み'}: ${session.id}\n` +
        Object.entries(session.counts).map(([s, n]) => `${s}: ${n} 件`).join(' / ') + '\n' +
        Object.entries(session.errors).map(([s, e]) => `${s}: ${e}`).join('\n')
      : '未開始');
  }
  async function poll() {
    if (busy) return;
    try {
      const response = await fetch('/api/recording', {signal: AbortSignal.timeout(4000)});
      if (!response.ok) throw new Error('録画状態を取得できません');
      const data = await response.json();
      if (!busy) render(data);
    } catch (e) {
      buttons.forEach(b => { b.disabled = true; });
      status.textContent = '状態不明：通信断中もGO2側の録画は継続する場合があります。再接続後に確認してください。';
    }
  }
  buttons.forEach((button, i) => button.addEventListener('click', async () => {
    busy = true;
    buttons.forEach(b => { b.disabled = true; });
    error.textContent = '';
    try {
      const sources = [...document.querySelectorAll('#recording-sources input:checked')].map(e => e.value);
      const response = await fetch('/api/recording', {method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-Go2-Control': '1'},
        body: JSON.stringify({action: ['start', 'stop', 'restart'][i], sources}),
        signal: AbortSignal.timeout(15000)});
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '録画操作に失敗しました');
      busy = false;
      render(data);
    } catch (e) { error.textContent = e.message; }
    finally { busy = false; await poll(); }
  }));
  poll();
  setInterval(poll, 2000);
})();
