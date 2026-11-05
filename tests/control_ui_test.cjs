// Dependency-free browser state-machine tests. No ROS or robot connections.
const vm = require('node:vm');
const fs = require('node:fs');
const assert = require('node:assert/strict');
function fixture() {
  class Element {
    constructor() { this.handlers = {}; this.disabled = true; this.textContent = ''; this.dataset = {}; this.classList = {add(){}, remove(){}}; }
    addEventListener(name, fn) { (this.handlers[name] ||= []).push(fn); }
    async fire(name, event = {}) { for (const fn of this.handlers[name] || []) await fn({button:0, pointerId:1, preventDefault(){}, ...event}); }
    replaceChildren(...options) {this.value=options[0]?.value || '';}
    setPointerCapture() {}
  }
  const nodes = Object.fromEntries(['motion-state','motion-unlock','route-tab','buttons-tab','route-select','route-description','route-start'].map(id => [id,new Element()]));
  const forward = new Element(); forward.dataset.motion = 'forward';
  const stop = new Element(), window = new Element(), document = new Element();
  document.querySelector = s => nodes[s.slice(1)];
  document.querySelectorAll = s => s === '[data-motion]' ? [forward] : [stop];
  const pending = [], requests = [], timers = new Map(); let timerId = 0;
  const context = {Option:class {constructor(name,value){this.value=value;}}, window, document, AbortController,
    setTimeout: (fn, ms) => {timers.set(++timerId, {fn, ms}); return timerId;}, clearTimeout: id => timers.delete(id),
    fetch: (_, opts) => { requests.push(JSON.parse(opts.body)); return new Promise((resolve,reject) => pending.push({resolve, reject})); }};
  vm.runInNewContext(fs.readFileSync('go2_remote/web/control.js','utf8'), context);
  async function reply(value) { pending.shift().resolve({ok:true,json:async()=>value}); await new Promise(setImmediate); }
  async function unlock() { const action = nodes['motion-unlock'].fire('click'); await reply({mode:'dry-run',busy:false,routes:[{id:'short',name:'short'}]}); await action; }
  return {nodes, forward, stop, window, document, pending, requests, timers, reply, unlock};
}
(async () => {
  let f = fixture(); await f.unlock();
  let held = f.forward.fire('pointerdown');
  await f.forward.fire('pointerup');
  await f.reply({token:'a',nonce:'1',mode:'dry-run'});
  assert.equal(f.requests.at(-1).action,'stop');
  assert.equal(f.requests.filter(r=>r.action==='hold').length,0,'release before arm must never move');
  await f.reply({stopped:true}); await held;

  f = fixture(); await f.unlock(); held = f.forward.fire('pointerdown');
  await f.reply({token:'b',nonce:'2',mode:'dry-run'});
  assert.equal(f.requests.at(-1).action,'hold');
  await f.window.fire('blur');
  assert.equal(f.requests.at(-1).action,'stop');
  await f.reply({token:'b',nonce:'3',mode:'dry-run'});
  await f.reply({stopped:true}); await held;
  assert.equal(f.forward.disabled,false);
  assert.equal([...f.timers.values()].filter(t=>t.ms===50).length,0,'late reply must not restart heartbeat');

  f = fixture(); await f.unlock(); held = f.forward.fire('pointerdown');
  await f.reply({token:'c',nonce:'4',mode:'dry-run'});
  f.pending.shift().reject(new Error('network lost')); await new Promise(setImmediate);
  assert.equal(f.forward.disabled,false); assert.equal(f.requests.at(-1).action,'stop');
  await f.reply({stopped:true}); await held;
  f = fixture(); await f.unlock();
  const start = f.nodes['route-start'];
  await start.fire('click');
  await f.reply({token:'r',nonce:'1'});
  assert.equal(f.requests.at(-1).route,'short');
  await start.fire('pointerup');
  assert.equal(f.requests.at(-1).action,'hold');
  await f.reply({token:'r',nonce:'2',stage:'waiting'});
  await f.stop.fire('click');
  assert.equal(f.requests.at(-1).action,'stop');
  assert.equal([...f.timers.values()].filter(t=>t.ms===50).length,0);
  console.log('3 UI race/disconnect tests passed');
})().catch(error => { console.error(error); process.exitCode=1; });
