const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const code=fs.readFileSync(path.join(__dirname,'dashboard.js'),'utf8');
const nodes=new Map();
function node(){return {hidden:false,disabled:false,value:0,textContent:''}}
function get(id){if(!nodes.has(id))nodes.set(id,node());return nodes.get(id)}
const env={$:get,document:{createElement:node,hidden:false},location:{hash:'#flow',hostname:'127.0.0.1'},token:'test',stamp:t=>String(t),setText:(id,value)=>{get(id).textContent=String(value)},api:async()=>({enabled:true,status:'mock'})};
vm.runInNewContext(code.slice(code.indexOf('const flowPanel='),code.indexOf('const appViews=')),env);
env.drawFlow({enabled:true,status:'Active',bitcoin:{at:100,side:1,depth:.5,delta:.4},study:{samples:3,positive:2,mean_bps:1.25}});
assert.match(get('flowDirection').textContent,/buying pressure/);
assert.equal(get('flowDepth').value,75);
assert.equal(get('flowVolume').value,70);
assert.match(get('flowResult').textContent,/2\/3 positive/);
assert.equal(get('flowToggle').disabled,false);
env.drawFlow({enabled:true,bitcoin:{at:100,side:0,depth:0,delta:null}});
assert.equal(get('flowVolume').hidden,true);
assert.match(get('flowVolumeText').textContent,/Incomplete/);
env.drawFlow({enabled:false,status:'Delayed'});
assert.equal(get('flowDepth').hidden,true);
assert.equal(get('flowVolume').hidden,true);
assert.equal(get('flowDirection').textContent,'Direction —');
env.location.hostname='remote.invalid';
env.drawFlow({enabled:true});
assert.equal(get('flowToggle').disabled,true);
console.log('Flow view: observed pressure, incomplete data, stale reset and remote control restriction passed');
