// Run with node test_engine_hub_startup.cjs. No MT5 or browser session needed.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname,'dashboard.js'),'utf8');
const start = source.indexOf('const hub=document.createElement');
const end = source.indexOf('const appViews=',start);
assert.ok(start>=0 && end>start);
const nodes = new Map();
const detached = {
  set innerHTML(html) {
    for (const [,id] of html.matchAll(/id="([^"]+)"/g)) nodes.set(id,{});
  },
  querySelector(selector){return nodes.get(selector.slice(1)) || null;}
};
const context = {
  document:{createElement:()=>detached,getElementById:()=>null},
  $:()=>null, setInterval:()=>0
};
vm.runInNewContext(source.slice(start,end),context);
for (const id of ['hb0','hb1','hb2','hubStop']) {
  assert.equal(typeof nodes.get(id)?.onclick,'function',id);
}
assert.ok(source.slice(end).includes('elements:[hub]'));
assert.ok(source.slice(end).includes('appearancePanel,'));
console.log('Detached Engine Hub startup passed');
