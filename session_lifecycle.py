"""Shadow-only session-aware lifecycle study. No live orders or frozen-rule changes."""
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from market_risk import PROFILES, FORWARD_FROM, qualification, summarize
from regime_quality import classify

PERIOD=900
HORIZON=24
LOOKBACK_DAYS=45
POLICIES={
    "baseline 2R 6h":(False,2.,24,"fixed"),
    "filtered 2R 6h":(True,2.,24,"fixed"),
    "filtered 3R 4h":(True,3.,16,"fixed"),
    "filtered 3R 4h invalidation":(True,3.,16,"invalidate"),
    "filtered 3R 4h stall":(True,3.,16,"stall"),
    "filtered 3R 4h combined":(True,3.,16,"both"),
}

class SessionHistory:
    """Infer repeated closure starts from earlier observed gaps only.
    This is not an official broker calendar. Unknown gaps are never bridged.
    """
    def __init__(self,bars):
        self.bars=bars
        self.cursor=1
        self.events=defaultdict(deque)

    @staticmethod
    def keys(t):
        dt=datetime.fromtimestamp(t,timezone.utc)
        return (("short",t%86400),("long",dt.weekday(),t%86400))

    def advance(self,i):
        while self.cursor<=i:
            a,b=self.bars[self.cursor-1],self.bars[self.cursor]
            d=b.time-a.time
            if d>PERIOD and d%PERIOD==0:
                # Short daily interruptions or recurring same-weekday closures.
                if d<=9*PERIOD:
                    self.events[self.keys(a.time)[0]].append(a.time)
                elif d<=3*86400:
                    self.events[self.keys(a.time)[1]].append(a.time)
            self.cursor+=1

    def expected(self,t,asof):
        for key in self.keys(t):
            q=self.events[key]
            while q and q[0]<asof-LOOKBACK_DAYS*86400:
                q.popleft()
            if len({x//86400 for x in q if x<asof})>=2:
                return True
        return False

    def horizon(self,i):
        self.advance(i)
        t=self.bars[i].time
        for j in range(HORIZON+1):
            if self.expected(t+j*PERIOD,t):
                return j
        return HORIZON

def simulate(bars,i,plan,policy,profile,fee,horizon):
    filtered,target,hold,mode=policy
    side=plan["direction"]
    stop=plan["stop"]
    b=bars[i]
    risk=side*(b.close-stop)
    atr=plan["atr"]
    if atr<=0 or risk<=0:return None,"invalid risk"
    if filtered and not profile["min_atr"]<=risk/atr<=4.:
        return None,"risk width"
    if filtered and (b.spread+b.close*fee/10000)/risk+.02>profile["cap"]:
        return None,"decision cost"
    first=bars[i+1]
    entry=first.open+(first.spread if side>0 else 0.)
    risk=side*(entry-stop)
    if risk<=0 or not plan["zone"][0]<=entry<=plan["zone"][1]:
        return None,"outside entry zone"
    if filtered and (first.spread+entry*fee/10000)/risk+.02>profile["cap"]:
        return None,"fill cost"
    # Frozen entry-time structural reference. Midpoint is a fallback proxy.
    level=plan.get("boundary",plan.get("retest",{}).get("level",(b.high+b.low)/2))
    limit=min(hold,horizon)
    tp=entry+side*target*risk
    cost=.02+fee/10000*entry/risk
    peak=0.
    pending=None
    for j in range(i+1,i+limit+1):
        bar=bars[j]
        offset=bar.spread if side<0 else 0.
        opened=bar.open+offset
        low=(bar.low if side>0 else bar.high)+offset
        high=(bar.high if side>0 else bar.low)+offset
        closed=bar.close+offset
        if side*(opened-stop)<=0:
            price,reason=opened,"stop gap"
        elif side*(opened-tp)>=0:
            price,reason=tp,"target"
        elif pending:
            price,reason=opened,pending
        elif side*(low-stop)<=0:
            price,reason=stop,"stop"
        elif side*(high-tp)>=0:
            price,reason=tp,"target"
        elif j==i+limit:
            price,reason=closed,"scheduled closure" if horizon<hold else "timeout"
        else:
            peak=max(peak,side*(high-entry)/risk)
            if mode in ("invalidate","both") and side*(bar.close-level)<-.15*atr:
                pending="structure invalidation"
            elif mode in ("stall","both") and j-i>=8 and peak<.5 and side*(closed-entry)<=0:
                pending="momentum stall"
            continue
        return dict(net_r=side*(price-entry)/risk-cost,reason=reason,bars=j-i),None
    raise AssertionError("complete horizon required")

def choose(history):
    """Use earlier samples only, last fifth validation, conservative gates."""
    if len(history)<2:return None
    split=len(history)*4//5
    ranked=[]
    for p in POLICIES:
        train=[r[1][p] for r in history[:split]]
        valid=[r[1][p] for r in history[split:]]
        q=qualification(train,valid)
        if not q["reasons"]:ranked.append((q["training_lower_r"],p))
    return max(ranked)[1] if ranked else None

def evaluate(bars,candidates,market,fee):
    profile=PROFILES[market]
    end=next((i for i,b in enumerate(bars) if b.time>=FORWARD_FROM),len(bars))
    schedule=SessionHistory(bars)
    counts=Counter()
    records=[]
    exits=defaultdict(Counter)
    busy=-1
    for i in sorted(candidates):
        if i>=end:break
        if i<=busy:continue
        horizon=schedule.horizon(i) if market=="gold" else HORIZON
        # Occupancy uses a known horizon, even on a subsequently censored window.
        busy=i+max(1,horizon)
        if horizon<4:
            counts["predicted closure too close"]+=1
            continue
        if i+horizon>=end:
            counts["incomplete tail or cutoff"]+=1
            continue
        window=bars[i:i+horizon+1]
        if any(b.time-a.time!=PERIOD for a,b in zip(window,window[1:])):
            counts["unanticipated gap; censored matched cohort"]+=1
            continue
        counts["usable"]+=1
        if horizon<HORIZON:counts["session shortened"]+=1
        # Compare 48-bar completeness on these same usable decisions only.
        old=bars[i:i+49]
        if i+48<end and len(old)==49 and all(b.time-a.time==PERIOD for a,b in zip(old,old[1:])):
            counts["also complete 12h"]+=1
        else:counts["usable but not complete 12h"]+=1
        _,plan,*_=candidates[i][0]
        state,_=classify(bars,i)
        if state in ("bullish","bearish"):
            state="directional aligned" if (state=="bullish")==(plan["direction"]>0) else "directional opposed"
        results={}
        reasons={}
        for p,policy in POLICIES.items():
            result,reason=simulate(bars,i,plan,policy,profile,fee,horizon)
            results[p]=result["net_r"] if result else None
            reasons[p]=result["reason"] if result else "no fill: "+reason
        records.append((i,results,state,reasons,horizon))
    # Four expanding chronological test blocks, starting after first half of history.
    # Embargo prior windows whose outcomes would overlap the next block.
    folds=[]
    adaptive=[]
    matched=[]
    all_test=[]
    first=end//2
    for k in range(4):
        lo=first+(end-first)*k//4
        hi=first+(end-first)*(k+1)//4
        past=[r for r in records if r[0]+r[4]<lo]
        test=[r for r in records if lo<=r[0]<hi and r[0]+r[4]<hi]
        groups=defaultdict(list)
        for r in past:groups[r[2]].append(r)
        picks={state:choose(group) for state,group in groups.items() if state!="unknown"}
        vals=[]
        base=[]
        for r in test:
            p=picks.get(r[2])
            v=r[1][p] if p else None
            vals.append(v)
            base.append(r[1]["baseline 2R 6h"] if p else None)
            for policy,reason in r[3].items():exits[policy][reason]+=1
        adaptive.extend(vals)
        matched.extend(base)
        all_test.extend(test)
        folds.append(dict(first=bars[lo].time if lo<end else None,
                          last=bars[hi-1].time if hi>lo else None,
                          opportunities=len(test),selected={s:p for s,p in picks.items() if p},
                          adaptive=summarize(vals),matched_baseline=summarize(base)))
    policies={p:summarize([r[1][p] for r in all_test]) for p in POLICIES}
    states=sorted({r[2] for r in all_test})
    contexts={s:{p:summarize([r[1][p] for r in all_test if r[2]==s]) for p in POLICIES} for s in states}
    return dict(version="session-lifecycle-v1",market=market,fee_bps=fee,counts=dict(counts),
                policies=policies,regimes=contexts,folds=folds,
                adaptive=summarize(adaptive),matched_baseline=summarize(matched),
                exit_reasons={p:dict(v) for p,v in exits.items()},
                notes="Exploratory prior-only expanding folds. Recurring closure starts inferred, not official; unanticipated gaps censored. Scheduled-close fills are OHLC proxies. Historical period already examined; no independent proof.")
