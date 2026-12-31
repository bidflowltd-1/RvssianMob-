const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const code=fs.readFileSync(require('node:path').join(__dirname,'dashboard.js'),'utf8');
const nodes=new Map();
function node(){return {hidden:false,children:[],textContent:'',dataset:{},replaceChildren(){this.children=[]}}}
function get(id){if(!nodes.has(id))nodes.set(id,node());return nodes.get(id)}
let resets=0,delays=0,now=0;
const instant=node(),trend=node(),links={'#instant':node(),'#trendline':node()};
const env={$:get,document:{querySelector:sel=>links[sel.match(/#(\w+)/)[0]],createElement:node},
 appViews:[{key:'instant',elements:[instant],section:{append(){}}},{key:'trendline',elements:[trend],section:{append(){}}}],
 liveData:null,liveReceived:0,expectedAccount:{account:42,server:'Demo'},performance:{now:()=>now},
 resetTrendlineCache(){},resetInstantView(){resets++},markInstantDelayed(){delays++},instantData:{demo:{account:'Demo:42'}}};
vm.runInNewContext(code.slice(code.indexOf('let premiumViewAccount='),code.indexOf('let signalNodes=')),env);
vm.runInNewContext(code.slice(code.indexOf('function renderPremiumAccess(){'),code.indexOf('function selectView(){')),env);
const grant={premium_tools:true,premium_access:{state:'granted',account:42,server:'Demo'}};
function update(data){env.liveData=data;env.observePremiumAccess(data);env.renderPremiumAccess()}
update(grant);
assert.equal(instant.hidden,false);assert.equal(trend.hidden,false);assert.equal(resets,1);
assert.equal(env.premiumControlReady(),true);
// Fresh authorization but missing or stale quotes never collapse the page.
update({...grant,premium_tools:false,stale:true,error:'Quote reader recovering'});
assert.equal(instant.hidden,false);assert.equal(trend.hidden,false);
assert.equal(env.premiumControlReady(),true);
// Failed connection must leave the document layout intact and lock controls.
now=4000;update({error:'Network timeout',stale:true});
assert.equal(instant.hidden,false);assert.equal(trend.hidden,false);
assert.equal(links['#instant'].hidden,false);assert.equal(resets,1);
assert.equal(env.premiumControlReady(),false);assert.ok(delays>0);
update({premium_tools:false,premium_access:{state:'unavailable',account:null,server:null}});
assert.equal(instant.hidden,false);assert.equal(resets,1);
now=0;update(grant);
assert.equal(instant.hidden,false);assert.equal(resets,1);assert.equal(env.premiumControlReady(),true);
// Authorization denial is not a transient quote delay.
update({premium_tools:false,premium_access:{state:'denied',account:42,server:'Demo'}});
assert.equal(instant.hidden,true);assert.equal(trend.hidden,true);assert.equal(resets,2);
update(grant);assert.equal(instant.hidden,false);
update({premium_tools:true,premium_access:{state:'granted',account:43,server:'Demo'}});
assert.equal(instant.hidden,true);assert.equal(env.premiumControlReady(),false);
env.expectedAccount={account:43,server:'Demo'};env.renderPremiumAccess();
assert.equal(instant.hidden,false);assert.equal(env.premiumControlReady(),true);
console.log('Premium layout continuity, reconnect, action gate, denial and account changes passed');

// Drive the real Instant page renderer with successive responses and an unsaved draft.
const formNodes=new Map();
function formNode(){return {textContent:'',value:'',dataset:{},style:{},children:[],addEventListener(){},
 append(...kids){this.children.push(...kids)},replaceChildren(...kids){this.children=kids},setAttribute(){},
 querySelector(){return this.children.find(n=>n.tag==='b')||formNode()}}}
function formGet(id){if(!formNodes.has(id))formNodes.set(id,formNode());return formNodes.get(id);}
let controlReady=true;
const formEnv={$:formGet,document:{createElement(tag){return {...formNode(),tag}},createTextNode(textContent){return {textContent}}},
 instantPanel:{querySelector:sel=>formGet(sel.slice(1))},location:{hash:'#instant',hostname:'localhost'},
 setText(id,text){formGet(id).textContent=text},expectedAccount:{account:42,server:'Demo'},
 liveData:{premium_tools:true},feedFresh:()=>controlReady,quoteFresh:()=>controlReady,liveClock:()=>1000,marketState:()=>controlReady?'live':'delayed',
 premiumControlReady:()=>controlReady,clearTimeout(){},setTimeout(){return 1},stamp:String};
formEnv.botRuntime={connection:'connected',account:{connected:true,account_type:'demo',account:42,server:'Demo'}};
vm.runInNewContext(code.slice(code.indexOf('function mt5Label('),code.indexOf('async function pollLiveControls(')),formEnv);
vm.runInNewContext(code.slice(code.indexOf('let instantPending='),code.indexOf("instantPanel.querySelector('#instantMode').onchange")),formEnv);
formGet('instantMode').value='demo';
const current={model:'test',status:'Ready',markets:{},demo:{account:'Demo:42',armed:false,count:3,max_lot:.1,group_lots:1,sizing:'fixed',day_limit:120,
 performance:{currency:'USD',markets:{BTCUSDm:{closed:10,wins:5,losses:5,breakeven:0,win_rate:.5,net:1,costs:0,closed_drawdown:0,average_hold_seconds:45,excluded_incomplete:0}}}}};
const run=expr=>vm.runInNewContext(expr,formEnv);
run('instantCurrent=true');formEnv.drawInstant(current);
assert.equal(formGet('instantGroupRisk').value,'0.1');
assert.equal(formGet('instantDailyRisk').value,'0.5');
assert.equal(formGet('instantBtcCount').value,formGet('instantCount').value);current.demo.btc_count=3;
formGet('instantCount').value='10';formGet('instantLot').value='0.1';formGet('instantAutoGroup').checked=true;
formGet('instantGroupLots').value='0.1';
run('previewLots(true)');
assert.equal(formGet('instantGroupLots').value,'1');
assert.equal(formGet('instantGroupLots').disabled,true);
assert.match(formGet('instantLotMath').textContent,/0.1 × 10 = 1 total lots/);
run("drawSizeResult('sizeBTC',{requested_each:.1,requested_total:1,volume:.01,total:.1,reason:'Equity risk limit',estimated_stop_loss:3.6,requested_stop_loss:36,group_risk_budget:3.6,daily_remaining:18,currency:'USD'},sizingForm())");
assert.match(formGet('sizeBTC').textContent,/Requested: 0.1 × 10 = 1 lots.*Estimated approval: 0.01 × 10 = 0.1 lots/);
assert.match(formGet('sizeBTCReason').textContent,/Equity risk limit/);
assert.match(formGet('sizeBTCRisk').textContent,/Planned group stop loss: 3.60 USD/);
formGet('instantAutoGroup').checked=false;
formGet('instantGroupRisk').value='0.25';formGet('instantDailyRisk').value='0.75';
formGet('instantLot').value='0.37';formGet('instantDailyLimit').value='240';run('instantDraftDirty=true');
controlReady=false;formEnv.markInstantDelayed('Network interrupted');
assert.equal(formGet('instantLot').value,'0.37');assert.equal(formGet('instantDailyLimit').value,'240');
assert.equal(formGet('instantGroupRisk').value,'0.25');assert.equal(formGet('instantDailyRisk').value,'0.75');
assert.equal(formGet('sizeBTCRisk').textContent,'');
assert.equal(formGet('instantLot').disabled,false);assert.equal(formGet('instantSave').disabled,true);
assert.equal(formGet('instantDemo').disabled,true);assert.match(formGet('instantPerfStatus').textContent,/Last displayed/);
assert.ok(formGet('instantBtcPerf').children.some(n=>n.textContent==='Completed positions: 10'));
controlReady=true;run('instantCurrent=true');
const daily_guard={blocked:true,reason:'Daily loss limit reached.',currency:'USD',manual:-50,instant:-9,other:-1,net:-60,remaining:0,allowance:50,percent:5};
formEnv.drawInstant({...current,demo:{...current.demo,daily_guard}});
assert.equal(formGet('instantDemo').disabled,true);
assert.match(formGet('instantHostStatus').textContent,/Daily loss limit reached/);
assert.match(formGet('instantDailyLedger').textContent,/Manual -50.00/);
formEnv.drawInstant({...current,demo:{...current.demo,performance:null,day_limit:180}});
assert.equal(formGet('instantDailyLedger').textContent,'');
assert.equal(formGet('instantLot').value,'0.37');assert.equal(formGet('instantDailyLimit').value,'240');
assert.equal(formGet('instantSave').disabled,false);assert.match(formGet('instantPerfStatus').textContent,/Historical snapshot/);
assert.ok(formGet('instantBtcPerf').children.some(n=>n.textContent==='Completed positions: 10'));
formEnv.resetInstantView();
assert.equal(formGet('instantLot').value,'');assert.equal(formGet('instantDailyLimit').value,'120');
assert.equal(formGet('instantGroupRisk').value,'0.1');assert.equal(formGet('instantDailyRisk').value,'0.5');
assert.equal(formGet('instantSave').disabled,true);assert.ok(!formGet('instantBtcPerf').children.some(n=>n.textContent==='Completed positions: 10'));
console.log('Instant draft, enabled inputs, stale history, blocked actions, recovery and private data reset passed');

// Exercise the guard from dashboard.js with the real access + freshness functions.
// A stub for that guard previously hid a missing function on the installed page.
const guardEnv={performance:{now:()=>0}};
vm.runInNewContext(code.slice(code.indexOf('let liveData='),code.indexOf('function quoteFresh(')),guardEnv);
vm.runInNewContext(code.slice(code.indexOf('function instantControlReady(){'),code.indexOf('function sizingForm(){')),guardEnv);
vm.runInNewContext("liveData={account:42,server:'Demo',premium_tools:true,reader_running:true};observePremiumAccess(liveData)",guardEnv);
assert.equal(guardEnv.instantControlReady(),true);
vm.runInNewContext("liveData.stale=true",guardEnv);
assert.equal(guardEnv.instantControlReady(),false);
vm.runInNewContext("liveData.stale=false;expectedAccount={account:43,server:'Demo'}",guardEnv);
assert.equal(guardEnv.instantControlReady(),false);
run('instantCurrent=true');
const study={account:'Demo:42',comparisons:250,trend_120:.5,trend_180:.2,reason:'2m and 3m confirmed · 120s maximum hold.',
  validated:{medium:true,long:false},evidence:'Test comparisons',candidate:{account:'Demo:42',stamp:1000,symbol:'BTCUSDm',direction:1}};
const active={...current,demo:{...current.demo,profile:'superficial'},markets:{BTCUSDm:{decision:'Buy',
  readiness:{available:true,evaluated:true,passed:6,as_of:1000},superficial:study}}};
formEnv.drawInstant(active);
assert.equal(formGet('instantProfile').value,'superficial');
assert.equal(formGet('instantProfileNote').hidden,false);
assert.match(formGet('instantBtcLearn').textContent,/2m up · 3m up · 120s eligible/);
assert.match(formGet('instantBtcDecision').textContent,/Buy · .*120s/);
assert.match(formGet('instantEvidence').textContent,/Test comparisons/);
assert.equal(formGet('instantHistoryPanel').hidden,false);
formEnv.drawInstant({...active,history_training:{status:'running',busy:true,message:'Reading ticks'}});
assert.equal(formGet('instantTrainHistory').disabled,true);
assert.equal(formGet('instantDemo').disabled,true);
assert.equal(formGet('instantHistoryStatus').textContent,'Reading ticks');
formEnv.drawInstant({...active,history_training:{status:'partial',busy:false,results:{
  XAUUSDm:{ticks:0,failed_hours:5},BTCUSDm:{ticks:50000,eligible:280,added:200,days:4,validated:{medium:true,long:false}}
}}});
assert.equal(formGet('instantTrainHistory').disabled,false);
assert.match(formGet('instantHistoryBtc').textContent,/200 new · 280 eligible across 4 UTC days.*120s maximum/);
assert.match(formGet('instantHistoryGold').textContent,/No usable MT5 ticks/);
study.candidate.stamp=990;
formEnv.drawInstant(active);
assert.match(formGet('instantBtcDecision').textContent,/Wait · Waiting for a new signal/);
study.candidate=null;study.trend_180=-.4;study.reason='Waiting for both trends.';
formEnv.drawInstant(active);
assert.match(formGet('instantBtcDecision').textContent,/Wait · Waiting for both trends/);
assert.match(formGet('instantBtcLearn').textContent,/2m up · 3m down/);
formGet('instantProfile').value='standard';run('instantDraftDirty=true');formEnv.drawInstant(active);
assert.equal(formGet('instantProfile').value,'standard');
formEnv.drawInstant({...active,demo:{...active.demo,armed:true}});
assert.equal(formGet('instantProfile').value,'superficial');
assert.equal(formGet('instantProfile').disabled,true);
console.log('Instant guard, Superficial confirmation, expiry, draft and arm lock passed');

// Exercise the real generated markup as well as event rendering and account resets.
const tpl=code.slice(code.indexOf("const instantPanel=document.createElement('article')"),code.indexOf('let instantPending='));
const section={},article={querySelector(selector){
  assert.equal(selector,'#instantIntel');assert.ok(article.innerHTML.includes('id="instantIntel"'));return section;
}};
vm.runInNewContext(tpl,{document:{createElement:()=>article}});
const markup=article.innerHTML+section.innerHTML;
const ids=[...markup.matchAll(/id="([^"]+)"/g)].map(m=>m[1]);
assert.equal(ids.length,new Set(ids).size);
for(const id of formNodes.keys())if(id.startsWith('intel')||/instant(Btc|Gold)(Latest|Result|Reason|Outcome)/.test(id)){
  assert.ok(ids.includes(id),'Missing panel element '+id);
}
assert.match(markup,/Superficial Intelligence/);
const decision={account:'Demo:42',symbol:'BTCUSDm',stamp:999.75,side:'Buy',state:'blocked',profile:'superficial',hold:120,
 reason:'Attempt limit reached for a group of 3. UTC day · 119/120 used.'};
const journal={...active,demo:{...active.demo,armed:true},markets:{BTCUSDm:{...active.markets.BTCUSDm,
  readiness:{...active.markets.BTCUSDm.readiness,trace:[{time:999,passed:6}]},
  superficial:{...study,eligible:250,days:3,required:240}}},
  decisions:{BTCUSDm:[decision,{...decision,stamp:999.25,state:'skipped',reason:'Newer quote.'},
    {...decision,account:'Other:1',reason:'Hidden'}]}};
formEnv.drawInstant(journal);
assert.equal(formGet('intelProfile').textContent,'Superficial · Demo armed');
assert.equal(formGet('intelBtcProgress').value,100);
assert.equal(formGet('intelBtcModel2').textContent,'Validated');
assert.equal(formGet('intelBtcModel3').textContent,'Not validated');
assert.equal(formGet('intelBtcTrend3').textContent,'Down ↓');
assert.match(formGet('instantBtcOutcome').textContent,/Execution blocked/);
assert.match(formGet('instantBtcReason').textContent,/119\/120/);
assert.match(formGet('instantBtcOutcome').textContent,/Previous 6\/6 outcome/);
const traceNodes=[...formGet('instantBtcTrace').children],factorNodes=[...formGet('instantBtcFactorGrid').children];
const perfNodes=[...formGet('instantBtcPerf').children];
journal.demo.exposure={checked_at:1000,positions:0,orders:0,pending:[]};
formEnv.drawInstant(journal);
assert.match(formGet('instantBrokerInventory').textContent,/0 open · 0 pending/);
assert.match(formGet('instantBrokerReconcile').textContent,/outcomes are historical/);
assert.ok(traceNodes.every((node,i)=>formGet('instantBtcTrace').children[i]===node));
assert.ok(factorNodes.every((node,i)=>formGet('instantBtcFactorGrid').children[i]===node));
assert.ok(perfNodes.every((node,i)=>formGet('instantBtcPerf').children[i]===node));
journal.demo.hub_receipt=true;
formEnv.drawInstant(journal);
assert.match(formGet('instantBrokerReconcile').textContent,/unresolved broker receipt/);
journal.demo.hub_receipt=false;
journal.demo.exposure={checked_at:1000,positions:0,orders:1,pending:[{symbol:'BTCUSDm',ticket:12345,source:'Manual'}]};
formEnv.drawInstant(journal);
assert.match(formGet('instantBrokerInventory').textContent,/BTCUSDm #12345 \(Manual\)/);
assert.match(formGet('instantNextGate').textContent,/Broker inventory still has exposure/);
journal.demo.exposure.blocking_orders=0;
journal.demo.exposure.pending[0].blocks_aurum=false;
formEnv.drawInstant(journal);
assert.match(formGet('instantBrokerInventory').textContent,/independent of demo entries/);
assert.match(formGet('instantBrokerReconcile').textContent,/do not block demo entries/);
assert.doesNotMatch(formGet('instantNextGate').textContent,/Broker inventory still has exposure/);
delete journal.demo.exposure;
formEnv.drawInstant(journal);
assert.match(formGet('instantBrokerInventory').textContent,/unavailable or stale/);
assert.match(formGet('instantBrokerInventory').textContent,/Last verified: 0 open · 1 pending/);

assert.equal(formGet('intelBtcRows').children.length,2);
const green=formGet('instantBtcTrace').children.find(b=>b.dataset.inspect==='true');
assert.ok(green);
assert.match(green.title,/119\/120/);
green.onclick();
assert.match(formGet('instantBtcOutcome').textContent,/2 signals/);
assert.match(formGet('instantBtcReason').textContent,/Newer quote/);
assert.doesNotMatch(formGet('instantBtcReason').textContent,/Hidden/);
formGet('intelBtcDetails').open=true;
journal.decisions.BTCUSDm.unshift({...decision,stamp:1000,state:'pending',reason:'Awaiting MT5.'});
formEnv.drawInstant(journal);
assert.match(formGet('instantBtcOutcome').textContent,/Selected/);
// A selected decision remains readable when its second rolls out of the 60s chart/host history.
const savedEvents=journal.decisions.BTCUSDm;
journal.decisions.BTCUSDm=savedEvents.filter(r=>Math.floor(r.stamp)!==999);
formEnv.drawInstant(journal);
assert.match(formGet('instantBtcOutcome').textContent,/Selected.*historical/);
assert.match(formGet('instantBtcReason').textContent,/Newer quote/);
journal.decisions.BTCUSDm=[];
formEnv.drawInstant(journal);
assert.match(formGet('intelBtcSummary').textContent,/Historical 6\/6 history/);
assert.ok(formGet('intelBtcRows').children.length>0);
assert.ok(traceNodes.every((node,i)=>formGet('instantBtcTrace').children[i]===node));
journal.decisions.BTCUSDm=savedEvents;
formEnv.drawInstant(journal);
formGet('instantBtcLatest').onclick();
assert.match(formGet('instantBtcOutcome').textContent,/Confirmation pending/);
journal.decisions.BTCUSDm[0].state='executed';
journal.holds={BTCUSDm:{elapsed:107,limit:120,profile:'superficial'}};
formEnv.drawInstant(journal);
assert.match(formGet('instantBtcOutcome').textContent,/Trade executed/);
assert.match(formGet('intelBtcPlan').textContent,/107s held.*120s max/);
assert.equal(formGet('intelBtcDetails').open,true);
journal.markets.BTCUSDm.superficial={...study,eligible:320,days:2,validated:{}};
formEnv.drawInstant(journal);
assert.equal(formGet('intelBtcProgress').value,66);
assert.equal(formGet('intelBtcModel2').textContent,'Collecting');
run("sizingKey=sizingIdentity(sizingForm());sizingHistory={BTCUSDm:{volume:.01,total:.1,estimated_stop_loss:3.6,currency:'USD',reason:'Equity risk limit'}}");
formEnv.markInstantDelayed();
assert.match(formGet('sizeBTC').textContent,/Last verified.*historical/);
assert.match(formGet('sizeBTCRisk').textContent,/Not a current approval/);
assert.equal(formGet('intelBtcTrend3').textContent,'Waiting');
assert.doesNotMatch(formGet('intelBtcPlan').textContent,/107s/);
formEnv.resetInstantView();
assert.equal(formGet('instantBtcResult').hidden,true);
assert.equal(formGet('instantBtcReason').textContent,'');
assert.doesNotMatch(formGet('sizeBTC').textContent,/Last verified/);
assert.equal(formGet('intelBtcDetails').open,false);
assert.equal(formGet('intelBtcRows').children.length,1);
assert.match(formGet('intelBtcRows').children[0].textContent,/No green signals/);
console.log('Signal history, same-second inspection, review gates, hold evidence and isolation passed');

(async()=>{
  formEnv.token='demo';
  run('instantCurrent=true');
  const archived={...journal,demo:{...journal.demo,armed:true,triangle:true,recent:[
    {time:900,symbol:'BTCUSDm',sent:1,count:1,status:'complete',triangle_close:900,
      timed_exits:[{symbol:'BTCUSDm',time:991,seconds:91,reason:'90s time limit'}]}]},
    decisions:{BTCUSDm:Array.from({length:180},(_,i)=>({...decision,stamp:999-i}))}};
  formEnv.api=async path=>{
    assert.equal(path,'instant-decisions?symbol=BTCUSDm&before=820');
    return {account:decision.account,symbol:decision.symbol,more:false,
      rows:[{...decision,stamp:819,reason:'Saved on prior launch'}]};
  };
  formEnv.drawInstant(archived);
  assert.equal(formGet('instantTriangle').value,'on');
  assert.equal(formGet('instantTriangle').disabled,true);
  assert.match(formGet('instantTimedExit').textContent,/BTCUSDm.*91s held.*90s time limit/);
  assert.equal(formGet('intelBtcOlder').hidden,false);
  await formGet('intelBtcOlder').onclick();
  formEnv.drawInstant(archived);
  assert.equal(formGet('intelBtcRows').children.length,1);
  assert.equal(formGet('intelBtcRows').children[0].children[1].textContent,'Saved on prior launch');
  assert.equal(formGet('intelBtcOlder').hidden,true);
  formGet('intelBtcLatest').onclick();
  assert.equal(formGet('intelBtcRows').children.length,180);
  console.log('Saved pages survive refresh, time exits are visible and armed triangle settings are locked');
})().catch(error=>{console.error(error);process.exitCode=1});
