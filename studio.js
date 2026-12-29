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
  const template=`
    <div class="row bar">
      <select id="csMarket" aria-label="Market"><option value="XAUUSDm">Gold · XAUUSDm</option><option value="BTCUSDm">Bitcoin · BTCUSDm</option></select>
      <span class="price" id="csBid"></span><small id="csAsk"></small><span id="csTime" class="time"></span>
      <div class="row push" aria-label="Candle interval">
        ${[1,2,3,5,15,60].map(v=>'<button data-frame="'+v+'">'+(v===60?'1h':v+'m')+'</button>').join('')}
      </div>
    </div>
    <div class="layout">
      <div class="plot">
        <div class="row toolbar">
          <button data-tool="pan">✥ Move</button><button data-tool="level">─ Level</button>
          <button data-tool="line">╱ Trendline</button><button data-tool="zone">▭ Zone</button>
          <button data-tool="long" title="Place a long position">↗ Long</button>
          <button data-tool="short" title="Place a short position">↘ Short</button>
          <button class="push" id="csLess" aria-label="Zoom out">−</button><button id="csMore" aria-label="Zoom in">+</button>
          <button id="csReset">Latest</button>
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
        <div class="stage"><canvas aria-label="MT5 bid candles with personal drawings"></canvas></div>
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
        <div class="row"><button id="csName">Rename</button><button id="csRemove">Delete</button></div>
        <div class="row" id="csPrices" hidden>
          <label>Price A<input type="number" step="any" id="csA"></label>
          <label>Price B<input type="number" step="any" id="csB"></label>
        </div>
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
          <div class="row"><button class="primary" hidden id="csApprove">Review demo</button><button hidden id="csCancel">Stop</button></div>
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
  function create(root,banner,api){
    root.innerHTML=template;
    const el=id=>root.querySelector('#cs'+id);
    const say=(id,msg)=>{const n=el(id); if(n.textContent!==msg)n.textContent=msg};
    const canvas=root.querySelector('canvas'),ctx=canvas.getContext('2d');
    const frames=root.querySelectorAll('[data-frame]'),tools=root.querySelectorAll('[data-tool]');
    const symbols=['XAUUSDm','BTCUSDm'];
    let key='',symbol=symbols[0],frame=2,scheme='jade',grid=true,ema=false,count=85,offset=0;
    let shapes=[],index=-1,tool='pan',anchor=null,hover=null,drag=null,axes=null;
    let visible=false,ready=false,demo=false,quote=null,digits=2,now=0,record=null,request=false;
    let rows=new Map(),lastClosed=0,lastTick=0,loading=false,nextLoad=0,revision=0,bannerKey='';
    let lastAlert='',currency='',snapOn=false,hidden=false,handles=[],undo=[],redo=[],live=null;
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
    const active=()=>record&&record.phase!=='done';
    function save(){
      if(!key)return;
      try{localStorage.setItem(storeKey(),JSON.stringify({frame,scheme,grid,ema,count,snapOn,shapes,index}))}
      catch{say('Saved','Local storage unavailable. These changes are temporary.')}
    }
    function load(target){
      symbol=target;el('Market').value=symbol;revision++;
      record=quote=axes=drag=hover=live=null;ready=loading=demo=false;
      hidden=false;currency='';handles=[];undo=[];redo=[];digits=2;
      rows=new Map();lastClosed=lastTick=offset=nextLoad=0;
      let s={};
      try{s=JSON.parse(localStorage.getItem(storeKey()))||{}}catch{}
      frame=[1,2,3,5,15,60].includes(s.frame)?s.frame:2;
      scheme=['gold','ice'].includes(s.scheme)?s.scheme:'jade';
      snapOn=s.snapOn===true;grid=s.grid!==false;ema=!!s.ema;count=Number.isInteger(s.count)?Math.max(18,Math.min(240,s.count)):85;
      el('Palette').value=scheme;
      shapes=Array.isArray(s.shapes)?s.shapes.filter(d=>['level','zone','line','position'].includes(d?.shape)&&
        Array.isArray(d.points)&&d.points.length===(d.shape==='level'||position(d)?1:2)&&
        d.points.every(p=>p?.length===2&&Number.isFinite(p[0])&&Number.isFinite(p[1]))):[];
      index=shapes[s.index]?s.index:shapes.length-1;
      say('Error','');say('Bid','—');say('Ask','');say('Tape','');say('Source','Waiting for MT5 history…');
      choose('pan');list();status();draw();
    }
    function choose(name){
      tool=name;anchor=null;if(name!=='pan')hidden=false;
      for(const b of tools)b.setAttribute('aria-pressed',b.dataset.tool===tool);
      say('Hint',['long','short'].includes(name)?'Tap the entry price, then drag SL and TP':name==='pan'&&position(selected())?'Drag the entry to move the plan · drag SL or TP to resize':name==='pan'?'Drag to pan · scroll to zoom':name==='level'?'Pick a price':name==='line'?'Pick the start of the line':'Pick one corner of the zone');
    }
    function list(){
      el('Select').replaceChildren(...shapes.map((d,i)=>new Option(d.name,String(i))));
      if(!shapes.length)el('Select').add(new Option('Draw on the chart',''));
      el('Select').selectedIndex=Math.max(0,index);
      const d=selected();
      el('Position').hidden=!position(d);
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
      const blocked=!!active()||request;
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
      el('Watch').disabled=!ready||!demo||!!active()||request||!d||(position(d)?!!planError(d,quote):!(d.distance>0));
      el('Card').dataset.phase=phase||'idle';
      if(alert&&r.alert!==lastAlert){
        lastAlert=r.alert;
        requestAnimationFrame(()=>el('Card').scrollIntoView({block:'nearest'}));
      }
      say('State',({watch:'Watching · '+r?.event,alert:'Setup reached · '+sec+'s',queued:'Checking demo order',done:'Watch ended'})[phase]||'No active watch');
      const levels=x=>x.shape==='zone'?x.points.map(p=>p[1]).sort((a,b)=>a-b).map(price).join(' – '):price(level(x,quote?.time_msc/1000||now));
      say('Level',d?d.shape+' · '+levels(d):'Choose Level, Trendline or Zone above.');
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
      say('Result',r?.message||(!demo?'Watching requires a paired MT5 demo account.':!ready?'Waiting for fresh broker quotes.':
        position(d)?'Drawing only. Start a watch to receive an alert. Every demo order requires approval.':'Set a stop distance and watch. No order without your approval.'));
      el('Approve').hidden=!alert;el('Approve').disabled=!ready||!demo||!(sec>0)||request;
      el('Cancel').hidden=!r;el('Cancel').disabled=request;
      say('Cancel',alert?'Decline':phase==='done'?'Dismiss':'Stop watch');
    }
    async function send(action){
      if(request||!key)return;
      const r=record,body={action,account:key,symbol};
      if(action==='watch'){
        if(!selected()||!ready||!demo||active())return;
        const {points,shape,side,event,distance}=selected();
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
    el('Select').onchange=e=>{index=+e.target.value;list();save();status();draw()};
    el('Remove').onclick=()=>{checkpoint();shapes.splice(index,1);index=shapes.length-1;list();save();status();draw()};
    el('Name').onclick=()=>{
      const result=prompt('Drawing name',selected().name)?.trim().slice(0,50);
      if(result){checkpoint();selected().name=result;list();save();draw()}
    };
    ['A','B'].forEach((id,i)=>{
      el(id).onchange=()=>{
        const value=Number(el(id).value);
        if(selected()&&value>0&&Number.isFinite(value)){
          checkpoint();selected().points[i][1]=value;save();draw();status();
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
      const focus=root.classList.toggle('focus');
      el('Focus').setAttribute('aria-pressed',focus);
      say('Focus',focus?'Exit focus':'⛶ Focus');draw();
    };
    document.addEventListener('keydown',e=>{
      if(e.key==='Escape'&&visible){
        if(root.classList.contains('focus'))el('Focus').click();
        choose('pan');draw();
      }
    });
    for(const id of ['Side','Event','Distance'])el(id).oninput=()=>{
      if(!selected())return;
      checkpoint();selected()[id.toLowerCase()]=id==='Distance'?Number(el(id).value):el(id).value;
      save();ruleText();status();
    };
    for(const b of tools)b.onclick=()=>{choose(b.dataset.tool);draw()};
    for(const b of frames)b.onclick=()=>{frame=+b.dataset.frame;offset=0;choose('pan');save();draw()};
    el('Palette').onchange=e=>{scheme=e.target.value;save();draw()};
    el('Grid').onclick=()=>{grid=!grid;save();draw()};
    el('Ema').onclick=()=>{ema=!ema;save();draw()};
    function zoom(factor){count=Math.min(240,Math.max(18,Math.round(count*factor)));save();draw()}
    el('Reset').onclick=()=>{offset=0;hover=null;draw()};
    el('Less').onclick=()=>zoom(1.25);el('More').onclick=()=>zoom(.8);
    canvas.onwheel=e=>{e.preventDefault();zoom(e.deltaY<0?.85:1.18)};
    function hit(e){
      return handles.filter(h=>Math.abs(h.y-e.offsetY)<14&&e.offsetX>=h.left&&e.offsetX<=h.right)
        .sort((a,b)=>Math.abs(a.y-e.offsetY)-Math.abs(b.y-e.offsetY))[0];
    }
    canvas.onpointerdown=e=>{
      if(!axes||e.button!==0)return;
      canvas.setPointerCapture(e.pointerId);
      const h=tool==='pan'&&!active()&&!request&&hit(e);
      drag={x:e.offsetX,y:e.offsetY,offset,step:axes.step};
      if(h){
        index=h.index;
        Object.assign(drag,{handle:h.handle,base:shapes[index],axes,before:snapshot()});
        list();status();draw();
      }
    };
    canvas.onpointermove=e=>{
      hover={x:e.offsetX,y:e.offsetY};
      canvas.style.cursor=tool==='pan'&&hit(e)?'ns-resize':'crosshair';
      if(drag?.handle){
        if(active()||request)return;
        const a=drag.axes,origin=drag.base.points[0];
        const p=a.point(e.offsetX,e.offsetY)||[origin[0],a.value(e.offsetY)];
        const next=movePlan(drag.base,drag.handle,p,snap);
        if(next){
          shapes[index]=next;syncPlan(next);status();
        }
      }else if(drag&&tool==='pan')offset=drag.offset+Math.round((e.offsetX-drag.x)/drag.step);
      draw();
    };
    canvas.onpointercancel=canvas.onpointerleave=()=>{
      if(drag?.handle){shapes[index]=drag.base;syncPlan(drag.base);status()}
      hover=drag=null;draw();
    };
    canvas.onpointerup=e=>{
      if(!drag||!axes)return;
      const finished=drag;drag=null;
      if(finished.handle){
        if(active()||request){shapes[index]=finished.base;syncPlan(finished.base)}
        else if(finished.before!==snapshot()){checkpoint(finished.before);save()}
        status();draw();return;
      }
      if(tool==='pan'||active()||request)return;
      const p=axes.point(e.offsetX,e.offsetY);
      if(!p||p[1]<=0)return;
      const plan=tool==='long'||tool==='short';
      if(!plan&&tool!=='level'&&!anchor){
        anchor=p;say('Hint',tool==='line'?'Pick another time to finish':'Pick the opposite corner');draw();return;
      }
      if(anchor&&(tool==='line'?anchor[0]===p[0]:anchor[1]===p[1]))return;
      checkpoint();
      if(plan){
        const long=tool==='long',sign=long?1:-1;
        const risk=Math.min(p[1]/4,Math.max((axes.max-axes.min)*.105,10*tick(),(quote?quote.ask-quote.bid:0)*6));
        shapes.push({shape:'position',points:[p],side:long?'Buy':'Sell',event:'touch',
          name:(long?'Long':'Short')+' '+(shapes.length+1),confirm_move:false,
          stop:snap(p[1]-sign*risk),target:snap(p[1]+2*sign*risk),lots:.01});
      }else shapes.push({shape:tool,name:({line:'Trendline',level:'Level',zone:'Zone'})[tool]+' '+(shapes.length+1),
        points:anchor?[anchor,p]:[p],event:'touch',side:'Buy',distance:null});
      index=shapes.length-1;choose('pan');list();save();status();draw();
    };
    function draw(){
      if(!visible)return;
      handles=[];
      el('Snap').setAttribute('aria-pressed',snapOn);say('Hide',hidden?'Show drawings':'Hide drawings');
      for(const b of frames)b.setAttribute('aria-pressed',Number(b.dataset.frame)===frame);
      el('Ema').setAttribute('aria-pressed',ema);el('Grid').setAttribute('aria-pressed',grid);
      const w=canvas.clientWidth,h=canvas.clientHeight,ratio=window.devicePixelRatio||1;
      if(w<120||h<100)return;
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
      const data=candles([...rows.values()].sort((a,b)=>a[0]-b[0]),frame*60);
      if(!data.length){
        axes=null;say('Tape','');text('Waiting for MT5 candles…',20,30);return;
      }
      const right=w-76,bottom=h-28;
      const watched=active()&&position(record),personal=!hidden&&position(selected());
      const future=(personal||watched||tool==='long'||tool==='short')?Math.min(145,right*.3):0;
      const n=Math.max(4,Math.min(count,Math.floor((right-future)/3)));
      offset=Math.min(Math.max(0,data.length-n),Math.max(0,offset));
      const end=data.length-offset,start=Math.max(0,end-n),bars=data.slice(start,end);
      const viewport=drag?.handle&&drag.axes;
      const range=bars.flatMap(r=>[r[2],r[3]]);
      const inView=d=>d.points[0][0]>=bars[0][0]&&d.points[0][0]<bars.at(-1)[0]+60*frame;
      const plan=watched?record:personal?selected():null;
      if(plan&&metrics(plan)&&(!offset||inView(plan)))range.push(plan.stop,plan.target);
      if(live&&!offset&&live.stop>0&&live.target>0)range.push(live.stop,live.target);
      const low=Math.min(...range),high=Math.max(...range);
      const pad=Math.max((high-low)*.12,10**(-digits)*8);
      const min=viewport?viewport.min:low-pad,max=viewport?viewport.max:high+pad;
      const step=(right-future)/(n+3),x=i=>right-future-(bars.length+1.5-i)*step,y=p=>bottom*(max-p)/(max-min);
      const ix=a=>Math.round((a-x(0))/step);
      const value=b=>snap(max-Math.min(bottom,Math.max(0,b))*(max-min)/bottom);
      const point=(a,b)=>{
        const candle=bars[ix(a)];
        if(!candle||b<0||b>bottom)return null;
        let v=value(b);
        if(snapOn)v=candle.slice(1).reduce((best,p)=>Math.abs(p-v)<Math.abs(best-v)?p:best);
        return [candle[0],snap(v)];
      };
      axes={step,point,value,min,max};
      const focus=hover&&bars[ix(hover.x)]||bars.at(-1);
      say('Tape',time(focus[0])+' UTC   ·   '+['O','H','L','C'].map((k,i)=>k+' '+price(focus[i+1])).join('    '));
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
      const overlays=(hidden?[]:shapes).map((d,i)=>[d,i===index?gold:'#8197b8']);
      const boxes=[];
      if(active())overlays.push([record,'#70cbff']);
      if(anchor&&hover){
        const p=point(hover.x,hover.y);
        if(p&&p[0]!==anchor[0])overlays.push([{shape:tool,points:[anchor,p]},gold]);
      }
      ctx.save();ctx.beginPath();ctx.rect(0,0,right,bottom);ctx.clip();
      for(const [d,color] of overlays){
        if(position(d)){
          const m=metrics(d,quote);
          if(!m||(!inView(d)&&(d!==plan||offset))||(watched&&d!==record&&
            d.points[0][1]===record.points[0][1]&&record.stop===d.stop&&record.target===d.target))continue;
          const i=bars.findIndex(r=>r[0]===Math.floor(d.points[0][0]/(60*frame))*60);
          const left=i<0?8:Math.max(5,Math.min(x(i),right-86)),end=Math.min(right-2,left+Math.max(135,step*20));
          const entry=y(m.entry),target=y(d.target),stop=y(d.stop),selectedBox=d===plan;
          ctx.fillStyle=selectedBox?'#2cc89b42':'#2cc89b18';ctx.fillRect(left,entry,end-left,target-entry);
          ctx.fillStyle=selectedBox?'#ed706348':'#ed70631a';ctx.fillRect(left,entry,end-left,stop-entry);
          boxes.push({d,m,left,end,entry,stop,target,color,selectedBox});
          continue;
        }
        if(d.shape==='zone'){
          const a=y(d.points[0][1]),b=y(d.points[1][1]);
          ctx.fillStyle=color+'19';ctx.fillRect(0,a,right,b-a);
          for(const z of [a,b])line(0,z,right,z,color,[5,3]);
        }else if(d.shape==='level')line(0,y(d.points[0][1]),right,y(d.points[0][1]),color,[5,3]);
        else{
          // Connect at actual candle times so closed sessions do not skew projected levels.
          ctx.beginPath();ctx.setLineDash([]);ctx.strokeStyle=color;
          bars.forEach((r,i)=>ctx.lineTo(x(i),y(level(d,r[0]))));
          ctx.lineTo(right,y(level(d,bars.at(-1)[0]+frame*60*2.5)));ctx.stroke();
        }
        if(d===selected()||d===record){
          for(const [t,p] of d.points){
            const i=bars.findIndex(r=>r[0]===Math.floor(t/(60*frame))*60);
            if(i>=0){ctx.fillStyle=color;ctx.beginPath();ctx.arc(x(i),y(p),4,0,Math.PI*2);ctx.fill()}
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
      if(live&&!offset){
        for(const [value,color] of [[live.entry,gold],[live.target,'#58dfb7'],[live.stop,'#ff8988']]){
          if(value>0)line(0,y(value),right,y(value),color,[7,5]);
        }
      }
      for(const box of boxes.sort((a,b)=>Number(a.selectedBox)-Number(b.selectedBox))){
        const {d,m,left,end,entry,stop,target,color,selectedBox}=box;
        const rows=[['target',target,'TP '+price(d.target),'#66ebbf'],['stop',stop,'SL '+price(d.stop),'#ff938d'],
          ['entry',entry,(d.side==='Buy'?'Long ':'Short ')+price(m.entry),color]];
        for(const [handle,b,label,tint] of rows){
          line(left,b,end,b,tint);
          if(!active()&&!request)handles.unshift({index:shapes.indexOf(d),handle,y:b,left:left-10,right:end+8});
          if(selectedBox){
            const w=ctx.measureText(label).width+12;
            ctx.fillStyle='#101a26f2';ctx.fillRect(end-w,b-10,w,20);
            text(label,end-w+6,b,tint);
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
      if(quote&&!offset){
        const p=y(quote.bid),color=ready?(quote.bid>=bars.at(-1)[1]?up:down):muted;
        if(p>=0&&p<=bottom){
          line(0,p,right,p,color,[2,4]);ctx.fillStyle=color;ctx.fillRect(right,p-10,76,20);
          text(price(quote.bid),right+7,p,'#08121c');
        }
      }
      if(hover&&!drag?.handle&&point(hover.x,hover.y)){
        const a=x(ix(hover.x)),b=hover.y;
        line(a,0,a,bottom,muted,[4,4]);line(0,b,right,b,muted,[4,4]);
        ctx.fillStyle='#35465a';ctx.fillRect(right,b-10,76,20);
        text(price(point(hover.x,b)[1]),right+7,b,'#fff');
      }
    }
    async function history(){
      const rev=revision;
      loading=true;
      const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),8000);
      try{
        const result=await api('studio?symbol='+symbol+'&after='+lastClosed,undefined,controller.signal);
        if(rev!==revision||result.account!==key)return;
        for(const bar of result.bars){rows.set(bar[0],bar);lastClosed=bar[0]}
        if(rows.size>2420)rows=new Map([...rows].sort(([a],[b])=>a-b).slice(-2401));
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
      alerts(paired&&ok?data.studio:null);
      if(!visible){
        if(root.classList.contains('focus'))el('Focus').click();
        return;
      }
      const q=paired&&data.quotes?.[symbol];
      demo=!!(paired&&data.studio_demo);
      if(paired)record=data.studio?.[symbol]||null;
      const age=q?now-q.time_msc/1000:Infinity;
      ready=!!(ok&&q&&q.bid>0&&q.ask>=q.bid&&age>=-1&&age<=3&&q.time_msc>=lastTick);
      if(paired)currency=data.currency||'';
      const hold=ready&&data.studio_holds?.[symbol];
      live=hold&&now-hold.as_of<=3&&data.positions?.find(p=>p.symbol===symbol&&p.source==='Aurum Instant Scalp'&&
        p.side===hold.side&&p.opened===hold.opened);
      if(active()&&tool!=='pan')choose('pan');
      if(root.classList.contains('focus')&&Object.values(data?.studio||{}).some(r=>r.phase==='alert'&&r.symbol!==symbol))el('Focus').click();
      if(q?.bid&&q.time_msc>=lastTick){
        quote=q;digits=q.digits??2;
        if(ready&&q.time_msc>lastTick){
          const t=Math.floor(q.time_msc/60000)*60;
          if(t>lastClosed){
            if(offset&&lastTick&&Math.floor(lastTick/(60000*frame))!==Math.floor(q.time_msc/(60000*frame)))offset++;
            sample(rows,q);
          }
          lastTick=q.time_msc;
        }
        say('Bid',price(q.bid));say('Ask','Ask '+price(q.ask));
      }
      el('Time').dataset.live=String(ready);
      say('Time',ready?'● Live bid · '+new Date(q.time_msc).toISOString().slice(11,19)+' UTC':'Historical · waiting for quotes');
      if(paired&&!loading&&Date.now()>=nextLoad&&(!lastClosed||lastClosed<Math.floor(now/60)*60-60))history();
      status();draw();
    }
    if(globalThis.ResizeObserver)new ResizeObserver(draw).observe(canvas);
    else window.addEventListener('resize',draw);
    return {update};
  }
  return {create,candles,sample,level,metrics,movePlan,planError};
})();
