"""Optional, session-only execution of existing admitted M1 signals."""
import time
from broker import ScalpQuoteWait, check_scalper
from scalp import STRATEGIES, COMPRESSION, DAILY_LIMIT, allowed_variants

MAGIC=526042
OPTIONS=(*STRATEGIES,COMPRESSION,'daily')

SYMBOLS=('XAUUSDm','BTCUSDm')


def route(broker,account,feed,variant,armed_at,state,save,log):
    """Try at most one eligible market. Alternate priority after a reservation."""
    identity=f'{account[1]}:{account[0]}'
    analysis=feed.get('scalp') or {}
    markets=analysis.get('markets',{})
    if not markets:return analysis.get('status') or 'Waiting for matching candle analysis.'
    if variant=='daily' and not any(allowed_variants((r.get('review') or {})) for r in markets.values()):
        return 'Daily review has no qualified strategy yet. Check each market below.'
    reason=None
    last=state.get('scalp_last_market',{}).get(identity)
    for symbol in (SYMBOLS[::-1] if last==SYMBOLS[0] else SYMBOLS):
        report=markets.get(symbol) or {}
        keys=allowed_variants(report.get('review')) if variant=='daily' else [variant]
        key=next((name for name in keys if report.get('signals',{}).get(name)), None)
        plan=report.get('signals',{}).get(key) if key else None
        if not plan or plan.get('symbol')!=symbol:continue
        if plan.get('time',0)+60<=armed_at:
            reason=f'{symbol} · Setup predates arming. Waiting for the next M1 close.'
            continue
        if not plan['time']+60<=time.time()<plan['time']+120:
            reason=f'{symbol} · Outside the one-minute entry window.'
            continue
        try:
            result=run(broker.for_symbol(symbol),account,dict(feed,scalp=report),
                       variant,armed_at,state,save,log)
        except ScalpQuoteWait as exc:
            reason=f'{symbol} · No order sent. {exc}'
            continue
        return f'{symbol} · {result}'
    if reason:return reason
    if analysis.get('daily_count',0)>=DAILY_LIMIT:return 'Daily signal limit reached. Resets at 00:00 UTC.'
    return 'No eligible order yet. See the checks for each market.'


def run(adapter,account,feed,variant,armed_at,state,save,log):
    real=check_scalper(adapter,account,True,'Scalp')
    if (feed.get('account'),feed.get('server'))!=account or feed.get('stale') or not -2<=time.time()-feed.get('sampled_at',0)<=3:
        return 'Waiting for a fresh feed from the selected account.'
    report=feed.get('scalp') or {}
    if variant=='daily':
        keys=allowed_variants(report.get('review'))
        key=next((name for name in keys if report.get('signals',{}).get(name)), keys[0] if keys else None)
    else:
        key=variant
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
    occupied=adapter.occupied(account) if getattr(adapter,'demo_cap',None) else adapter.occupied()
    if occupied:return 'Waiting for existing market exposure to clear.'
    def reserve(request):
        seen[identifier]=plan['time']
        state.setdefault('scalp_last_market',{})[identifier]=adapter.symbol
        state.setdefault('scalp_last_attempt',{})[identifier]=dict(symbol=adapter.symbol,variant=key,
            at=time.time(),bar=plan['time'],status='Reserved for broker checks. Submission unconfirmed.')
        save()
        log('scalp_demo_intent',dict(strategy=key,symbol=adapter.symbol,bar=plan['time'],request=request))
    result=adapter.execute(plan['direction'],abs(plan['entry']-plan['stop']),
        state['risk_percent'],state['daily_limit'],state['max_lots'],MAGIC,
        dry_run=False,plan=plan,expected_account=account,before_submit=reserve,scalp_demo=True,
        sizing_mode=state.get('sizing_mode','fixed'),fixed_lot=state.get('fixed_lot',0.01),
        enforce_percent_risk=bool(state.get('enforce_percent_risk',False)),
        enforce_account_open_risk_cap=bool(state.get('enforce_account_open_risk_cap',False)),
        enforce_equity_drawdown_breaker=bool(state.get('enforce_equity_drawdown_breaker',False)),
        max_loss_per_day_usd=state.get('max_loss_per_day_usd'),
        max_loss_per_batch_usd=state.get('max_loss_per_batch_usd'),
        day_loss_usd=float(state.get('day_loss_usd') or 0.0),
        batch_loss_usd=float(state.get('batch_loss_usd') or 0.0),
        **(dict(equity_drawdown_limit=state['equity_drawdown_limit'],
                equity_drawdown_disarm=state['equity_drawdown_disarm']) if real else {}))
    attempt=state.get('scalp_last_attempt',{}).get(identifier)
    if attempt:
        attempt.update(status='MT5 deal recorded.' if result.get('deal') else 'Order submitted. Fill unconfirmed.',
                       order=result.get('order'),deal=result.get('deal'))
        save()
    log('scalp_demo_result',dict(strategy=key,**result))
    return 'Real-money order submitted.' if real else 'Demo order submitted.'
