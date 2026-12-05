const $=id=>document.getElementById(id);
let token='';
async function api(path,body){
  const res=await fetch('/api/'+path,{method:body?'POST':'GET',headers:{'X-Admin-Token':token,'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined,cache:'no-store'});
  const data=await res.json();
  if(!res.ok)throw Error(data.error||'Request failed.');
  return data;
}
const stamp=t=>t?new Date(t*1000).toLocaleString():'—';
function notice(text){$('notice').textContent=text}
function setText(id,text){$(id).textContent=text}
async function refresh(){
 try{
  const [data,events]=await Promise.all([api('status'),api('events')]);
  $('login').hidden=true;$('workspace').hidden=false;
  const r=data.runtime,s=data.settings,m=r.model||{};
  setText('connection',r.connection);
  setText('account',r.account?r.account.server+' · account '+r.account.account+' · '+r.account.symbol+' · equity '+r.account.currency+' '+r.account.equity.toFixed(2):r.last_error||'Waiting for terminal');
  setText('mode',!s.armed?'Disarmed':s.live?'Live':'Paper');
  setText('bar',r.last_bar?'Last closed H1 bar '+stamp(r.last_bar)+' · gold '+r.last_close:'Waiting for closed candles');
  setText('lastDecision',r.reading?r.reading.event+' '+(r.reading.direction>0?'bullish':'bearish')+' · model '+(r.reading.probability===null?'warming up':(r.reading.probability*100).toFixed(1)+'% probability of higher close'):'Waiting for a confirmed structure event');
  $('live').checked=s.live;
  const ready=r.connection==='connected' && r.account?.trade_allowed && r.bars>0;
  $('arm').disabled=!ready;
  $('live').disabled=!ready;
  if(document.activeElement!==$('risk'))$('risk').value=s.risk_percent;
  if(document.activeElement!==$('daily'))$('daily').value=s.daily_limit;
  if(document.activeElement!==$('lots'))$('lots').value=s.max_lots;
  setText('learning',(m.resolved||0)+' labels learned · '+(m.scored||0)+' walk-forward forecasts scored · model Brier '+(m.brier?.toFixed(3)||'—')+' · baseline '+(m.baseline_brier?.toFixed(3)||'—'));
  setText('version','Running version '+r.version);
  $('events').replaceChildren(...events.map(e=>{
    const div=document.createElement('div');div.className='event';
    const title=document.createElement('strong'),detail=document.createElement('div'),time=document.createElement('small');
    title.textContent=e.kind;detail.textContent=typeof e.detail==='string'?e.detail:JSON.stringify(e.detail);
    time.textContent=stamp(e.time);div.append(title,detail,time);return div;
  }));
 }catch(err){notice(err.message)}
}
$('connect').onclick=async()=>{token=$('token').value.trim();$('token').value='';await refresh()};
$('arm').onclick=async()=>{try{await api('settings',{armed:true});notice('Bot armed.');await refresh()}catch(err){notice(err.message)}};
$('stop').onclick=async()=>{try{await api('settings',{armed:false});notice('Bot disarmed.');await refresh()}catch(err){notice(err.message)}};
$('live').onchange=async e=>{try{await api('settings',{live:e.target.checked});notice(e.target.checked?'Live orders enabled.':'Paper mode enabled.');await refresh()}catch(err){notice(err.message);await refresh()}};
$('save').onclick=async()=>{try{await api('settings',{risk_percent:+$('risk').value,daily_limit:+$('daily').value,max_lots:+$('lots').value});notice('Limits saved.');await refresh()}catch(err){notice(err.message)}};
$('check').onclick=async()=>{try{const r=await api('updates');notice(r.configured?'Git origin is configured. Disarm before pulling updates.':'No Git origin configured yet.')}catch(err){notice(err.message)}};
$('update').onclick=async()=>{try{const r=await api('updates',{});notice(r.message)}catch(err){notice(err.message)}};
setInterval(()=>{if(token&&!document.hidden)refresh()},15000);
