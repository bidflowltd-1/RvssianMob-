"""Compare frozen gold and bitcoin breakout rules on Exness archive aggregates."""
import argparse
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from analyzer import Candle, LOOKBACK, SETUPS, signal, structure_context
from outcome_model import trade_outcome
from personal_strategy import summary


def aggregate(bars, period):
    groups = defaultdict(list)
    for bar in bars:
        groups[bar.time // period * period].append(bar)
    return [Candle(t, rows[0].open, max(b.high for b in rows), min(b.low for b in rows),
                   rows[-1].close, rows[0].spread) for t, rows in groups.items()]


def study(paths):
    by_time = {}
    for path in paths:
        for row in json.loads(path.read_text())[1][0]:
            bar = Candle(*row)
            if bar.time in by_time and bar != by_time[bar.time]:
                raise ValueError(f'Conflicting candle at {bar.time}')
            by_time[bar.time] = bar
    bars = [by_time[t] for t in sorted(by_time) if 1638748800 <= t < 1796572800]
    times = [bar.time + 900 for bar in bars]
    h1, h4 = [structure_context(aggregate(bars,p),p,times) for p in (3600,14400)]
    names = ('structure','compression')
    trades = {name: [] for name in names}
    busy = dict.fromkeys(names,-1)
    for i in range(LOOKBACK,len(bars)-1):
        if h1[i] not in (-1,1) or h1[i] != h4[i]:
            continue
        history = bars[i-LOOKBACK:i]
        plan = signal(history,bars[i],SETUPS[0])
        if plan.get('direction') != h1[i]:
            continue
        widths = [bar.high-bar.low for bar in history]
        compressed = sum(widths[-5:])/5 < sum(widths[:-5])/15
        for name in names:
            if i <= busy[name] or (name == 'compression' and not compressed):
                continue
            outcome = trade_outcome(bars,i,plan,len(bars))
            if outcome:
                busy[name] = outcome['exit_index']
                trades[name].append((bars[i].time,outcome['net_r']))
    results = {}
    for name, rows in trades.items():
        years = defaultdict(list)
        for timestamp,value in rows:
            years[datetime.fromtimestamp(timestamp,timezone.utc).year].append(value)
        values = [v for _,v in rows]
        results[name] = dict(overall=summary(values), annual={y:summary(v) for y,v in years.items()},
                             stress=summary([v-.03 for v in values]))
    return dict(first=times[0]-900,last=times[-1]-900,candles=len(bars),policies=results)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archives',type=Path,nargs='+')
    args=parser.parse_args()
    print(json.dumps(study(args.archives),indent=2))
