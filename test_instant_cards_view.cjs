const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync(require('node:path').join(__dirname,'dashboard.js'),'utf8');
const markup=source.slice(source.indexOf("const instantPanel=document.createElement"),source.indexOf('let instantPending='));
const nodes={};
const get=id=>{
  assert.ok(markup.includes('id="'+id+'"'),id);
  return nodes[id]??={dataset:{}};
};
let now=1000,online=true;
const bounds={lower:49010.1,upper:49300.06,closed:960};
const base={strategy:'normal',reason:'Six checks passed',side:'Buy',limit:120,as_of:1000,opened:920,count:2};
const data={demo:{account:'Demo:42',triangle:true,exposure:{checked_at:1000},open_by_symbol:{XAUUSDm:2,BTCUSDm:1}},
  holds:{XAUUSDm:base,BTCUSDm:{...base,strategy:'triangle',reason:'M2 resistance',side:'Sell',levels:bounds,limit:90,opened:990,count:1}}};
const env={instantData:data,instantCurrent:true,expectedAccount:{account:42,server:'Demo'},instantControlReady:()=>online,
  liveData:{scalp_reader_running:true,scalp_sampled_at:1000,scalp:{markets:{BTCUSDm:{triangle_levels:{...bounds,lower:48555}}}}},
  priceText:(s,v)=>v.toFixed(2),liveClock:()=>now,quoteFresh:()=>online,marketState:()=>'delayed',
  $:get,setText:(id,v)=>get(id).textContent=v};
vm.runInNewContext(source.slice(source.indexOf('function renderInstantPositions()'),source.indexOf('function drawInstant(data)')),env);
const draw=env.renderInstantPositions;
const read=id=>get('instant'+id).textContent;
draw();
assert.equal(read('GoldStrategy'),'Normal Instant');
assert.equal(read('GoldSide'),'Open · Buy × 2');
assert.equal(read('GoldRemaining'),'00:40 left');
assert.match(read('GoldCheckpoint'),/10s/);
assert.equal(read('BtcStrategy'),'M2 triangle');
assert.equal(read('BtcWhy'),'M2 resistance');
assert.equal(read('BtcSupport'),'49010.10');
assert.equal(read('BtcResistance'),'49300.06');
assert.equal(read('BtcRemaining'),'01:20 left');
now+=2;draw();assert.equal(read('BtcRemaining'),'01:18 left');
now=1012;draw();assert.match(read('GoldCheckpoint'),/Extension/);
base.opened=890; base.limit=180; draw();assert.equal(read('GoldRemaining'),'00:58 left');
base.limit=120;draw();assert.equal(read('GoldRemaining'),'Checking exit');
assert.match(read('GoldCheckpoint'),/Waiting for MT5/);
base.limit=300;base.gates=[{seconds:150,gain:.75,lock:.35}];draw();
assert.match(read('GoldCheckpoint'),/28s.*0.75R.*0.35R/);
assert.equal(read('GoldRemaining'),'02:58 left');
base.strategy='zone';base.limit=480;base.gates=[{seconds:300,gain:1.25,lock:.85}];draw();
assert.equal(read('GoldStrategy'),'Zone recovery');
assert.equal(read('GoldRemaining'),'05:58 left');
assert.match(read('GoldCheckpoint'),/178s.*1.25R.*0.85R/);
base.limit=10800;draw();
assert.equal(read('GoldRemaining'),'02:57:58 left');
assert.match(read('GoldPlan'),/3h max/);
base.limit=1800;draw();
assert.equal(read('GoldRemaining'),'27:58 left');
now=1022;draw();assert.equal(read('GoldRemaining'),'');assert.equal(read('BtcSupport'),'');
now=1000;data.holds.BTCUSDm.levels=null;draw();
assert.equal(read('BtcSupport'),'');assert.match(read('BtcContext'),/unavailable/);
delete data.holds.BTCUSDm;draw();
assert.equal(read('BtcStrategy'),'Verifying position');
assert.equal(read('BtcRemaining'),'');
data.demo.open_by_symbol.BTCUSDm=0;draw();
assert.equal(read('BtcStrategy'),'No open Instant trade');
assert.equal(read('BtcSupport'),'48555.00');
now+=4;draw();assert.equal(read('BtcSupport'),'');
online=false;draw();assert.equal(read('GoldWhy'),'');assert.equal(read('GoldRemaining'),'');
online=true;env.expectedAccount.account=22;draw();assert.equal(read('GoldSide'),'');
assert.equal(read('BtcContext'),'');
console.log('Instant position badges, frozen boundaries, 90/120/180 clocks, stale and account resets passed');
env.expectedAccount.account=42;
data.demo.receipts_by_symbol={BTCUSDm:{side:'Sell',time:1001,outstanding:true,orders:[
  {order:8801,deal:7702,ticket:8801,accepted_at:1001,volume:.02,confirmed:true}
]}};
draw();
assert.equal(read('BtcStrategy'),'Verifying position');
assert.match(read('BtcReceipt'),/order #8801 · deal #7702/);
data.demo.display_positions_at=1004;draw();
assert.equal(read('BtcStrategy'),'No open Instant trade');
assert.match(read('BtcReceipt'),/1\/1 receipts verified/);
env.expectedAccount.account=83;draw();
assert.equal(read('BtcReceipt'),'');
