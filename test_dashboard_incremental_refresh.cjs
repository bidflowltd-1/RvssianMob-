const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const code=fs.readFileSync(require('node:path').join(__dirname,'dashboard.js'),'utf8');
const nodes=new Map();
function node(tag='div'){return {tag,dataset:{},children:[],textContent:'',value:'',append(...xs){this.children.push(...xs)},replaceChildren(...xs){this.children=xs;},setAttribute(){}};}
function get(id){if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);}
const pair={account:42,server:'Demo'},other={account:43,server:'Demo'};
const accountKey=a=>a?.account!=null&&a.server?JSON.stringify([a.account,a.server]):null;
const env={$:get,accountKey,signalNodes:[],document:{createElement:node},setText:(id,t)=>get(id).textContent=String(t),expectedAccount:pair,
  liveData:null,feedFresh:()=>false,liveClock:()=>100,stamp:String,priceText:(symbol,v)=>String(v),sourceBadge:source=>{const n=node('span');n.textContent=source;return n;},
  renderRegimes(){},renderAutopsy(){},tradeTable(parent){parent.append(node('table'));}};
vm.runInNewContext(code.slice(code.indexOf('let marketReportCacheKey='),code.indexOf('const quoteContainers=')),env);
const report=(a,marker)=>({...a,context:{},model:{},strategies:[],marker});
const first=env.retainMarketReports({XAUUSDm:report(pair,'gold'),BTCUSDm:report(pair,'btc')},accountKey(pair));
assert.equal(first.XAUUSDm.marker,'gold');assert.equal(first.BTCUSDm.marker,'btc');
const delayed=env.retainMarketReports({XAUUSDm:{...pair,error:'temporary'}},accountKey(pair));
assert.equal(delayed.XAUUSDm.marker,'gold');assert.equal(delayed.BTCUSDm.marker,'btc');
assert.equal(vm.runInNewContext('delayedMarketReports.size',env),2);
const recovered=env.retainMarketReports({XAUUSDm:report(pair,'gold2'),BTCUSDm:report(other,'wrong account')},accountKey(pair));
assert.equal(recovered.XAUUSDm.marker,'gold2');assert.equal(recovered.BTCUSDm.marker,'btc');
assert.equal(vm.runInNewContext('delayedMarketReports.has("BTCUSDm")',env),true);
const failure=env.retainMarketReports({BTCUSDm:{...pair,error:'BTCUSDm · H1 history unavailable'}},accountKey(pair));
assert.equal(failure.BTCUSDm.marker,'btc');
assert.match(failure.BTCUSDm.historyDelay,/H1 history/);
assert.equal(env.retainMarketReports({BTCUSDm:report(pair,'fresh')},accountKey(pair)).BTCUSDm.historyDelay,undefined);
const switched=env.retainMarketReports({BTCUSDm:report(pair,'old account')},accountKey(other));
assert.equal(switched.XAUUSDm,undefined);assert.equal(switched.BTCUSDm,undefined);
console.log('Incremental market analysis: preserve verified reports, mark delayed and isolate accounts passed');

vm.runInNewContext(code.slice(code.indexOf('let lastTrades=null;'),code.indexOf('function sourceBadge(')),env);
vm.runInNewContext(code.slice(code.indexOf('function renderTrades(data)'),code.indexOf('const trainingPanel=')),env);
const trade={ticket:11,symbol:'BTCUSDm',side:'Buy',volume:.1,profit:1,swap:0,entry:20,current:21,stop:19,target:23,opened:90,source:'Manual'};
const data={...pair,currency:'USD',positions:[trade],orders:[],deals:[],history_from:1,history_total:0,updated_at:100};
env.renderTrades(data);
const list=get('runningTrades'),card=list.children[2],heading=list.children[0],history=get('executedTrades').children[0];
env.renderTrades({...data,positions:[{...trade,profit:2,current:22}]});
assert.equal(list.children[2],card);assert.equal(list.children[0],heading);assert.match(card._profit.textContent,/2.00 USD/);
assert.equal(get('executedTrades').children[0],history);
env.renderTrades({error:'temporary'});
env.renderTrades({...pair,positions:[{...trade,profit:9}]});
assert.equal(list.children[2],card);assert.match(get('tradeAccountStatus').textContent,/history update delayed/);
env.expectedAccount=other;env.renderTrades(data);
assert.equal(list.children.length,0);assert.equal(get('executedTrades').children.length,0);
assert.match(get('tradeAccountStatus').textContent,/matching account/);
console.log('Open trade cards update in place; history survives a temporary failure and clears for account changes');

env.expectedAccount=pair;
const bot='Aurum Instant Scalp';
const demo_review={starts:{[bot]:5000},results:{[bot]:{BTCUSDm:{count:1,wins:1,losses:0,net:4}}}};
const old={source:bot,time_msc:5000,volume:1},recent={...old,time_msc:5001};
let review;
env.renderAutopsy=d=>{review=d.review};
const sample={...data,demo_review,deals:[old],review:{positions:[{source:bot,closed_msc:5001},{source:bot,closed_msc:4999}]}};
env.renderTrades(sample);
assert.equal(review.positions.length,1);
assert.match(get('reviewCards').children[2].children[2].textContent,/1 closed/);
assert.match(get('executedTrades').children[0].textContent,/No executions/);
assert.equal(get('runningTrades').children.length,3);
env.renderTrades({...sample,deals:[recent]});
assert.equal(get('executedTrades').children[0].tag,'table');
env.renderTrades({...sample,demo_review:{...demo_review,starts:{}}});
assert.equal(review.positions.length,2);
assert.equal(get('restoreReview').disabled,true);
