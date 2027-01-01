const $=id=>document.getElementById(id);
let token='';
const sessionKey='aurum-admin-session';
try { token=sessionStorage.getItem(sessionKey)||''; } catch {}
const phoneSession=Symbol('private phone session');
const phoneHint='aurum-phone-restore';
const privateLink=location.protocol==='https:'&&location.hostname.endsWith('.ts.net');
$('phoneChoice').hidden=!privateLink;
try{if(privateLink&&!token&&localStorage.getItem(phoneHint)==='yes')token=phoneSession;}catch{}
async function api(path,body,signal){
  const res=await fetch('/api/'+path,{method:body?'POST':'GET',headers:{...(token===phoneSession?{'X-Aurum-Session':'phone'}:{'X-Admin-Token':token}),'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined,cache:'no-store',signal});
  if(!body&&location.protocol==='https:'){
    globalThis.aurumPrivateControls=res.ok&&res.headers?.get?.('X-Aurum-Controls')==='private';
  }
  const data=await res.json();
  if(!res.ok)throw Object.assign(Error(data.error||'Request failed.'),{status:res.status});
  return data;
}
const stamp=t=>t?new Date(t*1000).toLocaleString():'—';
function notice(text){$('notice').textContent=text}
function setText(id,text){const node=$(id);if(node.textContent!==String(text))node.textContent=text}
let liveData=null,liveReceived=0,liveTimer=null,liveRequest=null;
let botRuntime=null,botSettings=null,botStatusError='',botTraining=null;
function syncAurumBot(){
  if(!globalThis.AurumBot||$('workspace')?.hidden)return;
  const positions=liveData?.positions||lastTrades?.positions||[];
  const holds=instantData?.holds||{};
  const instantOpen=['XAUUSDm','BTCUSDm'].filter(symbol=>Number.isFinite(holds[symbol]?.opened)).length
    ||Number(instantData?.demo?.open)||0;
  const training=botTraining||botRuntime?.training||{};
  AurumBot.sync({
    unreachable:botStatusError==='Unreachable',
    statusError:botStatusError,
    connection:botRuntime?.connection||$('connection')?.textContent,
    lastError:botRuntime?.last_error,
    connected:Boolean(botRuntime?.account?.connected),
    armed:Boolean(botSettings?.armed),
    live:Boolean(botSettings?.live),
    accountType:connectedType(botRuntime),
    hubDemo:Boolean(botSettings?.hub_demo),
    memberPaper:Boolean(botRuntime?.member_paper_main),
    scalpDemo:Boolean(botRuntime?.demo_variant),
    instantArmed:Boolean(instantData?.demo?.armed||hubState?.instant?.armed),
    positions,
    instantOpen,
    pendingOrders:(liveData?.orders||lastTrades?.orders||[]).length,
    feedError:liveData?.error,
    trainingStatus:training.status,
    trainingMessage:training.message
  });
}
let expectedAccount=null;
// A view belongs to the last verified pairing, not to the latest price tick.
// A lost connection can show a historical snapshot, never authorize new actions.
let premiumViewAccount=null,premiumRenderedKey=null;
function accountKey(a){return a?.account!=null&&a.server?JSON.stringify([a.account,a.server]):null;}
function premiumGrant(data=liveData){
  const access=data?.premium_access;
  return access?access.state==='granted'?access:null:data?.premium_tools===true?data:null;
}
function observePremiumAccess(data){
  const access=data?.premium_access,grant=premiumGrant(data);
  if(grant&&accountKey(grant))premiumViewAccount=grant;
  else if(access?.state==='denied'||(!access&&data?.premium_tools===false)||
    (accountKey(access)&&accountKey(access)!==accountKey(premiumViewAccount)))premiumViewAccount=null;
}
function premiumDisplayKey(){
  const key=accountKey(premiumViewAccount);
  return key&&(!expectedAccount||accountKey(expectedAccount)===key)?key:null;
}
function premiumControlReady(){
  const key=accountKey(premiumGrant());
  return Boolean(key&&key===premiumDisplayKey()&&performance.now()-liveReceived<3500);
}
let signalNodes=[];
let activeRules=null;
let marketReportCacheKey=null,marketReportCache={},marketReportSignature='',delayedMarketReports=new Set();
function resetMarketReports(){
  marketReportCacheKey=null;marketReportCache={};marketReportSignature='';delayedMarketReports.clear();signalNodes=[];
  const host=$('marketReports');if(host)host.replaceChildren();
  for(const id of ['compressionTrialBody','goldTrialBody']){const node=$(id);if(node)node.textContent='Waiting for the matching market report.';}
}
function retainMarketReports(reports,key){
  if(key!==marketReportCacheKey){marketReportCacheKey=key;marketReportCache={};marketReportSignature='';}
  delayedMarketReports.clear();
  const result={};
  for(const symbol of ['XAUUSDm','BTCUSDm']){
    const report=reports?.[symbol];
    const valid=report&&!report.error&&report.context&&report.model&&Array.isArray(report.strategies);
    const matches=key&&accountKey(report)===key;
    if(valid&&matches)marketReportCache[symbol]=report;
    else delayedMarketReports.add(symbol);
    // Never reuse an unverified or other-account report as an active signal.
    const retained=marketReportCache[symbol]||(matches?report:null);
    if(retained)result[symbol]=matches&&report?.error&&marketReportCache[symbol]
      ?{...retained,historyDelay:report.error}:retained;
  }
  return result;
}
const quoteContainers=[];
function priceText(symbol,value){
  if(value==null||!Number.isFinite(value))return '—';
  const digits=liveData?.quotes?.[symbol]?.digits;
  return Number.isInteger(digits)&&digits>=0&&digits<=10?value.toFixed(digits):String(value);
}
function liveClock(){
  return liveData?.server_time+(performance.now()-liveReceived)/1000;
}
function currentQuote(symbol){
  const quote=liveData?.quotes?.[symbol];
  if(!quote||quote.error)return null;
  return quote;
}
function feedFresh(){
  const accountMatches=!expectedAccount||(liveData?.account===expectedAccount.account&&liveData?.server===expectedAccount.server);
  return accountMatches&&liveData&&!liveData.error&&!liveData.stale&&liveData.reader_running&&performance.now()-liveReceived<3500;
}
function quoteFresh(symbol){
  const quote=currentQuote(symbol);
  const age=quote?(liveClock()-quote.time_msc/1000):Infinity;
  return feedFresh()&&age>=-2&&age<=10;
}
// These are display-only session rules. Fresh broker ticks always take priority.
const goldSessionClock=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',weekday:'short',hour:'numeric',hourCycle:'h23'});
function goldScheduledClosed(now,server){
  if(!Number.isFinite(now)||!/^exness/i.test(server||''))return false;
  // Exness holiday schedule (UTC): first close-only quote can arrive at reopening.
  // https://get.exness.help/hc/en-us/articles/17923046759836-Holiday-trading-hours
  const ms=now*1000;
  const holidays=[
    [Date.UTC(2026,11,24,18,45),Date.UTC(2026,11,27,23,1,30)],
    [Date.UTC(2026,11,31,21,58),Date.UTC(2027,0,3,23,1,30)]
  ];
  if(holidays.some(([start,end])=>ms>=start&&ms<end))return true;
  // Core Exness weekend and daily rollover in New York time (US DST).
  // Leave uncertain minutes around opening/closing as delayed, not closed.
  // https://get.exness.help/hc/en-us/articles/4405235684498-Instrument-trading-hours
  const parts=Object.fromEntries(goldSessionClock.formatToParts(new Date(ms)).map(p=>[p.type,p.value]));
  const day=parts.weekday,hour=Number(parts.hour);
  return day==='Sat'||(day==='Fri'&&hour>=17)||(day==='Sun'&&hour<18)||
    (['Mon','Tue','Wed','Thu'].includes(day)&&hour===17);
}
function marketState(symbol){
  if(quoteFresh(symbol))return 'live';
  if(feedFresh()&&symbol==='XAUUSDm'&&currentQuote(symbol)&&goldScheduledClosed(liveClock(),liveData.server))return 'closed';
  return liveData?'delayed':'waiting';
}
function marketStateLabel(symbol){
  return {live:'Live',closed:'Market closed',delayed:'Feed delayed',waiting:'Waiting for feed'}[marketState(symbol)];
}
function marketFeedSummary(){
  if(!feedFresh())return {text:liveData?'Feed delayed':'Waiting for feed',fresh:false};
  const gold=marketState('XAUUSDm'),btc=marketState('BTCUSDm');
  if(gold==='live'&&btc==='live')return {text:'Live prices',fresh:true};
  return {text:'Gold '+marketStateLabel('XAUUSDm').toLowerCase()+' · Bitcoin '+marketStateLabel('BTCUSDm').toLowerCase(),
    fresh:btc==='live'&&(gold==='live'||gold==='closed')};
}
// Keep a short, per-account sequence of fresh bids in memory only.
const bidHistory=new Map();
function drawBidTrace(row,symbol,quote){
  const canvas=row.querySelector('canvas');
  const key=JSON.stringify([liveData?.server,liveData?.account]);
  let history=bidHistory.get(symbol);
  if(!quoteFresh(symbol)||!Number.isFinite(quote?.bid)){
    bidHistory.delete(symbol);
    canvas.hidden=true;
    return;
  }
  if(!history||history.key!==key||quote.time_msc<history.time||quote.time_msc-history.time>10000){
    history={key,prices:[],time:null};
    bidHistory.set(symbol,history);
  }
  if(quote.time_msc===history.time)return;
  history.time=quote.time_msc;
  const prices=history.prices;
  prices.push(quote.bid);
  if(prices.length>60)prices.shift();
  canvas.hidden=prices.length<3;
  if(canvas.hidden)return;
  const ctx=canvas.getContext('2d');
  if(!ctx)return;
  const low=Math.min(...prices),high=Math.max(...prices);
  const delta=prices[prices.length-1]-prices[0];
  const color=getComputedStyle(row).getPropertyValue(delta===0?'--muted':delta>0?'--green':'--red').trim();
  const {width:w,height:h}=canvas;
  ctx.clearRect(0,0,w,h);
  ctx.beginPath();
  prices.forEach((bid,i)=>{
    const x=4+(w-8)*i/(prices.length-1);
    const y=high===low?h/2:6+(h-14)*(high-bid)/(high-low);
    if(!i)ctx.moveTo(x,y);else ctx.lineTo(x,y);
  });
  ctx.lineJoin='round';ctx.lineWidth=3;ctx.strokeStyle=color;ctx.stroke();
  const fade=ctx.createLinearGradient(0,0,0,h);
  fade.addColorStop(0,color);fade.addColorStop(1,'transparent');
  ctx.lineTo(w-4,h);ctx.lineTo(4,h);ctx.closePath();
  ctx.fillStyle=fade;ctx.globalAlpha=.23;ctx.fill();ctx.globalAlpha=1;
  canvas.title=symbol+' · Last '+prices.length+' bid samples · '+(delta===0?'Flat':delta>0?'Up':'Down')+' '+priceText(symbol,Math.abs(delta));
  canvas.setAttribute('aria-label',canvas.title);
}

function mountQuotes(parent){
  const panel=document.createElement('article');
  panel.className='live-quotes';
  panel.innerHTML='<header class="section-head"><h2><svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2"/></svg> Market watch</h2><a href="#analyzer" class="jump">Signals <svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14"/><path d="m12 5 7 7-7 7"/></svg></a></header><p class="quote-status" role="status">Connecting to live MT5 feed…</p><div class="quote-grid"></div>';
  parent.append(panel);
  quoteContainers.push(panel);
}
function activePage(){
  const key=location.hash.slice(1);
  if(['strategies','updates','riskPanel'].includes(key))return 'settings';
  return appViews.some(v=>v.key===key)?key:'trading';
}
function feedScope(page){
  return ['instant','scalp','accountTrades','trendline'].includes(page)?page:'quotes';
}
function updateLiveViews(){
  const page=activePage();
  if(page==='analyzer')updateMarketButtons();
  renderPremiumAccess();
  try{
    globalThis.aurumDesk?.update(page,premiumDisplayKey(),liveData,feedFresh()&&premiumControlReady(),liveClock());
  }catch{
    $('studioPanel').textContent='Chart unavailable. Reload the dashboard to reconnect.';
    globalThis.aurumDesk=null;
  }
  const summary=marketFeedSummary();
  if($('feedState').dataset.fresh!==String(summary.fresh))$('feedState').dataset.fresh=String(summary.fresh);
  setText('feedState',summary.text);
  if(typeof syncAurumBot==='function')syncAurumBot();
  if(page==='scalp')renderScalpSignal();
  if(page==='trendline'){renderTrendline();drawHigher();}
  if(page==='instant')pollInstant();
  if(page==='accountTrades'&&!lastTrades)renderRegimes();
  if(page==='trading')for(const panel of quoteContainers){
    panel.querySelector('.quote-status').textContent=liveData?.error||
      (!feedFresh()?'Live reader delayed, unavailable or waiting for account sync.':
      liveData?.quote_source==='existing_mt5_connection'?'Using fresh prices from existing MT5 connection while independent reader recovers.':'');
    const grid=panel.querySelector('.quote-grid');
    for(const symbol of ['XAUUSDm','BTCUSDm']){
      let row=grid.querySelector('[data-symbol="'+symbol+'"]');
      if(!row){
        row=document.createElement('div');row.dataset.symbol=symbol;
        row.innerHTML='<strong></strong><canvas role="img" width="230" height="68" hidden></canvas><div class="quote-prices"><span class="bid"></span><span class="ask"></span></div><small></small>';
        const gold=symbol==='XAUUSDm';
        row.querySelector('strong').innerHTML=(gold?'<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83z"/><path d="M2 12a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 12"/><path d="M2 17a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 17"/></svg> Gold':'<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M11.767 19.089c4.924.868 6.14-6.025 1.216-6.894m-1.216 6.894L5.86 18.047m5.908 1.042-.347 1.97m1.563-8.864c4.924.869 6.14-6.025 1.215-6.893m-1.215 6.893-3.94-.694m5.155-6.2L8.29 4.26m5.908 1.042.348-1.97M7.48 20.364l3.126-17.727"/></svg> Bitcoin')+' <span>'+symbol+'</span>';
        grid.append(row);
      }
      const quote=currentQuote(symbol);
      drawBidTrace(row,symbol,quote);
      row.querySelector('.bid').textContent=priceText(symbol,quote?.bid);
      row.querySelector('.ask').textContent=priceText(symbol,quote?.ask);
      const age=quote?Math.max(0,liveClock()-quote.time_msc/1000):null;
      row.querySelector('small').textContent=quote?
        (quoteFresh(symbol)?'Fresh quote':marketStateLabel(symbol))+' · last tick '+(age<60?age.toFixed(1)+'s ago':stamp(quote.time_msc/1000))+
        (feedFresh()?'':' · feed delayed'):(liveData?.quotes?.[symbol]?.error||'Waiting for MT5');
    }
  }
  if(page!=='analyzer')return;
  for(const node of signalNodes){
    const {symbol,strategy,report,heading,reason,quoteLine}=node;
    if(node.retestMode){
      const enabled=activeRules?.engine==='patterns' && activeRules.include_retests &&
        (activeRules.symbols||['XAUUSDm','BTCUSDm']).includes(symbol);
      const label=activeRules?(enabled?'Retest entries enabled in the active strategy.':'Research only in the active strategy.'):'Loading active strategy.';
      if(node.retestMode.textContent!==label)node.retestMode.textContent=label;
    }
    const quote=currentQuote(symbol);
    const signal=strategy.signal;
    const fresh=!delayedMarketReports.has(symbol)&&quoteFresh(symbol)&&report.timing?.ready&&report.account===liveData.account&&report.server===liveData.server&&
      liveClock()-report.last>=900&&liveClock()-report.last<1800;
    const price=signal.side==='BUY'?quote?.ask:quote?.bid;
    const inside=fresh&&signal.zone&&price>=signal.zone[0]&&price<=signal.zone[1];
    const selected=report.selection?.setup===strategy.name;
    const feedbackBlocked=signal.zone && signal.assessment?.probability<strategy.entry_floor;
    const entryReady=selected && inside && !feedbackBlocked;
    const direction=entryReady?signal.side:'WAIT';
    if(heading.textContent!==direction)heading.textContent=direction;
    heading.dataset.side=heading.textContent;
    reason.textContent=report.timing&&!report.timing.ready?report.timing.reason:
      feedbackBlocked?`Closed-trade feedback requires ${(strategy.entry_floor*100).toFixed(1)}% target probability.`:
      signal.zone&&!selected?'This setup was not selected by the active strategy.':
      signal.why+(signal.zone&&!inside?(fresh?' Quote is outside the entry zone.':' Waiting for fresh prices and a current closed M15 candle.'):'');
    if(selected || !report.selection?.setup){
      node.entryTile.textContent=entryReady?signal.side:'WAIT';
      node.entryTile.dataset.side=node.entryTile.textContent;
      if(delayedMarketReports.has(symbol))node.entryReason.textContent='Historical market analysis · waiting for current report.';
      else if(!quoteFresh(symbol))node.entryReason.textContent=marketState(symbol)==='closed'?'Market closed · waiting for the next live MT5 price.':'Waiting for a fresh MT5 price. The last quote may be out of date.';
      else if(!fresh)node.entryReason.textContent=report.timing?.ready===false?report.timing.reason:'Waiting for this account’s latest completed 15-minute candle.';
      else if(selected)node.entryReason.textContent=strategy.name+' · '+(entryReady?
        'Price is inside the entry zone. Orders also depend on bot mode and broker checks.':reason.textContent);
      else node.entryReason.textContent=report.selection?.reason||'No setup has passed all the entry checks.';
    }
    if(node.executionLine){
      const execution=report.main_execution;
      node.executionLine.textContent=delayedMarketReports.has(symbol)?'Main execution · Waiting for a current worker report.':
        execution?'Main execution · '+execution.mode+' · '+execution.reason:'Main execution · Waiting for worker status.';
    }
    quoteLine.textContent=quote?'Last quote '+stamp(quote.time_msc/1000):'Waiting for a quote from MT5.';

  }
}
function cancelLivePoll(){
  clearTimeout(liveTimer);liveTimer=null;
  const previous=liveRequest;
  liveRequest=null;
  previous?.abort();
}
async function pollLive(){
  clearTimeout(liveTimer);liveTimer=null;
  if(!token||document.hidden||liveRequest)return;
  const requestedToken=token,scope=feedScope(activePage());
  const controller=new AbortController();
  liveRequest=controller;
  const timeout=setTimeout(()=>controller.abort(),4000);
  const current=()=>liveRequest===controller&&token===requestedToken&&!document.hidden&&scope===feedScope(activePage());
  try{
    let data;
    try{
      data=await api('live?view='+scope,undefined,controller.signal);
    }catch(err){
      if(!current())return;
      if(err.status===401){clearSession();return}
      data={error:'Live feed unreachable. Reconnecting…',stale:true};
    }
    if(!current())return;
    liveData=data;liveReceived=performance.now();
    observePremiumAccess(data);
    updateLiveViews();
    if(lastTrades&&!lastTrades.error&&['trading','accountTrades'].includes(activePage()))renderTrades(lastTrades);
    if(activePage()==='analyzer')$('signalRefreshError').hidden=true;
  }catch(err){
    // A render failure must never rewrite a successful broker response.
    console.error('Live dashboard update failed',err);
    if(activePage()==='analyzer')$('signalRefreshError').hidden=false;
  }finally{
    clearTimeout(timeout);
    if(liveRequest===controller){
      liveRequest=null;
      if(token&&!document.hidden)liveTimer=setTimeout(pollLive,scope===feedScope(activePage())?500:0);
    }
  }
}
const tradePanel=document.createElement('article');
tradePanel.id='accountTrades';
tradePanel.innerHTML=`
  <h2>Account trades</h2>
  <p id="tradeAccountStatus" role="status">Waiting for MT5 account trades.</p>
  <div class="section-toolbar">
    <label>Market<select id="tradeMarket"><option value="">Both markets</option><option>XAUUSDm</option><option>BTCUSDm</option></select></label>
    <label>Source<select id="tradeSource"><option value="">All sources</option><option>Aurum Main</option><option>Aurum Scalp</option><option>Aurum Instant Scalp</option><option>Manual</option><option>Other</option></select></label>
  </div>
  <section id="demoReview" hidden>
    <h3>Demo history <small>Closed positions · up to 90 days</small></h3>
    <div class="quote-grid" id="reviewCards"></div>
    <p id="reviewScope"></p>
    <div class="section-toolbar">
      <button type="button" id="resetReview">Reset bot history</button>
      <button type="button" id="restoreReview">Restore 90-day view</button>
    </div>
    <p class="training-note">Reset starts a new view in Trade Autopsy and Trade history on all your devices. Positions count when they close. Executions count when filled. MT5 records, Performance Lab, learning, open trades and daily limits stay unchanged.</p>
  </section>
  <div id="runningTrades"></div><div id="pendingTrades"></div>
  <h2>Market conditions <small>Closed M1 candles</small></h2>
  <div class="quote-grid"><div><strong>Gold · XAUUSDm</strong><p id="marketGold"></p></div>
    <div><strong>Bitcoin · BTCUSDm</strong><p id="marketBitcoin"></p></div></div>
  <section id="performanceLab" aria-label="Performance Lab"></section>
  <section id="tradeReview"></section>
  <details><summary>How the review works</summary>
    <p>The last 12 one-minute moves are compared with earlier ranges in an uninterrupted hour. A trend needs 55% directional efficiency and a move of at least two typical ranges. Volatile means at least 1.8× the earlier median true range. Quiet means 0.6× or less.</p>
    <p>At entry uses candles closed before the first fill. Gaps or missing history show as unavailable. Conditions describe the market and cannot establish what caused a loss. Source follows the entry. Final exit uses the last broker reason. Costs include linked commission, swap and fees. Prices are volume-weighted.</p>
  </details>
  <details><summary>Trade history</summary><p id="tradeHistoryCoverage"></p><div id="executedTrades"></div></details>
  <p class="training-note">Account records come from MT5. History lists executions, including partial fills and exits. Source follows each MT5 record. Manual means the identifier is zero. Other means the identifier is missing or unrecognized.</p>`;
$('learning').parentElement.before(tradePanel);
let lastTrades=null;
const lotsFormatter=new Intl.NumberFormat(undefined,{maximumFractionDigits:8});
const cashFormatter=new Intl.NumberFormat(undefined,{minimumFractionDigits:2,maximumFractionDigits:2});
let historySignature='',ordersSignature='',tradeHistoryDelayed=false;
function clearTradeViews(){
  $('demoReview').hidden=true;
  $('reviewCards').replaceChildren();
  lastTrades=null;historySignature=ordersSignature='';tradeHistoryDelayed=false;
  setText('botPositionSummary','Waiting for matching MT5 positions.');
  setText('tradeHistoryCoverage','');
  for(const id of ['runningTrades','pendingTrades','executedTrades','tradeReview','performanceLab']){
    const el=$(id);if(el){el.replaceChildren();el._cards=null;el._review=null;el._deals=el._orders=el._reviewData=null;}
  }
}
$('tradeMarket').onchange=$('tradeSource').onchange=()=>{if(lastTrades)renderTrades(lastTrades);};
let reviewBusy=false;
const reviewBots=['Aurum Main','Aurum Scalp','Aurum Instant Scalp'];
function renderDemoReview(data,source,market){
  const info=data.demo_review;
  const names=source?[source]:reviewBots;
  const panel=$('demoReview');
  panel.hidden=!info||!reviewBots.includes(names[0]);
  if(panel.hidden)return;
  const scope=source||'all three bots';
  setText('reviewScope','Reset applies to '+scope+' across both markets. Use Source above to choose a bot.');
  const blocked=reviewBusy||tradeHistoryDelayed||accountKey(expectedAccount)!==accountKey(data);
  $('resetReview').disabled=blocked;
  $('restoreReview').disabled=blocked||!names.some(name=>info.starts[name]);
  const cards=$('reviewCards');
  while(cards.children.length>names.length)cards.lastElementChild.remove();
  names.forEach((name,i)=>{
    let card=cards.children[i];
    if(!card){
      card=document.createElement('div');
      card.append(document.createElement('strong'),document.createElement('p'),document.createElement('p'));
      cards.append(card);
    }
    const rows=Object.entries(info.results?.[name]||{}).filter(([s])=>!market||s===market).map(([,r])=>r);
    const sum=k=>rows.reduce((v,r)=>v+r[k],0);
    const n=sum('count'),w=sum('wins'),l=sum('losses');
    const labels=[name,info.starts[name]?'Since '+stamp(info.starts[name]/1000):'Last 90 days',
      !info.results?'Review unavailable':!n?'No closed positions':n+' closed · '+w+' wins · '+l+' losses · '+(n-w-l)+' flat · '+(100*w/n).toFixed(1)+'% won · Net '+cashFormatter.format(sum('net'))+' '+data.currency];
    labels.forEach((v,j)=>{if(card.children[j].textContent!==v)card.children[j].textContent=v});
  });
}
async function changeDemoReview(action){
  const data=lastTrades,info=data?.demo_review,source=$('tradeSource').value||'all';
  if(reviewBusy||!info||tradeHistoryDelayed||accountKey(expectedAccount)!==accountKey(data))return;
  const scope=source==='all'?'all three bots':source;
  if(!confirm((action==='reset'?'Start a new history view for ':'Restore the 90-day view for ')+scope+' on both markets for demo account '+data.account+'? Trading continues and MT5 records stay intact.'))return;
  reviewBusy=true;
  $('resetReview').disabled=$('restoreReview').disabled=true;
  try{
    await api('demo-review',{account:info.account,starts:info.starts,source,action});
    notice('Demo history view saved. The next Trades update will show the results.');
  }catch(e){notice(e.message)}
  finally{
    reviewBusy=false;
    if(lastTrades)renderDemoReview(lastTrades,$('tradeSource').value,$('tradeMarket').value);
  }
}
$('resetReview').onclick=()=>changeDemoReview('reset');
$('restoreReview').onclick=()=>changeDemoReview('restore');
function sourceBadge(source){
  const badge=document.createElement('span');
  badge.className='trade-source';
  badge.dataset.source=badge.textContent=source||'Other';
  return badge;
}
function tradeTable(parent,caption,headings,rows){
  const wrapper=document.createElement('div');
  wrapper.className='table-scroll';
  wrapper.tabIndex=0;
  wrapper.setAttribute('role','region');
  wrapper.setAttribute('aria-label',caption);
  const table=document.createElement('table'), title=document.createElement('caption');
  title.textContent=caption;table.append(title);
  const header=document.createElement('thead'), headerRow=document.createElement('tr');
  for(const label of headings){const cell=document.createElement('th');cell.scope='col';cell.textContent=label;headerRow.append(cell);}
  header.append(headerRow);table.append(header);
  const body=document.createElement('tbody');
  for(const values of rows){
    const row=document.createElement('tr');
    values.forEach((value,i)=>{
      const cell=document.createElement('td');
      if(headings[i]==='Source')cell.append(sourceBadge(value));
      else cell.textContent=value;
      row.append(cell);
    });
    body.append(row);
  }
  table.append(body);wrapper.append(table);parent.append(wrapper);
}
function renderRegimes(){
  for(const [symbol,id] of [['XAUUSDm','marketGold'],['BTCUSDm','marketBitcoin']]){
    const node=$(id);
    if(!node)continue;
    const r=liveData?.scalp?.markets?.[symbol]?.regime;
    const age=r?liveClock()-r.as_of:Infinity;
    const status=!quoteFresh(symbol)?'Waiting for fresh quotes':
      !r||age<0||age>=60?'Waiting for 60 consecutive closed minutes':
      r.trend+' · '+r.pace+' · '+r.ratio.toFixed(2)+'× usual range · '+Math.round(100*r.efficiency)+'% efficiency';
    if(node.textContent!==status)node.textContent=status;
  }
}

function renderPerformanceLab(data,mismatch){
  const host=$('performanceLab');
  if(!host)return;
  const report=data.performance_lab,market=$('tradeMarket').value,source=$('tradeSource').value;
  const key=JSON.stringify([market,source,data.server,data.account,data.currency,!!data.error,!!mismatch,report]);
  if(host._review===key)return;
  host._review=null;
  const element=(parent,tag,text,cls)=>{
    const n=document.createElement(tag);
    if(cls)n.className=cls;
    if(text!==null)n.textContent=text;
    parent.append(n);return n;
  };
  host.replaceChildren();
  element(host,'h2','Performance Lab');
  if(data.error||mismatch||!Array.isArray(report?.rows)){
    element(host,'p','Waiting for verified MT5 history.');return;
  }
  const selected=report.rows.filter(r=>(!market||market===r.symbol)&&(!source||source===r.source));
  const count=Object.entries(report.unmatched||{}).reduce((n,[s,v])=>n+(!market||s===market?v:0),0);
  element(host,'p','90 days · '+data.currency+' after linked costs. Each Main or Scalp position counts once. Each Instant batch counts once, even with multiple orders.');
  if(count&&(!source||source==='Aurum Instant Scalp'))element(host,'p',count+' closed Instant positions excluded because the full batch could not be verified.','lab-warning');
  if(!selected.length){
    element(host,'p',['Manual','Other'].includes(source)?'See Trade Autopsy for this source.':'No verified Aurum results for this selection.');
    host._review=key;return;
  }
  const cards=element(host,'div',null,'quote-grid lab-grid');
  const money=v=>Number.isFinite(v)?v.toFixed(2):'—';
  const pct=v=>Number.isFinite(v)?(v*100).toFixed(1)+'%':'—';
  for(const row of selected){
    const card=element(cards,'div',null);
    element(card,'small',row.symbol+' · '+row.count+(row.source==='Aurum Instant Scalp'?' batches':' positions')+' · '+row.days+' active days');
    element(card,'strong',row.setup);
    const total=element(card,'div',money(row.net)+' '+data.currency,row.net<0?'lab-loss':row.net>0?'lab-gain':'lab-total');
    element(total,'small',' net');
    const list=element(card,'dl',null);
    for(const [term,value] of [
      ['Average net',money(row.expectancy)],['Profit factor',money(row.profit_factor)],
      ['Wins / losses / flat',[row.wins,row.losses,row.count-row.wins-row.losses].join(' / ')],
      ['Win rate / break-even',pct(row.win_rate)+' / '+pct(row.break_even)],
      ['Average win / loss',money(row.average_win)+' / '+money(row.average_loss)],
      ['Signed costs',money(row.costs)],['Closed drawdown',money(row.drawdown)],
      ['Latest '+Math.min(20,row.count)+' net',money(row.last20)],['Without best win',money(row.without_best)]
    ]){element(list,'dt',term);element(list,'dd',value);}
    const issue=row.net<0&&row.win_rate>.5?'Losses outweighed more frequent wins.':
      row.net>0&&row.without_best!==null&&row.without_best<=0?'Removing one win erases the profit.':
      row.net<0&&row.net-row.costs>=0?'Linked costs turned a non-negative gross result into a loss.':'';
    if(issue)element(card,'p',issue,'lab-warning');
  }
  element(host,'p','Win rate excludes flat outcomes. Break-even uses the average net win and loss. Drawdown uses closed results only. Without best win removes one largest gain. These figures reflect actual sizes and exits, including manual closes. They cannot predict returns.');
  host._review=key;
}

function renderAutopsy(data){
  const host=$('tradeReview');
  if(!host)return;
  const market=$('tradeMarket').value,source=$('tradeSource').value;
  const report=data.review;
  const mismatch=expectedAccount&&(expectedAccount.account!==data.account||expectedAccount.server!==data.server);
  renderPerformanceLab(data,mismatch);
  const signature=JSON.stringify([market,source,data.server,data.account,data.currency,!!data.error,!!mismatch,report]);
  if(host._review===signature)return;
  host._review=null;
  host.replaceChildren();
  function add(tag,text){
    const n=document.createElement(tag);
    n.textContent=text;host.append(n);return n;
  }
  add('h2','Trade Autopsy');
  if(data.error||mismatch||!report){
    add('p','Waiting for matching MT5 deal history.');
    return;
  }
  const rows=report.positions.filter(p=>(!market||p.symbol===market)&&(!source||p.source===source));
  const money=v=>v.toFixed(2)+' '+data.currency;
  add('p',rows.length+' matching positions after filters and review dates from the latest '+(report.window_count??report.positions.length)+' of '+report.total+
    ' closed in 90 days · '+report.excluded+' incomplete or ambiguous groups excluded before filtering.');
  if(!rows.length){host._review=signature;return}
  const groups=new Map();
  for(const p of rows){
    const label=p.regime?p.regime.trend+' · '+p.regime.pace:'Unavailable';
    const g=groups.get(label)||{count:0,wins:0,net:0,costs:0};
    g.count++;g.wins+=Number(p.net>0);g.net+=p.net;g.costs+=p.costs;groups.set(label,g);
  }
  tradeTable(host,'Results by entry conditions',['Market state','Closed','Wins','Signed costs','Net'],
    Array.from(groups,([name,g])=>[name,g.count,g.wins,money(g.costs),money(g.net)]));
  const label=add('label','Inspect a position');
  const select=document.createElement('select');
  const key=JSON.stringify([data.server,data.account]);
  const previous=host._key===key?host._position:null;
  for(const p of rows){
    const opt=document.createElement('option');
    opt.value=p.position;
    opt.textContent=stamp(p.closed)+' · '+p.symbol+' · '+p.source+' · '+money(p.net)+' · #'+p.position;
    select.append(opt);
  }
  label.append(select);
  if(rows.some(p=>p.position===previous))select.value=previous;
  const detail=add('div','');
  function show(){
    const p=rows.find(r=>r.position===select.value)||rows[0];
    host._position=p.position;host._key=key;
    detail.replaceChildren();
    const r=p.regime;
    const alignment=!r?'Unavailable':r.trend==='Ranging'?'No directional trend':
      (p.side==='Buy')===(r.trend==='Uptrend')?'With trend':'Against trend';
    const outcome=p.gross>0&&p.net<0?'Recorded costs turned a gross gain into a loss.':
      p.net>0?'Closed with a net gain.':p.net<0?'Closed with a net loss.':'Closed flat.';
    const title=document.createElement('h3');
    title.textContent=p.side+' · '+p.volume.toFixed(4)+' lots · '+money(p.net);
    const note=document.createElement('p');
    note.textContent=outcome+' Gross '+money(p.gross)+' · Signed costs '+money(p.costs)+'.';
    detail.append(title,note);
    tradeTable(detail,'Position #'+p.position,['Stage','Time','Source','Average fill','Evidence'],[
      ['Entry',stamp(p.opened),p.source,priceText(p.symbol,p.entry),r?r.trend+' · '+r.pace+' · '+alignment:alignment],
      ['Final exit',stamp(p.closed),p.exit_source,priceText(p.symbol,p.exit),
        p.reason+' · '+p.exits+' exit fills · '+p.seconds+'s held']
    ]);
  }
  select.onchange=show;show();host._review=signature;
}

function renderTrades(data){
  if(data?.error||!Array.isArray(data?.positions)||!Array.isArray(data?.orders)||!Array.isArray(data?.deals)){
    tradeHistoryDelayed=true;
    if(lastTrades&&accountKey(lastTrades)===accountKey(expectedAccount))data=lastTrades;
    else{
      clearTradeViews();tradeHistoryDelayed=true;
      setText('tradeAccountStatus','Account trades unavailable. Waiting to reconnect.');
      setText('tradeHistoryCoverage','');setText('botPositionSummary','Account positions unavailable.');
      return;
    }
  }
  if(!data||!accountKey(data)||(expectedAccount&&accountKey(data)!==accountKey(expectedAccount))){
    clearTradeViews();setText('tradeAccountStatus','Waiting for the matching account.');return;
  }
  if(liveData?.account===data.account&&liveData?.server===data.server&&feedFresh()&&Array.isArray(liveData.positions)){
    data={...data,positions:liveData.positions,
      positions_updated_at:liveData.sampled_at};
  }

  lastTrades=data;
  const stale=(liveClock()||Date.now()/1000)-(data.positions_updated_at||data.updated_at)>5;
  setText('tradeAccountStatus',`${data.server} · account ${data.account} · positions ${stamp(data.positions_updated_at||data.updated_at)} · history ${stamp(data.updated_at)}${stale?' · positions delayed':''}${tradeHistoryDelayed?' · history update delayed; showing last verified records':''}`);
  const market=$('tradeMarket').value,source=$('tradeSource').value;
  const include=row=>(!market||row.symbol===market)&&(!source||row.source===source);
  const number=value=>lotsFormatter.format(value);
  const money=value=>cashFormatter.format(value)+' '+data.currency;
  const price=(symbol,value)=>value?priceText(symbol,value):'—';
  setText('botPositionSummary',`${data.positions.length} open positions · ${data.orders.length} pending · floating ${money(data.positions.reduce((total,p)=>total+p.profit+p.swap,0))}${stale?' · stale':''}`);
  if(typeof syncAurumBot==='function')syncAurumBot();
  if(typeof location!=='undefined'&&location.hash!=='#accountTrades')return;
  renderRegimes();
  renderDemoReview(data,source,market);
  const starts=data.demo_review?.starts||{};
  const positions=data.positions.filter(include);
  const add=(parent,tag,text)=>{const item=document.createElement(tag);item.textContent=text;parent.append(item);return item;};
  // Keep the same nodes for an open broker ticket while its price or P/L changes.
  const host=$('runningTrades'),identity=accountKey(data);
  if(!host._cards||host._account!==identity){
    host._cards=new Map();host._account=identity;
    host._heading=document.createElement('h3');host._summary=document.createElement('p');
  }
  const put=(node,value)=>{if(node.textContent!==String(value))node.textContent=value;};
  put(host._heading,'Open positions · '+positions.length);
  put(host._summary,positions.length?'Floating P/L including swap · '+money(positions.reduce((total,p)=>total+p.profit+p.swap,0)):'No open positions for this selection.');
  const ordered=[host._heading,host._summary],cards=new Map();
  for(const p of positions){
    const key=String(p.ticket);
    let card=host._cards.get(key);
    if(!card){
      card=document.createElement('div');card.className='trade-card';
      card._source=sourceBadge(p.source);card.append(card._source);
      card._title=add(card,'h4','');card._profit=add(card,'strong','');
      card._prices=add(card,'p','');card._details=add(card,'p','');
    }
    card._source.dataset.source=p.source||'Other';put(card._source,p.source||'Other');
    put(card._title,`${p.symbol} · ${p.side} · ${number(p.volume)} lots`);
    put(card._profit,money(p.profit+p.swap));card._profit.className=p.profit+p.swap>=0?'positive':'negative';
    put(card._prices,`Entry ${price(p.symbol,p.entry)} · current ${price(p.symbol,p.current)} · stop ${price(p.symbol,p.stop)} · target ${price(p.symbol,p.target)}`);
    put(card._details,`Ticket ${p.ticket} · opened ${stamp(p.opened)} · swap ${money(p.swap)}`);
    cards.set(key,card);ordered.push(card);
  }
  host._cards=cards;
  if(host.children.length!==ordered.length||ordered.some((node,i)=>host.children[i]!==node))host.replaceChildren(...ordered);
  const filters=JSON.stringify([market,source,starts,data.currency,liveData?.quotes?.XAUUSDm?.digits,liveData?.quotes?.BTCUSDm?.digits]);
  if(host._deals===data.deals&&host._orders===data.orders&&host._reviewData===data.review&&host._filters===filters)return;
  host._deals=data.deals;host._orders=data.orders;host._reviewData=data.review;
  const report=data.review;
  renderAutopsy(report&&Object.keys(starts).length?{...data,review:{...report,
    window_count:report.positions.length,positions:report.positions.filter(p=>!starts[p.source]||p.closed_msc>starts[p.source])}}:data);
  host._filters=filters;
  const orders=data.orders.filter(include),deals=data.deals.filter(d=>include(d)&&(!starts[d.source]||d.time_msc>starts[d.source]));
  const nextOrders=JSON.stringify([market,source,orders,liveData?.quotes?.XAUUSDm?.digits,liveData?.quotes?.BTCUSDm?.digits]);
  if(nextOrders!==ordersSignature){
    ordersSignature=nextOrders;$('pendingTrades').replaceChildren();
    add($('pendingTrades'),'h3',`Pending orders · ${orders.length}`);
    if(!orders.length)add($('pendingTrades'),'p','No pending orders for this selection.');
    else tradeTable($('pendingTrades'),'Pending orders',['Ticket','Source','Market','Order','Lots','Entry','SL','TP'],
      orders.map(o=>[o.ticket,o.source,o.symbol,o.side,number(o.volume),price(o.symbol,o.entry),price(o.symbol,o.stop),price(o.symbol,o.target)]));
  }
  setText('tradeHistoryCoverage',`Last 90 days from ${stamp(data.history_from)} · showing ${deals.length} filtered executions from the latest ${data.deals.length} of ${data.history_total} records for both markets. ${data.history_invalid?data.history_invalid+' invalid records omitted. ':''}Net includes recorded profit, commission, swap and fee on each execution.`);
  const nextHistory=JSON.stringify([data.account,data.server,market,source,deals,liveData?.quotes?.XAUUSDm?.digits,liveData?.quotes?.BTCUSDm?.digits]);
  if(nextHistory===historySignature)return;
  historySignature=nextHistory;$('executedTrades').replaceChildren();
  if(!deals.length)add($('executedTrades'),'p','No executions found for this selection.');
  else tradeTable($('executedTrades'),'MT5 execution history',
    ['Time','Source','Market','Execution','Lots','Fill','Net','Commission','Swap','Fee','Deal','Position'],
    deals.map(d=>[stamp(d.time),d.source,d.symbol,d.side+' · '+d.event,number(d.volume),price(d.symbol,d.price),
      money(d.net),money(d.commission),money(d.swap),money(d.fee),d.ticket,d.position_id]));
}
const trainingPanel=document.createElement('div');
trainingPanel.innerHTML='<button id="trainMore">Retrain both markets</button><p id="trainingStatus" role="status"></p><details><summary>Training reports by market</summary><div id="trainingResults"></div></details>';
$('learningScores').after(trainingPanel);
const feedbackPanel=document.createElement('section');
trainingPanel.after(feedbackPanel);
function renderFeedback(data){
  const expanded=feedbackPanel.querySelector('details')?.open;
  feedbackPanel.replaceChildren();
  const add=(tag,text)=>{
    const node=document.createElement(tag);
    node.textContent=text;
    feedbackPanel.append(node);
  };
  add('h3','Learning from closed trades');
  if(data?.error)add('p','Feedback sync delayed. '+data.error);
  if(!data?.counts){
    if(!data?.error)add('p','Waiting for account trade history.');
    return;
  }
  const counts=data.counts;
  add('p',`${counts.closed||0} closed positions learned · ${counts.pending||0} awaiting reconciliation · ${counts.mixed||0} mixed positions excluded`);
  for(const g of data.groups){
    const change=g.penalty?'Entry threshold raised by '+(100*g.penalty).toFixed(1)+' percentage points':
      g.count<8?'Collecting outcomes ('+g.count+'/8)':'Standard entry threshold';
    add('p',`${g.symbol} · ${g.setup} · ${g.side?'Sell':'Buy'} · v${g.revision} · ${g.wins} wins / ${g.losses} losses / ${g.count-g.wins-g.losses} flat · ${change}`);
  }
  if(data.latest.length){
    const details=document.createElement('details');
    details.open=Boolean(expanded);
    const summary=document.createElement('summary');
    summary.textContent='Recent closed positions';
    details.append(summary);
    for(const t of data.latest){
      const line=document.createElement('p');
      line.textContent=`${stamp(t.closed)} · ${t.symbol} · ${t.setup} · #${t.position} · net ${t.net.toFixed(2)} ${data.currency}`;
      details.append(line);
    }
    feedbackPanel.append(details);
  }
}
$('trainMore').onclick=async()=>{
  $('trainMore').disabled=true;
  try{renderTraining(await api('training',{}));await refresh();}
  catch(err){setText('trainingStatus',err.message);$('trainMore').disabled=false;}
};
function renderTraining(data){
  botTraining=data;
  if(typeof syncAurumBot==='function')syncAurumBot();
  $('trainMore').disabled=['queued','running'].includes(data.status);
  setText('trainingStatus',data.message);
  const score=value=>value==null?'—':value.toFixed(3);
  $('trainingResults').replaceChildren(...Object.entries(data.results||{}).map(([symbol,result])=>{
    const section=document.createElement('div');
    const add=text=>{const p=document.createElement('p');p.textContent=text;section.append(p);};
    if(result.error)add(symbol+' · '+result.error);
    else{
      add(`${symbol} · ${result.candles.toLocaleString()} / ${result.requested.toLocaleString()} requested H1 candles · ${stamp(result.first)} to ${stamp(result.last)}`);
      add(`H1 Brier ${score(result.model.brier)} · baseline ${score(result.model.baseline_brier)}`);
      if(result.previous)add(`Previous run · ${result.previous.candles.toLocaleString()} candles · Brier ${score(result.previous.model?.brier)}. Scores may cover different dates.`);
      if(result.candles<result.requested)add('History is limited by Exness availability or MT5 Max bars in chart.');
    }
    if(result.analyzer){
      const a=result.analyzer;
      add(a.error?'M15 training · '+a.error:`M15 directional benchmark · ${a.candles.toLocaleString()} candles · Brier ${score(a.model?.brier)} · baseline ${score(a.model?.baseline_brier)}`);
      for(const outcome of a.outcomes||[]){
        add(`${outcome.name} target-before-stop · ${outcome.model.resolved} resolved setups · Brier ${score(outcome.model.brier)} · baseline ${score(outcome.model.baseline_brier)} · recent test ${outcome.holdout.trades} selected trades · ${score(outcome.holdout.net_r)} R`);
        if(outcome.readiness)add(mainReadinessText(outcome.readiness));
      }
    }
    return section;
  }));
}
function mainReadinessText(r){
  if(!r)return 'Waiting for training evidence.';
  const checks=r.checks||{};
  if(!checks.history)return `Training incomplete · ${r.resolved}/${r.required_resolved} resolved setups · ${r.scored}/${r.required_scored} scored forecasts. More matching broker history is needed.`;
  const failures=[];
  if(!checks.costs)failures.push('recent modeled return is not positive after costs');
  const quality=checks.model_quality?'online model beat its baseline':'online model has not beaten its baseline, so entries use the baseline probability';
  return failures.length?'Model validation blocked · '+failures.join(' · ')+' · '+quality:
    'Training and cost checks passed · '+quality+' · Individual entry probability and pattern checks still apply.';
}
function mainHistoryText(coverage){
  if(!coverage)return '';
  const reasons={older_unavailable:'MT5 has not returned older candles after bounded requests',
    page_budget:'History retrieval page limit reached; further history will be checked',
    terminal_cap:'MT5 chart-history cap reached',requested_complete:'Requested history loaded'};
  return Object.entries(coverage.frames||{}).map(([frame,c])=>`${frame}: ${Number(c.loaded).toLocaleString()} / ${Number(c.limit).toLocaleString()} available under the terminal cap · ${reasons[c.stop]||'History status unavailable'}`).join('\n');
}
const strategyFields = [
  ['min_confidence', 'Minimum confidence (%)', 55, 80, 100],
  ['stop_atr', 'Stop distance (× ATR)', 1, 4, 1],
  ['target_r', 'Profit target (× initial risk)', .5, 5, 1],
  ['max_spread_atr', 'Maximum spread (% of ATR)', 2, 30, 100],
];
const strategyPanel = document.createElement('article');
strategyPanel.id='strategies';
strategyPanel.innerHTML = `
  <h2>Strategy</h2>
  <p id="activeStrategy"></p>
  <button id="rollbackStrategy" disabled>Restore previous strategy</button>
  <p id="strategyNotice" role="status"></p>
  <details><summary>Try a new version</summary>
    <form id="strategyForm">
      <label>Version name<input name="name" required maxlength="60"></label>
      <label>Execution engine<select name="engine"><option value="patterns">M15 patterns with H1/H4 confirmation</option><option value="h1">Previous H1 structure strategy</option></select></label>
      <label id="patternMarketField">Markets<select name="markets"><option value="XAUUSDm,BTCUSDm">Gold and Bitcoin</option><option value="XAUUSDm">Gold only</option><option value="BTCUSDm">Bitcoin only</option></select></label>
      <label id="retestField"><input name="include_retests" type="checkbox"> Include qualified breakout retests in this version</label>
      <fieldset id="setupField"><legend>Enabled setups</legend>
        <label><input name="setup_gold_breakout" type="checkbox"> Gold range breakout</label>
        <label><input name="setup_gold_sweep" type="checkbox"> Gold liquidity sweep</label>
        <label><input name="setup_gold_retest" type="checkbox"> Gold breakout retest</label>
        <label><input name="setup_btc_breakout" type="checkbox"> Bitcoin range breakout</label>
        <label><input name="setup_btc_sweep" type="checkbox"> Bitcoin liquidity sweep</label>
        <label><input name="setup_btc_retest" type="checkbox"> Bitcoin breakout retest</label>
      </fieldset>
      <div id="legacyRuleFields">
      <label>Entry events<select name="event_mode"><option>BOS and CHoCH</option><option>BOS only</option></select></label>
      ${strategyFields.slice(0,3).map(([key,label,min,max]) => `<label>${label}<input name="${key}" type="number" min="${min}" max="${max}" step="any" required></label>`).join('')}
      </div>
      <label>Maximum spread (% of ATR)<input name="max_spread_atr" type="number" min="2" max="30" step="any" required></label>
      <p id="patternRuleSummary">Pattern execution uses the qualified signal's zone, stop and target. The outcome model, H1/H4 alignment and historical-pattern filter must pass. Timed exits run after 24 completed M15 candles for positions already open, including after disarm or restart. Paper positions use the same time limit.</p>
      <button class="primary">Save and select version</button>
    </form>
  </details>
  <details><summary>Saved versions</summary><div id="strategyHistory"></div></details>
  <p>Switching versions disarms the bot and selects paper mode.</p>`;
$('events').parentElement.before(strategyPanel);
const analyzerPanel = document.createElement('article');
analyzerPanel.id='analyzer';
analyzerPanel.innerHTML = `
  <header class="section-head"><h2>Market analyzer</h2><a href="#sandbox">View paper trials</a></header>
  <div class="market-picker" role="group" aria-label="Choose a market">
    <button type="button" data-market="XAUUSDm" aria-pressed="true"><strong>Gold</strong><span>XAUUSDm</span><small></small><b></b></button>
    <button type="button" data-market="BTCUSDm" aria-pressed="false"><strong>Bitcoin</strong><span>BTCUSDm</span><small></small><b></b></button>
  </div>
  <p id="signalClock" class="training-note">Waiting for broker time…</p>
  <p id="signalRefreshError" role="status" hidden>Some signal details could not refresh. Retrying automatically.</p>
  <div class="market-pages" role="group" aria-label="Choose analysis">
    <button type="button" data-page="signal" aria-pressed="true">Current signal</button>
    <button type="button" data-page="research" aria-pressed="false">Research</button>
    <button type="button" data-page="tracking" aria-pressed="false">Feed &amp; tracking</button>
  </div>
  <div id="marketReports">Waiting for market history.</div>

  <p>Official release calendars · <a href="https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm" target="_blank" rel="noopener noreferrer">Fed decisions</a> · <a href="https://www.bls.gov/schedule/" target="_blank" rel="noopener noreferrer">US inflation and jobs</a></p>
  <details><summary>How to read the backtests</summary>
    <p>The outcome model learns whether the target is hit before the stop within 24 M15 candles. Timeouts count as no target. It learns only after an exit candle closes. The replay enters at the next M15 open inside the zone. Stop wins if both levels are touched. Recorded spread is included, plus an assumed 0.02 R per completed trade for additional costs. This allowance is a sensitivity assumption. Actual commission, swap and slippage need verification against Exness fills. Selected trades never overlap within one setup. Models continue learning as outcomes mature throughout each test period.</p>
  </details>`;
strategyPanel.before(analyzerPanel);
const marketButtons=analyzerPanel.querySelectorAll('[data-market]');
const pageButtons=analyzerPanel.querySelectorAll('[data-page]');
function showAnalysis(){
  const market=analyzerPanel.querySelector('[data-market][aria-pressed="true"]').dataset.market;
  const page=analyzerPanel.querySelector('[data-page][aria-pressed="true"]').dataset.page;
  for(const panel of $('marketReports').querySelectorAll('[data-report]')){
    panel.hidden=panel.dataset.report!==market;
    for(const area of panel.querySelectorAll('[data-area]'))area.hidden=area.dataset.area!==page;
  }
}
for(const buttons of [marketButtons,pageButtons]){
  for(const button of buttons)button.onclick=()=>{
    for(const item of buttons)item.setAttribute('aria-pressed',String(item===button));
    showAnalysis();
    updateMarketButtons();
  };
}
function updateMarketButtons(){
  for(const button of marketButtons){
    const symbol=button.dataset.market;
    const quote=currentQuote(symbol);
    const fresh=quoteFresh(symbol);
    button.dataset.fresh=String(Boolean(fresh));
    button.querySelector('small').textContent=marketStateLabel(symbol);
    const matches=!expectedAccount||accountKey(expectedAccount)===accountKey(liveData);
    const price=quote&&matches?(fresh?'':'Last known · ')+
      'Bid '+priceText(symbol,quote.bid)+'  ·  Ask '+priceText(symbol,quote.ask):'Waiting for MT5 prices';
    const label=button.querySelector('b');
    if(label.textContent!==price)label.textContent=price;
    if(button.getAttribute('aria-pressed')==='true'){
      const now=liveClock(),report=marketReportCache[symbol];
      const closed=matches&&report&&accountKey(report)===accountKey(liveData)?report.last+900:null;
      const seconds=Number.isFinite(now)?900-Math.floor(now)%900:0;
      const countdown=Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0');
      const tick=matches&&quote?.time_msc?new Date(quote.time_msc).toLocaleTimeString():'—';
      const status=liveData?.error?liveData.error:!matches?'Waiting for matching account':!fresh?
        marketStateLabel(symbol):!closed||delayedMarketReports.has(symbol)||now>=closed+900?
        'Waiting for the latest closed M15 candle':'Next M15 close in '+countdown;
      setText('signalClock',symbol+' · Last MT5 tick '+tick+' · '+status);
    }
  }
}
updateMarketButtons();
const compressionPanel=document.createElement('article');
compressionPanel.innerHTML='<header class="section-head"><h2>Gold compression sandbox</h2><a href="#analyzer">View market signals</a></header><div id="compressionTrialBody">Waiting for gold history.</div>';
const forwardPanel=document.createElement('article');
forwardPanel.innerHTML='<h2>Gold breakout forward trial</h2><div id="goldTrialBody" role="status">Waiting for the gold market report.</div>';

const comparison=document.createElement('section');
$('learning').append(comparison);
const strategyComparison=document.createElement('section');
strategyComparison.id='strategyComparison';
$('learning').prepend(strategyComparison);
let comparisonSignature='';
function renderStrategyComparison(data){
  const signature=JSON.stringify(data);
  if(signature===comparisonSignature)return;
  comparisonSignature=signature;
  strategyComparison.replaceChildren();
  const add=(parent,tag,text)=>{
    const node=document.createElement(tag);node.textContent=text;parent.append(node);return node;
  };
  add(strategyComparison,'h2','Strategy comparison');
  add(strategyComparison,'p',data.active
    ? 'Active strategy · '+data.active.name+' · revision '+data.active.id
    : 'Waiting for the active strategy.');
  add(strategyComparison,'p','Compare dates, data source and sample size before selecting a version. Historical results include modeled costs. R measures return relative to planned risk.');
  if(data.error)add(strategyComparison,'p',data.error);
  if(data.gold_selector?.base){
    const study=data.gold_selector;
    const panel=add(strategyComparison,'details','');
    add(panel,'summary','Gold automatic strategy selection · latest 12 months');
    add(panel,'p','Exness XAUUSDm · '+(study.test_candles??study.candles)+' evaluated candles · '+stamp(study.test_start)+' to '+stamp(study.test_end??study.last));
    add(panel,'p','Selects only structure-confirmed setups. Uses completed paper trades from the prior year in similar volatility conditions. Waits for positive evidence from at least 12 observations.');
    for(const [cost,label] of [['base','Recorded spread + 0.02R'],['stress','Recorded spread + 0.05R']]){
      const rows=[];
      for(const [rule,stats] of Object.entries(study[cost].policies))
        for(const [period,row] of [...Object.entries(stats.annual),['Evaluation window',stats.overall]])
          rows.push([rule==='market selector'?'Automatic selection':'Structure-only benchmark',period,row.trades,row.net_r.toFixed(2),row.max_drawdown_r.toFixed(2)]);
      tradeTable(panel,label,['Rule','Period','Trades','Net R','Drawdown R'],rows);
    }
    add(panel,'p','Research only. The benchmark uses existing setups before model filters. Both cost scenarios rerun the selection decisions. Review trade count and drawdown alongside net return.');
  }
  if(Object.keys(data.stability||{}).length){
    const evidence=add(strategyComparison,'details','');
    add(evidence,'summary','Breakout stability across market conditions');
    add(evidence,'p','Exness historical replay. Compression requires the last five closed M15 candle ranges to average less than the preceding fifteen. Both rules require H1/H4 agreement. Costs include opening spread and 0.02R per trade. Stress adds another 0.03R.');
    for(const [market,study] of Object.entries(data.stability)){
      add(evidence,'h3',market);
      add(evidence,'p',stamp(study.first)+' to '+stamp(study.last)+' · '+study.candles+' M15 candles');
      for(const [policy,result] of Object.entries(study.policies)){
        const label=policy==='compression'?'Breakout after compression':'All aligned breakouts';
        tradeTable(evidence,label,['Period','Trades','Net R','Drawdown R'],[
          ...Object.entries(result.annual),['Full period',result.overall],['Higher costs',result.stress]
        ].map(([period,s])=>[period,s.trades,s.net_r.toFixed(2),s.max_drawdown_r.toFixed(2)]));
      }
    }
  }
  const controls=add(strategyComparison,'div','');
  const restore=add(controls,'button','Restore previous strategy');
  restore.disabled=!data.saved.can_rollback;
  restore.onclick=()=>changeStrategy('strategies/rollback',{});
  const grid=add(strategyComparison,'div','');grid.className='grid';
  for(const row of data.rows){
    const card=add(grid,'article','');
    add(card,'h3',row.name+' · '+row.market);
    add(card,'p',row.evidence+' · '+row.source);
    add(card,'p',stamp(row.first)+' → '+stamp(row.end)+' (end exclusive)');
    const r=row.stats;
    const number=v=>Number.isFinite(v)?v.toFixed(2):'—';
    tradeTable(card,'Recent historical performance',['Trades','Winners','Win rate','Net R','Average R','Drawdown R'],
      [[r.trades??0,r.wins??'—',r.win_rate==null?'—':number(r.win_rate*100)+'%',number(r.net_r),
        number(r.mean_r??r.expectancy_r),number(r.max_drawdown_r)]]);
    if(row.structure_version)add(card,'p','Structure rules · '+row.structure_version);
    if(row.raw_stats){
      const raw=row.raw_stats;
      add(card,'p','Before model and pattern filters · '+raw.trades+' trades · '+number(raw.net_r)+' R · '+(raw.win_rate==null?'—':number(raw.win_rate*100)+'%')+' wins. H1/H4 structure agreement is included.');
    }
    if(Object.keys(row.blockers||{}).length){
      const details=add(card,'details','');
      add(details,'summary','Why setups fail qualification');
      const labels={history:'Training history',model:'Model evidence',probability:'Target probability',pattern:'Historical pattern evidence',sample:'Sample size',brier:'Forecast error',expectancy:'After-cost return'};
      for(const [key,count] of Object.entries(row.blockers)){
        add(details,'p',(labels[key]||key)+' · '+count+' failed checks');
      }
      add(details,'p','A setup may fail several checks. Counts overlap.');
    }
    if(row.earlier)add(card,'p','Earlier 75% · '+row.earlier.trades+' trades · '+number(row.earlier.net_r)+' R');
    add(card,'p',row.note);
    const revisions=data.saved.revisions.filter(r=>row.revision_ids.includes(r.id));
    if(revisions.length){
      const label=add(card,'label','Choose a saved execution version');
      const select=add(label,'select','');
      for(const revision of revisions){
        const option=add(select,'option',revision.name+' · v'+revision.id);
        option.value=revision.id;
      }
      select.value=revisions.some(r=>r.id===data.saved.active_id)?data.saved.active_id:revisions[0].id;
      const button=add(card,'button','Select version in paper mode');
      const update=()=>{button.disabled=Number(select.value)===data.saved.active_id;};
      select.onchange=update;update();
      button.onclick=()=>{if(window.confirm('Select this saved version? Aurum will disarm and use paper mode.'))
        changeStrategy('strategies/activate',{id:Number(select.value)});};
    }else add(card,'p','Observation only · no matching execution version is available.');
  }
  if(!data.rows.length)add(strategyComparison,'p','Waiting for broker history or a saved research report.');
  add(strategyComparison,'p','For a new execution version, open Settings → Strategy. Version selection disarms Aurum and selects paper mode.');
}
function sessionTable(parent,title,rows){
  tradeTable(parent,title,['Session (UTC)','Setups','Closed','Wins','Net R','R/trade'],
    Object.entries(rows).map(([name,row])=>[name,row.setups,row.trades,row.wins,
      row.net_r.toFixed(2),row.average_r?.toFixed(2)??'—']));
}
const sessionHours='Fixed UTC buckets · Asia 00–07 · London 07–13 · overlap 13–17 · New York 17–22 · rollover 22–00.';
function renderMarketReports(reports) {
  reports=retainMarketReports(reports,accountKey(expectedAccount));
  const signature=JSON.stringify(reports);
  if(signature===marketReportSignature)return;
  const report=reports?.XAUUSDm;
  const sandbox=$('compressionTrialBody');
  sandbox.replaceChildren();
  const note=text=>{const p=document.createElement('p');p.textContent=text;sandbox.append(p);};
  const trial=report?.compression_trial;
  if(trial?.summary){
    const day=seconds=>new Date(seconds*1000).toISOString().slice(0,10);
    note((trial.active?'Running':'Entry window ended')+' · '+stamp(trial.start)+' to '+stamp(trial.end)+' · '+trial.daily_limit+' entries max per UTC day.');
    const metrics=document.createElement('dl');
    metrics.className='replay-metrics';
    for(const [label,value] of [
      ['Closed trades',trial.summary.trades],['Wins',trial.summary.wins],
      ['Net return',trial.summary.net_r.toFixed(2)+' R'],['Max drawdown',trial.summary.max_drawdown_r.toFixed(2)+' R']
    ]){
      const tile=document.createElement('div');
      const term=document.createElement('dt');
      const detail=document.createElement('dd');
      term.textContent=label;
      detail.textContent=value;
      tile.append(term,detail);
      metrics.append(tile);
    }
    sandbox.append(metrics);
    note('Exness demo candles with modeled fills and costs.');
    tradeTable(sandbox,'Daily results by entry date (UTC)',['Date','Closed','Pending','Net R'],
      trial.daily.map(d=>[day(d.day),d.entries,d.pending,d.net_r.toFixed(2)]));
    if(trial.trades.length)tradeTable(sandbox,'Paper trade log',['Entry time','Side','Result','Closed at','Net R'],
      trial.trades.slice().reverse().map(t=>[stamp(t.entry),t.side===1?'Buy':'Sell',t.outcome??'Pending',
        t.exit_time==null?'—':stamp(t.exit_time),t.net_r==null?'—':t.net_r.toFixed(2)]));
  }else note(trial?.status||report?.error||'Waiting for Aurum to report the gold sandbox status.');
  const hostTrial=$('goldTrialBody');
  hostTrial.replaceChildren();
  const add=(tag,value)=>{const node=document.createElement(tag);node.textContent=value;hostTrial.append(node);};
    if(report?.gold_trial){
      const trial=report.gold_trial;
      if(trial.error)add('p',trial.error);
      else {
        add('p',trial.candidate.trades+' / 30 candidate paper closes · '+trial.opportunities+' observed breakouts');
        for(const [label,stats] of [['After-cost rule',trial.candidate],['Full breakout filters',trial.reference],['Candidate skips',trial.skipped]])
          add('p',label+' · '+stats.trades+' resolved · '+stats.net_r.toFixed(2)+' R · drawdown '+stats.max_drawdown_r.toFixed(2)+' R');
        add('p','Demo-feed paper replay · opening spread + 0.02R modeled costs. Skipped opportunities can overlap.');
      }
    }
    else add('p',report?.error || report?.gold_trial_status || 'Waiting for an eligible account and gold candle history.');
  comparison.replaceChildren();
  const rows=[];
  for(const [symbol,report] of Object.entries(reports)){
    const p=report.personal;
    if(!p?.paired)continue;
    if(report.btc_pullback){
      const b=report.btc_pullback,r=b.selected;
      rows.push([symbol,'BTC trend pullback · shadow',stamp(b.first_test),stamp(b.last),r.trades,r.mean_r?.toFixed(3)??'—',r.net_r.toFixed(2),r.max_drawdown_r.toFixed(2)]);
    }
    for(const [name,r] of [['Qualified patterns · 2R',p.results.aurum_qualified],
                          [p.version+' · 1R',p.results.personal],
                          ...Object.entries(p.paired).map(([target,stats])=>['Matched entries · '+target,stats])]){
      rows.push([symbol,name,stamp(p.first_test),stamp(p.last_test),r.trades,
        r.mean_r?.toFixed(3)??'—',r.net_r.toFixed(2),r.max_drawdown_r.toFixed(2)]);
    }
  }
  if(rows.length)tradeTable(comparison,'Strategy comparison · recent historical replay',
    ['Market','Policy','From','Through','Trades','Net R/trade','Net R','Max drawdown R'],rows);
  signalNodes=[];
  const pct = value => value == null ? '—' : (value*100).toFixed(1)+'%';
  const num = value => value == null ? '—' : value.toFixed(2);
  const markets = ['XAUUSDm', 'BTCUSDm'].map(symbol => {
    const card = document.createElement('section');
    card.dataset.report=symbol;
    let destination=card;
    const add = (tag, value, parent = destination) => {
      const node = document.createElement(tag);
      node.textContent = value;
      parent.append(node);
      return node;
    };
    card.setAttribute('aria-label',symbol==='XAUUSDm'?'Gold analysis':'Bitcoin analysis');
    const report = reports[symbol];
    const threshold=pct(report?.match_threshold??.70);
    if (!report || report.error || !report.context || !report.model || !Array.isArray(report.strategies)) {
      add('p', report?.error || (report ? 'Incomplete M15, H1 and H4 analysis.' : 'Waiting for the first verified '+symbol+' candle report.'));
      add('small','Aurum retries automatically. Live quotes and candle analysis update separately.');
      return card;
    }
    if(report.historyDelay)add('p',report.historyDelay+' · Showing previous analysis. Retrying automatically.');
    const signalPage=add('div','',card);
    signalPage.dataset.area='signal';
    const research=add('div','',card);
    research.dataset.area='research';
    const tracking=add('div','',card);
    tracking.dataset.area='tracking';
    add('h3','Strategy research',research);
    add('p','These studies compare simulated trades. A shadow strategy records what it would have done without placing an order.',research);
    add('h3','Prices and observation history',tracking);
    const quoteLine=add('p','Waiting for independent live prices.',tracking);
    const guide=add('details','',research);
    add('summary','How to read the numbers',guide);
    add('p','1R is the amount risked on one trade. Net R adds gains and losses. Drawdown is the largest drop from a previous peak. One basis point (bp) is 0.01%.',guide);
    add('p','A holdout is a later period used to check earlier model choices. A lower Brier score means more accurate probability estimates. A baseline is the simpler rule used for comparison.',guide);
    function topic(parent,title,description){
      const panel=add('details','',parent);
      panel.className='analysis-topic';
      const summary=add('summary','',panel);
      add('strong',title,summary);
      add('small',description,summary);
      return panel;
    }
    destination=signalPage;
    if(report.timing){
      const timing=report.timing;
      const details=topic(tracking,"Are prices up to date?",
        "Compare the MT5 quote, the latest closed candle and the computer clock.");

      add('p',timing.reason,details);
      if(timing.checked_at){
        add('p',`Windows time ${stamp(timing.checked_at)} · MT5 quote time ${stamp(timing.tick_at)}`,details);
        add('p',`Terminal M15 candle ended ${stamp(timing.closed_open+900)} · current candle opened ${stamp(timing.current_open)}`,details);
        add('p',`Analyzed M15 candle ended ${stamp(timing.analyzed_open+900)} · Windows minus quote time ${timing.quote_clock_difference.toFixed(1)}s`,details);
      }
    }
    if(report.chart_study){
      const study=report.chart_study, idea=study.idea;
      const details=topic(research,"Chart filter suggestions",
        "Check whether avoiding a three-candle pattern helped in past tests. Applying a filter changes your strategy.");

      add('p','Last three M15 candles: '+(study.current||'incomplete')+'. U = up body, D = down body, N = small body.',details);
      if(idea){
        add('p', 'Study skipping '+idea.side+' on '+idea.motif+'. Average next-bar move: '+num(idea.train_bp)+' bp in discovery ('+idea.training+' samples), '+num(idea.test_bp)+' bp in validation ('+idea.validation+'). Gross movement only.',details);
        const approved=activeRules?.motif_guards?.[symbol];
        if(approved)add('p','Active filter: skip '+approved.side+' on '+approved.motif+'. Restore the prior revision in Settings to undo.',details);
        if(idea.confirmed && activeRules?.engine==='patterns' && (activeRules.symbols||['BTCUSDm','XAUUSDm']).includes(symbol) && !(approved?.side===idea.side && approved?.motif===idea.motif)){
          const btn=add('button','Apply filter in new strategy revision',details);
          btn.onclick=()=>{if(window.confirm('Activate a new revision and disarm Aurum? This filter can block matching entries.'))
            changeStrategy('strategies',{name:symbol+' chart filter '+idea.motif,rules:{...activeRules,motif_guards:{...activeRules.motif_guards,[symbol]:{side:idea.side,motif:idea.motif}}}});};
        }else if(!idea.confirmed)add('p','Keep observing. The validation sample or direction does not qualify.',details);
      }else add('p','Collecting independent chart sequences.',details);
    }
    if(report.btc_pullback){
      const b=report.btc_pullback;
      const details=topic(research,"Bitcoin trend pullbacks",
        "See how often Bitcoin recovered after a dip or rally against the trend.");

      add('p',b.latest.side+' · '+b.latest.reason,details);
      add('p',b.resolved+' resolved training examples · '+b.selected.trades+' selected historical entries',details);
      for(const [hour,result] of Object.entries(b.aligned_by_utc||{})){
        add('p',hour.padStart(2,'0')+' UTC session · '+result.trades+' aligned replay entries · '+num(result.mean_r)+' R per entry',details);
      }
    }
    if(report.personal){
      const personal=report.personal;
      const details=topic(research,"Aurum Personal · original rules",
        "Compare the original entries with different profit targets.");

      add('p',`Training used ${personal.resolved} resolved setups. Replay starts ${stamp(personal.first_test)}.`,details);
      const labels={personal:'Selected 1R entries',all_1r:'All aligned 1R entries',all_2r:'All aligned 2R entries',aurum_qualified:'Qualified Aurum patterns (all setup types)'};
      for(const [key,result] of Object.entries(personal.results)){
        add('p',`${labels[key]} · ${result.trades} trades · ${pct(result.win_rate)} wins · ${num(result.net_r)}R net · ${num(result.max_drawdown_r)}R drawdown`,details);
      }
      if(!personal.latest.length)add('p','Latest closed candle has no aligned entry.',details);
      for(const row of personal.latest){
        add('p',`${row.setup} ${row.side} · ${row.qualifies?'qualifies for shadow tracking':'skipped'} · estimated win rate ${pct(row.probability)} · ${row.observations} prior group outcomes`,details);
      }
    }
    if(report.personal){
      const v2=report.personal.v2_shadow;
      const details=topic(research,"Aurum Personal v2 · choosing a setup",
        "See how adapting to market conditions compares with a fixed order of preference.");

      add('p','Research only · no broker orders. Separate learning for each market.',details);
      if(!v2){
        add('p','No v2 report yet. Run Retrain both markets in Learning status.',details);
      }else if(v2.error){
        add('p','V2 research unavailable: '+v2.error,details);
      }else{
        for(const [key,result] of Object.entries(v2.results||{})){
          const label=key==='contextual'?'Adaptive selection':'Fixed-priority baseline';
          add('p',label+' · '+result.trades+' trades · '+pct(result.win_rate)+' wins · '+num(result.net_r)+'R net · '+num(result.max_drawdown_r)+'R drawdown',details);
        }
        const f=v2.forecast||{};
        add('p','Resolved holdout forecasts: '+(f.scored||0)+' · Brier '+num(f.brier)+' vs neutral baseline '+num(f.baseline_brier)+' (lower is better)',details);
        if(!v2.latest?.length)add('p','Latest closed candle has no aligned entry.',details);
        for(const row of v2.latest||[]){
          add('p',row.setup+' · '+(row.side===1?'Buy':'Sell')+' · '+row.regime+' · '+(row.eligible?'Shadow eligible':'Skipped')+' · estimated profitable-close probability '+pct(row.probability)+' · mean '+num(row.mean_r)+'R · effective sample '+num(row.effective_n),details);
        }
        if(v2.periods?.length){
          const periods=add('details','',details);
          add('summary','Chronological holdout segments',periods);
          for(const [i,period] of v2.periods.entries()){
            add('p','Segment '+(i+1)+' · adaptive '+period.contextual.trades+' trades / '+num(period.contextual.net_r)+'R · baseline '+period.baseline.trades+' trades / '+num(period.baseline.net_r)+'R',periods);
          }
        }
      }
    }
    if(report.personal){
      const v=report.personal.v21_shadow;
      const details=topic(research,"Aurum Personal v2.1 · choosing a target",
        "Compare target distances and see which setups had enough evidence to qualify.");

      add('p','Research only. Matched close-anchored target multiples; actual fill reward/risk may differ.',details);
      if(!v)add('p','No v2.1 report yet. Restart updated Aurum and retrain both markets.',details);
      else if(v.error)add('p','V2.1 research unavailable: '+v.error,details);
      else{
        for(const [target,policies] of Object.entries(v.results||{})){
          add('h4',target+'R target comparison',details);
          for(const [name,result] of Object.entries(policies)){
            add('p',name+' · '+result.trades+' trades · '+pct(result.win_rate)+' wins · '+num(result.net_r)+'R net · '+num(result.max_drawdown_r)+'R drawdown',details);
          }
        }
        add('p','Resolved forecasts (nonoverlapping within each setup/direction/target): '+v.forecast.scored+' · Brier '+num(v.forecast.brier)+' vs family baseline '+num(v.forecast.baseline_brier),details);
        if(v.regime_quality){
          const q=v.regime_quality;
          add('h4','Market data quality · gap-aware regime',details);
          add('p','Unknown regimes: '+q.old_unknown+' before / '+q.new_unknown+' after · '+q.recovered+' recovered decision candles',details);
          for(const [reason,count] of Object.entries(q.counts||{}))add('p',reason+': '+count,details);
          add('p','Recurring short breaks are inferred from historical timestamps; unverified gaps and reopening warm-up remain blocked.',details);
        }else add('p','Gap-aware report not loaded. Restart the updated server and retrain.',details);
        const why=add('details','',details);
        why.open=true;
        add('summary','Candidate qualification counts (across all target variants)',why);
        for(const [reason,count] of Object.entries(v.rejections||{}))add('p',reason+': '+count,why);
        for(const [level,count] of Object.entries(v.eligible_levels||{}))add('p','Eligible using '+level+' evidence: '+count,why);
        if(!v.latest?.length)add('p','Latest candle: no aligned setup.',details);
        for(const row of v.latest||[])add('p',row.setup+' · '+row.target+'R · '+row.regime+' · '+row.level+' · '+row.reason+' · '+row.n+' observations · '+num(row.mean_r)+'R mean',details);
        const segments=add('details','',details);
        add('summary','Chronological holdout segments',segments);
        for(const [i,segment] of (v.periods||[]).entries()){
          for(const [target,policies] of Object.entries(segment)){
            add('p','Segment '+(i+1)+' · '+target+'R · '+Object.entries(policies).map(([p,r])=>p+' '+r.trades+' trades / '+num(r.net_r)+'R').join(' · '),segments);
          }
        }
      }
    }
    function renderMovement(v,parent){
      if(!v||v.error){add('p',v?.error||'Retrain to build the movement study.',parent);return;}
      add('p','Full 12h price path (not realised profit): '+v.excursion.samples+' nonoverlapping samples · median MFE '+num(v.excursion.median_mfe_r)+'R · median MAE '+num(v.excursion.median_mae_r)+'R',parent);
      for(const [name,result] of Object.entries({baseline:v.baseline,adaptive:v.adaptive,'matched baseline':v.matched_baseline})){
        add('p',name+' · '+result.trades+' trades · '+num(result.net_r)+'R net · '+num(result.mean_r)+'R mean · '+num(result.max_drawdown_r)+'R drawdown',parent);
      }
      add('p','Assumptions: '+v.fee_bps+' bps round-trip price cost plus '+v.extra_r+'R; stop first if intrabar order unknown. Exploratory policy search, not proven edge.',parent);
      const variants=add('details','',parent);
      add('summary','Fixed targets, timeouts, trailing and partial exit comparisons',variants);
      for(const p of v.policies||[])add('p',p.mode+' · '+p.target_r+'R · '+p.minutes+' min max · '+p.trades+' trades · '+num(p.mean_r)+'R mean · target median '+num(p.median_target_minutes)+' min',variants);
      const segments=add('details','',parent);
      add('summary','Chronological adaptive holdout segments',segments);
      for(const [i,p] of (v.segments||[]).entries())add('p','Segment '+(i+1)+' · '+p.trades+' trades · '+num(p.net_r)+'R net',segments);
    }
    if(report.personal){
      const movement=topic(research,"How far did price move?",
        "Compare potential gains, reversals and different ways to exit a trade.");

      renderMovement(report.personal.movement_shadow,movement);
    }
    function renderEntryStudies(studies,parent){
      if(!studies||studies.error){add('p',studies?.error||'Retrain to generate cost-aware research.',parent);return;}
      add('p','Same scheduled opportunities; no-fill is zero return per opportunity. 2R actual-fill target, 6h maximum hold. Training and validation select policy before final holdout.',parent);
      for(const [fee,v] of Object.entries(studies)){
        const group=add('details','',parent);
        group.open=fee==='20.0'||fee==='0.0';
        add('summary',fee+' bps additional round-trip scenario',group);
        add('p','Frozen selected policy: '+(v.selected_policy||'None qualified')+' · median historical decision spread '+num(v.median_decision_spread_bps)+' bps · median estimated baseline cost '+num(v.median_baseline_estimated_cost_r)+'R',group);
        for(const [p,r] of Object.entries(v.policies)){
          const h=r.holdout;
          add('p',p+' · '+h.trades+'/'+h.opportunities+' filled · '+num(h.net_r)+'R net · '+num(h.mean_per_opportunity)+'R/opportunity · '+num(h.mean_r)+'R/trade · '+num(h.max_drawdown_r)+'R drawdown',group);
        }
        const q=add('details','',group);
        add('summary','Why training and validation did not qualify',q);
        for(const [p,d] of Object.entries(v.qualification||{})){
          const r=v.policies[p];
          add('p',p+' · train '+r.train.trades+' fills / '+num(r.train.mean_per_opportunity)+'R per opportunity · lower '+num(d.training_lower_r)+'R · validation '+r.validation.trades+' fills / '+num(r.validation.mean_per_opportunity)+'R · '+(d.reasons.join(' / ')||'qualified'),q);
        }
        const context=add('details','',group);
        add('summary','Baseline by setup, direction and UTC session',context);
        for(const c of v.contexts||[])add('p',c.setup+' · '+(c.side>0?'long':'short')+' · '+c.session+' · '+c.trades+' trades · '+num(c.mean_r)+'R mean',context);
        const diagnostic=add('details','',group);
        add('summary','Coverage and rejected entries',diagnostic);
        for(const [reason,n] of Object.entries(v.counts||{}))add('p',reason+': '+n,diagnostic);
        for(const [p,counts] of Object.entries(v.rejections||{}))add('p',p+': '+Object.entries(counts).map(([r,n])=>r+' '+n).join(' · '),diagnostic);
      }
    }
    if(report.personal){
      const entries=topic(research,"What did entries cost?",
        "See how spreads, fees and missed entries affected the Exness replay.");

      const c=report.broker_history_coverage;
      if(c)add('p','Broker M15 loaded '+c.loaded_m15+' / requested '+c.requested_m15+' · analyzed '+c.analyzed_m15+' · terminal max bars '+c.terminal_maxbars+' · H1 '+c.loaded_h1+' · H4 '+c.loaded_h4,entries);
      const d=report.recorded_deal_costs;
      if(d)add('p','Recorded charges across '+d.deals+' recent execution deals: commission '+num(d.commission)+' · fee '+num(d.fee)+' · swap '+num(d.swap)+' '+d.currency+'. '+d.scope,entries);
      add('p','Historical candle spreads are proxies, not executable quotes. Extra fee scenarios are assumptions, not the recorded account commission rate.',entries);
      renderEntryStudies(report.personal.entry_shadow,entries);
    }
    function renderRisk(studies,parent){
      if(!studies||studies.error){add('p',studies?.error||'Retrain to generate market-risk research.',parent);return;}
      add('p','Research only: equal initial price risk (1R), original or wider stop; actual-fill targets; same scheduled 12h windows. No-fill is zero per opportunity. Not live position sizing.',parent);
      for(const [fee,v] of Object.entries(studies)){
        const g=add('details','',parent);
        add('summary',fee+' bps additional round-trip · '+v.market,g);
        add('p','Selected by training and validation: '+(v.selected_policy||'None qualified')+' · cap '+v.profile.cap+'R · minimum '+v.profile.min_atr+' ATR',g);
        const f=v.forward;
        add('p','Frozen forward replay from '+new Date(f.from_utc*1000).toISOString()+' · '+f.candidate+' · '+f.specification,g);
        for(const [p,h] of Object.entries(f.results))add('p',p+' · '+h.trades+'/'+h.opportunities+' fills · '+num(h.net_r)+'R net · '+num(h.mean_per_opportunity)+'R/opportunity',g);
        const q=add('details','',g);
        add('summary','All historical policies and qualification reasons',q);
        for(const [p,r] of Object.entries(v.policies)){
          const h=r.holdout;
          add('p',p+' · '+h.trades+'/'+h.opportunities+' fills · '+num(h.net_r)+'R net · '+num(h.mean_per_opportunity)+'R/opportunity · '+num(h.max_drawdown_r)+'R drawdown',q);
          add('p','Train '+r.train.trades+' fills · lower '+num(r.training_lower_r)+'R · validation '+r.validation.trades+' fills / '+num(r.validation.mean_per_opportunity)+'R/opportunity · '+(r.reasons.join(' / ')||'qualified'),q);
        }
        const sessions=add('details','',g);
        add('summary','Historical results by fixed UTC session, setup and direction',sessions);
        for(const d of v.sessions||[])add('p',d.policy+' · '+d.setup+' · '+(d.direction>0?'long':'short')+' · '+d.session+' · '+d.trades+'/'+d.opportunities+' fills · '+num(d.net_r)+'R net',sessions);
        for(const [reason,n] of Object.entries(v.counts||{}))add('p',reason+': '+n,g);
      }
    }
    if(report.personal){
      const risk=topic(research,"Stop placement and exits",
        "Compare stop distances and exit rules for this market.");

      renderRisk(report.personal.risk_shadow,risk);
    }
    function renderLifecycle(studies,parent){
      if(!studies||studies.error){add('p',studies?.error||'Retrain to generate lifecycle research.',parent);return;}
      add('p','Research only. Earlier observed session closures shorten planned windows; unexpected gaps are censored. Stop/target first, early-exit signals act at next open. Four expanding chronological test blocks.',parent);
      for(const [fee,v] of Object.entries(studies)){
        const g=add('details','',parent);
        g.open=(v.market==='gold'&&fee==='5.0')||(v.market==='btc'&&fee==='10.0');
        add('summary',fee+' bps additional cost · '+v.market,g);
        const c=v.counts;
        add('p','Usable '+(c.usable||0)+' · shortened for inferred closures '+(c['session shortened']||0)+' · usable but not complete 12h '+(c['usable but not complete 12h']||0)+' · unexpected gaps '+(c['unanticipated gap; censored matched cohort']||0)+' · closure too close '+(c['predicted closure too close']||0),g);
        const format=h=>h.trades+'/'+h.opportunities+' fills · '+num(h.net_r)+'R net · '+num(h.mean_per_opportunity)+'R/opportunity · '+num(h.max_drawdown_r)+'R drawdown';
        add('p','Rolling regime-selected: '+format(v.adaptive),g);
        add('p','Baseline on selected regime opportunities: '+format(v.matched_baseline),g);
        for(const [p,h] of Object.entries(v.policies))add('p',p+' · '+format(h),g);
        const folds=add('details','',g);
        add('summary','Four chronological validation folds and selections',folds);
        for(const [i,f] of v.folds.entries())add('p','Fold '+(i+1)+' · '+format(f.adaptive)+' · '+(Object.entries(f.selected).map(([s,p])=>s+': '+p).join(' / ')||'No regime qualified'),folds);
        const regimes=add('details','',g);
        add('summary','Regime expectancy and lifecycle exit reasons',regimes);
        for(const [state,policies] of Object.entries(v.regimes))for(const [p,h] of Object.entries(policies))add('p',state+' · '+p+' · '+format(h),regimes);
        for(const [p,reasons] of Object.entries(v.exit_reasons))add('p',p+': '+Object.entries(reasons).map(([r,n])=>r+' '+n).join(' / '),regimes);
        add('p',v.notes,g);
      }
    }
    if(report.prospective){
      const p=report.prospective;
      const obs=topic(tracking,"Signals observed in real time",
        "Follow paper setups from detection to outcome and check for missed quotes or candles.");

      if(p.error)add('p','Observation error: '+p.error,obs);
      else if(!p.version)add('p','Waiting for first local observation summary.',obs);
      else{
        const c=p.counts||{},q=p.qualification||{},s=p.spreads||{},e=p.execution||{};
        add('p','Observed '+p.observed_candles+' fresh M15 candles · '+(c.open||0)+' open paper setups · '+(c.resolved||0)+' resolved · '+(c.rejected||0)+' no fills · '+(c.censored||0)+' censored',obs);
        add('p','Raw '+(q['raw directional']||0)+' · H1/H4 aligned '+(q['H1/H4 aligned']||0)+' · historical forecast qualified '+(q['historical forecast qualified']||0)+' · cost/risk filtered '+(q['cost and risk filtered quote entries']||0),obs);
        add('p','Live spread last 7 days: '+s.samples+' sampled minutes · median '+num(s.median_bps)+' bps · P90 '+num(s.p90_bps)+' bps',obs);
        add('p','Recorded new broker entry fills '+e.fills+' · median adverse requested-versus-filled difference '+num(e.median_adverse_bps)+' bps',obs);
        for(const [k,v] of Object.entries(p.paper||{}))add('p',k+' · '+v.resolved+' resolved · '+num(v.mean_r)+'R mean · '+v.wins+' positive',obs);
        const v=p.validation;
        if(v){
          const panel=add('details','',obs);
          panel.open=true;
          add('summary','Prospective validation scorecard · fixed protocol',panel);
          const m=v.milestones,o=v.outcomes;
          add('p','Evidence review: '+(v.review_ready?'Minimum evidence milestones met; manual review only':'Collecting evidence')+' · '+num(m.days)+' / '+m.min_days+' elapsed days since first observation · '+m.filtered_resolved+'/'+m.min_filtered_resolved+' resolved filtered entries',panel);
          add('p','Protocol registered '+stamp(v.started)+' · '+(v.states.scheduled||0)+' scheduled aligned opportunities · '+v.known_pairs+' known pairs · '+(o.open||0)+' open · '+(o.censored||0)+' censored · '+(o.rejected||0)+' no-fill',panel);
          add('p','No aligned setup '+(v.states['no aligned setup']||0)+' · overlap skipped '+(v.states['overlap skipped']||0)+' · incomplete setup list '+(v.states['incomplete setup list']||0)+' · unknown fraction '+(m.censored_fraction==null?'—':num(m.censored_fraction*100)+'%'),panel);
          for(const [fee,r] of Object.entries(v.scenarios)){
            const a=r.baseline,b=r.filtered;
            add('p','+'+fee+' bps · baseline '+num(a.known_opportunities?a.net_r:null)+'R · filtered '+num(b.known_opportunities?b.net_r:null)+'R · paired difference '+num(a.known_opportunities?r.paired_difference.net_r:null)+'R · filtered mean per resolved entry '+num(r.filtered_resolved_mean)+'R',panel);
          }
          const weekly=add('details','',panel);
          add('summary','Chronological weekly evidence (observed spread only)',weekly);
          for(const w of v.weekly)add('p',w.week+' · '+w.known+'/'+w.scheduled+' known · '+w.filtered_resolved+' filtered resolved · baseline '+num(w.baseline_net)+'R · filtered '+num(w.filtered_net)+'R',weekly);
          add('p',v.notes,panel);
        }
        const h=p.coverage;
        if(h){
          add('p','Observation health (new diagnostics): '+(h.minutes.fresh||0)+'/'+h.monitored_minutes+' monitored minutes with a fresh quote · '+(h.unmonitored_minutes??'—')+' unmonitored minutes between records',obs);
          add('p','Median fresh decision delay '+num(h.median_decision_delay_seconds)+' seconds after candle close',obs);
          const health=add('details','',obs);
          add('summary','Observer coverage and missed-candle diagnostics',health);
          for(const [reason,n] of Object.entries(h.minutes||{}))add('p',reason+': '+n+' minutes',health);
          for(const [reason,n] of Object.entries(h.decisions||{}))add('p',reason+': '+n+' candle handoffs',health);
          add('p','Fresh minutes have at least one fresh sample, not continuous tick coverage. Diagnostics begin after this update; unsent candles are not counted as observed.',health);
        }
        const details=add('details','',obs);
        add('summary','Spread by UTC session and rejection details',details);
        for(const v of s.sessions||[])add('p',v.session+' · '+v.samples+' samples · '+num(v.median_bps)+' bps median',details);
        for(const [reason,n] of Object.entries(p.blocked_reasons||{}))add('p',reason+': '+n,details);
        for(const [reason,n] of Object.entries(p.reasons||{}))add('p',reason+': '+n,details);
        add('p',p.note,obs);
        add('p','Observer updated '+stamp(p.updated_at)+' · no historical backfill or live order authority.',obs);
      }
      add('p','Observer-wide queue drops '+(p.dropped_messages||0)+' · fresh-decision handoffs missed '+(p.missed_decisions||0),obs);
    }
    if(report.personal){
      const life=topic(research,"From entry to exit",
        "See which market conditions helped and why trades closed.");

      renderLifecycle(report.personal.lifecycle_shadow,life);
    }
    if(report.external_btc_research){
      const archive=topic(research,"Bitcoin history from Binance",
        "Compare results on an independent spot market with different prices and fees.");

      const v=report.external_btc_research;
      if(v.error)add('p',v.error,archive);
      else{
        add('p',v.candles+' M15 candles · '+v.loaded_months.length+' months · '+v.missing_intervals+' missing intervals · '+v.raw_decisions+' raw / '+v.aligned_decisions+' H1/H4 aligned decision candles',archive);
        add('p','Coverage: '+new Date(v.first*1000).toISOString()+' to '+new Date(v.last*1000).toISOString(),archive);
        for(const m of v.missing_months||[])add('p','Unavailable month '+m.month+': '+m.error,archive);
        const entry=add('details','',archive);
        entry.open=true;
        add('summary','Cost-aware entry research · five-year archive',entry);
        add('p','BTCUSDT spot price proxy; short simulations are hypothetical, not spot short-sale executions.',entry);
        renderEntryStudies(v.entry_research,entry);
        const risk=add('details','',archive);
        add('summary','Market-specific BTC stop and exit research · archive',risk);
        renderRisk(v.risk_research,risk);
        const life=add('details','',archive);
        add('summary','Lifecycle research summary · BTC archive',life);
        renderLifecycle(v.lifecycle_research,life);
        for(const [name,costs] of Object.entries(v.studies||{})){
          for(const [fee,study] of Object.entries(costs)){
            const group=add('details','',archive);
            add('summary',name+' · '+fee+' bps cost scenario',group);
            renderMovement(study,group);
          }
        }
      }
    }
    const bias = value => ({1:'Bullish', '-1':'Bearish', 0:'Neutral'})[value] || 'Unavailable';
    if(report.swing_structure){
      const details=topic(tracking,"Recent highs and lows",
        "Higher highs and lows suggest an uptrend. Lower highs and lows suggest a downtrend.");

      for(const [frame,reading] of Object.entries(report.swing_structure)){
        const high=reading.high,low=reading.low;
        add('p',frame+' · '+(reading.direction===1?'Bullish HH + HL':reading.direction===-1?'Bearish LH + LL':'Neutral / unconfirmed'),details);
        for(const swing of [high,low].filter(Boolean)){
          add('p',(swing.label||'Initial '+swing.kind)+' · '+swing.price+
            ' · pivot '+stamp(swing.time)+' · confirmed '+stamp(swing.confirmed_at),details);
        }
        if(reading.invalidation)add('p',reading.invalidation,details);
      }
      add('p','Five-candle pivots confirm after two later candles close. Equal or conflicting swings are neutral. H1 and H4 must agree with an entry.',details);
    }
    const decision=add('div','');
    decision.className='market-decision';
    const context=add('div','',decision);
    context.className='market-context';
    const reaction=report.reaction;
    if(reaction){
      add('h4','Latest completed 15-minute candle');
      add('p',reaction.action+' · candle closed '+stamp(report.last+900));
      const multiple=value=>Number.isFinite(value)?value.toFixed(2)+'×':'unavailable';
      add('small','Compared with the previous 20 candles · Price range '+multiple(reaction.range_ratio)+' the median · Bid–ask spread '+multiple(reaction.spread_ratio)+' the median');
    }
    let entryTile;

    for (const [frame, value] of [
      ['4-hour trend', bias(report.context.H4)], ['1-hour direction', bias(report.context.H1)],
      ['15-minute signal', 'WAIT'],

    ]) {
      const tile = add('div', '', context);

      add('small', frame, tile);
      const reading=add('div', value, tile);
      reading.dataset.side=value;
      if(frame==='15-minute signal')entryTile=reading;
    }
    const entryReason=add('p',report.selection?.reason||'Waiting for the active strategy decision.',decision);
    entryReason.className='market-reason';
    const executionLine=add('p',report.main_execution?'Main execution · '+report.main_execution.mode+' · '+report.main_execution.reason:'Main execution · Waiting for worker status.',decision);
    executionLine.className='market-reason';
    const directionGuide=add('details','',decision);
    add('summary','How to read this signal',directionGuide);
    add('p','Bullish means rising highs and lows. Bearish means falling highs and lows. Neutral means the direction is unclear. Aurum checks whether the 4-hour and 1-hour readings agree before looking for a 15-minute entry.',directionGuide);
    add('p','WAIT means an entry check is still pending. BUY or SELL means the selected setup has reached its entry zone. Check Trades to see whether a broker order was filled.',directionGuide);
    add('p',report.candles.toLocaleString()+' completed 15-minute candles · '+stamp(report.first)+' to '+stamp(report.last)+' · recent test starts '+stamp(report.split),tracking);
    const setupGuide={
      'Range breakout':'Price closes beyond a recent high or low.',
      'Liquidity sweep':'Price crosses a recent high or low, then closes back inside the range.',
      'Breakout retest':'Price returns to a broken level and holds it.'
    };
    add('h3','Setups being checked');
    const coverage=report.broker_history_coverage;
    if(coverage){
      add('p',`Broker history · ${Number(coverage.loaded_m15).toLocaleString()} M15 loaded · ${Number(coverage.analyzed_m15).toLocaleString()} analyzed · ${Number(coverage.loaded_h1).toLocaleString()} H1 · ${Number(coverage.loaded_h4).toLocaleString()} H4`);
      const historyStatus=mainHistoryText(coverage);
      if(historyStatus){const d=add('details','');add('summary','Broker history coverage',d);for(const line of historyStatus.split('\n'))add('p',line,d);}
    }
    for (const strategy of report.strategies) {

      const signal = strategy.signal;
      const setup=add('section','',signalPage);
      setup.className='setup-row';
      setup.dataset.setup=strategy.name;
      const label=add('div','',setup);
      label.className='setup-label';
      add('strong',strategy.name,label);
      const heading=add('span','WAIT',label);
      if(setupGuide[strategy.name])add('small',setupGuide[strategy.name],setup);
      const reason=add('p',signal.why,setup);
      destination=setup;

      const retestMode=strategy.name==='Breakout retest'?add('small',''):null;
      signalNodes.push({symbol,strategy,report,heading,reason,quoteLine,retestMode,entryTile,entryReason,executionLine});
      if(signal.zone)add('p',signal.side+' setup · Entry '+signal.zone.map(value=>priceText(symbol,value)).join(' – ')+
        ' · Stop '+priceText(symbol,signal.stop)+' · Target '+priceText(symbol,signal.target),setup);
      const readiness=strategy.readiness;
      if(readiness){
        const checks=readiness.checks||{};
        const evidence=add('div','',setup);
        add('small',mainReadinessText(readiness),evidence);
        if(!checks.history&&readiness.required_resolved>0&&readiness.required_scored>0){
          const progress=add('progress','',evidence);
          progress.max=100;
          progress.value=Math.floor(100*Math.max(0,Math.min(1,readiness.resolved/readiness.required_resolved,readiness.scored/readiness.required_scored)));
          progress.setAttribute('aria-label','Minimum training evidence completion');
        }
        if(Number.isFinite(readiness.raw_trades)&&Number.isFinite(readiness.selected_trades)){
          const text=readiness.raw_trades+' structure-confirmed / '+readiness.selected_trades+' model-selected trades in the recent replay';
          add('p',text,evidence);
        }
        const rejected=readiness.rejected||{};
        const factors={history:'Training',model_quality:'Model quality',costs:'Costs',probability:'Probability',patterns:'Pattern match'};
        const blockers=Object.entries(rejected).filter(([key,n])=>factors[key]&&n>0).map(([key,n])=>factors[key]+' '+n);
        if(blockers.length)add('small','Recent independent rejections: '+blockers.join(' · '),evidence);
      }
      destination=add('details','',setup);
      add('summary','Evidence and past results',destination);
      add('p','The model estimates whether price hits the target before the stop within six hours. Timeouts count as missed targets.');
      if(signal.retest){
        add('p',retestDescription(symbol,signal.retest));
        const factors=(signal.assessment?.factors||[]).filter(([name,value])=>name!=='Intercept' && value!==0)
          .sort((a,b)=>Math.abs(b[1])-Math.abs(a[1])).slice(0,2);
        if(factors.length)add('small','Largest model contributions to target log-odds · '+
          factors.map(([name,value])=>name+' '+(value>0?'+':'')+value.toFixed(3)).join(' · '));
      }
      if (Number.isFinite(signal.assessment?.probability)){
        const checks=signal.assessment.checks;
        const label=checks && (!checks.history||!checks.model_quality)?'Provisional estimate':'Estimated chance';
        add('p',`${label} of hitting take-profit first · ${pct(signal.assessment.probability)}`);
      }
      const pattern=signal.assessment?.pattern;
      if(pattern){
        add('p',`Similar candle patterns · ${pattern.matches} independent matches · ${pct(pattern.target_rate)} reached target first · filter requires ${threshold}.`);
        if(pattern.interval)add('small',`Historical match rate interval · ${pattern.interval.map(pct).join('–')} (approximate 95%)`);
        const examples=add('details','');
        add('summary','Compare candle patterns',examples);
        add('p','Current eight-candle shape, oriented toward the setup direction',examples);
        drawCandlePattern(pattern.shape,examples);
        for(const example of pattern.examples||[]){
          add('p',`${stamp(example.time)} · ${example.outcome} · ${num(example.net_r)} R · shape distance ${example.distance.toFixed(3)}`,examples);
          drawCandlePattern(example.shape,examples);
        }
        add('p',pattern.reason,examples);
      }
      const model=strategy.outcome_model;
      if(model?.recent){
        const {scored,brier,baseline_brier:baseline}=model.recent;
        add('small',Number.isFinite(brier)&&Number.isFinite(baseline)?
          `${scored} scored forecasts · Brier ${brier.toFixed(4)} vs baseline ${baseline.toFixed(4)} · lower is better`:
          `${model.resolved} resolved setups · waiting for scored forecast history`);
        const band=model.forecast_evidence;
        if(band){
          const range=`${Math.round(band.lower*100)}–${Math.round(band.upper*100)}%`;
          add('p',band.count?
            `Earlier forecasts in the ${range} band averaged ${pct(band.mean_probability)}. Take-profit was reached first in ${band.hits} of ${band.count} (${pct(band.hits/band.count)}).`:
            `No previously scored forecasts in the ${range} band in the recent sample.`);
        }
      }

      const details = add('details', '');
      add('summary', `Recent test · ${pct(strategy.holdout.win_rate)} wins · ${strategy.holdout.trades} trades`, details);
      const h=strategy.holdout;
      add('p',`Selected-trade target evaluation · ${h.target_hits??0} targets / ${h.trades} selected trades · ${pct(h.target_rate)} observed target-hit rate. ${h.trades<100?'Fewer than 100 selected trades.':h.target_rate>=.7?'Observed rate meets 70% in this test.':'Observed rate is below 70%.'}`,details);
      if(h.target_interval)add('p',`Approximate 95% interval · ${h.target_interval.map(pct).join('–')}. Actual future performance can differ.`,details);
      for (const [label, result] of [['Earlier history',strategy.history], ['Recent test',strategy.holdout]]) {
        add('strong', label, details);
        add('p', `${result.trades} trades · ${result.wins} wins · ${result.losses} losses · ${result.flat} flat · ${pct(result.win_rate)} win rate · net ${num(result.net_r)} R · average ${num(result.expectancy_r)} R · max drawdown ${num(result.max_drawdown_r)} R · profit factor ${num(result.profit_factor)}`, details);
      }
      if(strategy.raw_holdout)add('p', `Recent setups before model selection · ${strategy.raw_holdout.trades} trades · ${num(strategy.raw_holdout.net_r)} R`, details);
      if(strategy.raw_holdout?.sessions){
        const sessions=add('details','',details);
        add('summary','Session performance and setup frequency',sessions);
        add('p',sessionHours,sessions);
        sessionTable(sessions,'Structure-confirmed replay before model filters',strategy.raw_holdout.sessions);
        if(strategy.holdout?.sessions)sessionTable(sessions,'Trades passing the full model',strategy.holdout.sessions);
      }
      if(strategy.raw_holdout?.regimes){
        for(const [key,group] of Object.entries(strategy.raw_holdout.regimes)){
          const label=key==='choppy'?'Choppy':'Directional';
          add('p',`${label} range before breakout · ${group.target_hits} targets / ${group.trades} replay entries · ${num(group.net_r)} R`,details);
        }
      }
      for(const period of strategy.periods||[]){
        add('p', `${stamp(period.first)}–${stamp(period.last)} · ${period.trades} trades · ${pct(period.win_rate)} wins · ${num(period.net_r)} R · drawdown ${num(period.max_drawdown_r)} R`, details);
      }
      for(const scenario of strategy.cost_sensitivity||[]){
        add('p', `Recent test with ${scenario.extra_cost_r.toFixed(2)} R extra costs per trade · ${num(scenario.net_r)} R · average ${num(scenario.expectancy_r)} R`, details);
      }
      if(strategy.diagnostics){
        const diagnosis=add('details','');
        add('summary','Why setups were rejected',diagnosis);
        add('p','Latest quarter. Each candidate is counted at its first blocking check. A candidate may fail several independent checks.',diagnosis);
        const names={entry_filter:'Entry candle filter',context:'H1 / H4 alignment',history:'Insufficient training',
          model_quality:'Model below baseline',costs:'Non-positive return after costs',
          probability:'Probability below baseline',patterns:`Pattern matching / baseline filter`,qualified:'Qualified'};
        for(const [key,group] of Object.entries(strategy.diagnostics.groups)){
          add('strong',`${names[key]||key} · ${group.setups} setups`,diagnosis);
          add('p',group.resolved?`Hypothetical outcomes · ${group.resolved} resolved · ${pct(group.target_rate)} targets · average ${num(group.average_r)} R`:'No resolved replay outcomes available for this group.',diagnosis);
        }
        add('p','Hypothetical outcomes can overlap. These group averages are diagnostics, not a portfolio return. Unfilled entries and unresolved exits have no recorded outcome.',diagnosis);
        for(const [key,count] of Object.entries(strategy.diagnostics.independent_failures)){
          add('p',`${names[key]||key} · ${count} failures independently`,diagnosis);
        }
      }
    }
    return card;
  });
  const host = $('marketReports');
  // Keep open panels tied to their market and setup when optional reports appear or disappear.
  function indexPanels(root){
    const panels=new Map();
    for(const item of root.querySelectorAll('details')){
      const summary=item.querySelector(':scope > summary');
      const parent=item.parentElement.closest('details');
      const label=summary?.querySelector('strong')?.textContent||summary?.textContent||'';
      const key=[item.closest('[data-report]').dataset.report,item.closest('[data-area]')?.dataset.area,
        item.closest('[data-setup]')?.dataset.setup,parent?.dataset.panelKey,
        label.startsWith('Recent test ·')?'Recent test':label].join('/');
      item.dataset.panelKey=key;
      panels.set(key,item);
    }
    return panels;
  }
  const previous=indexPanels(host);
  const focused=document.activeElement?.closest('summary')?.parentElement?.dataset.panelKey;
  host.replaceChildren(...markets);
  showAnalysis();
  const panels=indexPanels(host);
  for(const [key,panel] of panels)panel.open=previous.get(key)?.open??false;
  if(focused)panels.get(focused)?.querySelector('summary')?.focus({preventScroll:true});

  updateLiveViews();
  marketReportSignature=signature;
}
function retestDescription(symbol,r){
  return `Broken level ${priceText(symbol,r.level)} · breakout ${stamp(r.breakout_time)} · first retest ${r.age} M15 candle(s) later · reclaimed ${r.reclaim_atr.toFixed(2)} ATR`;
}
function drawCandlePattern(shape,parent){
  if(!shape?.length)return;
  const canvas=document.createElement('canvas');
  canvas.width=360;canvas.height=140;
  canvas.style.cssText='width:100%;max-width:360px;height:auto;border-radius:6px;background:#f4f5ef';
  canvas.setAttribute('role','img');
  canvas.setAttribute('aria-label','Eight normalized candles showing bodies and wicks');
  const ctx=canvas.getContext('2d');
  if(!ctx)return;
  const low=Math.min(...shape), high=Math.max(...shape);
  const y=value=>125-(value-low)/Math.max(high-low,.001)*110;
  for(let i=0;i<shape.length/4;i++){
    const [open,top,bottom,close]=shape.slice(i*4,i*4+4);
    const x=25+i*44;
    ctx.strokeStyle=ctx.fillStyle=close>=open?'#235b46':'#974d3b';
    ctx.beginPath();ctx.moveTo(x,y(top));ctx.lineTo(x,y(bottom));ctx.stroke();
    ctx.fillRect(x-9,Math.min(y(open),y(close)),18,Math.max(2,Math.abs(y(open)-y(close))));
  }
  parent.append(canvas);
}
let renderedStrategy = '';
let strategyBusy = false;
function renderStrategies(data) {
  const signature = JSON.stringify(data);
  if (signature === renderedStrategy) return;
  renderedStrategy = signature;
  const active = data.revisions.find(version => version.id === data.active_id);
  activeRules=active.rules;
  const describe = version => {
    const r = version.rules;
    if(r.engine==='patterns'){
      const enabled=r.enabled_setups||{XAUUSDm:['Range breakout'],BTCUSDm:[]};
      const labels=[['XAUUSDm','gold'],['BTCUSDm','BTC']].flatMap(([symbol,tag])=>(enabled[symbol]||[]).map(name=>tag+' '+name.toLowerCase()));
      return `${version.name} · v${version.id} · ${(r.symbols||['XAUUSDm']).join(' + ')} · ${labels.join(', ')||'no setups enabled'} · M15 patterns / H1 & H4 · retest entries ${r.include_retests?'on':'off'} · max spread ${(r.max_spread_atr*100).toFixed(2)}% ATR`;
    }
    return `${version.name} · v${version.id} · ${r.event_mode} · ${(r.min_confidence*100).toFixed(2)}% confidence · stop ${r.stop_atr}× ATR · target ${r.target_r}× risk · max spread ${(r.max_spread_atr*100).toFixed(2)}% ATR`;
  };
  setText('activeStrategy', 'Active: ' + describe(active));
  $('rollbackStrategy').disabled = !data.can_rollback;
  const form = $('strategyForm').elements;
  form.namedItem('name').value = active.name;
  form.namedItem('event_mode').value = active.rules.event_mode;
  form.namedItem('engine').value=active.rules.engine||'h1';
  form.namedItem('include_retests').checked=active.rules.include_retests===true;
  form.namedItem('markets').value=['XAUUSDm','BTCUSDm'].filter(symbol=>(active.rules.symbols||['XAUUSDm']).includes(symbol)).join(',')||'XAUUSDm';
  const enabled=active.rules.enabled_setups||{XAUUSDm:['Range breakout'],BTCUSDm:[]};
  const setupBoxes={setup_gold_breakout:['XAUUSDm','Range breakout'],setup_gold_sweep:['XAUUSDm','Liquidity sweep'],setup_gold_retest:['XAUUSDm','Breakout retest'],setup_btc_breakout:['BTCUSDm','Range breakout'],setup_btc_sweep:['BTCUSDm','Liquidity sweep'],setup_btc_retest:['BTCUSDm','Breakout retest']};
  for(const [name,[symbol,setup]] of Object.entries(setupBoxes)) form.namedItem(name).checked=(enabled[symbol]||[]).includes(setup);
  showEngineFields();
  for (const [key,,, ,scale] of strategyFields)
    form.namedItem(key).value = Number((active.rules[key]*scale).toFixed(10));
  $('strategyHistory').replaceChildren(...data.revisions.slice().reverse().map(version => {
    const row = document.createElement('div');
    row.className = 'event';
    const description = document.createElement('p');
    description.textContent = describe(version) + ' · ' + stamp(version.created_at);
    const button = document.createElement('button');
    button.textContent = version.id === data.active_id ? 'Active' : 'Restore v' + version.id;
    button.disabled = version.id === data.active_id;
    button.onclick = () => changeStrategy('strategies/activate', {id: version.id});
    row.append(description, button);
    return row;
  }));
}
function showEngineFields(){
  const patterns=$('strategyForm').elements.namedItem('engine').value==='patterns';
  $('legacyRuleFields').hidden=patterns;
  $('patternMarketField').hidden=!patterns;
  $('retestField').hidden=!patterns;
  $('setupField').hidden=!patterns;
  $('patternRuleSummary').hidden=!patterns;
}
$('strategyForm').elements.namedItem('engine').onchange=showEngineFields;
async function changeStrategy(path, body) {
  if (strategyBusy) return;
  strategyBusy = true;
  try {
    renderStrategies(await api(path, body));
    setText('strategyNotice', 'Strategy selected. Bot disarmed.');
    await refresh();
  } catch (err) {
    setText('strategyNotice', err.message);
  } finally {
    strategyBusy = false;
  }
}
$('rollbackStrategy').onclick = () => changeStrategy('strategies/rollback', {});
$('strategyForm').onsubmit = event => {
  event.preventDefault();
  const fields = new FormData(event.currentTarget);
  const rules = {event_mode: fields.get('event_mode'),engine:fields.get('engine'),symbols:fields.get('markets').split(',')};
  if(rules.engine==='patterns' && activeRules?.motif_guards)rules.motif_guards=activeRules.motif_guards;
  if(rules.engine==='patterns')rules.include_retests=fields.has('include_retests');
  if(rules.engine==='patterns'){
    const enabled={XAUUSDm:[],BTCUSDm:[]};
    if(fields.has('setup_gold_breakout'))enabled.XAUUSDm.push('Range breakout');
    if(fields.has('setup_gold_sweep'))enabled.XAUUSDm.push('Liquidity sweep');
    if(fields.has('setup_gold_retest'))enabled.XAUUSDm.push('Breakout retest');
    if(fields.has('setup_btc_breakout'))enabled.BTCUSDm.push('Range breakout');
    if(fields.has('setup_btc_sweep'))enabled.BTCUSDm.push('Liquidity sweep');
    if(fields.has('setup_btc_retest'))enabled.BTCUSDm.push('Breakout retest');
    rules.enabled_setups=enabled;
    if(!rules.symbols.length)rules.symbols=['XAUUSDm'];
  }
  for (const [key,,,,scale] of strategyFields) rules[key] = Number(fields.get(key))/scale;
  changeStrategy('strategies', {name: fields.get('name'), rules});
};
let statusRefreshGeneration=0,statusRefreshBusy=false,riskDraftRevision=0,riskDraftDirty=false,riskSavePending=false,liveControlBusy=false,entryScoresLoaded=false;
function trainingBlocksEntries(training){
  const status=training?.status,message=training?.message||'';
  if(status==='running')return true;
  return status==='queued'&&message&&!/when MT5 connects/i.test(message);
}
function waitReason(r){
  return r.decision?.reason||(r.connection==='connected'?'Waiting for a confirmed structure event':(r.last_error||'Waiting for the trading host'));
}
function renderBrainStatus(r){
  const brain=r.brain||{};
  const news=brain.news||{};
  const regime=brain.regime||{};
  const model=brain.model||{};
  const prediction=Number.isFinite(model.prediction_net_r)?model.prediction_net_r.toFixed(3)+' R':'not trained';
  setText('brainStatus',[
    news.message||'News calendar waiting.',
    news.enabled?(news.active?'Blackout is blocking new gold entries.':'News blackout is armed.'):'News blackout is off.',
    'Regime '+(regime.label||'unknown')+(regime.session?' · '+regime.session:''),
    'Model '+(model.mode||'shadow')+' · predicted net '+prediction+(model.shadow?' · shadow only':'')
  ].join(' · '));
}
function renderOverviewRisk(r){
  const risk=r.overview_risk;
  if(!risk){setText('overviewRisk','Waiting for remaining daily risk.');return;}
  if(risk.error||!Number.isFinite(risk.remaining)){
    setText('overviewRisk',(risk.delayed?'Delayed · ':'')+(risk.error||'Remaining daily risk is unavailable.'));
    return;
  }
  const currency=risk.currency||r.account?.currency||'';
  const cash=v=>v.toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2})+(currency?' '+currency:'');
  const reserved=Number.isFinite(risk.reserved)?cash(risk.reserved):'unavailable';
  setText('overviewRisk',(risk.delayed?'Delayed · ':'')+'Remaining daily risk '+cash(risk.remaining)+' · reserved stop risk '+reserved);
}
function mt5Label(type){
  return type==='real'?'MT5 Live · real money':type==='demo'?'MT5 Demo':
    type==='contest'?'MT5 Contest':'MT5 type unverified';
}
function connectedType(r){
  return r?.connection==='connected'&&r.account?.connected?r.account.account_type:'unknown';
}
function stopAdjustmentText(change){
  return 'Adaptive SL '+change.original+' → '+change.adjusted+' · '+change.minutes+'m swing '+change.pivot+
    ' · estimated batch risk $'+change.initial_loss.toFixed(2)+' → $'+change.loss.toFixed(2);
}
function usdSummary(p){
  return 'Fixed '+p.lots+' lots per position · $'+p.batch+' per batch · $'+p.daily+' shared daily loss limit including floating losses. Adaptive SL '+(p.adaptive_sl?'on':'off')+'. Actual losses can exceed estimates.';
}
function reviewRealScalper(engine,account,manage=false){
  const a=botRuntime?.account,s=botSettings;
  if(connectedType(botRuntime)!=='real'||!a.trade_allowed||!botRuntime.main_fresh||
     account!==a.server+':'+a.account||!s||riskDraftDirty||riskSavePending){
    notice('Verify the current real account and save risk settings first.');
    return null;
  }
  const phrase='REAL '+engine;
  const details=manage?'Manage existing '+engine+' positions only. No new entries.':
    'Automatic Gold and Bitcoin orders can lose real money. '+(engine==='Scalp'?'Strategy '+scalpVariant.value+'. ':'')+
    (s.fixed_usd?usdSummary(s.fixed_usd):'Risk ceiling '+s.risk_percent+'% per entry or group. Daily limit '+s.daily_limit+'%. Maximum '+s.max_lots+' lots per position. Drawdown limit '+s.equity_drawdown_limit+'%.');
  if(prompt('MT5 REAL MONEY · '+account+' · '+a.currency+'\n'+details+
    '\nIncludes automatic exits on matching positions, even after stopping entries. Approval ends on restart, disconnect or account change.\nType '+phrase+' to confirm.')!==phrase)return null;
  return {confirm:phrase,real_review:[a.currency,s.risk_percent,s.daily_limit,s.max_lots,s.equity_drawdown_limit,s.equity_drawdown_disarm,...(s.fixed_usd?[s.fixed_usd]:[])]};
}
function renderMainControls(r,s){
  const type=connectedType(r),label=mt5Label(type);
  const ready=r.connection==='connected' && r.account?.connected && r.bars>0;
  const real=type==='real',a=r.account;
  const brokerReady=ready && a.trade_allowed && ['real','demo','contest'].includes(type) && (!real||r.main_fresh);
  $('realChecks').hidden=$('realExits').hidden=!real;
  if(real){
    const checks=[['Account',r.main_fresh],['History',r.bars>0],['Algo Trading',a.terminal_trade_allowed],
      ['Broker orders',a.account_trade_allowed],['Expert trading',a.expert_allowed],['Python API',a.api_disabled===false]];
    setText('realChecks',checks.map(([name,ok])=>name+(ok?' ✓':' · check')).join('   |   '));
    setText('realExits',r.real_exits?'Main can manage matching pattern positions even after entries stop. Restart, disconnect or lost permissions end this approval.':
      'Automatic Main exits are inactive. Check any open positions in MT5.');
  }
  setText('account',r.account?.connected&&r.connection==='connected'?
    label+' · '+r.account.server+' · '+r.account.account:r.last_error||'Waiting for terminal');
  setText('mode',!s.armed?(r.member_paper_main?'Member paper':'Disarmed'):s.live?label:'Paper');
  $('mode').dataset.mode=!s.armed?'Disarmed':s.live&&type==='real'?'Live':s.live?'Broker':'Paper';
  $('live').checked=s.live;
  $('arm').disabled=!ready || (s.live && !brokerReady) || s.armed;
  $('arm').textContent=s.armed?'Main armed':s.live?'Start Main · '+label:'Start paper mode';
  $('live').disabled=s.live?Boolean(s.hub_demo):!brokerReady||s.armed;
  setText('tradeStatus',!ready?'Waiting for MT5 and symbol history.':
    s.live?label+' · '+(s.armed?'Main is armed.':'Main is disarmed.')+
      (type==='real'?' Orders use real funds.':''):
    s.armed?'Paper mode simulates orders locally. Disarm Main to change modes.':
    !brokerReady?'Paper mode available. Check account type and MT5 trading permissions.':
    'Paper mode simulates orders locally.');
}
async function pollLiveControls(){
  if(!token||document.hidden||$('workspace')?.hidden||statusRefreshBusy||liveControlBusy)return;
  liveControlBusy=true;
  try{
    const data=await refreshRead('status?view=dashboard');
    if(!token||$('workspace')?.hidden)return;
    const r=data.runtime,s=data.settings;
    botRuntime=r;botSettings=s;botStatusError='';
    if(r.training)botTraining=r.training;
    setText('connection',r.connection);
    $('connection').dataset.connected=String(r.connection==='connected');
    renderMainControls(r,s);
    setText('lastDecision',waitReason(r));
    renderOverviewRisk(r);
    renderBrainStatus(r);
    setText('demoSummary',r.demo_variant?mt5Label(connectedType(r))+' armed · '+(scalpNames[r.demo_variant]||'Daily review'):['real','demo'].includes(connectedType(r))?'Entries off':'Scalp · analysis only');
    if(trainingBlocksEntries(r.training))setText('demoSummary',(r.demo_variant?'Scalp stays armed for open positions. ':'')+'New entries wait until training finishes.');
    if($('demoState'))$('demoState').textContent=!r.demo_variant&&!['demo','real'].includes(connectedType(r))?'Scalp orders are unavailable on this account.':(r.demo_variant?'Entries on. ':'Entries off. ')+(r.demo_status||'Uses the selected strategy and existing risk limits.');
    if(typeof syncAurumBot==='function')syncAurumBot();
  }catch{}
  finally{liveControlBusy=false;}
}
async function renderEntryScores(){
  const host=$('entryScores');
  if(!host)return;
  try{
    const data=await api('learning-scores');
    host.replaceChildren();
    const add=(tag,text)=>{const node=document.createElement(tag);node.textContent=text;host.append(node);};
    add('h3','Shipped entry scores');
    const walk=data.walk_forward,main=data.main,scalp=data.scalp;
    if(walk?.summary){
      add('p',`Walk-forward ${walk.built_at||''} · live combined book ${walk.summary.trades} trades · ${Number(walk.summary.net_r).toFixed(2)} R · ${Number(walk.summary.net_cash).toFixed(2)} USD · verdict ${walk.verdict||'—'}. Same costs and risk limits.`);
    }else add('p','Walk-forward report is not available yet.');
    if(main){
      for(const [key,label] of [['thin','Thin-sample Main'],['complete','Complete-pattern Main']]){
        const row=main[key]||{};
        add('p',`${label} · ${row.trades||0} trades · ${Number(row.net_r||0).toFixed(2)} R · costs ${Number(row.costs||0).toFixed(2)} USD`);
      }
    }else add('p','Main thin-sample and complete-pattern scores are waiting for the refreshed walk-forward report.');
    if(scalp){
      const fib=scalp.fibonacci||{},comp=scalp.compression||{},variants=scalp.variants||{};
      add('p',`Fibonacci Scalp replay · ${fib.trades||0} trades · ${Number(fib.net_r||0).toFixed(2)} R`);
      for(const key of ['fib-balanced','fib-deep']){
        const row=variants[key]||fib.variants?.[key];
        if(row)add('p',`${key==='fib-balanced'?'Balanced Fib':'Deep Fib'} · ${row.trades||0} trades · ${Number(row.net_r||0).toFixed(2)} R`);
      }
      add('p',`Compression-retest Scalp · ${comp.trades||0} trades · ${Number(comp.net_r||0).toFixed(2)} R`);
      if(scalp.daily_selector)add('p',`Shipped daily selector after warm-up · ${scalp.daily_selector.trades||0} trades · ${Number(scalp.daily_selector.net_r||0).toFixed(2)} R. Fibonacci still needs 12 trades, 57% wins and positive net R. Compression-retest can overlay at 4 trades and positive net R. Daily signal cap stays 5.`);
    }else add('p','Scalp Fibonacci and compression-retest scores are not available yet.');
    entryScoresLoaded=true;
  }catch(error){
    host.replaceChildren();
    const p=document.createElement('p');
    p.textContent='Entry scores delayed. '+error.message;
    host.append(p);
  }
}
function refreshNotice(message){
  const el=$('refreshStatus');if(!el)return;
  if(el.textContent!==message)el.textContent=message;
  el.hidden=!message;
}
function panelNeeded(name,page){
  const pages={strategies:['settings','analyzer','trading'],analyzer:['analyzer','sandbox'],
    events:['trading'],training:['learning'],trades:['accountTrades','trading'],comparison:['learning']};
  return pages[name]?.includes(page)??true;
}
async function refreshRead(path){
  const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),10000);
  try{return await api(path,undefined,controller.signal);}
  finally{clearTimeout(timeout);}
}
async function refresh(background=false){
 if(background&&statusRefreshBusy)return;
 const requestedToken=token,generation=++statusRefreshGeneration;
 const stillCurrent=()=>token===requestedToken&&generation===statusRefreshGeneration;
 statusRefreshBusy=true;
 let statusReceived=false;
 try{
  const data=await refreshRead('status?view=dashboard');
  statusReceived=true;
  if(!stillCurrent())return;
  if(requestedToken===phoneSession&&$('workspace').hidden)notice('');
  $('login').hidden=true;$('workspace').hidden=false;
  signOut.hidden=false;
  if(!liveRequest&&!liveTimer)pollLive();
  try {
    if(token===phoneSession){
      sessionStorage.removeItem(sessionKey);
      localStorage.setItem(phoneHint,'yes');
    }else sessionStorage.setItem(sessionKey,token);
  } catch {}
  const r=data.runtime,s=data.settings,m=r.model||{};
  botRuntime=r;botSettings=s;botStatusError='';
  if(r.training)botTraining=r.training;
  if(!appearancePending&&!$('appearanceChoice').disabled)applyAppearance(s.appearance);
  const observed=r.account?{account:r.account.account,server:r.account.server}:null;
  if(accountKey(observed)){
    if(accountKey(expectedAccount)!==accountKey(observed)){
      resetMarketReports();clearTradeViews();renderedStrategy='';riskDraftDirty=false;riskDraftRevision++;
    }
    expectedAccount=observed;
  }
  if(expectedAccount&&premiumViewAccount&&accountKey(expectedAccount)!==accountKey(premiumViewAccount))premiumViewAccount=null;
  renderPremiumAccess();
  setText('connection',r.connection);
  $('connection').dataset.connected=String(r.connection==='connected');
  const amount=v=>Number.isFinite(v)?v.toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2})+' '+r.account.currency:'—';
  setText('equity',amount(r.account?.equity));
  setText('balance','Balance  '+amount(r.account?.balance));
  setText('build','Aurum  '+r.version);
  setText('demoSummary',r.demo_variant?mt5Label(connectedType(r))+' armed · '+(scalpNames[r.demo_variant]||'Daily review'):['real','demo'].includes(connectedType(r))?'Entries off':'Scalp · analysis only');
  if(trainingBlocksEntries(r.training))setText('demoSummary',(r.demo_variant?'Scalp stays armed for open positions. ':'')+'New entries wait until training finishes.');
  renderMainControls(r,s);
  setText('bar',r.symbol+' · '+(r.last_bar?'Last closed H1 bar '+stamp(r.last_bar)+' · '+priceText(r.symbol,r.last_close):'Waiting for closed candles'));
  const patterns=r.execution_engine==='patterns';
  setText('engineSummary',patterns?'15-minute setups with 1-hour and 4-hour confirmation · '+(r.execution_symbols||[]).join(' + '):'H1 structure strategy');
  if(patterns)setText('bar',r.execution_bar?'Last M15 · '+stamp(r.execution_bar):'Waiting for current M15 analysis');
  setText('lastDecision',waitReason(r));
  renderOverviewRisk(r);
  renderBrainStatus(r);
  const access=r.scalp;
  scalpEnabled=Boolean(access?.enabled);
  const db=$('demoScalp');
  let manage=$('manageScalp');
  if(!manage){
    manage=document.createElement('button');
    manage.id='manageScalp';
    manage.textContent='Resume real Scalp exits only';
    db.after(manage);
  }
  manage.hidden=connectedType(r)!=='real'||!!r.demo_variant||r.scalp_real_exits||!scalpEnabled;
  manage.onclick=async()=>{
    const approval=reviewRealScalper('Scalp',access?.account,true);
    if(!approval)return;
    try{await api('scalp-manage',{account:access.account,...approval});await refresh();}
    catch(e){notice(e.message);}
  };
  db.disabled=!r.demo_variant&&(!['demo','real'].includes(connectedType(r))||!scalpEnabled||!(['127.0.0.1','localhost'].includes(location.hostname)||globalThis.aurumPrivateControls===true));
  db.textContent=r.demo_variant?'Stop entries':connectedType(r)==='demo'?'Arm MT5 demo entries':connectedType(r)==='real'?'Review real Scalp':'Analysis only';
  scalpVariant.disabled=Boolean(r.demo_variant);
  if(r.demo_variant)scalpVariant.value=r.demo_variant;
  explainScalp();
  const attempt=s.scalp_last_attempt?.[r.account?.server+':'+r.account?.account];
  setText('scalpAttempt',attempt?'Last Scalp attempt · '+stamp(attempt.at)+' · '+attempt.symbol+' · '+attempt.status+
    (attempt.deal?' Deal #'+attempt.deal:attempt.order?' Order #'+attempt.order:''):'No Scalp attempt recorded for this account since tracking began.');
  $('demoState').textContent=!r.demo_variant&&!['demo','real'].includes(connectedType(r))?'Scalp orders are unavailable on this account.':(r.demo_variant?'Entries on. ':'Entries off. ')+(r.demo_status||'Uses the selected strategy and existing risk limits.');
  if(trainingBlocksEntries(r.training)&&!r.demo_status)$('demoState').textContent='Training in progress. New Scalp entries wait until training finishes.';
  db.onclick=async()=>{
    const real=!r.demo_variant&&connectedType(r)==='real';
    const approval=real?reviewRealScalper('Scalp',access?.account):{};
    if(!approval)return;
    if(!real&&!r.demo_variant&&!confirm('Arm regular Scalp on MT5 DEMO for Gold and Bitcoin? Orders may be sent automatically.'))return;
    db.disabled=true;
    try{await api('scalp-demo',{variant:r.demo_variant?null:scalpVariant.value,account:access?.account,...approval})}
    catch(e){notice(e.message)}
    finally{db.disabled=false}
  };
  if(location.hash==='#scalp'){renderScalpSignal();renderScalpResearch();}
  if(location.hash==='#instant'||location.hash==='#scalp')renderAdaptiveScalp();
  const scalpStatus=r.demo_variant?mt5Label(connectedType(r))+' entries armed for Gold and Bitcoin':access?.status||(!access?.account?'Connect MT5 to see Scalp access.':!access.premium?'Premium membership required.':
    access.enabled?'Enabled · Gold and Bitcoin paper signals':'Off');
  for(const id of ['scalpOverview','scalpDetail']){
    setText(id,scalpStatus);
    const toggle=$(id+'Toggle');
    toggle.checked=Boolean(access?.enabled);
    toggle.disabled=!access?.premium || access.managed || scalpSaving;
    toggle.dataset.account=access?.account || '';
  }
  const uno=r.uno_paper;
  let paperStatus=uno?.message || 'Waiting for the BTC paper monitor.';
  if(uno?.due)paperStatus+=' · '+priceText('BTCUSDm',uno.low)+'–'+priceText('BTCUSDm',uno.high)+' until '+stamp(uno.due);
  if(uno?.entry!=null)paperStatus+=' · Entry '+priceText('BTCUSDm',uno.entry);
  setText('unoPaper',paperStatus);
  if(!riskDraftDirty&&!riskSavePending){
    if($('usdControls')){
      const eligible=connectedType(r)==='real'&&r.account.currency==='USD';
      $('usdControls').hidden=!eligible;
      $('usdControls').dataset.account=eligible?r.account.server+':'+r.account.account:'';
      $('usdMode').value=s.fixed_usd?'fixed':'percent';
      $('usdLots').value=s.fixed_usd?.lots??0.01;
      $('usdBatch').value=s.fixed_usd?.batch??3;
      $('usdAdaptiveSL').checked=Boolean(s.fixed_usd?.adaptive_sl);
      $('usdDaily').value=s.fixed_usd?.daily??'';
      setText('usdScope','Main · Scalp · Instant on '+$('usdControls').dataset.account);
      showUsdFields();
    }
    if(document.activeElement!==$('risk'))$('risk').value=s.risk_percent;
    if(document.activeElement!==$('daily'))$('daily').value=s.daily_limit;
    if($('drawdown')&&document.activeElement!==$('drawdown'))$('drawdown').value=s.equity_drawdown_limit;
    if($('drawdownDisarm'))$('drawdownDisarm').checked=Boolean(s.equity_drawdown_disarm);
    if(document.activeElement!==$('lots'))$('lots').value=s.max_lots;
  }
  setText('learningScores',(patterns?'H1 directional benchmark · ':'')+(m.resolved||0)+' labels learned · '+(m.scored||0)+' walk-forward forecasts scored · model Brier '+(m.brier?.toFixed(3)||'—')+' · baseline '+(m.baseline_brier?.toFixed(3)||'—'));
  const comparison=m.research;
  const feedback=r.feedback;
  renderFeedback(feedback && feedback.account===r.account?.account && feedback.server===r.account?.server ? feedback:null);
  if(comparison){
    const p=document.createElement('p');
    p.textContent=`Recent 25% · ${comparison.scored} scored forecasts · active ${comparison.active.toFixed(3)} · candidate ${comparison.candidate.toFixed(3)} · baseline ${comparison.baseline.toFixed(3)}. Lower is better. Candidate is for evaluation.`;
    $('learningScores').append(p);
  }
  setText('version','Running version '+r.version);
  if(typeof syncAurumBot==='function')syncAurumBot();
  setText('backgroundStatus',r.background?'Windows background mode is running.':'Running from the foreground launcher.');
  const pair=accountKey(expectedAccount);
  const currentPanel=()=>stillCurrent()&&accountKey(expectedAccount)===pair;
  const page=activePage();
  const loadPanel=(name,draw)=>panelNeeded(name,page)
    ?refreshRead(name).then(value=>{if(currentPanel()&&page===activePage())draw(value);})
    :Promise.resolve();
  const panels=await Promise.allSettled([
    loadPanel('strategies',renderStrategies),
    loadPanel('analyzer',renderMarketReports),
    loadPanel('events',renderEvents),
    loadPanel('training',renderTraining),
    loadPanel('trades',value=>{if(!value?.error)tradeHistoryDelayed=false;renderTrades(value);}),
    loadPanel('comparison',renderStrategyComparison),
  ]);
  if(!currentPanel()||page!==activePage())return;
  if(page==='learning')await renderEntryScores();
  const delayed=[];
  ['Strategies','Market analysis','Activity log','Training','Account trades','Comparison'].forEach((name,i)=>{
    if(panels[i].status==='rejected')delayed.push(name);
  });
  if(panels[1].status==='rejected'){
    delayedMarketReports=new Set(['XAUUSDm','BTCUSDm']);updateLiveViews();
  }else if(panelNeeded('analyzer',page)&&delayedMarketReports.size&&!delayed.includes('Market analysis'))delayed.push('Market analysis');
  if(panels[4].status==='rejected'){tradeHistoryDelayed=true;if(lastTrades)renderTrades(lastTrades);}
  if(panels[1].status==='rejected')delayed[delayed.indexOf('Market analysis')]=panels[1].reason?.name==='AbortError'?'Market analysis timed out':'Market analysis request or display failed';
  refreshNotice(delayed.length?'Update delayed: '+delayed.join(', ')+'. Retrying automatically.':'');
 }catch(err){
   if(!stillCurrent())return;
   if(err.status===401){clearSession();notice(requestedToken===phoneSession?'Phone session expired or unavailable. Sign in again using the private link.':'The running Aurum server rejected this token. Use private/admin_token.txt from the folder you launched.');}
   else{
     if(requestedToken===phoneSession&&$('workspace').hidden)notice('Reconnecting to the private host…');
     setText('connection',statusReceived?'Dashboard update delayed':'Unreachable');
     $('connection').dataset.connected='false';
     $('arm').disabled=true;$('live').disabled=true;
     botStatusError=statusReceived?'Dashboard update delayed':'Unreachable';
     refreshNotice('Account status delayed · last verified values are historical. Reconnecting…');
     if(typeof syncAurumBot==='function')syncAurumBot();
   }
 }finally{if(generation===statusRefreshGeneration)statusRefreshBusy=false;}
}
let eventsSignature='';
function renderEvents(events){
  const signature=JSON.stringify(events);if(signature===eventsSignature)return;eventsSignature=signature;
  const expanded = new Set(Array.from($('events').querySelectorAll('details[open]'), el => el.dataset.key));
  $('events').replaceChildren(...events.map(e=>{
    const div=document.createElement('div');div.className='event';
    div.dataset.category=/order|exit|scalp_demo_(intent|result)/.test(e.kind)?'orders':/decision|blocked/.test(e.kind)?'signals':'system';
    const title=document.createElement('strong'),detail=document.createElement('div'),time=document.createElement('small');
    const d=e.detail;
    title.textContent=e.kind.replaceAll('_',' ').replace(/^./,c=>c.toUpperCase());time.textContent=stamp(e.time);div.append(title,detail,time);
    if(d?.engine==='patterns'){
      const signal=d.signal;
      const action=e.kind==='exit'?'Timed exit':e.kind==='order_intent'?'Order intent':
        d.mode==='paper'?'Paper plan':d.deal?'MT5 fill':d.mode==='live'?'MT5 accepted':d.blocked?'Blocked':'Waiting';
      title.textContent=d.symbol+' · '+action;
      detail.textContent=d.reason;
      const more=document.createElement('details'),summary=document.createElement('summary');
      more.dataset.key=JSON.stringify([e.kind,e.time,d.symbol,d.bar]);
      more.open=expanded.has(more.dataset.key);
      summary.textContent='Pattern decision breakdown';more.append(summary);
      const add=text=>{const p=document.createElement('p');p.textContent=text;more.append(p);};
      add(`${d.strategy_name||'Pattern execution'} · M15 ${stamp(d.bar)} · revision ${d.strategy_id??'—'}`);
      if(signal){
        if(signal.retest)add(retestDescription(d.symbol,signal.retest));
        add(`${signal.side} · entry zone ${signal.zone.map(value=>priceText(d.symbol,value)).join('–')} · stop ${priceText(d.symbol,signal.stop)} · target ${priceText(d.symbol,signal.target)}`);
        add(`H1 direction ${d.context?.H1} · H4 direction ${d.context?.H4} · target probability ${(100*signal.assessment.probability).toFixed(1)}%`);
        if(d.feedback_count)add(`${d.feedback_count} comparable closed trades · required target probability ${(100*d.required_probability).toFixed(1)}% · priority adjustment ${d.priority_adjustment.toFixed(3)}`);
        const pattern=signal.assessment.pattern;
        add(`${pattern.matches} independent historical matches · ${(100*pattern.target_rate).toFixed(1)}% targets · model ${d.model_version||'—'}`);
        for(const example of pattern.examples||[])add(`Matched ${stamp(example.time)} · ${example.outcome} · ${example.net_r.toFixed(2)} R`);
      }
      if(d.stop_adjustment)add(stopAdjustmentText(d.stop_adjustment));
      if(d.request)add(`Requested ${d.request.volume} lots at ${priceText(d.symbol,d.request.price)} · SL ${priceText(d.symbol,d.request.sl)} · TP ${priceText(d.symbol,d.request.tp)}`);
      if(d.order||d.deal)add(`MT5 order ${d.order||'—'} · deal ${d.deal||'—'} · status ${d.retcode} · fill ${priceText(d.symbol,d.fill_price)}`);
      div.append(more);return div;
    }
    if(!d?.symbol || !d.reason){
      if(typeof d==='string')detail.textContent=d;
      else if(d){
        const labels={live:'MT5 order permission',armed:'Main armed',max_lots:'Maximum lots',daily_limit:'Daily limit',risk_percent:'Risk per trade'};
        detail.textContent=Object.entries(d).filter(([,v])=>v!=null&&typeof v!=='object')
          .map(([k,v])=>(labels[k]||k.replaceAll('_',' '))+' '+(typeof v==='boolean'?(v?'on':'off'):v)).join(' · ');
        if(d.request){
          const request=d.request;
          const line=document.createElement('p');
          line.textContent=[request.symbol,request.volume+' lots','Price '+request.price,
            request.sl?'SL '+request.sl:'',request.tp?'TP '+request.tp:''].filter(Boolean).join(' · ');
          if(d.stop_adjustment)line.textContent+=' · '+stopAdjustmentText(d.stop_adjustment);
          div.append(line);
        }
        if(Object.values(d).some(v=>v&&typeof v==='object')){
          const raw=document.createElement('details'),summary=document.createElement('summary'),code=document.createElement('pre');
          summary.textContent='Technical details';code.textContent=JSON.stringify(d,null,2);
          raw.dataset.key=JSON.stringify([e.kind,e.time,d.order]);raw.open=expanded.has(raw.dataset.key);
          raw.append(summary,code);div.append(raw);
        }
      }
      return div;
    }
    const setup=d.setup;
    const side=setup ? (setup.direction>0?'Buy':'Sell') : 'No setup';
    title.textContent=`${d.symbol} · ${side} · ${d.mode==='paper'?'Paper plan':d.deal?'MT5 deal':d.mode==='live'?'MT5 accepted':e.kind==='blocked'?'Blocked':'Skipped'}`;
    detail.textContent=(d.armed===false?'Bot disarmed. ':'')+d.reason+(d.broker_reason?' '+d.broker_reason:'');
    const more=document.createElement('details');
    more.dataset.key=JSON.stringify([e.kind,e.time,d.symbol,d.bar]);
    more.open=expanded.has(more.dataset.key);
    const add=(tag,value)=>{
      const element=document.createElement(tag);
      element.textContent=value;
      more.append(element);
    };
    add('summary','Decision breakdown');
    add('p',`${d.strategy_name} · v${d.strategy_id} · H1 candle ${stamp(d.bar)}`);
    if(setup){
      add('p',setup.explanation);
      if(setup.probability!=null){
        const confidence=setup.direction>0?setup.probability:1-setup.probability;
        add('p',`Directional forecast ${(100*confidence).toFixed(1)}% · threshold ${(100*d.threshold).toFixed(1)}% · Brier ${setup.brier?.toFixed(3)??'—'} · baseline ${setup.baseline_brier?.toFixed(3)??'—'}`);
        const factors=(setup.factors||[]).filter(([name])=>name!=='Intercept')
          .sort((a,b)=>Math.abs(b[1])-Math.abs(a[1])).slice(0,3);
        for(const [name,value] of factors){
          if(value!==0)add('p',`${name} pushed the forecast ${value>0?'up':'down'} (${value.toFixed(3)} log-odds).`);
        }
      }
    }
    if(d.stop_adjustment)add('p',stopAdjustmentText(d.stop_adjustment));
    if(d.request)add('p',`Requested entry ${d.request.price} · stop ${d.request.sl} · target ${d.request.tp} · ${d.request.volume} lots`);
    if(d.mode==='live')add('p',`MT5 status ${d.retcode} · order ${d.order||'—'} · deal ${d.deal||'—'} · fill ${d.fill_price??'—'} · ${d.broker_comment||''}`);
    div.append(more);
    return div;
  }));
  filterActivity();
}
function clearSession(){
  statusRefreshGeneration++;statusRefreshBusy=false;refreshNotice('');
  riskDraftDirty=false;riskDraftRevision++;riskSavePending=false;
  resetMarketReports();clearTradeViews();renderedStrategy='';eventsSignature='';
  scalpReviewHistory={};scalpReviewSignature='';scalpReviewKey=null;
  cancelLivePoll();
  liveData=null;lastTrades=null;premiumViewAccount=null;resetTrendlineCache();
  renderAutopsy({error:true});
  expectedAccount=null;
  updateLiveViews();
  if(token===phoneSession)try{localStorage.removeItem(phoneHint);}catch{}
  token='';
  globalThis.aurumPrivateControls=false;
  try { sessionStorage.removeItem(sessionKey); } catch {}
  $('workspace').hidden=true;
  $('login').hidden=false;
  signOut.hidden=true;
}
const signOut=document.createElement('button');
signOut.hidden=true;
signOut.innerHTML='<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m16 17 5-5-5-5"/><path d="M21 12H9"/><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/></svg> Sign out';
signOut.onclick=async()=>{
  const revoke=token===phoneSession?api('phone-session',{action:'end'}):null;
  clearSession();notice('Signed out.');
  try{await revoke;}catch{if(!token)notice('Signed out locally. Host unreachable. Clear site data on a shared phone.');}
};
$('sessionActions').append(signOut);
$('connect').onclick=async()=>{
  if($('connect').disabled)return;
  token=$('token').value.trim();
  $('token').value='';
  notice('');
  if(!token){notice('Enter your admin token.');return;}
  if(privateLink&&$('rememberPhone').checked){
    $('connect').disabled=true;
    try{
      const result=await api('phone-session',{action:'start'});
      if(!result.remembered)throw Error('Phone session unavailable.');
      token=phoneSession;
    }catch(err){token='';notice(err.message);return;}
    finally{$('connect').disabled=false;}
  }
  await refresh();
};
$('token').onkeydown=event=>{if(event.key==='Enter')$('connect').click();};
$('arm').onclick=async()=>{
  const a=botRuntime?.account;
  if(!a||!botSettings||$('arm').disabled)return;
  const expected_main=[a.server,a.account,a.account_type,botSettings.live];
  const request={armed:true,expected_main};
  if(botSettings.live){
    if(riskDraftDirty||riskSavePending){notice('Save risk settings before arming.');return;}
    const s=botSettings;
    let review='Arm Main on '+mt5Label(connectedType(botRuntime))+' · '+a.server+' · '+a.account+'? Eligible signals can send orders automatically.';
    if(a.account_type==='real'){
      request.real_review=[a.currency,s.risk_percent,s.daily_limit,s.max_lots,s.equity_drawdown_limit,s.equity_drawdown_disarm,...(s.fixed_usd?[s.fixed_usd]:[])];
      review+='\n\n'+(s.fixed_usd?usdSummary(s.fixed_usd):a.currency+' · Risk per entry '+s.risk_percent+'% · Daily limit '+s.daily_limit+'% · Maximum lots '+s.max_lots+
        '\nEquity drawdown limit '+s.equity_drawdown_limit+'%')+' · Automatic disarm '+(s.equity_drawdown_disarm?'on':'off')+
        '\n\nAllow automatic exits for matching Main pattern positions, including existing ones. Stopping entries leaves this management active until restart, account change, lost permissions or disconnect.';
    }
    if(!confirm(review))return;
  }
  try{await api('settings',request);notice('Bot armed.');await refresh()}catch(err){notice(err.message)}};
$('stop').onclick=async()=>{try{await api('hub-main',{armed:false});notice('Main entries stopped. Check MT5 for open positions. Scalp and Instant controls unchanged.');await refresh()}catch(err){notice(err.message)}};
$('live').onchange=async e=>{const live=e.target.checked,a=botRuntime?.account;try{await api('settings',live?{live,expected_main:[a.server,a.account,a.account_type,botSettings.live]}:{live});notice(live?'MT5 order mode selected. Check Main status.':'Paper mode enabled.');await refresh()}catch(err){notice(err.message);await refresh()}};
function showUsdFields(){
  const enabled=!$('usdControls').hidden&&$('usdMode').value==='fixed';
  $('usdFields').hidden=!enabled;
  $('percentFields').hidden=enabled;
}
for(const id of ['usdMode','usdAdaptiveSL'])$(id)?.addEventListener('change',()=>{riskDraftDirty=true;riskDraftRevision++;showUsdFields();});
for(const id of ['risk','daily','lots','drawdown','usdLots','usdBatch','usdDaily'])$(id)?.addEventListener('input',()=>{riskDraftDirty=true;riskDraftRevision++;});
$('drawdownDisarm')?.addEventListener('change',()=>{riskDraftDirty=true;riskDraftRevision++;});
$('save').onclick=async()=>{
  if(riskSavePending)return;
  const revision=riskDraftRevision,auth=token;
  riskSavePending=true;$('save').disabled=true;
  try{
    const extra={};
    if(!$('usdControls').hidden){
      const fixed=$('usdMode').value==='fixed';
      const p=fixed?{lots:+$('usdLots').value,batch:+$('usdBatch').value,daily:+$('usdDaily').value,adaptive_sl:$('usdAdaptiveSL').checked}:null;
      if(fixed&&(!(p.lots>0)||!(p.batch>0)||!(p.daily>=p.batch)))throw Error('Enter positive lots and a daily USD limit at least as large as one batch.');
      if(fixed||botSettings?.fixed_usd){
        extra.usd_account=$('usdControls').dataset.account;
        extra.fixed_usd=p;
        if(!confirm('Save limits for '+extra.usd_account+' across Main, Scalp and Instant? '+(p?usdSummary(p)+' These USD limits replace percentage sizing and percentage drawdown checks for real orders.':'Restore percentage limits.')))return;
      }
    }
    await api('settings',{...extra,risk_percent:+$('risk').value,daily_limit:+$('daily').value,max_lots:+$('lots').value,
      equity_drawdown_limit:+$('drawdown').value,equity_drawdown_disarm:$('drawdownDisarm').checked});
    if(auth!==token)return;
    if(revision===riskDraftRevision)riskDraftDirty=false;
    notice('Limits saved.');
  }catch(err){if(auth===token)notice(err.message);}
  finally{riskSavePending=false;$('save').disabled=false;if(auth===token)await refresh();}
};
const updateNotice=document.createElement('p');
updateNotice.setAttribute('role','status');
$('update').parentElement.after(updateNotice);
async function runCodeUpdate(pull){
  $('check').disabled=$('update').disabled=true;
  updateNotice.textContent=pull?'Pulling update from GitHub…':'Checking GitHub for updates…';
  try{
    const result=await api('updates',pull?{}:undefined);
    updateNotice.textContent=result.message;
  }catch(err){
    updateNotice.textContent=err.message;
  }finally{
    $('check').disabled=$('update').disabled=false;
  }
}
$('check').onclick=()=>runCodeUpdate(false);
$('update').onclick=()=>runCodeUpdate(true);
const appearancePanel=document.createElement('article');
let appearancePending=false;
appearancePanel.innerHTML='<h2>Appearance</h2><label>Dashboard design<select id="appearanceChoice"><option value="ambient">Ambient</option><option value="classic">Classic</option></select></label><button class="primary" id="saveAppearance" disabled>Save appearance</button><p id="appearanceStatus" role="status"></p>';
function applyAppearance(value){
  const theme=value==='classic'?'classic':'ambient';
  if(document.documentElement.dataset.theme!==theme)document.documentElement.dataset.theme=theme;
  $('appearanceChoice').value=theme;
}
appearancePanel.querySelector('select').onchange=event=>{
  appearancePending=event.target.value!==document.documentElement.dataset.theme;
  $('saveAppearance').disabled=!appearancePending;
  setText('appearanceStatus',appearancePending?'Unsaved change.':'');
};
appearancePanel.querySelector('button').onclick=async()=>{
  const select=$('appearanceChoice');
  select.disabled=true;
  $('saveAppearance').disabled=true;
  setText('appearanceStatus','Saving…');
  try {
    const result=await api('settings',{appearance:select.value});
    applyAppearance(result.settings.appearance);
    appearancePending=false;
    setText('appearanceStatus',select.selectedOptions[0].text+' saved for desktop and mobile.');
  } catch(err){
    setText('appearanceStatus','Could not confirm the save. '+err.message);
  } finally {select.disabled=false;$('saveAppearance').disabled=!appearancePending;}
};
let scalpSaving=false;
function scalpControls(id){
  const panel=document.createElement('div');
  panel.innerHTML='<h3>Aurum Scalp</h3><label><input type="checkbox" disabled> Select Aurum Scalp</label><p></p>';
  panel.querySelector('p').id=id;
  if(['127.0.0.1','localhost'].includes(location.hostname)){
    const portal=document.createElement('a');
    portal.href='http://127.0.0.1:8790/';
    portal.target='_blank';
    portal.rel='noopener';
    portal.textContent='Open membership portal';
    panel.append(portal);
  }
  const toggle=panel.querySelector('input');
  toggle.id=id+'Toggle';
  toggle.onchange=async()=>{
    if(scalpSaving)return;
    scalpSaving=true;
    for(const name of ['scalpOverviewToggle','scalpDetailToggle'])$(name).disabled=true;
    try{await api('scalp',{account:toggle.dataset.account,enabled:toggle.checked});}
    catch(error){notice(error.message);}
    finally{scalpSaving=false;await refresh();}
  };
  return panel;
}
$('scalpSlot').append(scalpControls('scalpOverview'));
const scalpPanel=document.createElement('article');
scalpPanel.insertAdjacentHTML('afterbegin','<div class="scalp-bot-head"><div class="aurum-bot compact" data-bot-host="scalp"></div><div><h2>Aurum Scalp</h2><p class="bot-live-label" data-bot-label>Idle</p><p class="bot-live-detail" data-bot-detail></p></div></div>');
scalpPanel.append(scalpControls('scalpDetail'));
let scalpEnabled=false;
const scalpNames={'fib-balanced':'Balanced Fib · 50–78.6%','fib-deep':'Deep Fib · 61.8–78.6%','compression-retest':'Compression breakout retest'};
scalpPanel.insertAdjacentHTML('beforeend',`
  <h2>Entry strategy</h2>
  <label>Strategy<select id="scalpVariant">
    <option value="daily">Daily review recommendation</option>
    <option value="fib-balanced">Balanced Fib · 50–78.6%</option>
    <option value="fib-deep">Deep Fib · 61.8–78.6%</option>
    <option value="compression-retest">Compression breakout retest</option>
  </select></label>
  <div id="scalpBoard">
    <div class="sc-head"><h2>Live setup checks</h2><span id="scHealth"></span></div>
    <div class="sc-pair">
      ${[['Gold','XAUUSDm','scalpSignal'],['Bitcoin','BTCUSDm','btcScalpSignal']].map(([name,sym,id])=>`
        <section class="sc-market" id="${id}Box">
          <div class="sc-head"><h3>${name} <small>${sym}</small></h3><b id="${id}State"></b></div>
          <small id="${id}Context"></small>
          <p id="${id}" role="status"></p>
          <div class="sc-steps">${[0,1,2,3,4,5].map(i=>`<div id="${id}Step${i}"><span></span><b></b></div>`).join('')}</div>
          <p id="${id}Levels"></p><small id="${id}Time"></small>
        </section>`).join('')}
    </div>
    <details><summary>How Scalp decides to enter</summary><p>Both the 3-minute and 5-minute swing trends must agree. Fibonacci entries need a recent 5-minute swing, a pullback into the selected band, a 2-minute candle in the trend direction and a 1-minute close beyond the previous high or low. There must be room for at least 1.25 times the initial risk. Compression uses a breakout and first retest instead.</p>
    <p>Only setups confirmed after arming can enter. The entry window lasts one minute. Price must remain in the zone and spread must be at most 10% of the stop distance. A session with at least eight historical trades and a negative net result is filtered out. The engine checks shared exposure and account limits before submission.</p></details>
  </div>
  <section id="adaptiveScalpPanel"><h3>Adaptive scalp engine</h3><p id="adaptiveScalpStatus" role="status">Waiting for adaptive scalp status.</p><div id="adaptiveScalpBooks"></div></section>
  <p id="scalpAttempt"></p>
  <button type="button" id="demoScalp" disabled>Checking account…</button>
  <p id="demoState" role="status"></p>
  <p id="scalpQuota"></p>
  <p id="scalpRisk" role="status"></p>
  <p id="scalpReviewStatus" class="training-note" role="status"></p><div id="scalpReview"></div>
  <section id="scalpResearch"><h3>Exness gold backtest</h3></section>`);
const scalpVariant=scalpPanel.querySelector('#scalpVariant');
try {scalpVariant.value=localStorage.getItem('aurum-scalp-variant')||'daily';} catch {}
if(!scalpVariant.value)scalpVariant.value='daily';
scalpVariant.onchange=()=>{
  try {localStorage.setItem('aurum-scalp-variant',scalpVariant.value);} catch {}
  renderScalpSignal();
};
let scalpReviewSignature='',scalpReviewKey=null,scalpReviewHistory={};
let scalpResearchLoaded=false;
let scalpResearchPending=false;
function scalpSteps(report,key){
  const t=report?.trace||{},side=n=>n===1?'Bullish':n===-1?'Bearish':'Unconfirmed';
  const checked=v=>v==null?'Pending':v?'Passed':'Waiting';
  const compression=key==='compression-retest',setup=report?.setups?.[key],ready=!!report?.signals?.[key];
  const retrace=t.retrace,within=Number.isFinite(retrace)?retrace>=(key==='fib-deep' ? .618 : .5)&&retrace<=.786:null;
  return [
    ['M5 swing',side(t.trends?.[1]),t.side?true:null],
    ['M3 swing',side(t.trends?.[0]),t.side?true:null],
    compression?['First retest',setup?'Confirmed':'Waiting',!!setup]:
      ['Pullback',Number.isFinite(retrace)?(100*retrace).toFixed(1)+'%':'Pending',within],
    ['M2 candle',checked(compression?(setup?true:null):t.m2),compression?(setup?true:null):t.m2],
    ['M1 break',checked(compression?(setup?true:null):t.m1),compression?(setup?true:null):t.m1],
    ['Entry checks',ready?'Passed':setup?'Blocked':'Pending',ready?true:setup?false:null]
  ];
}
function drawScalpChecks(id,symbol,report,key,valid,plan){
  const t=valid?report.trace:null,setup=valid&&report.setups?.[key];
  const state=!valid?'No analysis':!key?'No selection':plan?'Signal ready':report.blocked?.[key]?'Filtered':'Watching';
  $(id+'Box').dataset.ready=String(Boolean(valid&&plan));
  setText(id+'State',state);
  setText(id+'Context',valid?[scalpNames[key]||'Daily review',report.session,report.regime?.trend,report.regime?.pace].filter(Boolean).join(' · '):'Checks paused');
  scalpSteps(valid&&key?report:null,key).forEach(([name,value,ok],i)=>{
    const el=$(id+'Step'+i);
    el.dataset.pass=ok==null?'unknown':String(ok);
    el.firstElementChild.textContent=name;
    el.lastElementChild.textContent=valid&&key?value:'—';
  });
  const fmt=n=>priceText(symbol,n);
  setText(id+'Levels',setup?'Zone '+setup.zone.map(fmt).join(' – ')+' · SL '+fmt(setup.stop)+' · TP '+fmt(setup.target):
    key&&key!=='compression-retest'&&Number.isFinite(t?.level)?'M1 break threshold · '+(t.side===1?'above ':'below ')+fmt(t.level):'');
  setText(id+'Time',t?.closed?'Last M1 close · '+stamp(t.closed):'');
}
function renderAdaptiveScalp(){
  const host=$('adaptiveScalpBooks');
  const status=$('adaptiveScalpStatus');
  if(!host||!status)return;
  const report=typeof botRuntime==='undefined'?null:botRuntime?.adaptive_scalp;
  if(!report){status.textContent='Adaptive scalp runtime is not reporting yet.';return;}
  status.textContent=(report.running?'Running':'Stopped')+' · '+(report.message||'')+' · last decision-to-send '+(report.last_send_ms==null?'—':report.last_send_ms.toFixed(1)+' ms');
  host.replaceChildren();
  for(const book of report.books||[]){
    const p=document.createElement('p');
    const live=book.live?'live on':'live off';
    p.textContent=`${book.mode} · ${book.symbol} · ${live} · trades/hour ${book.trade_rate_per_hour??0} · expectancy ${book.rolling_expectancy==null?'—':book.rolling_expectancy.toFixed(2)} · spread ${book.average_spread==null?'—':book.average_spread.toFixed(3)} · latency ${book.average_latency_ms==null?'—':book.average_latency_ms.toFixed(1)+' ms'} · edge ${book.model_edge==null?'—':Number(book.model_edge).toFixed(4)} · ${book.last_decision?.reason||'Waiting'}`;
    host.append(p);
  }
}
function renderScalpSignal(){
  renderAdaptiveScalp();
  if(!$('scalpSignal'))return;
  const data=feedFresh()?liveData?.scalp:null;
  const reviews=[],risks=[];
  const age=liveClock()-liveData?.scalp_sampled_at;
  const synced=Boolean(data?.markets&&age>=-2&&age<=3);
  setText('scHealth',!scalpEnabled?'Scalp off':!data?'Waiting for current MT5 prices':(synced?'Analysis synced · '+Math.max(0,age).toFixed(1)+'s ago':
    'Analysis '+(liveData?.scalp_reader_state||'unavailable'))+' · Reader restarts '+(liveData?.scalp_reader_restarts??'—'));
  for(const [symbol,id] of [['XAUUSDm','scalpSignal'],['BTCUSDm','btcScalpSignal']]){
    const report=data?.markets?.[symbol];
    const review=report?.review;
    if(synced&&review)reviews.push([symbol,review]);
    const dailyKeys=scalpVariant.value==='daily'?(review?.allowed|| (review?.preferred?[review.preferred]:[])):[scalpVariant.value];
    const key=dailyKeys.find(name=>report?.signals?.[name])||dailyKeys[0]||null;
    const candidate=report?.signals?.[key];
    const plan=candidate?.symbol===symbol?candidate:null;
    let message;
    if(!scalpEnabled)message='Enable Scalp to see fresh signals.';
    else if(!data)message='Waiting for the MT5 feed.';
    else if(!quoteFresh(symbol))message=marketState(symbol)==='closed'?'Market closed · waiting for reopening.':'Waiting for a fresh '+symbol+' quote.';
    else if(!synced||!report?.session)message=data.status||report?.status||'Waiting for fresh, matching candle analysis.';
    else if(!key)message='Daily review found no qualifying strategy. No entry can be submitted.';
    else if(plan&&liveClock()>=plan.time+120)message='Entry window closed. Waiting for updated M1 analysis.';
    else if(plan)message=(plan.direction===1?'Buy':'Sell')+' setup at '+priceText(symbol,plan.entry)+' · Broker checks still apply.';
    else message=report.blocked?.[key]||(data.daily_count>=data.daily_limit?'Daily signal limit reached.':
      (key==='compression-retest'?report.trace?.compression:report.trace?.wait))||'Waiting for a qualifying setup.';
    drawScalpChecks(id,symbol,report,key,Boolean(scalpEnabled&&synced&&report?.session&&quoteFresh(symbol)&&(!plan||liveClock()<plan.time+120)),plan);
    if($(id).textContent!==message)setText(id,message);
    if(scalpEnabled&&synced&&quoteFresh(symbol))for(const [variant,idea] of Object.entries(report?.risky||{}))
      if(variant===key)risks.push(symbol+' · '+scalpNames[variant]+' · '+(idea.direction===1?'BUY':'SELL')+' · '+idea.reasons.join(' '));
  }
  const quota=scalpEnabled&&data?.daily_count!=null
    ? data.daily_count+' / '+data.daily_limit+' signal minutes used today (UTC) · Both markets and all strategies share this count, including signals without an order.' : '';
  if($('scalpQuota').textContent!==quota)setText('scalpQuota',quota);
  const riskMessage=risks.length?'Risky · '+risks.join(' / '):'';
  if($('scalpRisk').textContent!==riskMessage)setText('scalpRisk',riskMessage);
  const key=accountKey(expectedAccount);
  if(scalpReviewKey!==key){scalpReviewKey=key;scalpReviewHistory={};scalpReviewSignature='';}
  const freshMarkets=new Set();
  if(key&&scalpEnabled){
    for(const [symbol,review] of reviews){scalpReviewHistory[symbol]=review;freshMarkets.add(symbol);}
  }else scalpReviewHistory={};
  const displayed=Object.entries(scalpReviewHistory);
  setText('scalpReviewStatus',displayed.some(([symbol])=>!freshMarkets.has(symbol))?'Historical review · waiting for a fresh market report.':'');
  const signature=JSON.stringify(displayed);
  if(signature===scalpReviewSignature)return;
  scalpReviewSignature=signature;
  const host=$('scalpReview');
  host.replaceChildren();
  for(const [symbol,review] of displayed){
    const rows=Object.entries(review.variants).map(([id,r])=>[scalpNames[id],r.trades,
      r.win_rate==null?'—':(r.win_rate*100).toFixed(1)+'%',r.net_r.toFixed(2),(r.meets_target||(review.allowed||[]).includes(id))?'Qualifies':'Observe']);
    tradeTable(host,symbol+' · Daily review · '+stamp(review.as_of)+' · '+Math.min(20,Math.max(0,review.history_days||0)).toFixed(1)+' of 20 days covered',['Strategy','Trades','Win rate','Net R','Status'],rows);
    const sessions=document.createElement('details');
    const title=document.createElement('summary');
    title.textContent='Session performance and setup frequency';
    const notes=document.createElement('p');
    notes.textContent=sessionHours;
    sessions.append(title,notes);
    for(const [id,variant] of Object.entries(review.variants))
      if(variant.sessions)sessionTable(sessions,scalpNames[id],variant.sessions);
    host.append(sessions);
  }
}
async function renderScalpResearch(){
  if(scalpResearchLoaded||scalpResearchPending)return;
  scalpResearchPending=true;
  try{
    const data=await api('scalp-research');
    if(!data.base)return;
    scalpResearchLoaded=true;
    const host=$('scalpResearch');
    for(const report of [data,data.earlier].filter(Boolean)){
      const note=document.createElement('p');
      note.textContent=stamp(report.first)+' to '+stamp(report.last)+' · '+report.candles.toLocaleString()
        +' M1 candles · recorded spread plus 0.02R per trade. Target win rate 57%.';
      host.append(note);
      tradeTable(host,'Historical paper results',['Strategy','Trades','Win rate','Net R','Drawdown','Net R at 0.05R cost'],
        Object.entries(report.base).map(([id,r])=>[scalpNames[id],r.trades,
          r.win_rate==null?'—':(100*r.win_rate).toFixed(1)+'%',r.net_r.toFixed(2),r.max_drawdown_r.toFixed(2),
          report.stress[id].net_r.toFixed(2)]));
      const daily=document.createElement('p');
      daily.textContent='Daily recommendation replay after its 20-day warm-up · '+report.daily_selector.trades+' trades';
      host.append(daily);
    }
  }catch(error){notice(error.message);}
  finally{scalpResearchPending=false;}
}
const instantPanel=document.createElement('article');
instantPanel.innerHTML='<div class="instant-bot-head"><div class="aurum-bot compact" data-bot-host="instant"></div><div><h2>Instant Scalp <small>MT5 execution</small></h2><p class="bot-live-label" data-bot-label>Idle</p></div></div><p id="instantHostStatus" role="status"></p><p id="instantDailyLedger" class="instant-timing"></p><div class="quote-grid"><div><strong>Gold · XAUUSDm</strong><section class="isc" id="instantGoldPosition" aria-label="Instant position"><div class="isc-top"><b id="instantGoldStrategy">Checking MT5</b><span id="instantGoldSide"></span></div><div id="instantGoldWhy" class="isc-why"></div><div id="instantGoldReceipt" class="isc-why" hidden></div><div id="instantGoldClock" class="isc-clock" hidden><div class="isc-top"><span id="instantGoldPlan"></span><b id="instantGoldRemaining" role="timer"></b></div><progress id="instantGoldBar" max="90" value="0" aria-label="Time left to planned limit"></progress><div id="instantGoldCheckpoint"></div></div><div class="isc-context" id="instantGoldContext"></div><div id="instantGoldLevels" class="isc-levels" hidden><div>Support<b id="instantGoldSupport"></b></div><div>Resistance<b id="instantGoldResistance"></b></div></div></section><p id="instantGoldDecision">Wait</p><div class="instant-readiness"><div class="instant-readiness-head"><small>Entry readiness</small><span class="instant-readiness-score" id="instantGoldScore" data-state="offline">— / 6</span></div><div class="instant-meter" id="instantGoldMeter" aria-label="Six live entry checks"></div><div class="instant-factor-grid" id="instantGoldFactorGrid"></div><div id="instantGoldWarmupArea" hidden><small id="instantGoldWarmupText"></small><progress class="instant-warmup" id="instantGoldWarmup" max="299" value="0" aria-label="Fresh quote history"></progress></div><div class="instant-timing" id="instantGoldPhase"></div><small id="instantGoldPeak">Waiting for evaluated quotes</small><div class="instant-trace" id="instantGoldTrace" role="img" aria-label="Factor count history"></div><div class="instant-trace-axis"><span>60s ago</span><span>Now</span></div></div><section style="border:1px solid var(--line);border-radius:12px;padding:14px;margin:14px 0"><strong>Daily risk · UTC</strong><p class="instant-timing" style="white-space:pre-line" id="sizeGoldBudget">Waiting for broker estimates</p></section><div class="six-result" id="instantGoldResult" hidden><b id="instantGoldOutcome"></b><p id="instantGoldReason"></p><button type="button" id="instantGoldLatest" hidden>Back to latest</button></div><p id="instantGoldFeed"></p><p id="instantGoldLearn"></p><details><summary>Entry checks explained</summary><div id="instantGoldChecks"></div></details></div><div><strong>Bitcoin · BTCUSDm</strong><section class="isc" id="instantBtcPosition" aria-label="Instant position"><div class="isc-top"><b id="instantBtcStrategy">Checking MT5</b><span id="instantBtcSide"></span></div><div id="instantBtcWhy" class="isc-why"></div><div id="instantBtcReceipt" class="isc-why" hidden></div><div id="instantBtcClock" class="isc-clock" hidden><div class="isc-top"><span id="instantBtcPlan"></span><b id="instantBtcRemaining" role="timer"></b></div><progress id="instantBtcBar" max="90" value="0" aria-label="Time left to planned limit"></progress><div id="instantBtcCheckpoint"></div></div><div class="isc-context" id="instantBtcContext"></div><div id="instantBtcLevels" class="isc-levels" hidden><div>Support<b id="instantBtcSupport"></b></div><div>Resistance<b id="instantBtcResistance"></b></div></div></section><p id="instantBtcDecision">Wait</p><div class="instant-readiness"><div class="instant-readiness-head"><small>Entry readiness</small><span class="instant-readiness-score" id="instantBtcScore" data-state="offline">— / 6</span></div><div class="instant-meter" id="instantBtcMeter" aria-label="Six live entry checks"></div><div class="instant-factor-grid" id="instantBtcFactorGrid"></div><div id="instantBtcWarmupArea" hidden><small id="instantBtcWarmupText"></small><progress class="instant-warmup" id="instantBtcWarmup" max="299" value="0" aria-label="Fresh quote history"></progress></div><div class="instant-timing" id="instantBtcPhase"></div><small id="instantBtcPeak">Waiting for evaluated quotes</small><div class="instant-trace" id="instantBtcTrace" role="img" aria-label="Factor count history"></div><div class="instant-trace-axis"><span>60s ago</span><span>Now</span></div></div><section style="border:1px solid var(--line);border-radius:12px;padding:14px;margin:14px 0"><strong>Daily risk · UTC</strong><p class="instant-timing" style="white-space:pre-line" id="sizeBTCBudget">Waiting for broker estimates</p></section><div class="six-result" id="instantBtcResult" hidden><b id="instantBtcOutcome"></b><p id="instantBtcReason"></p><button type="button" id="instantBtcLatest" hidden>Back to latest</button></div><p id="instantBtcFeed"></p><p id="instantBtcLearn"></p><details><summary>Entry checks explained</summary><div id="instantBtcChecks"></div></details></div></div><div class="si-open"><strong>Open Instant positions</strong><span id="instantGroup">—</span></div><p id="instantBrokerInventory" role="status" class="instant-timing">Waiting for matching broker inventory.</p><p id="instantBrokerReconcile" class="instant-timing"></p><div id="instantIntel"></div><section class="six-result"><h3>Predictive V3 <small>Research only</small></h3><p>Standard signals sampled at least 191 seconds apart. Each market learns separately. No orders or changes to your trading strategy.</p><div class="quote-grid"><div><strong>Gold · XAUUSDm</strong><div id="v3Gold"></div></div><div><strong>Bitcoin · BTCUSDm</strong><div id="v3Btc"></div></div></div><p class="instant-timing">Replay tests up to 14 days against a fixed 90s exit. Forward results compare original Standard and V3 on the same quotes over 30 days. Simulations include spread and 0.04R estimated costs. Adaptive TP and broker fills are excluded.</p></section><section id="predictiveReview" class="six-result"><h3>Aurum Predictive V2 <small>Research only</small></h3><p>Hourly review of saved quote paths. Each test day uses earlier dates only. No orders.</p><div class="quote-grid"><div><strong>Gold</strong><div id="predictiveGold"></div></div><div><strong>Bitcoin</strong><div id="predictiveBtc"></div></div></div><p class="instant-timing">Forward scan uses separate 90s trials with a 1R stop and 1.4R target. Simultaneous detections count once. Results by setup can overlap. R = initial risk. Pullbacks and reversal proxies use separate 90s observations without simulated stops. Estimates include spread and modeled costs.</p></section><section id="adaptiveExitPanel" class="six-result"><h3>Adaptive Exit Intelligence <small>Research only</small></h3><p>Compares Standard exits with swing-based protection, cost-aware targets and two independent exit legs using identical past entry signals. Does not change any active strategy.</p><button type="button" id="adaptiveExitRun" disabled>Run MT5 exit benchmark</button><p id="adaptiveExitStatus" role="status">Waiting for an eligible account.</p><p class="instant-timing">Seven completed UTC days; non-overlapping signal comparisons. Requires all broker engines disarmed and a flat account. No orders are placed. Results include bid/ask spread and a modeled cost allowance, not actual broker profits.</p><div class="quote-grid"><div><strong>Gold · exit comparison</strong><div id="adaptiveExitGold"></div></div><div><strong>Bitcoin · exit comparison</strong><div id="adaptiveExitBtc"></div></div></div></section><p id="instantState" role="status">Waiting for research status.</p><p id="instantFeedStatus" role="status"></p><label>Trading mode <select id="instantMode"><option value="demo">MT5 Demo</option><option value="live">MT5 Live · real money</option></select></label><label>Instant strategy<select id="instantProfile"><option value="standard">Standard</option><option value="superficial">Superficial Mode · 2m + 3m</option></select></label><label>M2 triangle entries<select id="instantTriangle"><option value="off">Off · normal entries only</option><option value="on">On · fallback</option></select></label><p id="instantTriangleNote" class="instant-timing"></p><label>Pause after losing batches<select id="instantLossBrake"><option value="off">Off</option><option value="on">30 minutes after 3 losses</option></select></label><p class="instant-timing">Counts consecutive closed batches after costs, including Chart Studio. Pauses new automatic Instant entries on that market only. Existing positions stay managed.</p><p id="instantTimedExit" class="instant-timing"></p><p id="instantProfileNote" class="instant-timing" hidden>Both rolling trends must confirm the six entry checks. The initial time limit is 90 seconds. Validated models can select 120 or 180 seconds for protected trades. Research continues while disarmed.</p><div id="instantHistoryPanel" hidden><button type="button" id="instantTrainHistory">Train from MT5 history</button><p class="instant-timing">Uses local bid and ask quotes from the past 7–30 completed UTC days. Disarm all engines and wait for positions and pending orders to clear. No orders are placed.</p><p role="status" id="instantHistoryStatus"></p><p id="instantHistoryGold"></p><p id="instantHistoryBtc"></p></div><h3>Positions per group</h3><p class="instant-timing">Each approval allows one group for that market. Fewer positions can mean larger lots per position under the same group cap.</p><div class="quote-grid"><label>Gold · XAUUSDm<select id="instantCount"><option value="1">1</option><option value="2">2</option><option value="3" selected>3</option><option value="4">4</option><option value="5">5</option><option value="6">6</option><option value="7">7</option><option value="8">8</option><option value="9">9</option><option value="10">10</option></select></label><label>Bitcoin · BTCUSDm<select id="instantBtcCount"><option value="1">1</option><option value="2">2</option><option value="3" selected>3</option><option value="4">4</option><option value="5">5</option><option value="6">6</option><option value="7">7</option><option value="8">8</option><option value="9">9</option><option value="10">10</option></select></label></div><h3>Lot sizing</h3><div class="quote-grid"><label>Sizing method<select id="instantSizing"><option value="auto">Automatic · risk sized</option><option value="fixed">Fixed lot request</option></select></label><label><span id="instantLotLabel">Optional cap per position</span><input type="number" id="instantLot" min="0.001" max="1" step="0.001" placeholder="Automatic"></label><label><span id="instantCapLabel">Total group cap (lots)</span><input type="number" id="instantGroupLots" min="0.001" max="1" step="0.001" value="0.10"></label><label id="instantAutoGroupLabel" hidden><input type="checkbox" id="instantAutoGroup"> Calculate each market’s cap from its requested lots</label><label>Daily position attempts (UTC)<input type="number" id="instantDailyLimit" min="1" max="1200" step="1" value="120"></label></div><button type="button" id="instantMatchGroup" hidden>Match shared cap to the larger group</button><p id="instantLotMath" style="white-space:pre-line" class="instant-timing" role="status"></p><h3>Risk management</h3><label>Daily loss budget · Instant Scalp only<select id="instantDailyPreset"><option value="">Standard · respect account limit</option><option value="3">3% of starting balance · elevated</option><option value="5">5% of starting balance · elevated</option></select></label><p class="instant-timing" id="instantDailyPresetInfo"></p><div class="quote-grid"><label>Group equity risk (%)<input type="number" id="instantGroupRisk" min="0.001" max="1" step="0.001" value="0.1"></label><label>Standard daily guard (%)<input type="number" id="instantDailyRisk" min="0.001" max="1" step="0.001" value="0.5"></label></div><div class="quote-grid"><label>Daily risk allocation<select id="instantShare"><option value="">Shared budget</option><option value="10">Gold 10% · Bitcoin 90%</option><option value="20">Gold 20% · Bitcoin 80%</option><option value="25">Gold 25% · Bitcoin 75%</option><option value="30">Gold 30% · Bitcoin 70%</option><option value="40">Gold 40% · Bitcoin 60%</option><option value="50">Gold 50% · Bitcoin 50%</option><option value="60">Gold 60% · Bitcoin 40%</option><option value="70">Gold 70% · Bitcoin 30%</option><option value="75">Gold 75% · Bitcoin 25%</option><option value="80">Gold 80% · Bitcoin 20%</option><option value="90">Gold 90% · Bitcoin 10%</option></select></label><label class="check"><input type="checkbox" id="instantReduce">Allow smaller groups at minimum lots</label></div><p class="instant-timing">A split limits each market to its share of the daily guard. Net losses on that symbol include manual trades. Smaller groups use one approval and never increase lots per position.</p><h3>After a group closes</h3><div class="quote-grid"><label>Gold re-entry cooldown<select id="instantGoldPause"><option value="5">5 seconds · default</option><option value="30">30 seconds</option><option value="60">1 minute</option><option value="180">3 minutes</option><option value="300">5 minutes</option></select></label><label>Bitcoin re-entry cooldown<select id="instantBitcoinPause"><option value="5">5 seconds · default</option><option value="30">30 seconds</option><option value="60">1 minute</option><option value="180">3 minutes</option><option value="300">5 minutes</option></select></label></div><p class="instant-timing">Each market waits independently after its last verified close. A fresh setup and an available approval are still required.</p><p id="instantRiskPolicy" class="instant-timing"></p><p class="instant-timing">Both markets share the account loss guard and attempt budget. Broker limits and lot increments may reduce or block a request. Settings save per eligible account; changes never reset used attempts. Disarm Instant to edit.</p><button type="button" id="instantSave" disabled>Save settings</button><div class="quote-grid"><div><strong>Gold · sizing preview</strong><p id="sizeGold">Waiting for MT5</p><p id="sizeGoldRisk"></p><p id="sizeGoldReason"></p></div><div><strong>Bitcoin · sizing preview</strong><p id="sizeBTC">Waiting for MT5</p><p id="sizeBTCRisk"></p><p id="sizeBTCReason"></p></div></div><p id="sizeNote" class="instant-timing" role="status"></p><section class="six-result"><label>Trade plan · this session<select id="instantAdaptive"><option value="off">Original exits</option><option value="on">Adaptive TP · 1.5R / 2R</option><option id="instantZonesOption" value="zones">Adaptive zones · Standard</option></select></label><p>Adaptive TP can extend protected trades to 5 minutes. Adaptive zones keeps ordinary signals and adds confirmed discount buys and premium sells in 5m, 15m or 1h ranges. The 20s move must cover 1.2× (spread + 0.04R). Quick trades target 1R at or past the 5m extreme and 1.25R inside it, before costs at the worst allowed fill. Auto lots respect the stop risk and lot caps. Their trailing stop follows the live spread from +0.18R and tightens at +0.50R. From 60s they close if down more than 0.5R. Protected trades can run for 8 minutes, 30 minutes or 3 hours depending on structure and room, targeting 1.5–5R. One group per market. Experimental · select before arming.</p><p class="quote-status">Adaptive zones lost 306.72R over 1,586 simulated batches in the Dec 23–26, 2026 replay despite 53.66% wins. The same dates were used for tuning. R measures initial stop risk.</p></section><section id="instantBatchReview" class="six-result"><b>Batches by market</b><p>One batch uses your positions per group setting. Both markets can trade together. Partial fills count once. Attempts and daily risk are shared.</p><div class="quote-grid"><div><label>Gold · batches<select id="batchXAUUSDm"><option>1</option><option>5</option><option>10</option></select></label><p id="remainingXAUUSDm" role="status"></p><button type="button" id="approveXAUUSDm" hidden disabled>Approve Gold</button><button type="button" id="pauseXAUUSDm" hidden disabled>Pause Gold</button></div><div><label>Bitcoin · batches<select id="batchBTCUSDm"><option>1</option><option>5</option><option>10</option></select></label><p id="remainingBTCUSDm" role="status"></p><button type="button" id="approveBTCUSDm" hidden disabled>Approve Bitcoin</button><button type="button" id="pauseBTCUSDm" hidden disabled>Pause Bitcoin</button></div></div><button type="button" id="instantEndSession" hidden>Stop Instant · both markets</button></section><button type="button" id="instantDemo" disabled>Checking account…</button><button type="button" id="instantManage" hidden>Resume real exit management only</button><p id="instantDemoStatus" role="status">Checking account…</p><p id="instantStopReason" role="status"></p><p id="instantRecovery" role="status"></p><p id="instantLastWait"></p><p id="instantNextGate" class="instant-timing">No fixed trade time; entry checks can change with every tick.</p><h3>MT5 broker performance <small>Last 90 days</small></h3><p id="instantPerfStatus" role="status">Waiting for matching account history.</p><div class="quote-grid"><div><strong>Gold · XAUUSDm</strong><div id="instantGoldPerf"></div></div><div><strong>Bitcoin · BTCUSDm</strong><div id="instantBtcPerf"></div></div></div><div class="quote-grid"><div><strong>Shared attempts · last 60s</strong><p id="instantRate">—</p></div><div><strong>Shared daily attempts</strong><p id="instantBudget">—</p></div></div><details><summary>Learning and entry attempts</summary><p id="instantEvidence"></p><p id="instantStats"></p><div id="instantHistory"></div></details>';
instantPanel.querySelector('#instantIntel').innerHTML=`
  <div class="si-head"><h3>Superficial Intelligence</h3><span id="intelProfile"></span></div>
  <p id="intelReview"></p><p id="intelStorage" role="status"></p>
  <div class="quote-grid">${[['Gold','Gold'],['Btc','Bitcoin']].map(([id,label])=>`
    <div class="si-market">
      <strong>${label}</strong>
      <div class="si-count"><span>Evidence</span><b id="intel${id}Pct"></b></div>
      <progress max="100" value="0" id="intel${id}Progress" aria-label="${label} evidence minimum"></progress>
      <p id="intel${id}Evidence"></p>
      <div class="si-windows">${[2,3].map(n=>`<div><b>${n} min</b><span id="intel${id}Trend${n}"></span><small id="intel${id}Model${n}"></small></div>`).join('')}</div>
      <p id="intel${id}Entry"></p>
      <b id="intel${id}Plan"></b>
      <p id="intel${id}Skip"></p>
      <details id="intel${id}Details"><summary id="intel${id}Summary">6/6 history</summary>
        <button type="button" id="intel${id}Older" hidden>Older decisions</button>
        <button type="button" id="intel${id}Latest" hidden>Most recent</button>
        <small id="intel${id}Page"></small>
        <ol id="intel${id}Rows" aria-label="${label} signal decisions"></ol>
      </details>
    </div>`).join('')}
  </div>
  <small>Select a green bar to inspect its decision. Evidence is the minimum sample for review. Each longer hold must also pass validation. Hold times are maximums. History shows 180 signals per page. Armed decisions are saved on this computer.</small>`;
let instantPending=false,instantLoading=false,instantCurrent=false,instantData=null,instantLast=0,instantGeneration=0;
let sizingRevision=0,sizingTimer,instantDraftDirty=false;
let sizingKey='',sizingRequest=null,sizingHistory={},instantInventoryHistory=null;
function instantControlReady(){
  return Boolean(premiumControlReady()&&feedFresh()&&liveData?.premium_tools===true);
}
function sizingForm(){
  const raw=$('instantLot').value.trim(),count=Number($('instantCount').value),sizing=$('instantSizing').value;
  const btc_count=Number($('instantBtcCount').value);
  const max_lot=raw===''?null:Number(raw),auto_group=sizing==='fixed'&&Boolean($('instantAutoGroup').checked);
  const group_lots=auto_group&&max_lot>0?Math.min(instantData?.demo?.max_group_lots??1,Number((Math.max(count,btc_count)*max_lot).toFixed(8))):Number($('instantGroupLots').value);
  return {account:instantData?.demo?.account,count,btc_count,group_lots,sizing,auto_group,
    demo_budget:Number($('instantDailyPreset').value)||null,gold_pause:Number($('instantGoldPause').value||5),btc_pause:Number($('instantBitcoinPause').value||5),
    gold_share:Number($('instantShare').value)||null,auto_reduce:Boolean($('instantReduce').checked),
    loss_brake:$('instantLossBrake').value==='on',triangle:$('instantTriangle').value==='on',profile:$('instantProfile').value,day_limit:Number($('instantDailyLimit').value),
    group_risk_percent:Number($('instantGroupRisk').value),daily_risk_percent:Number($('instantDailyRisk').value),max_lot};
}
function sizingError(o){
  if(!o.account)return 'Waiting for an eligible account.';
  const d=instantData?.demo||{};
  const groupMax=d.max_group_lots??1,positionMax=d.max_position_lots??1,dayMax=d.max_day_limit??1200;
  if([o.count,o.btc_count].some(n=>!Number.isInteger(n)||n<1||n>10))return 'Select 1 to 10 positions per market.';
  if(o.loss_brake&&d.loss_brake==null)return 'Update the host before enabling the loss pause.';
  if((o.gold_share!=null||o.auto_reduce)&&d.auto_reduce==null)return 'Update the host before enabling risk allocation or smaller groups.';
  if(o.btc_count!==o.count&&d.btc_count==null)return 'Update the host before using different group sizes.';
  if(!(o.group_lots>0&&o.group_lots<=groupMax))return 'Enter a total group cap above 0 and at most '+groupMax.toFixed(2)+' lot.';
  if((o.sizing==='fixed'||o.max_lot!==null)&&!(o.max_lot>0&&o.max_lot<=positionMax))return 'Enter a position size above 0 and at most '+positionMax.toFixed(2)+' lots.';
  if(!Number.isInteger(o.day_limit)||o.day_limit<1||o.day_limit>dayMax)return 'Enter a whole daily attempt limit from 1 to '+dayMax+'.';
  if((o.demo_budget||o.gold_pause!==5||o.btc_pause!==5)&&!d.demo_presets)return 'Update the host to use demo presets and cooldowns.';
  if(d.real_account&&!d.fixed_usd&&o.group_risk_percent>d.live_group_limit)return 'Real group risk cannot exceed '+d.live_group_limit+'% per group.';
  const riskMax=d.max_risk_percent??1;
  if(!(o.group_risk_percent>0&&o.group_risk_percent<=riskMax))return 'Group equity risk must be above zero and at most '+riskMax+'%.';
  if(!(o.daily_risk_percent>0&&o.daily_risk_percent<=riskMax))return 'Daily realized loss guard must be above zero and at most '+riskMax+'%.';
  return '';
}
function clearSizeDetails(){
  for(const id of ['sizeGold','sizeBTC']){
    setText(id+'Budget','Waiting for broker estimates');setText(id+'Risk','');setText(id+'Reason','');
  }
}
function sizingMoney(value,currency){
  return Number.isFinite(value)?Number(value).toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2})+(currency?' '+currency:' account currency units'):'—';
}
function drawSizeResult(id,r,o,historical=null){
  const cash=n=>sizingMoney(n,r?.currency);
  const count=r?.approved_count??o.count;
  const adaptive=r?.fixed_usd?.adaptive_sl&&r.requested_stop_loss>r.group_risk_budget;
  const status=count===0?(adaptive?'Original stop over budget · swing check at entry':'Blocked'):count<o.count?'Reduced to '+count:'Full group fits';
  setText(id+'Budget',r?.affordable==null?'Waiting for broker estimates':[
    r.allocation==null?'Shared budget':'Market remaining '+cash(r.market_remaining)+' of '+cash(r.allocation),
    'Daily budget '+cash(r.daily_allowance)+' · Remaining '+cash(r.daily_remaining),
    'Realized today '+cash(r.day_net)+' · Reserved '+cash(r.reserved_risk),
    'Minimum risk for '+o.count+' × '+r.minimum+' lots · '+cash(r.required_minimum),
    'Affordable at minimum lots · '+r.affordable+' / '+o.count,
    (instantDraftDirty?'Draft sizing · ':'Sizing estimate · ')+status+(count===0?' · '+r.reason:'')
  ].join('\n'));
  if(!r){
    setText(id,'Current estimate unavailable'+(historical?' · Last verified: '+historical.volume+' each / '+historical.total+' total lots (historical)':''));
    setText(id+'Risk',historical?'Historical planned group stop loss: '+sizingMoney(historical.estimated_stop_loss,historical.currency)+' · Not a current approval.':'Waiting for fresh broker inputs.');
    setText(id+'Reason',historical?'Previous limiting rule: '+historical.reason:'No current broker sizing result.');
    return;
  }
  const lots=n=>Number(n.toFixed(8));
  const requested=r.requested_each==null?'Automatic sizing':'Requested: '+lots(r.requested_each)+' × '+o.count+' = '+lots(r.requested_total)+' lots';
  const approved=r.volume==null?'Ceiling only: '+lots(r.ceiling)+' each · fresh quote history needed':
    r.volume===0?(adaptive?'Original SL exceeds batch limit':'Entry blocked · 0 lots'):'Estimated approval: '+lots(r.volume)+' × '+count+' = '+lots(r.total)+' lots';
  const old=r.volume==null&&historical;
  setText(id,requested+' · '+approved+(old?' · Last verified: '+old.volume+' each / '+old.total+' total lots (historical)':''));
  setText(id+'Reason','Limiting rule: '+r.reason);
  setText(id+'Risk',r.volume==null?(old?'Historical planned group stop loss: '+sizingMoney(old.estimated_stop_loss,old.currency)+' · Not a current approval.':'Stop-loss estimate unavailable without a fresh broker sample.'):
    'Planned group stop loss: '+sizingMoney(r.estimated_stop_loss,r.currency)+
    (Number.isFinite(r.requested_stop_loss)?' · Requested-size stop loss: '+sizingMoney(r.requested_stop_loss,r.currency):'')+
    ' · Group risk budget: '+sizingMoney(r.group_risk_budget,r.currency)+' · Remaining daily budget: '+sizingMoney(r.daily_remaining,r.currency)+
    (r.budget_scope?' · Instant remaining '+sizingMoney(r.bot_remaining,r.currency)+' · Account remaining '+sizingMoney(r.account_remaining,r.currency):''));
}
function sizingIdentity(o){
  return JSON.stringify([o,instantData?.demo?.account_daily_limit,instantData?.demo?.fixed_usd]);
}
function invalidateSizing(clearHistory=false){
  clearTimeout(sizingTimer);sizingTimer=null;sizingRequest=null;sizingRevision++;
  if(clearHistory){sizingKey='';sizingHistory={};}
}
function marketSizing(o,symbol){
  const count=symbol==='BTCUSDm'?o.btc_count:o.count;
  const cap=o.auto_group?Math.min(o.group_lots,Number((count*o.max_lot).toFixed(8))):o.group_lots;
  return {...o,count,group_lots:cap};
}
function delayedSizing(){
  const o=sizingForm(),same=sizingIdentity(o)===sizingKey;
  for(const [id,symbol] of [['sizeGold','XAUUSDm'],['sizeBTC','BTCUSDm']]){
    setText(id+'Budget','Waiting for broker estimates');
    const prior=same?sizingHistory[symbol]:null;
    if(prior)drawSizeResult(id,null,marketSizing(o,symbol),prior);
    else{setText(id,'Waiting for fresh broker inputs');setText(id+'Risk','');setText(id+'Reason','');}
  }
}
function previewLots(changed=false){
  const o=sizingForm(),error=sizingError(o),key=sizingIdentity(o);
  const newKey=key!==sizingKey;
  if(newKey){invalidateSizing(true);sizingKey=key;}
  const revision=sizingRevision;
  $('instantLotLabel').textContent=o.sizing==='fixed'?'Requested lots per position':'Optional cap per position';
  setText('instantCapLabel',o.auto_group?'Largest calculated cap (lots)':'Cap per group (lots)');
  if(o.auto_group&&o.max_lot>0)$('instantGroupLots').value=String(o.group_lots);
  $('instantAutoGroupLabel').hidden=o.sizing!=='fixed';
  $('instantGroupLots').disabled=o.auto_group||instantPending||Boolean(instantData?.demo?.armed);
  if(error){
    clearSizeDetails();
    for(const id of ['sizeGold','sizeBTC'])setText(id,'—');
  }else if(!instantControlReady())delayedSizing();
  else if(newKey){
    clearSizeDetails();
    for(const id of ['sizeGold','sizeBTC'])setText(id,'Calculating…');
  }
  const fmt=n=>Number(n.toFixed(8));
  const math=(name,{count,group_lots})=>name+' · '+(o.sizing==='fixed'?'Requested '+fmt(o.max_lot)+' × '+count+' = '+fmt(o.max_lot*count)+' total lots. ':'')+
    'Group cap: '+fmt(group_lots)+' / '+count+' = '+fmt(group_lots/count)+' lots per position before risk checks.'+
    (o.max_lot>group_lots/count+1e-9?' Request exceeds the group ceiling.':'');
  setText('instantLotMath',error?'':math('Gold',marketSizing(o,'XAUUSDm'))+'\n'+math('Bitcoin',marketSizing(o,'BTCUSDm')));
  const accountDaily=instantData?.demo?.account_daily_limit;
  const effective=o.demo_budget??(Number.isFinite(accountDaily)?Math.min(accountDaily,o.daily_risk_percent):o.daily_risk_percent);
  $('instantDailyRisk').disabled=!!instantData?.demo?.fixed_usd||!!o.demo_budget||instantPending||Boolean(instantData?.demo?.armed);
  setText('instantDailyPresetInfo',o.demo_budget?'Elevated risk · '+o.demo_budget+'% replaces the standard account limit for Instant Scalp only. All account results count. Larger losses are possible.':'The lower of your standard daily guard and account limit applies. The day starts at 00:00 UTC.');
  setText('instantRiskPolicy',error?'':'Group: '+o.group_risk_percent+'% of equity. Effective daily guard: '+effective+'%'+
    (effective<o.daily_risk_percent?' (limited by the account setting).':'.')+
    ' Estimates include allowed price deviation; actual stop losses can exceed estimates due to gaps, slippage and costs.');
  if(instantData?.demo?.fixed_usd){
    setText('instantDailyPresetInfo','Edit fixed lots and USD limits in Settings → Risk limits.');
    setText('instantRiskPolicy',usdSummary(instantData.demo.fixed_usd));
  }
  setText('sizeNote',error||(instantData?.demo?.fixed_usd?.adaptive_sl?
    'Preview uses the original stop. Adaptive SL checks the latest swing when a signal qualifies.':
    'Estimated volume uses fresh broker stop distances and account risk; actual volume is recalculated at entry.'));
  const match=$('instantMatchGroup');
  match.hidden=o.sizing!=='fixed'||o.max_lot===null||o.auto_group;
  match.disabled=instantPending||Boolean(instantData?.demo?.armed)||!(o.max_lot>0&&Math.max(o.count,o.btc_count)*o.max_lot<=(instantData?.demo?.max_group_lots??1)+1e-9);
  if(error||location.hash!=='#instant'||!instantControlReady()||sizingTimer!=null||sizingRequest)return;
  sizingTimer=setTimeout(async()=>{
    sizingTimer=null;
    if(revision!==sizingRevision||!instantControlReady())return;
    const request={key,revision};sizingRequest=request;
    const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),5000);
    try{
      const result=await api('instant-size',o,controller.signal);
      if(revision!==sizingRevision||!instantControlReady()||sizingRequest!==request)return;
      for(const [id,symbol] of [['sizeGold','XAUUSDm'],['sizeBTC','BTCUSDm']]){
        const item=result[symbol];if(item?.volume!=null)sizingHistory[symbol]=item;
        drawSizeResult(id,item,marketSizing(o,symbol),sizingHistory[symbol]);
      }
    }catch(err){
      if(revision!==sizingRevision||sizingRequest!==request)return;
      delayedSizing();setText('sizeNote','Sizing update delayed · '+err.message);
    }finally{clearTimeout(timeout);if(sizingRequest===request)sizingRequest=null;}
  },changed||newKey?220:0);
}
instantPanel.querySelector('#instantLossBrake').addEventListener('change',()=>{
  instantDraftDirty=true;drawInstantMode();
});
instantPanel.querySelector('#instantTriangle').addEventListener('change',()=>{
  instantDraftDirty=true;drawInstantMode();
});
instantPanel.querySelector('#instantProfile').addEventListener('change',()=>{
  instantDraftDirty=true;
  $('instantProfileNote').hidden=$('instantProfile').value!=='superficial';
  if(instantData&&instantCurrent)drawInstant(instantData);
});
for(const id of ['instantDailyPreset','instantGoldPause','instantBitcoinPause','instantShare','instantReduce','instantCount','instantBtcCount','instantSizing','instantLot','instantGroupLots','instantDailyLimit','instantAutoGroup','instantGroupRisk','instantDailyRisk']){
  instantPanel.querySelector('#'+id).addEventListener('input',()=>{
    if(id==='instantSizing')$('instantAutoGroup').checked=$('instantSizing').value==='fixed';
    instantDraftDirty=true;previewLots(true);
  });
}
instantPanel.querySelector('#instantMatchGroup').onclick=()=>{
  const o=sizingForm(),total=Number((Math.max(o.count,o.btc_count)*o.max_lot).toFixed(8));
  if(o.sizing!=='fixed'||!o.max_lot||total>(instantData?.demo?.max_group_lots??1)+1e-9)return;
  $('instantGroupLots').value=String(total);instantDraftDirty=true;previewLots(true);
};
function v3Lines(v,account,symbol,now){
  if(!account||!v||v.account!==account)return ['Waiting for matching quote history'];
  if(v.error)return ['V3 review unavailable · retrying automatically'];
  if(v.symbol!==symbol||!v.replay)return ['Waiting for matching market'];
  const r=v.replay,f=v.forward,d=v.current;
  const lines=[(v.trained?'Model ready for research':'Learning · need 120 paths across 3 UTC days')+' · '+r.paths+' paths over '+r.days+' days'];
  if(!Number.isFinite(now-v.stamp)||now-v.stamp>3||now<v.stamp)lines.push('Saved results · waiting for fresh quotes');
  else if(d)lines.push((d.side===1?'Buy':'Sell')+' · '+d.regime+' · '+(d.take?'Shadow pick · '+d.hold+'s':'Pass')+' · '+d.reason+
    (Number.isFinite(d.expected)?' · estimated '+d.expected.toFixed(2)+'R from '+d.samples+' paths':''));
  else lines.push(v.tracking?'Tracking a paired outcome':'Waiting for a Standard signal');
  const metric=(label,m)=>label+' · '+m.count+' paths · '+m.net_r.toFixed(2)+'R';
  function comparison(title,c,baseline){
    lines.push(title+' · '+c.v3.count+' selected from '+c.baseline.count);
    if(!c.baseline.count)return;
    lines.push(metric(baseline,c.baseline));
    if(c.v3.count){
      const m=c.v3;
      lines.push(metric('V3',m)+' · '+(100*m.wins/m.count).toFixed(1)+'% positive',
        metric('Baseline on V3 picks',c.matched),metric('V3 with extra 0.05R cost',c.stress),
        'Mean '+m.mean_r.toFixed(3)+'R · drawdown '+m.drawdown_r.toFixed(2)+'R · profit factor '+(m.profit_factor??'—'));
      for(const [name,val] of Object.entries(c.regimes))lines.push(metric(name,val));
    }
    for(const [why,n] of Object.entries(c.skips))lines.push('Passed over '+n+' · '+why);
  }
  comparison('Forward comparison',f,'Standard');
  if(f.baseline.count)lines.push('Mean path high / low · '+f.best.toFixed(2)+'R / '+f.worst.toFixed(2)+'R');
  comparison('Replay · '+r.test_days+' test days',r,'90s baseline');
  if(symbol==='BTCUSDm'&&r.btc){
    lines.push('BTC session filter · research only · no orders',
      'Four-hour UTC windows · excludes elevated spreads · needs 25 paths over 3 days per window');
    if(d?.btc&&now>=v.stamp&&now-v.stamp<=3)lines.push('Current filter · '+d.btc.reason);
    for(const [title,b] of [['Replay · 90s',r.btc],['Forward · Standard exits',f.btc]]){
      if(!b)continue;
      lines.push(title+' · kept '+b.selected.count+' of '+b.all.count+' signals');
      if(b.all.count)lines.push(metric('Unfiltered',b.all)+' · drawdown '+b.all.drawdown_r.toFixed(2)+'R');
      if(b.selected.count)lines.push(metric('Filtered',b.selected)+' · drawdown '+b.selected.drawdown_r.toFixed(2)+'R',
        metric('Filtered with extra 0.05R cost',b.stress));
    }
  }
  return lines;
}
function drawInstantMode(){
  const data=instantData||{};
  const demo=data.demo||{};
  const local=(['127.0.0.1','localhost'].includes(location.hostname)||globalThis.aurumPrivateControls===true);
  const current=instantControlReady();
  const ready=current&&instantCurrent&&Boolean(expectedAccount)&&demo.account===expectedAccount.server+':'+expectedAccount.account;
  const mode=$('instantMode');
  const real=connectedType(botRuntime)==='real'&&demo.real_account;
  const locked=!real&&connectedType(botRuntime)!=='demo';
  mode.value=real?'live':locked?'':'demo';
  mode.disabled=true;
  if(real)$('instantDailyPreset').value='';
  $('instantManage').hidden=!real||demo.armed||demo.real_exits||!(demo.receipt_blocked||demo.timing?.outstanding);
  $('instantManage').disabled=!ready||!local||instantPending;
  $('instantLossBrake').disabled=$('instantTriangle').disabled=$('instantProfile').disabled=$('instantCount').disabled=$('instantBtcCount').disabled=instantPending||locked||Boolean(demo.armed);
  const sizingDisabled=instantPending||locked||Boolean(demo.armed);
  $('instantSizing').disabled=$('instantLot').disabled=$('instantDailyLimit').disabled=sizingDisabled;
  $('instantDailyPreset').disabled=$('instantGoldPause').disabled=$('instantBitcoinPause').disabled=$('instantShare').disabled=$('instantReduce').disabled=$('instantAutoGroup').disabled=$('instantGroupRisk').disabled=sizingDisabled;
  if(real)$('instantDailyPreset').disabled=true;
  $('instantDailyRisk').disabled=sizingDisabled||!!$('instantDailyPreset').value;
  for(const id of ['instantReduce','instantDailyRisk','instantGroupRisk','instantDailyPreset']){
    const label=$(id).closest?.('label');
    if(label)label.hidden=Boolean(demo.fixed_usd);
  }
  if(demo.fixed_usd){
    for(const id of ['instantSizing','instantLot','instantReduce','instantDailyRisk','instantGroupRisk'])$(id).disabled=true;
  }
  $('instantGroupLots').disabled=sizingDisabled||sizingForm().auto_group;
  $('instantMatchGroup').disabled=instantPending||locked||Boolean(demo.armed)||!sizingForm().max_lot||Math.max(sizingForm().count,sizingForm().btc_count)*sizingForm().max_lot>(demo.max_group_lots??1)+1e-9;
  $('instantSave').disabled=instantPending||locked||Boolean(demo.armed)||!local||!ready;
  setText('instantTriangleNote',$('instantTriangle').value==='on'?
    (demo.armed&&demo.triangle_status||'Experimental · Normal signals take priority. Closed 2m triangle rejections use the selected exit plan and the same risk limits.'):'');
  const exits=(demo.recent||[]).flatMap(r=>r.timed_exits||[]).sort((a,b)=>b.time-a.time);
  const lastExit=exits[0];
  setText('instantTimedExit',lastExit?'Last automatic time exit · '+stamp(lastExit.time)+' · '+lastExit.symbol+' · '+lastExit.seconds+'s held · '+lastExit.reason:'');
  const history=data.history_training||{};
  $('instantHistoryPanel').hidden=real||$('instantProfile').value!=='superficial'||locked;
  $('instantTrainHistory').disabled=instantPending||locked||!local||!ready||Boolean(demo.armed||history.busy||demo.receipt_blocked||demo.legacy_pending);
  setText('instantHistoryStatus',history.busy&&!['queued','running'].includes(history.status)?'Wait for the current training run to finish.':
    (history.restored?'Saved review · '+stamp(history.finished_at)+' · ':'')+(history.message||'Each market needs 240 qualifying comparisons across at least three UTC dates. Older quotes count.'));
  for(const [symbol,label] of [['XAUUSDm','Gold'],['BTCUSDm','Btc']]){
    const r=history.results?.[symbol];
    const limit=r?.validated?.medium?(r.validated.long?180:120):90;
    const detail=!r?'':!r.ticks?'No usable MT5 ticks returned. Check symbol history and retry.':
      r.added+' new · '+r.eligible+' eligible across '+r.days+' UTC days · '+(r.validated.entry?'entry model validated':'entry model inactive')+' · '+limit+'s maximum hold';
    setText('instantHistory'+label,r?symbol+' · '+detail+(r.failed_hours?' · '+r.failed_hours+' hourly requests failed':''):'');
  }
  for(const [symbol,id] of [['XAUUSDm','v3Gold'],['BTCUSDm','v3Btc']]){
    if(!$(id))continue;
    const v=ready?data.markets?.[symbol]?.v3:null;
    updateParagraphs($(id),v3Lines(v,demo.account,symbol,liveClock()));
  }
  if($('predictiveReview')){
    for(const [symbol,id] of [['XAUUSDm','predictiveGold'],['BTCUSDm','predictiveBtc']]){
      const r=ready?data.markets?.[symbol]?.predictive:null;
      const lines=[r?.status||'Waiting for matching history'];
      const metric=(label,m)=>m?.count?label+' · '+m.count+' setups · '+m.net_r.toFixed(2)+'R':label+' · No qualifying setups';
      if(r?.standard){
        lines.push(r.observations+' paths · '+r.test_days+' test days',metric('90s baseline',r.standard),metric('Superficial replay',r.superficial),metric('Predictive',r.predictive));
        if(r.predictive.count)lines.push(metric('Same entries at 90s',r.matched),metric('Extra 0.05R cost',r.stress));
        for(const [label,value] of Object.entries(r.alternatives||{}))lines.push(metric(label,value));
        if(r.current)lines.push(r.current.regime+' · '+(r.current.take?'Shadow candidate':'Pass')+' · '+r.current.hold+'s · estimated '+r.current.net_r.toFixed(2)+'R');
      }
      const scan=ready?data.markets?.[symbol]?.opportunities:null;
      if(scan&&scan.account===demo.account){
        lines.push(!scan.warm?'Collecting three minutes of quotes':
          scan.events+' opportunities this session · '+scan.selected+' shadow picks · '+
          (scan.per_hour==null?'rate after 30 min':scan.per_hour+' per active hour'));
        if(scan.latest.length&&Math.abs(Date.now()/1000-scan.stamp)<10)lines.push('Detected · '+scan.latest.join(', '));
        if(scan.picks?.count)lines.push('30-day shadow results · '+scan.picks.wins+'/'+scan.picks.count+' won · '+scan.picks.net.toFixed(2)+'R');
        for(const name of scan.names){
          const v=scan.summary[name];
          lines.push(name+' · '+(v?v.count+' paths · '+v.net.toFixed(2)+'R · '+(v.eligible?'shadow eligible':'observing'):'collecting'));
        }
      }else lines.push('Forward scan waiting for fresh quotes');
      updateParagraphs($(id),lines);
    }
  }
  const adaptive=data.adaptive_exit_review||{};
  if($('adaptiveExitRun')){
    const exposure=demo.exposure;
    const matching=ready&&demo.account===expectedAccount?.server+':'+expectedAccount?.account;
    $('adaptiveExitRun').disabled=real||instantPending||locked||!local||!matching||Boolean(demo.armed||history.busy||adaptive.busy||demo.receipt_blocked||demo.legacy_pending||!exposure||exposure.positions||exposure.orders);
    setText('adaptiveExitStatus',!matching?'Waiting for an eligible account.':
      adaptive.busy&&!['queued','running'].includes(adaptive.status)?'Another research run is active.':
      (adaptive.restored?'Saved benchmark · '+stamp(adaptive.finished_at)+' · ':'')+(adaptive.message||'Ready to compare historical exit methods. Standard remains unchanged.'));
    const rr=v=>Number.isFinite(v)?(v>=0?'+':'')+v.toFixed(2)+'R':'—';
    for(const [symbol,id] of [['XAUUSDm','adaptiveExitGold'],['BTCUSDm','adaptiveExitBtc']]){
      const r=matching?adaptive.results?.[symbol]:null;
      const rows=!r?['No benchmark results yet.']:[
        r.validation+' · '+r.signals+' comparisons across '+r.days+' UTC days',
        'Held-out signals: '+r.holdout_signals+' · '+r.holdout_accepted+' adaptive entries',
        'Standard net: '+rr(r.baseline?.net_r)+' · mean '+rr(r.baseline?.mean_r)+' per signal',
        'Adaptive net: '+rr(r.adaptive?.net_r)+' · mean '+rr(r.adaptive?.mean_r)+' per signal',
        'Drawdown: Standard '+rr(r.baseline?.drawdown_r)+' · Adaptive '+rr(r.adaptive?.drawdown_r),
        'Matched entries only: Standard '+rr(r.matched_baseline?.net_r)+' · Adaptive '+rr(r.matched_adaptive?.net_r),
        'Equal-volume adaptive net: '+rr(r.same_volume?.net_r),
        r.ticks.toLocaleString()+' historical ticks · '+r.incomplete+' incomplete comparisons excluded · '+r.failed_hours+' failed hourly requests',
        'Historical entry models available on '+r.entry_model_days+' / '+r.days_scanned+' requested days. Other days use unchanged six-factor rules.'
      ];
      updateParagraphs($(id),rows);
    }
  }
  const btn=$('instantDemo');
  const daily=ready?demo.daily_guard:null;
  setText('instantDailyLedger',daily?.unverified?daily.reason:daily?.account_cap?
    `Instant today · Net ${daily.instant.toFixed(2)} · ${daily.remaining.toFixed(2)} of ${daily.allowance.toFixed(2)} ${daily.currency} left · Account safety ${daily.account_cap}% · ${daily.account_remaining.toFixed(2)} left including manual trades · Before open risk · UTC`:daily?
    `Account today (${daily.currency}, UTC) · Manual ${daily.manual.toFixed(2)} · Instant ${daily.instant.toFixed(2)} · Other ${daily.other.toFixed(2)} · Net ${daily.net.toFixed(2)} · ${daily.remaining.toFixed(2)} remaining before open risk · Saved limit ${daily.allowance.toFixed(2)} ${daily.percent==null?'USD':'('+daily.percent+'%)'}`:'');
  const armBlock=instantPending?'Request in progress.':locked?'Verify MT5 account.':
    demo.receipt_blocked?(demo.receipt_reason||'Waiting for broker receipt verification.'):
    demo.legacy_pending?'Verifying earlier MT5 history.':demo.conflict||(
    history.busy?'History review in progress.':!local?'Use the private HTTPS link or host dashboard.':
    !ready?'Waiting for matching account and feed.':daily?.blocked?daily.reason:data.batch||data.enabled?'Pause paper trading first.':
    !data.model?'Waiting for research data.':'');
  btn.disabled=instantPending||(!demo.armed&&(locked||Boolean(armBlock)));
  $('instantBatchReview').hidden=locked;
  $('instantAdaptive').disabled=instantPending||locked||Boolean(demo.armed);
  if(demo.armed)$('instantAdaptive').value=demo.zones?'zones':demo.adaptive?'on':'off';
  const zoneOption=$('instantZonesOption');
  zoneOption.disabled=locked||$('instantProfile').value!=='standard';
  if(zoneOption.disabled&&!demo.armed&&$('instantAdaptive').value==='zones')$('instantAdaptive').value='off';
  for(const symbol of ['XAUUSDm','BTCUSDm']){
    const lane=demo.batch_markets?.[symbol],select=$('batch'+symbol),approve=$('approve'+symbol);
    const waiting=demo.armed&&lane?.phase==='awaiting_approval';
    select.disabled=instantPending||!local||locked||(demo.armed&&!waiting);
    if(demo.armed&&!waiting)select.value='1';
    const pause=$('pause'+symbol);
    pause.hidden=!demo.armed||!lane?.remaining;
    pause.disabled=instantPending||!local||!lane?.token;
    approve.hidden=!waiting;
    approve.disabled=instantPending||!waiting||!local||!ready||history.busy||!!demo.conflict||!!demo.receipt_blocked;
    setText('remaining'+symbol,!demo.armed?'Confirm when arming.':!lane?'Checking approvals…':
      lane.remaining+' remaining · '+(demo.closing_markets?.includes(symbol)?'Verifying MT5 closure':waiting?'Approval needed':lane.phase==='managing'?'Managing '+lane.sent+' / '+lane.count+' positions':'Waiting for signal'));
  }
  $('instantEndSession').hidden=!demo.armed;
  $('instantEndSession').disabled=instantPending;
  btn.textContent=demo.armed?'Stop Instant entries':locked?'Verify MT5 account':ready?(real?'Review real Instant':'Arm MT5 Demo'):'Checking status…';
  const host=demo.host_started_at?' · Host started '+stamp(demo.host_started_at):'';
  const stopped=demo.stop_reason?'Last automatic stop · '+stamp(demo.stopped_at)+' · '+demo.stop_reason:'';
  const lanes=Object.values(demo.batch_markets||{});
  const phase=lanes.length&&lanes.every(x=>x.phase==='awaiting_approval')?' · Waiting for batch approval':'';
  const gate=!demo.armed&&armBlock?' · Cannot arm · '+armBlock:
    demo.armed&&demo.receipt_blocked?' · Both markets waiting · '+armBlock:'';
  setText('instantHostStatus',(!ready?'Checking host status…':demo.armed?(real?'REAL MONEY armed':'Demo armed')+phase:'Disarmed')+
    gate+(stopped?' · '+stopped:'')+host);
  setText('instantDemoStatus',locked?(data.live?.reason||'Verify MT5 account.'):
    (demo.conflict&&!demo.armed?demo.conflict:demo.message||'Entries off.')+(!local?' · Use the private HTTPS link with the host owner’s Tailscale account.':''));
  setText('instantRecovery',demo.receipt_wait?(demo.armed?'Receipt verification · ':'Unresolved receipt · ')+instantDuration(demo.receipt_wait.seconds)+' / '+instantDuration(demo.receipt_wait.limit)+' · '+demo.receipt_wait.reason:demo.legacy_pending?(demo.legacy_pending+' legacy group(s) · '+(demo.legacy_recovery?.message||'Checking matching MT5 history automatically.')):(demo.legacy_recovery?.status==='complete'?demo.legacy_recovery.message:''));
  setText('instantStopReason',demo.stop_reason?'Last automatic stop · '+stamp(demo.stopped_at)+' · '+demo.stop_reason:'');
  setText('instantLastWait',demo.last_entry_wait?'Last broker entry wait · '+stamp(demo.last_entry_wait_at)+' · '+demo.last_entry_wait:'');
}
function instantDuration(seconds){
  if(!Number.isFinite(seconds))return '—';
  const n=Math.max(0,Math.ceil(seconds));
  if(n<60)return n+'s';
  if(n<3600)return Math.floor(n/60)+'m '+String(n%60).padStart(2,'0')+'s';
  return Math.floor(n/3600)+'h '+Math.floor(n%3600/60)+'m';
}
const intelStates={ready:'Signal ready',checking:'Checking order',blocked:'Execution blocked',skipped:'Skipped',
  off:'Disarmed',pending:'Confirmation pending',uncertain:'Check MT5',partial:'Partially executed',executed:'Trade executed'};
function intelTime(t){
  return new Date(Math.round(t*1000)).toISOString().slice(5,23).replace('T',' ')+' UTC';
}
function intelLabel(r){
  return [r.restored?'Saved':'',intelTime(r.stamp),r.side,r.profile==='off'?'Disarmed':r.profile==='superficial'?'Superficial':'Standard',
          r.hold?r.hold+'s max':''].filter(Boolean).join(' · ');
}
function intelLatency(r){
  // These are measured host timestamps, not an estimated network ping.
  const elapsed=(a,b,label)=>Number.isFinite(a)&&Number.isFinite(b)&&b>=a?
    label+' '+Math.round((b-a)*1000)+' ms':null;
  return [elapsed(r.stamp,r.captured_at,'Broker tick to capture'),
    elapsed(r.captured_at,r.received_at,'Capture to observer'),
    elapsed(r.received_at,r.published_at,'Observer to signal'),
    elapsed(r.stamp,r.published_at,'Quote to signal'),
    elapsed(r.published_at,r.worker_at,'Signal to first check'),
    elapsed(r.stamp,r.worker_at,'Quote age at first check'),
    elapsed(r.stamp,r.intent_at,'Quote to order intent'),
    elapsed(r.intent_at,r.accepted_at,'Intent to broker accepted'),
    !r.intent_at?elapsed(r.worker_at,r.finished_at,'First check duration'):null].filter(Boolean).join(' · ');
}
function intelDetail(r){
  const latency=intelLatency(r);
  return intelLabel(r)+' — '+r.reason+(latency?'\n'+latency:'');
}
function showGreen(prefix,events,second){
  const box=$(prefix+'Result'),reset=$(prefix+'Latest');
  if(second!==undefined){box._second=second;box._pinned=null;}
  const matching=events.filter(r=>Math.floor(r.stamp)===box._second);
  if(matching.length)box._pinned=matching.map(r=>({...r}));
  if(events.length)box._latest={...events[0]};
  const pinned=box._second!=null?(box._pinned||[]):[];
  const historical=pinned.length?!matching.length:!events.length;
  const latest=pinned[0]||events[0]||box._latest;
  box.hidden=!latest;
  box.dataset.state=latest?.state||'';
  reset.hidden=!pinned.length;
  reset.onclick=()=>showGreen(prefix,events,null);
  const label=latest?(historical?'Historical 6/6 outcome · ':['ready','checking'].includes(latest.state)?'Latest 6/6 · ':'Previous 6/6 outcome · ')+intelStates[latest.state]:'';
  setText(prefix+'Outcome',pinned.length?'Selected 6/6 · '+pinned.length+(pinned.length===1?' signal':' signals')+(historical?' · historical':''):label);
  setText(prefix+'Reason',pinned.length?pinned.map(r=>intelStates[r.state]+' · '+intelDetail(r)).join('\n'):
    latest?intelDetail(latest):'');
}
function drawIntelligence(prefix,study,events,hold,report,available,armed,superficial,confirmed,adaptive=false){
  const id=prefix.replace('instant','intel');
  showGreen(prefix,events);
  const blocked=events.find(r=>['blocked','skipped','partial'].includes(r.state));
  setText(id+'Skip',blocked?'Last skip · '+intelTime(blocked.stamp)+' · '+blocked.reason:'');
  const source=study||report;
  const n=source?.eligible||0,need=source?.required||240,days=source?.days||0;
  const pct=Math.floor(100*Math.min(1,n/need,days/3));
  $(id+'Progress').value=pct;
  setText(id+'Pct',source?pct+'%':'—');
  const pending=Math.max(0,(study?.comparisons||0)-n);
  setText(id+'Evidence',source?(source.historical?'Saved review · ':'')+n+' / '+need+' reviewed · '+days+' / 3 UTC days'+
    (pending?' · '+pending+' awaiting review':''):'Waiting for a matching review.');
  const valid=source?.validated||{};
  for(const span of [2,3]){
    const value=available?study?.['trend_'+span*60]:null;
    const direction=!Number.isFinite(value)?'Waiting':value>=.15?'Up ↑':value<=-.15?'Down ↓':'Mixed';
    setText(id+'Trend'+span,direction);
    const eligible=valid.medium&&(span===2||valid.long);
    setText(id+'Model'+span,!source?'No review':eligible?'Validated':span===3&&valid.long?'Needs 2m pass':pct<100?'Collecting':'Not validated');
    $(id+'Model'+span).dataset.valid=String(Boolean(eligible));
  }
  setText(id+'Entry',!source?'':valid.entry?'Entry filter validated':'Entry filter inactive');
  const eligible=valid.medium?(valid.long?180:120):90;
  const current=confirmed&&available&&armed&&superficial&&study?.candidate&&
    events.some(e=>e.stamp===study.candidate.stamp&&['ready','checking'].includes(e.state))&&study.candidate;
  const executed=events.find(r=>['executed','partial'].includes(r.state));
  const ageRange=hold&&hold.oldest>hold.elapsed?hold.elapsed+'–'+hold.oldest:hold?.elapsed;
  const plan=hold?.limit?'Open · '+(hold.profile==='superficial'?'Superficial':'Standard')+' · '+ageRange+'s held at last sync · '+hold.limit+'s max':
    current?'Signal plan · '+(adaptive?300:current.hold_seconds)+'s max':executed?.hold?
      'Last fill · '+(executed.profile==='superficial'?'Superficial':'Standard')+' · '+executed.hold+'s max':
      source?(source.historical?'Previous review · ':'Superficial limit · ')+eligible+'s max':'No plan available';
  setText(id+'Plan',plan);
  const rows=$(id+'Rows');
  if(events.length)rows._events=events.map(r=>({...r}));
  const displayed=rows._page?.rows||(events.length?events:rows._events||[]);
  const older=$(id+'Older'),latestPage=$(id+'Latest');
  latestPage.hidden=!rows._page;
  older.hidden=rows._page?!rows._page.more:displayed.length<180;
  latestPage.onclick=()=>{
    rows._page=null;rows._cursor=null;older.disabled=false;rows.scrollTop=0;
    setText(id+'Page','');if(instantData)drawInstant(instantData);
  };
  older.onclick=async()=>{
    const tail=displayed[displayed.length-1];
    if(!tail||older.disabled||!instantData||!instantCurrent||!instantControlReady())return;
    const request={},auth=token;
    rows._cursor=request;older.disabled=true;
    try{
      const page=await api('instant-decisions?symbol='+encodeURIComponent(tail.symbol)+'&before='+tail.stamp);
      if(rows._cursor!==request||auth!==token||instantData?.demo?.account!==tail.account||
          page.account!==tail.account||page.symbol!==tail.symbol||!instantControlReady())return;
      if(!page.rows.length){setText(id+'Page','Start of saved history.');return;}
      rows._page={rows:page.rows.filter(r=>r.account===tail.account&&r.symbol===tail.symbol),more:page.more};
      rows.scrollTop=0;setText(id+'Page','Viewing saved decisions. Latest signals still update above.');
      drawInstant(instantData);
    }catch(error){if(rows._cursor===request)setText(id+'Page',error.message);}
    finally{if(rows._cursor===request)older.disabled=false;}
  };
  setText(id+'Summary',(events.length||!displayed.length?'6/6 history':'Historical 6/6 history')+' · '+displayed.length);
  const key=JSON.stringify(displayed);
  if(rows._key===key)return;
  rows._key=key;
  const oldTop=rows.scrollTop||0,oldHeight=rows.scrollHeight||0;
  // Keep the visible decision even when a new row pushes the oldest one out.
  const viewport=oldTop&&rows.getBoundingClientRect?.();
  const visible=viewport&&Array.from(rows.children).find(el=>el.getBoundingClientRect().bottom>viewport.top);
  const offset=visible&&visible.getBoundingClientRect().top-viewport.top;
  const items=displayed.map(r=>{
    const item=document.createElement('li'),label=document.createElement('b'),reason=document.createElement('p');
    item.dataset.stamp=String(r.stamp);
    item.dataset.state=r.state;
    label.textContent=intelStates[r.state]+' · '+intelLabel(r);
    reason.textContent=r.reason;
    item.append(label,reason);
    return item;
  });
  if(!items.length){
    const empty=document.createElement('li');empty.textContent='No green signals recorded for this account.';items.push(empty);
  }
  rows.replaceChildren(...items);
  const retained=visible&&visible.dataset.stamp&&items.find(el=>el.dataset.stamp===visible.dataset.stamp);
  if(retained)rows.scrollTop+=retained.getBoundingClientRect().top-rows.getBoundingClientRect().top-offset;
  else if(oldTop)rows.scrollTop=displayed.length?Math.max(0,oldTop+rows.scrollHeight-oldHeight):0;
}
function drawInstantReadiness(prefix,market,fresh,checksHelp,events=[]){
  const r=market.readiness||{};
  const age=liveClock()-r.as_of;
  const available=Boolean(fresh&&r.available&&Number.isFinite(age)&&age>=-2&&age<=4);
  const evaluated=available&&r.evaluated===true&&Number.isInteger(r.passed);
  const score=$(prefix+'Score');
  score.textContent=evaluated?r.passed+' / 6':'— / 6';
  score.dataset.state=evaluated?(r.passed===6?'ready':'waiting'):'offline';
  const meter=$(prefix+'Meter'),grid=$(prefix+'FactorGrid');
  const labels={'Trend alignment':'Trend','Recent impulse':'Impulse','Quote pressure':'Quote pressure',
    'Directional efficiency':'Efficiency','Range position':'Range','Spread and cost':'Spread / cost'};
  const entries=Object.entries(checksHelp);
  if(meter.children.length!==entries.length||grid.children.length!==entries.length){
    meter.replaceChildren(...entries.map(()=>{const n=document.createElement('span');n.className='instant-segment';return n;}));
    grid.replaceChildren(...entries.map(([name])=>{
      const n=document.createElement('span');n.className='instant-factor';
      const mark=document.createElement('b');n._mark=mark;n.append(mark,document.createTextNode(labels[name]||name));return n;
    }));
  }
  entries.forEach(([name,meaning],i)=>{
    const value=evaluated?market.factors?.[name]:null;
    const state=value===true?'pass':value===false?'wait':'unknown';
    const text=state==='pass'?'Passed':state==='wait'?'Waiting':'Not evaluated';
    const segment=meter.children[i],badge=grid.children[i];
    if(segment.dataset.state!==state){segment.dataset.state=state;segment.title=name+': '+text;}
    if(badge.dataset.state!==state){badge.dataset.state=state;badge.setAttribute('aria-label',name+': '+text);
      const mark=badge._mark||badge.querySelector('b');mark.textContent=state==='pass'?'✓':state==='wait'?'•':'–';}
    badge.title=meaning;
  });
  const warming=available&&Number.isFinite(r.warmup_remaining_seconds)&&r.warmup_remaining_seconds>0;
  $(prefix+'WarmupArea').hidden=!warming;
  if(warming){
    $(prefix+'Warmup').max=r.required_seconds||299;
    $(prefix+'Warmup').value=r.history_seconds||0;
    setText(prefix+'WarmupText',instantDuration(r.warmup_remaining_seconds)+' of quote history still needed'+
      (r.stream_reset?' · '+r.stream_reset.reason+' · '+stamp(r.stream_reset.at):''));
  }
  const phase=!available?'Waiting for fresh broker quotes.':warming?'Collecting the initial five-minute window.':
    !evaluated?'History window ready; waiting for sufficient moving quotes.':
    r.model_veto?'All checks pass; validated model vetoed entry.':
    r.candidate_fresh?'Signal qualified; broker safeguards still apply.':
    r.passed===6?'All checks pass; waiting for a fresh eligible signal.':'Waiting for all six checks to align.';
  setText(prefix+'Phase',phase);
  const chart=$(prefix+'Trace');
  const trace=Array.isArray(r.trace)?r.trace:[];
  // A partial/unavailable response must not erase the last trace.
  const retainTrace=(!available&&!trace.length&&chart._trace);
  const displayed=retainTrace?chart._trace:{trace,as_of:r.as_of,peak:r.peak_60s};
  if(trace.length||available)chart._trace=displayed;
  const end=Number.isFinite(displayed.as_of)?Math.floor(displayed.as_of):0;
  const points=new Map(displayed.trace.map(x=>[x.time,x.passed]));
  if(chart.children.length!==60)chart.replaceChildren(...Array.from({length:60},()=>document.createElement('span')));
  for(let i=0;i<60;i++){
    const t=end-59+i,bar=chart.children[i],n=points.get(t);
    delete bar.dataset.empty;delete bar.dataset.ready;delete bar.dataset.inspect;
    bar.onclick=null;bar.title='';bar.removeAttribute?.('aria-label');
    if(Number.isInteger(n)&&n>=0&&n<=6){
      bar.style.height=Math.max(3,n/6*100)+'%';
      bar.dataset.ready=String(n===6);
      const matches=n===6?events.filter(r=>Math.floor(r.stamp)===t):[];
      bar.title=matches.length?matches.map(r=>intelTime(r.stamp)+' · '+intelStates[r.state]+' · '+r.reason).join('\n'):n+'/6 passed';
      if(matches.length){
        bar.setAttribute('aria-label',bar.title);
        bar.onclick=()=>showGreen(prefix,events,t);
        bar.dataset.inspect='true';
      }
    }else{bar.style.height='0';bar.dataset.empty='true';}
  }
  const peak=Number.isInteger(displayed.peak)?displayed.peak:null;
  const historyText=peak===null?'No evaluated quotes in the last 60 seconds':(available?'Last 60s peak: ':'Historical trace · prior 60s peak: ')+peak+'/6';
  setText(prefix+'Peak',historyText);
  chart.setAttribute('aria-label',historyText+'. Blank intervals have no recorded evaluation.');
  return evaluated;
}
function updateParagraphs(host,texts){
  if(host.children.length>texts.length)host.replaceChildren(...Array.from(host.children).slice(0,texts.length));
  for(let i=host.children.length;i<texts.length;i++)host.append(document.createElement('p'));
  texts.forEach((text,i)=>{if(host.children[i].textContent!==text)host.children[i].textContent=text;});
}
// Position facts are supplied by the confirmed receipt ledger and fresh MT5 inventory.
// The display clock cannot change the plan, close a trade or trigger a new request.
function renderInstantPositions(){
  const d=instantData?.demo,now=liveClock();
  const paired=instantCurrent&&expectedAccount&&d?.account===expectedAccount.server+':'+expectedAccount.account&&instantControlReady();
  for(const [symbol,id] of [['XAUUSDm','instantGold'],['BTCUSDm','instantBtc']]){
    const fresh=paired&&quoteFresh(symbol);
    const h=fresh&&instantData.holds?.[symbol];
    const checked=h?.as_of??d?.display_positions_at??d?.exposure?.checked_at;
    const batch=paired&&d.receipts_by_symbol?.[symbol];
    const orders=batch?.orders||[],last=orders[orders.length-1];
    const receipt=$(id+'Receipt');
    const details=[];
    if(batch?.uncertain)details.push('Submission uncertain · check MT5 before rearming');
    if(last){
      const at=last.accepted_at||batch.time;
      const when=Number.isFinite(at)?new Date(at*1000).toLocaleString():'';
      details.push('Last batch · '+when+' · '+(batch.side||'')+' · '+orders.filter(x=>x.confirmed).length+'/'+orders.length+' receipts verified');
      details.push('Latest order #'+last.order+' · deal #'+last.deal+' · '+last.volume+' lots'+(last.ticket?' · position #'+last.ticket:''));
      if(batch.declined)details.push(batch.declined.reason);
    }
    receipt.hidden=!details.length;
    setText(id+'Receipt',details.join(' · '));
    const verified=fresh&&Number.isFinite(checked)&&now-checked>=-2&&now-checked<=20;
    const open=verified&&['normal','triangle','studio','zone'].includes(h?.strategy)&&Number.isFinite(h.opened);
    const triangle=open&&h.strategy==='triangle';
    const pending=batch?.uncertain||orders.some(x=>!x.confirmed)||
      (batch?.outstanding&&last&&(!verified||checked<(last.accepted_at||batch.time)))||
      (verified&&(d.open_by_symbol?.[symbol]>0||d.recent?.some(g=>g.symbol===symbol&&g.status==='awaiting_confirmation')));
    const state=open?h.strategy:pending?'pending':'idle';
    const panel=$(id+'Position');
    if(panel.dataset.state!==state)panel.dataset.state=state;
    setText(id+'Strategy',open?(h.strategy==='studio'?'Chart Studio':h.strategy==='zone'?'Zone recovery':triangle?'M2 triangle':'Normal Instant'):!paired?'Waiting for sync':
      !fresh?(marketState(symbol)==='closed'?'Market closed':'Waiting for quotes'):
      !verified?'Checking MT5':pending?'Verifying position':'No open Instant trade');
    setText(id+'Side',open?'Open · '+h.side+(h.count>1?' × '+h.count:''):'');
    setText(id+'Why',open?h.reason:pending?(last?.confirmed?'Waiting for updated MT5 inventory.':'Waiting for a matching MT5 receipt.'):'');
    const timed=open&&[90,120,180,300,480,1800,10800].includes(h.limit);
    $(id+'Clock').hidden=!timed;
    const age=timed?Math.max(0,Math.floor(now-h.opened)):0;
    const left=timed?Math.max(0,h.limit-age):0;
    const pad=n=>String(n).padStart(2,'0');
    setText(id+'Plan',timed?((h.count>1?'Oldest · ':'')+(h.limit===10800?'3h':h.limit===1800?'30m':h.limit+'s')+' max'):'');
    setText(id+'Remaining',timed?(left?(left>=3600?pad(Math.floor(left/3600))+':':'')+pad(Math.floor(left/60)%60)+':'+pad(left%60)+' left':'Checking exit'):'');
    const bar=$(id+'Bar');
    if(bar.max!==(timed?h.limit:90))bar.max=timed?h.limit:90;
    if(bar.value!==left)bar.value=left;
    const gate=timed&&h.gates?.find(g=>age<g.seconds);
    setText(id+'Checkpoint',!timed?'':!left?'Time limit reached. Waiting for MT5.':
      gate?'Next check in '+(gate.seconds-age)+'s · gain ≥ '+gate.gain+'R · stop lock ≥ '+gate.lock+'R':
      h.limit>=300?'Final extension · protection and progress checked continuously':
      h.limit>90&&age<90?'Protection check in '+(90-age)+'s · may close earlier':
      h.limit>90?'Extension requires protection · may close earlier':'Stops and targets can close earlier.');
    // Never substitute a newer formation for a missing entry snapshot.
    const analysisAge=now-liveData?.scalp_sampled_at;
    const scan=fresh&&d.triangle&&liveData?.scalp_reader_running&&analysisAge>=-1&&analysisAge<=3&&
      liveData.scalp?.markets?.[symbol]?.triangle_levels;
    const bounds=triangle?h.levels:scan;
    const valid=Number.isFinite(bounds?.lower)&&Number.isFinite(bounds?.upper)&&bounds.lower>0&&bounds.upper>bounds.lower&&
      (triangle||(now>=bounds.closed&&now-bounds.closed<120));
    $(id+'Levels').hidden=!valid;
    setText(id+'Support',valid?priceText(symbol,bounds.lower):'');
    setText(id+'Resistance',valid?priceText(symbol,bounds.upper):'');
    setText(id+'Context',triangle?(valid?'M2 levels at entry':'Entry levels unavailable'):
      valid?'Latest closed M2 · reference levels':!fresh||!d.triangle?'':'Waiting for M2 triangle levels');
  }
}

function drawInstant(data){
  const prior=instantData;
  instantData=data;
  renderInstantPositions();
  const demo=data.demo||{};
  const settingsKeys=['demo_budget','gold_pause','btc_pause','gold_share','auto_reduce','triangle','loss_brake','count','btc_count','max_lot','group_lots','sizing','auto_group','group_risk_percent','daily_risk_percent','day_limit','profile'];
  const changedAccount=!prior||prior.demo?.account!==demo.account;
  const resetSizing=changedAccount||JSON.stringify(prior?.demo?.fixed_usd)!==JSON.stringify(demo.fixed_usd)||(!instantDraftDirty&&settingsKeys.some(key=>prior.demo?.[key]!==demo[key]));
  if(changedAccount){
    invalidateSizing(true);instantInventoryHistory=null;
    for(const prefix of ['instantGold','instantBtc']){
      const box=$(prefix+'Result');box._second=null;box._pinned=null;box._latest=null;
      $(prefix+'Trace')._trace=null;
    }
    for(const id of ['intelGold','intelBtc']){
      $(id+'Rows')._page=null;$(id+'Rows')._cursor=null;$(id+'Older').disabled=false;setText(id+'Page','');
      $(id+'Details').open=false;$(id+'Rows')._events=null;$(id+'Rows')._key=null;
    }
  }
  if(changedAccount||demo.armed)instantDraftDirty=false;
  if(resetSizing||demo.armed){
    $('instantCount').value=String(demo.count||3);
    $('instantBtcCount').value=String(demo.btc_count??demo.count??3);
    $('instantLot').value=String(demo.fixed_usd?.lots??demo.max_lot??'');
    $('instantSizing').value=demo.fixed_usd?'fixed':demo.sizing||'auto';
    $('instantLossBrake').value=demo.loss_brake?'on':'off';
    $('instantTriangle').value=demo.triangle?'on':'off';
    $('instantProfile').value=demo.profile||'standard';
    $('instantGroupLots').value=String(demo.group_lots??0.10);
    $('instantAutoGroup').checked=Boolean(demo.auto_group);
    $('instantGroupRisk').value=String(demo.group_risk_percent??0.1);
    const share=$('instantShare');
    if(demo.gold_share!=null&&share.options&&![...share.options].some(opt=>opt.value===String(demo.gold_share))){
      share.add(new Option('Gold '+demo.gold_share+'% · Bitcoin '+(100-demo.gold_share)+'%',String(demo.gold_share)));
    }
    share.value=String(demo.gold_share??'');
    $('instantReduce').checked=!demo.fixed_usd&&Boolean(demo.auto_reduce);
    $('instantDailyPreset').value=String(demo.demo_budget??'');
    $('instantGoldPause').value=String(demo.gold_pause??5);
    $('instantBitcoinPause').value=String(demo.btc_pause??5);
    $('instantDailyRisk').value=String(demo.daily_risk_percent??0.5);
    $('instantDailyLimit').value=String(demo.day_limit??120);
  }
  const superficial=$('instantProfile').value==='superficial';
  $('instantProfileNote').hidden=!superficial;
  setText('instantState',data.status||'Waiting');
  const checksHelp={
    'Trend alignment':'30-second, 2-minute and 5-minute direction agree.',
    'Recent impulse':'Recent price movement is sufficiently strong.',
    'Quote pressure':'Enough aligned upward or downward quote changes; not exchange order flow.',
    'Directional efficiency':'Price travels consistently in one direction rather than chopping sideways.',
    'Range position':'Price is positioned on the appropriate side of its recent range.',
    'Spread and cost':'Spread is within the engine’s cost limits.'
  };
  const matching=expectedAccount&&demo.account===expectedAccount.server+':'+expectedAccount.account;
  const profile=demo.profile==='superficial'?'Superficial':'Standard';
  setText('intelProfile',!matching?'Waiting for account':profile+(demo.armed?(demo.real_account?' · REAL armed':' · Demo armed'):' · Disarmed'));
  const history=matching?data.history_training:null;
  setText('intelReview',!matching?'Waiting for matching account status.':(history?.message&&!history.busy&&history.status==='failed'?'Previous review result · '+history.message:history?.message)||
    (demo.armed&&demo.profile!=='superficial'?'Standard is armed. Superficial is observing only.':
    'The latest 6/6 decision appears under each chart. Open 6/6 history for earlier decisions.'));
  setText('intelStorage',!matching?'':data.history_warning||
    (history?.restored?'Saved MT5 review · '+stamp(history.finished_at)+' · ':'')+'Saved locally · history survives restarts and desktop updates.');
  const currentPerf=matching?demo.performance:null;
  const perf=currentPerf||(matching&&prior?.demo?.account===demo.account?prior.demo.performance:null);
  if(perf&&!currentPerf)instantData={...data,demo:{...demo,performance:perf}};
  setText('instantPerfStatus',currentPerf?'Completed Instant positions from matching MT5 account history. Net includes linked commissions, swap and fees. Drawdown uses closed positions only.':perf?'Historical snapshot · waiting for current matching MT5 history.':'Waiting for fresh matching MT5 account history.');
  for(const [symbol,prefix] of [['XAUUSDm','instantGold'],['BTCUSDm','instantBtc']]){
    const market=data.markets?.[symbol]||{};
    const fresh=Boolean(quoteFresh(symbol)&&feedFresh());
    const study=matching&&market.superficial?.account===demo.account?market.superficial:null;
    const candidate=study?.candidate;
    const age=liveClock()-candidate?.stamp;
    const confirmed=Boolean(candidate&&candidate.account===demo.account&&candidate.symbol===symbol&&age>=-1&&age<=3);
    const events=matching?(data.decisions?.[symbol]||[]).filter(r=>r.account===demo.account&&r.symbol===symbol):[];
    const evaluated=drawInstantReadiness(prefix,superficial?{...market,readiness:{...market.readiness,candidate_fresh:confirmed}}:market,fresh,checksHelp,events);
    drawIntelligence(prefix,study,events,matching&&data.holds?.[symbol],history?.results?.[symbol],
      fresh&&evaluated,demo.armed,demo.profile==='superficial',confirmed,demo.adaptive);
    setText(prefix+'Decision',fresh?(market.decision||'Wait')+' · '+(market.status||'Starting research'):'Wait · '+(marketState(symbol)==='closed'?'Market closed':'Fresh quotes required'));
    setText(prefix+'Feed',fresh?'Fresh broker quotes':marketState(symbol)==='closed'?'Market closed · last quote historical':'Waiting for fresh broker quotes');
    const zone=market.zones,zoneAge=liveClock()-zone?.stamp;
    if(fresh&&matching&&demo.zones&&zone?.account===demo.account&&zoneAge>=-1&&zoneAge<=3){
      const mid=(zone.low+zone.high)/2;
      const signal=zone.recovery===1?'Discount buy setup':zone.recovery===-1?'Premium sell setup':market.decision||'Wait';
      setText(prefix+'Decision',signal+' · '+zone.minutes+'m discount '+priceText(symbol,zone.low)+'–'+priceText(symbol,mid)+
        ' · premium '+priceText(symbol,mid)+'–'+priceText(symbol,zone.high));
    }
    const continuation=market.continuation||{};
    const policy=demo.zones?'Adaptive zones · 1–1.25R quick or 1.5–5R protected · up to 3h':demo.adaptive?'Adaptive TP · 1.5R / 2R · up to 300s':continuation.extended?'Extended target eligible · up to 180s':continuation.validated?'Standard exit · monitoring momentum':'Standard exit · learning longer holds';
    if(superficial){
      const direction=v=>!Number.isFinite(v)?'waiting':v>=.15?'up':v<=-.15?'down':'mixed';
      const ready=fresh&&evaluated&&study;
      const trends=ready?'2m '+direction(study.trend_120)+' · 3m '+direction(study.trend_180):'2m / 3m · waiting for fresh analysis';
      const plan=demo.adaptive?policy:study?.validated?.medium?(study.validated.long?'120s and 180s eligible':'120s eligible'):'90s while learning';
      if(fresh){
        const reason=market.readiness?.model_veto?market.status:
          !ready?'Waiting for current analysis':candidate&&!confirmed?'Waiting for a new signal':study.reason;
        setText(prefix+'Decision',((ready&&confirmed)?(candidate.direction===1?'Buy':'Sell'):'Wait')+' · '+reason);
        if(ready&&market.readiness?.passed===6&&!confirmed)setText(prefix+'Phase',reason);
      }
      setText(prefix+'Learn',trends+' · '+plan+' · '+(study?.comparisons||0)+' exit comparisons');
    }else setText(prefix+'Learn',(market.model||'Collecting evidence')+' · '+(market.observations||0)+' simulated Standard exits · '+policy+' · '+(continuation.pairs||0)+' paired exit samples');
    const checks=Object.entries(checksHelp).map(([name,meaning])=>{
      const state=evaluated?market.factors?.[name]:null;
      return (state===true?'Pass':state===false?'Waiting':'Not evaluated')+' · '+name+' — '+meaning;
    });
    updateParagraphs($(prefix+'Checks'),checks);
    const stats=perf?.markets?.[symbol];
    const money=value=>Number.isFinite(value)?value.toFixed(2)+' '+(perf.currency||''):'—';
    const rows=stats?[
      ['Open positions',demo.open_by_symbol?.[symbol]??'—'],
      ['Completed positions',stats.closed],
      ['Wins / losses / flat',stats.wins+' / '+stats.losses+' / '+stats.breakeven],
      ['Win rate',Number.isFinite(stats.win_rate)?(stats.win_rate*100).toFixed(1)+'%':'—'],
      ['Net result',money(stats.net)],
      ['Average net per closed position',money(stats.expectancy)],
      ['Profit factor after costs',Number.isFinite(stats.profit_factor)?stats.profit_factor.toFixed(2):'—'],
      ['Average win / loss',money(stats.average_win)+' / '+money(stats.average_loss)],
      ['Latest '+Math.min(stats.closed,20)+' positions · net',money(stats.last20_net)],
      ['Consecutive losses · current / worst',(stats.loss_streak??'—')+' / '+(stats.worst_loss_streak??'—')],
      ['Linked costs (signed)',money(stats.costs)],
      ['Closed-position drawdown',money(stats.closed_drawdown)],
      ['Average hold',Number.isFinite(stats.average_hold_seconds)?stats.average_hold_seconds.toFixed(1)+' s':'—'],
      ['Incomplete positions excluded',stats.excluded_incomplete]
    ]:[['Status','Broker history unavailable']];
    const setups=perf?.by_setup?.[symbol];
    if(setups){
      rows.push(['Recent setup results','Matched positions in the latest 100 broker reviews']);
      for(const [key,name] of [['normal','Normal Instant'],['zone','Zone recovery'],['triangle','M2 triangle'],['studio','Chart Studio']]){
        const sample=setups[key];
        rows.push([name,sample?sample.count+' closed · '+money(sample.net)+' net':'No matched closes']);
      }
    }
    updateParagraphs($(prefix+'Perf'),rows.map(([label,value])=>label+': '+value));
  }
  const inventory=matching?demo.exposure:null;
  if(inventory)instantInventoryHistory=inventory;
  const lastInventory=matching?instantInventoryHistory:null;
  setText('instantBrokerInventory',inventory?
    'MT5 Gold / Bitcoin inventory · '+inventory.positions+' open · '+inventory.orders+' pending · checked '+intelTime(inventory.checked_at)+
    (inventory.pending?.length?' · '+inventory.pending.map(o=>o.symbol+' #'+o.ticket+' ('+(o.source||'Unknown')+(o.blocks_aurum===false?' · independent of demo entries':'')+')').join(', '):''):
    'MT5 Gold / Bitcoin inventory unavailable or stale.'+(lastInventory?' Last verified: '+lastInventory.positions+' open · '+lastInventory.orders+' pending · '+intelTime(lastInventory.checked_at):''));
  setText('instantBrokerReconcile',!matching?'':demo.hub_receipt?'Another engine has an unresolved broker receipt. It may have no visible pending order.':
    demo.timing?.outstanding?'Open batches hold their own market. Unverified receipts hold both.':
    inventory?.positions>0?'Verified manual positions can stay open with a valid stop-loss. Their estimated loss counts toward the daily budget. Other or unverified positions may block entry.':
    inventory&&inventory.positions===0&&inventory.orders>0&&inventory.blocking_orders===0?'Verified manual pending orders do not block demo entries. All broker safeguards still apply.':
    inventory&&inventory.positions===0&&inventory.orders===0?'No open or pending Gold / Bitcoin orders at last broker check. Previous 6/6 outcomes are historical.':'');
  const timing=demo.timing;
  const gates=[];
  if(inventory&&(inventory.blocking_orders??inventory.orders))gates.push('Broker inventory still has exposure · check pending orders');
  if(matching&&demo.hub_receipt)gates.push('Another engine’s broker receipt must be verified');
  if(demo.armed)for(const lane of Object.values(demo.batch_markets||{}))gates.push(lane.symbol+' · '+lane.remaining+' remaining');

  for(const [name,t] of Object.entries(demo.market_timing||{'Account':timing})){
    if(t?.cooldown_seconds>0)gates.push(name+' · Cooldown '+instantDuration(t.cooldown_seconds));
    if(t?.minute_wait_seconds>0)gates.push(name+' · Rolling attempt capacity: '+instantDuration(t.minute_wait_seconds));
    if(t?.daily_wait_seconds>0)gates.push(name+' · Daily attempt reset: '+instantDuration(t.daily_wait_seconds));
  }
  setText('instantNextGate',!demo.armed?'Entries disarmed. No trade scheduled.':demo.closing_markets?.length?'Approvals retained · verifying closure for '+demo.closing_markets.join(', '):demo.receipt_wait?'New orders locked until the accepted broker order is verified.':
    (gates.length?gates.join(' · ')+' · ':'')+'No fixed trade time; all six checks and broker safeguards must pass.');
  const budget=demo.budget;
  setText('instantRate',budget?`${budget.positions_minute} / ${budget.minute_limit}`:'—');
  setText('instantBudget',budget?`${budget.positions_today} / ${budget.day_limit}`:'—');
  const feedNotice=liveData?.error||(!feedFresh()?'MT5 quote reader is delayed or reconnecting.':'Both markets are monitored independently.');
  const recoveries=liveData?.reader_restarts||0;
  setText('instantFeedStatus',feedNotice+(recoveries?' · Reader recoveries: '+recoveries:''));
  setText('instantGroup',Number.isInteger(demo.open)&&expectedAccount?String(demo.open):'—');
  setText('instantEvidence',Object.entries(data.markets||{}).map(([symbol,m])=>symbol+': '+(superficial?(matching&&m.superficial?.account===demo.account?m.superficial.evidence:'Waiting for matching research.'):(m.evidence||'Waiting for observations.')+' '+(m.continuation?.evidence||''))).join(' · '));
  setText('instantStats','One active group per market. Gold and Bitcoin share a daily budget.');
  $('instantLot').max=String(demo.max_position_lots??1);
  $('instantGroupLots').max=String(demo.max_group_lots??1);
  $('instantDailyLimit').max=String(demo.max_day_limit??1200);
  $('instantGroupRisk').max=$('instantDailyRisk').max=String(demo.max_risk_percent??1);
  previewLots(resetSizing);
  const lines=(demo.recent||[]).map(r=>{
    return stamp(r.time)+' · '+(r.symbol||'XAUUSDm')+' · '+r.sent+' / '+r.count+' submissions · '+(r.stop_adjustment?stopAdjustmentText(r.stop_adjustment)+' · ':'')+(r.sized?.requested_count>r.count?'Reduced from '+r.sized.requested_count+' · ':'')+(r.studio_reason?'Chart Studio · ':r.triangle_close?'M2 triangle · ':'')+(r.timed_exits?.length?r.timed_exits.map(x=>x.seconds+'s · '+x.reason).join(' / ')+' · ':'')+(r.target_r?(r.zone_entry?'Zone recovery':r.zone_entry!=null?'Adaptive zones':'Adaptive TP')+' · '+r.target_r+'R · '+r.hold_seconds+'s max · ':r.profile==='superficial'?'Superficial · '+r.hold_seconds+'s max · ':r.runner?'Extended target · ':'Standard target · ')+(r.sized?(r.sized.requested_each==null?'':'Requested '+r.sized.requested_each+' each · ')+r.sized.volume+' approved each · '+r.sized.total+' planned group lots · '+r.sized.reason+(Number.isFinite(r.sized.estimated_stop_loss)?' · Planned SL '+sizingMoney(r.sized.estimated_stop_loss,r.sized.currency):'')+' · ':'')+(r.status==='complete'?(r.entry_wait?(r.sent?'Partial group · ':'No submission · ')+r.entry_wait:'Batch submitted'):r.status==='awaiting_confirmation'?'Awaiting broker receipt confirmation':'Needs reconciliation');
  });
  if(!lines.length)lines.push('No entry attempts yet.');
  updateParagraphs($('instantHistory'),lines);
  drawInstantMode();
  if(typeof syncAurumBot==='function')syncAurumBot();
}
function markInstantDelayed(message='MT5 status delayed · reconnecting.'){
  instantCurrent=false;
  renderInstantPositions();
  invalidateSizing();
  delayedSizing();
  const p=$('instantState');
  if(p.textContent===message){drawInstantMode();return;}
  setText('instantState',message);
  setText('instantFeedStatus','Last displayed information is historical. Waiting for current broker status.');
  setText('instantBrokerInventory','Broker inventory delayed.'+(instantInventoryHistory?' Last verified: '+instantInventoryHistory.positions+' open · '+instantInventoryHistory.orders+' pending · '+intelTime(instantInventoryHistory.checked_at):' Previously displayed counts are historical.'));
  setText('instantBrokerReconcile','');
  setText('instantPerfStatus','Last displayed account history · waiting for a current matching response.');
  for(const prefix of ['instantGold','instantBtc']){
    const score=$(prefix+'Score');score.textContent='— / 6';score.dataset.state='offline';
    for(const node of $(prefix+'Meter').children){node.dataset.state='unknown';node.title='Not evaluated';}
    for(const node of $(prefix+'FactorGrid').children){node.dataset.state='unknown';node.querySelector('b').textContent='–';node.setAttribute('aria-label','Not evaluated');}
    setText(prefix+'Decision','Wait · status delayed');
    setText(prefix+'Feed','Waiting for fresh broker quotes');
    setText(prefix+'Phase','Waiting for fresh research status.');
    setText(prefix+'Peak','Historical trace · waiting for current evaluations');
  }
  for(const prefix of ['instantGold','instantBtc'])setText(prefix+'Learn','Waiting for current analysis.');
  setText('intelProfile','Status delayed');
  setText('intelReview','Historical decisions only. Waiting for the next matching response.');
  for(const id of ['intelGold','intelBtc']){
    setText(id+'Plan','Waiting for current hold status.');
    for(const n of [2,3])setText(id+'Trend'+n,'Waiting');
  }
  setText('instantNextGate','Execution status unavailable. No estimated trade time.');
  drawInstantMode();
}
function resetInstantView(){
  instantGeneration++;instantCurrent=false;instantData=null;instantLast=0;instantDraftDirty=false;
  invalidateSizing(true);
  drawInstant({status:'Waiting for matching account status.'});
  instantData=null;
}
async function pollInstant(force=false){
  const key=premiumDisplayKey();
  if(!key||!premiumControlReady()||!token||document.hidden||location.hash!=='#instant'||instantPending||instantLoading||(!force&&Date.now()-instantLast<1500))return;
  const requestedToken=token,generation=instantGeneration;
  const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),5000);
  instantLoading=true;instantLast=Date.now();
  const stillCurrent=()=>token===requestedToken&&generation===instantGeneration&&premiumDisplayKey()===key;
  try{
    const data=await api('instant-scalp',undefined,controller.signal);
    if(!stillCurrent())return;
    const [account,server]=JSON.parse(key);
    if(data.demo?.account!==server+':'+account||!premiumControlReady()){
      markInstantDelayed();return;
    }
    instantCurrent=true;drawInstant(data);
  }catch(error){
    if(!stillCurrent())return;
    if(error.status===401)clearSession();
    else markInstantDelayed(error.message+' · reconnecting.');
  }finally{clearTimeout(timeout);instantLoading=false;}
}
instantPanel.querySelector('#instantMode').onchange=drawInstantMode;
setInterval(()=>{
  if(instantData&&!document.hidden&&location.hash==='#instant')renderInstantPositions();
},500);
instantPanel.querySelector('#adaptiveExitRun').onclick=async()=>{
  if(instantPending||!instantCurrent||!instantControlReady()||!instantData||instantData.demo?.armed||
     $('adaptiveExitRun').disabled||$('instantMode').value!=='demo')return;
  const account=instantData.demo?.account;
  if(!expectedAccount||account!==expectedAccount.server+':'+expectedAccount.account)return;
  const generation=++instantGeneration,auth=token;
  instantPending=true;drawInstantMode();
  try{
    const adaptive_exit_review=await api('instant-history',{account,kind:'adaptive_exit'});
    if(generation===instantGeneration&&auth===token&&instantData)drawInstant({...instantData,adaptive_exit_review});
  }catch(error){notice(error.message);}
  finally{instantPending=false;drawInstantMode();await pollInstant(true);}
};
instantPanel.querySelector('#instantTrainHistory').onclick=async()=>{
  if(instantPending||!instantCurrent||!instantControlReady()||!instantData||instantData.demo?.armed||
     $('instantTrainHistory').disabled||$('instantMode').value!=='demo'||$('instantProfile').value!=='superficial')return;
  const account=instantData.demo?.account;
  if(!expectedAccount||account!==expectedAccount.server+':'+expectedAccount.account)return;
  const generation=++instantGeneration,auth=token;
  instantPending=true;drawInstantMode();
  try{
    const history_training=await api('instant-history',{account});
    if(generation===instantGeneration&&auth===token&&instantData)drawInstant({...instantData,history_training});
  }catch(error){notice(error.message);}
  finally{instantPending=false;drawInstantMode();await pollInstant(true);}
};
instantPanel.querySelector('#instantSave').onclick=async()=>{
  if(instantPending||!instantCurrent||!instantControlReady()||!instantData||instantData.demo?.armed)return;
  const options=sizingForm(),error=sizingError(options);
  if(error){notice(error);return;}
  if(!expectedAccount||options.account!==expectedAccount.server+':'+expectedAccount.account){notice('Refresh the connected account.');return;}
  const generation=++instantGeneration,auth=token;
  instantPending=true;drawInstantMode();
  try{
    if(options.demo_budget){
      if(!confirm('Save '+options.demo_budget+'% as the daily loss budget for Instant Demo on '+options.account+'? This replaces the standard account ceiling for this engine and permits larger losses. No orders will be armed.'))return;
      options.confirm_budget='DEMO-'+options.demo_budget;
    }
    const demo=await api('instant-settings',options);
    if(generation!==instantGeneration||auth!==token||!instantData)return;
    instantPending=false;instantDraftDirty=false;drawInstant({...instantData,demo});
    notice('Demo settings saved. Existing attempts kept; no orders armed.');
  }catch(error){notice(error.message);}
  finally{instantPending=false;drawInstantMode();await pollInstant(true);}
};
async function instantBatchAction(symbol){
  const d=instantData?.demo,b=d?.batch_markets?.[symbol];
  if(instantPending||!d?.armed)return;
  if(symbol&&(!instantCurrent||!instantControlReady()||b?.phase!=='awaiting_approval'||!b.id||!(['127.0.0.1','localhost'].includes(location.hostname)||globalThis.aurumPrivateControls===true)||d.account!==expectedAccount?.server+':'+expectedAccount?.account))return;
  const batches=symbol?Number(instantPanel.querySelector('#batch'+symbol).value):0;
  if(symbol&&(![1,5,10].includes(batches)||!confirm('Approve '+symbol+(d.real_account?' on MT5 REAL MONEY · ':' on MT5 Demo · ')+d.account+'? Up to '+batches+' batches of '+(symbol==='BTCUSDm'?(d.btc_count??d.count):d.count)+' positions each. '+(d.zones?'Adaptive zones · recovery entries and protected holds up to 3 hours. ':d.adaptive?'Adaptive TP 1.5R / 2R · up to 300s. ':'Original exits. ')+'Each needs a fresh signal. The other market keeps its own allowance. '+(d.real_account?'Approval expires on restart.':'Unused approvals resume on this demo account after restart or update.'))))return;
  const approval=symbol&&d.real_account?reviewRealScalper('Instant',d.account):{confirm:'DEMO'};
  if(!approval)return;
  instantGeneration++;instantPending=true;drawInstantMode();
  try{
    await api(symbol?'instant-next-batch':'instant-demo',symbol?{account:d.account,approval:b.id,batches,...approval}:{armed:false});
    notice(symbol?'Instant Scalp · '+symbol+' · '+batches+' approved. Waiting for a fresh signal.':'Instant entries stopped. Existing owned positions remain protected.');
  }catch(error){notice(error.message);}
  finally{instantPending=false;await pollInstant(true);}
}
for(const symbol of ['XAUUSDm','BTCUSDm']){
  instantPanel.querySelector('#approve'+symbol).onclick=()=>instantBatchAction(symbol);
  instantPanel.querySelector('#pause'+symbol).onclick=async()=>{
    const d=instantData?.demo,lane=d?.batch_markets?.[symbol];
    if(instantPending||!d?.armed||!lane?.token||!lane.remaining)return;
    instantGeneration++;instantPending=true;drawInstantMode();
    try{
      await api('instant-pause-market',{account:d.account,symbol,token:lane.token});
      notice(symbol+' paused. Existing positions remain managed. Other approvals unchanged.');
    }catch(error){notice(error.message);}
    finally{instantPending=false;await pollInstant(true);}
  };
}
instantPanel.querySelector('#instantEndSession').onclick=()=>instantBatchAction(null);
instantPanel.querySelector('#instantManage').onclick=async()=>{
  const account=instantData?.demo?.account,approval=reviewRealScalper('Instant',account,true);
  if(!approval)return;
  try{await api('instant-manage',{account,...approval});await pollInstant(true);}
  catch(error){notice(error.message);}
};
instantPanel.querySelector('#instantDemo').onclick=async()=>{
  if(instantPending||!instantData)return;
  const real=instantData.demo?.real_account;
  const arm=!instantData.demo?.armed;
  if(arm&&(!instantCurrent||!instantControlReady()))return;
  const options=sizingForm();
  if(arm&&sizingError(options)){notice(sizingError(options));return;}
  if(arm&&(!expectedAccount||options.account!==expectedAccount.server+':'+expectedAccount.account)){notice('Refresh the connected account.');return;}
  const adaptive=$('instantAdaptive').value==='on',zones=$('instantAdaptive').value==='zones';
  const batches={XAUUSDm:Number($('batchXAUUSDm').value),BTCUSDm:Number($('batchBTCUSDm').value)};
  if(arm&&!confirm((real?'Arm MT5 REAL MONEY for Gold and Bitcoin? ':'Arm MT5 DEMO for Gold and Bitcoin? ')+(options.profile==='superficial'?'Superficial Mode, 2m + 3m confirmation. ':'Standard. ')+(zones?'Experimental. The three-day replay lost money. Adaptive zones adds confirmed pullback entries, variable stops and quick 1–1.25R or 1.5–5R targets with protected holds up to 3 hours. ':adaptive?'Experimental adaptive TP 1.5R / 2R, protected holds up to 300s. ':'Original exits. ')+'Positions per group: Gold '+options.count+', Bitcoin '+options.btc_count+'. '+(options.loss_brake?'30-minute pause after 3 losing batches. ':'')+(options.triangle?'M2 triangle fallback enabled. ':'')+options.sizing+' sizing, '+(options.max_lot??'automatic')+' per position, '+'group cap in lots: Gold '+marketSizing(options,'XAUUSDm').group_lots+', Bitcoin '+marketSizing(options,'BTCUSDm').group_lots+', '+(instantData.demo.fixed_usd?usdSummary(instantData.demo.fixed_usd)+' ':options.group_risk_percent+'% group equity risk, '+(options.demo_budget?options.demo_budget+'% elevated daily budget replacing the standard guard for Instant Scalp only. ':options.daily_risk_percent+'% daily guard subject to account limit. '))+'Cooldowns Gold '+options.gold_pause+'s, Bitcoin '+options.btc_pause+'s. '+(options.gold_share==null?'Shared budget. ':'Gold '+options.gold_share+'%, Bitcoin '+(100-options.gold_share)+'%. ')+(options.auto_reduce?'Smaller groups at minimum lots allowed. ':'Full groups only. ')+options.day_limit+' daily position attempts. Gold batches: '+batches.XAUUSDm+'. Bitcoin batches: '+batches.BTCUSDm+'. Both markets may open positions at the same time. '+(real?'Live approvals expire on restart.':'Unused approvals resume after restart or update on this demo account. Stop entries to cancel.')))return;
  const approval=arm&&real?reviewRealScalper('Instant',options.account):{confirm:'DEMO'};
  if(!approval)return;
  instantGeneration++;instantPending=true;drawInstantMode();
  try{
    await api('instant-demo',arm?{...options,confirm_budget:options.demo_budget?'DEMO-'+options.demo_budget:null,batches,adaptive,zones,armed:true,...approval}:{armed:false});
    notice(arm?'Instant armed. Waiting for eligible signals.':'Instant entries stopped.');
  }catch(error){notice(error.message);}
  finally{instantPending=false;await pollInstant(true);}
};

const hub=document.createElement('div');
hub.className='engine-hub';
const hubNames=['Main','Scalp','Instant'];
const hubSources=['Aurum Main','Aurum Scalp','Aurum Instant Scalp'];
hub.innerHTML='<article class="hub-top"><div class="aurum-bot compact" data-bot-host="hub"></div><div><strong id="hubAccount">Connecting to MT5…</strong><p id="hubGate" role="status">Checking account exposure</p></div><button class="hub-alert" id="hubStop">Stop all entries</button></article>'+
  '<div class="hub-stack">'+hubNames.map((name,i)=>'<article style="--accent:'+['#ecc477','#67d8c3','#9aabff'][i]+'"><div class="hub-line"><h2>Aurum '+name+'</h2><span class="hub-state" id="hs'+i+'">Checking</span></div><small id="hm'+i+'"></small><div class="hub-metric"><span id="hp'+i+'">—</span><b id="hn'+i+'">—</b></div><small id="hw'+i+'"></small><div id="hf'+i+'"></div><p id="hr'+i+'"></p><div class="hub-actions"><button id="hb'+i+'" disabled>Checking…</button><a href="#'+['trading','scalp','instant'][i]+'">Controls →</a></div></article>').join('')+'</div>'+
  '<article id="hubRiskPanel" hidden><h3>Demo risk budgets <small>UTC day</small></h3><p id="hubRiskSummary"></p><div class="section-toolbar"><label>Account safety limit<select id="hubCap"><option value="0">Original shared budgets</option><option value="1">Separate bots · 1% account stop</option><option value="3">Separate bots · 3% account stop</option><option value="5">Separate bots · 5% account stop</option></select></label><button id="saveHubCap" disabled>Save demo budgets</button></div><small>Each bot uses its own result. Main and Scalp use the standard daily percentage separately. Instant uses its saved daily percentage. The account stop includes manual trades and replaces the shared daily percentage in separate mode. Equity, margin, drawdown and order checks still apply. Disarm all engines and wait for no positions or orders to edit.</small></article>'+
  '<div class="hub-bottom"><article><div class="hub-line"><h2>Combined results</h2><strong id="hubNet">—</strong></div><small id="hubWindow"></small><canvas class="hub-chart" id="hubChart" height="180" width="640"></canvas><p id="hubLimits"></p></article><article><h2>Execution activity</h2><div class="hub-activity" id="hubEvents"></div></article></div><p id="hubNotice" role="status"></p>';
let hubState=null,hubBusy=false,hubLoading=false,hubVersion=0;
function hubResults(h){
  const trades=h.deals||[], groups=new Map(),completed=[];
  for(const d of trades){
    if(!d.position_id)continue;
    const k=d.symbol+':'+d.position_id;
    if(!groups.has(k))groups.set(k,[]);
    groups.get(k).push(d);
  }
  const owners=new Map();
  for(const rows of groups.values()){
    const ins=rows.filter(d=>d.event==='Entry'),outs=rows.filter(d=>['Exit','Close by'].includes(d.event));
    const idx=hubSources.indexOf(ins[0]?.source);
    if(idx<0||ins.some(d=>d.source!==hubSources[idx]))continue;
    for(const d of rows)owners.set(d.ticket,idx);
    const sum=a=>a.reduce((n,d)=>n+d.volume,0);
    if(!outs.length||rows.length!==ins.length+outs.length||Math.abs(sum(ins)-sum(outs))>1e-7)continue;
    completed.push({idx,net:rows.reduce((n,d)=>n+d.net,0),time:Math.max(...outs.map(d=>d.time))});
  }
  completed.sort((a,b)=>a.time-b.time);
  const money=n=>(n>0?'+':'')+n.toFixed(2)+' '+(h.currency||'');
  const values=[0];
  for(const d of completed)values.push(values[values.length-1]+d.net);
  setText('hubNet',completed.length?money(values[values.length-1]):'—');
  setText('hubWindow',!h.updated?'Waiting for fresh MT5 history':completed.length?completed.length+' completed positions · latest '+trades.length+' account deals':'No complete engine positions in recent history');
  const c=$('hubChart'),ctx=c.getContext('2d');ctx.clearRect(0,0,c.width,c.height);c.hidden=!completed.length;c.style.display=completed.length?'block':'none';
  if(completed.length){
    const lo=Math.min(...values),hi=Math.max(...values),y=v=>12+150*(hi-v)/(hi-lo||1);
    ctx.strokeStyle='#78899c88';ctx.setLineDash([6,6]);ctx.beginPath();ctx.moveTo(0,y(0));ctx.lineTo(640,y(0));ctx.stroke();ctx.setLineDash([]);
    ctx.beginPath();values.forEach((v,i)=>ctx.lineTo(4+i*632/completed.length,y(v)));ctx.lineWidth=3;ctx.strokeStyle=values.at(-1)>=0?'#67d8c3':'#ff938b';ctx.stroke();
    const g=ctx.createLinearGradient(0,0,0,180);g.addColorStop(0,ctx.strokeStyle+'40');g.addColorStop(1,ctx.strokeStyle+'00');ctx.lineTo(636,180);ctx.lineTo(4,180);ctx.fillStyle=g;ctx.fill();
  }
  for(let i=0;i<3;i++){
    const rows=completed.filter(d=>d.idx===i);
    setText('hn'+i,rows.length?money(rows.reduce((n,d)=>n+d.net,0)):'—');
    const gains=rows.reduce((sum,row)=>sum+Math.max(0,row.net),0);
    const losses=rows.reduce((sum,row)=>sum+Math.max(0,-row.net),0);
    const stats=rows.length?' · Average net '+money((gains-losses)/rows.length)+' · Profit factor '+(losses?(gains/losses).toFixed(2):'—'):'';
    setText('hw'+i,rows.length?Math.round(100*rows.filter(d=>d.net>0).length/rows.length)+'% wins · '+rows.filter(d=>d.net>0).length+' won / '+rows.filter(d=>d.net<0).length+' lost'+stats:'No completed positions in view');
    setText('hp'+i,h.updated?h.positions.filter(p=>p.source===hubSources[i]).length+' open · '+rows.length+' closed':'Awaiting MT5');
  }
  const list=$('hubEvents');list.replaceChildren();
  for(const d of trades.filter(d=>owners.has(d.ticket)||hubSources.includes(d.source)).slice(0,6)){
    const row=document.createElement('div');
    for(const [tag,value] of [['time',new Date(d.time*1000).toLocaleTimeString()],['span',hubNames[owners.get(d.ticket)??hubSources.indexOf(d.source)]+' · '+d.symbol],['b',d.event+' '+d.volume]]){
      const el=document.createElement(tag);el.textContent=value;row.append(el);
    }
    list.append(row);
  }
  if(!list.children.length)list.textContent=h.updated?'No recent engine executions.':'Waiting for MT5 history.';
}
function showDemoRisk(h,local,on){
  const panel=$('hubRiskPanel'),r=h.demo_risk;
  if(!panel)return;
  panel.hidden=!h.demo||!r;
  if(panel.hidden){panel.dataset.key='';setText('hubRiskSummary','');return}
  const select=$('hubCap'),key=JSON.stringify([h.account,r.cap]);
  if(panel.dataset.key!==key){panel.dataset.key=key;select.value=String(r.cap||0)}
  const locked=!local||!r.owners||hubBusy||on.some(Boolean)||h.pending||h.positions?.length||h.orders?.length;
  select.disabled=$('saveHubCap').disabled=!!locked;
  if(!r.owners){setText('hubRiskSummary','Waiting for verified MT5 ownership and daily history.');return}
  const cash=n=>n.toFixed(2)+' '+h.currency;
  const left=(pct,net)=>cash(Math.max(0,r.opening*pct/100+net));
  const instant=h.instant.demo_budget||Math.min(r.standard,h.instant.daily_risk_percent??0.5);
  const lines=hubNames.map((name,i)=>{
    if(i===2&&h.instant.locked)return 'Instant · Premium locked';
    const pct=i===2?instant:r.standard;
    return name+' '+cash(r.owners[i])+(r.cap?' · '+left(pct,r.owners[i])+' left ('+pct+'%)':'');
  });
  lines.push('Manual '+cash(r.owners[3]),'Account net '+cash(r.net));
  setText('hubRiskSummary',(r.cap?'Separate budgets · Account safety '+r.cap+'% · '+left(r.cap,r.net)+' left before open risk':'Shared daily results')+' — '+lines.join(' | '));
}
hub.querySelector('#saveHubCap').onclick=async()=>{
  const h=hubState,select=$('hubCap');
  if(hubBusy||!h?.demo_risk||select.disabled)return;
  const cap=Number(select.value)||null;
  if(!confirm('Demo '+h.account+' · '+(cap?'Use separate bot budgets with a shared '+cap+'% account safety stop? This replaces the existing shared daily percentage and may allow more loss.':'Return to the original shared daily budgets?')+' Today’s results still count. No bot will be armed.'))return;
  hubBusy=true;hubVersion++;select.disabled=$('saveHubCap').disabled=true;
  try{
    await api('demo-risk',{account:h.account,previous:h.demo_risk.cap,cap,confirm:'DEMO-'+(cap||0)});
    setText('hubNotice','Demo budgets saved. All engines remain disarmed.');
  }catch(err){setText('hubNotice',err.message)}
  finally{hubBusy=false;pollHub()}
};
function drawHub(h,research){
  const d=h.instant,local=(['127.0.0.1','localhost'].includes(location.hostname)||globalThis.aurumPrivateControls===true);
  const on=[h.main||h.broker,!!h.scalp,d.armed];
  showDemoRisk(h,local,on);
  const busy=h.pending||d.receipt_blocked||d.legacy_pending;
  const exposed=h.positions?.length||h.orders?.some(o=>o.blocks_aurum!==false);
  setText('hubAccount',!h.connected?'MT5 disconnected':mt5Label(h.account_type)+' · '+h.account+' · '+[h.main,!!h.scalp,d.armed].filter(Boolean).length+' active');
  setText('hubGate',!local?'Arming requires the host’s private HTTPS link and matching Tailscale sign-in.':h.training?.blocks_entries?'Training in progress. Open Scalp and Instant positions stay managed. New entries wait until training finishes.':!h.updated?'Waiting for current broker inventory':busy?'Entry hold · '+(h.pending||'Instant')+' awaiting broker reconciliation':exposed?'Gold / Bitcoin · '+h.positions.length+' positions · '+h.orders.length+' pending · Instant checks each market':h.orders?.length?'Manual pending orders are independent · one Instant batch per market':'Gold and Bitcoin clear · one Instant batch per market');
  setText('hubLimits',h.fixed_usd?usdSummary(h.fixed_usd):h.demo_risk?.cap?'Separate demo budgets · Account safety '+h.demo_risk.cap+'% · Main and Scalp risk per entry '+h.risk+'% · Instant attempts '+(d.budget?.positions_today??'—')+' / '+(d.budget?.day_limit??'—'):'Main & Scalp · '+h.risk+'% risk per entry. Account · '+h.daily+'% standard daily limit. Instant · '+(d.demo_budget?d.demo_budget+'% elevated daily budget · ':'')+(d.budget?.positions_today??'—')+' / '+(d.budget?.day_limit??'—')+' daily attempts.');
  const reasons=[h.main_reason||'Waiting for strategy data.',h.scalp?h.scalp_reason||'Waiting for the next M1 signal.':h.access?.enabled?'Ready for the selected M1 strategy.':'Enable Scalp in Controls first.',d.conflict||d.message||'Waiting for broker data.'];
  const labels=[(h.symbols||[]).join(' · ')||'Active strategy','XAUUSDm · BTCUSDm · '+(h.scalp||scalpVariant.value),(d.profile==='superficial'?'Superficial Mode · ':'')+'Gold × '+d.count+' · Bitcoin × '+(d.btc_count??d.count)+' per group'];
  for(let i=0;i<3;i++){
    const paper=i===0&&h.main&&!h.broker;
    const lanes=Object.values(d.batch_markets||{});
    const batchHold=i===2&&lanes.length&&!lanes.some(l=>l.phase==='ready')&&lanes.find(l=>l.phase==='awaiting_approval'||l.phase==='managing');
    const peerOnly=i===2&&lanes.some(l=>l.phase==='managing')&&!h.pending&&!d.receipt_blocked&&!d.legacy_pending&&h.positions?.every(p=>p.source==='Aurum Instant Scalp')&&!h.orders?.some(o=>o.blocks_aurum!==false);
    const hold=on[i]&&!paper&&(((busy||exposed)&&!peerOnly)||!h.updated||batchHold);
    const el=$('hs'+i);el.className='hub-state '+(hold?'wait':on[i]?'on':'');
    el.textContent=i===0&&!h.main&&h.broker?'Disarmed':!on[i]?'Off':paper?'Paper':batchHold?(batchHold.phase==='awaiting_approval'?'Awaiting approval':'Managing batch'):hold?'Entry hold':i===0&&!h.main_demo?'Broker':h.demo?'Demo armed':'Real armed';
    setText('hm'+i,labels[i]);setText('hr'+i,reasons[i]);
    const b=$('hb'+i);b.textContent=on[i]?(i===0&&!h.main?'Turn off order mode':'Stop entries'):h.demo?'Arm demo':i===0?'Use Main controls':h.account_type==='real'?'Review in Controls':'Analysis only';
    if(!on[i]&&h.connected&&!h.demo){
      setText('hr'+i,i===0?'Open Controls to review Main order settings.':h.account_type==='real'?'Open Controls to review real-money orders.':'Verify MT5 account type.');
      b.disabled=true;
      continue;
    }
    if(i===2&&d.locked){
      setText('hm2',d.link_paused?'MT5 offline · batch approvals retained':'Premium required');
      b.disabled=!on[i];
      if(!on[i]){el.textContent='Locked';b.textContent='Premium required'}
      continue;
    }
    if(i===2&&!on[i]&&d.daily_guard?.blocked){
      const g=d.daily_guard;
      el.textContent='Daily limit reached';el.className='hub-state wait';
      setText('hr2',g.unverified?g.reason:g.reason+` Manual ${g.manual.toFixed(2)} · Instant ${g.instant.toFixed(2)} · Other ${g.other.toFixed(2)}`);
      b.disabled=true;
      continue;
    }
    b.disabled=hubBusy||(!on[i]&&(!local||!h.connected||!h.updated||!h.demo||!h.allowed||!!busy||
      (i===1&&!h.access?.enabled)||(i===2&&!!d.conflict)||(i!==0&&h.broker&&!h.main_demo)));
  }
  const meters=$('hf2');meters.replaceChildren();
  for(const symbol of ['XAUUSDm','BTCUSDm']){
    const r=research?.markets?.[symbol]?.readiness;
    const n=r?.available&&r.evaluated&&Number.isInteger(r.passed)&&Math.abs(liveClock()-r.as_of)<=4?r.passed:null;
    const label=document.createElement('small');label.textContent=(symbol==='BTCUSDm'?'Bitcoin':'Gold')+' · '+(n??'—')+' / 6';meters.append(label);
    const bar=document.createElement('div');bar.className='hub-bar';
    for(let i=0;i<6;i++){const seg=document.createElement('i');if(i<n)seg.className='pass';bar.append(seg)}
    meters.append(bar);
  }
  const signature=JSON.stringify([h.account,h.currency,h.updated,h.deals]);
  if($('hubChart')._history!==signature){
    hubResults(h);
    $('hubChart')._history=signature;
  }
  if(typeof syncAurumBot==='function')syncAurumBot();
}
async function pollHub(){
  if(!token||document.hidden||location.hash!=='#engines'||hubBusy||hubLoading)return;
  const version=hubVersion,auth=token;hubLoading=true;
  try{
    const h=await refreshRead('engine-hub');
    const r=h.instant.locked?null:h;
    if(version!==hubVersion||auth!==token)return;
    hubState=h;drawHub(h,r);
  }catch(err){hubState=null;$('saveHubCap').disabled=$('hubCap').disabled=true;setText('hubRiskSummary','Waiting for current demo history.');setText('hubGate','Status unavailable · '+err.message);for(let i=0;i<3;i++)$('hb'+i).disabled=true;}
  finally{hubLoading=false}
}
async function hubControl(i){
  if(hubBusy||(!hubState&&i!==-1))return;
  const h=hubState,arm=i>=0&&![h.main||h.broker,!!h.scalp,h.instant.armed][i];
  if(arm&&!confirm('Arm Aurum '+hubNames[i]+' on MT5 DEMO '+h.account+'? '+(i===2?(h.instant.profile==='superficial'?'Superficial Mode, protected holds up to 180s. ':'Standard. ')+(h.instant.loss_brake?'30-minute pause after 3 losing batches. ':'')+(h.instant.triangle?'M2 triangle fallback enabled. ':'')+'Gold × '+h.instant.count+', Bitcoin × '+(h.instant.btc_count??h.instant.count)+' per group. '+(h.instant.gold_share==null?'Shared risk. ':'Gold '+h.instant.gold_share+'%, Bitcoin '+(100-h.instant.gold_share)+'%. ')+(h.instant.auto_reduce?'Smaller groups allowed. ':'Full groups only. ')+h.instant.sizing+' sizing: '+(h.instant.max_lot??'automatic')+' each, group cap '+h.instant.group_lots+' lots; '+(h.instant.group_risk_percent??0.1)+'% group equity risk; '+(h.instant.demo_budget?h.instant.demo_budget+'% elevated daily budget replacing the standard guard for Instant Scalp only. ':(h.instant.daily_risk_percent??0.5)+'% daily guard subject to account limit. ')+'Cooldowns Gold '+(h.instant.gold_pause??5)+'s, Bitcoin '+(h.instant.btc_pause??5)+'s. '+(h.instant.day_limit??120)+' daily position attempts. ':i===1?'Gold and Bitcoin · Strategy: '+scalpVariant.value+'. ':'')+(i===2?'Original exits. One batch per market. Unused approvals resume after restart or update on this demo account. Both can open together. Choose adaptive exits or more batches in Instant Scalp.':'Orders may be sent automatically.')))return;
  hubBusy=true;hubVersion++;
  try{
    if(i===-1)await api('settings',{armed:false});
    if(i===0)await api('hub-main',arm?{armed:true,confirm:'DEMO',account:h.account}:{armed:false});
    if(i===1)await api('scalp-demo',{variant:arm?scalpVariant.value:null,account:h.account});
    if(i===2)await api('instant-demo',arm?{armed:true,batches:{XAUUSDm:1,BTCUSDm:1},demo_budget:h.instant.demo_budget??null,confirm_budget:h.instant.demo_budget?'DEMO-'+h.instant.demo_budget:null,gold_pause:h.instant.gold_pause??5,btc_pause:h.instant.btc_pause??5,count:h.instant.count,btc_count:h.instant.btc_count??h.instant.count,gold_share:h.instant.gold_share??null,auto_reduce:!!h.instant.auto_reduce,max_lot:h.instant.max_lot??null,group_lots:h.instant.group_lots,sizing:h.instant.sizing,auto_group:!!h.instant.auto_group,group_risk_percent:h.instant.group_risk_percent??0.1,daily_risk_percent:h.instant.daily_risk_percent??0.5,profile:h.instant.profile||'standard',triangle:!!h.instant.triangle,day_limit:h.instant.day_limit,confirm:'DEMO',account:h.account}:{armed:false});
    setText('hubNotice',arm?'Demo requested. Checking broker readiness.':'Entries stopped. Existing positions were not closed.');
  }catch(err){setText('hubNotice',err.message)}
  finally{hubBusy=false;await pollHub();await refresh()}
}
// The hub is detached until appViews mounts its section.
for(let i=0;i<3;i++)hub.querySelector('#hb'+i).onclick=()=>hubControl(i);
hub.querySelector('#hubStop').onclick=()=>hubControl(-1);
setInterval(()=>{if(!document.hidden)pollHub()},3000);
const trendPanel=document.createElement('article');
trendPanel.innerHTML='<h2>Live trendlines <small>M1 with M5 confirmation</small></h2>'+
  '<p>Gold and Bitcoin · Hover or touch a candle for OHLC. Live bars show bids observed since opening this view. Signals use completed candles only.</p>'+
  '<div id="trendGold"></div><hr><div id="trendBTC"></div>'+
  '<details><summary>How to read this study</summary><p>The live candle samples dashboard ticks and can differ from MT5. The channel gauge compares the bid with the last confirmed boundaries. Negative distances mean price crossed that edge. The two colored boundaries show M1 structure. The original M1 signal, replay and learning results below the chart still use the single selected line. A close away from the line can confirm a bounce or a sweep reclaim. A close through it needs a later retest from the opposite side. The last completed M5 close must agree with the direction relative to three M5 bars earlier.</p>'+
  '<p>Levels are estimates at signal close. Replay enters at the following open and uses the recorded spread, a 12-bar time limit and stop first if both levels are hit. One simulated position per market. Results exclude fees, swap and slippage. R is the initial price risk. Only setups with the full follow-up window are counted.</p><p>Aurum Intelligence reviews up to 60 days of local examples on the first fresh M1 close each UTC day. It compares four exit plans with an extra 0.03R cost allowance. Filtered setups are logged separately. A candidate must pass three chronological tests, then a prospective simulation over at least three days. A deteriorating research model reverts to the original rules. Chart levels and recent replay always use the original plan. No changes are made to trading engines.</p></details>';
// The live bar uses only bids observed in this view. It never enters the closed-bar study.
function trendNode(tag,cls,value){
  const el=document.createElement(tag);
  el.className=cls;
  if(value!=null)el.textContent=value;
  return el;
}
function trendTiles(host,labels){
  const grid=trendNode('div','tl-tiles');
  const cells=labels.map(label=>{
    const cell=trendNode('div','tl-tile'),number=trendNode('b','','—');
    cell.append(trendNode('span','',label),number);
    grid.append(cell);
    return number;
  });
  host.append(grid);
  return cells;
}
function trendValue(el,value,tone){
  if(el.textContent!==value)el.textContent=value;
  if(tone!==undefined&&el.className!==tone)el.className=tone;
}
function trendTime(seconds){
  const n=Math.max(0,Math.ceil(seconds));
  return Math.floor(n/60)+':'+String(n%60).padStart(2,'0');
}
function trendChart(r,symbol,frame='M1',host,closeTime,active){
  const canvas=document.createElement('canvas');
  canvas.style.cssText='display:block;width:100%;height:clamp(232px,31vw,364px);border-radius:12px;background:#101822;touch-action:pan-y';
  canvas.setAttribute('role','img');
  canvas.setAttribute('aria-label',symbol+' '+frame+' · '+r.line+' · '+(r.status||'Closed candles with live bid when available'));
  const ctx=canvas.getContext('2d'),bars=r.candles,last=bars.length-1;
  const edges=r.edges||{legacy:{...r,touches:[r.start,r.pivot]}};
  const levels=r.direction?[[r.entry,'Entry','#92bfff'],[r.stop,'SL','#ff9292'],[r.target,'TP','#64e4bc']]:[];
  const values=[...bars.flatMap(b=>[b[1],b[2]]),...Object.values(edges).flatMap(e=>[e.first,e.last]),...levels.map(l=>l[0])].filter(Number.isFinite);
  const floor=Math.min(...values),ceiling=Math.max(...values);
  const duration={M1:60,M15:900,H1:3600}[frame],fmt=v=>priceText(symbol,v);
  let live=null,hover=-1,width=0,height=0,step=0;
  function line(a,b,c,d,col,weight=1){
    ctx.strokeStyle=col;ctx.lineWidth=weight;ctx.beginPath();ctx.moveTo(a,b);ctx.lineTo(c,d);ctx.stroke();
  }
  function paint(){
    width=canvas.clientWidth||720;height=canvas.clientHeight||280;
    const ratio=Math.min(2,globalThis.devicePixelRatio||2);
    if(canvas.width!==Math.round(width*ratio)||canvas.height!==Math.round(height*ratio)){
      canvas.width=Math.round(width*ratio);canvas.height=Math.round(height*ratio);
    }
    ctx.setTransform(ratio,0,0,ratio,0,0);
    ctx.clearRect(0,0,width,height);ctx.setLineDash([]);
    const lo=live?Math.min(floor,live[2]):floor,hi=live?Math.max(ceiling,live[1]):ceiling;
    const axis=width-(width<450?74:92),bottom=height-30;
    step=(axis-16)/(last+2);
    const y=p=>bottom-(bottom-20)*(p-lo)/(hi-lo||1),x=i=>8+i*step;
    const valueAt=(e,i)=>e.first+(e.last-e.first)*(i-e.start)/(last-e.start||1);
    ctx.font=(width<450?'10':'12')+'px Segoe UI, sans-serif';
    for(let i=0;i<=4;i++){
      const p=lo+(hi-lo)*i/4;
      line(6,y(p),axis,y(p),'#273646');
      if(!live||Math.abs(y(p)-y(live[3]))>17){
        ctx.fillStyle='#b9c7d6';ctx.fillText(fmt(p),axis+6,y(p)+4,width-axis-9);
      }
    }
    if(edges.upper&&edges.lower){
      const i=Math.max(edges.upper.start,edges.lower.start);
      ctx.fillStyle='rgba(96,165,250,.09)';
      ctx.beginPath();ctx.moveTo(x(i),y(valueAt(edges.upper,i)));
      ctx.lineTo(x(last),y(edges.upper.last));ctx.lineTo(x(last),y(edges.lower.last));
      ctx.lineTo(x(i),y(valueAt(edges.lower,i)));ctx.closePath();ctx.fill();
    }
    function candle([o,h,l,c],i){
      const color=c>=o?'#54cfb4':'#eb8585';
      line(x(i),y(h),x(i),y(l),color);
      line(x(i),Math.min(y(o),y(c)),x(i),Math.max(y(o),y(c))+1,color,Math.max(1,step*.56));
    }
    bars.forEach(candle);
    for(const [key,e] of Object.entries(edges)){
      const color=key==='lower'?'#62cfff':'#ffd17e';
      line(x(e.start),y(e.first),x(e.pivot),y(valueAt(e,e.pivot)),color,2);
      ctx.setLineDash([5,3]);
      line(x(e.pivot),y(valueAt(e,e.pivot)),x(last),y(e.last),color,2);
      ctx.setLineDash([]);
      for(const i of e.touches){
        ctx.fillStyle=color;ctx.beginPath();ctx.arc(x(i),y(valueAt(e,i)),3,0,2*Math.PI);ctx.fill();
      }
    }
    ctx.setLineDash([4,3]);
    for(const [price,label,color] of levels){
      line(x(51),y(price),axis,y(price),color,1.5);
      ctx.fillStyle=color;ctx.fillText(label,x(51)-31,y(price)+3);
    }
    if(live){
      const bid=live[3],pos=y(bid),color=bid>=bars[last][3]?'#64e4bc':'#ff9292';
      line(6,pos,axis,pos,color);
      ctx.setLineDash([]);candle(live,last+1);
      ctx.fillStyle=color;ctx.fillRect(axis,pos-10,width-axis,20);
      ctx.fillStyle='#101822';ctx.fillText(fmt(bid),axis+6,pos+4,width-axis-9);
    }
    if(hover>=0)line(x(hover),10,x(hover),bottom,'#d8e6f8');
    ctx.fillStyle='#b9c7d6';
    ctx.fillText(last+1+' closed candles  /  '+frame,10,height-9);
    if(live)ctx.fillText('Live bid',axis-46,height-9);
  }
  if(!host){paint();return canvas;}
  const fields=trendTiles(host,['Bid','Ask','Spread',frame+' closes in']);
  host.append(canvas);
  const inspect=trendNode('div','tl-inspect'),track=trendNode('div','tl-track'),marker=trendNode('i','');
  const position=trendNode('div','tl-location'),hint=trendNode('div','tl-hint');
  track.append(marker);host.append(inspect);host.append(track);host.append(position);host.append(hint);
  function inspectBar(){
    const bar=hover>=0?bars[hover]:live||bars[last];
    const label=hover>=0?(hover===last?'Last close':(last-hover)+' bars back'):live?'Observed bid':'Last close';
    trendValue(inspect,label+'   ·   O '+fmt(bar[0])+'   H '+fmt(bar[1])+'   L '+fmt(bar[2])+'   C '+fmt(bar[3]));
  }
  canvas.onpointermove=canvas.onpointerdown=event=>{
    const i=Math.round((event.offsetX-8)/step);
    const next=i<0||i>last?-1:i;
    if(hover!==next){hover=next;paint();inspectBar();}
  };
  canvas.onpointerleave=canvas.onpointercancel=()=>{if(hover!==-1){hover=-1;paint();inspectBar();}};
  let seen=0;
  function update(){
    const q=liveData?.quotes?.[symbol],now=liveClock(),end=closeTime+duration;
    const valid=active&&liveData?.premium_tools===true&&accountKey(liveData)===trendlineAccountKey()&&
      quoteFresh(symbol)&&q&&!q.error&&Number.isFinite(q.bid)&&q.bid>0&&
      Number.isFinite(q.ask)&&q.ask>=q.bid&&Number.isFinite(q.time_msc)&&q.time_msc>=seen&&
      q.time_msc/1000>=closeTime&&q.time_msc/1000<end&&now>=closeTime&&now<end;
    const prev=live?.[3],close=bars[last][3];
    if(valid){
      const p=q.bid;
      if(!live)live=[p,p,p,p];
      live[1]=Math.max(p,live[1]);live[2]=Math.min(p,live[2]);live[3]=p;seen=q.time_msc;
      trendValue(fields[0],fmt(p),p>close?'tl-up':p<close?'tl-down':'');
      trendValue(fields[1],fmt(q.ask));trendValue(fields[2],fmt(q.ask-p));
      trendValue(fields[3],trendTime(end-now));
    }else{
      live=null;
      for(const field of fields)trendValue(field,'—');
    }
    if(!width||prev!==live?.[3]||(canvas.clientWidth&&canvas.clientWidth!==width)||(canvas.clientHeight&&canvas.clientHeight!==height)){
      paint();inspectBar();
    }
    const high=edges.upper?.last,low=edges.lower?.last,price=live?.[3]??close;
    const paired=high>low;
    if(Boolean(track.hidden)===paired)track.hidden=!paired;
    if(paired){
      const pc=(price-low)*100/(high-low);
      const left=Math.max(0,Math.min(100,pc))+'%';
      if(marker.style.left!==left)marker.style.left=left;
      const where=pc>100?'Above resistance':pc<0?'Below support':Math.round(pc)+'% through channel';
      trendValue(position,(live?'Bid':'Close')+' · '+where+' · Support Δ '+fmt(price-low)+' · Resistance Δ '+fmt(high-price));
    }else trendValue(position,'Waiting for both channel boundaries');
    trendValue(hint,live?'Live · '+(price>=close?'+':'')+fmt(price-close)+' vs last close · Last tick '+new Date(seen).toISOString().slice(11,19)+' UTC':
      'Closed candles only · waiting for a current quote and matching study');
  }
  (host._trendUpdates??=[]).push(update);
  update();
  return canvas;
}
function showChannel(host,r,symbol,frame,closeTime,active){
  const legend=document.createElement('div');
  legend.className='boundary-key';
  for(const key of ['upper','lower']){
    const e=r.edges?.[key],row=document.createElement('div');
    row.className='boundary-'+key;
    const label=document.createElement('strong'),note=document.createElement('span');
    label.textContent=(key==='upper'?'Upper · Resistance':'Lower · Support')+(e?'   '+priceText(symbol,e.last):'');
    note.textContent=e?e.touches.length+' touches · '+(e.event||'Unpaired')+' · '+(79-e.start)+' bars':'Waiting for confirmed pivots';
    row.append(label,note);legend.append(row);
  }
  host.append(legend);
  trendChart(r,symbol,frame,host,closeTime,active);
  if(Number.isFinite(r.location)){
    const note=document.createElement('p');
    note.className='training-note';
    note.textContent=r.location>100?'Close above resistance':r.location<0?'Close below support':
      'Close '+r.location+'% of the way from support to resistance';
    host.append(note);
  }
}
// Charts may outlive the quote that made them current, but never the paired
// account or authorization. Keep each symbol separate.
let minuteCache=new Map();
function trendlineAccountKey(){return premiumDisplayKey();}
function resetTrendlineCache(){
  minuteCache.clear();higherData=null;higherCurrent.clear();higherGeneration++;
}
function renderTrendline(){
  const key=trendlineAccountKey();
  if(!key){minuteCache.clear();return}
  // Keep the latest verified study for this pairing.
  for(const symbol of ['XAUUSDm','BTCUSDm']){
    const r=liveData?.premium_tools===true&&accountKey(liveData)===key?liveData?.scalp?.markets?.[symbol]?.trendline:null;
    const prior=minuteCache.get(symbol);
    if(prior&&prior.key!==key)minuteCache.delete(symbol);
    if(r?.stats&&Number.isFinite(r.as_of)&&(!prior||prior.key!==key||
        r.as_of>prior.result.as_of||(r.as_of===prior.result.as_of&&quoteFresh(symbol)))){
      minuteCache.set(symbol,{key,result:r});
    }
  }
  if(location.hash!=='#trendline')return;
  for(const [id,name,symbol] of [['trendGold','Gold','XAUUSDm'],['trendBTC','Bitcoin','BTCUSDm']]){
    const el=$(id),market=liveData?.scalp?.markets?.[symbol];
    const current=market?.trendline;
    const r=minuteCache.get(symbol)?.result;
    const fresh=Boolean(quoteFresh(symbol)&&r&&current===r&&market?.trendline_current!==false&&liveClock()>=r.as_of&&liveClock()-r.as_of<60);
    const closed=marketState(symbol)==='closed';
    const reason=closed?'Market closed · last completed M1 chart.':!quoteFresh(symbol)?'Waiting for a fresh '+symbol+' quote.':current?.as_of?'Waiting for the latest M1 close.':current?.status||market?.status||'Collecting candle history.';
    const signature=JSON.stringify([key,fresh,closed,r,reason]);
    if(el._lastStudy===signature){for(const update of el._trendUpdates||[])update();continue;}
    el._trendUpdates=[];
    el.replaceChildren();
    function add(tag,value){const node=document.createElement(tag);node.textContent=value;el.append(node)}
    add('h3',name+' · '+symbol);
    if(!fresh)add('p',r?'Historical snapshot · '+reason:reason);
    if(!r){el._lastStudy=signature;continue}
    if(!fresh)add('small','Last completed M1 close · '+stamp(r.as_of));
    if(r.channel?.edges&&r.candles){
      add('p',r.channel.line+' · '+stamp(r.as_of));
      showChannel(el,{...r.channel,candles:r.candles,direction:0},symbol,'M1',r.as_of,fresh);
    }
    add('p','M1 benchmark · '+(r.line?r.line+' · ':'')+r.status);
    if(fresh&&r.direction)add('strong',(r.direction>0?'BUY':'SELL')+' study · Entry '+priceText(symbol,r.entry)+' · SL '+priceText(symbol,r.stop)+' · TP '+priceText(symbol,r.target));
    if(r.candles&&!r.channel?.edges)trendChart(fresh?r:{...r,direction:0},symbol,'M1',el,r.as_of,fresh);
    const stats=r.stats;
    add('h4','Historical replay · '+r.history+' bars');
    const summary=trendTiles(el,['Completed','Wins','Win rate','Net R']);
    trendValue(summary[0],String(stats.count));trendValue(summary[1],String(stats.wins));
    trendValue(summary[2],stats.count?(100*stats.wins/stats.count).toFixed(1)+'%':'—');
    trendValue(summary[3],stats.net_r.toFixed(2)+'R',stats.net_r>0?'tl-up':stats.net_r<0?'tl-down':'');
    const ai=r.intelligence;
    if(ai){
      add('h4','Aurum Intelligence · '+(ai.active?'Validated research model':'Baseline rules'));
      add('p',ai.decision+(ai.day?' · Reviewed '+new Date(ai.day*1000).toISOString().slice(0,10)+' UTC':''));
      if(ai.validation){
        if(Number.isFinite(ai.samples)){
          const meter=trendNode('progress','tl-learning');
          meter.max=120;meter.value=Math.min(120,ai.samples);
          meter.setAttribute('aria-label','Independent setups reviewed toward 120 minimum');
          el.append(meter);
          add('small',ai.samples+' / 120 independent setups · minimum 3 UTC days');
        }
        add('p',ai.resolved+' resolved observations (90 days) · '+ai.samples+' independent setups at review · '+ai.filtered+' filtered examples');
        const v=ai.validation,f=ai.forward;
        add('p',v.cases?'Walk-forward · '+v.selected+' selected from '+v.cases+' · '+v.net.toFixed(2)+'R · Change vs baseline '+v.gain.toFixed(2)+'R':'Learning requires 120 independent setups over at least three UTC days.');
        if(f)add('p','Forward simulation · '+f.cases+' observed / 30 minimum · '+f.selected+' selected · '+f.net.toFixed(2)+'R');
        if(fresh&&ai.prediction){
          const p=ai.prediction;
          add('p','Research estimate · '+(p.probability*100).toFixed(0)+'% positive · '+p.expected.toFixed(2)+'R expected · '+(p.take?'Study SL '+priceText(symbol,p.stop)+' · TP '+priceText(symbol,p.target):'Skip in simulation'));
        }
      }
    }
    add('h4','Recent replay by setup');
    const rows=Object.entries(stats.by_setup);
    if(!rows.length)add('p','No completed setups in the current replay.');
    for(const [name,item] of rows){
      const row=trendNode('div','tl-setup');
      row.append(trendNode('strong','',name),trendNode('span','',item.count+' setups'),
        trendNode('b',item.net_r>0?'tl-up':item.net_r<0?'tl-down':'',item.net_r.toFixed(2)+'R'));
      el.append(row);
    }
    el._lastStudy=signature;
  }
}
const higherPanel=document.createElement('article');
higherPanel.innerHTML='<h2>Channel analysis <small>Research only · No orders</small></h2>'+
  '<div class="section-toolbar"><label>Market<select id="lineMarket"><option value="XAUUSDm">Gold · XAUUSDm</option><option value="BTCUSDm">Bitcoin · BTCUSDm</option></select></label>'+
  '<label>Entry and confirmation<select id="lineMode"><option value="solo">M15 alone</option><option value="momentum">M15 + H1 momentum</option><option value="line">M15 + H1 trendline</option><option value="strict">M15 + both H1 checks</option><option value="hour">H1 alone</option></select></label></div>'+
  '<div id="lineStudy"></div><details><summary>How the comparison works</summary>'+
  '<p>M15 alone uses a closed 15-minute bounce, sweep reclaim or break and retest. H1 momentum compares the latest completed hour with three hours earlier. H1 line uses an hourly channel slope or a confirmed reaction. Neutral structure gives no direction. Each boundary requires two swing points at least five bars apart, each confirmed by two later closes. Dots mark touches within 0.18 ATR. A close beyond that buffer starts a break. A return within eight bars can confirm a retest or a failed break. Inside the channel, the 1.5R target must fit before the opposite edge. The forming hour is ignored. Main’s existing execution rules stay unchanged.</p>'+
  '<p>Each replay uses its own non-overlapping positions, next-bar open, recorded spread, 0.03R extra assumed cost and a 1.5R signal target. Stop is checked first if both levels are touched. Maximum hold is 24 M15 or 6 H1 candles. R is initial modeled risk. The final 30% refers to elapsed time. The chart uses trading bars across session breaks.</p></details>';
let higherData=null,higherBusy=false,higherCurrent=new Set(),higherGeneration=0;
function drawHigher(){
  const host=$('lineStudy');
  if(!host||location.hash!=='#trendline')return;
  const symbol=$('lineMarket').value,mode=$('lineMode').value;
  const same=higherData&&trendlineAccountKey()===accountKey(higherData);
  const r=same?higherData.markets[symbol]:null;
  const fresh=Boolean(r&&higherCurrent.has(symbol)&&quoteFresh(symbol)&&liveClock()>=r.as_of&&liveClock()-r.as_of<900);
  const closed=marketState(symbol)==='closed';
  const signature=JSON.stringify([symbol,mode,fresh,closed,r,higherData?.account,higherData?.server]);
  if(host.signature===signature){for(const update of host._trendUpdates||[])update();return;}
  host._trendUpdates=[];
  host.replaceChildren();
  const add=(tag,t)=>{const node=document.createElement(tag);node.textContent=t;host.append(node);return node};
  if(!r||r.error){
    add('p',closed?'Market closed · waiting for available historical candles.':r?.error||'Waiting for matching closed candles and replay results.');
  }else{
    const hourly=mode==='hour',plan=hourly?r.h1:r.m15;
    const side=plan?.direction;
    const direction=v=>v>0?'Bullish':v<0?'Bearish':'Neutral or unavailable';
    const passes=hourly||mode==='solo'||(mode==='strict'?r.strict:mode==='momentum'?r.aligned:r.bias===side);
    add('small','M15 close · '+stamp(r.as_of)+'   /   H1 close · '+stamp(r.hour_close));
    add('p','H1 momentum · '+direction(r.momentum)+'   /   H1 structure · '+direction(r.bias));
    if(!fresh)add('h3',closed?'Market closed · Historical snapshot':'Historical snapshot · Waiting for fresh quotes and candles');
    else if(!plan)add('p','Waiting for a complete H1 candle.');
    else if(!side)add('h3',plan.status);
    else if(!passes)add('h3','M15 '+plan.kind+' · H1 confirmation missing');
    else{
      add('h3',(side>0?'BUY':'SELL')+' study · '+(plan.status||plan.kind));
      add('p','Entry '+priceText(symbol,plan.entry)+' · SL '+priceText(symbol,plan.stop)+' · TP '+priceText(symbol,plan.target));
    }
    if(plan?.candles){
      add('p',(hourly?'H1':'M15')+' · '+plan.line);
      showChannel(host,fresh&&passes?plan:{...plan,direction:0},symbol,hourly?'H1':'M15',hourly?r.hour_close:r.as_of,fresh);
    }
    if(!hourly&&mode!=='solo'&&r.h1?.candles){
      add('p','H1 · '+r.h1.line);
      showChannel(host,{...r.h1,direction:0},symbol,'H1',r.hour_close,fresh);
    }
    const c=r.comparison;
    if(c?.rows){
      add('h3','Historical replay');
      add('small',stamp(c.start)+' – '+stamp(c.end));
      const net=x=>x.count?x.net.toFixed(2)+'R':'—';
      const focus=c.rows[['solo','momentum','line','strict','hour'].indexOf(mode)];
      if(focus)add('p',focus.name+' · '+focus.count+' simulations · '+net(focus));
      tradeTable(host,'Two boundaries vs previous single line',['Setup','Dual trades','Dual net','Single trades','Single net','Dual R / trade','Dual drawdown','Dual final 30%'],
        c.rows.map((x,i)=>{
          const old=r.baseline?.rows?.[i];
          return [x.name,x.count,net(x),old?.count??'—',old?net(old):'—',x.average??'—',x.count?x.drawdown.toFixed(2)+'R':'—',net(x.recent)];
        }));
    }else add('p','Collecting history for the replay.');
  }
  host.signature=signature;
}
async function pollHigher(){
  if(!premiumControlReady()||!token||higherBusy||location.hash!=='#trendline'||document.hidden)return;
  const generation=higherGeneration,requestedToken=token,key=trendlineAccountKey();
  if(!key)return;
  const stillCurrent=()=>generation===higherGeneration&&token===requestedToken&&trendlineAccountKey()===key;
  higherBusy=true;
  try{
    const result=await api('trendline-main');
    if(!stillCurrent())return;
    if(accountKey(result)!==key){higherCurrent.clear();return}
    const prior=higherData?.account===result.account&&higherData?.server===result.server?higherData.markets:{};
    const markets={...prior};
    higherCurrent.clear();
    for(const symbol of ['XAUUSDm','BTCUSDm']){
      const r=result.markets?.[symbol];
      if(!r||r.error||!Number.isFinite(r.as_of)||!r.m15)continue;
      if(!markets[symbol]||r.as_of>markets[symbol].as_of||
          (r.as_of===markets[symbol].as_of&&quoteFresh(symbol))){
        markets[symbol]=r;
      }
      if(markets[symbol]===r||JSON.stringify(markets[symbol])===JSON.stringify(r))higherCurrent.add(symbol);
    }
    higherData={account:result.account,server:result.server,markets};
  }catch(err){
    if(stillCurrent()){
      higherCurrent.clear();
      if(err.status===401)clearSession();
      else if(err.status===403){renderPremiumAccess();}
    }
  }
  finally{higherBusy=false;drawHigher()}
}
const flowPanel=document.createElement('article');
flowPanel.innerHTML='<h2>Flow Intelligence <small>Research only</small></h2><p id="flowStatus" role="status">Waiting for research status.</p><div class="quote-grid"><div><strong>Bitcoin · Coinbase BTC-USD</strong><p id="flowTime">No fresh exchange snapshot</p><p id="flowDirection">Direction —</p><label>Near-price resting liquidity <progress id="flowDepth" max="100" value="50"></progress></label><p id="flowDepthText">Unavailable</p><label>Executed volume · last 30 seconds <progress id="flowVolume" max="100" value="50"></progress></label><p id="flowVolumeText">Unavailable</p></div><div><strong>Gold · XAUUSDm</strong><p id="flowGold">No verified Gold data source configured.</p></div><div><strong>Forward research · 90 seconds</strong><p id="flowSamples">No completed observations</p><p id="flowResult">Awaiting evidence.</p></div></div><p>Independent exchange data. No institutional identity, MT5 order access or automatic changes to Main, Scalp or Instant Scalp. Research continues while enabled until the host restarts.</p><button type="button" id="flowToggle" disabled>Enable research</button>';
let flowBusy=false,flowEnabled=false;
function drawFlow(data){
  const b=data.bitcoin;
  flowEnabled=data.enabled===true;
  setText('flowStatus',data.status||'Research unavailable');
  setText('flowTime',b?'Coinbase snapshot · '+stamp(b.at):'No fresh exchange snapshot');
  setText('flowDirection',b?(b.side===1?'Aligned buying pressure':b.side===-1?'Aligned selling pressure':'No aligned flow signal'):'Direction —');
  const meter=(id,text,value,description)=>{
    $(id).value=Number.isFinite(value)?(value+1)*50:50;
    $(id).hidden=!Number.isFinite(value);
    setText(text,Number.isFinite(value)?((value+1)*50).toFixed(1)+'% '+description:'Unavailable');
  };
  meter('flowDepth','flowDepthText',b?.depth,'bid liquidity near price');
  meter('flowVolume','flowVolumeText',b?.delta,'aggressive buying volume');
  if(b&&b.delta==null)setText('flowVolumeText','Incomplete or insufficient trade history');
  setText('flowGold',data.gold?.status||'Gold order-flow source unavailable.');
  const s=data.study;
  setText('flowSamples',s?s.samples+' completed independent quote observations':'No current study data');
  setText('flowResult',s?.samples?s.positive+'/'+s.samples+' positive after quoted spread · mean '+s.mean_bps.toFixed(2)+' bps · before other costs':'Awaiting forward evidence. No validated trading model.');
  const button=$('flowToggle');
  button.textContent=flowEnabled?'Pause research':'Enable research';
  button.disabled=flowBusy||!token||!(['127.0.0.1','localhost'].includes(location.hostname)||globalThis.aurumPrivateControls===true);
}
async function pollFlow(control){
  if(flowBusy||!token||location.hash!=='#flow'||document.hidden)return;
  flowBusy=true;$('flowToggle').disabled=true;
  try{
    const data=await api('flow',control);
    if(location.hash==='#flow')drawFlow(data);
  }catch(e){if(location.hash==='#flow')drawFlow({enabled:flowEnabled,status:'Flow research unavailable.'});}
  finally{flowBusy=false;if(location.hash==='#flow')$('flowToggle').disabled=!token||!(['127.0.0.1','localhost'].includes(location.hostname)||globalThis.aurumPrivateControls===true);}
}
try{
  globalThis.aurumDesk=globalThis.AurumStudio?.create($('studioPanel'),$('chartAlerts'),api);
}catch{
  $('studioPanel').textContent='Unable to start Chart Studio. Refresh to retry.';
}
const appViews=[
  {key:'trading',title:'Overview',description:'Account, markets and bot controls',
    elements:[$('trading'),$('tradeControlCard'),$('companion'),$('portfolio'),$('paperMonitor'),$('decisions')]},
  {key:'engines',title:'Engine Hub',description:'Engine status and account activity',elements:[hub]},
  {key:'scalp',title:'Scalp',description:'Gold and Bitcoin signals and entry controls',elements:[scalpPanel]},
  {key:'instant',title:'Instant Scalp',description:'Short-term signals and batch controls',elements:[instantPanel]},
  {key:'studio',title:'Chart Studio',description:'Chart drawings and price alerts',elements:[$('studioPanel')]},
  {key:'accountTrades',title:'Trades',description:'Positions, pending orders and MT5 executions',elements:[$('accountTrades')]},
  {key:'analyzer',title:'Signals',description:'Market direction, setups and entry conditions',elements:[$('analyzer')]},
  {key:'trendline',title:'Trendline',description:'Support, resistance and simulated setups · Gold and Bitcoin',elements:[higherPanel,trendPanel]},
  {key:'flow',title:'Flow Intelligence',description:'Public order-flow research and forward evidence',elements:[flowPanel]},
  {key:'sandbox',title:'Sandbox',description:'Gold paper trials and daily results',elements:[compressionPanel,forwardPanel]},
  {key:'learning',title:'Learning',description:'Historical tests, pattern matching and training reports',elements:[$('learning')]},
  {key:'settings',title:'Settings',description:'Appearance, risk limits, strategy versions and code updates',elements:[$('strategies'),$('riskPanel'),appearancePanel,$('updates')]},
];
for(const view of appViews){
  const section=document.createElement('section');
  section.className='view';
  section.id=view.key==='settings'?'settings':'view-'+view.key;
  section.setAttribute('aria-label',view.title);
  if(view.key==='trading'){
    const [status,...panels]=view.elements;
    section.append(status);
    mountQuotes(section);
    const layout=document.createElement('div');
    layout.className='view-grid overview-grid';
    layout.append(...panels);
    section.append(layout);
  }else if(view.key==='settings'){
    const layout=document.createElement('div');
    layout.className='view-grid settings-grid';
    layout.append(...view.elements);
    section.append(layout);
  }else{

    section.append(...view.elements);
  }
  $('workspace').append(section);
  view.section=section;
}
globalThis.AurumBot?.mount();
for(const grid of $('workspace').querySelectorAll(':scope > .grid')){
  if(!grid.children.length)grid.remove();
}
function renderPremiumAccess(){
  const key=premiumDisplayKey(),eligible=Boolean(key);
  if(key!==premiumRenderedKey){
    premiumRenderedKey=key;
    resetTrendlineCache();
    resetInstantView();
    // Clear any previously rendered account before showing the new one.
    for(const id of ['trendGold','trendBTC','lineStudy']){
      const el=$(id);el.replaceChildren();el._lastStudy=null;el.signature=null;
    }
  }
  if(eligible&&!premiumControlReady()&&instantData)markInstantDelayed();
  for(const view of appViews){
    if(!['trendline','instant','studio'].includes(view.key))continue;
    const link=document.querySelector('nav a[href="#'+view.key+'"]');
    if(link)link.hidden=!eligible;
    for(const panel of view.elements)panel.hidden=!eligible;
    if(!view.gate){
      view.gate=document.createElement('article');
      view.gate.innerHTML='<h2>Premium desktop tool</h2><p>Check Premium membership and connect the paired MT5 terminal. Existing order management remains available.</p><a href="#engines">Open Engine Hub →</a>';
      view.section.append(view.gate);
    }
    view.gate.hidden=eligible;
  }

}
function selectView(){
  renderPremiumAccess();
  const requested=location.hash.slice(1);
  const key=['strategies','updates','riskPanel'].includes(requested)?'settings':requested;
  if(key==='engines'&&token){
    hubState=null;
    for(let i=0;i<3;i++)$('hb'+i).disabled=true;
    pollHub();
  }
  if(key==='trendline'){renderTrendline();drawHigher();pollHigher()}
  if(key==='scalp'){if($('notice').textContent.includes('approved. Waiting for a fresh signal.'))notice('');if(token)renderScalpResearch();}
  if(key==='instant'&&token){
    instantCurrent=false;
    if(instantData)drawInstantMode();
    pollInstant(true);
  }
  if(key==='flow' && token)pollFlow();
  const active=appViews.find(view=>view.key===key)||appViews[0];
  for(const view of appViews)view.section.hidden=view!==active;
  for(const link of document.querySelectorAll('nav a')){
    const current=link.hash==='#'+active.key;
    link.classList.toggle('active',current);
    if(current)link.setAttribute('aria-current','page');
    else link.removeAttribute('aria-current');
  }
  document.title=active.title+' · Aurum';setText('viewTitle',active.title);setText('viewDescription',active.description);
  window.scrollTo(0,0);
  globalThis.AurumBot?.mount();
  if(typeof syncAurumBot==='function')syncAurumBot();
}
$('flowToggle').onclick=()=>pollFlow({enabled:!flowEnabled});
setInterval(()=>pollFlow(),5000);
$('guide').onclick=()=>$('help').showModal();
const descriptions={
  daily:'Checks the previous 20 days for a qualifying strategy. If none qualify, Scalp waits.',
  'fib-balanced':'Looks for a pullback of 50% to 78.6% before confirmation.',
  'fib-deep':'Waits for a deeper pullback of 61.8% to 78.6% before confirmation.',
  'compression-retest':'Waits for a tight range to break and price to return to that level.'
};
const explain=document.createElement('p');
scalpVariant.parentElement.after(explain);
function explainScalp(){explain.textContent=descriptions[scalpVariant.value]||'';}
scalpVariant.addEventListener('change',explainScalp);
explainScalp();
const scalpView=$('view-scalp');
const scalpAccess=scalpPanel.firstElementChild;
const accessCard=document.createElement('article');
accessCard.append(scalpAccess,$('demoScalp'),$('demoState'),$('scalpAttempt'));
scalpView.append(accessCard);
const board=document.createElement('article');
board.className='sc-wide';
board.append($('scalpBoard'),$('scalpRisk'));
scalpView.append(board);
const studies=document.createElement('article');
studies.className='sc-wide';
studies.innerHTML='<h2>Historical simulations</h2><p>These are replayed setups. Daily Review requires at least 12 Fibonacci trades, a 57% win rate and positive net R in the previous 20 days. Compression-retest can overlay when it has at least 4 trades and positive net R in those 20 days. The daily signal cap stays at 5. Observe applies to automatic selection only.</p>';
const older=document.createElement('details');
older.innerHTML='<summary>Previous Gold backtests</summary>';
older.append($('scalpResearch'));
studies.append($('scalpReviewStatus'),$('scalpReview'),older);
scalpView.append(studies);
const learning=$('view-learning');
const comparisonCard=document.createElement('article');
comparisonCard.append(strategyComparison);
learning.append(comparisonCard);
function organize(section,panels,names){
  const tabs=document.createElement('div');
  tabs.className='segments';
  tabs.setAttribute('role','group');
  tabs.setAttribute('aria-label',section.getAttribute('aria-label')||'Panels');
  const buttons=names.map((label,i)=>{
    const btn=document.createElement('button');
    btn.textContent=label;
    btn.type='button';
    btn.onclick=()=>show(i);
    tabs.append(btn);
    return btn;
  });
  function show(index){
    panels.forEach((p,i)=>{
      p.hidden=i!==index;
      buttons[i].setAttribute('aria-pressed',String(i===index));
    });
  }
  section.prepend(tabs);
  show(0);
  return show;
}
const settingsPane=organize($('settings'),[$('riskPanel'),strategyPanel,appearancePanel,$('updates')],['Risk limits','Strategy','Appearance','Updates']);
organize(learning,[$('learning'),comparisonCard],['Training & feedback','Strategy comparison']);
organize($('view-sandbox'),[compressionPanel,forwardPanel],['Compression','Breakout trial']);
const eventFilter=document.createElement('select');
eventFilter.setAttribute('aria-label','Activity type');
for(const [value,label] of [['all','All activity'],['orders','Orders & exits'],['signals','Decisions'],['system','System']]){
  eventFilter.add(new Option(label,value));
}
$('decisions').querySelector('h2').append(eventFilter);
function filterActivity(){
  let count=0;
  for(const item of $('events').children){
    item.hidden=eventFilter.value!=='all'&&item.dataset.category!==eventFilter.value;
    if(!item.hidden)count++;
  }
  $('events').classList.toggle('empty',!count);
}
eventFilter.onchange=filterActivity;
const menu=document.createElement('button');
menu.innerHTML='☰';
menu.id='navToggle';
menu.setAttribute('aria-label','Navigation');
menu.setAttribute('aria-controls','routes');
menu.setAttribute('aria-expanded','false');
document.querySelector('.sidebar').prepend(menu);
function toggleMenu(open){
  menu.setAttribute('aria-expanded',String(open));
  menu.textContent=open?'×':'☰';
  document.querySelector('.sidebar').classList.toggle('expanded',open);
}
menu.onclick=()=>toggleMenu(menu.getAttribute('aria-expanded')!=='true');
$('routes').onclick=()=>toggleMenu(false);
document.addEventListener('keydown',e=>{if(e.key==='Escape')toggleMenu(false);});
function syncPanel(){
  const panel={strategies:1,updates:3,riskPanel:0}[location.hash.slice(1)];
  if(Number.isInteger(panel))settingsPane(panel);
}
window.addEventListener('hashchange',syncPanel);
syncPanel();

let navigationTimer;
window.addEventListener('hashchange',()=>{
  selectView();
  clearTimeout(navigationTimer);
  if(!token||document.hidden)return;
  refreshNotice('');
  if(activePage()==='analyzer'){
    delayedMarketReports=new Set(['XAUUSDm','BTCUSDm']);
    updateLiveViews();
  }
  if(!liveRequest)pollLive();
  navigationTimer=setTimeout(()=>{if(token&&!document.hidden)refresh();},120);
});
$('lineMarket').onchange=$('lineMode').onchange=drawHigher;
setInterval(pollHigher,8000);
selectView();
const phoneHelp=document.createElement('details');
phoneHelp.innerHTML=`<summary>Use Aurum on Android</summary>
  <p>Connect Windows and Android to the same Tailscale account. Keep MT5 and Aurum running on Windows.</p>
  <p>In Aurum Desktop choose Get private phone link. For a source installation run <code>enable-android.bat</code>. Sign in to Tailscale as the same user on both devices.</p>
  <p>Open that HTTPS address on your phone, then enter the host dashboard token. Check account type and entry status in Engine Hub. Manage separate Gold and Bitcoin allowances in Instant Scalp. In Chrome's menu choose Install app or Add to Home screen.</p>
  <p>The Windows computer must stay awake for the bot to trade. Tailscale must be connected on both devices.</p>`;
$('updates').append(phoneHelp);
const backgroundHelp=document.createElement('details');
backgroundHelp.innerHTML=`<summary>Run without a command window</summary>
  <p id="backgroundStatus"></p>
  <p>On Windows, double-click <code>background-control.bat</code> and choose Enable. Aurum then starts in the background when you sign into Windows.</p>
  <p>To switch from the current command window, disarm the bot, close that window with Ctrl+C, then choose Start in the background controls.</p>
  <p>Windows must stay awake and signed in. Unused Instant practice batches resume on the same verified account after a restart or update. Use Stop entries to cancel. Main and Scalp start disarmed.</p>`;
$('updates').append(backgroundHelp);
let installPrompt=null;
const installButton=document.createElement('button');
installButton.textContent='Install app';
installButton.hidden=true;
$('sessionActions').prepend(installButton);
window.addEventListener('beforeinstallprompt',event=>{
  event.preventDefault();installPrompt=event;installButton.hidden=false;
});
installButton.onclick=async()=>{
  if(!installPrompt)return;
  await installPrompt.prompt();
  await installPrompt.userChoice;
  installPrompt=null;installButton.hidden=true;
};
window.addEventListener('appinstalled',()=>{installButton.hidden=true;installPrompt=null;});
if('serviceWorker' in navigator && window.isSecureContext){
  navigator.serviceWorker.register('/service-worker.js').catch(()=>{});
}
async function pollTraining(){
  if(!token||document.hidden||$('workspace')?.hidden)return;
  try{
    const data=await api('training');
    botTraining=data;
    if(panelNeeded('training',activePage()))renderTraining(data);
    else if(typeof syncAurumBot==='function')syncAurumBot();
  }catch{}
}
setInterval(()=>{if(token&&!document.hidden)refresh(true)},15000);
setInterval(()=>{if(token&&!document.hidden)pollLiveControls()},3000);
setInterval(()=>{if(token&&!document.hidden)pollTraining()},4000);
document.addEventListener('visibilitychange',()=>{
  cancelLivePoll();
  if(document.hidden)clearTimeout(navigationTimer);
  else if(token){pollLive();refresh();pollHub();pollHigher();pollFlow();}
});
window.addEventListener('pageshow',event=>{
  if(event.persisted&&token&&!document.hidden){cancelLivePoll();pollLive();refresh()}
});
window.addEventListener('focus',()=>{
  if(token&&!document.hidden&&activePage()==='analyzer'&&!liveRequest)pollLive();
});
if(token)refresh();

// Preserve the mobile reader's position across passive updates, including on
// browsers without native scroll anchoring. User movement always takes priority.
function installReadingAnchor(root){
  const mobile=window.matchMedia('(max-width: 850px), (pointer: coarse)');
  let anchor=null,touching=false,timer,frame;
  function capture(){
    anchor=null;
    if(touching||!mobile.matches||window.scrollY<40||document.hidden||
       document.activeElement?.matches('input,select,textarea,[contenteditable]'))return;
    const hit=document.elementFromPoint(window.innerWidth*.36,window.innerHeight*.38);
    if(!hit||!root.contains(hit)||hit.closest('nav,header,.sidebar,dialog,[role="dialog"]'))return;
    const node=hit.closest('ol,table')||hit.closest('p,summary,h2,h3,h4,label,button,li,[id]')||hit;
    if(node===root)return;
    anchor={node,id:node.id,top:node.getBoundingClientRect().top,y:window.scrollY};
  }
  function settle(){
    anchor=null;
    clearTimeout(timer);
    if(!touching&&mobile.matches)timer=setTimeout(capture,220);
  }
  function restore(){
    frame=null;
    if(!anchor||touching||!mobile.matches||document.hidden)return;
    const {node,id,top,y}=anchor;
    if(window.scrollY!==y)return settle(); // includes native scroll compensation
    const target=node.isConnected?node:id&&document.getElementById(id);
    if(!target||!root.contains(target)||!target.getClientRects().length)return settle();
    const delta=target.getBoundingClientRect().top-top;
    if(Math.abs(delta)<1)return;
    window.scrollBy({top:delta,behavior:'instant'});
    settle();
  }
  for(const name of ['scroll','resize','hashchange','click','focusin','focusout','toggle','visibilitychange']){
    window.addEventListener(name,settle,{capture:name!=='scroll',passive:true});
  }
  function touch(event){touching=event.touches.length>0;settle();}
  for(const name of ['touchstart','touchend','touchcancel'])window.addEventListener(name,touch,{passive:true});
  new MutationObserver(()=>{
    if(anchor&&!frame)frame=requestAnimationFrame(restore);
  }).observe(root,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:['hidden']});
  settle();
}
installReadingAnchor($('workspace'));
