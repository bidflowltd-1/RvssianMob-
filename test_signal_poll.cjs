const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const src=fs.readFileSync(require('node:path').join(__dirname,'dashboard.js'),'utf8');
const slice=(a,b)=>src.slice(src.indexOf(a),src.indexOf(b,src.indexOf(a)+a.length));
const nodes={},get=id=>nodes[id]??={textContent:''};
const pair={account:1,server:'demo'};
const button={dataset:{market:'BTCUSDm'},getAttribute:()=>'true',querySelector:get};
const data=bid=>({...pair,reader_running:true,server_time:1802,quotes:{BTCUSDm:{time_msc:1801500,bid,ask:bid+1}}});
let throwRender=true;
const ctx={document:{hidden:false},marketButtons:[button],marketReportCache:{BTCUSDm:{...pair,last:900}},
  delayedMarketReports:new Set(),expectedAccount:pair,accountKey:a=>a?.account+'-'+a?.server,
  liveRequest:null,liveTimer:null,liveData:null,liveReceived:0,token:'owner',lastTrades:null,
  activePage:()=>'analyzer',feedScope:()=>'quotes',performance:{now:()=>100},AbortController,
  setTimeout:()=>1,clearTimeout(){},$:get,setText:(id,t)=>get(id).textContent=t,console:{error(){}},
  observePremiumAccess(){},api:async()=>data(51),updateLiveViews(){ctx.updateMarketButtons();if(throwRender)throw Error('panel')}};
vm.runInNewContext(slice('function priceText(','// Keep a short, per-account')+
  slice('function updateMarketButtons(){','const compressionPanel=')+
  slice('function cancelLivePoll()','const tradePanel='),ctx);
(async()=>{
  await ctx.pollLive();
  assert.equal(ctx.liveData.quotes.BTCUSDm.bid,51);
  assert.match(get('signalClock').textContent,/14:58/);
  assert.equal(get('signalRefreshError').hidden,false);
  throwRender=false;
  let resolve;
  ctx.api=()=>new Promise(done=>resolve=done);
  const old=ctx.pollLive();
  ctx.cancelLivePoll();
  ctx.api=async()=>data(52);
  await ctx.pollLive();
  resolve(data(49));await old;
  assert.match(get('b').textContent,/Bid 52/);
  assert.equal(get('signalRefreshError').hidden,true);
  ctx.api=async()=>{throw Error('offline')};
  await ctx.pollLive();
  assert.match(get('signalClock').textContent,/Reconnecting/);
  assert.equal(button.dataset.fresh,'false');
  ctx.api=async()=>({...data(54),account:2});
  await ctx.pollLive();
  assert.doesNotMatch(get('b').textContent,/54/);
  ctx.api=async()=>data(55);
  ctx.delayedMarketReports.add('BTCUSDm');
  await ctx.pollLive();
  assert.match(get('b').textContent,/Bid 55/);
  assert.match(get('signalClock').textContent,/Waiting for the latest/);
  console.log('Signals refresh, recovery, account isolation and closed-bar timing passed');
})().catch(e=>{console.error(e);process.exitCode=1});
