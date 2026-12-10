"""Research only: hierarchical contextual learning on aligned M15 setups."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from math import sqrt
from outcome_model import trade_outcome, MAX_HOLD
from personal_strategy import summary
from personal_v2 import Memory, regime, PERIOD
from regime_quality import classify

TARGETS = (1., 1.5, 2.)

@dataclass
class Evidence:
    recent: Memory = field(default_factory=Memory)
    n: int = 0
    total: float = 0.
    squares: float = 0.
    wins: int = 0

    def add(self, value, now):
        self.recent.add(value, now)
        self.n += 1
        self.total += value
        self.squares += value*value
        self.wins += value > 0

    def read(self, now):
        r = self.recent.estimate(now)
        mean = self.total/self.n if self.n else 0.
        variance = max(0., self.squares/self.n-mean**2) if self.n else 0.
        return dict(n=self.n, mean=mean,
                    lower=mean-1.96*sqrt(max(.25,variance)/max(1,self.n)),
                    probability=(self.wins+2)/(self.n+4), recent=r)

def assess(levels, state):
    """Back off from sparse contexts; never override adverse observed local evidence."""
    local, regime_level, family = levels
    names = ("context", "regime", "family")
    idx = next((i for i, e in enumerate(levels) if e["n"] >= 30), None)
    chosen = levels[idx] if idx is not None else family
    if state == "unknown":
        reason = "unknown regime"
    elif idx is None:
        reason = "insufficient independent observations"
    elif any(e["n"] >= 8 and e["mean"] <= 0 for e in levels[:idx]):
        reason = "adverse narrower context"
    elif chosen["lower"] <= 0:
        reason = "uncertain long-run expectancy"
    elif chosen["recent"]["recent_weight"] < 6:
        reason = "insufficient recent evidence"
    elif chosen["recent"]["mean_r"] <= 0:
        reason = "adverse recent expectancy"
    else:
        reason = "eligible"
    return dict(level=names[idx] if idx is not None else "unqualified",
                reason=reason, probability=chosen["probability"],
                n=chosen["n"], mean_r=chosen["mean"], lower_r=chosen["lower"],
                recent_mean_r=chosen["recent"]["mean_r"],
                recent_weight=chosen["recent"]["recent_weight"])

def evaluate(candles, candidates, start):
    """Evaluate policies on identical close-anchored targets, costs and candidates.
    Learn from nonoverlapping resolved opportunities per setup/direction/target.
    Bounds are heuristics, not calibrated confidence intervals.
    """
    if not 0 <= start < len(candles):
        raise ValueError("Invalid holdout start")
    memory = defaultdict(Evidence)
    pending = defaultdict(list)
    training_busy = {}
    policies = ("baseline", "strict", "adaptive")
    ledger = {(t,p): [] for t in TARGETS for p in policies}
    busy = dict.fromkeys(ledger,-1)
    rejection = Counter()
    usage = Counter()
    quality = Counter()
    old_unknown = new_unknown = recovered = 0
    forecasts = []
    latest = []
    for i, bar in enumerate(candles):
        now = bar.time+PERIOD
        for keys, value, p, base, origin in pending.pop(i,[]):
            for key in keys:
                memory[key].add(value,now)
            if origin >= start:
                forecasts.append((p,base,int(value>0)))
        rows = candidates.get(i,())
        if not rows:
            continue
        old_state = regime(candles,i)
        state, quality_reason = classify(candles,i)
        if start <= i and i+MAX_HOLD < len(candles):
            # Count decision candles once, rather than tripling counts for targets.
            quality[quality_reason] += 1
            old_unknown += int(old_state == 'unknown')
            new_unknown += int(state == 'unknown')
            recovered += int(old_state == 'unknown' and state != 'unknown')
        block = (now//3600%24)//8
        for target in TARGETS:
            options = []
            for name, setup, _ in rows:
                side = setup["direction"]
                risk = side*(bar.close-setup["stop"])
                if risk <= 0:
                    continue
                root = (target,name,side)
                keys = (root+(state,block), root+(state,), root)
                levels = [memory[k].read(now) for k in keys]
                verdict = assess(levels,state)
                strict = levels[0]["recent"]
                strict_ok = (state != "unknown" and strict["effective_n"] >= 20
                             and strict["recent_weight"] >= 12 and strict["lower_r"] > 0
                             and strict["probability"] >= .55)
                plan = dict(setup,target=bar.close+side*target*risk)
                options.append((keys,plan,verdict,strict,strict_ok))
                if i == len(candles)-1:
                    latest.append(dict(setup=name,side=side,regime=state,quality=quality_reason,target=target,**verdict))
                if start <= i and i+MAX_HOLD < len(candles):
                    rejection[verdict["reason"]] += 1
                    if verdict["reason"] == "eligible":
                        usage[verdict["level"]] += 1
            # Rank before inspecting future fills/outcomes.
            choices = dict(baseline=options[:1],
                strict=sorted([o for o in options if o[4]],key=lambda o:o[3]["lower_r"],reverse=True)[:1],
                adaptive=sorted([o for o in options if o[2]["reason"]=="eligible"],
                                key=lambda o:o[2]["lower_r"],reverse=True)[:1])
            outcomes = {}
            for keys,plan,v,strict,ok in options:
                out = trade_outcome(candles,i,plan,len(candles))
                if not out:
                    continue
                outcomes[keys[0]] = out
                root = keys[-1]
                if i > training_busy.get(root,-1):
                    training_busy[root] = out["exit_index"]
                    # Family frequency forecast is a past-only comparator.
                    base = memory[root].read(now)["probability"]
                    pending[out["exit_index"]].append((keys,out["net_r"],v["probability"],base,i))
            if i < start or i+MAX_HOLD >= len(candles):
                continue
            for policy, selected in choices.items():
                key = (target,policy)
                if not selected or i <= busy[key]:
                    continue
                out = outcomes.get(selected[0][0][0])
                if out:
                    busy[key] = out["exit_index"]
                    ledger[key].append((i,out["net_r"]))
    n = len(forecasts)
    def results(lo,hi):
        return {str(t):{p:summary([r for i,r in ledger[t,p] if lo<=i<hi])
                        for p in policies} for t in TARGETS}
    return dict(version="Aurum Personal v2.1 gap-aware",regime_quality=dict(
                    counts=dict(quality), old_unknown=old_unknown, new_unknown=new_unknown,
                    recovered=recovered),results=results(start,len(candles)),
                latest=latest,rejections=dict(rejection),eligible_levels=dict(usage),
                forecast=dict(scored=n,brier=sum((p-y)**2 for p,b,y in forecasts)/n if n else None,
                              baseline_brier=sum((b-y)**2 for p,b,y in forecasts)/n if n else None),
                periods=[results(start+(len(candles)-start)*j//4,
                                 start+(len(candles)-start)*(j+1)//4) for j in range(4)])
