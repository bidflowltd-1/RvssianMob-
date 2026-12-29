const fs=require('node:fs'),assert=require('node:assert/strict'),vm=require('node:vm');
const src=fs.readFileSync(__dirname+'/dashboard.js','utf8');
const env={location:{hash:'#instant'},appViews:[{key:'instant'}]};
function load(a,b){vm.runInNewContext(src.slice(src.indexOf(a),src.indexOf(b,src.indexOf(a))),env)}
load('function activePage()', 'function updateLiveViews()');
load('function panelNeeded(', 'async function refreshRead(');
assert.equal(env.feedScope(env.activePage()),'instant');
assert.equal(env.feedScope('trading'),'quotes');
assert.equal(env.panelNeeded('analyzer','instant'),false);
assert.equal(env.panelNeeded('analyzer','sandbox'),true);
assert.equal(env.panelNeeded('trades','accountTrades'),true);
let sent,confirmation;
Object.assign(env,{hubState:{account:'Demo:1',instant:{armed:false,count:2,btc_count:5,gold_share:60,auto_reduce:true}},
  hubNames:['Main','Scalp','Instant'],hubBusy:false,hubVersion:0,confirm:s=>(confirmation=s,true),
  api:async(path,body)=>{sent=body},setText(){},pollHub(){},refresh(){}});
load('async function hubControl(', '// The hub is detached');
(async()=>{
  await env.hubControl(2);
  assert.match(confirmation,/Gold × 2, Bitcoin × 5/);
  assert.deepEqual([sent.count,sent.btc_count,sent.gold_share,sent.auto_reduce],[2,5,60,true]);
})().catch(e=>{console.error(e);process.exitCode=1});
