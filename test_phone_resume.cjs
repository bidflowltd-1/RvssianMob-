const vm=require('node:vm'),fs=require('node:fs'),assert=require('node:assert/strict');
const src=fs.readFileSync(require('node:path').join(__dirname,'dashboard.js'),'utf8');
const nodes={},requests=[],store=new Map();
const env={location:{protocol:'https:',hostname:'pc.test.ts.net'},
 document:{getElementById:id=>nodes[id]??={}},notice:()=>{},
 sessionStorage:{getItem:()=>null},localStorage:{getItem:k=>store.get(k)},
 fetch:async(path,req)=>{requests.push({path,req});return {ok:true,json:async()=>({remembered:true})}}};
const start=src.slice(0,src.indexOf('const stamp='));
const connect=src.slice(src.indexOf("$('connect').onclick="),src.indexOf("$('token').onkeydown="));
(async()=>{
 const page=vm.createContext({...env,refresh:async()=>{}});
 vm.runInContext(start+connect,page);
 assert.equal(nodes.phoneChoice.hidden,false);
 nodes.token={value:'example'};nodes.rememberPhone={checked:true};
 await nodes.connect.onclick();
 assert.equal(requests[0].path,'/api/phone-session');
 assert.equal(requests[0].req.headers['X-Admin-Token'],'example');
 await page.api('live');
 store.set('aurum-phone-restore','yes');
 const restored=vm.createContext({...env});
 vm.runInContext(start,restored);
 await restored.api('instant-scalp');
 for(const {path,req} of requests.slice(1)){
   assert.equal(req.headers['X-Aurum-Session'],'phone');
   assert.ok(!('X-Admin-Token' in req.headers));
   assert.equal(req.method,'GET');
 }
 vm.runInNewContext(start,{...env,location:{protocol:'http:',hostname:'127.0.0.1'}});
 assert.equal(nodes.phoneChoice.hidden,true);
})().catch(e=>{console.error(e);process.exitCode=1});
