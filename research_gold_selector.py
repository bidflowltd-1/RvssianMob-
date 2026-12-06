"""Walk-forward selection among Aurum's existing structure-confirmed gold setups."""
import argparse
import json
from collections import defaultdict
from datetime import datetime, timezone
from math import sqrt
from pathlib import Path
from statistics import mean, stdev

from analyzer import Candle, LOOKBACK, SETUPS, retest_signals, signal, structure_context
from outcome_model import EXTRA_COST_R, trade_outcome
from personal_strategy import summary
from research_breakout_stability import aggregate

DAY = 86400


def previous_year(timestamp):
    date = datetime.fromtimestamp(timestamp, timezone.utc)
    try:
        return int(date.replace(year=date.year-1).timestamp())
    except ValueError:  # February 29
        return int(date.replace(year=date.year-1, day=28).timestamp())


def study(bars, cost, test_start):
    times = [bar.time + 900 for bar in bars]
    h1, h4 = [structure_context(aggregate(bars, p), p, times) for p in (3600, 14400)]
    breakouts = [signal(bars[i-LOOKBACK:i], bars[i], SETUPS[0]) for i in range(LOOKBACK, len(bars))]
    retests = list(retest_signals(bars, breakouts))
    history = defaultdict(list)
    pending = defaultdict(list)
    shadow_busy = dict.fromkeys(SETUPS, -1)
    closed = defaultdict(list)
    busy = dict.fromkeys(('all setups', 'market selector'), -1)
    decisions = defaultdict(int)
    for i in range(LOOKBACK, len(bars)-1):
        for key, value in pending.pop(i, ()):
            history[key].append((times[i-1], value))
        if h1[i] not in (-1, 1) or h1[i] != h4[i]:
            continue
        preceding = bars[i-LOOKBACK:i]
        widths = [bar.high-bar.low for bar in preceding]
        regime = 'compressed' if mean(widths[-5:]) < mean(widths[:-5]) else 'expanded'
        setups = (breakouts[i-LOOKBACK], signal(preceding, bars[i], SETUPS[1]), retests[i-LOOKBACK])
        eligible = {name: setup for name, setup in zip(SETUPS, setups) if setup.get('direction') == h1[i]}
        if not eligible:
            continue
        if times[i] >= test_start:
            favored = []
            for name in eligible:
                samples = [v for t,v in history[name,regime] if times[i]-365*DAY <= t <= times[i]]
                if len(samples) >= 12:
                    score = mean(samples)-stdev(samples)/sqrt(len(samples))
                    if score > 0:
                        favored.append((score,name))
            choices = {'all setups': next(iter(eligible)), 'market selector': max(favored)[1] if favored else None}
            for policy, name in choices.items():
                if i <= busy[policy]:
                    continue
                decisions[policy+' '+(name or 'WAIT')] += 1
                if name:
                    result = trade_outcome(bars,i,eligible[name],len(bars),cost)
                    if result:
                        busy[policy] = result['exit_index']
                        closed[policy].append((times[i],result['net_r']))
        # Each setup's paper record keeps one position at a time. Future results stay pending.
        for name, setup in eligible.items():
            if i <= shadow_busy[name]:
                continue
            result = trade_outcome(bars,i,setup,len(bars),cost)
            if result:
                shadow_busy[name] = result['exit_index']
                pending[result['exit_index']+1].append(((name,regime),result['net_r']))
    result = {}
    for policy in busy:
        rows = closed[policy]
        year_values = defaultdict(list)
        for timestamp,value in rows:
            year_values[datetime.fromtimestamp(timestamp,timezone.utc).year].append(value)
        result[policy] = dict(overall=summary([v for _,v in rows]),
                              annual={year:summary(year_values[year]) for year in range(datetime.fromtimestamp(test_start,timezone.utc).year,
                                                   datetime.fromtimestamp(times[-1],timezone.utc).year+1)})
    return dict(policies=result, decisions=dict(decisions))


def utc_datetime(value):
    date = datetime.fromisoformat(value)
    if date.tzinfo is None:
        raise argparse.ArgumentTypeError('Include a timezone in the timestamp.')
    return date.astimezone(timezone.utc)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archives', nargs='+', type=Path)
    parser.add_argument('--through', type=utc_datetime,
                        default=datetime.now(timezone.utc), help='Latest allowed candle close (ISO 8601 with timezone)')
    args = parser.parse_args()
    rows = {}
    through = int(args.through.timestamp())
    for path in args.archives:
        for row in json.loads(path.read_text())[1][0]:
            if row[0]+900 <= through:
                bar = Candle(*row)
                if row[0] in rows and rows[row[0]] != bar:
                    raise ValueError(f'Conflicting candles at {row[0]}')
                rows[row[0]] = bar
    if not rows:
        parser.error('No completed candles in the supplied archives.')
    latest_close = max(rows)+900
    test_start = previous_year(latest_close)
    warmup_start = test_start-365*DAY
    if min(rows)>warmup_start:
        parser.error('Supply the evaluation year plus 365 days of earlier history for warm-up.')
    bars = [rows[t] for t in sorted(rows) if t>=warmup_start-14*DAY]
    print(json.dumps(dict(market='XAUUSDm',source='Exness tick archives',
                         first=bars[0].time,last=bars[-1].time,candles=len(bars),test_start=test_start,
                         test_end=latest_close,test_candles=sum(b.time+900>=test_start for b in bars),
                         base=study(bars,EXTRA_COST_R,test_start),stress=study(bars,.05,test_start)),indent=2))


if __name__ == '__main__':
    main()
