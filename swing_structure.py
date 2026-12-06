"""Confirmed radius-two swings, evaluated using closed candles only."""
from core import validated


def track_swings(bars):
    validated(bars)
    highs, lows = [], []
    direction = 0
    snapshots = []
    for i, bar in enumerate(bars):
        confirmed = []
        changed = False
        if i >= 4:
            center = i-2
            pivot = bars[center]
            window = [bars[j] for j in range(i-4, i+1) if j != center]
            for kind, value, previous, qualifies in (
                ('high', pivot.high, highs, all(pivot.high > b.high for b in window)),
                ('low', pivot.low, lows, all(pivot.low < b.low for b in window))):
                if not qualifies:
                    continue
                label = None
                if previous:
                    old = previous[-1]['price']
                    if kind == 'high':
                        label = 'HH' if value > old else 'LH' if value < old else 'EQH'
                    else:
                        label = 'HL' if value > old else 'LL' if value < old else 'EQL'
                swing = dict(kind=kind, label=label, price=value, time=pivot.time,
                             confirmed_at=bar.time)
                previous.append(swing)
                confirmed.append(swing)
                changed = True
        high = highs[-1] if highs else None
        low = lows[-1] if lows else None
        if changed:
            labels = (high['label'] if high else None, low['label'] if low else None)
            direction = 1 if labels == ('HH', 'HL') else -1 if labels == ('LH', 'LL') else 0
        broken = None
        if direction == 1 and bar.close < low['price']:
            direction = 0
            broken = 'Bullish structure invalidated by a close below the confirmed higher low.'
        elif direction == -1 and bar.close > high['price']:
            direction = 0
            broken = 'Bearish structure invalidated by a close above the confirmed lower high.'
        snapshots.append(dict(time=bar.time, direction=direction, high=high, low=low,
                              confirmed=confirmed, invalidation=broken))
    return snapshots
