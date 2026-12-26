"""Closed-candle geometry. Diagnostic only, with no dependency on a terminal."""
from math import isfinite

SIZE=80


def classify(upper,lower,atr):
    # Use displacement per bar in ATR units, independent of chart zoom.
    u,l=upper['slope']/atr,lower['slope']/atr
    if max(abs(u),abs(l))<=.025:
        return 'Horizontal channel',0
    if abs(u-l)<=.025:
        return ('Ascending channel',1) if u+l>0 else ('Descending channel',-1)
    if u>l:
        return 'Expanding range',0
    if abs(u)<=.025:
        return 'Ascending triangle',0
    if abs(l)<=.025:
        return 'Descending triangle',0
    if u<0<l:
        return 'Symmetrical triangle',0
    return ('Rising wedge',0) if l>0 else ('Falling wedge',0)


def candidates(bars,side,tol):
    # Reflect the upper edge to apply identical pivot and penetration rules.
    edge=[b.low if side==1 else -b.high for b in bars]
    close=[b.close*side for b in bars]
    pivots=[i for i in range(2,SIZE-3) if edge[i]<min(edge[i-2],edge[i-1],edge[i+1],edge[i+2])]
    options=[]
    for j in pivots[-3:]:
        for i in pivots[-9:]:
            if j-i<5:
                continue
            slope=(edge[j]-edge[i])/(j-i)
            intercept=edge[i]-slope*i
            # Reject internal lines. No breakout can predate pivot confirmation.
            if any(edge[k]<intercept+slope*k-tol for k in range(i+1,j+3)):
                continue
            broken=next((k for k in range(j+3,SIZE-1)
                         if close[k]<intercept+slope*k-tol),None)
            if broken is not None and SIZE-1-broken>8:
                continue
            touches=[k for k in pivots if i<=k<(broken or SIZE) and
                     abs(edge[k]-intercept-slope*k)<=tol]
            score=(min(len(touches),5),touches[-1],j-i,j)
            line=dict(start=i,pivot=j,first=side*edge[i],last=side*(intercept+slope*(SIZE-1)),
                      slope=side*slope,touches=touches,broken=broken)
            options.append((score,line))
    return sorted(options,key=lambda pair:pair[0],reverse=True)


def at(line,index):
    return line['first']+(index-line['start'])*line['slope']


def pair(upper,lower,tol):
    # A linear width positive at both endpoints stays positive throughout.
    best=None
    for a,u in upper:
        for b,l in lower:
            start=max(u['start'],l['start'])
            if min(at(u,start)-at(l,start),u['last']-l['last'])<=2*tol:
                continue
            score=(min(a[0],b[0]),a[0]+b[0],min(a[1],b[1]),a[1]+b[1],-start)
            if best is None or score>best[0]:
                best=(score,u,l)
    return best[1:] if best else (None,None)


def event(bars,line,side,tol):
    b=bars[-1]
    level=line['last']
    dist=side*(b.close-level)
    near=(b.low-level) if side==1 else (level-b.high)
    far=(b.high-level) if side==1 else (level-b.low)
    body=side*(b.close-b.open)
    broken=line['broken']
    if broken is not None:
        if any(side*(bars[k].close-at(line,k))>tol for k in range(broken+1,SIZE-1)):
            return 'Invalidated break',0
        if dist>tol:
            return 'Failed break',side if body>0 else 0
        if far>=-tol and dist<-tol and body<0:
            return 'Break and retest',-side
        return 'Awaiting retest',0
    if dist<-tol:
        return 'Break close',0
    if near<=tol and dist>tol and body>0:
        return ('Sweep reclaim' if near<-tol else 'Bounce'),side
    if near<-tol and dist>=0:
        return 'Wick through',0
    return ('Testing' if near<=tol else 'Holding'),0


def dual(bars,period):
    bars=bars[-SIZE:]
    if len(bars)!=SIZE:
        return dict(status='Collecting 80 closed candles.')
    if (any(b.time%period or not all(map(isfinite,(b.open,b.high,b.low,b.close,b.spread))) or
            b.spread<0 or not 0<b.low<=min(b.open,b.close)<=max(b.open,b.close)<=b.high for b in bars)
            or any(not 0<b.time-a.time<=(60 if period==60 else 4*86400) for a,b in zip(bars,bars[1:]))
            or bars[-1].time-bars[-4].time!=3*period):
        return dict(status='Waiting for consistent closed candles.')
    atr=sum(max(b.high,a.close)-min(b.low,a.close) for a,b in zip(bars[-16:-2],bars[-15:-1]))/14
    if atr<=0:
        return dict(status='Waiting for price movement.')
    tol=.18*atr
    upper,lower=candidates(bars,-1,tol),candidates(bars,1,tol)
    result=dict(bias=0,edges={},line='Unconfirmed range')
    u,l=pair(upper,lower,tol)
    if not u:
        if not upper or not lower:
            if upper:result['edges']['upper']=upper[0][1]
            if lower:result['edges']['lower']=lower[0][1]
        result['status']='Waiting for two non-crossing boundaries with confirmed swings.'
        return result
    result['line'],result['bias']=classify(u,l,atr)
    result['edges']=dict(upper=u,lower=l)
    b=bars[-1]
    result['location']=round(100*(b.close-l['last'])/(u['last']-l['last']))
    signals=[]
    for side,edge in ((1,l),(-1,u)):
        label,d=event(bars,edge,side,tol)
        edge['event']=label
        if edge['broken'] is not None or label=='Break close':
            result['bias']=0
        if d:
            signals.append((label,d,edge))
    if len(signals)!=1 or (b.high>=u['last']-tol and b.low<=l['last']+tol):
        result['status']=('Both edges tested. Direction unclear.' if signals else
                          'Waiting for rejection or retest.')
        return result
    kind,d,edge=signals[0]
    if any(e is not edge and (e['broken'] is not None or e['event']=='Break close') for e in (u,l)):
        result['status']='Opposite boundary broken. Waiting for new structure.'
        return result
    entry=b.close+(b.spread if d>0 else 0)
    stop=(min(b.low,edge['last'])-.25*atr if d>0 else max(b.high,edge['last'])+.25*atr+b.spread)
    risk=d*(entry-stop)
    target=entry+d*1.5*risk
    if risk<=0 or b.spread>.1*risk:
        result['status']=kind+' blocked by spread or stop distance.'
    elif kind!='Break and retest' and (target>u['last']-tol if d>0 else target<l['last']+tol+b.spread):
        result['status']=kind+' blocked. Insufficient room to the opposite boundary.'
    else:
        result.update(kind=kind,direction=d,bias=d,entry=entry,stop=stop,target=target,
                      status=kind+' at '+('support' if edge is l else 'resistance')+'.')
    return result

