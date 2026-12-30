const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const code=fs.readFileSync(require('node:path').join(__dirname,'dashboard.js'),'utf8');
function node(tag){
  return {tag,value:'',children:[],append(...kids){this.children.push(...kids)},replaceChildren(){this.children=[]}};
}
const nodes={};
const $=key=>nodes[key]??=node('div');
const env={$,document:{createElement:node},expectedAccount:{account:1,server:'A'},stamp:String,
 priceText:(s,v)=>String(v),liveClock:()=>3601,quoteFresh:s=>s==='BTCUSDm',
 liveData:{scalp:{markets:{BTCUSDm:{regime:{as_of:3600,trend:'Uptrend',pace:'Normal',efficiency:.8,ratio:1}}}}},
 tradeTable:(el,caption,heads,rows)=>el.append({caption,heads,rows})};
vm.runInNewContext(code.slice(code.indexOf('function renderRegimes'),code.indexOf('function renderTrades')),env);
env.renderRegimes();
assert.match(nodes.marketGold.textContent,/Waiting/);
assert.match(nodes.marketBitcoin.textContent,/Uptrend/);
env.liveClock=()=>3661;env.renderRegimes();
assert.match(nodes.marketBitcoin.textContent,/Waiting/);
const report={account:1,server:'A',currency:'USD',review:{excluded:0,total:1,positions:[
 {position:'15',symbol:'BTCUSDm',source:'Aurum Scalp',side:'Sell',volume:.01,net:-.2,costs:-.3,gross:.1,
  reason:'Stop loss',regime:{trend:'Uptrend',pace:'Normal'}}]}};
const content=()=>JSON.stringify(nodes.tradeReview.children);
env.renderAutopsy(report);
assert.match(content(),/turned a gross gain/);
assert.match(content(),/Against trend/);
$('tradeMarket').value='XAUUSDm';env.renderAutopsy(report);
assert.doesNotMatch(content(),/Stop loss/);
$('tradeMarket').value='';$('tradeSource').value='Manual';env.renderAutopsy(report);
assert.doesNotMatch(content(),/Stop loss/);
$('tradeSource').value='';env.renderAutopsy({...report,account:2});
assert.match(content(),/Waiting for matching/);
console.log('Review UI tests passed');


const sample={...report,performance_lab:{unmatched:{BTCUSDm:3},rows:[
  {symbol:'BTCUSDm',source:'Aurum Instant Scalp',setup:'M2 triangle · Superficial',count:4,
   days:2,net:-2,win_rate:2/3,wins:2,losses:1,break_even:.8,costs:-.3,average_win:1,average_loss:-4},
  {symbol:'XAUUSDm',source:'Aurum Main',setup:'Aurum Main',count:7,days:3,net:5,without_best:-1,wins:4,losses:3}]}};
const lab=()=>JSON.stringify(nodes.performanceLab.children);
env.renderAutopsy(sample);
assert.match(lab(),/M2 triangle · Superficial/);
assert.match(lab(),/Losses outweighed/);
assert.match(lab(),/66.7% \/ 80.0%/);
assert.match(lab(),/3 closed Instant positions excluded/);
assert.match(lab(),/Removing one win/);
const first=nodes.performanceLab.children;
env.renderAutopsy(JSON.parse(JSON.stringify(sample)));
assert.equal(nodes.performanceLab.children,first);
env.renderAutopsy({...sample,server:'different'});
assert.doesNotMatch(lab(),/M2 triangle/);
env.renderAutopsy(sample);
assert.match(lab(),/M2 triangle/);
assert.match(content(),/Stop loss/);
$('tradeMarket').value='XAUUSDm';env.renderAutopsy(sample);
assert.doesNotMatch(lab(),/M2 triangle|positions excluded/);
$('tradeMarket').value='';$('tradeSource').value='Manual';env.renderAutopsy(sample);
assert.doesNotMatch(lab(),/M2 triangle|positions excluded/);
assert.match(lab(),/See Trade Autopsy/);
console.log('Performance Lab filtering, diagnosis, refresh and account guard passed');
