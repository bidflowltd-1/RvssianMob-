"""Opt-in Standard Instant demo. All levels use quotes available at signal time."""
from math import isfinite

POLICY = 'instant_zones_v1'
QUICK = 'instant_zones_quick_v1'
LIMIT = 480
LATE_GATES = ((300, 1.25, .85), (390, 1.55, 1.10))
TARGETS = (1.5, 2., 2.5, 3.)


def context(history):
    """Midpoint range for location, executable extremes for the protective stop."""
    now = history[-1][0]
    mids, lows, highs = [], [], []
    for t,bid,ask in reversed(history):
        if now-t > 300:break
        mids.append((bid+ask)/2)
        if now-t <= 20:
            lows.append(bid)
            highs.append(ask)
    recent=mids[:len(lows)]
    changes=[a-b for a,b in zip(recent,recent[1:]) if a!=b]
    path=sum(abs(v) for v in changes)
    return dict(stamp=now,low=min(mids),high=max(mids),support=min(lows),resistance=max(highs),
                changes=len(changes),efficiency=sum(changes)/path if path else 0.,
                pressure=sum(1 if v>0 else -1 for v in changes)/max(1,len(changes)),
                location=recent[0]-(max(recent)+min(recent))/2)


def in_zone(ctx,side,price):
    """Require the executable price to remain inside the favorable half."""
    low,high = ctx['low'],ctx['high']
    return low < price < high and side*(price-(high+low)/2) < 0


def plan(ctx,side,entry,spread,base,minimum,runner):
    # Use the short swing plus a buffer when it fits the original volatility
    # budget. Never widen that budget just to fit a distant pivot.
    pivot = ctx['support'] if side==1 else ctx['resistance']
    structural = side*(entry-pivot)+max(spread,.10*base)
    floor = max(.65*base,5*spread,minimum+spread)
    distance = min(base,max(floor,structural))
    room = side*((ctx['high'] if side==1 else ctx['low'])-entry)
    # Retain the fast scalp near an extreme. Only price room or a validated
    # runner justifies reserving the market for a longer move.
    reward = max((multiple for multiple in TARGETS if room>=multiple*distance),default=.39)
    if runner:reward=max(2.,reward)
    return distance,reward


def valid(ctx,stamp):
    if not isinstance(ctx,dict) or ctx.get('stamp')!=stamp:return False
    if not all(type(ctx.get(k)) in (int,float) and isfinite(ctx[k]) and ctx[k]>0
               for k in ('low','high','support','resistance')):return False
    return ctx['low']<ctx['high'] and ctx['support']<=ctx['resistance']
