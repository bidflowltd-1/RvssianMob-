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

const panel=nodes.get('hubRiskPanel');
panel.dataset={};
context.$=id=>nodes.get(id);
context.setText=(id,v)=>nodes.get(id).textContent=v;
const h={demo:true,account:'demo:1',currency:'USD',instant:{daily_risk_percent:0.5},
  demo_risk:{cap:3,opening:1000,net:-12,standard:1,owners:[0,0,-2,-10]}};
context.showDemoRisk(h,true,[false,false,false]);
assert.match(nodes.get('hubRiskSummary').textContent,/18.00 USD left/);
assert.match(nodes.get('hubRiskSummary').textContent,/Instant -2.00 USD · 3.00 USD left/);
assert.equal(nodes.get('saveHubCap').disabled,false);
nodes.get('hubCap').value='1';
context.showDemoRisk(h,true,[false,true,false]);
assert.equal(nodes.get('hubCap').value,'1');
assert.equal(nodes.get('saveHubCap').disabled,true);
context.showDemoRisk({...h,demo:false},true,[]);
assert.equal(panel.hidden,true);
assert.equal(nodes.get('hubRiskSummary').textContent,'');
