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
vm.runInNewContext(code.slice(code.indexOf('let instantPending='),code.indexOf("instantPanel.querySelector('#instantMode').onchange")),formEnv);
formGet('instantMode').value='demo';
const current={model:'test',status:'Ready',markets:{},demo:{account:'Demo:42',armed:false,count:3,max_lot:.1,group_lots:1,sizing:'fixed',day_limit:120,
 performance:{currency:'USD',markets:{BTCUSDm:{closed:10,wins:5,losses:5,breakeven:0,win_rate:.5,net:1,costs:0,closed_drawdown:0,average_hold_seconds:45,excluded_incomplete:0}}}}};
const run=expr=>vm.runInNewContext(expr,formEnv);
run('instantCurrent=true');formEnv.drawInstant(current);
formGet('instantLot').value='0.37';formGet('instantDailyLimit').value='240';run('instantDraftDirty=true');
controlReady=false;formEnv.markInstantDelayed('Network interrupted');
assert.equal(formGet('instantLot').value,'0.37');assert.equal(formGet('instantDailyLimit').value,'240');
assert.equal(formGet('instantLot').disabled,false);assert.equal(formGet('instantSave').disabled,true);
assert.equal(formGet('instantDemo').disabled,true);assert.match(formGet('instantPerfStatus').textContent,/Last displayed/);
assert.ok(formGet('instantBtcPerf').children.some(n=>n.textContent==='Completed positions: 10'));
controlReady=true;run('instantCurrent=true');
formEnv.drawInstant({...current,demo:{...current.demo,performance:null,day_limit:180}});
assert.equal(formGet('instantLot').value,'0.37');assert.equal(formGet('instantDailyLimit').value,'240');
assert.equal(formGet('instantSave').disabled,false);assert.match(formGet('instantPerfStatus').textContent,/Historical snapshot/);
assert.ok(formGet('instantBtcPerf').children.some(n=>n.textContent==='Completed positions: 10'));
formEnv.resetInstantView();
assert.equal(formGet('instantLot').value,'');assert.equal(formGet('instantDailyLimit').value,'120');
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
