"""Replay shipped Scalp Fibonacci and compression-retest rules on Exness gold ticks."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from history_data import aggregate_ticks, archive_name, iter_archive_ticks, month_range
from personal_strategy import summary
from scalp import COMPRESSION, DAY, STRATEGIES, Candle, allowed_variants, daily_review, replay


def load_gold_m1(cache, first, last):
    bars = []
    ticks = excluded = 0
    archives = []
    folder = Path(cache) / 'zips'
    for year, month in month_range(first, last):
        path = folder / archive_name('XAUUSDm', year, month)
        if not path.exists():
            raise FileNotFoundError(path)
        count, skipped, frames = aggregate_ticks(iter_archive_ticks(path, 'XAUUSDm'), periods=(('M1', 60),))
        ticks += count
        excluded += skipped
        archives.append(path.name)
        bars.extend(Candle(bar.time, bar.open, bar.high, bar.low, bar.close, bar.spread) for bar in frames['M1'])
    return ticks, excluded, bars, archives


def score(cache, first, last):
    ticks, excluded, bars, archives = load_gold_m1(cache, first, last)
    if len(bars) < 100:
        raise RuntimeError('Not enough gold M1 candles for a Scalp replay.')
    ledger = replay(bars)
    stress = replay(bars, .05)
    day = bars[0].time // DAY * DAY
    end = bars[-1].time // DAY * DAY
    choices = {stamp: allowed_variants(daily_review(ledger, stamp)) for stamp in range(day, end + DAY, DAY)}
    selected = [trade for key, rows in ledger.items() for trade in rows
                if trade['entry'] // DAY * DAY >= day + 20 * DAY and key in choices[trade['entry'] // DAY * DAY]]
    selected.sort(key=lambda row: row['entry'])
    trades = []
    for trade in selected:
        if not trades or trade['entry'] >= trades[-1]['closed']:
            trades.append(trade)
    return dict(
        source='Exness XAUUSDm tick archives',
        archives=archives,
        first=bars[0].time,
        last=bars[-1].time,
        ticks=ticks,
        excluded=excluded,
        candles=len(bars),
        base={key: summary([row['net_r'] for row in ledger[key]]) for key in (*STRATEGIES, COMPRESSION)},
        stress={key: summary([row['net_r'] for row in stress[key]]) for key in (*STRATEGIES, COMPRESSION)},
        daily_selector=summary([row['net_r'] for row in trades]),
        daily_review=daily_review(ledger, end + DAY),
        costs='Recorded spread plus 0.02R per trade. Stress row uses 0.05R.',
        rules='Fibonacci daily review stays 12 trades / 57% / positive net R. Compression-retest overlays at 4 trades and positive net R. Daily signal cap stays 5.',
    )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=Path('private/history'))
    parser.add_argument('--from', dest='first', default='2024-12')
    parser.add_argument('--to', dest='last', default='2026-11')
    parser.add_argument('--out', type=Path, default=Path('research/scalp-gold.json'))
    args = parser.parse_args()
    report = score(args.cache, args.first, args.last)
    previous = args.out if args.out.exists() else None
    if previous:
        earlier = json.loads(previous.read_text(encoding='utf8'))
        earlier.pop('earlier', None)
        report['earlier'] = earlier
    args.out.write_text(json.dumps(report, indent=2), encoding='utf8')
    print(json.dumps({key: report[key] for key in ('first', 'last', 'candles', 'base', 'daily_selector')}, indent=2))
