const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const code=fs.readFileSync(require('node:path').join(__dirname,'dashboard.js'),'utf8');
function node(){return {value:'',children:[],append(n){this.children.push(n)},replaceChildren(){this.children=[]}}}
const nodes={lineStudy:node(),lineMarket:{value:'BTCUSDm'},lineMode:{value:'solo'}};
const env={document:{createElement:node},$:id=>nodes[id],location:{hash:'#trendline'},
  liveData:{account:1,server:'test',premium_tools:true},expectedAccount:null,trendlineAccountKey:()=>env.premiumDisplayKey(),marketState:()=> 'live',stamp:String,priceText:(s,n)=>String(n),
  quoteFresh:()=>true,liveClock:()=>3605};
vm.runInNewContext(code.slice(code.indexOf('let premiumViewAccount='),code.indexOf('let signalNodes=')),env);
env.observePremiumAccess(env.liveData);
vm.runInNewContext(code.slice(code.indexOf('const higherPanel='),code.indexOf('const appViews=')),env);
vm.runInNewContext("higherCurrent.add('BTCUSDm');higherData={account:1,server:'test',markets:{BTCUSDm:{as_of:3600,momentum:-1,bias:1,aligned:false,strict:false,m15:{kind:'Bounce',direction:1,entry:100,stop:99,target:101.5}}}}",env);
function display(mode){
  nodes.lineMode.value=mode;env.drawHigher();
  return nodes.lineStudy.children.map(n=>n.textContent).join(' ');
}
assert.match(display('solo'),/BUY study/);
assert.match(display('momentum'),/confirmation missing/);
assert.match(display('line'),/BUY study/);
assert.match(display('strict'),/confirmation missing/);
assert.match(display('hour'),/Waiting for a complete H1/);
env.liveClock=()=>4500;
assert.doesNotMatch(display('solo'),/BUY study/);
env.liveData={...env.liveData,account:2};env.observePremiumAccess(env.liveData);
assert.match(display('solo'),/Waiting for matching/);
console.log('M15 independent mode, confirmation, expiry and account isolation passed');

