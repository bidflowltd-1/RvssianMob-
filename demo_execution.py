"""Optional, session-only demo execution of existing admitted M1 signals."""
import time
from scalp import STRATEGIES, COMPRESSION, DAILY_LIMIT

MAGIC=526042
OPTIONS=(*STRATEGIES,COMPRESSION,'daily')

SYMBOLS=('XAUUSDm','BTCUSDm')


def route(broker,account,feed,variant,armed_at,state,save,log):
    """Try at most one eligible market. Alternate priority after a reservation."""
    identity=f'{account[1]}:{account[0]}'
    markets=(feed.get('scalp') or {}).get('markets',{})
    last=state.get('scalp_last_market',{}).get(identity)
    for symbol in (SYMBOLS[::-1] if last==SYMBOLS[0] else SYMBOLS):
        report=markets.get(symbol) or {}
        key=(report.get('review') or {}).get('preferred') if variant=='daily' else variant
        plan=report.get('signals',{}).get(key)
        if not plan or plan.get('symbol')!=symbol or plan.get('time',0)+60<=armed_at:
            continue
        if not plan['time']+60<=time.time()<plan['time']+120:
            continue
        result=run(broker.for_symbol(symbol),account,dict(feed,scalp=report),
                   variant,armed_at,state,save,log)
        return f'{symbol} · {result}'
    return 'Waiting for a fresh Gold or Bitcoin setup for the selected strategy.'


def run(adapter,account,feed,variant,armed_at,state,save,log):
    adapter.check_demo(account)
    if (feed.get('account'),feed.get('server'))!=account or feed.get('stale') or not -2<=time.time()-feed.get('sampled_at',0)<=3:
        return 'Waiting for a fresh feed from the selected account.'
    report=feed.get('scalp') or {}
    key=(report.get('review') or {}).get('preferred') if variant=='daily' else variant
    if not key:return 'Daily review has no qualified strategy.'
    plan=report.get('signals',{}).get(key)
    if not plan or key not in OPTIONS[:-1] or not 1<=report.get('daily_count',0)<=DAILY_LIMIT:
        return 'Waiting for a confirmed signal for the selected strategy.'
    if plan['time']+60<=armed_at:return 'Waiting for a new M1 close after arming.'
    identifier=f'{account[1]}:{account[0]}'
    seen=state.setdefault('demo_minutes',{})
    if seen.get(identifier,-1)>=plan['time']:return 'Already attempted this minute.'
    if adapter.symbol not in SYMBOLS or plan.get('symbol','XAUUSDm')!=adapter.symbol:
        raise RuntimeError('Scalp signal and broker symbol do not match.')
    if adapter.occupied():return 'Waiting for existing market exposure to clear.'
    def reserve(request):
        seen[identifier]=plan['time']
        state.setdefault('scalp_last_market',{})[identifier]=adapter.symbol
        save()
        log('scalp_demo_intent',dict(strategy=key,symbol=adapter.symbol,bar=plan['time'],request=request))
    result=adapter.execute(plan['direction'],abs(plan['entry']-plan['stop']),
        state['risk_percent'],state['daily_limit'],state['max_lots'],MAGIC,
        dry_run=False,plan=plan,expected_account=account,before_submit=reserve,scalp_demo=True)
    log('scalp_demo_result',dict(strategy=key,**result))
    return 'Demo order submitted.'
