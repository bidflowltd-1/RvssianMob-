"""Closed-candle M3/M5 Fibonacci scalps with M2/M1 confirmation."""
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from statistics import mean
from market_sessions import session_totals

from outcome_model import trade_outcome
from personal_strategy import summary
from swing_structure import track_swings

DAY = 86400
HOLD = 12
TARGET_WIN_RATE = .57
STRATEGIES = {'fib-balanced': ('Balanced Fib', .50, .786),
              'fib-deep': ('Deep Fib', .618, .786)}
COMPRESSION = 'compression-retest'
DAILY_LIMIT = 5
# Compression setups are rare, so the 12-trade / 57% daily rule almost never
# selects them. Allow the variant when its own recent sample is profitable.
COMPRESSION_MIN_TRADES = 4


@dataclass(frozen=True)
class Candle:
    time: int
    open: float
    high: float
    low: float
    close: float
    spread: float


def aggregate(bars, minutes):
    period = 60 * minutes
    groups = defaultdict(list)
    for bar in bars:
        groups[bar.time // period * period].append(bar)
    return [Candle(t, rows[0].open, max(b.high for b in rows), min(b.low for b in rows),
                   rows[-1].close, rows[0].spread)
            for t, rows in groups.items() if len(rows)==minutes and rows[0].time==t
            and rows[-1].time==t+period-60]


def plans(bars, latest_only=False, trace=None):
    m2, m3, m5 = [aggregate(bars, minutes) for minutes in (2,3,5)]
    m2_ends = [bar.time+120 for bar in m2]
    frames = [(track_swings(frame), [bar.time+period for bar in frame], period)
              for frame,period in ((m3,180),(m5,300))]
    first = max(20, len(bars)-1) if latest_only else 20
    for i in range(first, len(bars)):
        bar, previous = bars[i], bars[i-1]
        at = bar.time+60
        structures = []
        for readings, ends, period in frames:
            j = bisect_right(ends, at)-1
            if j >= 0 and at-ends[j] < period:
                structures.append(readings[j])
        if trace is not None and latest_only:
            trace['closed']=at
            trace['trends']=[s['direction'] for s in structures] if len(structures)==2 else []
            trace['wait']='Waiting for complete M3 and M5 swing history.'
        if len(structures)!=2:
            continue
        side = structures[0]['direction']
        if trace is not None:trace['wait']='M3 and M5 need matching swing directions.'
        if not side or structures[1]['direction']!=side:
            continue
        swing = structures[1]
        origin = swing['low'] if side==1 else swing['high']
        peak = swing['high'] if side==1 else swing['low']
        if trace is not None:trace.update(side=side,wait='Waiting for a new M5 swing in the trend direction within the last hour.')
        if origin['time']>=peak['time'] or at-peak['time']>3600:
            continue
        leg = side*(peak['price']-origin['price'])
        j = bisect_right(m2_ends, at)-1
        if trace is not None:trace['wait']='Waiting for continuous M1 and M2 candles.'
        if j<0 or at-m2_ends[j]>=120 or bar.time-previous.time!=60 or leg<=0:
            continue
        trigger = m2[j]
        level=previous.high if side==1 else previous.low
        confirms=side*(trigger.close-trigger.open)>0
        breaks=side*(bar.close-level)>0
        if trace is not None:
            trace.update(m2=confirms,m1=breaks,level=level,
                retrace=side*(peak['price']-(bar.low if side==1 else bar.high))/leg,
                wait='Waiting for an M2 candle in the trend direction.' if not confirms else
                     'M1 must close beyond the prior candle high.' if side==1 else 'M1 must close below the prior candle low.')
        if not confirms or not breaks:
            continue
        extreme = min(bar.low,trigger.low) if side==1 else max(bar.high,trigger.high)
        stop = extreme-side*bar.spread
        quote = bar.close+(bar.spread if side==1 else 0)
        risk = side*(quote-stop)
        if trace is not None:trace['wait']='Candle spread or stop distance failed.'
        if risk<=0 or bar.spread > .2*risk:
            continue
        excursion = (bar.low if side==1 else bar.high)
        retrace = side*(peak['price']-excursion)/leg
        previous_m2 = m2[j-3:j] if j>=3 else m2[:j]
        target_levels = [peak['price']]
        for resistance in [*previous_m2, *bars[i-6:i-1]]:
            level = resistance.high if side==1 else resistance.low
            if 1.25*risk <= side*(level-quote) <= side*(peak['price']-quote):
                target_levels.append(level)
        target = min(target_levels) if side==1 else max(target_levels)
        # The worst allowed fill must still have at least 1.25R of room.
        limit = (target+1.25*stop)/2.25
        if trace is not None:trace['wait']='Needs an intact swing and at least 1.25R to target.'
        if side*(limit-quote)<0 or side*(extreme-origin['price'])<=0:
            continue
        if trace is not None:trace.update(room=True,wait='Pullback outside the selected Fibonacci band.')
        near = quote-side*.15*risk
        far = quote+side*min(.10*risk,side*(limit-quote))
        for key,(_, shallow, deep) in STRATEGIES.items():
            if shallow<=retrace<=deep:
                yield i,key,dict(direction=side, stop=stop,target=target,zone=sorted((near,far)),
                                 time=bar.time, retracement=retrace)


def compression_plans(bars, latest_only=False, trace=None):
    """Wait for a compressed range to break, then require its first retest."""
    m2,m3,m5 = [aggregate(bars,m) for m in (2,3,5)]
    m2_ends = [b.time+120 for b in m2]
    frames = [(track_swings(frame),[b.time+period for b in frame],period)
              for frame,period in ((m3,180),(m5,300))]
    pending = None
    first = max(20,len(bars)-7) if latest_only else 20
    for i in range(first,len(bars)):
        bar,previous = bars[i],bars[i-1]
        at = bar.time+60
        trends = []
        for swings,ends,period in frames:
            j=bisect_right(ends,at)-1
            if j>=0 and at-ends[j]<period:
                trends.append(swings[j]['direction'])
        history = bars[i-20:i]
        if trace is not None and i==len(bars)-1:
            trace['compression']='Waiting for aligned swings and 20 consecutive M1 candles.'
        if len(trends)!=2 or not trends[0] or trends[0]!=trends[1] or bar.time-history[0].time!=1200:
            pending=None
            continue
        side=trends[0]
        ranges=[b.high-b.low for b in history]
        width=mean(ranges)
        if width<=0:
            continue
        edge=max(b.high for b in history) if side==1 else min(b.low for b in history)
        extreme=bar.low if side==1 else bar.high
        if trace is not None and i==len(bars)-1:
            trace['compression']='Waiting for a tight range and a breakout.'
        if pending:
            idx,old_side,level,normal=pending
            if trace is not None and i==len(bars)-1:
                trace['compression']='Waiting for the first retest and a confirmed M2 and M1 break.'
            penetration=side*(extreme-level)
            if side!=old_side or i-idx>5 or penetration<-.25*normal:
                pending=None
            elif penetration<=.10*normal:
                pending=None
                j=bisect_right(m2_ends,at)-1
                confirms=(j>=0 and at-m2_ends[j]<120
                          and side*(m2[j].close-m2[j].open)>0
                          and side*(bar.close-(previous.high if side==1 else previous.low))>0)
                if confirms and side*(bar.close-level)>=.10*normal:
                    entry=bar.close+(bar.spread if side==1 else 0)
                    stop=extreme-side*bar.spread
                    risk=side*(entry-stop)
                    if risk>0 and bar.spread<=.20*risk and (not latest_only or i==len(bars)-1):
                        yield i,COMPRESSION,dict(direction=side,stop=stop,target=entry+side*1.5*risk,
                            zone=sorted((entry-side*.15*risk,entry+side*.10*risk)),time=bar.time)
        if pending is None and mean(ranges[-5:])<.8*mean(ranges[:-5]) and side*(bar.close-edge)>=.15*width:
            pending=(i,side,edge,width)
            if trace is not None and i==len(bars)-1:trace['compression']='Breakout detected. Watching up to five candles for a retest.'


def all_plans(bars, latest_only=False, trace=None):
    from heapq import merge
    return merge(plans(bars,latest_only,trace), compression_plans(bars,latest_only,trace),key=lambda row:row[0])


def replay(bars, cost=.02, opportunities=None):
    ledger = {name: [] for name in (*STRATEGIES,COMPRESSION)}
    busy = dict.fromkeys(ledger,-1)
    for i,name,plan in all_plans(bars):
        if opportunities is not None:
            opportunities[name].append(bars[i].time+60)
        if i<=busy[name]:
            continue
        out = trade_outcome(bars,i,plan,len(bars),cost,period=60,max_hold=HOLD)
        if out:
            busy[name]=out['exit_index']
            ledger[name].append({'entry':bars[i+1].time,'closed':bars[out['exit_index']].time+60,
                                 'net_r':out['net_r']})
    return ledger


def daily_review(ledger, day, opportunities=None):
    reviews = {}
    for key, rows in ledger.items():
        sample = [r for r in rows if day-20*DAY <= r['closed'] < day]
        values = [r['net_r'] for r in sample]
        stats = summary(values)
        reviews[key] = dict(stats, meets_target=len(values)>=12 and stats['win_rate']>=TARGET_WIN_RATE
                            and stats['net_r']>0)
        if opportunities is not None:
            reviews[key]['sessions']=session_totals(
                [t for t in opportunities[key] if day-20*DAY<=t<day],
                [(r['entry'],r['net_r']) for r in sample])
    qualified = [key for key, review in reviews.items() if review['meets_target']]
    preferred = max(qualified,key=lambda key:reviews[key]['mean_r']) if qualified else None
    allowed = [preferred] if preferred else []
    compression = reviews.get(COMPRESSION) or {}
    if (compression.get('trades', 0) >= COMPRESSION_MIN_TRADES and compression.get('net_r', 0) > 0
            and COMPRESSION not in allowed):
        allowed.append(COMPRESSION)
        reviews[COMPRESSION] = dict(compression, overlay=True)
    return dict(as_of=day, preferred=preferred, allowed=allowed, variants=reviews)


def allowed_variants(review):
    """Daily-review variants that may submit. Falls back to the old preferred key."""
    review = review or {}
    allowed = review.get('allowed')
    if isinstance(allowed, list):
        return [key for key in allowed if key]
    preferred = review.get('preferred')
    return [preferred] if preferred else []
