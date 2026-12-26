"""Isolated higher-timeframe research. No broker calls, model adoption or order hooks."""
from bisect import bisect_right
from math import isfinite
from threading import Lock, Thread
from trendline import WINDOW, inspect_line
from trend_channels import dual

M15,H1=900,3600
MODES=('M15 alone','M15 + H1 momentum','M15 + H1 line','M15 + H1 momentum and line','H1 alone')
COST=.03


def confirm(hourly,times,decision,detect=inspect_line):
    # Times are bar opens. The latest valid H1 close is at or before decision.
    end=bisect_right(times,decision-H1)
    if end<4 or times[end-1]+H1!=decision//H1*H1 or times[end-1]-times[end-4]!=3*H1:
        return 0,0,None
    bars=hourly[max(0,end-WINDOW):end]
    if any(not isfinite(b.close) or b.close<=0 for b in bars[-4:]):
        return 0,0,None
    delta=bars[-1].close-bars[-4].close
    direction=int(delta>0)-int(delta<0)
    result=detect(bars,H1)
    return direction,result.get('bias',0),times[end-1]+H1


def simulate(plan,forward,decision,period):
    if not forward or forward[0].time!=decision:
        return None
    side=plan['direction']
    stop,target=plan['stop'],plan['target']
    entry=forward[0].open+(forward[0].spread if side==1 else 0)
    risk=side*(entry-stop)
    if risk<=0 or side*(target-entry)<=0 or forward[0].spread>.10*risk:
        return None
    for n,b in enumerate(forward,1):
        if (b.time%period or (n>1 and not 0<b.time-forward[n-2].time<=4*86400) or not all(map(isfinite,(b.open,b.high,b.low,b.close,b.spread)))
                or b.spread<0 or not 0<b.low<=min(b.close,b.open)<=max(b.close,b.open)<=b.high):
            return None
        offset=b.spread if side<0 else 0
        worst=(b.low if side>0 else b.high)+offset
        best=(b.high if side>0 else b.low)+offset
        if side*(worst-stop)<=0:
            price=stop+side*min(0,side*(b.open+offset-stop))
            break
        if side*(best-target)>=0:
            price=target
            break
        price=b.close+offset
    return n,(price-entry)*side/risk-COST


def stats(values):
    total=peak=dd=0.
    for r in values:
        total+=r
        peak=max(peak,total)
        dd=max(dd,peak-total)
    return dict(count=len(values),wins=sum(r>0 for r in values),net=round(total,2),
                average=round(total/len(values),3) if values else None,drawdown=round(dd,2))


def compare(candles,hourly,detect=inspect_line):
    times=[b.time for b in hourly]
    results=[[] for _ in MODES]
    if len(candles)<WINDOW:
        return {}
    start=candles[WINDOW-1].time+M15
    end=candles[-1].time+M15
    if len(times)>=WINDOW and times[WINDOW-1]+H1<end and times[-1]+2*H1>start:
        start=max(start,times[WINDOW-1]+H1)
        end=min(end,times[-1]+2*H1-1)
    split=start+int(.70*(end-start))
    for bars,period,hold in ((candles,M15,24),(hourly,H1,6)):
        busy=[0]*len(MODES)
        for i in range(WINDOW-1,len(bars)-hold):
            decision=bars[i].time+period
            if decision<start or bars[i+hold].time+period>end:
                continue
            plan=detect(bars[i-WINDOW+1:i+1],period)
            side=plan.get('direction')
            if not side:
                continue
            allowed=[4] if period==H1 else [0]
            if period==M15:
                momentum,bias,_=confirm(hourly,times,decision,detect)
                if momentum==side:
                    allowed.append(1)
                if bias==side:
                    allowed.append(2)
                    if momentum==side:
                        allowed.append(3)
            fill=simulate(plan,bars[i+1:i+1+hold],decision,period)
            if fill:
                duration,r=fill
                for mode in allowed:
                    if i>=busy[mode]:
                        results[mode].append((decision,r))
                        busy[mode]=i+duration
    if start>=end:
        return {}
    return dict(start=start,end=end,split=split,rows=[
        dict(name=name,**stats([r for _,r in pairs]),recent=stats([r for t,r in pairs if t>=split]))
        for name,pairs in zip(MODES,results)])


def chart(bars,period,detect=inspect_line):
    line=detect(bars,period)
    if 'start' in line or 'edges' in line:
        line['candles']=[[b.open,b.high,b.low,b.close] for b in bars[-WINDOW:]]
    return line


def study(candles,hourly,detect=inspect_line):
    decision=candles[-1].time+M15
    hourly=[b for b in hourly if b.time+H1<=decision]
    momentum,bias,close=confirm(hourly,[b.time for b in hourly],decision,detect)
    setup=chart(candles,M15,detect)
    side=setup.get('direction')
    return dict(as_of=decision,hour_close=close,momentum=momentum,bias=bias,
                aligned=bool(side and momentum==side),strict=bool(side and momentum==bias==side),
                m15=setup,h1=chart(hourly,H1,detect) if close else None,comparison=compare(candles,hourly,detect))


# Only copy bounded, immutable candle tuples from Main. Run replay on demand
# outside the trading lock and discard results if the account or bar changes.
_lock=Lock()
_inputs={}
_results={}
_running=set()


def supply(symbol,account,candles,hourly):
    if not candles:
        return
    data=(account,tuple(candles[-2000:]),tuple(hourly[-600:]))
    with _lock:
        # Forced training may supply identical completed candles. Keep the existing
        # result and any in-flight worker instead of needlessly restarting replay.
        if _inputs.get(symbol)==data:
            return
        _inputs[symbol]=data
        _results.pop(symbol,None)


def _build(symbol,data):
    try:
        result=study(data[1],data[2],dual)
        result['baseline']=compare(data[1],data[2])
    except Exception:
        result=dict(error='Unable to evaluate closed candles.')
    with _lock:
        if _inputs.get(symbol) is data:
            _results[symbol]=result
        _running.discard(symbol)


def dashboard(account):
    output={}
    with _lock:
        for symbol,data in _inputs.items():
            if data[0]!=account:
                continue
            if symbol in _results:
                output[symbol]=_results[symbol]
            elif symbol not in _running:
                _running.add(symbol)
                try:
                    Thread(target=_build,args=(symbol,data),daemon=True).start()
                except RuntimeError:
                    _running.discard(symbol)
    return output



