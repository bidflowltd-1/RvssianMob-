"""Compare fixed H1 setups using completed MT5 candles."""
from collections import namedtuple
from math import isfinite
from time import time

Candle = namedtuple('Candle', 'time open high low close spread')
SETUPS = ('Range breakout', 'Liquidity sweep')
LOOKBACK = 20
MAX_HOLD = 24


def signal(history, bar, strategy):
    high = max(c.high for c in history)
    low = min(c.low for c in history)
    atr = sum(max(c.high-c.low, abs(c.high-p.close), abs(c.low-p.close))
              for p, c in zip(history, history[1:])) / (LOOKBACK-1)
    if atr <= 0:
        return {'side': 'WAIT', 'why': 'Price range is too small.'}
    if strategy == SETUPS[0]:
        side = 1 if bar.close > high else -1 if bar.close < low else 0
        why = 'H1 closed beyond the previous 20-bar range.'
    else:
        bullish = bar.low < low < bar.close
        bearish = bar.high > high > bar.close
        side = int(bullish)-int(bearish)
        why = 'H1 swept a range boundary and closed back through it.'
    if not side:
        return {'side': 'WAIT', 'why': 'No qualifying setup at the last H1 close.'}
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
        if first.time-candles[i].time != 3600:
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


def analyze(candles):
    if len(candles) < 100 or any(c.spread < 0 or not all(map(isfinite, c[1:])) for c in candles):
        raise ValueError('At least 100 valid closed MT5 H1 candles are required.')
    split = len(candles)*3//4
    strategies = []
    for name in SETUPS:
        signals = [signal(candles[i-LOOKBACK:i], candles[i], name)
                   for i in range(LOOKBACK, len(candles))]
        latest = signals[-1]
        if not 3600 <= time()-candles[-1].time < 7200:
            latest = {'side': 'WAIT', 'why': 'The latest closed H1 candle is stale or the market is closed.'}
        strategies.append(dict(name=name, signal=latest,
                               history=replay(candles, signals, LOOKBACK, split),
                               holdout=replay(candles, signals, split, len(candles))))
    return dict(first=candles[0].time, last=candles[-1].time, split=candles[split].time,
                candles=len(candles), strategies=strategies)
