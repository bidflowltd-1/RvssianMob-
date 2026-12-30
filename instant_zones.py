"""Opt-in Standard Instant demo. All levels use quotes available at signal time."""
from math import isfinite
from collections import deque

POLICY = 'instant_zones_v1'
QUICK = 'instant_zones_quick_v1'
LIMIT = 480
LATE_GATES = ((300, 1.25, .85), (390, 1.55, 1.10))
TARGETS = (1.5, 2., 2.5, 3.)
STRUCTURE = 'instant_structure_v2'
LEGACY_STRUCTURE = 'instant_structure_v1'
PREVIOUS_FAST = 'instant_zones_quick_v2'
FIXED_FAST = 'instant_zones_quick_v3'
FAST = 'instant_zones_quick_v4'
FAST_TARGET = 1.25
BREAKOUT_TARGET = 1.
FAST_START = .18
FAST_GAP = .10
# Hold ceiling -> completed minutes of context and minimum target in R.
HORIZONS = {1800:(15,3.),10800:(60,5.)}
PROGRESS = ((480,1.75,1.25),(900,2.,1.5),(1800,2.5,2.),
            (3600,3.,2.5),(7200,3.5,3.))


def fast_trail_gap(gain, spread_r):
    """Distance in R from the executable quote. The gain already includes spread."""
    if not isfinite(gain) or not isfinite(spread_r) or spread_r < 0 or gain < FAST_START:
        return None
    fraction = .60 if gain < .50 else .50
    # Leave at least 0.08R of gross protection before rounding and slippage.
    return min(gain - .08, .25, max(.05, fraction * spread_r))


def fast_exit(age, gain):
    if 60 <= age < 90 and gain < -.50:
        return "Quick loss exceeded 0.50R after 60s"
    return None


class MinuteRange:
    """Compact sampled midpoint bars. Skip the first partial minute after a reset."""
    def __init__(self):
        self.closed=deque(maxlen=60)
        self.minute=None
        self.complete=False

    def observe(self,t,bid,ask):
        minute=int(t//60)
        mid=(bid+ask)/2
        if minute==self.minute:
            self.low=min(self.low,mid)
            self.high=max(self.high,mid)
            return
        if self.minute is not None and minute==self.minute+1:
            if self.complete:self.closed.append((self.low,self.high))
            self.complete=True
        else:
            self.closed.clear()
            self.complete=False
        self.minute=minute
        self.low=self.high=mid

    def levels(self):
        # Oldest third establishes the range, middle third must advance both
        # extremes. The pullback in the last third must preserve the origin.
        bars=list(self.closed)
        levels={}
        for minutes,_ in HORIZONS.values():
            if len(bars)<minutes:continue
            n=minutes//3
            def bounds(rows):
                return min(x[0] for x in rows),max(x[1] for x in rows)
            a,b=bounds(bars[-minutes:-2*n])
            c,d=bounds(bars[-2*n:-n])
            e,f=bounds(bars[-n:])
            if c>a and d>b and e>a:levels[str(minutes)]=dict(side=1,low=a,high=max(d,f))
            if c<a and d<b and f<b:levels[str(minutes)]=dict(side=-1,low=min(c,e),high=b)
        return levels


def context(history,minutes=None):
    """Midpoint range for location, executable extremes for the protective stop."""
    now = history[-1][0]
    mids, lows, highs = [], [], []
    blocks=[[],[],[]]
    for t,bid,ask in reversed(history):
        if now-t > 300:break
        mids.append((bid+ask)/2)
        if now-t<30:blocks[int((now-t)//10)].append(mids[-1])
        if now-t <= 20:
            lows.append(bid)
            highs.append(ask)
    recent=mids[:len(lows)]
    changes=[a-b for a,b in zip(recent,recent[1:]) if a!=b]
    path=sum(abs(v) for v in changes)
    ctx=dict(stamp=now,low=min(mids),high=max(mids),support=min(lows),resistance=max(highs),
                changes=len(changes),efficiency=sum(changes)/path if path else 0.,
                pressure=sum(1 if v>0 else -1 for v in changes)/max(1,len(changes)),
                location=recent[0]-(max(recent)+min(recent))/2)
    if all(len(block)>=3 for block in blocks):
        latest,retest,prior=blocks
        # A defended swing followed by a break, mirrored for a short.
        if min(latest)>=min(retest) and min(retest)<=max(prior):
            ctx['break_buy']=max(retest)
        if max(latest)<=max(retest) and max(retest)>=min(prior):
            ctx['break_sell']=min(retest)
    if minutes is not None:ctx['levels']=minutes.levels()
    return ctx


def confirmed(ctx,side,bid,ask,minutes=5):
    price=ask if side==1 else bid
    level=ctx.get('break_buy' if side==1 else 'break_sell')
    area=ctx if minutes==5 else ctx.get('levels',{}).get(str(minutes))
    if not area or (minutes!=5 and area['side']!=side):return False
    return (type(level) in (int,float) and isfinite(level) and ctx['low']<=level<=ctx['high']
            and in_zone(area,side,price) and (bid>level if side==1 else ask<level))


def extension(ctx,side,bid,ask,worst,stop):
    """Require room at the adverse fill, not just at the signal midpoint."""
    risk=side*(worst-stop)
    if risk<=0:return None
    for limit,(minutes,reward) in reversed(HORIZONS.items()):
        area=ctx.get('levels',{}).get(str(minutes))
        if not confirmed(ctx,side,bid,ask,minutes) or not in_zone(area,side,worst):continue
        if not area['low']<stop<area['high']:continue
        edge=area['high'] if side==1 else area['low']
        if side*(edge-worst)>=reward*risk:return limit,reward
    return None


def structure_gates(limit):
    return LATE_GATES+tuple(g for g in PROGRESS if g[0]<limit)


def trail_gap(gain,target,legacy=False):
    # Preserve at least 0.10R at activation and tighten near the fixed target.
    if gain>=target*.85:return .30
    if legacy:return min(.75, gain-.10, .25+.2*gain)
    # Give a confirmed swing room between profit checkpoints.
    return min(.80,gain-.12)


def verified_limit(group):
    """Never upgrade a saved eight-minute plan or a malformed long plan."""
    limit=group.get('hold_seconds')
    if type(limit) is not int or limit not in HORIZONS:return None
    minutes,reward=HORIZONS[limit]
    if (group.get('exit_policy') not in (STRUCTURE,LEGACY_STRUCTURE) or group.get('profile')!='standard'
            or group.get('structure_minutes')!=minutes or group.get('target_r')!=reward):return None
    ctx=group.get('zone_context')
    if not valid(ctx,group.get('stamp')):return None
    levels=ctx.get('levels')
    if not isinstance(levels,dict):return None
    area=levels.get(str(minutes))
    side={'Buy':1,'Sell':-1}.get(group.get('entry_side'))
    if not side or not isinstance(area,dict) or area.get('side')!=side:return None
    stop,target=group.get('planned_stop'),group.get('planned_target')
    if not all(type(v) in (int,float) and isfinite(v) and v>0
               for v in (stop,target,area.get('low'),area.get('high'))):return None
    if area['low']<stop<area['high'] and side*(target-stop)>0:return limit


def in_zone(ctx,side,price):
    """Require the executable price to remain inside the favorable half."""
    low,high = ctx['low'],ctx['high']
    return low < price < high and side*(price-(high+low)/2) < 0


def covers_cost(ctx,side,bid,ask,distance,extra_cost_r):
    """Measure the same-side quote move off the 20s swing, before crossing spread."""
    if side not in (1,-1) or not 0<bid<=ask or not distance>0:return False
    drive=bid-ctx['support'] if side==1 else ctx['resistance']-ask
    cost=ask-bid+extra_cost_r*distance
    return isfinite(drive) and drive>=1.20*cost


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
    # At or beyond the five-minute edge there is no observed runway left.
    quick = BREAKOUT_TARGET if room<=0 else FAST_TARGET
    reward = max((multiple for multiple in TARGETS if room>=multiple*distance),default=quick)
    if runner:reward=max(2.,reward)
    return distance,reward


def valid(ctx,stamp):
    if not isinstance(ctx,dict) or ctx.get('stamp')!=stamp:return False
    if not all(type(ctx.get(k)) in (int,float) and isfinite(ctx[k]) and ctx[k]>0
               for k in ('low','high','support','resistance')):return False
    return ctx['low']<ctx['high'] and ctx['support']<=ctx['resistance']
