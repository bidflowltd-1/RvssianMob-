"""Match normalized eight-candle shapes against resolved historical setups."""
from collections import OrderedDict
from math import sqrt

WINDOW = 8
MIN_MATCHES = 20
# Previous fixed cutoffs (70% gold / 55% BTC) sat far above the warmup
# target-before-stop rate of about 25% and rejected every aligned setup.
TARGET_RATE = .70


def required_rate(symbol, baseline=None):
    """Require similar patterns to beat the causal baseline, not a fixed 70%."""
    if baseline is None:
        return .55 if symbol == 'BTCUSDm' else TARGET_RATE
    return max(0.0, min(1.0, float(baseline)))

MAX_DISTANCE = .6


def candle_shape(candles, index, direction):
    window = candles[index-WINDOW+1:index+1]
    if len(window) != WINDOW:
        raise ValueError('Eight candles are required for a pattern.')
    scale = sum(bar.high-bar.low for bar in window)/WINDOW
    scale = max(scale, 1e-12)
    anchor = window[-1].close
    shape = []
    for bar in window:
        o,h,l,c = [direction*(price-anchor)/scale
                   for price in (bar.open,bar.high,bar.low,bar.close)]
        shape.extend((o,max(h,l),min(h,l),c))
    return tuple(shape)


def wilson_interval(wins, total):
    if not total:
        return None
    z = 1.96
    rate = wins/total
    denominator = 1+z*z/total
    center = (rate+z*z/(2*total))/denominator
    margin = z*sqrt(rate*(1-rate)/total+z*z/(4*total*total))/denominator
    return [max(0,center-margin),min(1,center+margin)]


class PatternMemory:
    def __init__(self):
        self.rows = OrderedDict()
        self.buckets = {}

    @staticmethod
    def key(shape):
        return round(shape[3]/2), round(shape[15]/2)

    def add(self, index, shape, outcome, at):
        key = self.key(shape)
        row = dict(index=index, shape=shape, outcome=outcome, time=at, key=key)
        self.rows[index] = row
        self.buckets.setdefault(key,{})[index] = row
        if len(self.rows) > 4096:
            _,old = self.rows.popitem(last=False)
            bucket = self.buckets[old['key']]
            del bucket[old['index']]
            if not bucket:
                del self.buckets[old['key']]

    def search(self, shape, before, threshold=TARGET_RATE):
        a,b = self.key(shape)
        candidates = []
        for x in range(a-1,a+2):
            for y in range(b-1,b+2):
                candidates.extend(self.buckets.get((x,y),{}).values())
        # Bound search cost while keeping the most recent candidate outcomes.
        candidates = sorted(candidates,key=lambda row:row['index'],reverse=True)[:512]
        distances = []
        for row in candidates:
            if row['outcome']['exit_index'] >= before-WINDOW:
                continue
            distance = sqrt(sum((a-b)**2 for a,b in zip(shape,row['shape']))/len(shape))
            if distance <= MAX_DISTANCE:
                distances.append((distance,row['index'],row))
        matches = []
        intervals = []
        for distance,_,row in sorted(distances,key=lambda item:(item[0],item[1])):
            left,right = row['index']-WINDOW+1,row['outcome']['exit_index']
            if any(left<=end and right>=start for start,end in intervals):
                continue
            intervals.append((left,right))
            matches.append((distance,row))
            if len(matches) == 30:
                break
        wins = sum(row['outcome']['target_first'] for _,row in matches)
        count = len(matches)
        rate = wins/count if count else None
        average = sum(row['outcome']['net_r'] for _,row in matches)/count if count else None
        qualified = count>=MIN_MATCHES and rate>=threshold and average>0
        reason = f'Historical candle matches meet the {threshold:.0%} target-hit filter.'
        if count < MIN_MATCHES:
            reason = f'Only {count} independent similar patterns; at least {MIN_MATCHES} are required.'
        elif rate < threshold:
            reason = f'Similar historical patterns fall below the {threshold:.0%} baseline target-hit filter.'
        elif average <= 0:
            reason = 'Similar historical patterns have non-positive average net return.'
        return dict(qualified=qualified,reason=reason,matches=count,target_hits=wins,
                    target_rate=rate,interval=wilson_interval(wins,count),mean_r=average,
                    shape=shape,examples=[dict(time=row['time'],distance=distance,
                        shape=row['shape'],outcome=row['outcome']['reason'],
                        net_r=row['outcome']['net_r']) for distance,row in matches[:3]])
