"""Closed intraday gold setup rules shared by replay and broker execution."""
from bisect import bisect_right
from collections import Counter, defaultdict
from statistics import median

from scalp import aggregate

MINUTE = 60
HOUR = 3600
SWEEP = 'hour-sweep'
STRATEGIES = {'intraday': 'Intraday pullbacks and sweeps', 'opening-range': 'Opening-range first retest',
              SWEEP: 'One-hour sweep and reclaim (demo)'}


def signed_close(bar, side):
    return side*(bar.close-bar.open)


def session_regime(closed):
    recent = closed[-8:]
    if len(recent) < 8 or recent[-1].time-recent[0].time != 7*900:
        return 'unclassified', 0
    changes = [b.close-a.close for a,b in zip(recent, recent[1:])]
    travel = sum(abs(change) for change in changes)
    efficiency = sum(changes)/travel if travel else 0
    if abs(efficiency) >= .55:
        return 'trend', 1 if efficiency > 0 else -1
    return ('range' if abs(efficiency) <= .35 else 'unclassified'), 0


def fib_fraction(prior, tested, side):
    lookback = prior[-8:-1]
    if len(lookback) < 5:
        return None
    high = max(lookback, key=lambda bar:bar.high)
    low = min(lookback, key=lambda bar:bar.low)
    if high.high <= low.low or side*(high.time-low.time) <= 0:
        return None
    excursion = min(b.low for b in tested) if side == 1 else max(b.high for b in tested)
    retraced = high.high-excursion if side == 1 else excursion-low.low
    return retraced/(high.high-low.low)


def execution(bars, times, at, side, extreme, target, normal, counts):
    for minute in range(at, at+3*MINUTE, MINUTE):
        i = times.get(minute)
        if i is None or bars[i-1].time != minute-MINUTE:
            break
        bar = bars[i]
        previous_minute = bars[i-1]
        edge = previous_minute.high if side == 1 else previous_minute.low
        if bar.low <= extreme if side == 1 else bar.high >= extreme:
            counts['invalidated before M1 trigger'] += 1
            break
        if signed_close(bar,side) <= 0 or side*(bar.close-edge) <= 0:
            continue
        counts['M1 trigger'] += 1
        stop = extreme-side*max(bar.spread,.06*normal)
        quote = bar.close+(bar.spread if side == 1 else 0)
        risk = side*(quote-stop)
        cap = (target+1.5*stop)/2.5
        if risk <= 0 or side*(cap-quote) < 0:
            counts['under 1.5R at signal'] += 1
            break
        limit = quote+side*min(.10*risk,side*(cap-quote))
        zone = tuple(sorted((quote-side*.15*risk,limit)))
        return dict(direction=side,stop=stop,target=target,zone=zone,atr=normal,time=bar.time)
    return None


def intraday_plans(bars, day, diagnostics):
    m5, m15 = aggregate(bars,5), aggregate(bars,15)
    m15_ends = [bar.time+900 for bar in m15]
    times = {bar.time:i for i,bar in enumerate(bars)}
    for j in range(8, len(m5)):
        confirmation = m5[j]
        at = confirmation.time+300
        if not day+7*HOUR <= at <= day+21*HOUR+45*MINUTE:
            continue
        context = m15[:bisect_right(m15_ends,confirmation.time)]
        if not context or confirmation.time-context[-1].time >= 1800:
            continue
        regime, side = session_regime(context)
        if regime == 'unclassified':
            continue
        prior = m5[:j]
        previous = prior[-1]
        if confirmation.time-prior[-6].time != 6*300:
            continue
        normal = median(b.high-b.low for b in prior[-6:])
        if normal <= 0:
            continue
        if regime == 'trend':
            family = 'trend pullback'
            if signed_close(previous,side) >= 0 or signed_close(confirmation,side) < .3*normal:
                continue
            edge = previous.high if side == 1 else previous.low
            if side*(confirmation.close-edge) <= 0:
                continue
            extreme = min(previous.low,confirmation.low) if side == 1 else max(previous.high,confirmation.high)
            target = max(b.high for b in prior[:-1]) if side == 1 else min(b.low for b in prior[:-1])
            fib = fib_fraction(prior, (previous,confirmation), side)
        else:
            family = 'range sweep'
            low, high = min(b.low for b in prior), max(b.high for b in prior)
            long = confirmation.low <= low-.1*normal < confirmation.close-.1*normal
            short = confirmation.high >= high+.1*normal > confirmation.close+.1*normal
            if long == short:
                continue
            side = 1 if long else -1
            if signed_close(confirmation,side) <= 0:
                continue
            extreme, target = (confirmation.low,high) if long else (confirmation.high,low)
            fib = None

        counts = diagnostics[family]
        counts['M5 setup'] += 1
        result = execution(bars,times,at,side,extreme,target,normal,counts)
        if result:
            counts['fillable'] += 1
            yield dict(result,setup=family,fib=fib is not None and .50 <= fib <= .786)


def opening_range_plans(bars, day, counts):
    """After a fresh session breakout, test only its first retest."""
    fives = aggregate(bars, 5)
    fifteens = aggregate(bars, 15)
    context_closes = [bar.time+15*MINUTE for bar in fifteens]
    times = {bar.time:i for i,bar in enumerate(bars)}
    for hour in (7, 13):
        start = day+hour*HOUR
        opening = [bar for bar in fives if start <= bar.time < start+30*MINUTE]
        if len(opening) != 6:
            continue
        high = max(bar.high for bar in opening)
        low = min(bar.low for bar in opening)
        width = high-low
        normal = median(bar.high-bar.low for bar in opening)
        if width <= 0 or normal <= 0:
            continue
        pending = None
        previous = opening[-1]
        for bar in fives:
            if not start+30*MINUTE <= bar.time < start+120*MINUTE:
                continue
            if bar.time != previous.time+5*MINUTE:
                counts['missing M5 bar'] += 1
                break
            previous = bar
            if pending is None:
                side = 1 if bar.close >= high+.15*normal else -1 if bar.close <= low-.15*normal else 0
                if not side or side*(bar.close-bar.open) < .5*normal:
                    continue
                i = bisect_right(context_closes,bar.time)-1
                if i < 0 or side*(fifteens[i].close-(high+low)/2) < 0:
                    continue
                counts['M5 breakout'] += 1
                level = high if side == 1 else low
                pending = side, level, bar.time
                continue
            side, level, broke = pending
            if bar.time-broke > 30*MINUTE:
                counts['retest expired'] += 1
                break
            extreme = bar.low if side == 1 else bar.high
            depth = side*(extreme-level)
            if depth > .15*normal:
                continue
            counts['first retest'] += 1
            if depth < -.25*normal or side*(bar.close-level) < .1*normal:
                counts['retest failed'] += 1
                break
            target = level+side*width
            result = execution(bars,times,bar.time+5*MINUTE,side,extreme,target,normal,counts)
            if result:
                counts['fillable'] += 1
                yield dict(result,setup='opening-range retest',fib=False)
            break


def sweep_plans(bars, day):
    """Trade a failed break of the previous hour only after M5 reclaim and M1 confirmation."""
    fives = aggregate(bars, 5)
    times = {bar.time:i for i,bar in enumerate(bars)}
    counts = Counter()
    for index in range(12, len(fives)):
        bar = fives[index]
        if not day+7*HOUR <= bar.time < day+21*HOUR:
            continue
        prior = fives[index-12:index]
        if bar.time-prior[0].time != HOUR:
            continue
        high = max(b.high for b in prior)
        low = min(b.low for b in prior)
        normal = median(b.high-b.low for b in prior)
        if normal <= 0 or high-low < 2*normal:
            continue
        swept_low = bar.low < low-.1*normal
        swept_high = bar.high > high+.1*normal
        if swept_low == swept_high:
            continue
        side = 1 if swept_low else -1
        level, extreme, target = (low,bar.low,high) if swept_low else (high,bar.high,low)
        if side*(bar.close-level) < .15*normal or signed_close(bar,side) <= 0:
            continue
        plan = execution(bars,times,bar.time+300,side,extreme,target,normal,counts)
        if plan:
            yield dict(plan,setup='Hourly sweep',fib=False)


def strategy_plans(bars, day, strategy):
    if strategy == 'intraday':
        return intraday_plans(bars,day,defaultdict(Counter))
    if strategy == 'opening-range':
        return opening_range_plans(bars,day,Counter())
    if strategy == SWEEP:
        return sweep_plans(bars,day)
    raise ValueError('Unsupported Scalp strategy.')


def latest_plan(bars, strategy):
    """Return an unambiguous plan for the latest completed M1 candle."""
    if not bars:
        return None
    day=bars[-1].time//86400*86400
    plans=strategy_plans(bars,day,strategy)
    matches=[plan for plan in plans if plan['time']==bars[-1].time]
    if len({plan['direction'] for plan in matches})!=1:
        return None
    return matches[0]
