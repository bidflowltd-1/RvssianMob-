"""Replay Aurum Personal v1 on consecutive, complete monthly Exness archives."""

import argparse
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from analyzer import analyze
from personal_strategy import summary
from research_retests import load_market


def month_key(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m")


def study(symbol, paths, test_time, loader=load_market):
    totals = excluded = 0
    frames = [[], [], []]
    source_months = []
    for path in paths:
        ticks, invalid, month_frames = loader([path], symbol)
        source_months.append(dict(file=path.name, ticks=ticks))
        totals += ticks
        excluded += invalid
        for bars, incoming in zip(frames, month_frames):
            bars.extend(incoming)
    first, last = frames[0][0].time, frames[0][-1].time
    if not first < test_time < last:
        raise ValueError("Test start must fall inside the archive coverage.")
    ledger = {}
    report = analyze(*frames, symbol=symbol, personal_test_time=test_time, personal_ledger=ledger)[
        "personal"
    ]
    monthly = {}
    for policy, trades in ledger.items():
        groups = defaultdict(list)
        for at, value in trades:
            groups[month_key(at)].append(value)
        months = sorted(
            {
                month_key(b.time + 900)
                for b in frames[0]
                if test_time <= b.time + 900 <= last
            }
        )
        monthly[policy] = {m: summary(groups[m]) for m in months}
    return dict(
        symbol=symbol,
        first=first,
        last=last,
        ticks=totals,
        excluded=excluded,
        archives=source_months,
        monthly=monthly,
        **report,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbol", choices=["XAUUSDm", "BTCUSDm"])
    parser.add_argument("archive_dir", type=Path)
    parser.add_argument("--first", default="2025-07")
    parser.add_argument("--last", default="2026-11")
    parser.add_argument("--test-from", default="2026-01")
    args = parser.parse_args()
    import pandas as pd

    months = pd.period_range(args.first, args.last, freq="M")
    paths = [
        args.archive_dir / f"Exness_{args.symbol}_{m.year}_{m.month:02}.zip"
        for m in months
    ]
    test_time = int(
        datetime.strptime(args.test_from, "%Y-%m")
        .replace(tzinfo=timezone.utc)
        .timestamp()
    )
    print(json.dumps(study(args.symbol, paths, test_time), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
