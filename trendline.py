"""Read-only M1 trendline research. No broker, quota or execution dependencies."""
from math import isfinite

WINDOW = 80
HOLD = 12


def inspect_line(bars, period=60):
    """Use only closed candles. Pivots require two later candles before the decision."""
    if period not in (60,900,3600):
        raise ValueError('Unsupported study timeframe')
    frame={60:'M1',900:'M15',3600:'H1'}[period]
    if len(bars)<WINDOW:
        return dict(status=f'Collecting 80 closed {frame} candles.')
    bars=bars[-WINDOW:]
    if period==60 and any(b.time-a.time!=60 for a,b in zip(bars,bars[1:])):
        return dict(status='Waiting for 80 consecutive M1 candles after a gap.')
    # Higher frames use trading-bar indices across session closures.
    if period!=60 and (any(b.time%period for b in bars) or
            any(b.time<=a.time or b.time-a.time>4*86400 for a,b in zip(bars,bars[1:])) or
            bars[-1].time-bars[-4].time!=3*period):
        return dict(status='Waiting for consistent closed candles.')
    if any(not all(map(isfinite,(b.open,b.high,b.low,b.close,b.spread))) or
           b.spread<0 or not 0<b.low<=min(b.open,b.close)<=max(b.open,b.close)<=b.high for b in bars):
        return dict(status='Invalid candle data.')
    now=bars[-1]
    atr=sum(max(b.high-a.close,a.close-b.low,b.high-b.low)
            for a,b in zip(bars[-16:-2],bars[-15:-1]))/14
    if atr<=0:
        return dict(status='Waiting for price movement.')
    # Last fully closed five-minute bar vs three M5 closes earlier.
    end=WINDOW-1-((now.time+60)//60)%5
    momentum=bars[end].close-bars[end-15].close if period==60 else 0
    tolerance=.18*atr
    candidates=[]
    for side in (1,-1):
        # Reflect resistance so the same rules handle both directions.
        edge=[b.low if side==1 else -b.high for b in bars]
        pivots=[i for i in range(2,WINDOW-3)
                if edge[i]<min(edge[i-2],edge[i-1],edge[i+1],edge[i+2])]
        if len(pivots)<2:
            continue
        j=pivots[-1]
        i=next((k for k in reversed(pivots[:-1]) if j-k>=5 and edge[j]>edge[k]),None)
        if i is None:
            continue
        slope=(edge[j]-edge[i])/(j-i)
        def line(k):
            return edge[i]+slope*(k-i)
        if any(edge[k]<line(k)-tolerance for k in range(i+1,j)):
            continue
        dist=[side*b.close-line(k) for k,b in enumerate(bars)]
        broken=next((k for k in range(j+1,WINDOW-1) if dist[k]<-tolerance),None)
        level=line(WINDOW-1)
        kind=None
        if broken is None:
            if edge[-1]<=level+tolerance and dist[-1]>tolerance and side*(now.close-now.open)>0:
                kind='Sweep reclaim' if edge[-1]<level-tolerance else 'Bounce'
            direction=side
            status='Watching for a rejection or a confirmed break.'
        else:
            if broken<j+2 or WINDOW-1-broken>8 or any(d>tolerance for d in dist[broken+1:-1]):
                continue
            far=now.high if side==1 else -now.low
            if far>=level-tolerance and dist[-1]<-tolerance and side*(now.close-now.open)<0:
                kind='Break and retest'
            direction=-side
            status='Break confirmed. Waiting for a retest from the other side.'
        result=dict(start=i,pivot=j,first=side*edge[i],last=side*level,
                    line='Rising support' if side==1 else 'Falling resistance',status=status)
        if period!=60:
            result['bias']=side if broken is None and dist[-1]>=0 else 0
        if kind:
            entry=now.close+(now.spread if direction>0 else 0)
            stop=(min(now.low,side*level)-.25*atr if direction>0 else
                  max(now.high,side*level)+.25*atr+now.spread)
            risk=direction*(entry-stop)
            result['study']=dict(kind=kind,side=direction,atr=atr,entry=entry,stop=stop,
                                 momentum=direction*momentum/atr,
                                 slope=slope/atr,span=j-i,
                                 touches=sum(abs(edge[k]-line(k))<=tolerance
                                             for k in pivots if k>=i))
            if period==60 and direction*momentum<=0:
                result['status']=kind+' held back by M5 direction.'
            elif risk<=0 or now.spread>.1*risk:
                result['status']=kind+' held back by spread.'
            else:
                result.update(kind=kind,direction=direction,entry=entry,stop=stop,
                              target=entry+direction*1.5*risk,status=kind+(' confirmed on M1 and M5.' if period==60 else f' on {frame}.'))
                if period!=60:
                    result['bias']=direction
        candidates.append(result)
    if len({r['direction'] for r in candidates if 'direction' in r})>1:
        return dict(status='Conflicting trendlines. Waiting.')
    return max(candidates,key=lambda r:('direction' in r,r['pivot']),
               default=dict(status='Waiting for two confirmed swing points.'))


def replay(bars):
    """Next-open fills, ask on buys, conservative stop-first exits. No overlapping trades."""
    results=[]
    k=WINDOW-1
    while k+HOLD<len(bars):
        signal=inspect_line(bars[k-WINDOW+1:k+1])
        k+=1
        if 'direction' not in signal:
            continue
        future=bars[k:k+HOLD]
        if any(b.time!=bars[k-1].time+60*n or not isfinite(b.spread) or b.spread<0
               for n,b in enumerate(future,1)):
            continue
        d=signal['direction']
        entry=future[0].open+(future[0].spread if d>0 else 0)
        stop,target=signal['stop'],signal['target']
        risk=d*(entry-stop)
        if risk<=0 or d*(target-entry)<=0 or future[0].spread>.1*risk:
            continue
        for n,b in enumerate(future,1):
            cost=b.spread if d<0 else 0
            worst=(b.low if d>0 else b.high)+cost
            best=(b.high if d>0 else b.low)+cost
            if d*(worst-stop)<=0:
                price=stop+d*min(0,d*(b.open+cost-stop))
                break
            if d*(best-target)>=0:
                price=target
                break
            price=b.close+cost
        results.append((signal['kind'],d*(price-entry)/risk))
        k+=n-1
    values=[v for _,v in results]
    return dict(count=len(values),wins=sum(v>0 for v in values),net_r=round(sum(values),2),
                by_setup={kind:dict(count=len(group),net_r=round(sum(group),2))
                          for kind in sorted(set(t for t,_ in results))
                          for group in [[v for t,v in results if t==kind]]})


def snapshot(bars):
    bars=bars[-400:]
    report=inspect_line(bars)
    report.update(as_of=bars[-1].time+60,history=len(bars),stats=replay(bars))
    from trend_channels import dual
    report['channel']=dual(bars,60)
    if 'start' in report or 'edges' in report['channel']:
        report['candles']=[[b.open,b.high,b.low,b.close] for b in bars[-WINDOW:]]
    return report


