"""Read-only, account-scoped shadow comparison on paired Instant quote paths."""
import json
import math
import sqlite3
import threading
import time
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from instant_scalp import RUNNER_THRESHOLD, RUNNER_HOLD, MAX_GAP, fit_superficial, predict

DAY = 86400
GAP = RUNNER_HOLD + MAX_GAP
HOLDS = (90, 120, 180)
MIN_TRAIN = 120


def regime(x):
    # Direction-normalized signals. Pressure counts quote changes, not trade volume.
    if x[8] > .5 or x[6] >= .19:
        return "High spread"
    if x[10] < -.15 and x[5] > .45:
        return "Fading impulse"
    if x[7] >= .40 and min(x[11], x[12]) >= .25:
        return "Persistent trend"
    if x[10] > .15 and x[4] >= .25:
        return "Accelerating"
    return "Mixed momentum"


def groups(x):
    return (regime(x), "spread" if x[6] >= .12 else "tight",
            "pressure" if x[4] >= .25 else "weak",
            "extended" if x[1] > .8 and x[3] > 1 else "short")


def train(rows):
    """Shrink sparse conditional outcome estimates toward the training mean."""
    buckets = defaultdict(list)
    for _, x, outcomes in rows:
        keys = groups(x)
        for key in ((), keys[:1], keys):
            buckets[key].append(outcomes)
    model = {}
    for key, values in buckets.items():
        n = len(values)
        parent = model.get(key[:-1] if len(key) <= 1 else key[:1])
        estimates = []
        for i, column in enumerate(zip(*values)):
            prior = parent[i] if parent else (0., 0., 0.)
            weight = 30 if parent else 0
            mean = (sum(column) + weight * prior[0]) / (n + weight)
            win = (sum(y > 0 for y in column) + weight * prior[1]) / (n + weight)
            second = (sum(y*y for y in column) + weight * prior[2]) / (n + weight)
            estimates.append((mean, win, second, n))
        model[key] = estimates
    return model


def forecast(model, x):
    keys = groups(x)
    values = model.get(keys, model.get(keys[:1], model[()]))
    # Penalize uncertain means. The score is a research heuristic, not a confidence interval.
    def score(i):
        mean, _, second, n = values[i]
        return mean - math.sqrt(max(0., second - mean*mean) / n)
    index = max(range(3), key=score)
    mean, win, _, n = values[index]
    take = keys in model and n >= 20 and score(index) > .04
    return dict(regime=keys[0], samples=n, hold=HOLDS[index], net_r=round(mean, 4),
                positive_rate=round(win, 4), take=take)


def superficial(models, x):
    def passes(key):
        return bool(models.get(key)) and predict(models[key], x) >= RUNNER_THRESHOLD
    if models.get('entry') and not passes('entry'):
        return None
    if x[7] >= .35 and x[8] <= .5 and passes('medium'):
        return 2 if passes('long') else 1
    return 0


def stats(values):
    total = peak = drawdown = 0.
    for v in values:
        total += v
        peak = max(peak, total)
        drawdown = max(drawdown, peak-total)
    return dict(count=len(values), net_r=round(total, 4), drawdown_r=round(drawdown, 4),
                wins=sum(v > 0 for v in values),
                mean_r=round(total/len(values), 4) if values else None)


def evaluate(raw, now):
    rows = []
    for t, x, y in sorted(raw, key=lambda r:r[0]):
        if not now-90*DAY <= t <= now-GAP or (rows and t-rows[-1][0] < GAP):
            continue
        if len(x) != 13 or len(y) != 3 or not all(math.isfinite(v) for v in (*x,*y)):
            continue
        rows.append((t,x,y))
    days = sorted({int(t//DAY) for t,_,_ in rows})
    scores = {k:[] for k in ('standard','superficial','predictive','matched','stress')}
    by_regime = defaultdict(list)
    test_days = 0
    calibration = []
    for day in days:
        start = day*DAY
        past = [r for r in rows if start-30*DAY <= r[0] < start-GAP][-3000:]
        if len(past) < MIN_TRAIN or len({int(r[0]//DAY) for r in past}) < 3:
            continue
        model = train(past)
        models, _ = fit_superficial([(t,x,*y) for t,x,y in past])
        test_days += 1
        for t, x, y in rows:
            if int(t//DAY) != day:
                continue
            scores['standard'].append(y[0])
            by_regime[regime(x)].append(y[0])
            old = superficial(models, x)
            if old is not None:
                scores['superficial'].append(y[old])
            result = forecast(model, x)
            outcome = y[HOLDS.index(result['hold'])]
            calibration.append((result['positive_rate']-int(outcome>0))**2)
            if result['take']:
                scores['predictive'].append(outcome)
                scores['matched'].append(y[0])
                scores['stress'].append(outcome-.05)
    report = {name:stats(values) for name, values in scores.items()}
    report.update(observations=len(rows), days=len(days), test_days=test_days,
                  regimes={k:stats(v) for k,v in by_regime.items()},
                  brier=round(sum(calibration)/len(calibration),4) if calibration else None,
                  status='Research only' if len(scores['predictive']) >= 60 and test_days >= 10
                  else 'Insufficient evidence')
    past = [r for r in rows if r[0] >= now-30*DAY][-3000:]
    model = train(past) if len(past)>=MIN_TRAIN and len({int(t//DAY) for t,_,_ in past})>=3 else None
    return report, model


def alternative(x):
    # Only seven features were archived on unconditional 90s observations.
    _, impulse, medium, long, pressure, location, spread = x
    if spread > .20:
        return None
    if medium > .25 and long > .25 and impulse < -.20 and pressure < 0:
        return 'Pullback'
    if medium < -.25 and impulse > .20 and pressure > .15 and location > 0:
        return 'Reversal proxy'
    return None


def opportunities(rows):
    # One direction per time, with a full outcome window between samples.
    scores = defaultdict(list)
    next_start = 0
    for t, direction, encoded, value in rows:
        if t < next_start:
            continue
        name = alternative(json.loads(encoded))
        if name:
            scores[name].append(value)
            next_start = t + 101
    return {k:stats(v) for k,v in scores.items()}


def read(path, account, symbol, now):
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=.25)) as db:
        rows = db.execute("""SELECT moment,features,standard,medium,extended FROM superficial_v1
            WHERE account=? AND symbol=? AND moment>=? AND moment<=? ORDER BY moment""",
            (account,symbol,now-90*DAY,now-GAP)).fetchall()
        other = db.execute("""SELECT moment,direction,features,result FROM observations
            WHERE account=? AND moment>=? AND moment<=? ORDER BY moment,direction""",
            (account,now-90*DAY,now-101)).fetchall()
    report, model = evaluate([(t,json.loads(x),(a,b,c)) for t,x,a,b,c in rows],now)
    report['alternatives'] = opportunities(other)
    return report, model


_lock = threading.Lock()
_cache = {}
_active = set()


def _refresh(key, now):
    try:
        report, model = read(*key, now)
    except Exception:
        report, model = dict(status='Could not read paired history'), None
    with _lock:
        _cache[key] = now, report, model
        _active.discard(key)


def shadow(path, account, symbol, signal):
    key = (str(path), account, symbol)
    now = time.time()
    with _lock:
        stamp, report, model = _cache.get(key, (0, dict(status='Reviewing saved setups'), None))
        if now-stamp >= 3600 and key not in _active:
            _active.add(key)
            threading.Thread(target=_refresh,args=(key,now),daemon=True).start()
    current = None
    if model and signal and 0 <= now-signal['stamp'] <= 3 and signal['stamp'] >= stamp:
        current = forecast(model,signal['x'])
    return dict(report, as_of=stamp, current=current)
