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
