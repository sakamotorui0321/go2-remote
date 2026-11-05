(() => {
  const el = id => document.getElementById(`bag-${id}`);
  let busy = false, initialized = false;
  const buttons = ['record', 'stop', 'info'];
  function render(data) {
    const active = ['recording', 'playing'].includes(data.session?.state);
    buttons.forEach(id => { el(id).disabled = busy || !data.available || (id === 'stop' ? !active : active); });
    if (!data.available) { el('status').textContent = 'GO2への直接接続とrosbag2が必要です。'; return; }
    if (!initialized) {
      data.topics.forEach(topic => {
        const label = document.createElement('label'), input = document.createElement('input');
        input.type = 'checkbox'; input.value = topic; input.checked = true;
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
    if (!el('list').value) { el('info').disabled = true; }
    el('status').textContent = ({recording:'● 記録中', playing:'再生中', stopped:'停止済み', error:'保存エラーで停止'})[data.session?.state] || data.session?.state || '待機中';
    el('path').textContent = `保存先: ${data.root}\n` + (data.session ? `${data.session.state}: ${data.session.id}\n${data.session.error || ''}` : '未開始');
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
        body: JSON.stringify({action, id: el('list').value,
          topics: [...el('topics').querySelectorAll('input:checked')].map(i => i.value)}), signal: AbortSignal.timeout(20000)});
      const d = await r.json(); if (!r.ok) throw Error(d.error || '操作失敗');
      if (action === 'info') el('detail').textContent = `${d.messages} messages / ${d.duration_seconds.toFixed(2)} 秒\n` + d.topics.map(t => `${t.topic}: ${t.messages} 件 (${t.type})`).join('\n');
    } catch (e) { el('error').textContent = e.message; }
    finally { busy = false; await poll(); }
  }));
  poll(); setInterval(poll, 2000);
})();

// Dispatch both independent requests in the same browser event.
(() => {
  const byId = id => document.getElementById(id);
  for (const [action, ids] of [['start',['record-start','bag-record']], ['stop',['record-stop','bag-stop']]]) {
    const pair = byId('pair-' + action), targets = ids.map(byId);
    const ready = () => targets.every(button => !button.disabled);
    const refresh = () => { pair.disabled = !ready(); };
    const observer = new MutationObserver(refresh);
    targets.forEach(button => observer.observe(button, {attributes:true, attributeFilter:['disabled']}));
    pair.addEventListener('click', () => {
      if (!ready()) return;
      pair.disabled = true;
      targets.forEach(button => button.click());
    });
    refresh();
  }
})();

(() => {
  const status = ['recording-status','bag-status'].map(id => document.getElementById(id));
  const update = () => {
    document.getElementById('capture-indicator').textContent = status.filter(el => el.textContent.startsWith('●')).map(el => el.id === 'bag-status' ? '● bag記録中' : '● 本体録画中').join(' / ');
  };
  const observer = new MutationObserver(update);
  status.forEach(el => observer.observe(el,{childList:true,subtree:true,characterData:true}));
})();
