"""Compare setups on closed M15 candles with H1 and H4 context."""
from bisect import bisect_right
from collections import namedtuple
from math import isfinite
from time import time
from core import inspect, validated

Candle = namedtuple('Candle', 'time open high low close spread')
SETUPS = ('Range breakout', 'Liquidity sweep')
LOOKBACK = 20
MAX_HOLD = 24
M15 = 900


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
    else:
        bullish = bar.low < low < bar.close
        bearish = bar.high > high > bar.close
        side = int(bullish)-int(bearish)
        why = 'M15 swept a range boundary and closed back through it.'
    if not side:
        return {'side': 'WAIT', 'why': 'No qualifying setup at the last M15 close.'}
    stop = (min(bar.low, bar.close-atr) if side > 0 else max(bar.high, bar.close+atr))
    risk = abs(bar.close-stop)
    return {'side': 'BUY' if side > 0 else 'SELL', 'why': why, 'direction': side,
            'zone': [bar.close-.15*atr, bar.close+.15*atr], 'stop': stop,
            'target': bar.close+side*2*risk}


def replay(candles, signals, start, end):
    results = []
    next_signal = start
    for i in range(max(start, LOOKBACK), end-1):
        setup = signals[i-LOOKBACK]
        if i < next_signal or 'direction' not in setup:
            continue
        first = candles[i+1]
        if first.time-candles[i].time != M15:
            continue
        side, stop, target = (setup[k] for k in ('direction', 'stop', 'target'))
        entry = first.open + (first.spread if side > 0 else 0)
        if not setup['zone'][0] <= entry <= setup['zone'][1]:
            continue
        risk = side*(entry-stop)
        if risk <= 0 or side*(target-entry) <= 0:
            continue
        deadline = i+MAX_HOLD
        if deadline >= end:
            break
        for j in range(i+1, deadline+1):
            bar = candles[j]
            offset = bar.spread if side < 0 else 0
            opened = bar.open+offset
            adverse = (bar.low if side > 0 else bar.high)+offset
            favorable = (bar.high if side > 0 else bar.low)+offset
            if side*(opened-stop) <= 0:
                exit_price = opened
            elif side*(adverse-stop) <= 0:
                exit_price = stop
            elif side*(favorable-target) >= 0:
                exit_price = target
            elif j == deadline:
                exit_price = bar.close+offset
            else:
                continue
            results.append(side*(exit_price-entry)/risk)
            next_signal = j+1
            break
    wins = [r for r in results if r > 0]
    losses = [r for r in results if r < 0]
    equity = peak = drawdown = 0
    for result in results:
        equity += result
        peak = max(peak, equity)
        drawdown = max(drawdown, peak-equity)
    n = len(results)
    return dict(trades=n, wins=len(wins), losses=len(losses), flat=n-len(wins)-len(losses),
                win_rate=len(wins)/n if n else None, net_r=equity,
                expectancy_r=equity/n if n else None, max_drawdown_r=drawdown,
                profit_factor=sum(wins)/-sum(losses) if losses else None)


def structure_context(candles, period, decision_times):
    """Align each decision to the last fully closed higher timeframe bar."""
    ends = [bar.time+period for bar in candles]
    readings, _ = inspect(candles)
    breaks = [event for event in readings if event.event in ('BOS', 'CHoCH')]
    confirmed = [event.time+period for event in breaks]
    context = []
    for at in decision_times:
        count = bisect_right(ends, at)
        index = bisect_right(confirmed, at)-1
        if count < 20 or at-ends[count-1] >= period:
            context.append(None)
        elif index < 0:
            context.append(0)
        else:
            context.append(breaks[index].direction)
    return context


def analyze(candles, hourly, four_hourly):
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
    readings, model = inspect(candles)
    forecasts = {r.time: r for r in readings}
    split = len(candles)*3//4
    strategies = []
    for name in SETUPS:
        signals = []
        for j, i in enumerate(range(LOOKBACK, len(candles))):
            bar = candles[i]
            setup = signal(candles[i-LOOKBACK:i], bar, name)
            direction = setup.get('direction')
            forecast = forecasts.get(bar.time)
            confidence = None
            if forecast and forecast.probability is not None:
                confidence = forecast.probability if direction == 1 else 1-forecast.probability
            if direction is not None:
                reason = None
                if h1[j] != direction or h4[j] != direction:
                    reason = 'H1 and H4 structure do not both confirm the M15 setup.'
                elif (not forecast or confidence is None or forecast.sample_count < 150
                      or forecast.brier is None or forecast.brier >= forecast.baseline_brier):
                    reason = 'M15 model has not cleared its historical baseline.'
                elif confidence < .58:
                    reason = 'M15 model confidence for this direction is below 58%.'
                if reason:
                    setup = {'side': 'WAIT', 'why': setup['why']+' '+reason}
            setup['confidence'] = confidence if direction is not None else None
            signals.append(setup)
        latest = signals[-1]
        if not M15 <= time()-candles[-1].time < 2*M15:
            latest = {'side': 'WAIT', 'why': 'The last closed M15 candle is stale or the market is closed.'}
        strategies.append(dict(name=name, signal=latest,
                               history=replay(candles, signals, LOOKBACK, split),
                               holdout=replay(candles, signals, split, len(candles))))
    return dict(first=candles[0].time, last=candles[-1].time, split=candles[split].time,
                candles=len(candles), strategies=strategies, model=model,
                context={'H4': h4[-1], 'H1': h1[-1]},
                coverage={name: {'count': len(bars), 'first': bars[0].time if bars else None}
                          for name, bars in [('H4', four_hourly), ('H1', hourly), ('M15', candles)]})
