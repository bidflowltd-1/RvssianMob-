const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const src=fs.readFileSync(require('node:path').join(__dirname,'dashboard.js'),'utf8');
let timer,frame,mutate,top=170,scrolls=[];
const events={},mobile={matches:true};
const hit={closest:()=>null,getBoundingClientRect:()=>({top}),getClientRects:()=>[{}],isConnected:true};
const root={contains:n=>n===hit};
const window={innerWidth:390,innerHeight:820,scrollY:600,matchMedia:()=>mobile,
  addEventListener:(name,fn)=>events[name]=fn,scrollBy:({top})=>scrolls.push(top)};
const context={window,document:{elementFromPoint:()=>hit},$:()=>root,
  setTimeout:fn=>timer=fn,clearTimeout:()=>timer=null,requestAnimationFrame:fn=>frame=fn,
  MutationObserver:class{constructor(fn){mutate=fn}observe(){}}};
vm.runInNewContext(src.slice(src.indexOf('function installReadingAnchor(')),context);
function change(delta){top+=delta;frame=null;mutate();frame?.();}
timer();change(48);assert.deepEqual(scrolls,[48]);
timer();events.touchstart({touches:[{}]});change(20);
events.touchend({touches:[]});change(90);
timer();window.scrollY+=15;change(15);
timer();events.hashchange();change(-50);
timer();events.click();change(40);
timer();change(-34);assert.deepEqual(scrolls,[48,-34]);
mobile.matches=false;timer();change(55);assert.deepEqual(scrolls,[48,-34]);
