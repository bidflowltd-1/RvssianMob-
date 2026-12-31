/* Personal chart. Coordinates are UTC seconds and broker prices, never pixels. */
globalThis.AurumStudio=(()=>{
  'use strict';
  function candles(minutes,seconds){
    const out=[];
    for(const [time,o,h,l,c] of minutes){
      const t=Math.floor(time/seconds)*seconds,last=out.at(-1);
      if(last && last[0]===t){
        last[2]=Math.max(h,last[2]); last[3]=Math.min(l,last[3]); last[4]=c;
      }else out.push([t,o,h,l,c]);
    }
    return out;
  }
  function sample(rows,q){
    const t=Math.floor(q.time_msc/60000)*60,b=q.bid;
    const r=rows.get(t);
    rows.set(t,r?[t,r[1],Math.max(r[2],b),Math.min(r[3],b),b]:[t,b,b,b,b]);
  }
  function level(d,t){
    const [[start,p],end]=d.points;
    return d.shape==='line'?p+(end[1]-p)*(t-start)/(end[0]-start):p;
  }
  const position=d=>d?.shape==='position';
  const candleTime=(t,frame)=>Math.floor(t/(60*frame))*60*frame;
  function priceZoom({min,max,bottom},y,factor,tick){
    const fraction=Math.max(0,Math.min(1,y/bottom));
    const pivot=max-fraction*(max-min);
    const span=Math.max(16*tick,Math.min((max-min)*factor,Math.max(16*tick,Math.abs(pivot)*2)));
    return {min:pivot-(1-fraction)*span,max:pivot+fraction*span};
  }
  const direction=d=>d.side==='Buy'?1:-1;
  function metrics(d,q){
    const entry=d.points[0][1],dir=direction(d);
    const risk=dir*(entry-d.stop),reward=dir*(d.target-entry);
    if(![entry,d.stop,d.target,risk,reward,d.lots].every(v=>Number.isFinite(v)&&v>0))return null;
    const factor=d.lots/q?.trade_tick_size;
    return {entry,risk,reward,ratio:reward/risk,loss:risk*factor*q?.trade_tick_value_loss,
      profit:reward*factor*q?.trade_tick_value_profit};
  }
  function aligned(v,step){
    return Math.abs(v/step-Math.round(v/step))<=1e-6;
  }
  function planError(d,q){
    const m=metrics(d,q);
    if(!m)return d.side==='Buy'?'Long requires stop < entry < target and positive lots.':'Short requires target < entry < stop and positive lots.';
    const step=q?.trade_tick_size;
    if(step&&[d.stop,m.entry,d.target].some(v=>!aligned(v,step)))return 'Choose prices in increments of '+step+'.';
    if(d.lots>Math.min(1,q?.volume_max||1)||d.lots<(q?.volume_min||0)||
      (q?.volume_step&&!aligned(d.lots-(q.volume_min||0),q.volume_step)))return 'Check the broker lot step and limits.';
    return '';
  }
  function movePlan(original,handle,p,snap){
    const d={...original,points:[original.points[0].slice()]};
    if(handle==='entry'){
      const delta=p[1]-d.points[0][1];
      d.points[0]=p;d.stop=snap(d.stop+delta);d.target=snap(d.target+delta);
    }else d[handle]=p[1];
    return metrics(d)?d:null;
  }
  const intervals=[1,2,3,5,15,60,240];
  const fibs=[0,.236,.382,.5,.618,.786,1];
  const advanced=d=>d?.shape==='fib'||d?.shape==='channel';
  const toolsCount={level:1,line:2,zone:2,position:1,fib:2,channel:3};
  function fibPrice(d,r){
    const [[,a],[,b]]=d.points;
    return b+(a-b)*r;
  }
  function channelPrice(d,t,edge){
    const [a,b,c]=d.points;
    const base=u=>a[1]+(b[1]-a[1])*(u-a[0])/(b[0]-a[0]);
    const gap=c[1]-base(c[0]);
    return base(t)+(edge==='middle'?gap/2:edge==='upper'?Math.max(0,gap):Math.min(0,gap));
  }
  function boundary(d){
    if(d.shape==='fib')return {shape:'level',points:[[d.points[1][0],fibPrice(d,d.edge)]]};
    if(d.shape==='channel')return {shape:'line',points:d.points.slice(0,2).map(([t])=>[t,channelPrice(d,t,d.edge)])};
    return d;
  }
  // Reject incomplete, duplicated and gapped buckets in historical studies and replay.
  function completed(minutes,frame,cutoff){
    const width=frame*60,out=[];
    let bucket=-1,group=[],valid=false;
    for(const row of minutes){
      const t=row[0],start=Math.floor(t/width)*width;
      if(start!==bucket){
        if(valid&&group.length===frame)out.push(candles(group,width)[0]);
        bucket=start;group=[];valid=start+width<=cutoff;
      }
      valid=valid&&t===start+group.length*60;
      group.push(row);
    }
    if(valid&&group.length===frame)out.push(candles(group,width)[0]);
    return out;
  }
  // All indices refer to the supplied closed prefix. Pivots become known two bars later.
  function analyse(bars,tick){
    const swings=[],breaks=[],sweeps=[],zones=[],last=[null,null],pools=[[],[]];
    let trend=0;
    for(let i=0;i<bars.length;i++){
      const [t,,hi,lo,close]=bars[i];
      for(let k=zones.length-1;k>=0;k--){
        const z=zones[k],above=z.high;
        if(above?hi>z.top:lo<z.bottom){
          if(above?close<=z.top:close>=z.bottom)sweeps.push({t,high:above,price:above?hi:lo});
          zones.splice(k,1);
        }
      }
      if(i>=4){
        const at=i-2,mid=bars[at],neighbours=[bars[i-4],bars[i-3],bars[i-1],bars[i]];
        const recent=bars.slice(Math.max(0,i-13),i+1);
        const tol=Math.max(tick,recent.reduce((v,b)=>v+b[2]-b[3],0)/recent.length*.12);
        for(const side of [0,1]){
          const high=side===1,col=high?2:3,price=mid[col];
          if(!neighbours.every(b=>high?price>b[col]:price<b[col]))continue;
          const old=last[side];
          const label=!old?(high?'H':'L'):price===old.price?(high?'EQH':'EQL'):
            high?(price>old.price?'HH':'LH'):(price>old.price?'HL':'LL');
          const pivot={t:mid[0],known:t,high,price,label};
          swings.push(pivot);last[side]=pivot;
          const pool=pools[side],previous=pool.slice().reverse().find(p=>
            at-p.at>=3&&at-p.at<=120&&Math.abs(price-p.price)<=tol&&
            (high?p.max<=Math.max(price,p.price)+tol:p.min>=Math.min(price,p.price)-tol));
          if(previous){
            const bottom=Math.min(price,previous.price)-tol/2,top=Math.max(price,previous.price)+tol/2;
            if((high?previous.max<=top:previous.min>=bottom)&&!zones.some(z=>z.high===high&&z.top>=bottom&&z.bottom<=top)){
              zones.push({t,first:previous.t,top,bottom,high});
            }
          }
          pool.push({t:mid[0],at,price,max:price,min:price});
          if(pool.length>40)pool.shift();
        }
      }
      for(const side of [0,1]){
        const p=last[side],dir=side?1:-1;
        if(p&&!p.broken&&dir*(close-p.price)>0){
          breaks.push({t,from:p.t,price:p.price,dir,label:trend&&trend!==dir?'CHoCH':'BOS'});
          p.broken=true;trend=dir;
        }
        for(const item of pools[side]){
          item.max=Math.max(item.max,hi);item.min=Math.min(item.min,lo);
        }
      }
    }
    return {swings,breaks,sweeps,zones,trend};
  }
  const template=`
    <div class="row bar">
      <select id="csMarket" aria-label="Market"><option value="XAUUSDm">Gold · XAUUSDm</option><option value="BTCUSDm">Bitcoin · BTCUSDm</option></select>
      <span class="price" id="csBid"></span><small id="csAsk"></small><span id="csTime" class="time"></span>
      <div class="row push" aria-label="Candle interval">
        ${intervals.map(v=>'<button data-frame="'+v+'">'+(v>=60?v/60+'h':v+'m')+'</button>').join('')}
      </div>
    </div>
    <div class="row researchBar">
      <button id="csStructure" aria-pressed="false">Structure</button>
      <button id="csLiquidity" aria-pressed="false">Liquidity</button>
      <button class="mainOnly" id="csReplay">▷ Bar Replay</button>
      <select class="push mainOnly" id="csLayout" aria-label="Chart layout">
        <option value="one">Single chart</option><option value="split">Side by side</option><option value="stack">Stacked charts</option>
      </select>
      <small class="referenceOnly">Comparison · read only</small>
    </div>
    <div class="replayBox" id="csReplayBox" hidden>
      <div class="row">
        <b id="csReplayTitle">REPLAY</b><span id="csStamp"></span>
        <button id="csPick">Pick a bar</button>
        <input type="datetime-local" id="csDate" aria-label="Start date and time in UTC">
        <button id="csGo">Go UTC</button>
        <button class="push" id="csExit">Back to live</button>
      </div>
      <div class="row">
        <button id="csBack" aria-label="Previous candle">◀</button>
        <button id="csPlay">Play</button><button id="csNext" aria-label="Next candle">▶</button>
        <select id="csSpeed" aria-label="Playback speed">
          <option value="0.5">0.5×</option><option value="1" selected>1×</option>
          <option value="2">2×</option><option value="5">5×</option><option value="10">10×</option>
        </select>
        <input id="csSeek" type="range" min="1" max="1" value="1" aria-label="Replay timeline">
      </div>
      <small id="csReplayHelp"></small>
    </div>
    <div class="layout">
      <div class="plot">
        <div class="row toolbar">
          <button data-tool="pan">✥ Move</button><button data-tool="level">─ Level</button>
          <button data-tool="line">╱ Trendline</button><button data-tool="zone">▭ Zone</button>
          <button data-tool="fib" title="Fibonacci retracement">Fib</button>
          <button data-tool="channel" title="Parallel channel">Channel</button>
          <button data-tool="long" title="Place a long position">↗ Long</button>
          <button data-tool="short" title="Place a short position">↘ Short</button>
          <button class="push" id="csLess" aria-label="Zoom out">−</button><button id="csMore" aria-label="Zoom in">+</button>
          <button id="csAuto" title="Fit prices to the visible candles. Drag or scroll the right scale to zoom.">Auto scale</button>
          <button id="csReset" title="Restore live candle spacing and fit prices">Latest</button>
          <button id="csFocus" aria-pressed="false" title="Toggle chart focus">⛶ Focus</button>
        </div>
        <div class="tape" id="csTape"></div>
        <div class="row chartTools">
          <button id="csUndo" title="Undo drawing edit" disabled>↶ Undo</button>
          <button id="csRedo" title="Redo drawing edit" disabled>↷ Redo</button>
          <button id="csSnap" title="Snap to the nearest candle open, high, low or close">Snap</button>
          <button id="csHide">Hide drawings</button>
          <small class="push" id="csClock"></small>
        </div>
        <div class="stage"><canvas aria-label="MT5 bid candles with personal drawings. Drag left in Move mode for space after the last candle. Drag or scroll the price scale to zoom. Double-click it to fit prices."></canvas></div>
        <div class="notes study" id="csStudy" hidden>
          <div class="row"><b id="csBias"></b><span id="csBreak"></span><span id="csPools"></span></div>
          <div class="row" id="csZones"></div>
          <details><summary>How to read these overlays</summary>
            <p>Swings need two closed candles on either side. HH and HL mark higher highs and lows. LH and LL mark lower highs and lows. A close beyond a swing marks a break of structure (BOS). A break against the previous direction marks a change of character (CHoCH).</p>
            <p>Shaded areas estimate liquidity around repeated highs and lows within 12% of the recent average candle range, with a one-tick minimum. A wick through an area that closes back inside marks a sweep. These price patterns cannot verify resting orders. Select a band to copy it as a drawing.</p>
          </details>
        </div>
        <div class="holding" id="csHolding" hidden>
          <b id="csLive"></b><span id="csOpen"></span><progress id="csProgress" max="90"></progress>
        </div>
        <div class="notes row">
          <span id="csHint"></span>
          <button class="push" id="csEma">EMA 20</button><button id="csGrid">Grid</button>
          <select id="csPalette" aria-label="Candle colours"><option value="jade">Jade / Coral</option><option value="gold">Gold / Slate</option><option value="ice">Blue / Pink</option></select>
        </div>
        <div class="notes" id="csSource"></div>
      </div>
      <div class="rules">
        <div class="mark">MY SETUPS</div>
        <label>Drawing<select id="csSelect"></select></label>
        <div class="row"><button id="csFind" title="Show the plan's entry candle">Find</button><button id="csName">Rename</button><button id="csRemove">Delete</button></div>
        <div class="row" id="csPrices" hidden>
          <label>Price A<input type="number" step="any" id="csA"></label>
          <label>Price B<input type="number" step="any" id="csB"></label>
        </div>
        <label id="csThird" hidden>Price C<input type="number" step="any" id="csC"></label>
        <label id="csBoundary" hidden>Watch boundary<select id="csEdge"></select></label>
        <div id="csPosition" hidden>
          <div class="row">
            <label>Entry<input type="number" step="any" id="csEntry"></label>
            <label>Lots<input type="number" step="0.01" min="0" max="1" id="csLots"></label>
          </div>
          <div class="row">
            <label class="loss">Stop loss<input type="number" step="any" id="csStop"></label>
            <label class="gain">Take profit<input type="number" step="any" id="csTarget"></label>
          </div>
          <div class="row presets">
            <small>Target</small><button data-r="1">1R</button><button data-r="2">2R</button><button data-r="3">3R</button>
          </div>
          <div class="estimate">
            <div class="row"><b id="csDirection"></b><strong class="push" id="csRatio"></strong></div>
            <div class="row"><span class="loss" id="csRisk"></span><span class="gain push" id="csReward"></span></div>
            <small id="csCosts"></small><p id="csInvalid" class="error"></p>
          </div>
          <label>Signal filter<select id="csFilter"><option value="off">Trigger only</option><option value="on">Confirm reaction</option></select></label>
          <small id="csChecks"></small>
        </div>
        <p id="csLevel"></p>
        <div class="row">
          <label>Side<select id="csSide"><option>Buy</option><option>Sell</option></select></label>
          <label>Trigger<select id="csEvent"><option value="touch">Touch</option><option value="rejection">Rejection</option><option value="breakout">Breakout</option></select></label>
        </div>
        <small id="csRule"></small>
        <label>Stop distance in price units<input id="csDistance" type="number" min="0" step="any" placeholder="Enter distance"></label>
        <button id="csWatch" class="primary wide" disabled>Watch for alert</button>
        <div class="card" id="csCard">
          <strong id="csState">No active watch</strong>
          <p id="csReason"></p><p id="csPlan"></p><p id="csResult" role="status"></p>
          <div class="row"><button class="primary" hidden id="csApprove">Review order</button><button hidden id="csCancel">Stop</button></div>
        </div>
        <p class="error" id="csError" role="status"></p>
        <small id="csSaved">Drawings save in this browser for this MT5 account. Watches reset when the host restarts.</small>
        <details><summary>How alerts work</summary>
          <p>One watch per market. A watch uses a copy of the drawing. Stop it before changing the rule. Aurum samples the bid while the host runs. It can miss moves between samples. Keep the dashboard open for alerts.</p>
          <p>Disarm other engines before requesting a trade. Position drawings use your selected lots and absolute stop and target. Other drawings use 0.01 lot and the standard target. Shared Instant limits, trailing protection and a 90s exit timer apply. No automatic retry.</p>
          <p>Position entries use ask for long and bid for short. Approval requests a market order within 10% of your stop distance from entry. Slippage is possible. Confirm reaction checks two directional bid moves, a break of the preceding three bids and spread within 20% of risk in a 12s window.</p>
        </details>
      </div>
    </div>`;
  function create(host,banner,api){
    const make=(reference)=>{
      const root=document.createElement('div');
      root.className=reference?'studioPane reference':'studioPane primaryPane';
      host.append(root);
      return createPane(root,banner,api,reference);
    };
    const main=make(false),other=make(true);
    const layout=host.querySelector('#csLayout');
    let lastKey=null;
    function arrange(){
      const mode=main.replaying()?'one':layout.value;
      host.dataset.layout=mode;
      other.root.hidden=mode==='one';
    }
    layout.onchange=()=>{
      arrange();
      if(lastKey)try{localStorage.setItem('aurum.layout.'+lastKey,layout.value)}catch{}
    };
    host.addEventListener('studio-layout',arrange);
    arrange();
    return {update(page,account,data,ok,clock){
      const changed=account!==lastKey;
      if(changed){
        lastKey=account;layout.value='one';
        try{
          const value=account&&localStorage.getItem('aurum.layout.'+account);
          if(['split','stack'].includes(value))layout.value=value;
        }catch{}
      }
      main.update(page,account,data,ok,clock);
      arrange();
      if(!other.root.hidden||other.visible()||changed)other.update(other.root.hidden?'':page,account,data,ok,clock);
    }};
  }
  function createPane(root,banner,api,reference){
    const host=root.parentElement,prefix=reference?'cp':'cs';
    root.innerHTML=reference?template.replaceAll('id="cs','id="cp'):template;
    const el=id=>root.querySelector('#'+prefix+id);
    const say=(id,msg)=>{const n=el(id); if(n.textContent!==msg)n.textContent=msg};
    const canvas=root.querySelector('canvas'),ctx=canvas.getContext('2d');
    const frames=root.querySelectorAll('[data-frame]'),tools=root.querySelectorAll('[data-tool]');
    const symbols=['XAUUSDm','BTCUSDm'];
    let key='',symbol=symbols[reference?1:0],frame=2,scheme='jade',grid=true,ema=false,count=85,offset=null;
    let shapes=[],index=-1,tool='pan',anchor=null,hover=null,drag=null,axes=null;
    let priceRange=null;
    let visible=false,ready=false,demo=false,quote=null,digits=2,now=0,record=null,request=false;
    let rows=new Map(),lastClosed=0,lastTick=0,loading=false,nextLoad=0,revision=0,bannerKey='';
    let lastAlert='',currency='',snapOn=false,hidden=false,handles=[],undo=[],redo=[],live=null;
    let structure=false,liquidity=false,channelEnd=null,replay=null,playTimer=null;
    let closed=new Map(),cache=null,studyCache=null,deep=false,hasWatch=false;
    const selected=()=>shapes[index];
    const tick=()=>quote?.trade_tick_size||10**(-digits);
    const snap=v=>+(Math.round(v/tick())*tick()).toFixed(digits);
    const money=n=>Number.isFinite(n)&&currency?n.toFixed(2)+' '+currency:'—';
    const snapshot=()=>JSON.stringify({shapes,index});
    function checkpoint(previous=snapshot()){
      undo.push(previous);if(undo.length>50)undo.shift();redo=[];
    }
    function restore(from,to){
      if(!from.length||active()||request)return;
      to.push(snapshot());({shapes,index}=JSON.parse(from.pop()));
      hidden=false;choose('pan');list();save();status();draw();
    }
    const price=v=>Number(v).toFixed(digits);
    const time=t=>new Date(t*1000).toISOString().slice(5,16).replace('T',' ');
    const storeKey=()=>JSON.stringify(['aurum.chart.v1',key,symbol]);
    const active=()=>!replay&&record&&record.phase!=='done';
    function save(){
      if(!key||replay)return;
      const settings={frame,scheme,grid,ema,count,snapOn,structure,liquidity};
      try{
        if(reference)localStorage.setItem(storeKey()+'.comparison',JSON.stringify(settings));
        else localStorage.setItem(storeKey(),JSON.stringify({...settings,shapes,index}));
      }
      catch{say('Saved','Local storage unavailable. These changes are temporary.')}
    }
    function load(target){
      if(replay)leaveReplay(false);
      symbol=target;el('Market').value=symbol;revision++;
      closed=new Map();cache=studyCache=null;deep=hasWatch=false;
      record=quote=axes=drag=hover=live=null;ready=loading=demo=false;
      priceRange=null;
      hidden=false;currency='';handles=[];undo=[];redo=[];digits=2;
      rows=new Map();lastClosed=lastTick=nextLoad=0;offset=null;
      let s={};
      try{s=JSON.parse(localStorage.getItem(storeKey()))||{}}catch{}
      if(reference){
        s={};try{s=JSON.parse(localStorage.getItem(storeKey()+'.comparison'))||{}}catch{}
      }
      structure=s.structure===true;liquidity=s.liquidity===true;
      frame=intervals.includes(s.frame)?s.frame:(reference?5:2);
      scheme=['gold','ice'].includes(s.scheme)?s.scheme:'jade';
      snapOn=s.snapOn===true;grid=s.grid!==false;ema=!!s.ema;count=Number.isInteger(s.count)?Math.max(18,Math.min(240,s.count)):85;
      el('Palette').value=scheme;
      shapes=Array.isArray(s.shapes)?s.shapes.filter(d=>Object.hasOwn(toolsCount,d?.shape)&&
        Array.isArray(d.points)&&d.points.length===toolsCount[d.shape]&&
        d.points.every(p=>p?.length===2&&Number.isFinite(p[0])&&Number.isFinite(p[1]))):[];
      index=shapes[s.index]?s.index:shapes.length-1;
      say('Error','');say('Bid','—');say('Ask','');say('Tape','');say('Source','Waiting for MT5 history…');
      choose('pan');list();status();draw();
    }
    function choose(name){
      tool=name;anchor=channelEnd=null;if(name!=='pan')hidden=false;
      for(const b of tools)b.setAttribute('aria-pressed',b.dataset.tool===tool);
      say('Hint',name==='fib'?'Pick a swing start, then its end':name==='channel'?'Pick the first point of the channel': ['long','short'].includes(name)?'Tap the entry price, then drag SL and TP':name==='pan'&&position(selected())?'Drag the box to move · drag SL or TP to resize · scroll the price scale to zoom':name==='pan'?'Drag left for space · Latest resets the view · scroll chart or scale to zoom':name==='level'?'Pick a price':name==='line'?'Pick the start of the line':'Pick one corner of the zone');
    }
    function list(){
      el('Select').replaceChildren(...shapes.map((d,i)=>new Option(d.name,String(i))));
      if(!shapes.length)el('Select').add(new Option('Draw on the chart',''));
      el('Select').selectedIndex=Math.max(0,index);
      const d=selected();
      el('Find').hidden=!position(d);
      el('Position').hidden=!position(d);
      el('Third').hidden=d?.shape!=='channel';
      el('C').value=d?.points[2]?.[1]||'';
      el('Boundary').hidden=!advanced(d);
      if(advanced(d)){
        const choices=d.shape==='fib'?fibs:['upper','middle','lower'];
        el('Edge').replaceChildren(...choices.map(v=>new Option(typeof v==='number'?+(v*100).toFixed(1)+'%':v+' line',String(v))));
        el('Edge').value=String(d.edge);
      }
      el('Prices').hidden=!d||position(d);
      el('Side').parentNode.hidden=el('Distance').parentNode.hidden=el('Level').hidden=position(d);
      if(position(d)){
        syncPlan(d);
        el('Filter').value=d.confirm_move?'on':'off';
      }
      el('A').value=d?.points[0][1]||'';
      el('B').parentNode.hidden=!d?.points[1];
      el('B').value=d?.points[1]?.[1]||'';
      el('Side').value=d?.side||'Buy';el('Event').value=d?.event||'touch';
      el('Distance').value=d?.distance||'';
      ruleText();
    }
    function syncPlan(d){
      el('Entry').value=d.points[0][1];el('Stop').value=d.stop;el('Target').value=d.target;
      el('Lots').value=d.lots;
    }
    function planSummary(d){
      const m=metrics(d,quote);
      say('Direction',d.side==='Buy'?'LONG':'SHORT');
      say('Ratio',m?'1 : '+m.ratio.toFixed(2):'—');
      say('Risk','− '+money(m?.loss));say('Reward','+ '+money(m?.profit));
      say('Costs',Number.isFinite(m?.loss)&&Number.isFinite(m?.profit)&&currency?
        'Est. gross at drawn levels · costs and slippage excluded.':'Waiting for broker tick values.');
      say('Invalid',planError(d,quote));
      say('Checks',d.confirm_move?'Requires directional momentum, a three-bid break and a spread check within 12s.':'');
    }
    function ruleText(){
      const buy=el('Side').value==='Buy',event=el('Event').value,area=selected()?.shape==='zone'?'zone':'line';
      const source=position(selected())&&buy?'Ask':'Bid';
      say('Rule',source+(event==='breakout'?' crosses the '+area+' '+(buy?'upward.':'downward.'):
        ' reaches the '+area+' from '+(buy?'above':'below')+(event==='rejection'?' and returns '+(buy?'above it.':'below it.'):'.')));
    }
    function status(){
      const d=selected(),r=record,phase=r?.phase,alert=phase==='alert',sec=alert?Math.max(0,Math.ceil(r.expires-now)):0;
      const blocked=!!active()||request||reference||!!replay?.loading||!!replay?.picking;
      el('Market').disabled=!!replay||request;
      el('Layout').disabled=!!replay;
      el('Replay').disabled=!!replay||request||hasWatch||!key;
      el('Replay').title=hasWatch?'Stop active watches before starting replay.':'Choose a starting candle';
      for(const b of frames)b.disabled=!!replay;
      el('C').disabled=el('Edge').disabled=blocked;
      for(const id of ['Name','Remove','Distance','Side','Event','A','B','Entry','Target','Stop','Lots','Filter'])el(id).disabled=!d||blocked;
      for(const b of root.querySelectorAll('[data-r]'))b.disabled=blocked;
      for(const b of tools)b.disabled=blocked&&b.dataset.tool!=='pan';
      el('Undo').disabled=blocked||!undo.length;el('Redo').disabled=blocked||!redo.length;
      if(position(d))planSummary(d);
      if(ready){
        const remain=frame*60-Math.floor(now)%(frame*60);
        say('Clock','Spread '+price(quote.ask-quote.bid)+' · '+Math.floor(remain/60)+':'+String(remain%60).padStart(2,'0')+' to close');
      }else say('Clock','');
      el('Holding').hidden=!live;
      if(live){
        const remaining=Math.max(0,Math.ceil(live.opened+90-now));
        say('Live',live.side+' · '+live.volume+' lot · '+money(live.profit));
        say('Open','Entry '+price(live.entry)+' · SL '+price(live.stop)+' · TP '+price(live.target)+' · '+(remaining?remaining+'s left':'Verifying exit'));
        el('Progress').value=remaining;
      }
      el('Watch').disabled=!!replay||reference||!ready||!demo||!!active()||request||!d||(position(d)?!!planError(d,quote):!(d.distance>0));
      el('Card').dataset.phase=phase||'idle';
      if(alert&&r.alert!==lastAlert){
        lastAlert=r.alert;
        requestAnimationFrame(()=>el('Card').scrollIntoView({block:'nearest'}));
      }
      say('State',({watch:'Watching · '+r?.event,alert:'Setup reached · '+sec+'s',queued:'Checking demo order',done:'Watch ended'})[phase]||'No active watch');
      const chartTime=replay?.bars?replay.bars[replay.cursor-1][0]+frame*60:quote?.time_msc/1000||now;
      const levels=x=>x.shape==='zone'?x.points.map(p=>p[1]).sort((a,b)=>a-b).map(price).join(' – '):price(level(x,chartTime));
      say('Level',d?d.shape+' · '+levels(boundary(d)):'Select a drawing tool above.');
      say('Reason',r?.reason||(r?r.side+' · '+r.shape+' · '+levels(r):''));
      let plan='';
      if(alert){
        const dir=r.side==='Buy'?1:-1;
        if(position(r)){
          const m=metrics(r,quote);
          plan=symbol+' · '+key+' · '+r.lots+' lot · market near '+price(r.price)+' · drawn entry '+price(m.entry)+
            ' · SL '+price(r.stop)+' · TP '+price(r.target)+' · est. gross −'+money(m.loss)+' / +'+money(m.profit)+
            ' at drawn levels · 90s timer and trailing stop.';
        }else plan=symbol+' · '+key+' · 0.01 lot near '+price(r.price)+' · estimated SL '+price(r.price-dir*r.distance)+
          ' · TP '+price(r.price+dir*.39*r.distance)+' · 90s max plan. Prices can change.';
      }
      say('Plan',plan);
      say('Result',r?.message||(!demo?'Watches require a paired practice account. Real-money orders are unavailable.':!ready?'Waiting for fresh broker quotes.':
        position(d)?'Drawing only. Start a watch to receive an alert. Every demo order requires approval.':'Set a stop distance and watch. No order without your approval.'));
      el('Approve').hidden=!alert;el('Approve').disabled=!ready||!demo||!(sec>0)||request;
      el('Cancel').hidden=!r;el('Cancel').disabled=request||!!replay||reference;
      if(replay||reference){
        el('Approve').disabled=true;
        say('State','Practice only');say('Result','No alerts or orders from replay.');
      }
      say('Cancel',alert?'Decline':phase==='done'?'Dismiss':'Stop watch');
    }
    async function send(action){
      if(request||!key||reference||replay)return;
      const r=record,body={action,account:key,symbol};
      if(action==='watch'){
        if(!selected()||!ready||!demo||active())return;
        const {points,shape}=boundary(selected());
        const {side,event,distance}=selected();
        Object.assign(body,{points,shape,side,event,distance});
        if(position(selected())){
          if(planError(selected(),quote))return;
          const {stop,target,lots,confirm_move}=selected();
          Object.assign(body,{stop,target,lots,confirm_move});
        }
      }else{
        if(!r)return;
        body.id=r.id;
        if(action==='approve'){
          if(r.phase!=='alert'||!ready||!demo||!confirm('Approve ONE MT5 DEMO '+r.side+'?\n'+r.reason+'\n'+el('Plan').textContent+
            '\nUses shared Instant limits and standard exits. A broker fill may differ.'))return;
          Object.assign(body,{confirm:'DEMO',alert:r.alert});
        }
      }
      const rev=revision;
      request=true;say('Error','');status();
      try{await api('studio',body)}
      catch(e){if(rev===revision)say('Error',e.message+' Check the watch and MT5 before retrying.')}
      finally{request=false;status()}
    }
    for(const id of ['Watch','Approve','Cancel'])el(id).onclick=()=>send(id.toLowerCase());
    el('Market').onchange=e=>load(e.target.value);
    el('Select').onchange=el('Find').onclick=()=>{
      index=+el('Select').value;
      if(position(selected())&&axes){
        const t=candleTime(selected().points[0][0],frame);
        const i=axes.data.findIndex(r=>r[0]===t);
        const ahead=(t-axes.data.at(-1)[0])/(60*frame);
        say('Error',i<0&&ahead<=0?'Entry candle unavailable in loaded history. Try a longer interval.':'');
        if(ahead>0&&axes.at(t)<0){
          count=Math.min(240,Math.max(count,2*ahead));
          offset=-ahead;
        }else if(i>=0&&!axes.bars.includes(axes.data[i]))offset=Math.max(0,axes.data.length-i-Math.ceil(axes.bars.length/2));
        hidden=false;priceRange=null;
      }
      choose('pan');list();save();status();draw();
    };
    el('Remove').onclick=()=>{checkpoint();shapes.splice(index,1);index=shapes.length-1;list();save();status();draw()};
    el('Name').onclick=()=>{
      const result=prompt('Drawing name',selected().name)?.trim().slice(0,50);
      if(result){checkpoint();selected().name=result;list();save();draw()}
    };
    el('Edge').onchange=()=>{
      const d=selected();if(!advanced(d)||active())return;
      checkpoint();d.edge=d.shape==='fib'?Number(el('Edge').value):el('Edge').value;
      save();status();draw();
    };
    ['A','B','C'].forEach((id,i)=>{
      el(id).onchange=()=>{
        const value=Number(el(id).value);
        if(selected()&&value>0&&Number.isFinite(value)){
          const d=selected(),trial={...d,points:d.points.map(p=>p.slice())};
          trial.points[i][1]=value;
          if((d.shape==='fib'&&trial.points[0][1]===trial.points[1][1])||
            (d.shape==='channel'&&Math.abs(channelPrice(trial,0,'upper')-channelPrice(trial,0,'lower'))<tick()/2)){
            list();return;
          }
          checkpoint();d.points=trial.points;save();draw();status();
        }else list();
      };
    });
    for(const id of ['Entry','Stop','Target','Lots','Filter'])el(id).onchange=()=>{
      const d=selected();if(!position(d)||active()||request)return;
      checkpoint();
      if(id==='Filter')d.confirm_move=el(id).value==='on';
      else if(id==='Entry')d.points[0][1]=Number(el(id).value);
      else d[id.toLowerCase()]=Number(el(id).value);
      save();status();draw();
    };
    for(const b of root.querySelectorAll('[data-r]'))b.onclick=()=>{
      const d=selected(),entry=d.points[0][1];
      checkpoint();d.target=snap(entry+(entry-d.stop)*Number(b.dataset.r));syncPlan(d);save();status();draw();
    };
    el('Undo').onclick=()=>restore(undo,redo);el('Redo').onclick=()=>restore(redo,undo);
    el('Snap').onclick=()=>{snapOn=!snapOn;save();draw()};
    el('Hide').onclick=()=>{hidden=!hidden;draw()};
    el('Focus').onclick=()=>{
      const focus=host.classList.toggle('focus');
      el('Focus').setAttribute('aria-pressed',focus);
      say('Focus',focus?'Exit focus':'⛶ Focus');draw();
    };
    document.addEventListener('keydown',e=>{
      if(e.key==='Escape'&&visible&&!reference){
        if(drag){cancelDrag();return}
        if(replay){leaveReplay(true);return}
        if(host.classList.contains('focus'))el('Focus').click();
        choose('pan');draw();
      }
    });
    for(const id of ['Side','Event','Distance'])el(id).oninput=()=>{
      if(!selected())return;
      checkpoint();selected()[id.toLowerCase()]=id==='Distance'?Number(el(id).value):el(id).value;
      save();ruleText();status();
    };
    for(const b of tools)b.onclick=()=>{choose(b.dataset.tool);draw()};
    for(const b of frames)b.onclick=()=>{
      if(replay)return;
      frame=+b.dataset.frame;offset=null;priceRange=null;hover=null;choose('pan');save();draw();
      if(frame>=60&&!deep&&!loading&&key)history();
    };
    el('Structure').onclick=()=>{structure=!structure;save();draw()};
    el('Liquidity').onclick=()=>{liquidity=!liquidity;save();draw()};
    el('Palette').onchange=e=>{scheme=e.target.value;save();draw()};
    el('Grid').onclick=()=>{grid=!grid;save();draw()};
    el('Ema').onclick=()=>{ema=!ema;save();draw()};
    function zoom(factor,x){
      if(drag)return;
      const old=count;
      count=Math.min(240,Math.max(18,Math.round(count*factor)));
      if(axes&&x!=null&&old!==count){
        const n=axes.capacity(count);
        const fromRight=(axes.plotWidth-x)/(axes.plotWidth/(n+3))-2.5;
        offset=Math.max(0,offset)+Math.round(axes.bars.length-1-axes.ix(x)-fromRight);
      }
      save();draw();
    }
    const onScale=e=>axes&&e.offsetX>=axes.right&&e.offsetY<=axes.bottom;
    el('Auto').onclick=()=>{priceRange=null;hover=null;draw()};
    el('Reset').onclick=()=>{offset=null;el('Auto').click()};
    el('Less').onclick=()=>zoom(1.25);el('More').onclick=()=>zoom(.8);
    canvas.ondblclick=e=>{if(onScale(e))el('Auto').click()};
    canvas.onwheel=e=>{
      if(!axes||!e.deltaY)return;
      e.preventDefault();
      if(drag)return;
      const factor=e.deltaY<0?.85:1/.85;
      if(onScale(e)){
        priceRange=priceZoom(axes,e.offsetY,factor,tick());hover=null;draw();
      }else zoom(factor,e.offsetX);
    };
    function hit(e){
      if(!axes||e.offsetX>=axes.right||e.offsetY>axes.bottom)return;
      const near=handles.filter(h=>e.offsetX>=h.left&&e.offsetX<=h.right);
      return near.filter(h=>h.handle!=='body'&&Math.abs(h.y-e.offsetY)<12)
        .sort((a,b)=>Math.abs(a.y-e.offsetY)-Math.abs(b.y-e.offsetY))[0]
        ||near.find(h=>h.handle==='body'&&e.offsetY>=h.top&&e.offsetY<=h.bottom);
    }
    canvas.onpointerdown=e=>{
      if(!axes||drag||e.button!==0)return;
      canvas.setPointerCapture(e.pointerId);
      if(replay)pause();
      const h=!reference&&!replay?.picking&&tool==='pan'&&!active()&&!request&&hit(e);
      drag={id:e.pointerId,x:e.offsetX,y:e.offsetY,offset,axes,range:priceRange,scale:onScale(e)};
      if(h){
        index=h.index;
        Object.assign(drag,{index,handle:h.handle==='body'?'entry':h.handle,vertex:h.vertex,base:shapes[index],before:snapshot()});
        list();status();draw();
      }
    };
    function moveDrag(e){
      const a=drag.axes,dx=e.offsetX-drag.x,dy=e.offsetY-drag.y;
      if(drag.scale){
        priceRange=dy?priceZoom(a,drag.y,Math.exp(dy*2/a.bottom),tick()):drag.range;
      }else if(drag.handle){
        if(active()||request||index!==drag.index)return;
        const d=drag.base,handle=drag.handle,[t,entry]=d.points[drag.vertex??0];
        // Move from the original grab point, including a grab on the far label.
        const i=a.at(t);
        if(i<0)return;
        const j=Math.max(0,Math.min(a.lastSlot,i+Math.round(dx/a.step)));
        if(handle==='vertex'){
          const points=d.points.slice();
          let value=snap(entry-dy*(a.max-a.min)/a.bottom);
          if(snapOn&&dy&&a.bars[j])value=a.nearest(a.bars[j],value);
          points[drag.vertex]=[i===j?t:a.timeAt(j),dy?value:entry];
          const trial={...d,points};
          if(value<=0||(['line','channel'].includes(d.shape)&&points[0][0]===points[1][0])||
             (['zone','fib'].includes(d.shape)&&points[0][1]===points[1][1])||
             (d.shape==='channel'&&Math.abs(channelPrice(trial,t,'upper')-channelPrice(trial,t,'lower'))<tick()/2))return;
          shapes[index]=trial;return;
        }
        if(!dy&&(handle!=='entry'||i===j)){
          shapes[index]=d;syncPlan(d);planSummary(d);return;
        }
        const candle=a.bars[handle==='entry'?j:i];
        const original=handle==='entry'?entry:d[handle];
        let value=snap(original-dy*(a.max-a.min)/a.bottom);
        if(snapOn&&dy&&candle)value=a.nearest(candle,value);
        if(handle!=='entry'){
          const sign=direction(d)*(handle==='stop'?-1:1);
          if(sign*(value-entry)<tick())value=snap(entry+sign*tick());
        }
        const p=[j===i||handle!=='entry'?t:a.timeAt(j),Math.max(tick(),value)];
        const next=movePlan(d,handle,p,snap);
        if(next){shapes[index]=next;syncPlan(next);planSummary(next)}
      }else if(tool==='pan'){
        offset=drag.offset+Math.round(dx/a.step);
        if(drag.range||Math.abs(dy)>5&&Math.abs(dy)>Math.abs(dx)){
          const shift=dy*(a.max-a.min)/a.bottom;
          priceRange={min:a.min+shift,max:a.max+shift};
        }
      }
    }
    canvas.onpointermove=e=>{
      if(drag&&drag.id!==e.pointerId)return;
      hover={x:e.offsetX,y:e.offsetY};
      const handle=drag?.handle||(!drag&&tool==='pan'&&hit(e)?.handle);
      canvas.style.cursor=drag?.scale||!drag&&onScale(e)?'ns-resize':
        ['entry','body','vertex'].includes(handle)?'move':handle?'ns-resize':drag&&tool==='pan'?'grabbing':'crosshair';
      if(drag)moveDrag(e);
      draw();
    };
    function cancelDrag(e){
      if(!drag||(e&&drag.id!==e.pointerId))return;
      if(drag.handle){shapes[drag.index]=drag.base;list()}
      offset=drag.offset;priceRange=drag.range;
      hover=drag=null;status();draw();
    }
    canvas.onpointercancel=canvas.onlostpointercapture=cancelDrag;
    canvas.onpointerleave=()=>{if(!drag){hover=null;draw()}};
    canvas.onpointerup=e=>{
      if(!drag||drag.id!==e.pointerId||!axes)return;
      if(drag.handle&&(active()||request||drag.index!==index)){cancelDrag();return}
      moveDrag(e);
      const finished=drag;drag=null;
      if(finished.scale){hover=null;draw();return}
      if(finished.handle){
        offset=finished.offset;
        if(finished.handle==='vertex')list();
        if(finished.before!==snapshot()){checkpoint(finished.before);save()}
        status();draw();return;
      }
      draw();
      if(replay?.picking&&Math.hypot(finished.x-e.offsetX,finished.y-e.offsetY)<5){
        const t=axes.point(e.offsetX,e.offsetY)?.[0];
        if(t!=null)seek(replay.bars.findIndex(r=>r[0]===t)+1);
        return;
      }
      if(tool==='pan'||active()||request||reference||replay?.loading||replay?.picking)return;
      const p=axes.point(e.offsetX,e.offsetY);
      if(!p||p[1]<=0)return;
      const plan=tool==='long'||tool==='short';
      if(!plan&&tool!=='level'&&!anchor){
        anchor=p;say('Hint',tool==='fib'?'Pick the end of the swing':tool==='zone'?'Pick the opposite corner':'Pick a second point at another time');draw();return;
      }
      if(anchor&&!channelEnd&&((tool==='line'||tool==='channel')?anchor[0]===p[0]:anchor[1]===p[1]))return;
      if(tool==='channel'&&!channelEnd){
        channelEnd=p;say('Hint','Pick the width with a third point');draw();return;
      }
      if(channelEnd&&Math.abs(p[1]-level({shape:'line',points:[anchor,channelEnd]},p[0]))<tick()/2)return;
      checkpoint();
      if(plan){
        const long=tool==='long',sign=long?1:-1;
        const risk=Math.min(p[1]/4,Math.max((axes.max-axes.min)*.105,10*tick(),(quote?quote.ask-quote.bid:0)*6));
        shapes.push({shape:'position',points:[p],side:long?'Buy':'Sell',event:'touch',
          name:(long?'Long':'Short')+' '+(shapes.length+1),confirm_move:false,
          stop:snap(p[1]-sign*risk),target:snap(p[1]+2*sign*risk),lots:.01});
      }else shapes.push({shape:tool,name:({line:'Trendline',level:'Level',zone:'Zone',fib:'Fibonacci',channel:'Channel'})[tool]+' '+(shapes.length+1),
        points:channelEnd?[anchor,channelEnd,p]:anchor?[anchor,p]:[p],event:'touch',side:'Buy',distance:null,
        edge:tool==='fib'?.618:tool==='channel'?'lower':undefined});
      index=shapes.length-1;choose('pan');list();save();status();draw();
    };
    function pause(){
      clearTimeout(playTimer);playTimer=null;say('Play','Play');
    }
    function replayControls(){
      const r=replay;
      if(!r||r.loading)return;
      const t=r.bars[r.cursor-1][0],stamp=new Date(t*1000).toISOString().slice(0,16);
      say('ReplayTitle',r.picking?'PICK START':'REPLAY');
      say('Stamp',r.picking?r.bars.length+' closed bars':stamp.replace('T',' ')+' UTC');
      el('Seek').value=r.cursor;
      if(document.activeElement!==el('Date'))el('Date').value=stamp;
      el('Back').disabled=r.cursor<=1;
      el('Next').disabled=r.cursor===r.bars.length;
      el('Pick').disabled=r.picking;
      say('ReplayHelp',r.picking?'Click a candle to start there, or choose a UTC date or timeline position.':
        'Only completed bars through the selected candle are visible. 1× plays one bar per second. Rewind clears practice drawings.');
      say('Time',r.picking?'Choose a historical bar':'Historical · replay');
      say('Bid',r.picking?'—':'Close '+price(r.bars[r.cursor-1][4]));
    }
    function seek(next,playing=false){
      if(!replay||replay.loading)return;
      if(!playing)pause();
      if(next<replay.cursor||replay.picking){
        priceRange=null;
        shapes=[];index=-1;undo=[];redo=[];list();
      }
      replay.picking=false;
      replay.cursor=Math.min(replay.bars.length,Math.max(1,next));
      if(replay.cursor===replay.bars.length)pause();
      hover=drag=null;offset=0;choose('pan');replayControls();status();draw();
    }
    function autoplay(){
      if(!replay||replay.picking||replay.cursor>=replay.bars.length||!visible||document.hidden){pause();return}
      say('Play','Pause');
      playTimer=setTimeout(()=>{
        if(!replay||document.hidden||!visible){pause();return}
        seek(replay.cursor+1,true);autoplay();
      },1000/Number(el('Speed').value));
    }
    function pick(){
      pause();replay.picking=true;replay.cursor=replay.bars.length;
      offset=0;priceRange=null;hover=drag=null;choose('pan');replayControls();status();draw();
    }
    async function enterReplay(){
      if(reference||replay||request||hasWatch||active()||!key)return;
      const rev=++revision,controller=new AbortController();
      const session={loading:true,controller,original:{shapes,index,undo,redo,offset,hidden,snapOn,grid,ema,scheme,count,structure,liquidity,priceRange}};
      priceRange=null;
      replay=session;loading=false;record=quote=live=axes=hover=drag=null;ready=demo=false;
      shapes=[];index=-1;undo=[];redo=[];hidden=false;studyCache=null;
      root.classList.add('replaying');host.dispatchEvent(new Event('studio-layout'));
      el('ReplayBox').hidden=false;
      for(const n of el('ReplayBox').querySelectorAll('button,select,input'))n.disabled=n!==el('Exit');
      say('ReplayTitle','LOADING');say('Stamp','');say('ReplayHelp','Reading completed candles from the paired MT5 archive…');
      say('Time','Historical');el('Time').dataset.live='false';
      for(const id of ['Ask','Bid','Tape','Error','Source'])say(id,'');
      say('Saved','Practice drawings are temporary. Your live drawings return when you leave replay.');
      choose('pan');list();status();draw();
      const timer=setTimeout(()=>controller.abort(),15000);
      try{
        const result=await api('studio?symbol='+symbol+'&deep=1',undefined,controller.signal);
        if(replay!==session||rev!==revision)return;
        if(result.account!==key)throw Error('Account changed. Refresh the chart.');
        const bars=completed(result.bars,frame,result.server_time||now);
        if(bars.length<2)throw Error('Not enough complete candles. Try a shorter interval or load more MT5 history.');
        session.bars=bars;session.loading=false;
        for(const n of el('ReplayBox').querySelectorAll('button,select,input'))n.disabled=false;
        el('Date').min=new Date(bars[0][0]*1000).toISOString().slice(0,16);
        el('Date').max=new Date(bars.at(-1)[0]*1000).toISOString().slice(0,16);
        el('Seek').max=bars.length;
        say('Source','Archived MT5 candles · '+time(bars[0][0])+' to '+time(bars.at(-1)[0])+' UTC · missing or incomplete intervals skipped. Order controls disabled.');
        pick();
      }catch(e){
        if(replay===session){leaveReplay(true);say('Error',e.name==='AbortError'?'History timed out. Retry replay.':e.message)}
      }finally{clearTimeout(timer)}
    }
    function leaveReplay(refresh){
      if(!replay)return;
      pause();replay.controller.abort();revision++;
      ({shapes,index,undo,redo,offset,hidden,snapOn,grid,ema,scheme,count,structure,liquidity,priceRange}=replay.original);
      replay=null;el('Palette').value=scheme;
      axes=hover=drag=quote=record=live=studyCache=null;
      ready=demo=false;nextLoad=0;
      root.classList.remove('replaying');el('ReplayBox').hidden=true;
      host.dispatchEvent(new Event('studio-layout'));
      say('Time','Waiting for quotes');say('Bid','—');say('Ask','');say('Error','');
      say('Source','Restoring MT5 chart…');
      say('Saved','Drawings save in this browser for this MT5 account. Watches reset when the host restarts.');
      if(refresh){
        choose('pan');list();status();draw();
        if(key&&!loading)history();
      }
    }
    el('Replay').onclick=enterReplay;
    el('Exit').onclick=()=>leaveReplay(true);
    el('Pick').onclick=pick;
    el('Back').onclick=()=>seek(replay.cursor-1);
    el('Next').onclick=()=>seek(replay.cursor+1);
    el('Seek').oninput=e=>seek(+e.target.value);
    el('Play').onclick=()=>{
      if(playTimer){pause();return}
      if(replay.picking||replay.cursor===replay.bars.length)seek(1);
      autoplay();
    };
    el('Speed').onchange=()=>{if(playTimer){pause();autoplay()}};
    el('Go').onclick=()=>{
      const timestamp=Date.parse(el('Date').value+'Z')/1000;
      if(!Number.isFinite(timestamp)){say('ReplayHelp','Choose a valid UTC date and time.');return}
      const i=replay.bars.findIndex(b=>b[0]>=timestamp);
      seek(i<0?replay.bars.length:i+1);
    };
    document.addEventListener('visibilitychange',()=>{if(document.hidden&&replay)pause()});
    function studyData(data,end){
      const hostStudy=el('Study');
      hostStudy.hidden=(!structure&&!liquidity)||!!replay?.picking||!end;
      if(hostStudy.hidden)return null;
      const cutoff=data[end-1][0]+frame*60;
      const id=[frame,cutoff,structure,liquidity,Boolean(replay),!!active(),request].join('/');
      if(studyCache?.id===id)return studyCache.result;
      const prefix=replay?data.slice(0,end):cache.bars.filter(r=>r[0]+frame*60<=cutoff);
      const result=analyse(prefix.slice(-600),tick());
      studyCache={id,result};
      const last=result.breaks.at(-1),zones=result.zones.slice(-4);
      say('Bias',structure?(result.trend>0?'Bullish structure':result.trend<0?'Bearish structure':'Waiting for a break'):'Liquidity');
      say('Break',structure&&last?last.label+' · '+price(last.price)+' · '+time(last.t)+' UTC':'');
      say('Pools',liquidity?result.zones.length+' active areas · '+result.sweeps.length+' sweeps':'');
      el('Zones').replaceChildren(...(!liquidity?[]:zones.map(z=>{
        const b=document.createElement('button');
        b.textContent=(z.high?'High ':'Low ')+price(z.bottom)+' – '+price(z.top);
        b.disabled=reference||!!active()||request;
        b.title=reference?'Estimated liquidity area':'Copy as a zone drawing';
        b.onclick=()=>{
          if(reference||active()||request||replay?.picking||studyCache?.result!==result)return;
          checkpoint();
          shapes.push({shape:'zone',name:'Liquidity '+(z.high?'high ':'low ')+time(z.t),side:z.high?'Sell':'Buy',
            points:[[z.first,snap(z.bottom)],[z.t,snap(z.top)]],event:'rejection',distance:null});
          index=shapes.length-1;hidden=false;choose('pan');list();save();status();draw();
        };
        return b;
      })));
      return result;
    }
    function draw(){
      if(!visible)return;
      handles=[];
      el('Auto').setAttribute('aria-pressed',!priceRange);
      el('Structure').setAttribute('aria-pressed',structure);
      el('Liquidity').setAttribute('aria-pressed',liquidity);
      el('Snap').setAttribute('aria-pressed',snapOn);say('Hide',hidden?'Show drawings':'Hide drawings');
      for(const b of frames)b.setAttribute('aria-pressed',Number(b.dataset.frame)===frame);
      el('Ema').setAttribute('aria-pressed',ema);el('Grid').setAttribute('aria-pressed',grid);
      const w=canvas.clientWidth,h=canvas.clientHeight,ratio=window.devicePixelRatio||1;
      if(w<120||h<100){axes=null;return}
      if(canvas.width!==Math.round(w*ratio)||canvas.height!==Math.round(h*ratio)){
        canvas.width=Math.round(w*ratio);canvas.height=Math.round(h*ratio);
      }
      ctx.setTransform(ratio,0,0,ratio,0,0);ctx.clearRect(0,0,w,h);
      ctx.font='11px "Segoe UI",sans-serif';ctx.textBaseline='middle';
      const muted='#96a8bf',gold='#f2c782';
      function text(value,x,y,color=muted){ctx.fillStyle=color;ctx.fillText(value,x,y)}
      function line(x1,y1,x2,y2,color,dash=[]){
        ctx.strokeStyle=color;ctx.setLineDash(dash);ctx.beginPath();ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke();
      }
      let data;
      if(replay)data=replay.loading?[]:replay.bars.slice(0,replay.cursor);
      else{
        if(!cache||cache.frame!==frame){
          const minutes=[...closed.values()];
          cache={frame,history:candles(minutes,frame*60),bars:completed(minutes,frame,Infinity)};
        }
        data=cache.history.slice();
        const partial=[...rows.values()].filter(r=>r[0]>lastClosed).sort((a,b)=>a[0]-b[0]);
        if(partial.length)data.push(...candles([...(data.length?[data.pop()]:[]),...partial],frame*60));
      }
      if(!data.length){
        axes=null;el('Study').hidden=true;say('Tape','');text(replay?'Loading history…':'Waiting for MT5 candles…',20,30);return;
      }
      const right=w-76,bottom=h-28;
      const watched=active()&&position(record),personal=!hidden&&position(selected());
      // Adding a drawing must not rescale the timeline under the pointer.
      const plotWidth=right;
      const capacity=limit=>Math.max(4,Math.min(limit,Math.floor(plotWidth/3)));
      const n=capacity(count);
      const viewport=drag?.handle&&drag.axes;
      if(viewport){data=viewport.data;offset=viewport.offset}
      // Positive offsets browse history. Negative offsets leave empty candle
      // slots on the right while keeping the last real bar and live overlays.
      const initialGap=Math.max(0,Math.round(n*.10)-2);
      offset=Math.min(Math.max(0,data.length-n),Math.max(-Math.floor(n/2),offset??-initialGap));
      const gap=Math.max(0,-offset),end=data.length-Math.max(0,offset);
      const start=Math.max(0,end-n+gap),bars=data.slice(start,end);
      const study=studyData(data,end);
      const range=bars.flatMap(r=>[r[2],r[3]]);
      const step=plotWidth/(n+3),x=i=>plotWidth-(bars.length+gap+1.5-i)*step;
      // Future slots are drawing coordinates only. Keep them out of OHLC,
      // snapping, study data and replay selection.
      const last=bars.length-1,latest=bars[last][0],interval=frame*60;
      const lastSlot=offset>0||replay?.picking?last:Math.max(last,Math.floor((right-5-x(0))/step));
      const timeAt=i=>i<0||i>lastSlot?null:bars[i]?.[0]??latest+(i-last)*interval;
      const at=t=>{
        const stamp=candleTime(t,frame);
        if(stamp<=latest)return bars.findIndex(r=>r[0]===stamp);
        const i=last+(stamp-latest)/interval;
        return i<=lastSlot?i:-1;
      };
      const plan=watched?record:personal?selected():null;
      if(plan&&metrics(plan)&&(at(plan.points[0][0])>=0||watched&&offset<=0))range.push(plan.stop,plan.target);
      if(live&&offset<=0&&live.stop>0&&live.target>0)range.push(live.stop,live.target);
      const low=Math.min(...range),high=Math.max(...range);
      const pad=Math.max((high-low)*.12,10**(-digits)*8);
      const {min,max}=viewport||priceRange||{min:low-pad,max:high+pad};
      const y=p=>bottom*(max-p)/(max-min);
      const ix=a=>Math.round((a-x(0))/step);
      const value=b=>snap(max-Math.min(bottom,Math.max(0,b))*(max-min)/bottom);
      const nearest=(candle,v)=>snap(candle.slice(1).reduce((best,p)=>Math.abs(p-v)<Math.abs(best-v)?p:best));
      const point=(a,b)=>{
        if(a<0||a>=right||b<0||b>bottom)return null;
        const i=lastSlot===last?ix(a):Math.min(ix(a),lastSlot),stamp=timeAt(i),candle=bars[i];
        if(stamp==null)return null;
        const v=value(b);
        return [stamp,snapOn&&candle?nearest(candle,v):v];
      };
      axes={step,point,min,max,right,bottom,nearest,bars,data,plotWidth,capacity,ix,offset,at,timeAt,lastSlot};
      const focus=hover&&bars[ix(hover.x)]||bars.at(-1);
      const cursor=hover&&point(hover.x,hover.y);
      say('Tape',cursor&&cursor[0]>latest?time(cursor[0])+' UTC   ·   Projected time   ·   '+price(cursor[1]):
        time(focus[0])+' UTC   ·   '+['O','H','L','C'].map((k,i)=>k+' '+price(focus[i+1])).join('    '));
      for(let i=0;i<8;i++){
        const p=min+(max-min)*(i+.5)/8;
        if(grid)line(0,y(p),right,y(p),'#1e2a39');
        text(price(p),right+7,y(p));
      }
      for(let i=bars.length-1;i>=0;i-=Math.ceil(94/step)){
        if(grid)line(x(i),0,x(i),bottom,'#1e2a39');
        if(x(i)>20)text(time(bars[i][0]).slice(frame>=15?0:6),x(i)-(frame>=15?49:16),bottom+14);
      }
      const [up,down]=({jade:['#52d6b2','#fa817b'],gold:['#efd08c','#8499b8'],ice:['#72c1ff','#ef8cbe']})[scheme];
      const overlays=(hidden||replay?.picking?[]:shapes).map((d,i)=>[d,i===index?gold:'#8197b8']);
      const boxes=[];
      if(active())overlays.push([record,'#70cbff']);
      if(anchor&&hover){
        const p=point(hover.x,hover.y);
        if(channelEnd&&p)overlays.push([{shape:'channel',points:[anchor,channelEnd,p],edge:'lower'},gold]);
        else if(p&&p[0]!==anchor[0])overlays.push([{shape:tool==='channel'?'line':tool,points:[anchor,p],edge:.618},gold]);
      }
      ctx.save();ctx.beginPath();ctx.rect(0,0,right,bottom);ctx.clip();
      if(study&&liquidity){
        for(const z of study.zones.slice(-4)){
          const left=Math.max(0,x(Math.max(0,at(z.t)))),top=y(z.top),base=y(z.bottom),color=z.high?'#f69978':'#55d8d9';
          ctx.fillStyle=color+'20';ctx.fillRect(left,top,right-left,Math.max(2,base-top));
          line(left,top,right,top,color,[2,4]);line(left,base,right,base,color,[2,4]);
        }
      }
      for(const [d,color] of overlays){
        if(position(d)){
          const m=metrics(d,quote);
          const i=at(d.points[0][0]);
          if(!m||(i<0&&(d!==record||offset>0))||(watched&&d!==record&&
            d.points[0][1]===record.points[0][1]&&record.stop===d.stop&&record.target===d.target))continue;
          const left=i<0?8:Math.max(5,x(i)),end=Math.min(right-2,left+Math.max(135,step*20));
          const entry=y(m.entry),target=y(d.target),stop=y(d.stop),selectedBox=d===plan;
          ctx.fillStyle=selectedBox?'#2cc89b42':'#2cc89b18';ctx.fillRect(left,entry,end-left,target-entry);
          ctx.fillStyle=selectedBox?'#ed706348':'#ed70631a';ctx.fillRect(left,entry,end-left,stop-entry);
          boxes.push({d,m,left,end,entry,stop,target,color,selectedBox});
          continue;
        }
        if(d.shape==='fib'){
          const start=Math.max(0,x(Math.max(0,at(Math.min(...d.points.map(p=>Math.floor(p[0]/(frame*60))*frame*60))))));
          const a=y(fibPrice(d,.5)),b=y(fibPrice(d,.618));
          ctx.fillStyle='#eec97816';ctx.fillRect(start,a,right-start,b-a);
          let prev=-Infinity;
          const sorted=fibs.slice().sort((a,b)=>y(fibPrice(d,a))-y(fibPrice(d,b)));
          for(const ratio of [d.edge,...sorted.filter(v=>v!==d.edge)]){
            const value=fibPrice(d,ratio),py=y(value),tint=ratio===d.edge?gold:color;
            line(start,py,right,py,tint,ratio===d.edge?[]:[4,4]);
            if(d===selected()&&(ratio===d.edge||Math.abs(py-prev)>15&&Math.abs(py-y(fibPrice(d,d.edge)))>15)){
              const label=+(ratio*100).toFixed(1)+'%  '+price(value);
              ctx.fillStyle='#101823e8';ctx.fillRect(2,py-8,ctx.measureText(label).width+10,16);
              text(label,7,py,tint);
              if(ratio!==d.edge)prev=py;
            }
          }
        }else if(d.shape==='channel'){
          const points=bars.map((r,i)=>[x(i),r[0]]);
          points.push([right,bars.at(-1)[0]+frame*60*(right-x(bars.length-1))/step]);
          ctx.beginPath();
          for(const [u,t] of points)ctx.lineTo(u,y(channelPrice(d,t,'upper')));
          for(const [u,t] of points.slice().reverse())ctx.lineTo(u,y(channelPrice(d,t,'lower')));
          ctx.closePath();ctx.fillStyle=color+'13';ctx.fill();
          for(const edge of ['lower','middle','upper']){
            ctx.beginPath();ctx.strokeStyle=edge===d.edge?gold:color;
            ctx.setLineDash(edge==='middle'?[5,4]:[]);
            for(const [u,t] of points)ctx.lineTo(u,y(channelPrice(d,t,edge)));
            ctx.stroke();
          }
        }else if(d.shape==='zone'){
          const a=y(d.points[0][1]),b=y(d.points[1][1]);
          ctx.fillStyle=color+'19';ctx.fillRect(0,a,right,b-a);
          for(const z of [a,b])line(0,z,right,z,color,[5,3]);
        }else if(d.shape==='level')line(0,y(d.points[0][1]),right,y(d.points[0][1]),color,[5,3]);
        else{
          // Connect at actual candle times so closed sessions do not skew projected levels.
          ctx.beginPath();ctx.setLineDash([]);ctx.strokeStyle=color;
          bars.forEach((r,i)=>ctx.lineTo(x(i),y(level(d,r[0]))));
          ctx.lineTo(right,y(level(d,bars.at(-1)[0]+frame*60*(right-x(bars.length-1))/step)));ctx.stroke();
        }
        if(d===selected()||d===record){
          for(const [vertex,[t,p]] of d.points.entries()){
            const i=at(t);
            if(i>=0){
              ctx.fillStyle=color;ctx.beginPath();ctx.arc(x(i),y(p),4,0,Math.PI*2);ctx.fill();
              if(d===selected()&&!active()&&!request)handles.push({index,handle:'vertex',vertex,y:y(p),left:x(i)-10,right:x(i)+10});
            }
          }
        }
      }
      bars.forEach(([,o,hi,lo,c],i)=>{
        const color=c>=o?up:down,width=Math.max(1,step*.65);
        line(x(i),y(hi),x(i),y(lo),color);
        ctx.fillStyle=color;ctx.fillRect(x(i)-width/2,Math.min(y(o),y(c)),width,Math.max(1,Math.abs(y(o)-y(c))));
      });
      if(ema){
        let avg=data[0][4];
        ctx.strokeStyle='#b69bff';ctx.setLineDash([]);ctx.beginPath();
        for(let i=0;i<end;i++){
          avg+=(data[i][4]-avg)*2/21;
          if(i>=start&&i>=19)ctx.lineTo(x(i-start),y(avg));
        }
        ctx.stroke();
      }
      if(study&&structure){
        for(const b of study.breaks.slice(-20)){
          const i=at(b.t);if(i<0)continue;
          const u=x(Math.max(0,at(b.from))),v=x(i),py=y(b.price),tint=b.dir>0?'#5bdfb4':'#ff918d';
          line(u,py,v,py,tint,[4,3]);text(b.label,Math.max(1,v-30),py-10*b.dir,tint);
        }
        let previous=[-Infinity,-Infinity];
        for(const p of study.swings){
          const i=at(p.t),k=+p.high;if(i<0||x(i)-previous[k]<28)continue;
          previous[k]=x(i);text(p.label,x(i)-7,y(p.price)+(p.high?-13:13),p.high?'#f4b9a8':'#88dec4');
        }
      }
      if(study&&liquidity)for(const s of study.sweeps.slice(-8)){
        const i=at(s.t);if(i>=0)text('Sweep',x(i)-14,y(s.price)+(s.high?-26:26),'#eac684');
      }
      if(replay?.picking&&hover){
        const i=ix(hover.x);
        if(bars[i]){ctx.fillStyle='#edc47022';ctx.fillRect(x(i),0,right-x(i),bottom);line(x(i),0,x(i),bottom,gold)}
      }
      if(live&&offset<=0){
        for(const [value,color] of [[live.entry,gold],[live.target,'#58dfb7'],[live.stop,'#ff8988']]){
          if(value>0)line(0,y(value),right,y(value),color,[7,5]);
        }
      }
      for(const box of boxes.sort((a,b)=>Number(a.selectedBox)-Number(b.selectedBox))){
        const {d,m,left,end,entry,stop,target,color,selectedBox}=box;
        if(!active()&&!request)handles.unshift({index:shapes.indexOf(d),handle:'body',left,right:end,top:Math.min(stop,target),bottom:Math.max(stop,target)});
        const rows=[['target',target,'TP '+price(d.target),'#66ebbf'],['stop',stop,'SL '+price(d.stop),'#ff938d'],
          ['entry',entry,(d.side==='Buy'?'Long ':'Short ')+price(m.entry),color]];
        for(const [handle,b,label,tint] of rows){
          line(left,b,end,b,tint);
          const w=ctx.measureText(label).width+12;
          const labelX=end-left<w+10?left-w-8:end-w;
          if(!active()&&!request)handles.unshift({index:shapes.indexOf(d),handle,y:b,left:Math.min(left-10,labelX),right:end+8});
          if(selectedBox){
            ctx.fillStyle='#101a26f2';ctx.fillRect(labelX,b-10,w,20);
            text(label,labelX+6,b,tint);
            ctx.fillStyle=tint;ctx.beginPath();ctx.arc(left,b,5,0,2*Math.PI);ctx.fill();
            if(handle==='entry'&&end-left>w+52)text(m.ratio.toFixed(2)+'R',left+9,b-11,color);
          }
        }
      }
      if(anchor){
        const i=bars.findIndex(r=>r[0]===anchor[0]);
        if(i!==-1){ctx.fillStyle=gold;ctx.beginPath();ctx.arc(x(i),y(anchor[1]),4,0,2*Math.PI);ctx.fill()}
      }
      ctx.restore();
      if(quote&&offset<=0){
        const p=y(quote.bid),color=ready?(quote.bid>=bars.at(-1)[1]?up:down):muted;
        if(p>=0&&p<=bottom){
          line(0,p,right,p,color,[2,4]);ctx.fillStyle=color;ctx.fillRect(right,p-10,76,20);
          text(price(quote.bid),right+7,p,'#08121c');
        }
      }
      if(cursor&&!drag){
        const a=x(Math.min(lastSlot,ix(hover.x))),b=hover.y;
        line(a,0,a,bottom,muted,[4,4]);line(0,b,right,b,muted,[4,4]);
        ctx.fillStyle='#35465a';ctx.fillRect(right,b-10,76,20);
        text(price(cursor[1]),right+7,b,'#fff');
      }
    }
    async function history(){
      const rev=revision,expand=frame>=60&&!deep;
      loading=true;
      const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),8000);
      try{
        const result=await api('studio?symbol='+symbol+(expand?'&deep=1':'&after='+lastClosed),undefined,controller.signal);
        if(rev!==revision||result.account!==key)return;
        if(expand)deep=true;
        const limit=deep?36000:2400;
        for(const bar of result.bars){
          if(bar[0]<=lastClosed&&!expand)continue;
          if(bar[0]+60>(result.server_time||now))continue;
          closed.set(bar[0],bar);lastClosed=Math.max(lastClosed,bar[0]);
        }
        if(result.bars.length){
          closed=new Map([...closed].sort(([a],[b])=>a-b).slice(-limit));
          // Retain only confirmed data and the current sampled candle.
          const current=rows.get(Math.floor(lastTick/60000)*60);
          rows=new Map();
          if(current&&current[0]>lastClosed)rows.set(current[0],current);
          cache=studyCache=null;
        }
        say('Source',(lastClosed?'MT5 closed M1 through '+time(lastClosed)+' UTC. ':'Waiting for closed MT5 candles. ')+
          'Open candles use sampled bids and can be partial until confirmed. Gold lines are selected. Blue lines are watched.');
        draw();
      }catch{
        if(rev===revision)say('Source','MT5 candle history delayed. Keeping the current chart while reconnecting.');
      }finally{
        clearTimeout(timer);
        if(rev===revision){loading=false;nextLoad=Date.now()+5000}
      }
    }
    function alerts(items){
      const entries=Object.values(items||{}).filter(r=>r.phase==='alert'&&r.expires>now);
      const sig=entries.map(r=>r.alert).join();
      if(sig===bannerKey)return;
      bannerKey=sig;banner.hidden=!entries.length;
      banner.replaceChildren(...entries.map(r=>{
        const b=document.createElement('button');
        b.textContent=r.symbol+' · '+r.side+' '+r.event+' reached · Review →';
        b.onclick=()=>{
          if(replay)leaveReplay(true);
          if(symbol!==r.symbol)load(r.symbol);
          location.hash='studio';
          requestAnimationFrame(()=>el('Card').scrollIntoView({block:'center'}));
        };
        return b;
      }));
    }
    function update(page,account,data,ok,clock){
      visible=page==='studio'&&!!account;
      const owner=account?JSON.parse(account):null;
      const next=owner?owner[1]+':'+owner[0]:'';
      if(key!==next){
        key=next;load(symbol);
        if(!key)ctx.clearRect(0,0,canvas.width,canvas.height);
      }
      now=clock;
      const paired=!!owner&&owner[0]===data?.account&&owner[1]===data?.server&&data?.premium_tools;
      if(!reference)alerts(paired&&ok?data.studio:null);
      if(paired)hasWatch=Object.values(data.studio||{}).some(r=>r.phase!=='done');
      if(!visible){
        cancelDrag();
        if(!reference&&host.classList.contains('focus'))el('Focus').click();
        pause();return;
      }
      if(replay){
        if(hasWatch&&host.classList.contains('focus'))el('Focus').click();
        return;
      }
      const q=paired&&data.quotes?.[symbol];
      demo=!!(paired&&data.studio_demo);
      if(paired&&!reference)record=data.studio?.[symbol]||null;
      if(active()&&drag?.handle)cancelDrag();
      const age=q?now-q.time_msc/1000:Infinity;
      ready=!!(ok&&q&&q.bid>0&&q.ask>=q.bid&&age>=-1&&age<=3&&q.time_msc>=lastTick);
      if(paired)currency=data.currency||'';
      const hold=!reference&&ready&&data.studio_holds?.[symbol];
      live=hold&&now-hold.as_of<=3&&data.positions?.find(p=>p.symbol===symbol&&p.source==='Aurum Instant Scalp'&&
        p.side===hold.side&&p.opened===hold.opened);
      if(active()&&tool!=='pan')choose('pan');
      if(!reference&&host.classList.contains('focus')&&Object.values(data?.studio||{}).some(r=>r.phase==='alert'&&r.symbol!==symbol))el('Focus').click();
      if(q?.bid&&q.time_msc>=lastTick){
        quote=q;digits=q.digits??2;
        if(ready&&q.time_msc>lastTick){
          const t=Math.floor(q.time_msc/60000)*60;
          if(t>lastClosed){
            if(offset>0&&lastTick&&Math.floor(lastTick/(60000*frame))!==Math.floor(q.time_msc/(60000*frame))){
              if(drag)drag.offset++;
              offset++;
            }
            sample(rows,q);
          }
          lastTick=q.time_msc;
        }
        say('Bid',price(q.bid));say('Ask','Ask '+price(q.ask));
      }
      el('Time').dataset.live=String(ready);
      say('Time',ready?'● Live bid · '+new Date(q.time_msc).toISOString().slice(11,19)+' UTC':'Historical · waiting for quotes');
      if(paired&&!loading&&Date.now()>=nextLoad&&(!lastClosed||lastClosed<Math.floor(now/60)*60-60||frame>=60&&!deep))history();
      status();draw();
    }
    if(globalThis.ResizeObserver)new ResizeObserver(draw).observe(canvas);
    else window.addEventListener('resize',draw);
    return {update,root,replaying:()=>!!replay,visible:()=>visible};
  }
  return {create,candles,sample,level,metrics,movePlan,planError,analyse,completed,channelPrice,fibPrice,boundary};
})();
