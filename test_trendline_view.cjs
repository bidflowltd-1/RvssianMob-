// Exercise the study with a fresh BTC feed and a stale Gold feed.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const code=fs.readFileSync(require('node:path').join(__dirname,'dashboard.js'),'utf8');
let strokes=0;
const ctx=new Proxy({stroke(){strokes++}},{get:(obj,k)=>obj[k]||(()=>{})});
function node(tag){
  return {tag,style:{},children:[],setAttribute(){},getContext:()=>ctx,
    append(n){this.children.push(n)},replaceChildren(){this.children=[]}};
}
const hosts={trendGold:node('div'),trendBTC:node('div')};
const trendline={as_of:1000,intelligence:{decision:'Collecting evidence',active:false,validation:{cases:0},samples:0,resolved:0,filtered:0},status:'Bounce',direction:1,line:'Rising support',start:8,pivot:47,
 first:98,last:99,entry:100,stop:98,target:103,history:400,
 candles:Array.from({length:80},()=>[99,102,98,100]),stats:{count:0,wins:0,net_r:0,by_setup:{}}};
let now=1001;
const env={document:{createElement:node},location:{hash:'#trendline'},$:id=>hosts[id],
 expectedAccount:null,marketState:s=>s==='BTCUSDm'?'live':'delayed',liveData:{account:1,server:'test',premium_tools:true,scalp:{markets:{BTCUSDm:{trendline}}}},liveClock:()=>now,
 stamp:String,priceText:(s,v)=>String(v),quoteFresh:s=>s==='BTCUSDm'};
vm.runInNewContext(code.slice(code.indexOf('let premiumViewAccount='),code.indexOf('let signalNodes=')),env);
env.observePremiumAccess(env.liveData);
vm.runInNewContext(code.slice(code.indexOf('const trendPanel='),code.indexOf('const appViews=')),env);
env.renderTrendline();
assert.ok(strokes>=160);
assert.ok(hosts.trendBTC.children.some(n=>n.textContent?.includes('Aurum Intelligence')));
assert.ok(hosts.trendBTC.children.some(n=>n.tag==='canvas'));
assert.ok(hosts.trendGold.children.some(n=>n.textContent?.includes('fresh XAUUSDm')));
now=1060;
env.renderTrendline();
assert.ok(hosts.trendBTC.children.some(n=>n.tag==='canvas'));
assert.ok(hosts.trendBTC.children.some(n=>n.textContent?.includes('Historical snapshot')));
assert.ok(!hosts.trendBTC.children.some(n=>n.textContent?.includes('BUY')));
console.log('Trendline dashboard signal and expiry passed');
