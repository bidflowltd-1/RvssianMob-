"""Persist a 14-day gold paper trial fed by completed demo candles."""
import json
import sqlite3
from bisect import bisect_left
from contextlib import closing
from statistics import mean

from outcome_model import MAX_HOLD, trade_outcome
from personal_strategy import summary

DAY = 86400
BAR = 900
DAYS = 14
DAILY_LIMIT = 5


def compressed(candles):
    """The five most recent ranges must average less than the prior fifteen."""
    if len(candles) != 20:
        return False
    ranges = [bar.high - bar.low for bar in candles]
    return mean(ranges[-5:]) < mean(ranges[:15])


def observe_compression(path, account, server, candles, plan, fresh, now):
    times = [bar.time for bar in candles]
    identity = (account, server)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS runs (
            account INTEGER, server TEXT, started INTEGER, PRIMARY KEY(account, server))""")
        db.execute("""CREATE TABLE IF NOT EXISTS trades (
            account INTEGER, server TEXT, entry INTEGER, plan TEXT,
            outcome TEXT, exit_bar INTEGER, net_r REAL, PRIMARY KEY(account, server, entry))""")
        if fresh:
            db.execute("INSERT OR IGNORE INTO runs VALUES (?, ?, ?)", (*identity, now))
        run = db.execute("SELECT started FROM runs WHERE account=? AND server=?", identity).fetchone()
        if not run:
            return {'status': 'Waiting for a fresh Exness demo gold candle.'}
        start = run[0]
        end = start + DAYS * DAY
        pending = db.execute("""SELECT entry, plan FROM trades
            WHERE account=? AND server=? AND outcome IS NULL""", identity).fetchall()
        for entry, encoded in pending:
            i = bisect_left(times, entry - BAR)
            result = None
            if i == len(times) or times[i] != entry - BAR:
                outcome, exit_bar, net_r = 'History unavailable', None, None
            elif i + 1 == len(times):
                continue
            else:
                setup = json.loads(encoded)
                result = trade_outcome(candles, i, setup, len(candles))
                first = candles[i+1]
                side = setup['direction']
                price = first.open + (first.spread if side == 1 else 0)
                if result:
                    outcome, exit_bar, net_r = result['reason'], times[result['exit_index']] + BAR, result['net_r']
                elif (first.time != entry or not setup['zone'][0] <= price <= setup['zone'][1]
                      or side*(price-setup['stop']) <= 0 or side*(setup['target']-price) <= 0
                      or i+MAX_HOLD < len(times)):
                    outcome, exit_bar, net_r = 'Unfilled', None, None
                else:
                    continue
            db.execute("""UPDATE trades SET outcome=?, exit_bar=?, net_r=?
                WHERE account=? AND server=? AND entry=?""", (outcome, exit_bar, net_r, *identity, entry))
        entry = times[-1] + BAR
        if fresh and plan and start <= entry < end and now < end:
            day = entry // DAY * DAY
            used = db.execute("""SELECT COUNT(*) FROM trades WHERE account=? AND server=?
                AND entry>=? AND entry<? AND (outcome IS NULL OR net_r IS NOT NULL)""",
                (*identity, day, day + DAY)).fetchone()[0]
            busy = db.execute("""SELECT 1 FROM trades WHERE account=? AND server=? AND entry<?
                AND (outcome IS NULL OR exit_bar>?) LIMIT 1""", (*identity, entry, entry)).fetchone()
            if used < DAILY_LIMIT and not busy:
                db.execute("INSERT OR IGNORE INTO trades VALUES (?, ?, ?, ?, NULL, NULL, NULL)",
                           (*identity, entry, json.dumps(plan)))
        rows = db.execute("""SELECT entry, plan, outcome, exit_bar, net_r FROM trades
            WHERE account=? AND server=? ORDER BY entry""", identity).fetchall()
        trades = [dict(entry=t, side=json.loads(p)['direction'], outcome=o, exit_time=e, net_r=r)
                  for t,p,o,e,r in rows]
        daily = []
        for day in range(start // DAY * DAY, min(now, end-1) // DAY * DAY + 1, DAY):
            items = [t for t in trades if day <= t['entry'] < day+DAY]
            daily.append(dict(day=day, entries=sum(t['net_r'] is not None for t in items),
                              pending=sum(t['outcome'] is None for t in items),
                              net_r=sum(t['net_r'] for t in items if t['net_r'] is not None)))
        return dict(start=start, end=end, daily_limit=DAILY_LIMIT, active=now<end,
                    trades=trades, daily=daily, summary=summary([r for _,_,_,_,r in rows if r is not None]))
