"""Adaptive, quote-driven Instant Scalp research. No broker order API is used."""
from collections import deque
from math import exp, isfinite, ceil, fsum
import json
import sqlite3
import threading
import time
import instant_zones

NAME = "Aurum Instant Scalp"
SYMBOL = "XAUUSDm"
SYMBOLS = ("XAUUSDm", "BTCUSDm")
HORIZON = 90
MAX_GAP = 10
EXTRA_COST_R = .04
MIN_ROWS = 240
# Paper-only throughput ceilings, not a trade quota. A slow exit can reduce throughput.
MAX_POSITIONS_PER_MINUTE = 12
MAX_POSITIONS_PER_DAY = 120
MIN_REENTRY_SECONDS = 5
DAILY_LOSS_R = 2.

def bounded(x):
    return max(-3., min(3., x))

def sigmoid(x):
    return 1 / (1 + exp(-max(-30., min(30., x))))

def quote(report, now, symbol=SYMBOL):
    if symbol not in SYMBOLS:return None
    q = report.get("quotes", {}).get(symbol, {})
    try:
        bid, ask = float(q["bid"]), float(q["ask"])
        stamp = float(q["time_msc"])/1000
        sampled = float(report["sampled_at"])
        if (report.get("error") or report.get("stale") or not report.get("reader_running")
                or not report.get("account") or not report.get("server")
                or not all(map(isfinite, (bid, ask, stamp, sampled)))
                or not 0 < bid <= ask or not -2 <= now-stamp <= 10
                or not -2 <= now-sampled <= 3):
            return None
        return (stamp, bid, ask)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None

def features(history):
    """Only sampled bid/ask history, not true market-wide volume or order flow."""
    if len(history) < 30 or history[-1][0]-history[0][0] < 299:
        return None
    now, bid, ask = history[-1]
    mid = (bid+ask)/2
    samples = [(t, (b+a)/2) for t,b,a in history]
    recent = [p for t,p in samples if now-t <= 60]
    if len(recent) < 12:
        return None
    reach = max(recent)-min(recent)
    spread = ask-bid
    if reach <= 0:
        return None
    distance = max(reach*.65, spread*5, mid*1e-6)
    def past(seconds):
        return min(samples, key=lambda v:abs(v[0]-(now-seconds)))[1]
    changes = [b-a for a,b in zip(recent,recent[1:]) if a!=b]
    path = sum(abs(x) for x in changes)
    efficiency = (recent[-1]-recent[0])/path if path else 0.
    recent_spreads = sorted(a-b for t,b,a in history if now-t <= 60)
    typical_spread = recent_spreads[len(recent_spreads)//2]
    spread_shock = spread/max(typical_spread, mid*1e-8)
    pressure = sum(1 if x>0 else -1 for x in changes)/max(1,len(changes))
    return dict(vector=[bounded((mid-past(30))/distance),
                         bounded((mid-past(120))/distance),
                         bounded((mid-past(300))/distance),
                         pressure, bounded((mid-(max(recent)+min(recent))/2)/distance),
                         bounded(spread/distance)],
                distance=distance, spread=spread, pressure=pressure,
                efficiency=efficiency, spread_shock=spread_shock, changes=len(changes))

def entry_factors(f, *, structure=None):
    """All six checks must agree. Quote pressure is a proxy, not exchange order flow."""
    short,medium,long,pressure,location,spread=f['vector']
    # Only the supplemental zone setup permits a countertrend two-minute leg.
    direction=1 if short>0 and medium>0 and long>0 else -1 if short<0 and medium<0 and long<0 else 0
    if structure is not None:direction=structure
    checks={
        'Trend alignment': bool(direction),
        'Recent impulse': bool(direction and direction*short>=.20),
        'Quote pressure': bool(direction and direction*pressure>=.15 and f['changes']>=8),
        'Directional efficiency': bool(direction and direction*f['efficiency']>=.25),
        'Range position': bool(direction and direction*location>=0),
        'Spread and cost': spread<=.20 and f['spread_shock']<=2.,
    }
    return direction,checks


def zone_signal(symbol,q,ctx):
    """Supplemental pullbacks on unaligned quotes, never a retry of a model veto."""
    f=q['features']
    short,medium,long=f['vector'][:3]
    if short*medium==0 or abs(short)<.20:return None
    side=1 if short>0 else -1
    price=q['ask'] if side==1 else q['bid']
    frames=(5,15,60) if side*long>0 else (15,60)
    minutes=next((m for m in frames if instant_zones.confirmed(ctx,side,q['bid'],q['ask'],m)),None)
    if minutes is None:return None
    if side*medium>0:
        # A resumed two-minute move against the five-minute leg needs hourly
        # structure as the controlling range and fresh short-term pressure.
        if (side*long>=0 or minutes!=60 or ctx.get('changes',0)<8
                or side*ctx.get('pressure',0)<.20 or side*ctx.get('efficiency',0)<.25):
            return None
    # The selected range supplies the trend. Keep original features for model scoring.
    _,checks=entry_factors(f,structure=side)
    if not all(checks.values()):
        # The first part of the last minute may still be the sell-off/rally.
        # Test the recovery on its own while keeping the impulse and cost gates.
        if ctx.get('changes',0)<8:return None
        recent=dict(f,changes=ctx['changes'],efficiency=ctx['efficiency'],
                    vector=[*f['vector'][:3],ctx['pressure'],ctx['location'],f['vector'][5]])
        if not all(entry_factors(recent,structure=side)[1].values()):return None
    if q['model'] and predict(q['model'],vector(f,side))<RUNNER_THRESHOLD:return None
    return dict(symbol=symbol,account=q['account'],stamp=q['stamp'],direction=side,
                distance=f['distance'],price=price,zone_entry=True,zone_minutes=minutes,runner=False)

def vector(f, direction):
    return [1., *(direction*x for x in f["vector"][:5]), f["vector"][5]]

def net_r(side, entry, bid, ask, distance):
    return side*((bid if side==1 else ask)-entry)/distance-EXTRA_COST_R

def predict(weights, x):
    return sigmoid(sum(w*v for w,v in zip(weights,x)))

def fit(rows, horizon=HORIZON):
    """Regularized logistic probability of a profitable simulated Standard exit.
    Hold out the final chronological 25%, with an embargo for overlapping labels.
    """
    if len(rows) < MIN_ROWS:
        return None, "Collecting Standard exit evidence (%d/%d observations)." % (len(rows), MIN_ROWS)
    split = rows[int(len(rows)*.75)][0]
    train = [r for r in rows if r[0]+horizon+MAX_GAP < split]
    test = [r for r in rows if r[0]>=split]
    if len(train)<150 or len(test)<50:
        return None, f"After the time gap, {len(train)}/150 training and {len(test)}/50 held-out observations."
    if len({r[2]>0 for r in train})<2:
        return None, "Need both profitable and nonprofitable Standard exits in training."
    w = [0.]*len(train[0][1])
    for _ in range(60):
        grad = [0.]*len(w)
        for _,x,y in train:
            error = predict(w,x)-(y>0)
            for i,v in enumerate(x):
                grad[i] += error*v
        w = [v-.15*(grad[i]/len(train)+(.02*v if i else 0.)) for i,v in enumerate(w)]
    prior = sum(y>0 for _,_,y in train)/len(train)
    brier = sum((predict(w,x)-(y>0))**2 for _,x,y in test)/len(test)
    baseline = sum((prior-(y>0))**2 for _,_,y in test)/len(test)
    selected = [y for _,x,y in test if predict(w,x)>=.60]
    evidence = "%d held-out observations; Brier %.3f vs %.3f baseline; %d qualified." % (len(test),brier,baseline,len(selected))
    if len(selected)<20:
        return None, "Need at least 20 qualified exits. "+evidence
    if brier >= baseline-.005:
        return None, "Insufficient improvement over the baseline. "+evidence
    total=fsum(selected)
    without_best=fsum(sorted(selected)[:-1])
    evidence+=f" Net {total:+.3f}R, excluding the best exit {without_best:+.3f}R."
    if total<=0 or without_best<=0:
        return None, "Need positive net results even without the best exit. "+evidence
    return w, "Validated candidate. "+evidence

def historical_weights(db, account, symbol, start_day, end_day):
    """Reconstruct past vetoes only, never use legacy weights for a new fit.

    Each market has its own legacy database. A dated v2 assessment, including
    a rejected model (JSON null), supersedes that date's legacy weights.
    """
    weights={d:json.loads(w) for d,w in db.execute(
        "SELECT day,weights FROM model_history WHERE account=? AND day>=? AND day<?",
        (account,start_day,end_day))}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='standard_models_v2'").fetchone():
        weights.update((d,json.loads(w)) for d,w in db.execute(
            "SELECT day,weights FROM standard_models_v2 WHERE account=? AND symbol=? AND day>=? AND day<?",
            (account,symbol,start_day,end_day)))
    return weights

MID_HOLD=120
RUNNER_HOLD=180
PROFILES=('standard','superficial')
RUNNER_TARGET=1.20
RUNNER_THRESHOLD=.60

def continuation_vector(f,side):
    # Signed multiscale moves, quote pressure, range location, costs and path quality.
    return vector(f,side)+[side*f['efficiency'],bounded(f['spread_shock']-1),
                           bounded(f['changes']/60),bounded(side*(f['vector'][0]-f['vector'][1]/4))]

def fit_continuation(rows):
    """Train on paired, non-overlapping paths. Keep the newest quarter unseen."""
    if len(rows)<MIN_ROWS or len({int(row[0]//86400) for row in rows})<3:
        return None,f"Last daily review: {len(rows)} eligible paired exits. Need {MIN_ROWS} across at least 3 UTC days."
    split=rows[int(len(rows)*.75)][0]
    train=[r for r in rows if r[0]+RUNNER_HOLD+MAX_GAP<split]
    test=[r for r in rows if r[0]>=split]
    if len(train)<150 or len(test)<50 or len({y>0 for _,_,y in train})<2:
        return None,"Waiting for varied continuation outcomes."
    # Fit only the older partition. Positive label means the extension beat the standard exit.
    w=[0.]*len(train[0][1])
    for _ in range(80):
        grad=[0.]*len(w)
        for _,x,y in train:
            error=predict(w,x)-(y>0)
            for i,v in enumerate(x):grad[i]+=error*v
        w=[v-.15*(grad[i]/len(train)+(.02*v if i else 0.)) for i,v in enumerate(w)]
    prior=sum(y>0 for _,_,y in train)/len(train)
    scores=[(predict(w,x),y) for _,x,y in test]
    improvement=sum((prior-(y>0))**2-(p-(y>0))**2 for p,y in scores)/len(test)
    selected=[y for p,y in scores if p>=RUNNER_THRESHOLD]
    mean=sum(selected)/max(1,len(selected))
    detail=f"{len(test)} held out · {len(selected)} selected · {mean:+.3f}R mean difference."
    if improvement<.005 or len(selected)<20 or mean<=.04 or sum(selected)-max(selected)<=0:
        return None,"Standard exits retained. "+detail
    return w,"Continuation validated on quote paths. "+detail

def observe_exits(path,stamp,bid,ask):
    """Both branches use the same executable quotes, spread and initial risk."""
    elapsed=stamp-path['start']
    r=path['side']*((bid if path['side']==1 else ask)-path['entry'])/path['distance']
    plans=[('standard',.39,HORIZON),('extended',RUNNER_TARGET,RUNNER_HOLD)]
    if path.get('compare_mid'):
        plans.append(('medium',RUNNER_TARGET,MID_HOLD))
    for name,target,limit in plans:
        if name in path:continue
        stop=path.get(name+'_stop',-1.)
        extend=name!='standard' and elapsed<limit and r>=.39 and stop>=.09
        if r<=stop or r>=target or (elapsed>=HORIZON and not extend):
            path[name]=min(target,r)-EXTRA_COST_R
        elif r>=.24:
            gap=.30 if name!='standard' and r>=.54 else .15
            path[name+'_stop']=max(stop,r-gap)
    return all(name in path for name,_,_ in plans)


def rolling_trends(history):
    """Signed path efficiency over two and three minutes of past quotes."""
    end=history[-1][0]
    result=[]
    for seconds in (MID_HOLD,RUNNER_HOLD):
        start=end-seconds
        points=[(t,(b+a)/2) for t,b,a in history if t>=start]
        if len(points)<12 or points[0][0]-start>MAX_GAP:
            return None
        path=0.
        for (t,a),(u,b) in zip(points,points[1:]):
            if not 0<u-t<=MAX_GAP:return None
            path+=abs(b-a)
        result.append((points[-1][1]-points[0][1])/path if path else 0.)
    return tuple(result)


def fit_superficial(rows):
    """One entry filter and two separate hold decisions, on the same quote paths."""
    if len(rows)<MIN_ROWS or len({int(r[0]//86400) for r in rows})<3:
        return {},f'Collecting {len(rows)}/{MIN_ROWS} comparisons across at least 3 UTC days.'
    entry,entry_note=fit([(t,x,a) for t,x,a,b,c in rows],horizon=RUNNER_HOLD)
    mid,mid_note=fit_continuation([(t,x,b-a) for t,x,a,b,c in rows])
    long,long_note=fit_continuation([(t,x,c-b) for t,x,a,b,c in rows])
    return dict(entry=entry,medium=mid,long=long),(
        f'Entry: {entry_note} 120s vs 90s: {mid_note} 180s vs 120s: {long_note}')


class SuperficialStudy:
    """Independent training stream. Only the selected demo profile consumes its decisions."""
    def __init__(self,db,symbol):
        self.db,self.symbol=db,symbol
        db.execute("""CREATE TABLE IF NOT EXISTS superficial_v1
            (account TEXT, symbol TEXT, moment REAL, features TEXT, standard REAL,
             medium REAL, extended REAL, PRIMARY KEY(account,symbol,moment))""")
        self.switch(None)

    def switch(self,account):
        self.account=account
        self.models={}
        self.evidence='Waiting for fresh quotes.'
        self.review_day=None
        self.count=self.eligible=self.days=0
        self.path=None
        self.next_start=0
        self.clear_signal()

    def clear_signal(self):
        self.trends=None
        self.shadow_input=None
        self.candidate=None
        self.reason='Waiting for all six entry checks.'

    def review(self,day):
        cutoff=day*86400-RUNNER_HOLD-MAX_GAP
        rows=self.db.execute("""SELECT moment,features,standard,medium,extended
            FROM superficial_v1 WHERE account=? AND symbol=? AND moment>=? AND moment<?
            ORDER BY moment DESC LIMIT 3000""",
            (self.account,self.symbol,(day-30)*86400,cutoff)).fetchall()
        self.eligible=len(rows)
        self.days=len({int(row[0]//86400) for row in rows})
        self.models,self.evidence=fit_superficial([(t,json.loads(x),a,b,c) for t,x,a,b,c in reversed(rows)])
        self.count=len(rows)+self.db.execute("""SELECT COUNT(*) FROM superficial_v1
            WHERE account=? AND symbol=? AND moment>=?""",(self.account,self.symbol,cutoff)).fetchone()[0]
        latest=self.db.execute("SELECT MAX(moment) FROM superficial_v1 WHERE account=? AND symbol=?",
                               (self.account,self.symbol)).fetchone()[0]
        if latest is not None:self.next_start=max(self.next_start,latest+RUNNER_HOLD+MAX_GAP)
        # Persist each daily assessment. Active weights are always re-derived from
        # the local labelled paths, never blindly loaded from yesterday's review.
        self.review_day=day
        with self.db:
            self.db.execute('''CREATE TABLE IF NOT EXISTS superficial_reviews_v1
                (account TEXT, symbol TEXT, day INTEGER, models TEXT, summary TEXT,
                 PRIMARY KEY(account,symbol,day))''')
            summary={k:v for k,v in self.snapshot().items() if k in
                     ('account','eligible','days','comparisons','required','validated','evidence','review_day')}
            self.db.execute('INSERT OR REPLACE INTO superficial_reviews_v1 VALUES(?,?,?,?,?)',
                (self.account,self.symbol,day,json.dumps(self.models),json.dumps(summary)))

    def observe(self,stamp,bid,ask):
        p=self.path
        if not p or not observe_exits(p,stamp,bid,ask):return
        inserted=self.db.execute("INSERT OR IGNORE INTO superficial_v1 VALUES(?,?,?,?,?,?,?)",
            (self.account,self.symbol,p['start'],json.dumps(p['x']),p['standard'],p['medium'],p['extended']))
        self.db.commit()
        self.count+=inserted.rowcount
        self.path=None

    def evaluate(self,base,f):
        side=base['direction']
        if not self.trends or not all(side*v>=.15 for v in self.trends):
            self.reason=('Missing continuous 2m or 3m quote history.' if not self.trends else
                         'Trend confirmation failed. '+', '.join(
                             f'{n}m {v:+.3f}' for n,v in enumerate(self.trends,2) if side*v<.15)
                         +(' must reach +0.15 for Buy.' if side==1 else ' must reach −0.15 or lower for Sell.'))
            return
        x=continuation_vector(f,side)+[side*v for v in self.trends]
        stamp=base['stamp']
        self.shadow_input=dict(stamp=stamp,x=x)
        # Collect before the new learned veto so rejection cannot censor future labels.
        if not self.path and stamp>=self.next_start:
            self.path=dict(start=stamp,side=side,entry=base['price'],distance=base['distance'],
                           x=x,compare_mid=True)
            self.next_start=stamp+RUNNER_HOLD+MAX_GAP
        def score(name):
            model=self.models.get(name)
            return predict(model,x) if model else None
        entry=score('entry')
        if entry is not None and entry<RUNNER_THRESHOLD:
            self.reason=f'Superficial entry score {entry:.4f} fell below {RUNNER_THRESHOLD:.2f}.'
            return
        mid,long=score('medium'),score('long')
        hold=HORIZON
        if (side*f['efficiency']>=.35 and f['spread_shock']<=1.5
                and mid is not None and mid>=RUNNER_THRESHOLD):
            hold=RUNNER_HOLD if long is not None and long>=RUNNER_THRESHOLD else MID_HOLD
        self.candidate=dict(base,profile='superficial',hold_seconds=hold,runner=hold>HORIZON,
                            runner_score=mid if hold>HORIZON else None,long_score=long,
                            trend_120=self.trends[0],trend_180=self.trends[1])
        self.reason=f'2m and 3m confirmed · {hold}s maximum hold.'

    def snapshot(self):
        return dict(account=self.account,shadow_input=self.shadow_input,review_day=self.review_day,trend_120=self.trends[0] if self.trends else None,
                    trend_180=self.trends[1] if self.trends else None,comparisons=self.count,
                    eligible=self.eligible,days=self.days,required=MIN_ROWS,validated={k:bool(self.models.get(k)) for k in ('entry','medium','long')},
                    evidence=self.evidence,reason=self.reason,
                    candidate=dict(self.candidate) if self.candidate else None)


class Engine:
    def __init__(self, db, symbol=SYMBOL):
        if symbol not in SYMBOLS:raise ValueError('Unsupported Instant market.')
        self.db,self.symbol=db,symbol
        db.executescript("""
        CREATE TABLE IF NOT EXISTS continuation_v1
        (account TEXT, symbol TEXT, moment INTEGER, features TEXT, standard REAL, extended REAL,
         PRIMARY KEY(account,symbol,moment));
        CREATE TABLE IF NOT EXISTS observations
        (account TEXT, moment INTEGER, direction INTEGER, features TEXT, result REAL,
         PRIMARY KEY(account,moment,direction));
        CREATE TABLE IF NOT EXISTS batches
        (id INTEGER PRIMARY KEY, account TEXT, opened REAL, closed REAL, count INTEGER,
         side INTEGER, entry REAL, distance REAL, result REAL, reason TEXT);
        CREATE INDEX IF NOT EXISTS batches_account_opened ON batches(account,opened);
        CREATE TABLE IF NOT EXISTS model_history
        (account TEXT, day INTEGER, weights TEXT, evidence TEXT, PRIMARY KEY(account,day));
        CREATE TABLE IF NOT EXISTS models
        (account TEXT PRIMARY KEY, day INTEGER, weights TEXT, evidence TEXT);
        CREATE TABLE IF NOT EXISTS standard_exits_v2
        (account TEXT, symbol TEXT, moment REAL, direction INTEGER, features TEXT, result REAL,
         PRIMARY KEY(account,symbol,moment,direction));
        CREATE TABLE IF NOT EXISTS standard_models_v2
        (account TEXT, symbol TEXT, day INTEGER, weights TEXT, evidence TEXT,
         PRIMARY KEY(account,symbol,day));
        """)
        # A restart cannot fabricate an exit price during the downtime.
        db.execute("UPDATE batches SET reason='Interrupted; outcome unknown',closed=? WHERE closed IS NULL",(time.time(),))
        db.commit()
        self.account=None
        self.superficial=SuperficialStudy(db,symbol)
        self.study_day=None
        self.study_error=None
        self.study_retry_at=0
        self.path=None
        self.next_path=0
        self.runner_model=None
        self.runner_evidence="Waiting for paired exits."
        self.runner_count=0
        self.runner_score=None
        self.history=deque(maxlen=2400)
        self.zone_minutes=instant_zones.MinuteRange()
        self.pending=[]
        self.entry_pairs=[]
        self.last_observation=None
        self.model=None
        self.model_day=None
        self.evidence="Waiting for fresh quotes."
        self.batch=None
        self.last_close=0
        self.last_tick=None
        self.status=f"Waiting for fresh {self.symbol} quotes."
        self.decision="Wait"
        self.probability=None
        self.flow=None
        self.factors={}
        self.last_now=0
        self.candidate=None
        self.quote_available=False
        self.factor_trace=deque(maxlen=61)

    def close(self, now, result, reason):
        if self.batch:
            self.db.execute("UPDATE batches SET closed=?,result=?,reason=? WHERE id=?",
                            (now,result,reason,self.batch["id"]))
            self.db.commit()
            self.batch=None
            self.last_close=now
            self.status=reason

    def reset_stream(self, now, reason):
        self.close(now,None,reason)
        self.superficial.path=None
        self.superficial.clear_signal()
        self.path=None
        self.runner_score=None
        self.stream_reset=dict(at=now,reason=reason.split(';')[0] if self.account else 'Scanner started')
        self.history.clear()
        self.zone_minutes=instant_zones.MinuteRange()
        self.factor_trace.clear()
        self.pending=[]
        self.entry_pairs=[]
        self.last_observation=None
        self.last_tick=None
        self.decision="Wait"
        self.probability=None
        self.flow=None
        self.factors={}
        self.candidate=None

    def learn(self, now):
        day=int(now//86400)
        if self.model_day==day:
            return
        pairs=self.db.execute("SELECT moment,features,extended-standard FROM continuation_v1 "
            "WHERE account=? AND symbol=? AND moment>=? AND moment<? ORDER BY moment DESC LIMIT 3000",
            (self.account,self.symbol,(day-30)*86400,day*86400-RUNNER_HOLD-MAX_GAP)).fetchall()
        self.runner_count=self.db.execute("SELECT COUNT(*) FROM continuation_v1 WHERE account=? AND symbol=?",
            (self.account,self.symbol)).fetchone()[0]
        self.runner_model,self.runner_evidence=fit_continuation([(t,json.loads(x),y) for t,x,y in reversed(pairs)])
        # Do not revive a terminal-mark model, even on a same-day upgrade.
        saved=self.db.execute("SELECT weights,evidence FROM standard_models_v2 WHERE account=? AND symbol=? AND day=?",
                              (self.account,self.symbol,day)).fetchone()
        if saved:
            self.model=json.loads(saved[0])
            self.model_day=day
            self.evidence=saved[1]
            return
        rows=self.db.execute("SELECT moment,features,result FROM standard_exits_v2 "
                             "WHERE account=? AND symbol=? AND moment<? AND moment>=? ORDER BY moment DESC,direction DESC LIMIT 6000",
                             (self.account,self.symbol,day*86400-HORIZON-MAX_GAP,(day-30)*86400)).fetchall()
        training=[(t,json.loads(x),y) for t,x,y in reversed(rows)]
        self.model,self.evidence=fit(training)
        self.model_day=day
        self.db.execute("INSERT OR REPLACE INTO standard_models_v2 VALUES(?,?,?,?,?)",
                        (self.account,self.symbol,day,json.dumps(self.model),self.evidence))
        self.db.execute("DELETE FROM standard_models_v2 WHERE day<?",(day-90,))
        self.db.execute("DELETE FROM standard_exits_v2 WHERE moment<?",((day-31)*86400,))
        self.db.execute("DELETE FROM observations WHERE moment<?",((day-31)*86400,))
        self.db.commit()

    def observe_standard(self, stamp, bid, ask):
        """Keep the first Standard exit on each side, even if price later reverses."""
        for pair in tuple(self.entry_pairs):
            for path in pair:
                if 'standard' not in path:
                    observe_exits(path,stamp,bid,ask)
            # Save both directions together so an interruption cannot selectively
            # retain only the faster side. No need to wait for extended holds.
            if all('standard' in p for p in pair):
                with self.db:
                    self.db.executemany("INSERT OR IGNORE INTO standard_exits_v2 VALUES(?,?,?,?,?,?)",
                        [(self.account,self.symbol,p['start'],p['side'],json.dumps(p['x']),p['standard']) for p in pair])
                self.entry_pairs.remove(pair)

    def study_step(self,method,*args):
        """Optional research errors must never invalidate a Standard candidate."""
        if self.last_now<self.study_retry_at:
            return False
        try:
            method(*args)
            return True
        except Exception as exc:
            # Calls occur outside Standard's write transactions. Discard only
            # incomplete optional research and never reuse its stale signals.
            if self.db.in_transaction:
                self.db.rollback()
            self.superficial.path=None
            self.superficial.clear_signal()
            self.superficial.models={}
            self.study_day=None
            self.study_error=f"Superficial research paused ({type(exc).__name__}); Standard continues."
            self.study_retry_at=self.last_now+30
            return False

    def review_superficial(self,now):
        day=int(now//86400)
        if self.study_day!=day and self.study_step(self.superficial.review,day):
            self.study_day=day
            self.study_error=None

    def study_snapshot(self):
        result=self.superficial.snapshot()
        if self.study_error:
            result.update(candidate=None,reason=self.study_error,evidence=self.study_error)
        return result

    def budget(self, now):
        day=int(now//86400)*86400
        minute=self.db.execute('SELECT COALESCE(SUM(count),0) FROM batches WHERE account=? AND opened>?',
                               (self.account,now-60)).fetchone()[0]
        total,loss,unknown=self.db.execute("SELECT COALESCE(SUM(count),0),COALESCE(SUM(result),0),"
            "COALESCE(SUM(CASE WHEN closed IS NOT NULL AND result IS NULL THEN 1 ELSE 0 END),0) "
            "FROM batches WHERE account=? AND opened>=?",(self.account,day)).fetchone()
        return dict(positions_minute=minute,minute_limit=MAX_POSITIONS_PER_MINUTE,
                    positions_today=total,day_limit=MAX_POSITIONS_PER_DAY,
                    result_today=loss,unknown_today=unknown)

    def advance(self, report, now, enabled, count):
        self.last_now=now
        q=quote(report,now,self.symbol)
        self.quote_available=q is not None
        if not q:self.triangle_quote=None
        account="%s:%s"%(report.get("server"),report.get("account"))
        if not q:
            self.superficial.clear_signal()
            if self.last_tick is not None and now-self.last_tick>MAX_GAP:
                self.reset_stream(now,"Feed interrupted; simulated exit unknown.")
            self.status=f"Waiting for fresh {self.symbol} quotes."
            self.decision="Wait"
            self.factors={}
            self.probability=None
            self.candidate=None
            return
        if account!=self.account:
            self.reset_stream(now,"Account changed; simulated exit unknown.")
            self.account=account
            self.superficial.switch(account)
            self.study_day=None
            self.study_error=None
            self.study_retry_at=0
            self.next_path=0
            self.runner_model=None
            self.runner_count=0
            self.runner_evidence="Waiting for paired exits."
            self.model_day=None
            self.model=None
            self.last_close=now
        stamp,bid,ask=q
        if self.last_tick is not None and stamp-self.last_tick>MAX_GAP:
            self.reset_stream(now,"Quote gap; simulated exit unknown.")
        if self.last_tick is not None and stamp<=self.last_tick:
            return
        self.last_tick=stamp
        self.triangle_quote=None
        # Timestamp the original native capture, never refresh a stale tick's
        # broker timestamp just because the reader returned it again.
        self.quote_captured_at=report.get('quotes',{}).get(self.symbol,{}).get('captured_at')
        self.quote_read_at=now
        self.superficial.clear_signal()
        self.study_step(self.superficial.observe,stamp,bid,ask)
        self.runner_score=None
        if self.path and observe_exits(self.path,stamp,bid,ask):
            p=self.path
            inserted=self.db.execute("INSERT OR IGNORE INTO continuation_v1 VALUES(?,?,?,?,?,?)",
                (self.account,self.symbol,int(p['start']),json.dumps(p['x']),p['standard'],p['extended']))
            self.db.commit()
            self.runner_count+=inserted.rowcount
            self.path=None
        self.candidate=None
        self.history.append(q)
        self.zone_minutes.observe(*q)
        while self.history and stamp-self.history[0][0]>310:
            self.history.popleft()
        if not self.batch:
            self.learn(now)
            self.review_superficial(now)
        self.observe_standard(stamp,bid,ask)
        # Preserve the separate terminal-mark series for predictive.py's
        # Alternatives diagnostic. It is never used to fit the entry filter.
        for item in tuple(self.pending):
            t,f,entry_buy,entry_sell=item
            if stamp>=t+HORIZON:
                if stamp-t<=HORIZON+MAX_GAP:
                    for direction,entry in ((1,entry_buy),(-1,entry_sell)):
                        self.db.execute("INSERT OR IGNORE INTO observations VALUES(?,?,?,?,?)",
                            (self.account,t,direction,json.dumps(vector(f,direction)),
                             net_r(direction,entry,bid,ask,f["distance"])))
                    self.db.commit()
                self.pending.remove(item)
        f=features(self.history)
        minute=int(stamp//60)*60
        if f and minute!=self.last_observation:
            self.pending.append((int(stamp),f,ask,bid))
            self.entry_pairs.append(tuple(
                dict(start=stamp,side=side,entry=entry,distance=f['distance'],x=vector(f,side))
                for side,entry in ((1,ask),(-1,bid))))
            self.last_observation=minute
        if self.batch:
            b=self.batch
            value=net_r(b["side"],b["entry"],bid,ask,b["distance"])
            b["net_r"]=value
            b["peak"]=max(b["peak"],value)
            # Slippage and gaps are reflected by the observed executable quote.
            threshold=max(-1.,b["peak"]-.15) if b["peak"]>=.20 else -1.
            if value>=.35 or value<=threshold or stamp-b["opened"]>=HORIZON:
                reason="Profit target" if value>=.35 else "Loss/trailing exit" if value<=threshold else "Timed exit"
                self.close(now,value,reason)
            else:
                self.status="Managing simulated group."
            return
        if not f:
            self.factors={}
            self.status="Collecting five minutes of fresh quote history."
            self.decision="Wait"
            return
        if not self.study_error:
            self.study_step(lambda:setattr(self.superficial,"trends",rolling_trends(self.history)))
        self.flow=f["pressure"]
        direction,self.factors=entry_factors(f)
        self.size_sample=dict(account=self.account,stamp=stamp,direction=direction,distance=f['distance'])
        sample=(int(stamp),sum(self.factors.values()))
        if self.factor_trace and self.factor_trace[-1][0]==sample[0]:
            self.factor_trace[-1]=sample
        else:
            self.factor_trace.append(sample)
        self.decision="Wait"
        self.probability=None
        if not all(self.factors.values()):
            if not direction:
                self.triangle_quote=dict(account=account,stamp=stamp,bid=bid,ask=ask,features=f,model=self.model,
                    trends=None if self.study_error else self.superficial.trends,entry=self.superficial.models.get('entry'))
            self.status="Waiting: "+", ".join(k for k,v in self.factors.items() if not v)+"."
            return
        self.decision="Buy" if direction==1 else "Sell"
        if self.model:
            self.probability=predict(self.model,vector(f,direction))
            if self.probability<.60:
                self.status="Validated model rejected this candidate."
                self.decision="Wait"
                return
        x=continuation_vector(f,direction)
        self.shadow_features=x
        if not self.path and stamp>=self.next_path:
            self.path=dict(start=stamp,side=direction,entry=ask if direction==1 else bid,distance=f['distance'],x=x)
            self.next_path=stamp+RUNNER_HOLD+MAX_GAP
        self.runner_score=predict(self.runner_model,x) if self.runner_model else None
        extend=bool(self.runner_score is not None and self.runner_score>=RUNNER_THRESHOLD
                    and direction*f['efficiency']>=.35 and f['spread_shock']<=1.5)
        self.candidate=dict(account=self.account,symbol=self.symbol,stamp=stamp,direction=direction,
                            runner=extend,runner_score=self.runner_score,
                            price=ask if direction==1 else bid,distance=f['distance'])
        if not self.study_error:
            self.study_step(self.superficial.evaluate,dict(self.candidate),f)
        if not enabled:
            self.status="Research running. Waiting for MT5 execution."
            return
        budget=self.budget(now)
        blocker=None
        if budget["unknown_today"]:
            blocker="Unresolved simulated outcome; entries paused for the UTC day."
        elif budget["result_today"]<=-DAILY_LOSS_R:
            blocker="Daily normalized loss limit reached."
        elif budget["positions_today"]+count>MAX_POSITIONS_PER_DAY:
            blocker="Daily simulated position budget reached."
        elif budget["positions_minute"]+count>MAX_POSITIONS_PER_MINUTE:
            blocker="Rolling 60-second simulated position budget reached."
        elif now-self.last_close<MIN_REENTRY_SECONDS:
            blocker="Brief re-entry cooldown active."
        if blocker:
            self.status=blocker
            self.decision="Wait"
            return
        entry=ask if direction==1 else bid
        cursor=self.db.execute("INSERT INTO batches(account,opened,count,side,entry,distance,reason) "
                               "VALUES(?,?,?,?,?,?,?)",
                               (self.account,now,count,direction,entry,f["distance"],"Open simulation"))
        self.db.commit()
        self.batch=dict(id=cursor.lastrowid,opened=stamp,count=count,side=direction,entry=entry,
                        distance=f["distance"],net_r=net_r(direction,entry,bid,ask,f["distance"]),peak=-1.)
        self.status="Managing simulated group."

    def readiness(self):
        """Read-only progress: never forecasts an order or changes an entry check."""
        span=max(0.,self.history[-1][0]-self.history[0][0]) if self.history else 0.
        available=self.quote_available and self.last_tick is not None and -2<=self.last_now-self.last_tick<=MAX_GAP
        trace=[dict(time=t,passed=n) for t,n in self.factor_trace if self.last_now-60<t<=self.last_now+2] if available else []
        evaluated=available and len(self.factors)==6
        passed=sum(self.factors.values()) if evaluated else None
        candidate_fresh=bool(available and evaluated and self.candidate and -1<=self.last_now-self.candidate['stamp']<=3)
        return dict(available=available, evaluated=evaluated, passed=passed,stream_reset=getattr(self,'stream_reset',None),
                    history_seconds=min(299, int(span)) if available else None,
                    required_seconds=299,
                    warmup_remaining_seconds=max(0,ceil(299-span)) if available else None,
                    evaluated_at=self.last_tick if evaluated else None,
                    candidate_fresh=candidate_fresh,
                    model_veto=bool(evaluated and passed==6 and self.model and self.probability is not None and self.probability<.60),
                    as_of=self.last_now, trace=trace,
                    peak_60s=max((x['passed'] for x in trace),default=None))

    def signal_snapshot(self,enabled,count):
        """Small, database-free execution snapshot before dashboard statistics."""
        return dict(symbol=self.symbol,enabled=enabled,count=count,decision=self.decision,status=self.status,
                    pressure=self.flow,probability=self.probability,evidence=self.evidence,
                    factors=dict(self.factors),readiness=self.readiness(),superficial=self.study_snapshot(),
                    size_sample=getattr(self,'size_sample',None) if self.factors else None,
                    candidate=dict(self.candidate) if self.candidate else None,
                    batch=dict(self.batch) if self.batch else None,
                    quote_captured_at=getattr(self,'quote_captured_at',None),
                    quote_read_at=getattr(self,'quote_read_at',None))

    def snapshot(self, enabled, count):
        rows=self.db.execute("SELECT opened,count,side,result,reason FROM batches "
                             "WHERE account=? ORDER BY id DESC LIMIT 10",(self.account,)).fetchall()
        observations=self.db.execute("SELECT COUNT(*) FROM standard_exits_v2 WHERE account=? AND symbol=?",
                                     (self.account,self.symbol)).fetchone()[0]
        return dict(self.signal_snapshot(enabled,count),budget=self.budget(self.last_now),
                    continuation=dict(pairs=self.runner_count,evidence=self.runner_evidence,validated=bool(self.runner_model),
                                      score=self.runner_score if self.candidate else None,extended=bool(self.candidate and self.candidate.get('runner'))),
                    observations=observations,model="Validated" if self.model else "Rule-based research",
                    recent=[dict(opened=t,count=c,side=s,result=r,reason=reason) for t,c,s,r,reason in rows])

class SymbolObserver:
    """Independent worker: no MT5 calls and no trading state changes."""
    def __init__(self,path,feed,symbol,journal=None):
        self.journal=journal
        self.path,self.feed,self.symbol=path,feed,symbol
        self.stop=threading.Event()
        self.review_requested=threading.Event()
        self.lock=threading.Lock()
        self.enabled=False
        self.count=3
        self.report=dict(symbol=symbol,status=f"Starting {symbol} research.",enabled=False,count=3)
        self.execution=dict(self.report)
        self.thread=threading.Thread(target=self.run,daemon=True)
    def start(self):
        self.thread.start()
    def read(self):
        with self.lock:
            return dict(self.report,enabled=self.enabled,count=self.count)
    def read_execution(self):
        with self.lock:
            return dict(self.execution,enabled=self.enabled,count=self.count)
    def control(self,enabled,count):
        if type(enabled) is not bool or type(count) is not int or not 1<=count<=10:
            raise ValueError("Use a valid paper mode and 1–10 simulated positions.")
        with self.lock:
            if self.report.get("batch") and count!=self.count:
                raise ValueError("Wait until the simulated group closes before changing group size.")
            self.enabled,self.count=enabled,count
            return self.read_unlocked()
    def read_unlocked(self):
        return dict(self.report,enabled=self.enabled,count=self.count)
    def close(self):
        self.stop.set()
        self.thread.join(timeout=3)
    def run(self):
        db=None
        engine=None
        scanner=None
        v3=None
        try:
            db=sqlite3.connect(self.path,timeout=2)
            engine=Engine(db,self.symbol)
            try:
                from predictive_v3 import Shadow
                v3=Shadow(self.path,self.symbol)
            except Exception:
                v3=None
            try:
                from opportunity_scan import Scanner
                scanner=Scanner(str(self.path)+'.forward.sqlite')
            except Exception:
                scanner=None
            while not self.stop.is_set():
                with self.lock:
                    enabled,count=self.enabled,self.count
                if self.review_requested.is_set():
                    self.review_requested.clear()
                    if engine.account:
                        engine.superficial.clear_signal()
                        engine.study_day=None
                        engine.study_retry_at=0
                        engine.review_superficial(time.time())
                # The independent Scalp analysis file can be large or delayed.
                # Instant needs only the quote channel, with the original cadence.
                read=self.feed.read_quotes if getattr(type(self.feed),'read_quotes',None) else self.feed.read
                feed_report=read()
                observed_at=time.time()
                engine.advance(feed_report,observed_at,enabled,count)
                execution=engine.signal_snapshot(enabled,count)
                # Keep optional context out of public snapshots. Never load analysis here.
                if getattr(engine,'triangle_quote',None) and execution['readiness']['available']:
                    execution['triangle_quote']=engine.triangle_quote
                if getattr(self.journal,'zones',False) is True and execution['readiness']['evaluated']:
                    ctx=execution['zone_context']=instant_zones.context(engine.history,engine.zone_minutes)
                    if execution.get('triangle_quote'):
                        execution['zone_signal']=zone_signal(self.symbol,engine.triangle_quote,ctx)
                with self.lock:
                    self.execution=execution
                    if self.journal:self.journal.publish(execution)
                report=engine.snapshot(enabled,count)
                if execution.get('zone_context'):
                    ctx=execution['zone_context']
                    recovery=execution.get('zone_signal') or {}
                    minutes=recovery.get('zone_minutes',5)
                    area=ctx if minutes==5 else ctx['levels'][str(minutes)]
                    report['zones']=dict(account=engine.account,stamp=ctx['stamp'],low=area['low'],high=area['high'],
                                         minutes=minutes,recovery=recovery.get('direction'))
                # Research only, after execution publication. Never feed results to order logic.
                if v3 is not None:
                    try:
                        point=quote(feed_report,observed_at,self.symbol)
                        signal=execution.get('candidate')
                        report['v3']=v3.submit(engine.account,point if point and observed_at-point[0]<=3 else None,
                            dict(signal,x=engine.shadow_features) if signal else None)
                    except Exception:
                        report['v3']=dict(account=engine.account,error=True)
                if scanner is not None:
                    try:
                        point=quote(feed_report,observed_at,self.symbol)
                        if point and observed_at-point[0]<=3:
                            scanner.step(engine.account,point)
                            report['opportunities']=scanner.snapshot()
                    except Exception:
                        report['opportunities']=None
                        try:scanner.interrupt()
                        except Exception:pass
                with self.lock:
                    self.report=report
                self.stop.wait(.5)
        except Exception as exc:
            with self.lock:
                self.enabled=False
                self.report=dict(symbol=self.symbol,status="Research stopped: "+str(exc)[:160],decision="Wait")
                self.execution=dict(self.report)
        finally:
            if v3 is not None:v3.close()
            if scanner is not None:
                try:scanner.close()
                except Exception:pass
            if engine:
                engine.close(time.time(),None,"Host stopped; simulated outcome unknown.")
            if db:
                db.close()

class Observer:
    """Monitor both markets independently; no new paper groups through the product."""
    def __init__(self,path,feed,journal=None):
        from pathlib import Path
        path=Path(path)
        self.markets={
            SYMBOL:SymbolObserver(path,feed,SYMBOL,journal),
            "BTCUSDm":SymbolObserver(path.with_name(path.stem+"-btc"+path.suffix),feed,"BTCUSDm",journal),
        }
    def start(self):
        for observer in self.markets.values():observer.start()
    def read(self):
        markets={symbol:worker.read() for symbol,worker in self.markets.items()}
        return self.assemble(markets)
    def read_execution(self):
        return self.assemble({symbol:worker.read_execution() for symbol,worker in self.markets.items()})
    def assemble(self,markets):
        return dict(markets=markets,candidates={symbol:r['candidate'] for symbol,r in markets.items()
                                                if r.get('candidate')},
                    model='Independent market research',enabled=any(r.get('enabled') for r in markets.values()),
                    count=markets[SYMBOL].get('count',3),
                    batch=next((r['batch'] for r in markets.values() if r.get('batch')),None),
                    status='Independent Gold and Bitcoin quote research.')
    def control(self,enabled,count):
        if enabled is not False or type(count) is not int or not 1<=count<=10:
            raise ValueError("Paper entries disabled. Use MT5 Demo.")
        for worker in self.markets.values():worker.control(False,count)
        return self.read()
    def close(self):
        for worker in self.markets.values():worker.stop.set()
        for worker in self.markets.values():worker.close()

def choose_candidate(research,account,armed_at,now,last_symbol=None,profile="standard"):
    """Fresh qualifying candidates only; alternate ties rather than compare unrelated models."""
    key=f"{account[1]}:{account[0]}"
    candidates=[]
    if profile not in PROFILES:return None
    source=research.get('candidates',{})
    if profile=='superficial':
        source={symbol:(market.get('superficial') or {}).get('candidate')
                for symbol,market in research.get('markets',{}).items()}
    for symbol,c in source.items():
        if not c or c.get('profile','standard')!=profile:continue
        if (symbol in SYMBOLS and c.get('symbol')==symbol and c.get('account')==key
                and -1<=now-c.get('stamp',0)<=3 and c['stamp']>armed_at):
            candidates.append(c)
    if not candidates:return None
    # Alternate eligible symbols when both qualify; freshness gate precedes fairness.
    return min(candidates,key=lambda c:(c['symbol']==last_symbol,-c['stamp'],c['symbol']))
