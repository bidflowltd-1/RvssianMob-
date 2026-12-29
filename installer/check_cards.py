"""Exercise the packaged position card markup with mock data in an isolated Chromium profile."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


def check_cards(app):
    browsers=[Path(os.environ.get(root,''))/vendor/'Application'/exe
              for root in ('ProgramFiles','ProgramFiles(x86)')
              for vendor,exe in (('Google/Chrome','chrome.exe'),('Microsoft/Edge','msedge.exe'))]
    browser=next((str(p) for p in browsers if p.is_file()),None) or shutil.which('chrome')
    if not browser:
        print('SKIP: Chrome and Edge unavailable for layout check')
        return
    source=(app/'dashboard.js').read_text(encoding='utf8')
    template=source[source.index("const instantPanel=document.createElement('article')"):source.index('let instantPending=')]
    paint=source[source.index('function renderInstantPositions()'):source.index('function drawInstant(data)')]
    css=''.join(re.findall(r'<style>(.*?)</style>',(app/'dashboard.html').read_text(encoding='utf8'),re.S))
    fixture="""<!doctype html><meta charset="utf-8"><style>"""+css+"""</style><body><script>
    const $=id=>document.getElementById(id), setText=(id,v)=>$(id).textContent=v,
      liveClock=()=>1000,priceText=(s,v)=>v.toFixed(2),instantControlReady=()=>true,quoteFresh=()=>true,
      instantCurrent=true,expectedAccount={account:42,server:'Demo'},liveData={},
      instantData={demo:{account:'Demo:42',triangle:true},holds:{
        XAUUSDm:{strategy:'normal',side:'Buy',count:2,opened:971,as_of:998,limit:120,
          reason:'All six entry checks passed, including trend, impulse and spread.'},
        BTCUSDm:{strategy:'triangle',side:'Sell',count:1,opened:938,as_of:998,limit:90,
          reason:'Price reversed at M2 resistance with aligned live momentum and spread checks.',
          levels:{closed:900,lower:49183.95,upper:49331.57}}}};
    """+template+paint+"""
    document.body.append(instantPanel);
    renderInstantPositions();
    const cards=[...document.querySelectorAll('.isc')];
    if(cards.length===2 && cards.every(e=>e.offsetHeight>70 && e.scrollWidth<=e.clientWidth &&
        e.offsetWidth<=innerWidth && e.querySelector('progress').offsetWidth>0) &&
        $('instantGoldRemaining').innerText==='01:31 left' &&
        $('instantBtcRemaining').innerText==='00:28 left' &&
        $('instantBtcSupport').innerText==='49183.95' &&
        $('instantBtcStrategy').innerText==='M2 triangle' &&
        $('instantGoldStrategy').innerText==='Normal Instant')
      document.body.dataset.verified=String(innerWidth);
    </script>"""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        page=Path(tmp)/'cards.html'
        page.write_text(fixture+studio_fixture(app),encoding='utf8')
        for width in (375,1100):
            result=subprocess.run([browser,'--headless','--disable-gpu','--disable-background-networking',
                '--no-first-run','--no-default-browser-check','--force-device-scale-factor=1',
                '--user-data-dir='+str(Path(tmp)/str(width)),f'--window-size={width},850',
                '--dump-dom',page.as_uri()],capture_output=True,timeout=40,check=True)
            match=re.search(rb'<body data-verified="(\d+)"',result.stdout)
            assert match and (int(match[1])<600)==(width<600), ('Dashboard check failed',width,re.findall(rb'<body[^>]*>',result.stdout),result.stderr[-240:])
            print('PASS: packaged Instant cards, Chart Studio drawings, comparison charts, overlays and 4h Bar Replay at',int(match[1]),'px')


def studio_fixture(app):
    """Exercise the actual packaged renderer with synthetic ticks and a recording API."""
    js=(app/'studio.js').read_text(encoding='utf8')
    css=(app/'studio.css').read_text(encoding='utf8')
    return '<style>'+css+'</style><div id="chartAlerts" hidden></div><article id="studioPanel"></article><script>'+js+"""
    (async()=>{
      const w=document.body.dataset.verified;
      delete document.body.dataset.verified;
      const root=$('studioPanel'),banner=$('chartAlerts'),calls=[];
      const api=async(path,body)=>{
        if(body)calls.push(body);
        if(path.includes('deep=1'))return {account:'Demo:42',bars:Array.from({length:4800},(_,i)=>{
          const base=1900+Math.floor(i/240);
          return [14400+i*60,base,base+3,base-2,base+1];
        })};
        return {account:'Demo:42',bars:Array.from({length:160},(_,i)=>[6000+i*60,2000,2003,1997,2001])};
      };
      const desk=AurumStudio.create(root,banner,api);
      const tick={account:42,server:'Demo',premium_tools:true,studio_demo:true,studio:{},currency:'GBP',
        quotes:{XAUUSDm:{bid:2000,ask:2000.01,digits:2,time_msc:15600000,trade_tick_size:.01,
          trade_tick_value_loss:.82,trade_tick_value_profit:.81,volume_step:.01,volume_min:.01}}};
      let clock=15600;
      const refresh=()=>desk.update('studio','[42,"Demo"]',tick,true,clock);
      refresh();
      await Promise.resolve();
      root.querySelector('[data-frame="3"]').click();
      root.querySelector('[data-tool="level"]').click();
      const c=root.querySelector('canvas'),p={button:0,offsetX:Math.round((c.clientWidth-76)*.8),offsetY:150};
      c.setPointerCapture=()=>{};
      c.onpointerdown(p);c.onpointerup(p);
      $('csDistance').value='2';$('csDistance').oninput();
      refresh();
      $('csWatch').click();
      await Promise.resolve();
      const watch=calls[0];
      if(!w||c.clientHeight<300||root.scrollWidth>root.clientWidth+1||!watch||watch.action!=='watch'||
        watch.distance!==2||watch.shape!=='level'||$('csSelect').options.length!==1)throw Error('chart interaction');
      tick.studio.XAUUSDm={...watch,phase:'alert',id:'watch',alert:'alert',price:2000.01,expires:15630};
      refresh();
      if(banner.hidden||$('csApprove').disabled||$('csApprove').hidden||calls.length!==1)throw Error('alert');
      window.confirm=()=>false;
      $('csApprove').click();
      if(calls.length!==1)throw Error('decline');
      window.confirm=()=>true;
      $('csApprove').click();
      if(calls.length!==2||calls[1].action!=='approve'||calls[1].alert!=='alert')throw Error('approval');
      await Promise.resolve();
      tick.studio={};refresh();
      const ctx=c.getContext('2d'),arc=ctx.arc.bind(ctx),handles=[];
      ctx.arc=(x,y,r,...rest)=>{if(r===5)handles.push([x,y]);arc(x,y,r,...rest)};
      for(const tool of ['long','short']){
        root.querySelector('[data-tool="'+tool+'"]').click();
        const tap={...p,offsetX:Math.round((c.clientWidth-76)*.5),offsetY:Math.round((c.clientHeight-28)/2)};
        handles.length=0;
        c.onpointerdown(tap);c.onpointerup(tap);
        if($('csPosition').hidden||handles.length<3||$('csDirection').textContent!==tool.toUpperCase()||
            !$('csRisk').textContent.includes('GBP')||!$('csRatio').textContent.includes('2.00'))
          throw Error('position placement '+tool);
        const [x,y]=handles.at(-3),target=$('csTarget').value;
        c.onpointerdown({...tap,offsetX:x,offsetY:y});
        c.onpointermove({...tap,offsetX:x,offsetY:y+(tool==='long'?-15:15)});
        c.onpointerup(tap);
        if(target===$('csTarget').value)throw Error('drag target');
        $('csUndo').click();
        if(target!==$('csTarget').value)throw Error('undo');
        $('csRedo').click();
        root.querySelector('[data-r="3"]').click();
        if(!$('csRatio').textContent.includes('3.00'))throw Error('target preset');
        $('csLots').value='.03';$('csLots').onchange();
        $('csFilter').value='on';$('csFilter').onchange();
        refresh();
        if(root.scrollWidth>root.clientWidth+1||$('csWatch').disabled)throw Error('position layout');
      }
      if(calls.length!==2)throw Error('drawing triggered a request');
      $('csWatch').click();
      await Promise.resolve();
      const plan=calls[2];
      if(plan?.action!=='watch'||plan.lots!==.03||!plan.confirm_move||plan.side!=='Sell'||
          !(plan.target<plan.points[0][1]&&plan.stop>plan.points[0][1]))throw Error('watch position');
      tick.studio.XAUUSDm={...plan,phase:'alert',id:'plan',alert:'short',price:2000,expires:15630};
      refresh();
      if(!$('csPlan').textContent.includes('0.03 lot')||!$('csPlan').textContent.includes('SL '+plan.stop.toFixed(2)))
        throw Error('drawn review');
      tick.studio={};
      tick.positions=[{source:'Aurum Instant Scalp',symbol:'XAUUSDm',opened:15590,side:'Sell',volume:.03,profit:1.5,
                       entry:2000,stop:2001,target:1998}];
      tick.studio_holds={XAUUSDm:{side:'Sell',opened:15590,as_of:15600}};
      refresh();
      if($('csHolding').hidden||$('csProgress').value!==80)throw Error('confirmed position');
      $('csMarket').value='BTCUSDm';$('csMarket').onchange({target:$('csMarket')});
      if(!$('csPosition').hidden)throw Error('symbol isolation');
      $('csMarket').value='XAUUSDm';$('csMarket').onchange({target:$('csMarket')});
      refresh();
      if($('csLots').value!=='0.03'||$('csSelect').options.length!==3)throw Error('saved plans');
      await Promise.resolve();
      const tool=name=>root.querySelector('.primaryPane [data-tool="'+name+'"]').click();
      const tapAt=(x,y)=>{
        const point={button:0,offsetX:(c.clientWidth-76)*x,offsetY:(c.clientHeight-28)*y};
        c.onpointerdown(point);c.onpointerup(point);
      };
      tool('fib');tapAt(.47,.62);tapAt(.61,.35);
      if($('csBoundary').hidden||$('csEdge').options.length!==7)throw Error('fib selection');
      $('csDistance').value='3';$('csDistance').oninput();$('csWatch').click();
      await Promise.resolve();
      if(calls.at(-1).shape!=='level'||calls.at(-1).distance!==3)throw Error('fib boundary watch');
      tool('channel');tapAt(.45,.55);tapAt(.6,.44);tapAt(.65,.7);
      if($('csThird').hidden||$('csEdge').options.length!==3)throw Error('channel selection');
      $('csDistance').value='2';$('csDistance').oninput();$('csWatch').click();
      await Promise.resolve();
      if(calls.at(-1).shape!=='line'||calls.at(-1).points.length!==2)throw Error('channel boundary watch');
      const before=calls.length;
      tick.positions=[];tick.studio_holds={};
      tick.quotes.BTCUSDm={...tick.quotes.XAUUSDm,bid:30000,ask:30001};
      $('csLayout').value='split';$('csLayout').onchange();refresh();await Promise.resolve();
      if(root.dataset.layout!=='split'||$('cpMarket').value!=='BTCUSDm'||!$('cpBid').textContent.includes('30000')||
          !$('cpWatch').disabled||!$('csBid').textContent.includes('2000'))throw Error('independent charts');
      $('csLayout').value='stack';$('csLayout').onchange();refresh();
      if(root.dataset.layout!=='stack'||root.scrollWidth>root.clientWidth+1)throw Error('stack layout');
      clock=302400;tick.quotes.XAUUSDm.time_msc=clock*1000;refresh();
      root.querySelector('.primaryPane [data-frame="240"]').click();await Promise.resolve();
      $('csStructure').click();$('csLiquidity').click();refresh();
      if($('csStudy').hidden||$('csStructure').getAttribute('aria-pressed')!=='true')throw Error('overlays');
      await $('csReplay').onclick();
      if($('csReplayBox').hidden||$('csSeek').max!=='20'||root.dataset.layout!=='one')throw Error('4h archive');
      tapAt(.9,.5);
      if($('csReplayTitle').textContent!=='REPLAY'||+$('csSeek').value>=20)throw Error('pick candle');
      $('csSeek').value='6';$('csSeek').oninput({target:$('csSeek')});
      if($('csBid').textContent!=='Close 1906.00'||$('csTape').textContent.includes('1919'))throw Error('future price');
      tick.quotes.XAUUSDm.bid=8877;tick.quotes.XAUUSDm.ask=8877.01;refresh();
      if($('csBid').textContent!=='Close 1906.00'||!$('csWatch').disabled)throw Error('replay isolation');
      $('csNext').click();if($('csBid').textContent!=='Close 1907.00')throw Error('step');
      $('csBack').click();if($('csBid').textContent!=='Close 1906.00')throw Error('rewind');
      $('csSpeed').value='5';$('csPlay').click();$('csPlay').click();
      $('csDate').value=new Date(14400*10*1000).toISOString().slice(0,16);$('csGo').click();
      if($('csSeek').value!=='10')throw Error('date select');
      tool('level');tapAt(.93,.45);
      if($('csSelect').options.length!==1||$('csSelect').value!=='0')throw Error('replay annotation');
      await $('csWatch').onclick();await $('csApprove').onclick();
      if(calls.length!==before)throw Error('replay submission');
      $('csExit').click();refresh();await Promise.resolve();
      if($('csSelect').options.length!==5||root.dataset.layout!=='stack'||$('csBid').textContent!=='8877.00')throw Error('restore live');
      if(root.scrollWidth>root.clientWidth+1)throw Error('overflow');
      document.body.dataset.verified=w;
    })().catch(e=>document.body.dataset.failure=e.message);
    </script>"""
