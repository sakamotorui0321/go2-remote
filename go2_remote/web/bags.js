(() => {
  const el = id => document.getElementById(`bag-${id}`);
  let busy = false, initialized = false;
  const buttons = ['record', 'stop', 'info', 'play'];
  function render(data) {
    const active = ['recording', 'playing'].includes(data.session?.state);
    buttons.forEach(id => { el(id).disabled = busy || !data.available || (id === 'stop' ? !active : active); });
    if (!data.available) { el('status').textContent = 'GO2への直接接続とrosbag2が必要です。'; return; }
    if (!initialized) {
      data.topics.forEach(topic => {
        const label = document.createElement('label'), input = document.createElement('input');
        input.type = 'checkbox'; input.value = topic; input.checked = !topic.startsWith('/utlidar/');
        label.append(input, document.createTextNode(topic + ' ')); el('topics').append(label);
      });
      initialized = true;
    }
    const selected = el('list').value;
    el('list').replaceChildren();
    data.bags.forEach(bag => {
      const option = document.createElement('option'); option.value = bag.id;
      option.textContent = `${bag.id} (${bag.state}${bag.playable ? '' : ' / 未完了'})`;
      el('list').append(option);
    });
    if ([...el('list').options].some(o => o.value === selected)) el('list').value = selected;
    if (!el('list').value) { el('play').disabled = true; el('info').disabled = true; }
    el('status').textContent = `保存先: ${data.root}\n` + (data.session ? `${data.session.state}: ${data.session.id}\n${data.session.error || ''}` : '未開始');
  }
  async function poll() {
    if (busy) return;
    try {
      const r = await fetch('/api/bags', {signal: AbortSignal.timeout(4000)});
      if (!r.ok) throw Error('状態取得失敗');
      const data = await r.json(); if (!busy) render(data);
    } catch (_) {
      buttons.forEach(id => { el(id).disabled = true; });
      el('status').textContent = '通信待ち。GO2側の記録／再生は継続する場合があります。';
    }
  }
  buttons.forEach(action => el(action).addEventListener('click', async () => {
    busy = true; buttons.forEach(id => { el(id).disabled = true; }); el('error').textContent = '';
    try {
      const r = await fetch('/api/bags', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Go2-Control': '1'},
        body: JSON.stringify({action, id: el('list').value, rate: Number(el('rate').value),
          topics: [...el('topics').querySelectorAll('input:checked')].map(i => i.value)}), signal: AbortSignal.timeout(20000)});
      const d = await r.json(); if (!r.ok) throw Error(d.error || '操作失敗');
      if (action === 'info') el('detail').textContent = `${d.messages} messages / ${d.duration_seconds.toFixed(2)} 秒\n` + d.topics.map(t => `${t.topic}: ${t.messages} 件 (${t.type})`).join('\n');
    } catch (e) { el('error').textContent = e.message; }
    finally { busy = false; await poll(); }
  }));
  poll(); setInterval(poll, 2000);
})();
