const assert=require('node:assert/strict');
require('./studio.js');
const {candles,sample,level}=globalThis.AurumStudio;
const rows=new Map();
for(const [second,bid] of [[0,5],[15,7],[55,6],[60,4],[61,5],[120,6],[171,4],[180,6],[305,7]]){
  sample(rows,{time_msc:second*1000,bid});
}
assert.deepEqual(candles([...rows.values()],120),[[0,5,7,4,5],[120,6,6,4,6],[240,7,7,7,7]]);
assert.deepEqual(candles([...rows.values()],180),[[0,5,7,4,4],[180,6,7,6,7]]);
assert.equal(level({shape:'line',points:[[1000,100],[1060,99]]},1120),98);
assert.equal(level({shape:'level',points:[[1060,99]]},1120),99);
console.log('Chart Studio sampled bid, 2m/3m OHLC, gaps and time-based trendlines passed');
const {metrics,movePlan,planError}=globalThis.AurumStudio;
const quote={trade_tick_size:.01,trade_tick_value_profit:.81,trade_tick_value_loss:.82,volume_min:.01,volume_step:.01};
for(const dir of [1,-1]){
  const d={shape:'position',points:[[60,2000]],side:dir===1?'Buy':'Sell',stop:2000-dir*2,target:2000+dir*4,lots:.05};
  const m=metrics(d,quote);
  assert.equal(m.ratio,2);
  assert.equal(m.loss,8.2);
  assert.ok(Math.abs(m.profit-16.2)<1e-9);
  assert.equal(planError(d,quote),'');
  assert.ok(planError({...d,lots:.015},quote));
  assert.ok(planError({...d,stop:d.target},quote));
  assert.ok(planError({...d,target:d.target+.001},quote));
  const shifted=movePlan(d,'entry',[120,2002],Math.round);
  assert.equal(shifted.stop,d.stop+2);
  assert.equal(shifted.target,d.target+2);
  assert.equal(metrics(movePlan(d,'target',[60,2000+dir*6],Math.round),quote).ratio,3);
  assert.equal(movePlan(d,'stop',[60,2000+dir],Math.round),null);
  assert.equal(d.points[0][1],2000);
}
console.log('Long and short plans, handles, gross tick estimates and broker steps passed');
const {analyse,completed,channelPrice,fibPrice,boundary}=globalThis.AurumStudio;
const fib={shape:'fib',points:[[600,100],[1200,200]],edge:.618};
assert.equal(fibPrice(fib,0),200);
assert.equal(fibPrice(fib,1),100);
assert.deepEqual(boundary(fib),{shape:'level',points:[[1200,138.2]]});
assert.equal(fibPrice({...fib,points:fib.points.slice().reverse()},.5),150);
for(const p of [110,120]){
  const ch={shape:'channel',points:[[1000,100],[1060,110],[1090,p]],edge:'middle'};
  for(const t of [900,1030,2000]){
    const lo=channelPrice(ch,t,'lower'),hi=channelPrice(ch,t,'upper');
    assert.equal(hi-lo,5);
    assert.equal(level(boundary(ch),t),(hi+lo)/2);
  }
}
const m1=Array.from({length:721},(_,i)=>[i*60,100+i,102+i,99+i,101+i]);
const last=4*3600;
assert.deepEqual(completed(m1,240,last),[[0,100,341,99,340]]);
assert.equal(completed(m1,240,last-1).length,0);
assert.equal(completed(m1,240,4*last).length,3);
assert.deepEqual(completed(m1.filter((_,i)=>i!==259),240,4*last).map(r=>r[0]),[0,last*2]);
assert.deepEqual(completed([m1[0],...m1],240,last),[]);
assert.deepEqual(completed(m1.slice(1),240,last),[]);
const samples=[1,2,5,2,1,2,5,3,1,3,6,3,1,0].map((v,i)=>[i,20+v,20+v+.2,20+v-.2,20+v]);
const inspect=n=>analyse(samples.slice(0,n),.01);
assert.equal(inspect(4).swings.length,0);
assert.equal(inspect(5).swings[0].known,4);
assert.equal(inspect(8).zones.length,0);
assert.equal(inspect(9).zones[0].high,true);
assert.equal(inspect(10).breaks.length,0);
assert.deepEqual(inspect(14).breaks.map(b=>b.label),['BOS','CHoCH']);
assert.equal(inspect(11).zones.filter(z=>z.high).length,0);
const sweep=analyse([...samples.slice(0,10),[10,24,26,23,24]],.01);
assert.equal(sweep.sweeps[0].high,true);
assert.equal(sweep.breaks.length,0);
assert.ok(!sweep.zones.some(z=>z.high));
assert.deepEqual(analyse([],1).zones,[]);
console.log('Fibonacci, parallel channels, four-hour cutoffs, pivot timing, BOS, CHoCH and sweeps passed');
