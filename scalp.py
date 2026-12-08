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


def plans(bars, latest_only=False):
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
        if len(structures)!=2:
            continue
        side = structures[0]['direction']
        if not side or structures[1]['direction']!=side:
            continue
        swing = structures[1]
        origin = swing['low'] if side==1 else swing['high']
        peak = swing['high'] if side==1 else swing['low']
        if origin['time']>=peak['time'] or at-peak['time']>3600:
            continue
        leg = side*(peak['price']-origin['price'])
        j = bisect_right(m2_ends, at)-1
        if j<0 or at-m2_ends[j]>=120 or bar.time-previous.time!=60 or leg<=0:
            continue
        trigger = m2[j]
        if side*(trigger.close-trigger.open)<=0 or side*(bar.close-(previous.high if side==1 else previous.low))<=0:
            continue
        extreme = min(bar.low,trigger.low) if side==1 else max(bar.high,trigger.high)
        stop = extreme-side*bar.spread
        quote = bar.close+(bar.spread if side==1 else 0)
        risk = side*(quote-stop)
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
        if side*(limit-quote)<0 or side*(extreme-origin['price'])<=0:
            continue
        near = quote-side*.15*risk
        far = quote+side*min(.10*risk,side*(limit-quote))
        for key,(_, shallow, deep) in STRATEGIES.items():
            if shallow<=retrace<=deep:
                yield i,key,dict(direction=side, stop=stop,target=target,zone=sorted((near,far)),
                                 time=bar.time, retracement=retrace)


def compression_plans(bars, latest_only=False):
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
        if pending:
            idx,old_side,level,normal=pending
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


def all_plans(bars, latest_only=False):
    from heapq import merge
    return merge(plans(bars,latest_only), compression_plans(bars,latest_only),key=lambda row:row[0])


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
    return dict(as_of=day, preferred=preferred, variants=reviews)
