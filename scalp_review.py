"""Rolling XAUUSDm evaluation of the strategies offered by the order panel."""
from collections import defaultdict
from math import isfinite

from intraday_scalp import STRATEGIES, strategy_plans
from outcome_model import trade_outcome
from personal_strategy import summary
from scalp import DAILY_LIMIT, DAY, HOLD
from strategies import DEFAULT_RULES


def entry_block(plan, entry, spread):
    side = plan['direction']
    risk = side*(entry-plan['stop'])
    if not isfinite(entry) or not isfinite(spread) or spread < 0 or risk <= 0:
        return 'Invalid quote or stop distance.'
    if not plan['zone'][0] <= entry <= plan['zone'][1]:
        return 'Price outside the entry zone.'
    if spread > min(.10*risk, plan['atr']*DEFAULT_RULES['max_spread_atr']):
        return 'Spread too wide for this setup.'
    if side*(plan['target']-entry) < 1.5*risk:
        return 'Less than 1.5R available to target.'
    return None


def replay_day(bars, day, strategy):
    indices = {bar.time:i for i,bar in enumerate(bars)}
    results = []
    busy = -1
    skipped = 0
    for plan in strategy_plans(bars, day, strategy):
        i = indices[plan['time']]
        if i <= busy or len(results) >= DAILY_LIMIT:
            continue
        if i+1 >= len(bars) or bars[i+1].time != plan['time']+60:
            skipped += 1
            continue
        fill = bars[i+1]
        entry = fill.open + (fill.spread if plan['direction'] == 1 else 0)
        if entry_block(plan,entry,fill.spread):
            skipped += 1
            continue
        outcome = trade_outcome(bars,i,plan,len(bars),.02,period=60,max_hold=HOLD)
        if not outcome or bars[outcome['exit_index']].time-plan['time'] != (outcome['exit_index']-i)*60:
            skipped += 1
            busy = i+HOLD
            continue
        busy = outcome['exit_index']
        results.append(outcome['net_r'])
    return results, skipped


def order_review(bars, day):
    """Use only closed UTC days. The final week is reported separately."""
    by_day = defaultdict(list)
    for bar in bars:
        if day-30*DAY <= bar.time < day:
            by_day[bar.time//DAY*DAY].append(bar)
    variants = {}
    for strategy in STRATEGIES:
        early, recent, health = [], [], []
        recent_days = set(sorted(by_day)[-10:])
        skipped = 0
        for start, rows in sorted(by_day.items()):
            results, excluded = replay_day(rows,start,strategy)
            skipped += excluded
            bucket = recent if start >= day-7*DAY else early
            bucket.extend(results)
            if start in recent_days:
                health.extend(results)
        values = early+recent
        stressed = sum(value-.03 for value in health)
        variants[strategy] = dict(**summary(values), skipped=skipped,
                                  recent=summary(recent), earlier=summary(early),
                                  health_trades=len(health),health_r=stressed,
                                  weak=len(health)>=8 and stressed<=-2,
                                  stress_r=sum(value-.03 for value in values))
    return dict(as_of=day, days=len(by_day), candles=sum(map(len,by_day.values())),
                variants=variants)
