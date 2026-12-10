"""Cost-aware entry research only. Matched, nonoverlapping opportunity cohorts."""
from collections import Counter, defaultdict
from statistics import median
from movement_research import stats
from math import sqrt

WAIT=4
HOLD=24
WINDOW=WAIT+1+HOLD
POLICIES=("baseline","cost cap 0.20R","cost cap 0.35R",
          "cost + risk width","cost + price room","pullback reclaim","range retest")
MIN_TRAIN=40
MIN_VALID=20

def features(bars,i,plan,fee_bps):
    b=bars[i]
    side=plan["direction"]
    risk=side*(b.close-plan["stop"])
    if risk<=0 or plan["atr"]<=0:
        return None
    # Historical extremes are only a proxy for available room, not order-book liquidity.
    history=bars[max(0,i-79):i+1]
    extreme=max(x.high for x in history) if side>0 else min(x.low for x in history)
    room=max(0.,side*(extreme-b.close))/risk
    return dict(cost_r=(b.spread+b.close*fee_bps/10000)/risk+.02,
                risk_atr=risk/plan["atr"],room_r=room,
                session=("00-08 UTC","08-16 UTC","16-24 UTC")[((b.time+900)//3600%24)//8],
                spread_bps=b.spread/b.close*10000)

def simulate(bars,i,plan,policy,fee_bps,f):
    """All delayed entry decisions use a completed candle, never its earlier open."""
    side=plan["direction"]
    stop=plan["stop"]
    anchor=bars[i].close
    atr=plan["atr"]
    decision=i
    cap=.20 if policy=="cost cap 0.20R" else .35
    if policy!="baseline" and f["cost_r"]>cap:
        return None,"decision cost"
    if policy=="cost + risk width" and f["risk_atr"]<1.25:
        return None,"risk width"
    if policy=="cost + price room" and f["room_r"]<2.:
        return None,"price room"
    if policy in ("pullback reclaim","range retest"):
        # Retest only an observed range boundary, not an invented level.
        level=plan.get("boundary",plan.get("retest",{}).get("level"))
        if policy=="range retest" and level is None:
            return None,"no range boundary"
        for j in range(i+1,i+WAIT+1):
            b=bars[j]
            if side*((b.low if side>0 else b.high)-stop)<=0:
                return None,"stop invalidated before entry"
            extreme=b.low if side>0 else b.high
            if policy=="pullback reclaim":
                touched=side*(extreme-anchor)<=-.25*atr
                reclaimed=side*(b.close-anchor)>=0.
            else:
                touched=side*(extreme-level)<=.15*atr
                reclaimed=side*(b.close-level)>=.15*atr
            if touched and reclaimed and side*(b.close-b.open)>0:
                decision=j
                break
        else:
            return None,"no confirmed return"
    first=bars[decision+1]
    entry=first.open+(first.spread if side>0 else 0.)
    zone=plan["zone"] if decision==i else [bars[decision].close-.15*atr,bars[decision].close+.15*atr]
    risk=side*(entry-stop)
    if risk<=0 or not zone[0]<=entry<=zone[1]:
        return None,"outside entry zone"
    estimated=(first.spread+entry*fee_bps/10000)/risk+.02
    if policy!="baseline" and estimated>cap:
        return None,"fill cost"
    target=entry+side*2*risk
    cost=.02+fee_bps/10000*entry/risk
    for j in range(decision+1,decision+HOLD+1):
        b=bars[j]
        offset=b.spread if side<0 else 0.
        opened=b.open+offset
        adverse=(b.low if side>0 else b.high)+offset
        favorable=(b.high if side>0 else b.low)+offset
        if side*(opened-stop)<=0:
            exit=opened
        elif side*(adverse-stop)<=0:
            exit=stop
        elif side*(favorable-target)>=0:
            exit=target
        elif j==decision+HOLD:
            exit=b.close+offset
        else:
            continue
        return dict(net_r=side*(exit-entry)/risk-cost,cost_r=estimated,
                    delay_minutes=(decision-i)*15),None
    raise AssertionError("unresolved complete window")

def evaluate(bars,candidates,start,fee_bps=0.):
    """Select one policy using training and validation only; freeze for holdout.
    All variants share scheduled opportunity windows; no-fill is zero per opportunity.
    Exclude incomplete data windows from every policy, report the exclusions.
    """
    validation=int(start*.8)
    cohorts={p:[[],[],[]] for p in POLICIES}
    rejects={p:Counter() for p in POLICIES}
    counts=Counter()
    groups=defaultdict(list)
    fees=[]
    spreads=[]
    busy=-1
    for i in sorted(candidates):
        if i<=busy:
            continue
        busy=i+WINDOW
        phase=0 if i<validation else 1 if i<start else 2
        if (phase==0 and busy>=validation) or (phase==1 and busy>=start):
            counts["boundary embargo"]+=1
            continue
        window=bars[i:i+WINDOW+1]
        if len(window)!=WINDOW+1 or any(b.time-a.time!=900 for a,b in zip(window,window[1:])):
            counts["incomplete windows"]+=1
            continue
        name,plan,*_=candidates[i][0]
        f=features(bars,i,plan,fee_bps)
        if f is None:
            counts["invalid plan"]+=1
            continue
        counts[("train","validation","holdout")[phase]]+=1
        for p in POLICIES:
            result,reason=simulate(bars,i,plan,p,fee_bps,f)
            cohorts[p][phase].append(result["net_r"] if result else None)
            if phase==2:
                if reason:
                    rejects[p][reason]+=1
                if p=="baseline":
                    spreads.append(f["spread_bps"])
                    if result:
                        fees.append(result["cost_r"])
                        groups[(name,plan["direction"],f["session"])].append(result["net_r"])
    def summary(rows):
        filled=[x for x in rows if x is not None]
        out=stats(filled)
        out.update(opportunities=len(rows),fill_rate=len(filled)/len(rows) if rows else None,
                   mean_per_opportunity=sum(filled)/len(rows) if rows else None)
        return out
    results={p:dict(zip(("train","validation","holdout"),map(summary,rows))) for p,rows in cohorts.items()}
    ranked=[]
    diagnostics={}
    for p in POLICIES:
        train=results[p]["train"]
        valid=results[p]["validation"]
        rows=[v or 0. for v in cohorts[p][0]]
        n=len(rows)
        lower=None
        if n>1:
            mean=sum(rows)/n
            var=sum((v-mean)**2 for v in rows)/(n-1)
            lower=mean-2.58*sqrt(max(.01,var)/n)
        reasons=[]
        if train["trades"]<MIN_TRAIN:reasons.append("fewer than 40 training fills")
        if valid["trades"]<MIN_VALID:reasons.append("fewer than 20 validation fills")
        if valid["mean_per_opportunity"] is None or valid["mean_per_opportunity"]<=0:
            reasons.append("nonpositive validation expectancy")
        if lower is None or lower<=0:reasons.append("nonpositive training lower bound")
        diagnostics[p]=dict(training_lower_r=lower,reasons=reasons)
        if not reasons:ranked.append((lower,p))
    selected=max(ranked)[1] if ranked else None
    matched=[] if selected is None else [b for a,b in zip(cohorts[selected][2],cohorts["baseline"][2]) if a is not None]
    return dict(version="cost-aware-v1",fee_bps=fee_bps,counts=dict(counts),
                selected_policy=selected,selection_rule="training positive heuristic bound and validation positive; frozen holdout",
                qualification=diagnostics,policies=results,matched_baseline=summary(matched),rejections={p:dict(r) for p,r in rejects.items()},
                median_decision_spread_bps=median(spreads) if spreads else None,
                median_baseline_estimated_cost_r=median(fees) if fees else None,
                contexts=[dict(setup=k[0],side=k[1],session=k[2],**stats(v)) for k,v in sorted(groups.items())])
