const assert=require('node:assert/strict');
const vm=require('node:vm');
const src=require('node:fs').readFileSync(__dirname+'/dashboard.js','utf8');
const nodes={};
const $=id=>nodes[id]??={dataset:{},firstElementChild:{},lastElementChild:{},replaceChildren(){}};
const plan={symbol:'XAUUSDm',direction:1,entry:100,zone:[99,101],stop:98,target:104,time:35940};
const key='fib-balanced';
const gold={session:'London',trace:{closed:36000,trends:[1,1],side:1,m1:true,m2:true,retrace:.65},
  setups:{[key]:plan},signals:{[key]:plan}};
const liveData={scalp_sampled_at:36000,scalp_reader_state:'current',scalp:{daily_count:2,daily_limit:5,
  markets:{XAUUSDm:gold,BTCUSDm:{session:'London',trace:{closed:36000,trends:[1,-1],wait:'Direction mismatch'}}}}};
const ctx={$,setText:(id,s)=>$(id).textContent=s,feedFresh:()=>true,quoteFresh:()=>true,
  liveClock:()=>36000,liveData,scalpEnabled:true,scalpVariant:{value:key},scalpNames:{},
  accountKey:()=>null,expectedAccount:null,scalpReviewKey:null,scalpReviewSignature:'',
  scalpReviewHistory:{},stamp:String,priceText:(_,p)=>String(p)};
vm.runInNewContext(src.slice(src.indexOf('function scalpSteps'),src.indexOf('async function renderScalpResearch')),ctx);
ctx.renderScalpSignal();
assert.equal($('scalpSignalState').textContent,'Signal ready');
assert.match($('scalpSignalLevels').textContent,/SL 98 · TP 104/);
assert.equal($('scalpSignalStep2').lastElementChild.textContent,'65.0%');
assert.equal($('btcScalpSignal').textContent,'Direction mismatch');
assert.match($('scalpQuota').textContent,/2 \/ 5/);
liveData.scalp_sampled_at-=4;
ctx.renderScalpSignal();
assert.equal($('scalpSignalState').textContent,'No analysis');
assert.equal($('scalpSignalLevels').textContent,'');
assert.equal($('scalpSignalStep2').lastElementChild.textContent,'—');
liveData.scalp_sampled_at+=4;
gold.signals={};
gold.blocked={[key]:'Outside zone'};
ctx.renderScalpSignal();
assert.equal($('scalpSignalState').textContent,'Filtered');
assert.equal($('scalpSignal').textContent,'Outside zone');
ctx.scalpVariant.value='daily';
ctx.renderScalpSignal();
assert.equal($('scalpSignalState').textContent,'No selection');
