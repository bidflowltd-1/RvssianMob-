"""Market-specific joint stop/target research; never submits orders.

Fixed initial price risk is 1R per fill (not constant lots); costs and stop gaps
can exceed 1R. OHLC candle spreads are proxies, not executable quotes.
"""
from collections import Counter, defaultdict
from math import sqrt
from datetime import datetime, timezone
from movement_research import stats

WINDOW=48
FORWARD_FROM=int(datetime(2026,12,11,tzinfo=timezone.utc).timestamp())
# Predeclared from prior exploratory findings, NOT validated live policies.
PROFILES={
    "gold":dict(cap=.35,min_atr=1.25,forward=("filter",2.,24),primary_fee=5.),
    "btc":dict(cap=.20,min_atr=1.,forward=("filter",2.,24),primary_fee=10.),
}
BASE=("original",2.,24)
POLICIES=(BASE,)+tuple((stop,target,hold) for stop in
    ("filter","atr 1.5","atr 2.0","structure buffered")
    for target in (1.,2.,3.) for hold in (16,24,48))
MIN_TRAIN=40
MIN_VALID=20

def label(p):
    return f"{p[0]} | {p[1]:g}R | {p[2]*15} min"

def session(bar):
    # Explicit UTC buckets, not DST-adjusted exchange sessions.
    return ("00-08 UTC","08-16 UTC","16-24 UTC")[((bar.time+900)//3600%24)//8]

def planned_stop(bars,i,plan,style):
    b=bars[i]
    side=plan["direction"]
    atr=plan["atr"]
    if style in ("original","filter"):
        return plan["stop"]
    if style.startswith("atr "):
        # Never move the existing structural stop closer to the entry.
        width=max(side*(b.close-plan["stop"]),float(style.split()[1])*atr)
        return b.close-side*width
    history=bars[i-7:i+1]
    if len(history)!=8 or any(y.time-x.time!=900 for x,y in zip(history,history[1:])):
        return None
    structural=min(x.low for x in history)-.15*atr if side>0 else max(x.high for x in history)+.15*atr
    return min(plan["stop"],structural) if side>0 else max(plan["stop"],structural)

def run_policy(bars,i,plan,p,profile,fee):
    style,target,hold=p
    b=bars[i]
    side=plan["direction"]
    atr=plan["atr"]
    stop=planned_stop(bars,i,plan,style)
    if stop is None or atr<=0:
        return None,"invalid structure"
    risk=side*(b.close-stop)
    if risk<=0:
        return None,"invalid risk"
    if style!="original":
        if risk/atr<profile["min_atr"] or risk/atr>4.:
            return None,"risk width"
        if (b.spread+b.close*fee/10000)/risk+.02>profile["cap"]:
            return None,"decision cost"
    first=bars[i+1]
    entry=first.open+(first.spread if side>0 else 0.)
    risk=side*(entry-stop)
    if risk<=0 or not plan["zone"][0]<=entry<=plan["zone"][1]:
        return None,"outside entry zone"
    if style!="original" and (first.spread+entry*fee/10000)/risk+.02>profile["cap"]:
        return None,"fill cost"
    tp=entry+side*target*risk
    # Quantity for one unit of initial price-risk budget = 1/risk.
    # No leverage, lot-size or margin assumptions; not executable sizing.
    cost=.02+fee/10000*entry/risk
    for j in range(i+1,i+hold+1):
        bar=bars[j]
        offset=bar.spread if side<0 else 0.
        opened=bar.open+offset
        adverse=(bar.low if side>0 else bar.high)+offset
        favorable=(bar.high if side>0 else bar.low)+offset
        if side*(opened-stop)<=0:
            exit_price=opened
        elif side*(adverse-stop)<=0:
            exit_price=stop
        elif side*(favorable-tp)>=0:
            exit_price=tp
        elif j==i+hold:
            exit_price=bar.close+offset
        else:
            continue
        return side*(exit_price-entry)/risk-cost,None
    raise AssertionError("complete window required")

def summarize(rows):
    fills=[v for v in rows if v is not None]
    return dict(**stats(fills),opportunities=len(rows),
                mean_per_opportunity=sum(fills)/len(rows) if rows else None)

def qualification(train,valid):
    a,b=summarize(train),summarize(valid)
    values=[v if v is not None else 0. for v in train]
    n=len(values)
    lower=None
    if n>1:
        mean=sum(values)/n
        variance=sum((x-mean)**2 for x in values)/(n-1)
        # Heuristic conservative bound; not a calibrated multiple-testing CI.
        lower=mean-3.3*sqrt(max(.01,variance)/n)
    reasons=[]
    if a["trades"]<MIN_TRAIN:reasons.append("fewer than 40 training fills")
    if b["trades"]<MIN_VALID:reasons.append("fewer than 20 validation fills")
    if lower is None or lower<=0:reasons.append("nonpositive training lower bound")
    if b["mean_per_opportunity"] is None or b["mean_per_opportunity"]<=0:
        reasons.append("nonpositive validation expectancy")
    return dict(train=a,validation=b,training_lower_r=lower,reasons=reasons)

def evaluate(bars,candidates,start,market,fee):
    profile=PROFILES[market]
    # The exploratory historical split excludes future replay candles.
    historical_end=next((i for i,b in enumerate(bars) if b.time>=FORWARD_FROM),len(bars))
    start=min(start,historical_end*3//4)
    boundary=int(start*.8)
    rows={p:[[],[],[]] for p in POLICIES}
    reject=defaultdict(Counter)
    counts=Counter()
    sessions=defaultdict(list)
    forward={p:[] for p in (BASE,profile["forward"])}
    forward_reject=Counter()
    busy=-1
    forward_busy=-1
    for i in sorted(candidates):
        if bars[i].time>=FORWARD_FROM:
            if i<=forward_busy:continue
            forward_busy=i+WINDOW
            window=bars[i:i+WINDOW+1]
            if len(window)!=WINDOW+1 or any(b.time-a.time!=900 for a,b in zip(window,window[1:])):
                forward_reject["incomplete or gapped window"]+=1
                continue
            _,plan,*_=candidates[i][0]
            for p in forward:
                value,reason=run_policy(bars,i,plan,p,profile,fee)
                forward[p].append(value)
                if reason:forward_reject[label(p)+": "+reason]+=1
            continue
        if i<=busy:continue
        busy=i+WINDOW
        phase=0 if i<boundary else 1 if i<start else 2
        if (phase==0 and busy>=boundary) or (phase==1 and busy>=start):
            counts["boundary embargo"]+=1
            continue
        window=bars[i:i+WINDOW+1]
        if len(window)!=WINDOW+1 or any(b.time-a.time!=900 for a,b in zip(window,window[1:])):
            counts["incomplete or gapped window"]+=1
            continue
        if window[-1].time>=FORWARD_FROM:
            counts["forward boundary embargo"]+=1
            continue
        name,plan,*_=candidates[i][0]
        counts[("train","validation","holdout")[phase]]+=1
        for p in POLICIES:
            value,reason=run_policy(bars,i,plan,p,profile,fee)
            rows[p][phase].append(value)
            if phase==2:
                if reason:reject[label(p)][reason]+=1
                if p in (BASE,profile["forward"]):
                    sessions[(label(p),name,plan["direction"],session(bars[i]))].append(value)
    results={}
    eligible=[]
    for p,(train,valid,test) in rows.items():
        q=qualification(train,valid)
        results[label(p)]=dict(**q,holdout=summarize(test))
        if not q["reasons"]:eligible.append((q["training_lower_r"],p))
    selected=max(eligible)[1] if eligible else None
    return dict(version="market-risk-v1",market=market,fee_bps=fee,profile=profile,
                selected_policy=label(selected) if selected else None,
                counts=dict(counts),policies=results,
                rejections={p:dict(v) for p,v in reject.items()},
                sessions=[dict(policy=k[0],setup=k[1],direction=k[2],session=k[3],**summarize(v))
                          for k,v in sorted(sessions.items())],
                forward=dict(from_utc=FORWARD_FROM,specification="market-risk-v1 fixed candidate, historical replay of subsequently closed bars, not a live ledger or qualified policy",
                             candidate=label(profile["forward"]),baseline=label(BASE),
                             results={label(p):summarize(v) for p,v in forward.items()},
                             exclusions=dict(forward_reject),
                             coverage_first=bars[0].time,coverage_last=bars[-1].time))
