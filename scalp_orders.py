"""Account-bound order execution for closed M1 gold scalp plans."""
import sqlite3
import time
from contextlib import closing

from intraday_scalp import STRATEGIES, SWEEP
from scalp import DAILY_LIMIT, DAY
from scalp_review import entry_block

MAGIC = 526042
COMMENT = 'Aurum scalp'
ENTRY_SECONDS = 10


def reserve_order(path, account, minute):
    day=minute//DAY*DAY
    with closing(sqlite3.connect(path,timeout=2)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS scalp_attempts (
            login INTEGER, server TEXT, minute INTEGER, PRIMARY KEY(login,server,minute))""")
        db.execute('BEGIN IMMEDIATE')
        count=db.execute("""SELECT COUNT(*) FROM scalp_attempts
            WHERE login=? AND server=? AND minute>=? AND minute<?""",(*account,day,day+DAY)).fetchone()[0]
        if count>=DAILY_LIMIT:
            raise RuntimeError('The daily Scalp order-attempt cap is reached.')
        if not db.execute('INSERT OR IGNORE INTO scalp_attempts VALUES (?,?,?)',(*account,minute)).rowcount:
            raise RuntimeError('An order attempt for this M1 candle already exists.')


def run_order(adapter,status,control,report,risk,path,record,now=None):
    clock=time.time if now is None else lambda:now
    at=clock()
    account=status['account'],status['server']
    mode=control.get('mode')
    strategy=control.get('strategy')
    if (mode not in ('demo','live') or mode!=status.get('order_mode')
            or control.get('account')!=account or strategy not in STRATEGIES
            or (strategy==SWEEP and mode!='demo')
            or not status.get('connected') or not status.get('trade_allowed')):
        return 'Scalp broker orders are disarmed for the connected account.'
    if (report.get('stale') or not -1<=at-report.get('sampled_at',0)<=3
            or (report.get('account'),report.get('server'))!=account):
        return 'Waiting for a fresh quote snapshot from the armed MT5 account.'
    scalp=report.get('scalp') or {}
    if control.get('pause_weak'):
        review=(scalp.get('review') or {}).get('orders') or {}
        stats=review.get('variants',{}).get(strategy)
        if review.get('as_of')!=int(at)//DAY*DAY or not stats:
            return 'Waiting for today’s Scalp review.'
        if stats['weak']:
            return 'New entries paused. The last 10 observed days lost at least 2R under stress.'
    plan=(scalp.get('order_plans') or {}).get(strategy)
    if not plan or not 0<=at-(plan['time']+60)<ENTRY_SECONDS or plan['time']<control['armed_at']:
        return 'Waiting for the next eligible closed M1 setup.'
    minute=plan['time']+60
    if control.get('evaluated')==minute:
        return None
    quote=report.get('quotes',{}).get('XAUUSDm')
    if not quote or not max(minute,at-3) <= quote.get('time_msc',0)/1000 <= at+1:
        return 'Waiting for a fresh gold tick after the M1 close.'
    entry=quote['ask'] if plan['direction']==1 else quote['bid']
    reason=entry_block(plan,entry,quote['ask']-quote['bid'])
    if reason:
        return reason
    control['evaluated']=minute
    detail=dict(engine='scalp',symbol='XAUUSDm',account=account[0],server=account[1],
                bar=plan['time'],strategy_name=STRATEGIES[strategy],mode=mode)

    def reserve(request):
        if not 0<=clock()-minute<ENTRY_SECONDS:
            raise RuntimeError('Scalp entry expired during broker validation.')
        reserve_order(path,account,minute)
        record('order_intent',{**detail,'request':request})
        if not 0<=clock()-minute<ENTRY_SECONDS:
            raise RuntimeError('Scalp entry expired before submission.')

    try:
        order=adapter.execute(plan['direction'],plan['atr'],risk['risk_percent'],
                              risk['daily_limit'],risk['max_lots'],MAGIC,dry_run=False,
                              plan=plan,expected_account=account,before_submit=reserve,
                              order_mode=mode)
    except Exception as exc:
        record('blocked',{**detail,'reason':str(exc)})
        return str(exc)
    record('order',{**detail,**order})
    return f"{mode.capitalize()} MT5 order acknowledged by broker."
