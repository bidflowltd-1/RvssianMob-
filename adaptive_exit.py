"""Aurum Adaptive Exit Intelligence. Read-only paired historical replay.

Standard's existing entry factors are unchanged. All prices below are
executable bid/ask prices; neither this module nor the benchmark sends orders.
"""
from collections import deque
from contextlib import closing
from math import isfinite, ceil
from statistics import median
import json
import sqlite3
import time

from instant_scalp import (EXTRA_COST_R, HORIZON, MAX_GAP, RUNNER_HOLD,
                           RUNNER_TARGET, RUNNER_THRESHOLD, continuation_vector,
                           entry_factors, features, fit_continuation, observe_exits,
                           predict, vector)

DAY = 86400
SPACE = RUNNER_HOLD + MAX_GAP
VERSION = "adaptive-exit-v1"
MIN_REWARD = 1.10  # minimum modeled net reward per modeled maximum loss
MIN_HOLDOUT = 60


def _pivots(points, low):
    """Confirmed extrema only; a pivot must have three observations on both sides."""
    result = []
    for i in range(3, len(points)-3):
        t, p = points[i]
        values = [v for _, v in points[i-3:i+4]]
        if low and p == min(values) and p < max(values):
            result.append((t, p))
        elif not low and p == max(values) and p > min(values):
            result.append((t, p))
    return result


def plan(history, f, side):
    """Past-only structure, executable prices, quote noise and bounded risk.

    A close obstacle is a veto, not an excuse to squeeze a stop into noise.
    The maximum proposed stop distance is the original Standard distance.
    """
    if side not in (-1, 1) or len(history) < 30:
        return None, "Insufficient structure"
    now, bid, ask = history[-1]
    base = float(f["distance"])
    entry = side * (ask if side == 1 else bid)
    spread = ask-bid
    if not all(map(isfinite, (base, entry, spread))) or base <= 0 or spread < 0:
        return None, "Invalid quotes"
    points = [(t, side * (b if side == 1 else a)) for t, b, a in history]
    recent = [(t,p) for t,p in points if now-t <= 120]
    changes = [abs(b-a) for (_,a),(_,b) in zip(recent,recent[1:]) if b != a]
    noise = median(changes) if changes else 0.
    buffer = max(spread*.6, noise*2, base*.05)
    min_risk = max(spread*2.5, noise*3, base*.20)
    stops = [(t, p-buffer) for t,p in _pivots(recent, True)
             if min_risk <= entry-(p-buffer) <= base]
    if not stops:
        return None, "No confirmed protected swing within original risk"
    _, stop = max(stops, key=lambda row: row[0])
    risk = entry-stop
    cost = EXTRA_COST_R*base
    # Include the same additional cost allowance in both branches.
    min_reward = MIN_REWARD*(risk+cost)+cost
    obstacles = sorted(p-buffer for _,p in _pivots(points, False) if p > entry)
    strong = (side*f["efficiency"] >= .45 and side*f["pressure"] >= .20
              and f["spread_shock"] <= 1.5)
    if obstacles:
        available = obstacles[0]-entry
        basis = "Confirmed opposing swing"
    elif strong:
        last_minute = [p for t,p in points if now-t <= 60]
        available = (max(last_minute)-min(last_minute))*.85
        basis = "Measured-move projection; no confirmed overhead level"
    else:
        return None, "No opposing swing or strong measured-move projection"
    reward = min(available, 2*risk)
    if reward < min_reward:
        return None, "Insufficient net reward before nearest structure"
    # Equal-sized benchmark sleeves. Neither targets through a known obstacle.
    first_reward = min(reward, max(min_reward, 1.35*risk))
    return dict(side=side, entry=entry, stop=stop, risk=risk, base=base, cost=cost,
                target=entry+first_reward, runner_target=entry+reward,
                strong=strong, basis=basis,
                gross_rr=reward/risk, net_rr=(reward-cost)/(risk+cost)), None


def _efficiency(points):
    # Replay stores recent executable quotes in a deque (no slice support).
    previous = None
    direction = distance = 0.
    for _, price in points:
        if previous is not None:
            change = price - previous
            direction += change
            distance += abs(change)
        previous = price
    return direction/distance if distance else 0.


class Sleeve:
    """One independently managed, equal-sized virtual position."""
    def __init__(self, p, opened, runner):
        self.p = p
        self.opened = opened
        self.runner = runner
        self.stop = p["stop"]
        self.target = p["runner_target"] if runner else p["target"]
        self.result = None
        self.reason = None
        self.closed = None

    def close(self, stamp, x, reason):
        self.result = x-self.p["entry"]-self.p["cost"]
        self.reason, self.closed = reason, stamp

    def advance(self, stamp, x, efficiency):
        if self.result is not None:
            return
        p = self.p
        risk = p["risk"]
        move = x-p["entry"]
        if x <= self.stop:
            self.close(stamp, x, "Stop/trailing exit")
        elif x >= self.target:
            # Do not assume a better fill through the target.
            self.close(stamp, self.target, "Target")
        elif stamp-self.opened >= HORIZON and not (
                self.runner and p["strong"] and stamp-self.opened < RUNNER_HOLD
                and self.stop >= p["entry"]+p["cost"] and move >= .65*risk
                and efficiency >= .25):
            self.close(stamp, x, "Time/momentum exit")
        elif move >= .50*risk:
            # Tighten only. Strong continuation gets more room than a fading move.
            gap = (.50 if self.runner and efficiency >= .45 else .25)*risk
            proposed = x-gap
            if proposed >= p["entry"]+p["cost"]:
                self.stop = max(self.stop, proposed)


class Comparison:
    def __init__(self, stamp, bid, ask, h, f, side, extend):
        self.stamp, self.side, self.extend = stamp, side, extend
        self.baseline = dict(start=stamp, side=side,
                             entry=ask if side==1 else bid, distance=f["distance"])
        self.plan, self.veto = plan(h, f, side)
        self.sleeves = [Sleeve(self.plan, stamp, x) for x in (False, True)] if self.plan else []
        self.recent = deque()

    def advance(self, stamp, bid, ask):
        observe_exits(self.baseline, stamp, bid, ask)
        if self.sleeves:
            x = self.side*(bid if self.side==1 else ask)
            if not self.recent or stamp-self.recent[-1][0]>=.5:
                self.recent.append((stamp,x))
            while self.recent and stamp-self.recent[0][0]>20:
                self.recent.popleft()
            efficiency = _efficiency(self.recent)
            for sleeve in self.sleeves:
                sleeve.advance(stamp,x,efficiency)
        name = "extended" if self.extend else "standard"
        if name not in self.baseline or any(s.result is None for s in self.sleeves):
            return None
        # Same initial monetary risk for each accepted hypothetical group.
        # Equal-volume result is also reported in original Standard R.
        total = sum(s.result for s in self.sleeves)/2 if self.sleeves else 0.
        return dict(stamp=self.stamp, baseline=self.baseline[name],
                    adaptive=total/self.plan["risk"] if self.plan else 0.,
                    same_volume=total/self.baseline["distance"],
                    accepted=bool(self.sleeves), veto=self.veto,
                    runner=self.extend, plan_rr=self.plan["net_rr"] if self.plan else None,
                    hold=max((s.closed-self.stamp for s in self.sleeves),default=None),
                    exit_reasons=[s.reason for s in self.sleeves])


class Replay:
    """Same six factors and available historical Standard weights; no lookahead."""
    def __init__(self, weights=None, runner_weights=None):
        self.weights, self.runner_weights = weights, runner_weights
        self.history = deque()
        self.active = None
        self.last = None
        self.next_start = 0
        self.check_at = 0
        self.rows = []
        self.ticks = self.gaps = self.incomplete = 0

    def interrupt(self):
        if self.active is not None:
            self.incomplete += 1
        self.active = None
        self.history.clear()
        self.last = None

    def consume(self, ticks, start, end, cutoff):
        for tick in ticks:
            try:
                stamp=float(tick["time_msc"])/1000
                bid,ask=float(tick["bid"]),float(tick["ask"])
            except (KeyError, ValueError, OverflowError, TypeError, IndexError):
                self.interrupt()
                continue
            if not all(map(isfinite,(stamp,bid,ask))) or not 0<bid<=ask:
                self.interrupt()
                continue
            if not start<=stamp<end:
                continue
            if self.last is not None and (stamp<self.last or stamp-self.last>MAX_GAP):
                self.gaps+=1
                self.interrupt()
            self.last=stamp
            self.ticks+=1
            if self.active:
                result=self.active.advance(stamp,bid,ask)
                if result is not None:
                    self.rows.append(result)
                    self.active=None
            h=self.history
            if h and stamp-h[-1][0]<.5:
                continue
            h.append((stamp,bid,ask))
            while stamp-h[0][0]>310:
                h.popleft()
            if self.active or stamp>=cutoff or stamp<self.next_start or stamp<self.check_at or stamp-h[0][0]<299:
                continue
            self.check_at=stamp+1
            f=features(h)
            if not f:
                continue
            side,checks=entry_factors(f)
            if not all(checks.values()):
                continue
            if self.weights and predict(self.weights,vector(f,side))<.60:
                continue
            score=predict(self.runner_weights,continuation_vector(f,side)) if self.runner_weights else None
            extend=(score is not None and score>=RUNNER_THRESHOLD
                    and side*f["efficiency"]>=.35 and f["spread_shock"]<=1.5)
            self.active=Comparison(stamp,bid,ask,h,f,side,extend)
            self.next_start=stamp+SPACE

    def finish(self):
        self.interrupt()
        return self.rows


def metrics(rows, field):
    values=[x[field] for x in rows]
    total=peak=drawdown=0.
    for value in values:
        total+=value
        peak=max(peak,total)
        drawdown=max(drawdown,peak-total)
    wins=[v for v in values if v>0]
    losses=[v for v in values if v<0]
    return dict(count=len(values),net_r=round(total,4),mean_r=round(total/len(values),4) if values else None,
                drawdown_r=round(drawdown,4),wins=len(wins),losses=len(losses),flat=len(values)-len(wins)-len(losses),
                avg_win=round(sum(wins)/len(wins),4) if wins else None,
                avg_loss=round(sum(losses)/len(losses),4) if losses else None)


def summarize(rows):
    rows=sorted(rows,key=lambda r:r["stamp"])
    days=sorted({int(r["stamp"]//DAY) for r in rows})
    held=set(days[-max(1,ceil(len(days)*.25)):]) if days else set()
    test=[r for r in rows if int(r["stamp"]//DAY) in held]
    accepted=[r for r in test if r["accepted"]]
    overall=[r for r in rows if r["accepted"]]
    baseline,adaptive=metrics(test,"baseline"),metrics(test,"adaptive")
    match_baseline,match_adaptive=metrics(accepted,"baseline"),metrics(accepted,"adaptive")
    vetoes={}
    for r in rows:
        if r["veto"]:
            vetoes[r["veto"]]=vetoes.get(r["veto"],0)+1
    enough=(len(days)>=4 and len(held)>=2 and len(test)>=MIN_HOLDOUT and len(accepted)>=25)
    # This only qualifies a result for further demo review. Never auto-activate.
    passed=bool(enough and adaptive["net_r"]>0 and adaptive["net_r"]>baseline["net_r"]
                and adaptive["drawdown_r"]<=baseline["drawdown_r"]
                and match_adaptive["net_r"]>0 and match_adaptive["net_r"]>match_baseline["net_r"]
                and sum(r["adaptive"] for r in accepted)-max(r["adaptive"] for r in accepted)>0)
    return dict(version=VERSION,signals=len(rows),accepted=len(overall),days=len(days),holdout_days=len(held),
                holdout_signals=len(test),holdout_accepted=len(accepted),
                baseline=baseline,adaptive=adaptive,matched_baseline=match_baseline,
                matched_adaptive=match_adaptive,same_volume=metrics(test,"same_volume"),
                all_baseline=metrics(rows,"baseline"),all_adaptive=metrics(rows,"adaptive"),
                vetoes=vetoes,runner_baseline=sum(r["runner"] for r in rows),
                validation="candidate for demo review" if passed else "not validated" if enough else "insufficient evidence",
                note="Hypothetical equal-risk results after bid/ask spread and a 0.04 original-R cost allowance. Rejected setups count as zero. No orders.")


def train_market(mt5, account, worker, day, guard, progress, days=7):
    """Bounded read-only use of the existing serial MT5 history lane."""
    symbol=worker.symbol
    key=f"{account[1]}:{account[0]}"
    ticks=missing=gaps=incomplete=0
    rows=[]
    with closing(sqlite3.connect(worker.path, timeout=3)) as db:
        weights={d:json.loads(w) for d,w in db.execute(
            "SELECT day,weights FROM model_history WHERE account=? AND day>=? AND day<?",
            (key,day-days,day))}
        for date in range(day-days,day):
            begin=date*DAY
            # Reconstruct the prior continuation evidence for that date only.
            past=db.execute("SELECT moment,features,extended-standard FROM continuation_v1 "
                "WHERE account=? AND symbol=? AND moment>=? AND moment<? ORDER BY moment DESC LIMIT 3000",
                (key,symbol,(date-30)*DAY,begin-SPACE)).fetchall()
            runner,_=fit_continuation([(t,json.loads(x),y) for t,x,y in reversed(past)])
            replay=Replay(weights.get(date),runner)
            progress(f"{symbol} · adaptive benchmark · {time.strftime('%Y-%m-%d',time.gmtime(begin))} UTC")
            for start in range(begin,begin+DAY,3600):
                guard()
                batch=mt5.copy_ticks_range(symbol,start,start+3600,mt5.COPY_TICKS_ALL)
                guard()
                if batch is None:
                    missing+=1
                    replay.interrupt()
                    continue
                replay.consume(batch,start,start+3600,begin+DAY-SPACE)
            rows.extend(replay.finish())
            ticks+=replay.ticks
            gaps+=replay.gaps
            incomplete+=replay.incomplete
    report=summarize(rows)
    if missing or not ticks:
        report["validation"]="incomplete broker history — not validated"
    return dict(report,ticks=ticks,failed_hours=missing,gaps=gaps,incomplete=incomplete,
                days_scanned=days,entry_model_days=sum(bool(w) for w in weights.values()))
