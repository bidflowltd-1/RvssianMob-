"""Forward-only paired paper decisions on fresh Exness demo gold candles."""
import json
import sqlite3
from contextlib import closing
from bisect import bisect_left
from outcome_model import MAX_HOLD, trade_outcome
from personal_strategy import summary


def observe(path, account, server, candles, opportunity, fresh):
    times = [bar.time for bar in candles]
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS opportunities
            (account INTEGER, server TEXT, bar INTEGER, plan TEXT, candidate INTEGER,
             reference INTEGER, outcome TEXT, exit_bar INTEGER, net_r REAL,
             PRIMARY KEY(account,server,bar))""")
        identity = (account, server)
        for bar, plan in db.execute("SELECT bar,plan FROM opportunities WHERE account=? AND server=? AND outcome IS NULL", identity).fetchall():
            i = bisect_left(times, bar)
            if i == len(times) or times[i] != bar:
                continue
            if i+1 >= len(times):
                continue
            setup = json.loads(plan)
            result = trade_outcome(candles,i,setup,len(candles))
            first = candles[i+1]
            price = first.open + (first.spread if setup['direction']==1 else 0)
            if result:
                outcome,end,value = result['reason'],times[result['exit_index']],result['net_r']
            elif first.time != bar+900 or not setup['zone'][0]<=price<=setup['zone'][1] or i+MAX_HOLD<len(times):
                outcome,end,value = 'unfilled',bar,None
            else:
                continue
            db.execute("UPDATE opportunities SET outcome=?,exit_bar=?,net_r=? WHERE account=? AND server=? AND bar=?",
                       (outcome,end,value,*identity,bar))
        if fresh and opportunity:
            bar=times[-1]
            decisions=[]
            for column in ('candidate','reference'):
                busy=db.execute(f"SELECT 1 FROM opportunities WHERE account=? AND server=? AND bar<? AND {column}=1 AND (outcome IS NULL OR exit_bar>=?) LIMIT 1",(*identity,bar,bar)).fetchone()
                decisions.append(bool(opportunity[column] and not busy))
            db.execute("INSERT OR IGNORE INTO opportunities VALUES(?,?,?,?,?,?,NULL,NULL,NULL)",
                       (*identity,bar,json.dumps(opportunity['plan']),*decisions))
        rows=db.execute("SELECT candidate,reference,net_r FROM opportunities WHERE account=? AND server=? ORDER BY bar",identity).fetchall()
        return dict(opportunities=len(rows),candidate=summary([v for c,r,v in rows if c and v is not None]),
                    reference=summary([v for c,r,v in rows if r and v is not None]),
                    skipped=summary([v for c,r,v in rows if not c and v is not None]))
