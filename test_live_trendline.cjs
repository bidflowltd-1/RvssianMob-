// A quote must update the existing chart without changing the closed study.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const code=fs.readFileSync(require('node:path').join(__dirname,'dashboard.js'),'utf8');
let now=1201,paints=0;
const context=new Proxy({clearRect(){paints++}},{get:(o,k)=>o[k]||(()=>{})});
function node(tag){return {tag,style:{},children:[],clientWidth:330,clientHeight:232,
  append(...items){this.children.push(...items)},replaceChildren(){this.children=[]},
  getContext:()=>context,setAttribute(){}}}
const roots={trendGold:node('div'),trendBTC:node('div')};
const candles=Array.from({length:80},()=>[99,102,98,100]);
const edge=n=>({first:n-1,last:n,start:5,pivot:40,touches:[5,40]});
const study={as_of:1200,candles,channel:{line:'Ascending',edges:{upper:edge(105),lower:edge(95)}},
  status:'Wait',stats:{count:2,wins:1,net_r:-.25,by_setup:{}}};
const quote={bid:101,ask:101.5,time_msc:1201000};
const data={premium_tools:true,account:1,server:'Demo',quotes:{BTCUSDm:quote},
  scalp:{markets:{BTCUSDm:{trendline:study}}}};
const env={document:{createElement:node},location:{hash:'#trendline'},$:id=>roots[id],liveData:data,
  expectedAccount:null,marketState:()=>'live',quoteFresh:s=>s==='BTCUSDm',
  liveClock:()=>now,priceText:(s,v)=>v.toFixed(2),stamp:String};
vm.runInNewContext(code.slice(code.indexOf('let premiumViewAccount='),code.indexOf('let signalNodes=')),env);
env.observePremiumAccess(data);
vm.runInNewContext(code.slice(code.indexOf('const trendPanel='),code.indexOf('const appViews=')),env);
const render=env.renderTrendline,find=cls=>roots.trendBTC.children.find(x=>x.className===cls);
render();
const canvas=roots.trendBTC.children.find(n=>n.tag==='canvas'),first=paints;
assert.match(find('tl-location').textContent,/60%/);
assert.equal(find('tl-tiles').children[3].children[1].textContent,'0:59');
render();assert.equal(paints,first);
now++;Object.assign(quote,{bid:106,ask:107,time_msc:1202000});render();
assert.equal(paints,first+1);
assert.equal(roots.trendBTC.children.find(n=>n.tag==='canvas'),canvas);
assert.match(find('tl-location').textContent,/Above resistance/);
assert.match(find('tl-inspect').textContent,/O 101.00.*H 106.00/);
canvas.onpointermove({offsetX:12});
assert.match(find('tl-inspect').textContent,/bars back/);
canvas.onpointerleave();
assert.equal(candles.length,80);assert.equal(candles[79][3],100);
quote.time_msc=1199000;render();
assert.match(find('tl-hint').textContent,/Closed candles only/);
now=1260;quote.time_msc=1260000;render();
assert.match(find('tl-hint').textContent,/Closed candles only/);
study.as_of=1260;render();
assert.match(find('tl-inspect').textContent,/O 106.00/);
data.premium_tools=false;render();
assert.match(find('tl-hint').textContent,/Closed candles only/);
console.log('Live Trendline ticks, hover, expiry, isolation and candle rollover passed');
