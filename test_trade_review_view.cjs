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

