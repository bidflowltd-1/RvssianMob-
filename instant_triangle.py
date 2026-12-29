"""Optional demo fallback. Geometry runs once per closed M2 bar in the analysis worker."""
from math import isfinite
from statistics import median
from scalp import aggregate
from instant_scalp import vector,predict,continuation_vector,RUNNER_THRESHOLD,HORIZON

WINDOW=180  # up to six hours, in 2-minute bars


def _boundary(series,sign,tolerance):
    # Fit a line to two separated, confirmed local extremes. Both are known
    # before the rejection candle. Include the other highs/lows in the breach test.
    peaks=[i for i in range(2,len(series)-2)
           if all(sign*(series[i]-series[j])>0 for j in (i-2,i-1,i+1,i+2))]
    best=None
    for j in reversed(peaks[-12:]):
        for i in peaks:
            if i>j-10:break
            slope=(series[j]-series[i])/(j-i)
            if -sign*slope*(j-i)<tolerance:continue
            at=series[j]+slope*(len(series)-j)
            if any(sign*(v-(series[i]+slope*(k-i)))>tolerance
                   for k,v in enumerate(series[i:],i)):continue
            score=(j-i,j)
            if best is None or score>best[0]:best=(score,i,at,slope)
    return best


def detect(minutes,closed,*,levels=None):
    """Return a completed upper rejection or lower bounce, never an extrapolated touch."""
    bars=aggregate([b for b in minutes[-400:] if b.time+60<=closed],2)[-WINDOW:]
    if len(bars)<40 or bars[-1].time+120!=closed:return None
    if any(b.time!=closed-120*(len(bars)-i) or
           not all(isfinite(x) and x>0 for x in (b.open,b.high,b.low,b.close)) or
           not b.low<=min(b.open,b.close)<=max(b.open,b.close)<=b.high
           for i,b in enumerate(bars)):return None
    typical=median(b.high-b.low for b in bars[-31:-1])
    if typical<=0:return None
    tol=.25*typical
    top=_boundary([b.high for b in bars[:-1]],1,tol)
    bottom=_boundary([b.low for b in bars[:-1]],-1,tol)
    if not top or not bottom:return None
    upper,lower=top[2],bottom[2]
    span=len(bars)-1-max(top[1],bottom[1])
    width=upper-lower
    if width<2*typical or span<10 or (bottom[3]-top[3])*span<.15*width:return None
    b=bars[-1]
    if not lower<b.close<upper or b.high>upper+tol or b.low<lower-tol:return None
    # Display boundaries of an intact formation even without an entry.
    if levels is not None:levels.update(lower=lower,upper=upper,closed=closed)
    if b.high>=upper-tol and b.low<=lower+tol:return None
    if b.high>=upper-tol and b.close<b.open and b.high-b.close>=.5*typical:
        side=-1
    elif b.low<=lower+tol and b.close>b.open and b.close-b.low>=.5*typical:
        side=1
    else:return None
    return dict(closed=closed,side=side,price=b.close,upper=upper,lower=lower,typical=typical)


def choose(research,analysis,key,profile,armed_at,now,groups):
    """Only called after both ordinary candidates have been checked. No I/O."""
    if not analysis or analysis.get('error') or analysis.get('stale') or not -1<=now-analysis.get('sampled_at',0)<=3:
        return None,'Waiting for fresh M2 analysis.'
    if f"{analysis.get('server')}:{analysis.get('account')}"!=key:
        return None,'Waiting for matching M2 analysis.'
    setups=(analysis.get('scalp') or {}).get('markets',{})
    reason='Waiting for a confirmed M2 triangle rejection.'
    for symbol,market in research.get('markets',{}).items():
        plan=(setups.get(symbol) or {}).get('triangle')
        if not plan:continue
        close=plan['closed']
        if not (armed_at<close<=now<close+120):continue
        if any(g.get('triangle_close')==close and g.get('symbol')==symbol for g in groups):continue
        q=market.get('triangle_quote')
        reason=f'{symbol} · waiting for aligned live momentum and spread.'
        if not q or q['account']!=key or not close<=q['stamp']<=now+1 or now-q['stamp']>3:continue
        if market.get('candidate') or market.get('readiness',{}).get('passed')==6:continue
        side=plan['side']
        f=q['features']
        short,_,_,pressure,location,spread=f['vector']
        if (side not in (-1,1) or side*short<.20 or side*pressure<.15 or f['changes']<8
                or side*f['efficiency']<.25 or side*location<0 or spread>.20 or f['spread_shock']>2):continue
        price=q['ask'] if side==1 else q['bid']
        d=f['distance']
        if not (plan['lower']<price<plan['upper'] and 0<=side*(price-plan['price'])<=.5*plan['typical']
                and (plan['upper']-price if side==1 else price-plan['lower'])>d):
            reason=f'{symbol} · outside the rejection zone or insufficient room.'
            continue
        if q['model'] and predict(q['model'],vector(f,side))<RUNNER_THRESHOLD:
            reason=f'{symbol} · Standard model veto.'
            continue
        c=dict(symbol=symbol,account=key,stamp=q['stamp'],direction=side,price=price,distance=d,
               profile=profile,hold_seconds=HORIZON,runner=False,triangle_close=close,
               triangle_levels=dict(lower=plan['lower'],upper=plan['upper'],closed=close))
        if profile=='superficial':
            trends=q.get('trends')
            if not trends or not all(side*v>=.15 for v in trends):
                reason=f'{symbol} · waiting for Superficial 2m and 3m confirmation.'
                continue
            x=continuation_vector(f,side)+[side*v for v in trends]
            if q['entry'] and predict(q['entry'],x)<RUNNER_THRESHOLD:
                reason=f'{symbol} · Superficial model veto.'
                continue
            c.update(trend_120=trends[0],trend_180=trends[1])
        return c,f'{symbol} · M2 triangle rejection confirmed.'
    return None,reason


def performance(groups,closed):
    """Compare only verified Instant positions within the existing MT5 review window."""
    by_position={}
    for g in groups:
        for receipt in g.get('receipts',()):
            if not receipt.get('confirmed') or not receipt.get('position_id'):continue
            k=(g.get('symbol'),str(receipt['position_id']))
            setup=('studio' if g.get('studio_reason') else 'triangle' if g.get('triangle_close')
                   else 'zone' if g.get('zone_entry') else 'normal')
            by_position[k]=setup if k not in by_position else None
    result={}
    for trade in closed:
        symbol=trade.get('symbol')
        source=by_position.get((symbol,str(trade.get('position'))))
        if not source or trade.get('source')!='Aurum Instant Scalp':continue
        stats=result.setdefault(symbol,{}).setdefault(source,dict(count=0,net=0.))
        stats['count']+=1
        stats['net']+=trade['net']
    return result
