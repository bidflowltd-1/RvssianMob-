const assert=require('node:assert/strict');
const bot=require('./aurum-bot.js');

assert.equal(bot.resolve({}).state,'idle');
assert.equal(bot.resolve({connection:'connected',connected:true}).state,'paused');
assert.equal(bot.resolve({connection:'connected',connected:true,armed:true}).state,'watching');
assert.equal(bot.resolve({connection:'connected',connected:true,armed:true,live:true}).state,'live');
assert.equal(bot.resolve({connection:'connected',connected:true,scalpDemo:true}).state,'live');
assert.equal(bot.resolve({connection:'connected',connected:true,instantArmed:true}).state,'live');
assert.equal(bot.resolve({
  connection:'connected',connected:true,armed:true,live:true,
  positions:[{source:'Aurum Main'}]
}).state,'trading');
assert.equal(bot.resolve({
  connection:'connected',connected:true,instantArmed:true,instantOpen:1
}).state,'trading');
assert.equal(bot.resolve({connection:'connected',connected:true,armed:true,live:true,lastError:'MT5 lost'}).state,'error');
assert.equal(bot.resolve({unreachable:true,statusError:'Unreachable'}).state,'error');
assert.equal(bot.resolve({connection:'connected',connected:true,armed:true,feedError:'Live feed unreachable'}).state,'error');
assert.equal(bot.resolve({connection:'Waiting',connected:false}).state,'idle');
assert.equal(bot.resolve({connection:'Waiting',connected:false,armed:true}).state,'error');
assert.match(bot.resolve({connection:'connected',armed:true,live:true,hubDemo:true}).detail,/Demo/);
const learning=bot.resolve({connection:'connected',connected:true,armed:true,live:true,trainingStatus:'running',trainingMessage:'Training XAUUSDm on available H1 history.'});
assert.equal(learning.state,'live');
assert.equal(learning.learning,true);
assert.match(learning.label,/Learning/);
assert.match(learning.detail,/Training XAUUSDm/);
assert.equal(bot.resolve({connection:'Waiting',connected:false,trainingStatus:'queued',trainingMessage:'Expanded training will start when MT5 connects.'}).learning,false);
assert.equal(bot.resolve({connection:'Waiting',connected:false,trainingStatus:'queued',trainingMessage:'Expanded training will start when MT5 connects.'}).label,'Idle');
assert.equal(bot.resolve({connection:'connected',connected:true,trainingStatus:'queued',trainingMessage:'Training queued. Main disarmed. Scalp and Instant keep managing open positions; new entries wait until training finishes.'}).learning,true);
assert.equal(bot.resolve({connection:'connected',connected:true,trainingStatus:'queued'}).learning,false);
assert.equal(bot.resolve({connection:'connected',connected:true,trainingStatus:'completed'}).learning,false);
assert.equal(bot.resolve({connection:'connected',connected:true,armed:true,live:true,positions:[{source:'Aurum Main'}],trainingStatus:'running'}).state,'trading');
console.log('Aurum bot state mapping passed');
