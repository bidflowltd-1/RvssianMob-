"""Discover one adverse three-candle sequence per market on completed bars."""
from collections import defaultdict


def shape(bar):
    width = bar.high - bar.low
    if width <= 0 or abs(bar.close - bar.open) <= width / 3:
        return 'N'
    return 'U' if bar.close > bar.open else 'D'


def discover(bars, split):
    shapes = ''.join(map(shape, bars))
    current = shapes[-3:]
    def sample(start, end):
        groups = defaultdict(list)
        last = {}
        for i in range(max(2, start + 2), end - 1):
            if bars[i+1].time - bars[i-2].time != 2700 or bars[i].close <= 0:
                continue
            key = shapes[i-2:i+1]
            if i - last.get(key, -4) < 4:
                continue
            last[key] = i
            groups[key].append(10000 * (bars[i+1].close - bars[i].close) / bars[i].close)
        return groups

    training = sample(0, split)
    eligible = [key for key, moves in training.items() if len(moves) >= 100]
    result = dict(current=current if bars[-1].time-bars[-3].time==1800 else None, idea=None)
    if not eligible:
        return result
    key = max(sorted(eligible), key=lambda k: abs(sum(training[k])/len(training[k])))
    mean = sum(training[key])/len(training[key])
    test = sample(split, len(bars)).get(key, [])
    confirmed = len(test) >= 40 and mean * sum(test) > 0
    result['idea'] = dict(motif=key, side='BUY' if mean < 0 else 'SELL',
                          training=len(training[key]), validation=len(test),
                          train_bp=mean, test_bp=sum(test)/len(test) if test else None,
                          confirmed=confirmed)
    return result
