const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const nodes = new Map();
function node(id) {
  if (!nodes.has(id)) nodes.set(id, {
    disabled: true, value: '', options: [], observers: [], textContent: '',
    addEventListener(_, fn) { this.run = fn; },
    click() { if (!this.disabled) return this.run(); },
    replaceChildren() {}, querySelectorAll() { return [{value:'/cloud'}]; }
  });
  return nodes.get(id);
}
const state = {recording:false, bags:false}, sent = [];
let rejectBag = false;
const ctx = {document:{getElementById:node,querySelector:s=>node(s.slice(1)),
  querySelectorAll:()=>[{value:'rgbd'}]}, AbortSignal,setInterval(){},
  MutationObserver: class { constructor(fn){this.fn=fn;} observe(el){el.observers.push(this.fn);} },
  async fetch(url, opts) {
    const key = url.split('/').pop();
    if(opts.method === 'POST'){
      const {action} = JSON.parse(opts.body);
      sent.push([key,action]);
      if(rejectBag && key==='bags') return {ok:false,json:async()=>({error:'disk full'})};
      state[key] = action !== 'stop';
    }
    return {ok:true,json:async()=>({available:true, topics:[],bags:[],root:'/logs',
      session:state[key]?{state:'recording',id:'test',counts:{},errors:{}}:null})};
  }};
async function settle(){
  await new Promise(setImmediate);
  for(const el of nodes.values()) el.observers.forEach(fn=>fn());
}
(async()=>{
  for(const file of ['recording','bags']) vm.runInNewContext(fs.readFileSync('go2_remote/web/'+file+'.js','utf8'),ctx);
  await settle();
  node('pair-start').click();
  assert.deepEqual(sent,[['recording','start'],['bags','record']]);
  await settle();
  node('pair-stop').click();
  assert.deepEqual(sent.slice(2),[['recording','stop'],['bags','stop']]);
  await settle();
  rejectBag=true;
  node('pair-start').click();
  await settle();
  assert.equal(node('bag-error').textContent,'disk full');
  assert.equal(node('record-stop').disabled,false);
  assert.equal(node('pair-start').disabled,true);
  await node('record-stop').click();
  assert.equal(state.recording,false);
  console.log('Paired start/stop and partial failure recovery passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
