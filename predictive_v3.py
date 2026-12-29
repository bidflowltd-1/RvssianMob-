"""Instant V3 shadow study. No broker access, order routing or changes to signal eligibility."""
import json
import math
import queue
import sqlite3
import threading
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from instant_scalp import MAX_GAP, RUNNER_HOLD, observe_exits
from predictive import DAY, stats

WINDOW = RUNNER_HOLD + MAX_GAP + 1  # historical starts are truncated to integer seconds
MIN_PATHS, MIN_DAYS = 120, 3
STRESS = .05


def regime(x):
    if x[6] >= .18 or x[8] > .5:
        return 'Elevated spread'
    if x[10] < -.15 and x[5] > .4:
        return 'Fading impulse'
    if x[7] >= .45 and x[4] >= .25 and min(x[2], x[3]) > .4:
        return 'Persistent trend'
    if x[10] > .15 and x[4] >= .25:
        return 'Accelerating'
    return 'Mixed momentum'


def features(x):
    return (regime(x), x[6] >= .12, x[7] >= .45, x[4] >= .25, x[3] >= 1)


def train(rows):
    """Pool similar regimes, then shrink subgroup estimates to reduce sparse-sample noise."""
    if len(rows) < MIN_PATHS or len({int(t//DAY) for t,_,_ in rows}) < MIN_DAYS:
        return {}
    sums = defaultdict(lambda: [0.,0.,0.,0.,0.,0.,0])
    for _, x, outcomes in rows:
        keys = features(x)
        for k in (keys[:1],keys):
            a = sums[k]
            for i,v in enumerate(outcomes):
                a[i] += v
                a[i+2] += v*v
                a[i+4] += int(v>0)
            a[6] += 1
    return dict(sums)


def decide(model,x):
    keys = features(x)
    region = keys[0]
    result = dict(regime=region,take=False,samples=0)
    if not model:
        return dict(result,reason='Collecting history')
    if region == 'Elevated spread':
        return dict(result,reason='Spread too high')
    parent = model.get(keys[:1])
    if not parent:
        return dict(result,reason='Unseen regime')
    cell = model.get(keys)
    values = cell if cell and cell[6]>=25 else parent
    n = values[6]
    result['samples'] = n
    if n < 25:
        return dict(result,reason='Too few similar paths')
    def estimate(i):
        weight = 20 if values is not parent else 0
        def avg(j):
            return (values[j]+weight*parent[j]/parent[6])/(n+weight)
        mean = avg(i)
        # Heuristic haircut, not a statistical confidence interval.
        penalty = math.sqrt(max(0,avg(i+2)-mean*mean)/n)
        return mean-penalty-STRESS,mean,avg(i+4)
    fast,slow = estimate(0),estimate(1)
    extend = slow[0] > fast[0]+.03 and x[7]>=.35 and region!='Fading impulse'
    score,mean,positive = slow if extend else fast
    return dict(result,take=score>0,hold=180 if extend else 90,expected=round(mean,4),
                positive=round(positive,4),reason='Positive after stress' if score>0 else 'Insufficient edge after costs')


def metrics(values):
    loss = -sum(v for v in values if v<0)
    return dict(stats(values),profit_factor=round(sum(v for v in values if v>0)/loss,3) if loss else None)


def compare(records):
    """Each row pairs the same entry with a frozen benchmark and an optional V3 choice."""
    baseline,chosen,matched,errors = [],[],[],[]
    regimes,skips = defaultdict(list),defaultdict(int)
    for original,decision,outcome in records:
        baseline.append(original)
        if not decision['take']:
            skips[decision['reason']] += 1
            continue
        chosen.append(outcome)
        matched.append(original)
        regimes[decision['regime']].append(outcome)
        errors.append((decision['positive']-int(outcome>0))**2)
    return dict(baseline=metrics(baseline),v3=metrics(chosen),matched=metrics(matched),
                stress=metrics([v-STRESS for v in chosen]),skips=dict(skips),
                regimes={k:metrics(v) for k,v in regimes.items()},
                brier=round(sum(errors)/len(errors),4) if errors else None)


def btc_sessions(rows):
    """Estimate stressed 90s returns by four-hour UTC window from prior BTC paths."""
    groups = [defaultdict(list) for _ in range(6)]
    for t,x,y in rows:
        if regime(x) != 'Elevated spread':
            groups[int(t%DAY//14400)][int(t//DAY)].append(y[0]-STRESS)
    sessions = []
    for daily in groups:
        n = sum(map(len,daily.values()))
        totals = [sum(v) for v in daily.values()]
        enough = n >= 25 and len(daily) >= 3
        positive = sum(totals) > 0 and sum(v>0 for v in totals)*2 > len(daily)
        sessions.append(dict(samples=n,take=enough and positive,
            reason='Collecting paths' if not enough else
            'Positive after costs' if positive else 'Inconsistent after costs'))
    return sessions


def btc_pick(sessions,t,x):
    if regime(x) == 'Elevated spread':
        return dict(take=False,reason='Elevated spread')
    return sessions[int(t%DAY//14400)]


def btc_results(records):
    selected = [v for v,d in records if d['take']]
    return dict(all=metrics([v for v,_ in records]),selected=metrics(selected),
                stress=metrics([v-STRESS for v in selected]))


def review(source,account,symbol,now):
    with closing(sqlite3.connect(Path(source).resolve().as_uri()+'?mode=ro',uri=True,timeout=.1)) as db:
        raw = db.execute("""SELECT moment,features,standard,extended FROM continuation_v1
            WHERE account=? AND symbol=? AND moment BETWEEN ? AND ? ORDER BY moment""",
            (account,symbol,now-45*DAY,now-WINDOW)).fetchall()
    rows = []
    for t,encoded,a,b in raw:
        try:
            x = json.loads(encoded)
            if (not isinstance(x,list) or len(x)!=11 or not all(math.isfinite(v) for v in (*x,a,b))
                    or (rows and t-rows[-1][0]<WINDOW-1)):
                continue
        except (TypeError,ValueError,OverflowError):
            continue
        rows.append((t,x,(a,b)))
    tests,btc = [],[]
    days = 0
    for day in sorted({int(t//DAY) for t,_,_ in rows if t >= now-14*DAY}):
        start = day*DAY
        history = [r for r in rows if start-30*DAY<=r[0]<start-WINDOW][-3000:]
        model = train(history)
        if not model:
            continue
        sessions = btc_sessions(history) if symbol=="BTCUSDm" else None
        days += 1
        for t,x,y in rows:
            if start<=t<start+DAY and t>=now-14*DAY:
                if sessions:
                    btc.append((y[0],btc_pick(sessions,t,x)))
                d = decide(model,x)
                tests.append((y[0],d,y[int(d.get('hold')==180)]))
    past = [r for r in rows if r[0]>=now-30*DAY][-3000:]
    result = dict(compare(tests),test_days=days,paths=len(past),days=len({int(t//DAY) for t,_,_ in past}))
    if symbol=="BTCUSDm":
        result.update(btc=btc_results(btc),sessions=btc_sessions(past))
    return result,train(past)


class Study:
    """Persist pre-outcome choices separately. Never backfill through interrupted feeds."""
    def __init__(self,source,symbol,db):
        self.source,self.symbol,self.db = source,symbol,db
        db.execute("""CREATE TABLE IF NOT EXISTS predictions(
          account TEXT, symbol TEXT, stamp REAL, side INTEGER, runner INTEGER, decision TEXT,
          standard REAL, chosen REAL, best REAL, worst REAL, PRIMARY KEY(account,symbol,stamp))""")
        self.account = self.path = self.last = None
        self.refresh = self.next_start = 0

    def summary(self):
        rows = self.db.execute("""SELECT standard,decision,chosen,best,worst FROM predictions
          WHERE account=? AND symbol=? AND stamp>=? AND standard IS NOT NULL ORDER BY stamp""",
          (self.account,self.symbol,self.last-30*DAY)).fetchall()
        decisions = [(a,json.loads(d),b) for a,d,b,_,_ in rows]
        data = compare(decisions)
        if self.symbol=="BTCUSDm":
            # Older rows have no frozen session decision. Never label them retrospectively.
            data['btc'] = btc_results([(a,d['btc']) for a,d,_ in decisions if 'btc' in d])
        if rows:
            data.update(best=sum(r[3] for r in rows)/len(rows),worst=sum(r[4] for r in rows)/len(rows))
        return data

    def step(self,account,point,signal):
        t,bid,ask = point
        if account!=self.account:
            self.account,self.path,self.last,self.refresh = account,None,None,0
            latest = self.db.execute('SELECT MAX(stamp) FROM predictions WHERE account=? AND symbol=?',
                                     (account,self.symbol)).fetchone()[0]
            self.next_start = latest+WINDOW if latest else 0
        if self.last is not None and t<=self.last:
            return None
        if self.last is not None and t-self.last>MAX_GAP:
            self.path = None
        self.last = t
        if t>=self.refresh:
            self.replay,self.model = review(self.source,account,self.symbol,t)
            self.forward = self.summary()
            self.refresh = t+3600
        p = self.path
        if p:
            move = p['side']*((bid if p['side']==1 else ask)-p['entry'])/p['distance']
            p['best'],p['worst'] = max(p['best'],move),min(p['worst'],move)
            if observe_exits(p,t,bid,ask):
                d = p['decision']
                with self.db:
                    self.db.execute("""UPDATE predictions SET standard=?,chosen=?,best=?,worst=?
                        WHERE account=? AND symbol=? AND stamp=? AND standard IS NULL""",
                        (p['extended' if p['runner'] else 'standard'],p['extended' if d.get('hold')==180 else 'standard']
                         if d['take'] else None,p['best'],p['worst'],account,self.symbol,p['start']))
                self.path = None
                self.forward = self.summary()
        current = None
        if signal and signal['stamp']==t and signal['account']==account and signal['symbol']==self.symbol:
            current = dict(decide(self.model,signal['x']),side=signal['direction'])
            if self.symbol=="BTCUSDm" and self.model:
                current['btc'] = btc_pick(self.replay['sessions'],t,signal['x'])
            if self.model and not self.path and t>=self.next_start:
                side = signal['direction']
                with self.db:
                    self.db.execute('INSERT INTO predictions VALUES(?,?,?,?,?,?,NULL,NULL,NULL,NULL)',
                        (account,self.symbol,t,side,signal['runner'],json.dumps(current)))
                self.path = dict(start=t,side=side,entry=signal['price'],distance=signal['distance'],
                    decision=current,runner=signal['runner'],best=0.,worst=(bid-ask)/signal['distance'])
                self.next_start = t+WINDOW
        return dict(account=account,symbol=self.symbol,stamp=t,current=current,replay=self.replay,
                    forward=self.forward,trained=bool(self.model),tracking=bool(self.path))


class Shadow:
    def __init__(self,source,symbol):
        self.source,self.symbol = source,symbol
        self.inbox = queue.Queue(32)
        self.report = None
        self.stop = threading.Event()
        self.thread=threading.Thread(target=self.run,daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        try:self.inbox.put_nowait((None,None,None))
        except queue.Full:pass
        self.thread.join()

    def submit(self,account,point,signal):
        try:self.inbox.put_nowait((account,point,signal))
        except queue.Full:pass
        r = self.report
        if not r or r['account']!=account:return None
        if r.get('current') and (not signal or not point or signal['direction']!=r['current']['side']):
            return dict(r,current=None)
        return r

    def run(self):
        account=None
        while not self.stop.is_set():
            try:
                with closing(sqlite3.connect(str(self.source)+'.v3.sqlite',timeout=.25)) as db:
                    study = Study(self.source,self.symbol,db)
                    while not self.stop.is_set():
                        try:account,point,signal = self.inbox.get(timeout=1)
                        except queue.Empty:continue
                        if not point or not account:
                            study.path = None
                            continue
                        r = study.step(account,point,signal)
                        if r:self.report = r
            except Exception:
                self.report = dict(account=account,error=True)
                self.stop.wait(30)
