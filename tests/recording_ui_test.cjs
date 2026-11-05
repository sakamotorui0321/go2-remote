const vm = require('node:vm');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const nodes = {};
for (const name of ['recording-detail', 'recording-status', 'recording-error', 'record-start', 'record-stop', 'record-restart']) {
  nodes[name] = {disabled:true, textContent:'', addEventListener(_, fn) { this.click = fn; }};
}
let state = {available:true, root:'/robot/recordings', session:null}, interval, fail = false;
const requests = [];
const context = {AbortSignal, document:{
  querySelector: s => nodes[s.slice(1)],
  querySelectorAll: () => [{value:'front'}, {value:'rgb'}]
}, setInterval: fn => { interval = fn; }, fetch: async (url, options) => {
  if (fail) throw new Error('disconnected');
  if (options?.method === 'POST') {
    const request = JSON.parse(options.body);
    requests.push(request);
    assert.equal(options.headers['X-Go2-Control'], '1');
    state.session = {id:'date_time', state:request.action === 'stop' ? 'stopped' : 'recording', counts:{front:3}, errors:{}};
  }
  return {ok:true, json:async () => state};
}};
(async () => {
  vm.runInNewContext(fs.readFileSync('go2_remote/web/recording.js', 'utf8'), context);
  await new Promise(setImmediate);
  assert.equal(nodes['record-start'].disabled, false);
  assert.equal(nodes['record-stop'].disabled, true);
  await nodes['record-start'].click();
  assert.deepEqual(requests[0], {action:'start',sources:['front','rgb']});
  assert.equal(nodes['record-start'].disabled, true);
  assert.equal(nodes['record-restart'].disabled, false);
  fail = true;
  await interval();
  assert.match(nodes['recording-status'].textContent, /状態不明/);
  assert.equal(nodes['record-stop'].disabled, true);
  fail = false;
  await interval();
  assert.equal(nodes['record-stop'].disabled, false);
  await nodes['record-restart'].click();
  assert.equal(requests[1].action, 'restart');
  await nodes['record-stop'].click();
  assert.equal(nodes['record-start'].disabled, false);
  state = {available:false};
  await interval();
  assert.equal(nodes['record-start'].disabled, true);
  console.log('Recording start, rotate, stop, disconnect recovery and unavailable UI passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
