"""Causal, research-only contextual shadow evaluator. Never submits orders."""
from collections import defaultdict
from dataclasses import dataclass
from math import exp, log, sqrt
from outcome_model import trade_outcome, MAX_HOLD
from personal_strategy import summary

HALF_LIFE = 30 * 86400
PERIOD = 900

def regime(bars, i):
    """Classify from completed bars only; no future candles."""
    if i < 40:
        return "unknown"
    window = bars[i-39:i+1]
    if any(b.time-a.time != PERIOD for a,b in zip(window,window[1:])):
        return "unknown"
    widths = [b.high-b.low for b in window]
    old = sum(widths[:30])/30
    recent = sum(widths[30:])/10
    if old <= 0:
        return "unknown"
    closes = [b.close for b in window[-20:]]
    travel = sum(abs(b-a) for a,b in zip(closes,closes[1:]))
    move = closes[-1]-closes[0]
    efficiency = abs(move)/travel if travel else 0
    if recent/old < .65:
        return "compression"
    if recent/old > 1.6:
        return "volatile"
    if efficiency >= .50:
        return "bullish" if move > 0 else "bearish"
    if efficiency <= .25:
        return "range"
    return "transition"

@dataclass
class Memory:
    weight: float = 0.
    squared: float = 0.
    wins: float = 0.
    net: float = 0.
    net_sq: float = 0.
    count: int = 0
    at: int | None = None

    def decay(self, now):
        if self.at is not None:
            if now < self.at:
                raise ValueError("Time must be monotonic")
            factor = exp(-log(2)*(now-self.at)/HALF_LIFE)
            self.weight *= factor
            self.squared *= factor**2
            self.wins *= factor
            self.net *= factor
            self.net_sq *= factor
        self.at = now

    def add(self, value, now):
        self.decay(now)
        self.weight += 1
        self.squared += 1
        self.wins += value > 0
        self.net += value
        self.net_sq += value*value
        self.count += 1

    def estimate(self, now):
        self.decay(now)
        n = self.weight**2/self.squared if self.squared else 0
        p = (self.wins+2)/(self.weight+4)
        mean = self.net/self.weight if self.weight else 0.
        variance = max(0., self.net_sq/self.weight-mean**2) if self.weight else 0.
        # A conservative heuristic, not a calibrated confidence interval.
        lower = mean-1.96*sqrt(max(variance,.25)/max(n,1))
        return dict(probability=p, mean_r=mean, lower_r=lower,
                    effective_n=n, recent_weight=self.weight, count=self.count)

def evaluate(candles, candidates, start):
    """Compare fixed-priority and contextual policies on identical candidates.
    Candidate outcomes are booked only at their exit candle; all values are paper.
    """
    if not 0 <= start < len(candles):
        raise ValueError("Invalid holdout start")
    memory = defaultdict(Memory)
    pending = defaultdict(list)
    ledger = {"contextual": [], "baseline": []}
    busy = dict.fromkeys(ledger,-1)
    latest = []
    scores = []
    for i, bar in enumerate(candles):
        now = bar.time+PERIOD
        for key, value, forecast, baseline, origin in pending.pop(i,[]):
            memory[key].add(value,now)
            if origin >= start:
                scores.append((forecast,baseline,int(value>0)))
        options = []
        state = regime(candles,i)
        for name, setup, _ in candidates.get(i,()):
            key = (name,setup["direction"],state,(now//3600%24)//8)
            estimate = memory[key].estimate(now)
            eligible = (state != "unknown" and estimate["effective_n"] >= 20
                        and estimate["recent_weight"] >= 12 and estimate["lower_r"] > 0
                        and estimate["probability"] >= .55)
            options.append((name,setup,key,estimate,eligible))
        if i == len(candles)-1:
            latest = [dict(setup=name,regime=state,side=key[1],eligible=ok,**e)
                      for name,_,key,e,ok in options]
        # Select before consulting next-bar fills or future exits.
        choices = {"baseline": options[:1],
                   "contextual": sorted([o for o in options if o[4]],
                                        key=lambda o:o[3]["lower_r"],reverse=True)[:1]}
        outcomes = {}
        for name,setup,key,e,ok in options:
            out = trade_outcome(candles,i,setup,len(candles))
            if out:
                outcomes[key] = out
                pending[out["exit_index"]].append((key,out["net_r"],e["probability"],.5,i))
        if i < start or i+MAX_HOLD >= len(candles):
            continue
        for policy, selected in choices.items():
            if i <= busy[policy] or not selected:
                continue
            out = outcomes.get(selected[0][2])
            if out:
                busy[policy] = out["exit_index"]
                ledger[policy].append((now,out["net_r"]))
    n = len(scores)
    return dict(version="Aurum Personal v2 shadow prototype",latest=latest,
                results={k:summary([r for _,r in v]) for k,v in ledger.items()},
                forecast=dict(scored=n,brier=sum((p-y)**2 for p,b,y in scores)/n if n else None,
                              baseline_brier=sum((b-y)**2 for p,b,y in scores)/n if n else None),
                periods=[{k:summary([r for t,r in v if lo<=t<hi]) for k,v in ledger.items()}
                         for lo,hi in [(candles[start+(len(candles)-start)*j//4].time+PERIOD,
                                        candles[start+(len(candles)-start)*(j+1)//4].time+PERIOD
                                        if j<3 else candles[-1].time+2*PERIOD) for j in range(4)]])
