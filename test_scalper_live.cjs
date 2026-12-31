const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const code=fs.readFileSync(path.join(__dirname,'dashboard.js'),'utf8');
const account={server:'Test',account:42,currency:'USD',connected:true,trade_allowed:true,account_type:'real'};
let prompts=0,response='REAL Instant';
const env={botRuntime:{connection:'connected',account,main_fresh:true},riskDraftDirty:false,riskSavePending:false,
  botSettings:{live:false,risk_percent:.25,daily_limit:1,max_lots:.1,equity_drawdown_limit:3,equity_drawdown_disarm:true},
  scalpVariant:{value:'daily'},notice(){},prompt(message){prompts++;assert.match(message,/Test:42/);return response;}};
vm.runInNewContext(code.slice(code.indexOf('function connectedType('),code.indexOf('function renderMainControls(')),env);
const approve=env.reviewRealScalper;
assert.equal(approve('Instant','Test:43'),null);
env.botSettings.live=true;
assert.equal(approve('Instant','Test:42'),null);
env.botSettings.live=false;
assert.equal(prompts,0);
assert.equal(approve('Scalp','Test:42'),null);
assert.equal(approve('Instant','Test:42').confirm,'REAL Instant');
response='REAL Scalp';
assert.deepEqual(Array.from(approve('Scalp','Test:42').real_review),['USD',.25,1,.1,3,true]);
account.account_type='demo';
assert.equal(approve('Scalp','Test:42'),null);
