"""Local Superficial Mode backfill from completed MT5 bid/ask paths only."""
from bisect import bisect_left
from collections import deque
from contextlib import closing
from math import isfinite
import json
import sqlite3
import time

from instant_scalp import (MAX_GAP, MIN_ROWS, RUNNER_HOLD, SuperficialStudy,
                           entry_factors, features, predict, rolling_trends, vector)

DAY=86400
HOUR=3600
SPACE=RUNNER_HOLD+MAX_GAP


def verify_terminal(mt5,account):
    terminal=mt5.terminal_info()
    current=mt5.account_info()
    if (not terminal or not terminal.connected or not current or
            current.trade_mode!=mt5.ACCOUNT_TRADE_MODE_DEMO or
            (current.login,current.server)!=account):
        raise ValueError('Keep the matching demo account connected throughout training.')
    positions=mt5.positions_get()
    orders=mt5.orders_get()
    if positions is None or orders is None or len(positions) or len(orders):
        raise ValueError('Training needs a verified account with no open positions or pending orders.')


class Replay:
    """Use the production comparison logic in isolation, never an execution engine."""
    def __init__(self,scratch,key,symbol,existing,weights):
        self.study=SuperficialStudy(scratch,symbol)
        self.study.switch(key)
        self.existing=existing
        self.weights=weights
        self.history=deque()
        self.last=None
        self.check_at=0
        self.ticks=0

    def interrupt(self):
        self.history.clear()
        self.study.path=None

    def consume(self,ticks,start,end,cutoff):
        for tick in ticks:
            try:
                stamp=float(tick['time_msc'])/1000
                bid,ask=float(tick['bid']),float(tick['ask'])
            except (ValueError,OverflowError,TypeError,KeyError,IndexError):
                self.interrupt()
                continue
            if not all(map(isfinite,(stamp,bid,ask))) or not 0<bid<=ask:
                self.interrupt()
                continue
            # Adjacent MT5 range requests may both include the boundary tick.
            if not start<=stamp<end:continue
            if self.last is not None:
                if stamp<self.last:
                    self.interrupt()
                    continue
                if stamp-self.last>MAX_GAP:self.interrupt()
            self.last=stamp
            self.ticks+=1
            # Check exits at every executable quote, including intrasecond stops.
            if self.study.path:self.study.observe(stamp,bid,ask)
            h=self.history
            if h and stamp-h[-1][0]<.5:continue
            if h and stamp-h[-1][0]>MAX_GAP:self.interrupt()
            h.append((stamp,bid,ask))
            while stamp-h[0][0]>310:h.popleft()
            if (stamp>=cutoff or stamp<self.study.next_start or stamp<self.check_at
                    or stamp-h[0][0]<299):continue
            self.check_at=stamp+5
            i=bisect_left(self.existing,stamp)
            if any(abs(t-stamp)<SPACE for t in self.existing[max(0,i-1):i+1]):continue
            f=features(h)
            if not f:continue
            side,checks=entry_factors(f)
            if not all(checks.values()):continue
            # Never apply today's fitted weights to historical market conditions.
            if self.weights and predict(self.weights,vector(f,side))<.60:continue
            self.study.trends=rolling_trends(h)
            self.study.evaluate(dict(direction=side,stamp=stamp,price=ask if side==1 else bid,
                                     distance=f['distance']),f)


def train_market(mt5,account,worker,day,guard,progress):
    symbol=worker.symbol
    key=f'{account[1]}:{account[0]}'
    scope=(key,symbol)
    cutoff=day*DAY-SPACE
    missing=ticks=added=failures=0
    with closing(sqlite3.connect(worker.path,timeout=3)) as db, closing(sqlite3.connect(':memory:')) as scratch:
        study=SuperficialStudy(db,symbol)
        study.switch(key)
        existing=[r[0] for r in db.execute('''SELECT moment FROM superficial_v1
            WHERE account=? AND symbol=? AND moment>=? ORDER BY moment''',(*scope,(day-30)*DAY-SPACE))]
        weights={d:json.loads(w) for d,w in db.execute(
            'SELECT day,weights FROM model_history WHERE account=? AND day>=? AND day<?',(key,day-30,day))}
        # Start with a week. Go further back only when the evidence minimum is unmet.
        for offset in range(1,31):
            date=day-offset
            begin=date*DAY
            progress(f'{symbol} · reading {time.strftime("%Y-%m-%d",time.gmtime(begin))} UTC · day {offset} of up to 30')
            replay=Replay(scratch,key,symbol,existing,weights.get(date))
            for start in range(begin,begin+DAY,HOUR):
                guard()
                batch=mt5.copy_ticks_range(symbol,start,start+HOUR,mt5.COPY_TICKS_ALL)
                guard()
                if batch is None:
                    missing+=1
                    failures+=1
                    replay.interrupt()
                    if failures>=6:break
                    continue
                failures=0
                # Also leave room for a live comparison still pending at midnight.
                replay.consume(batch,start,start+HOUR,min(begin+DAY-SPACE,cutoff-SPACE))
            ticks+=replay.ticks
            if failures>=6:break
            if offset in (7,14,21,28):
                sampled=[t for t in existing if (day-30)*DAY<=t<cutoff]
                sampled.extend(r[0] for r in scratch.execute('SELECT moment FROM superficial_v1'))
                if len(sampled)>=MIN_ROWS and len({int(t//DAY) for t in sampled})>=3:break
        guard()
        # One short transaction. Recheck neighbours against live research and prior imports.
        with db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('''CREATE TABLE IF NOT EXISTS superficial_imports_v1
                (account TEXT, symbol TEXT, moment REAL, imported REAL,
                 PRIMARY KEY(account,symbol,moment))''')
            for row in scratch.execute('SELECT * FROM superficial_v1 ORDER BY moment'):
                t=row[2]
                if db.execute('''SELECT 1 FROM superficial_v1 WHERE account=? AND symbol=?
                        AND moment>? AND moment<? LIMIT 1''',(*scope,t-SPACE,t+SPACE)).fetchone():continue
                db.execute('INSERT INTO superficial_v1 VALUES(?,?,?,?,?,?,?)',row)
                db.execute('INSERT INTO superficial_imports_v1 VALUES(?,?,?,?)',(*scope,t,time.time()))
                added+=1
        progress(f'{symbol} · checking performance on the newest quarter of eligible comparisons.')
        study.review(day)
        worker.review_requested.set()
        return dict(ticks=ticks,failed_hours=missing,added=added,days_scanned=offset,
                    eligible=study.eligible,days=study.days,validated=study.snapshot()['validated'],
                    evidence=study.evidence)
