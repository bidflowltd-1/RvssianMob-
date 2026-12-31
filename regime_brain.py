"""Explainable gold regime classifier and causal net-return model.

The classifier labels trend vs range and high vs low volatility from closed
M15 bars. The model predicts expected net R after costs. It may gate trades
only after a frozen walk-forward comparison beats the unfiltered baseline;
otherwise it stays in shadow mode.
"""
from __future__ import annotations

import csv
import math
from datetime import datetime, timezone
from pathlib import Path

from market_sessions import session
from regime_quality import classify as quality_classify

ROOT = Path(__file__).resolve().parent
FEATURE_NAMES = (
    'intercept', 'trend', 'range', 'high_vol', 'efficiency', 'adx',
    'atr_percentile', 'session_london', 'session_ny', 'session_overlap',
    'h1_distance_atr', 'h4_distance_atr', 'dollar_change', 'real_yield_change',
)
MIN_TRAIN = 40
RIDGE = 1.0
SHADOW_DEFAULT = True


def _true_range(bar, previous):
    if previous is None:
        return bar.high - bar.low
    return max(bar.high - bar.low, abs(bar.high - previous.close), abs(bar.low - previous.close))


def atr_at(candles, index, period=14):
    if index < period:
        return None
    total = 0.0
    for i in range(index - period + 1, index + 1):
        total += _true_range(candles[i], candles[i - 1] if i else None)
    return total / period


def efficiency_ratio(candles, index, period=20):
    if index < period:
        return 0.0
    closes = [candles[i].close for i in range(index - period, index + 1)]
    travel = sum(abs(b - a) for a, b in zip(closes, closes[1:]))
    move = closes[-1] - closes[0]
    return abs(move) / travel if travel else 0.0


def adx_at(candles, index, period=14):
    if index < period * 2:
        return 0.0
    plus_dm = minus_dm = tr_sum = 0.0
    dx_values = []
    start = index - period * 2 + 1
    prev_plus = prev_minus = prev_tr = None
    for i in range(start, index + 1):
        up = candles[i].high - candles[i - 1].high
        down = candles[i - 1].low - candles[i].low
        pdm = up if up > down and up > 0 else 0.0
        mdm = down if down > up and down > 0 else 0.0
        tr = _true_range(candles[i], candles[i - 1])
        if prev_plus is None:
            plus_dm, minus_dm, tr_sum = pdm, mdm, tr
            count = 1
            if i >= start + period - 1:
                prev_plus, prev_minus, prev_tr = plus_dm, minus_dm, tr_sum
        else:
            prev_plus = prev_plus - prev_plus / period + pdm
            prev_minus = prev_minus - prev_minus / period + mdm
            prev_tr = prev_tr - prev_tr / period + tr
            if prev_tr <= 0:
                dx_values.append(0.0)
                continue
            pdi = 100 * prev_plus / prev_tr
            mdi = 100 * prev_minus / prev_tr
            denom = pdi + mdi
            dx_values.append(0.0 if denom <= 0 else 100 * abs(pdi - mdi) / denom)
    if not dx_values:
        return 0.0
    window = dx_values[-period:]
    return sum(window) / len(window)


def atr_percentile(candles, index, lookback=96):
    current = atr_at(candles, index)
    if current is None:
        return 0.5
    start = max(14, index - lookback + 1)
    values = [atr_at(candles, i) for i in range(start, index + 1)]
    values = [value for value in values if value]
    if not values:
        return 0.5
    rank = sum(1 for value in values if value <= current)
    return rank / len(values)


def classify_regime(candles, index):
    """Trend vs range and high vs low volatility, using closed bars only."""
    quality, quality_reason = quality_classify(candles, index) if index < len(candles) else ('unknown', 'missing')
    if index < 40:
        return dict(trend='unknown', volatility='unknown', label='unknown',
                    efficiency=None, adx=None, atr_percentile=None,
                    quality=quality, quality_reason=quality_reason,
                    session=session(candles[index].time) if candles else None)
    efficiency = efficiency_ratio(candles, index)
    adx = adx_at(candles, index)
    percentile = atr_percentile(candles, index)
    trend = 'trend' if (adx >= 22 or efficiency >= 0.45 or quality in ('bullish', 'bearish')) else 'range'
    if quality in ('range', 'compression') and adx < 25:
        trend = 'range'
    volatility = 'high' if percentile >= 0.70 or quality == 'volatile' else 'low'
    label = f'{trend}_{volatility}_vol'
    return dict(trend=trend, volatility=volatility, label=label,
                efficiency=efficiency, adx=adx, atr_percentile=percentile,
                quality=quality, quality_reason=quality_reason,
                session=session(candles[index].time))


def load_fred(path):
    rows = []
    path = Path(path)
    if not path.exists():
        return rows
    with path.open(newline='', encoding='utf-8') as handle:
        reader = csv.DictReader(handle)
        value_key = [name for name in reader.fieldnames if name != 'observation_date'][0]
        for row in reader:
            raw = (row.get(value_key) or '').strip()
            if not raw:
                continue
            day = datetime.strptime(row['observation_date'], '%Y-%m-%d').replace(tzinfo=timezone.utc)
            rows.append((int(day.timestamp()), float(raw)))
    rows.sort()
    return rows


def lagged_change(series, stamp, lag_days=1):
    """Use the last observation strictly before the decision UTC date."""
    if not series:
        return 0.0
    cutoff = stamp - lag_days * 86400
    known = [item for item in series if item[0] <= cutoff]
    if len(known) < 6:
        return 0.0
    latest = known[-1][1]
    previous = known[-6][1]
    if previous == 0:
        return 0.0
    return (latest - previous) / abs(previous)


def structure_distance(candles, index, frames, period, atr):
    """Distance from close to the last closed higher-timeframe extreme, in ATR."""
    if not frames or not atr:
        return 0.0
    decision = candles[index].time + 900
    closed = [bar for bar in frames if bar.time + period <= decision]
    if len(closed) < 5:
        return 0.0
    window = closed[-20:]
    high = max(bar.high for bar in window)
    low = min(bar.low for bar in window)
    close = candles[index].close
    if close >= (high + low) / 2:
        return (high - close) / atr
    return (close - low) / atr


class MacroStore:
    def __init__(self, dollar=None, real_yield=None):
        self.dollar = dollar if dollar is not None else load_fred(ROOT / 'data' / 'fred_DTWEXBGS.csv')
        self.real_yield = real_yield if real_yield is not None else load_fred(ROOT / 'data' / 'fred_DFII10.csv')
        self.available = bool(self.dollar) and bool(self.real_yield)

    def features(self, stamp):
        if not self.available:
            return 0.0, 0.0
        return lagged_change(self.dollar, stamp), lagged_change(self.real_yield, stamp)


def feature_vector(candles, index, hourly=None, four_hourly=None, macro=None, side=1):
    regime = classify_regime(candles, index)
    atr = atr_at(candles, index) or 1e-9
    stamp = candles[index].time + 900
    sess = regime['session'] or ''
    dollar, real = (macro.features(stamp) if macro else (0.0, 0.0))
    values = [
        1.0,
        1.0 if regime['trend'] == 'trend' else 0.0,
        1.0 if regime['trend'] == 'range' else 0.0,
        1.0 if regime['volatility'] == 'high' else 0.0,
        float(regime['efficiency'] or 0.0),
        float(regime['adx'] or 0.0) / 50.0,
        float(regime['atr_percentile'] or 0.5),
        1.0 if sess == 'London morning' else 0.0,
        1.0 if sess == 'New York afternoon' else 0.0,
        1.0 if sess == 'London–New York overlap hours' else 0.0,
        side * structure_distance(candles, index, hourly, 3600, atr),
        side * structure_distance(candles, index, four_hourly, 14400, atr),
        side * dollar,  # gold shorts often like a stronger dollar; sign by side
        -side * real,
    ]
    return values, regime


def _solve(matrix, vector):
    n = len(vector)
    a = [row[:] + [vector[i]] for i, row in enumerate(matrix)]
    for i in range(n):
        pivot = max(range(i, n), key=lambda r: abs(a[r][i]))
        a[i], a[pivot] = a[pivot], a[i]
        if abs(a[i][i]) < 1e-12:
            a[i][i] = 1e-12
        scale = a[i][i]
        for j in range(i, n + 1):
            a[i][j] /= scale
        for r in range(n):
            if r == i:
                continue
            factor = a[r][i]
            for j in range(i, n + 1):
                a[r][j] -= factor * a[i][j]
    return [a[i][n] for i in range(n)]


class NetReturnModel:
    def __init__(self, ridge=RIDGE):
        self.ridge = ridge
        self.weights = [0.0] * len(FEATURE_NAMES)
        self.n = 0
        self.trained = False

    def fit(self, rows):
        if len(rows) < MIN_TRAIN:
            self.trained = False
            self.n = len(rows)
            return self
        p = len(FEATURE_NAMES)
        xtx = [[0.0] * p for _ in range(p)]
        xty = [0.0] * p
        for features, target in rows:
            for i in range(p):
                xty[i] += features[i] * target
                for j in range(p):
                    xtx[i][j] += features[i] * features[j]
        for i in range(1, p):
            xtx[i][i] += self.ridge
        self.weights = _solve(xtx, xty)
        self.n = len(rows)
        self.trained = True
        return self

    def predict(self, features):
        if not self.trained:
            return None
        return sum(weight * value for weight, value in zip(self.weights, features))

    def snapshot(self):
        return dict(trained=self.trained, n=self.n, ridge=self.ridge,
                    weights=dict(zip(FEATURE_NAMES, self.weights)))


def allow_trade(prediction, shadow=True, threshold=0.0):
    if shadow or prediction is None:
        return True
    return prediction > threshold
