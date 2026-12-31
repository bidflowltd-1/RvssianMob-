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
assert.equal(prompts,0);
env.botSettings.live=true;
assert.equal(approve('Scalp','Test:42'),null);
assert.equal(approve('Instant','Test:42').confirm,'REAL Instant');
response='REAL Scalp';
assert.deepEqual(Array.from(approve('Scalp','Test:42').real_review),['USD',.25,1,.1,3,true]);
env.botSettings.fixed_usd={lots:.01,batch:3,daily:4};
assert.deepEqual(approve('Scalp','Test:42').real_review.at(-1),env.botSettings.fixed_usd);
assert.match(env.usdSummary(env.botSettings.fixed_usd),/0.01 lots.*[$]3 per batch.*[$]4 shared/);
env.botSettings.fixed_usd.adaptive_sl=true;
assert.match(env.usdSummary(env.botSettings.fixed_usd),/Adaptive SL on/);
assert.equal(approve('Scalp','Test:42').real_review.at(-1).adaptive_sl,true);
assert.match(env.stopAdjustmentText({original:95,adjusted:97,pivot:98,minutes:1,initial_loss:5,loss:3}),/95 → 97.*[$]5.00 → [$]3.00/);
account.account_type='demo';
assert.equal(approve('Scalp','Test:42'),null);
