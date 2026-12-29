const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const code=fs.readFileSync(path.join(__dirname,'dashboard.js'),'utf8');
assert.equal(code.split('id="instantTrainHistory"').length,2);
assert.equal(code.split('id="instantHistory"').length,2);
const ids=['instantCapLabel','instantTriangle','instantTrainHistory','instantProfile','instantProfileNote','instantLot','instantCount','instantBtcCount','instantGroupLots','instantAutoGroup','instantAutoGroupLabel','instantGroupRisk','instantDailyRisk','instantLotMath','instantRiskPolicy','instantSizing','instantDailyLimit','instantLotLabel','sizeGold','sizeBTC','sizeGoldRisk','sizeBTCRisk','sizeGoldReason','sizeBTCReason','sizeNote','instantMatchGroup','instantSave','instantMode'];
const nodes=Object.fromEntries(ids.map(id=>[id,{value:'',addEventListener(){}}]));
for(const id of ['approveXAUUSDm','approveBTCUSDm','pauseXAUUSDm','pauseBTCUSDm','instantEndSession'])nodes[id]={value:'',addEventListener(){}};
const account={server:'Demo',account:42};
Object.assign(nodes.instantLot,{value:'0.2'});nodes.instantBtcCount.value='2';nodes.instantCount.value='3';nodes.instantGroupLots.value='0.1';
nodes.instantTriangle.value='on';nodes.instantProfile.value='superficial';nodes.instantSizing.value='fixed';nodes.instantDailyLimit.value='240';nodes.instantMode.value='demo';nodes.instantGroupRisk.value='0.25';nodes.instantDailyRisk.value='0.75';
let requests=[],notices=[];
const env={$:id=>nodes[id],instantPanel:{querySelector:s=>nodes[s.slice(1)]},instantData:{demo:{
  account:'Demo:42',armed:false,btc_count:2,max_position_lots:1,max_group_lots:1,max_day_limit:1200,
}},instantPending:false,instantCurrent:true,premiumControlReady:()=>true,feedFresh:()=>true,liveData:{premium_tools:true},instantGeneration:0,token:'session',instantDraftDirty:false,sizingRevision:0,sizingTimer:null,sizingKey:'',sizingRequest:null,sizingHistory:{},expectedAccount:account,
location:{hash:'#instant',hostname:'localhost'},setText:(id,value)=>nodes[id].textContent=value,
clearTimeout(){},setTimeout(){return 1},notice:s=>notices.push(s),pollInstant:async()=>{},
api:async(route,body)=>{requests.push({route,body});return {account:body.account,armed:false,...body}},
drawInstant:data=>{env.instantData=data}};
vm.runInNewContext(code.slice(code.indexOf('function instantControlReady(){'),code.indexOf('function drawInstantMode(){')),env);
const evaluate=s=>vm.runInNewContext(s,env);
assert.equal(evaluate('sizingError(sizingForm())'),'');
evaluate('previewLots(true)');
assert.match(nodes.instantLotMath.textContent,/Request exceeds the group ceiling/);
assert.equal(nodes.instantMatchGroup.disabled,false);
nodes.instantMatchGroup.onclick();
assert.equal(nodes.instantGroupLots.value,'0.6');
assert.doesNotMatch(nodes.instantLotMath.textContent,/Request exceeds the group ceiling/);
nodes.instantAutoGroup.checked=true;
nodes.instantGroupLots.value='0.1';
evaluate('previewLots(true)');
assert.equal(nodes.instantGroupLots.value,'0.6');
assert.equal(nodes.instantGroupLots.disabled,true);
assert.match(nodes.instantLotMath.textContent,/Bitcoin · Requested 0.2 × 2 = 0.4/);
nodes.instantBtcCount.value='5';
evaluate('previewLots(true)');
assert.equal(nodes.instantGroupLots.value,'1');
assert.match(nodes.instantLotMath.textContent,/Gold · Requested 0.2 × 3 = 0.6/);
nodes.instantBtcCount.value='2';
evaluate('previewLots(true)');
assert.equal(nodes.instantMatchGroup.hidden,true);
nodes.instantGroupRisk.value='1.01';
assert.match(evaluate('sizingError(sizingForm())'),/Group equity risk/);
nodes.instantGroupRisk.value='0.25';
nodes.instantDailyLimit.value='1201';
assert.match(evaluate('sizingError(sizingForm())'),/daily attempt limit/);
nodes.instantDailyLimit.value='240';
nodes.instantLot.value='1.01';
assert.match(evaluate('sizingError(sizingForm())'),/position size/);
nodes.instantLot.value='0.2';
env.drawInstantMode=()=>{};
vm.runInNewContext(code.slice(code.indexOf("instantPanel.querySelector('#instantTrainHistory').onclick="),code.indexOf("instantPanel.querySelector('#instantDemo').onclick=")),env);
(async()=>{
 await nodes.instantSave.onclick();
 assert.equal(requests.length,1);
 assert.equal(requests[0].route,'instant-settings');
 assert.equal(requests[0].body.day_limit,240);
 assert.equal(requests[0].body.btc_count,2);assert.equal(requests[0].body.count,3);
 assert.equal(requests[0].body.profile,'superficial');
 assert.equal(requests[0].body.max_lot,.2);
 assert.equal(requests[0].body.group_lots,.6);
 assert.equal(requests[0].body.auto_group,true);
 assert.equal(requests[0].body.triangle,true);
 assert.equal(requests[0].body.group_risk_percent,.25);
 assert.equal(requests[0].body.daily_risk_percent,.75);
 assert.equal(requests[0].body.armed,undefined);
 assert.match(notices[0],/no orders armed/);
 env.instantDraftDirty=true;
 await nodes.instantTrainHistory.onclick();
 assert.equal(requests[1].route,'instant-history');
 assert.deepEqual(JSON.parse(JSON.stringify(requests[1].body)),{account:'Demo:42'});
 assert.equal(env.instantDraftDirty,true);
 env.instantData.demo.armed=true;
 await nodes.instantTrainHistory.onclick();
 assert.equal(requests.length,2);
 console.log('Instant settings form and save passed');
})().catch(err=>{console.error(err);process.exitCode=1});
