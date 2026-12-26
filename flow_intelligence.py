"""Independent public market-data research. No MT5 or order API imports."""
from contextlib import closing
from datetime import datetime
from math import isfinite
from pathlib import Path
import json
import sqlite3
import threading
import time
from urllib.request import Request, HTTPRedirectHandler, build_opener

ORIGIN="https://api.exchange.coinbase.com/products/BTC-USD"
POLL=5
MAX_AGE=12
WINDOW=30
HORIZON=90
THRESHOLD=.15
MAX_BYTES=8*1024*1024

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None

def get(path):
    # Only two fixed public market data resources, no account credentials.
    if path not in ('/book?level=2','/trades?limit=1000'):
        raise ValueError('Unsupported flow data resource.')
    req=Request(ORIGIN+path,headers={'Accept':'application/json','User-Agent':'Aurum-Flow/1'})
    with build_opener(NoRedirect()).open(req,timeout=4) as reply:
        raw=reply.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:raise ValueError('Market response too large.')
        return json.loads(raw)

def moment(value):
    d=datetime.fromisoformat(value.replace('Z','+00:00'))
    if d.tzinfo is None:raise ValueError('Missing UTC offset.')
    return d.timestamp()

def positive(value):
    n=float(value)
    if not isfinite(n) or n<=0:raise ValueError('Invalid market size or price.')
    return n

def ratio(buy,sell):
    total=buy+sell
    if not isfinite(total) or total<=0:raise ValueError('Invalid total volume.')
    return (buy-sell)/total

def analyse(book,trades,now):
    """One venue only. Maker side is reversed to estimate aggressive volume."""
    at=moment(book['time'])
    if not -2<=now-at<=MAX_AGE or book.get('auction_mode'):
        raise ValueError('Book stale or auction active.')
    if type(book['sequence']) is not int or book['sequence']<0:
        raise ValueError('Invalid book sequence.')
    bids=[(positive(p),positive(v)) for p,v,*_ in book['bids'][:50]]
    asks=[(positive(p),positive(v)) for p,v,*_ in book['asks'][:50]]
    if not bids or not asks:raise ValueError('Book empty.')
    if bids!=sorted(bids,reverse=True) or asks!=sorted(asks) or bids[0][0]>=asks[0][0]:
        raise ValueError('Invalid book ordering or crossed quotes.')
    bid,ask=bids[0][0],asks[0][0]
    mid=(bid+ask)/2
    near_bid=sum(v for p,v in bids if p>=mid*.999)
    near_ask=sum(v for p,v in asks if p<=mid*1.001)
    depth=ratio(near_bid,near_ask)
    # One bounded response, unique trade IDs. Never infer complete pressure from
    # a truncated page or from a missing/stale last trade.
    rows={}
    for row in trades:
        t=moment(row['time'])
        if not isfinite(t) or t>now+2:raise ValueError('Future trade time.')
        maker=row['side']
        if maker not in ('buy','sell'):raise ValueError('Unknown maker side.')
        key=int(row['trade_id'])
        if key<0:raise ValueError('Invalid trade ID.')
        trade=(t,positive(row['size']),maker)
        if key in rows and rows[key]!=trade:raise ValueError('Conflicting trade ID.')
        rows[key]=trade
    ordered=sorted(rows)
    continuous=bool(ordered and ordered[-1]-ordered[0]+1==len(ordered))
    past=[t for t,_,_ in rows.values() if t<=at]
    coverage=bool(past and min(past)<=at-WINDOW and at-max(past)<=MAX_AGE and continuous)
    recent=[(qty,side) for t,qty,side in rows.values() if at-WINDOW<t<=at]
    buy=sum(qty for qty,side in recent if side=='sell')
    sell=sum(qty for qty,side in recent if side=='buy')
    delta=ratio(buy,sell) if coverage and len(recent)>=10 else None
    side=1 if delta is not None and min(depth,delta)>=THRESHOLD else -1 if delta is not None and max(depth,delta)<=-THRESHOLD else 0
    return dict(source='Coinbase Exchange BTC-USD',at=at,sequence=book['sequence'],
                bid=bid,ask=ask,depth=depth,delta=delta,buy_volume=buy,sell_volume=sell,
                trade_count=len(recent),coverage=coverage,side=side)

class Study:
    """Non-overlapping forward quote observations; no broker trades or model claims."""
    def __init__(self,db):
        self.db=db
        db.execute('''CREATE TABLE IF NOT EXISTS flow_outcomes (
           started REAL PRIMARY KEY, side INTEGER, net_bps REAL)''')
        db.commit()
        self.pending=None
        self.last_sequence=None

    def reset(self):
        self.pending=None
        self.last_sequence=None

    def advance(self,sample):
        at=sample['at']
        if self.last_sequence is not None and sample['sequence']<=self.last_sequence:
            return
        self.last_sequence=sample['sequence']
        if self.pending:
            start,side,entry=self.pending
            if at-start>=HORIZON:
                if at-start<=HORIZON+MAX_AGE:
                    exit_price=sample['bid'] if side==1 else sample['ask']
                    net=side*(exit_price-entry)/entry*10000
                    with self.db:self.db.execute('INSERT OR IGNORE INTO flow_outcomes VALUES(?,?,?)',(start,side,net))
                self.pending=None
        if not self.pending and sample['side']:
            p=sample['ask'] if sample['side']==1 else sample['bid']
            self.pending=(at,sample['side'],p)
        with self.db:
            self.db.execute('DELETE FROM flow_outcomes WHERE started<?',(at-30*86400,))

    def summary(self):
        n,w,mean=self.db.execute('SELECT COUNT(*),SUM(net_bps>0),AVG(net_bps) FROM flow_outcomes').fetchone()
        return dict(samples=n,positive=w or 0,mean_bps=mean,horizon=HORIZON,pending=bool(self.pending))

class Observer:
    """Explicitly enabled, low-rate, host-local worker. Never changes execution state."""
    def __init__(self,path,fetch=get,clock=time.time):
        self.path=Path(path)
        self.fetch=fetch
        self.clock=clock
        self.lock=threading.Lock()
        self.wake=threading.Event()
        self.stop=threading.Event()
        self.enabled=False
        self.generation=0
        self.report=dict(status='Off. Enable public BTC research to begin.',bitcoin=None,study=None)
        self.thread=threading.Thread(target=self.run,daemon=True)

    def start(self):
        self.thread.start()

    def read(self):
        with self.lock:
            report=dict(self.report,enabled=self.enabled,
                        gold=dict(status='No verified Gold order-flow source configured. A licensed COMEX feed or verified broker depth is required.'))
        if report.get('bitcoin') and not -2<=self.clock()-report['bitcoin']['at']<=MAX_AGE:
            report.update(bitcoin=None,status='Waiting for fresh public market data.')
        return report

    def control(self,enabled):
        if type(enabled) is not bool:raise ValueError('Expected enabled true or false.')
        with self.lock:
            if self.enabled!=enabled:
                self.generation+=1
                self.enabled=enabled
                self.report=dict(status='Connecting to public BTC market data.' if enabled else 'Research off.',
                                 bitcoin=None,study=None)
        self.wake.set()
        return self.read()

    def run(self):
        db=study=None
        generation=-1
        try:
            while not self.stop.is_set():
                with self.lock:enabled,token=self.enabled,self.generation
                if not enabled:
                    self.wake.wait(1);self.wake.clear();continue
                try:
                    if study is None:
                        if db:db.close()
                        db=sqlite3.connect(self.path,timeout=.2)
                        study=Study(db)
                    if generation!=token:study.reset();generation=token
                    book=self.fetch('/book?level=2')
                    trades=self.fetch('/trades?limit=1000')
                    sample=analyse(book,trades,self.clock())
                    with self.lock:
                        if self.enabled and self.generation==token:
                            study.advance(sample)
                            self.report=dict(status='Public exchange research active.',bitcoin=sample,study=study.summary())
                    delay=POLL
                except Exception:
                    if study:study.reset()
                    with self.lock:
                        if self.enabled and self.generation==token:
                            self.report=dict(status='Public data unavailable or invalid. Retrying; no signal inferred.',bitcoin=None,study=None)
                    delay=15
                self.wake.wait(delay);self.wake.clear()
        finally:
            if db:db.close()

    def close(self):
        self.stop.set();self.wake.set();self.thread.join(timeout=1)
