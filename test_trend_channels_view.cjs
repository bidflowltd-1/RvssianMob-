const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const code=fs.readFileSync(require('node:path').join(__dirname,'dashboard.js'),'utf8');
const colors=new Set(),dots=[];
const ctx=new Proxy({stroke(){colors.add(this.strokeStyle)},arc(x,y){dots.push([x,y])}},
 {get:(obj,k)=>obj[k]||(()=>{})});
function node(tag){return {tag,style:{},children:[],append(...kids){this.children.push(...kids)},
  setAttribute(){},getContext(){return ctx},replaceChildren(){this.children=[]}}}
const nodes={lineStudy:node('div'),lineMode:{value:'solo'},lineMarket:{value:'BTCUSDm'}};
const env={document:{createElement:node},$:id=>nodes[id],location:{hash:'#trendline'},
 liveData:{account:1,server:'test',premium_tools:true},expectedAccount:null,marketState:()=> 'live',quoteFresh:()=>true,priceText:(s,v)=>String(v),stamp:String,liveClock:()=>3601};
vm.runInNewContext(code.slice(code.indexOf('let premiumViewAccount='),code.indexOf('let signalNodes=')),env);
env.observePremiumAccess(env.liveData);
vm.runInNewContext(code.slice(code.indexOf('const trendPanel='),code.indexOf('const appViews=')),env);
const upper={first:105,last:108,start:10,pivot:40,touches:[10,40,59],event:'Holding'};
const lower={first:95,last:98,start:15,pivot:56,touches:[15,56],event:'Testing'};
env.sample={line:'Ascending channel',edges:{upper,lower},location:30,
  candles:Array.from({length:80},()=>[100,103,99,102]),status:'Waiting'};
vm.runInNewContext("higherCurrent.add('BTCUSDm');higherData={account:1,server:'test',markets:{BTCUSDm:{m15:sample,h1:sample,as_of:3600}}}",env);
env.drawHigher();
assert.ok(colors.has('#62cfff')&&colors.has('#ffd17e'));
assert.equal(dots.length,5);
assert.ok(dots.flat().every(Number.isFinite));
const labels=JSON.stringify(nodes.lineStudy.children);
assert.match(labels,/Upper · Resistance/);
assert.match(labels,/Lower · Support/);
assert.match(labels,/30%/);
nodes.lineMode.value='strict';env.drawHigher();
assert.equal(nodes.lineStudy.children.filter(n=>n.tag==='canvas').length,2);
env.sample.edges={upper};
env.drawHigher();
assert.match(JSON.stringify(nodes.lineStudy.children),/Waiting for confirmed pivots/);
console.log('Both chart lines, pivot markers, labels, H1 comparison and missing edge passed');

