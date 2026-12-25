"""Local research only. Never imports a terminal or modifies execution settings."""
import json
import os
import sqlite3
from collections import defaultdict
from contextlib import closing
from math import isfinite
from pathlib import Path

from trendline import HOLD, WINDOW, inspect_line

DAY = 86400
# Additional friction in R per simulated trade, beyond observed spread.
FRICTION = .03
# Further distance beyond the candle and line, in ATR, and target multiple.
PLANS = ((.25,1.5), (.25,2.), (.45,1.5), (.45,2.))


def opportunity(signal, bar):
    study = signal.get('study')
    if not study:
        return
    risk = abs(study['entry']-study['stop'])
    return dict(study, t=bar.time+60, eligible='direction' in signal,
                reason=signal['status'], spread=bar.spread, volatility=study['atr']/bar.close,
                features=[study['kind'],study['side'],bar.time//21600%4,
                          study['touches']>=3,study['slope']>.08,study['momentum']>1,
                          bar.spread>.05*risk,study['atr']/bar.close>.0005])


def levels(row, index):
    buffer, multiple = PLANS[index]
    stop = row['stop']-row['side']*(buffer-.25)*row['atr']
    return stop,row['entry']+multiple*(row['entry']-stop)


def settle(row, bars):
    """Compare identical windows. Never fill through gaps or skip only losing plans."""
    if len(bars)!=HOLD or any(b.time!=row['t']+60*i or b.spread<0 or
            not all(map(isfinite,(b.open,b.high,b.low,b.close,b.spread))) or
            not 0<b.low<=min(b.open,b.close)<=max(b.open,b.close)<=b.high
            for i,b in enumerate(bars)):
        return
    side=row['side']
    entry=bars[0].open+(bars[0].spread if side>0 else 0)
    outcomes=[]
    for index in range(len(PLANS)):
        stop,target=levels(row,index)
        risk=side*(entry-stop)
        if risk<=0 or side*(target-entry)<=0 or (row['eligible'] and bars[0].spread>.1*risk):
            return
        for bar in bars:
            cost=bar.spread if side<0 else 0
            adverse=(bar.low if side>0 else bar.high)+cost
            favorable=(bar.high if side>0 else bar.low)+cost
            if side*(adverse-stop)<=0:
                price=stop+side*min(0,side*(bar.open+cost-stop))
                break
            if side*(favorable-target)>=0:
                price=target
                break
            price=bar.close+cost
        outcomes.append(round(side*(price-entry)/risk-FRICTION,5))
    risk=abs(entry-row['stop'])
    path=[side*(p+(b.spread if side<0 else 0)-entry)/risk for b in bars for p in (b.low,b.high)]
    return dict(r=outcomes,mfe=max(0,max(path)),mae=min(0,min(path)))


def keys(row):
    return [str(i)+'/'+str(v) for i,v in enumerate(row['features'])]


def fit(rows):
    """Shrink per-feature estimates toward the training mean for each exit plan."""
    bins=defaultdict(lambda:[[0,0,0.] for _ in PLANS])
    for row in rows:
        for key in ['all',*keys(row)]:
            for acc,r in zip(bins[key],row['r']):
                acc[0]+=1
                acc[1]+=int(r>0)
                acc[2]+=r
    return dict(bins)


def predict(model,row):
    estimates=[]
    for i,(n,w,total) in enumerate(model['all']):
        prior=(w/n,total/n)
        samples=[model[k][i] for k in keys(row) if k in model]
        probability,mean=[sum((s[j+1]+25*prior[j])/(s[0]+25) for s in samples)/len(samples)
                          for j in (0,1)]
        estimates.append((mean,probability,i))
    mean,p,index=max(estimates)
    return dict(plan=index,probability=round(p,4),expected=round(mean,4),take=mean>.05)


def independent(rows):
    next_time=0
    for row in rows:
        if row['eligible'] and row['t']>=next_time:
            yield row
            next_time=row['t']+HOLD*60


def score(model,row):
    choice=predict(model,row) if model else dict(plan=0,take=True)
    return row['r'][choice['plan']] if choice['take'] else 0.


def evidence(pairs,minimum):
    selected=[a for a,b in pairs if a!=0]
    delta=[a-b for a,b in pairs]
    passed=(len(selected)>=minimum and sum(selected)-max(selected)>0
            and sum(delta)-max(delta)>.02*len(pairs))
    return dict(cases=len(pairs),selected=len(selected),net=round(sum(selected),2),
                gain=round(sum(delta),2),passed=passed)


def validate(rows):
    # Three expanding chronological windows. Purge any crossing labels.
    if len(rows)<120 or len({r['t']//DAY for r in rows})<3:
        return dict(passed=False,cases=0)
    pairs=[]
    for fold in range(3,6):
        cut=len(rows)*fold//6
        train=[r for r in rows[:cut] if r['t']+HOLD*60<=rows[cut]['t']]
        model=fit(train)
        for r in rows[cut:len(rows)*(fold+1)//6]:
            pairs.append((score(model,r),r['r'][0]))
    return evidence(pairs,25)


def review(state,history,day):
    rows=list(independent([r for r in history if r['t']+HOLD*60<=day and r['t']>=day-60*DAY]))
    state.update(day=day,samples=len(rows),validation=validate(rows),
                 filtered=sum(not r['eligible'] for r in history))
    active=state.get('active')
    if active:
        recent=[r for r in rows if r.get('live') and r['t']>=active['since']][-30:]
        if len(recent)==30:
            pairs=[(score(active['model'],r),r['r'][0]) for r in recent]
            if sum(a for a,b in pairs)<=0 or sum(a-b for a,b in pairs)<=0:
                state.update(active=None,candidate=None,forward=None,decision='Rolled back to baseline')
                return
    candidate=state.get('candidate')
    if candidate:
        # Only observations captured prospectively with this frozen model count.
        future=[r for r in rows if r.get('live') and r.get('version')==candidate['since']]
        pairs=[(score(candidate['model'],r),score(active and active['model'],r)) for r in future]
        trial=evidence(pairs,15)
        state['forward']=trial
        if len(pairs)>=30 and len({r['t']//DAY for r in future})>=3:
            if trial['passed'] and evidence([(a,r['r'][0]) for (a,_),r in zip(pairs,future)],15)['passed']:
                state.update(active=dict(model=candidate['model'],since=day),decision='Research model promoted')
            else:
                state['decision']='Forward test rejected'
            state['candidate']=None
        elif day-candidate['since']>=30*DAY:
            state.update(candidate=None,decision='Expired without enough forward samples')
    elif state['validation']['passed']:
        state.update(candidate=dict(model=fit(rows),since=day),forward=None,decision='Forward test running')
    else:
        state.update(decision='Collecting evidence' if not state['validation']['cases'] else 'Walk-forward test rejected')


def connect(folder,account,symbol):
    folder.mkdir(parents=True,exist_ok=True)
    key=json.dumps([*account,symbol],separators=(',',':'))
    return sqlite3.connect(folder/'intelligence-v1.sqlite',timeout=.2),key


def update(account,symbol,bars,report,folder=None):
    """One transaction per new closed minute, isolated by terminal and instrument."""
    if folder is None:
        folder=Path(os.environ.get('AURUM_DATA_DIR') or Path(__file__).resolve().parent/'private')
    db,key=connect(folder,account,symbol)
    now=bars[-1].time+60
    day=now//DAY*DAY
    with closing(db),db:
        db.execute('CREATE TABLE IF NOT EXISTS studies (market TEXT,t INTEGER,data TEXT,done INTEGER,PRIMARY KEY(market,t))')
        db.execute('CREATE TABLE IF NOT EXISTS models (market TEXT PRIMARY KEY,data TEXT)')
        db.execute('BEGIN IMMEDIATE')
        saved=db.execute('SELECT data FROM models WHERE market=?',(key,)).fetchone()
        state=json.loads(saved[0]) if saved else {}
        if state.get('last',0)>now:
            return dict(decision='Waiting for chronological data')
        bars=bars[-400:]
        by_time={b.time:i for i,b in enumerate(bars)}
        def record(row):
            if row:
                db.execute('INSERT OR IGNORE INTO studies VALUES(?,?,?,0)',(key,row['t'],json.dumps(row)))
        # Fill short downtime from closed bars. Backfill is never forward evidence.
        for i in range(WINDOW-1,len(bars)-1):
            if bars[i].time+60>state.get('last',0):
                record(opportunity(inspect_line(bars[i-WINDOW+1:i+1]),bars[i]))
        pending=db.execute('SELECT t,data FROM studies WHERE market=? AND done=0 AND t<=?',
                           (key,now-HOLD*60)).fetchall()
        for t,data in pending:
            row=json.loads(data)
            k=by_time.get(t)
            result=settle(row,bars[k:k+HOLD]) if k is not None else None
            if result:
                row.update(result)
            db.execute('UPDATE studies SET data=?,done=? WHERE market=? AND t=?',
                       (json.dumps(row),1 if result else -1,key,t))
        if state.get('day')!=day:
            db.execute('DELETE FROM studies WHERE market=? AND t<?',(key,day-90*DAY))
            history=[json.loads(s) for s, in db.execute(
                'SELECT data FROM studies WHERE market=? AND done=1 AND t>=? AND t<=? ORDER BY t',
                (key,day-60*DAY,day-HOLD*60))]
            review(state,history,day)
        row=opportunity(report,bars[-1])
        if row:
            row.update(live=True,version=(state.get('candidate') or {}).get('since'))
            record(row)
        state['last']=now
        db.execute('INSERT OR REPLACE INTO models VALUES(?,?)',(key,json.dumps(state)))
        summary={k:state.get(k) for k in ('decision','day','samples','filtered','validation','forward')}
        summary['active']=bool(state.get('active'))
        summary['resolved']=db.execute('SELECT COUNT(*) FROM studies WHERE market=? AND done=1',(key,)).fetchone()[0]
        if row and row['eligible'] and state.get('active'):
            choice=predict(state['active']['model'],row)
            choice['stop'],choice['target']=levels(row,choice['plan'])
            summary['prediction']=choice
        return summary
