"""Compare setups on closed M15 candles with H1 and H4 context."""
from bisect import bisect_right
from market_sessions import session_totals
from swing_structure import track_swings
from collections import defaultdict
from chart_ideas import discover
from btc_pullback import evaluate as evaluate_btc_pullback
from personal_strategy import evaluate as evaluate_personal
from collections import namedtuple
from math import isfinite
from statistics import median
from core import inspect, validated
from outcome_model import trade_outcome, learn_setups, EXTRA_COST_R
from patterns import wilson_interval,required_rate

Candle = namedtuple('Candle', 'time open high low close spread')
RETEST = 'Breakout retest'
SETUPS = ('Range breakout', 'Liquidity sweep', RETEST)
LOOKBACK = 20
M15 = 900


def market_reaction(candles):
    window = candles[-21:]
    if len(window) < 21 or any(b.time-a.time != M15 for a,b in zip(window,window[1:])):
        return None
    previous, current = window[:-1], window[-1]
    typical_range = median(b.high-b.low for b in previous)
    typical_spread = median(b.spread for b in previous)
    upper = max(b.high for b in previous)
    lower = min(b.low for b in previous)
    if current.close > upper:
        action = 'Closed above the prior range'
    elif current.close < lower:
        action = 'Closed below the prior range'
    elif current.high > upper and current.low < lower:
        action = 'Crossed both edges and closed back inside'
    elif current.high > upper or current.low < lower:
        action = 'Crossed a range edge and closed back inside'
    else:
        action = 'Stayed inside the prior range'
    return dict(action=action, range_ratio=(current.high-current.low)/typical_range if typical_range>0 else None,
                spread_ratio=current.spread/typical_spread if typical_spread>0 else None)


def signal(history, bar, strategy):
    high = max(c.high for c in history)
    low = min(c.low for c in history)
    atr = sum(max(c.high-c.low, abs(c.high-p.close), abs(c.low-p.close))
              for p, c in zip(history, history[1:])) / (LOOKBACK-1)
    if atr <= 0:
        return {'side': 'WAIT', 'why': 'Price range is too small.'}
    if strategy == SETUPS[0]:
        side = 1 if bar.close > high else -1 if bar.close < low else 0
        why = 'M15 closed beyond the previous 20-bar range.'
    elif strategy == SETUPS[1]:
        bullish = bar.low < low < bar.close
        bearish = bar.high > high > bar.close
        side = int(bullish)-int(bearish)
        why = 'M15 swept a range boundary and closed back through it.'
    else:
        raise ValueError('Use the chronological retest detector for multi-bar setups.')
    if not side:
        return {'side': 'WAIT', 'why': 'No qualifying setup at the last M15 close.'}
    width=max(bar.high-bar.low,1e-12)
    if strategy == SETUPS[0]:
        boundary=high if side>0 else low
        rejection=(bar.high-bar.close if side>0 else bar.close-bar.low)/width
        if (side*(bar.close-boundary)<.1*atr or side*(bar.close-bar.open)<.35*width
                or rejection>.3):
            return {'side':'WAIT','rejection':'entry_filter','why':'Breakout rejected: shallow break, weak candle body or long rejection wick.'}
    else:
        boundary=low if side>0 else high
        if side*(bar.close-boundary)<.15*atr or side*(bar.close-(bar.high+bar.low)/2)<=0:
            return {'side':'WAIT','rejection':'entry_filter','why':'Sweep rejected: insufficient reclaim or weak closing location.'}
    plan = entry_plan(bar, side, atr, why)
    if strategy == SETUPS[0]:
        plan['boundary'] = boundary
    return plan


def entry_plan(bar, side, atr, why):
    stop = (min(bar.low, bar.close-atr) if side > 0 else max(bar.high, bar.close+atr))
    risk = abs(bar.close-stop)
    return {'side': 'BUY' if side > 0 else 'SELL', 'why': why, 'direction': side,
            'time':bar.time,'atr':atr,
            'zone': [bar.close-.15*atr, bar.close+.15*atr], 'stop': stop,
            'target': bar.close+side*2*risk}


def retest_signals(candles, breakouts):
    """Track a frozen range edge until its first return, expiry or invalidation."""
    pending = None
    for index, breakout in enumerate(breakouts, LOOKBACK):
        bar = candles[index]
        setup = {'side': 'WAIT', 'why': 'Waiting for a confirmed range break and its first retest.'}
        if pending:
            age = index - pending['index']
            side, level, atr = pending['side'], pending['level'], pending['atr']
            if age > 8 or bar.time - candles[index-1].time != M15:
                pending = None
            else:
                extreme = bar.low if side > 0 else bar.high
                touch = side * (extreme - level) / atr
                reclaim = side * (bar.close - level) / atr
                if touch <= .15:
                    strong_close = (side * (bar.close - bar.open) > 0 and
                                    side * (bar.close - (bar.high + bar.low)/2) > 0)
                    if touch >= -.35 and reclaim >= .15 and strong_close:
                        why = 'First retest of the broken 20-bar range held and M15 closed back away from the level.'
                        setup = entry_plan(bar, side, atr, why)
                        setup['retest'] = dict(level=level, breakout_time=candles[pending['index']].time,
                                               age=age, touch_atr=touch, reclaim_atr=reclaim,
                                               impulse_atr=pending['impulse'], efficiency=pending['efficiency'])
                    else:
                        setup = dict(side='WAIT', rejection='entry_filter',
                                     why='First retest failed the penetration, reclaim or closing-strength check.')
                    pending = None
                else:
                    setup['why'] = 'Range break confirmed. Waiting for price to revisit the broken level.'
        new_side = breakout.get('direction')
        if new_side and (pending is None or new_side != pending['side']):
            history = candles[index-LOOKBACK:index]
            if bar.time - history[0].time == M15*LOOKBACK and 'boundary' in breakout:
                travel = sum(abs(b.close-a.close) for a,b in zip(history, history[1:]))
                level, atr = breakout['boundary'], breakout['atr']
                impulse = new_side*(bar.close-level)/atr
                if impulse > .15:
                    pending = dict(index=index, side=new_side, level=level, atr=atr, impulse=impulse,
                                   efficiency=abs(history[-1].close-history[0].close)/travel if travel else 0.)
        yield setup


def replay(candles, signals, start, end, extra_cost_r=EXTRA_COST_R, retest_regimes=False, sessions=False):
    results = []
    opportunities, session_trades = [], []
    target_hits=0
    regimes = {key: dict(trades=0, target_hits=0, net_r=0.) for key in ('choppy','directional')}
    next_signal = start
    for i in range(max(start, LOOKBACK), end-1):
        setup = signals[i-LOOKBACK]
        if 'direction' not in setup:
            continue
        if sessions:
            opportunities.append(candles[i].time+900)
        if i < next_signal:
            continue
        outcome = trade_outcome(candles, i, setup, end, extra_cost_r)
        if outcome:
            results.append(outcome['net_r'])
            if sessions:
                session_trades.append((candles[i+1].time,outcome['net_r']))
            target_hits+=outcome['target_first']
            if retest_regimes:
                key = 'choppy' if setup['retest']['efficiency'] <= .25 else 'directional'
                group = regimes[key]
                group['trades'] += 1
                group['target_hits'] += outcome['target_first']
                group['net_r'] += outcome['net_r']
            next_signal = outcome['exit_index']+1
    wins = [r for r in results if r > 0]
    losses = [r for r in results if r < 0]
    equity = peak = drawdown = 0
    for result in results:
        equity += result
        peak = max(peak, equity)
        drawdown = max(drawdown, peak-equity)
    n = len(results)
    return dict(**({'regimes': regimes} if retest_regimes else {}),
                **({'sessions':session_totals(opportunities,session_trades)} if sessions else {}),
                trades=n, target_hits=target_hits, target_rate=target_hits/n if n else None,
                target_interval=wilson_interval(target_hits,n),
                wins=len(wins), losses=len(losses), flat=n-len(wins)-len(losses),
                win_rate=len(wins)/n if n else None, net_r=equity,
                expectancy_r=equity/n if n else None, max_drawdown_r=drawdown,
                profit_factor=sum(wins)/-sum(losses) if losses else None)


def structure_context(candles, period, decision_times):
    """Align each decision to the last fully closed higher timeframe bar."""
    ends = [bar.time+period for bar in candles]
    swings = track_swings(candles)
    context = []
    for at in decision_times:
        count = bisect_right(ends, at)
        if count < 20 or at-ends[count-1] >= period:
            context.append(None)
        else:
            context.append(swings[count-1]['direction'])
    return context


def rejection_report(candles, candidates, setups, forecasts, start):
    """Exclusive first-block counts and hypothetical overlapping candidate outcomes."""
    groups={}
    failures={}
    for index in range(max(LOOKBACK,start),len(candles)):
        j=index-LOOKBACK
        candidate=candidates[j]
        if 'direction' not in candidate and not candidate.get('rejection'):
            continue
        if candidate.get('rejection'):
            reason='entry_filter'
        elif 'direction' not in setups[j]:
            reason='context'
        else:
            reason=forecasts[j].get('blocked_by') or 'qualified'
            for key,passed in forecasts[j].get('checks',{}).items():
                if not passed:
                    failures[key]=failures.get(key,0)+1
        group=groups.setdefault(reason,dict(setups=0,resolved=0,net_r=0.,target_hits=0))
        group['setups']+=1
        outcome=trade_outcome(candles,index,candidate,len(candles))
        if outcome:
            group['resolved']+=1
            group['net_r']+=outcome['net_r']
            group['target_hits']+=outcome['target_first']
    for group in groups.values():
        n=group['resolved']
        group['average_r']=group['net_r']/n if n else None
        group['target_rate']=group['target_hits']/n if n else None
    return dict(groups=groups,independent_failures=failures,
                candidates=sum(group['setups'] for group in groups.values()))


def analyze(candles, hourly, four_hourly, *, symbol=None, personal_test_time=None, personal_ledger=None):
    if len(hourly) < 20 or len(four_hourly) < 20:
        raise ValueError('Waiting for at least 20 closed candles on both H1 and H4.')
    common_start = max(hourly[19].time+3600, four_hourly[19].time+14400)
    candles = [bar for bar in candles if bar.time+M15 >= common_start]
    if len(candles) < 100 or any(c.spread < 0 or not all(map(isfinite, c[1:])) for c in candles):
        raise ValueError('At least 100 valid closed M15 candles with H1 and H4 coverage are required.')
    validated(candles)
    decisions = [bar.time+M15 for bar in candles[LOOKBACK:]]
    h1 = structure_context(hourly, 3600, decisions)
    h4 = structure_context(four_hourly, 14400, decisions)
    _, model = inspect(candles)
    split = len(candles)*3//4
    gold_opportunity = None
    strategies = []
    personal_candidates = defaultdict(list)
    prospective_candidates = []
    breakouts = [signal(candles[i-LOOKBACK:i], candles[i], SETUPS[0])
                 for i in range(LOOKBACK,len(candles))]
    for name in SETUPS:
        setups = []
        if name == RETEST:
            candidates = list(retest_signals(candles, breakouts))
        elif name == SETUPS[0]:
            candidates = breakouts
        else:
            candidates = [signal(candles[i-LOOKBACK:i], candles[i], name)
                          for i in range(LOOKBACK,len(candles))]
        for j, setup in enumerate(candidates):
            direction = setup.get('direction')
            if direction and (h1[j] != direction or h4[j] != direction):
                setup = {'side':'WAIT', 'why':'H1 and H4 structure do not both confirm the M15 setup.'}
            setups.append(setup)
        forecasts, outcome_model = learn_setups(candles, setups, LOOKBACK, retest=name == RETEST,symbol=symbol)
        signals = []
        for j, i in enumerate(range(LOOKBACK, len(candles))):
            setup = setups[j].copy()
            direction = setup.get('direction')
            forecast = forecasts[j]
            if direction is not None:
                personal_candidates[i].append((name, setup, forecast.get('probability')
                                               if forecast['qualified'] else None))
                if not forecast['qualified']:
                    setup = {'side': 'WAIT', 'why': setup['why']+' '+forecast['reason']}
                else:
                    setup['why'] += ' H1 and H4 agree. '+forecast['reason']
            setup['confidence'] = forecast.get('probability')
            setup['assessment'] = forecast
            if 'retest' in candidates[j]:
                setup['retest'] = candidates[j]['retest']
            signals.append(setup)
        if symbol=='XAUUSDm' and name==SETUPS[0] and setups[-1].get('direction'):
            gold_opportunity=dict(plan=setups[-1],candidate=forecasts[-1]['checks']['costs'],
                                  reference=forecasts[-1]['qualified'])
        latest = signals[-1]
        # Capture only the latest observed decision; never backfill a forward ledger.
        try:
            from regime_quality import classify
            raw=candidates[-1]
            side=raw.get('direction')
            candle=candles[-1]
            state,quality=classify(candles,len(candles)-1)
            prospective_candidates.append(dict(setup=name,plan=raw if side in (-1,1) else None,
                aligned=bool(side in (-1,1) and h1[-1]==side and h4[-1]==side),
                forecast_qualified=bool(side in (-1,1) and h1[-1]==side and h4[-1]==side and forecasts[-1]['qualified']),
                reason=latest.get('why',raw.get('why','No setup')),
                close=candle.close,regime=state,data_quality=quality,
                h1=h1[-1],h4=h4[-1],confidence=latest.get('confidence'),
                body_fraction=abs(candle.close-candle.open)/max(candle.high-candle.low,1e-12),
                range_atr=(candle.high-candle.low)/raw['atr'] if raw.get('atr',0)>0 else None))
        except Exception:
            # Observation metadata must not affect the existing trading analysis.
            pass
        strategies.append(dict(name=name, signal=latest,
                               diagnostics=rejection_report(candles,candidates,setups,forecasts,split),
                               outcome_model=outcome_model,
                               raw_holdout=replay(candles, setups, split, len(candles),
                                                  retest_regimes=name == RETEST, sessions=True),
                               cost_sensitivity=[dict(extra_cost_r=cost,
                                   **replay(candles, signals, split, len(candles),cost))
                                   for cost in (0., EXTRA_COST_R, .05)],
                               periods=[dict(first=candles[max(LOOKBACK,len(candles)*k//4)].time,
                                   last=candles[len(candles)*(k+1)//4-1].time,
                                   **replay(candles,signals,len(candles)*k//4,len(candles)*(k+1)//4))
                                   for k in range(4)],
                               history=replay(candles, signals, LOOKBACK, split),
                               holdout=replay(candles, signals, split, len(candles),sessions=True)))
    start = split if personal_test_time is None else next(
        i for i, bar in enumerate(candles) if bar.time+M15 >= personal_test_time)
    personal, trades = evaluate_personal(candles, personal_candidates, start)
    # Research failure must not interrupt the existing strategy and broker controls.
    try:
        from personal_v2 import evaluate as evaluate_personal_v2
        personal['v2_shadow'] = evaluate_personal_v2(candles, personal_candidates, start)
    except Exception as error:
        personal['v2_shadow'] = {'error': type(error).__name__ + ': ' + str(error)}
    try:
        from personal_v21 import evaluate as evaluate_personal_v21
        personal['v21_shadow'] = evaluate_personal_v21(candles, personal_candidates, start)
    except Exception as error:
        personal['v21_shadow'] = {'error': type(error).__name__ + ': ' + str(error)}
    try:
        from movement_research import evaluate as evaluate_movement
        personal['movement_shadow'] = evaluate_movement(candles, personal_candidates, start)
    except Exception as error:
        personal['movement_shadow'] = {'error': type(error).__name__ + ': ' + str(error)}
    try:
        from entry_research import evaluate as evaluate_entries
        personal['entry_shadow'] = {str(fee):evaluate_entries(candles,personal_candidates,start,fee)
                                    for fee in (0.,5.,10.)}
    except Exception as error:
        personal['entry_shadow'] = {'error': type(error).__name__ + ': ' + str(error)}
    try:
        from market_risk import evaluate as evaluate_risk
        if symbol in ('XAUUSDm','BTCUSDm'):
            market='gold' if symbol=='XAUUSDm' else 'btc'
            personal['risk_shadow']={str(fee):evaluate_risk(candles,personal_candidates,start,market,fee)
                                     for fee in (0.,5.,10.)}
    except Exception as error:
        personal['risk_shadow']={'error':type(error).__name__+': '+str(error)}
    try:
        from session_lifecycle import evaluate as evaluate_lifecycle
        if symbol in ('XAUUSDm','BTCUSDm'):
            market='gold' if symbol=='XAUUSDm' else 'btc'
            personal['lifecycle_shadow']={str(fee):evaluate_lifecycle(candles,personal_candidates,market,fee)
                                         for fee in (0.,5.,10.)}
    except Exception as error:
        personal['lifecycle_shadow']={'error':type(error).__name__+': '+str(error)}
    if personal_ledger is not None:
        personal_ledger.update(trades)
    return dict(prospective_candidates=prospective_candidates,gold_opportunity=gold_opportunity,swing_structure={frame:track_swings(bars)[-1] for frame,bars in [('H1',hourly),('H4',four_hourly)]},structure_version='confirmed-swings-v1',chart_study=discover(candles,split),btc_pullback=evaluate_btc_pullback(candles,candles[start].time+900) if symbol=="BTCUSDm" else None,match_threshold=required_rate(symbol, ((strategies[0].get('outcome_model') or {}).get('target_hits',0)+1)/(((strategies[0].get('outcome_model') or {}).get('resolved',0)+2) if strategies else 2)),personal=personal, first=candles[0].time, last=candles[-1].time, split=candles[split].time,
                candles=len(candles), strategies=strategies, model=model, reaction=market_reaction(candles),
                context={'H4': h4[-1], 'H1': h1[-1]},
                coverage={name: {'count': len(bars), 'first': bars[0].time if bars else None}
                          for name, bars in [('H4', four_hourly), ('H1', hourly), ('M15', candles)]})

