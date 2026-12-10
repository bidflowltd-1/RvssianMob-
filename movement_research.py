"""Research-only excursion and exit comparison. Never sends orders."""
from collections import defaultdict
from math import sqrt
from statistics import median

TARGETS=(.5,1.,1.5,2.,3.,4.,5.)
HORIZONS=(8,16,24,48)
POLICIES=tuple((t,h,"fixed") for h in HORIZONS for t in TARGETS)+((2.,48,"trail"),(2.,48,"partial"))
WINDOW=48

def stats(values):
    n=len(values)
    equity=peak=dd=0.
    for v in values:
        equity+=v
        peak=max(peak,equity)
        dd=max(dd,peak-equity)
    return dict(trades=n,net_r=equity,mean_r=equity/n if n else None,
                win_rate=sum(v>0 for v in values)/n if n else None,max_drawdown_r=dd)

def path(candles,i,setup):
    """Require a complete contiguous forward window and valid next-open fill."""
    bars=candles[i+1:i+1+WINDOW]
    if len(bars)!=WINDOW or any(b.time-a.time!=900 for a,b in zip(candles[i:i+WINDOW],bars)):
        return None
    side=setup["direction"]
    entry=bars[0].open+(bars[0].spread if side>0 else 0.)
    risk=side*(entry-setup["stop"])
    if risk<=0 or not setup["zone"][0]<=entry<=setup["zone"][1]:
        return None
    rows=[]
    for b in bars:
        offset=b.spread if side<0 else 0.
        vals=[side*(p+offset-entry)/risk for p in (b.open,b.high,b.low,b.close)]
        rows.append((vals[0],max(vals[1:3]),min(vals[1:3]),vals[3]))
    return rows,entry/risk

def exit_result(rows,policy,cost):
    target,horizon,mode=policy
    stop=-1.
    remaining=1.
    booked=0.
    for j,(opened,high,low,closed) in enumerate(rows[:horizon],1):
        # Stop first on an ambiguous OHLC candle; stop gaps fill at open.
        if opened<=stop or low<=stop:
            return booked+remaining*min(opened,stop)-cost,j,False
        if high>=target:
            return booked+remaining*target-cost,j,True
        if mode=="partial" and remaining==1. and high>=1.:
            booked=.5
            remaining=.5
            stop=0. # Effective only on the next candle.
        if mode=="trail" and high>=1.:
            stop=max(stop,closed-1.)
        if j==horizon:
            return booked+remaining*closed-cost,j,False
    raise ValueError("incomplete exit window")

def evaluate(candles,candidates,start,*,fee_bps=0.,extra_r=.02):
    """Past-only policy choice on nonoverlapping 12h windows.
    Independent samples are approximated by a single global decision window.
    The policy search is exploratory; no automatic promotion.
    """
    history=defaultdict(lambda:defaultdict(list))
    fixed=defaultdict(list)
    chosen=[]
    baseline=[]
    matched=[]
    periods=[[] for _ in range(4)]
    excursion=[]
    times=defaultdict(list)
    counts=defaultdict(int)
    selected_policies=defaultdict(int)
    pending=None
    busy=-1
    for i in sorted(candidates):
        if pending is not None and i>busy:
            key,results=pending
            for p,result in results.items():
                history[key][p].append(result[0])
            pending=None
        if i<=busy:
            continue
        # Pick setup by fixed priority before observing the next open.
        name,setup,*_=candidates[i][0]
        outcome=path(candles,i,setup)
        if outcome is None:
            counts["no valid fill or contiguous 48-bar window"]+=1
            continue
        rows,notional_r=outcome
        cost=extra_r+fee_bps/10000*notional_r
        key=(name,setup["direction"])
        scores=[]
        for p,values in history[key].items():
            n=len(values)
            if n>=60:
                mean=sum(values)/n
                var=sum((x-mean)**2 for x in values)/(n-1)
                lower=mean-2.58*sqrt(max(.25,var)/n)
                if lower>0:
                    scores.append((lower,p))
        selected=max(scores)[1] if scores else None
        results={p:exit_result(rows,p,cost) for p in POLICIES}
        pending=key,results
        busy=i+WINDOW
        if i<start:
            continue
        counts["nonoverlapping holdout opportunities"]+=1
        excursion.append((max(0.,max(r[1] for r in rows)),max(0.,-min(r[2] for r in rows))))
        for p,(r,d,hit) in results.items():
            fixed[p].append(r)
            if hit:times[p].append(d*15)
        base=results[(2.,24,"fixed")][0]
        baseline.append(base)
        if selected is not None:
            value=results[selected][0]
            chosen.append(value)
            selected_policies[str(selected)]+=1
            matched.append(base)
            periods[min(3,4*(i-start)//max(1,len(candles)-start))].append(value)
    return dict(method="next open; stop first; complete 48-bar windows; exploratory past-only selection",
                fee_bps=fee_bps,extra_r=extra_r,counts=dict(counts),
                excursion=dict(samples=len(excursion),median_mfe_r=median(x[0] for x in excursion) if excursion else None,
                               median_mae_r=median(x[1] for x in excursion) if excursion else None),
                baseline=stats(baseline),adaptive=stats(chosen),matched_baseline=stats(matched),
                selected_policies=dict(selected_policies),segments=[stats(v) for v in periods],
                policies=[dict(target_r=p[0],minutes=p[1]*15,mode=p[2],
                               median_target_minutes=median(times[p]) if times[p] else None,**stats(fixed[p])) for p in POLICIES])
