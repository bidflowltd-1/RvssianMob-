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
