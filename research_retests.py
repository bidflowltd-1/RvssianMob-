"""Replay monthly Exness tick ZIPs. Research utility requires pandas 2.x."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from analyzer import Candle, analyze


def load_market(paths, symbol, base_period="15min", periods=("15min", "1h", "4h")):
    parts = []
    ticks = 0
    excluded = 0
    for path in paths:
        for chunk in pd.read_csv(path, usecols=['Symbol', 'Timestamp', 'Bid', 'Ask'],
                                 chunksize=250_000):
            times = pd.to_datetime(chunk.Timestamp, format='ISO8601', utc=True)
            if not chunk.Symbol.eq(symbol).all() or times.isna().any():
                raise ValueError(f'Unexpected symbol or timestamp in {path}')
            valid = np.isfinite(chunk.Bid) & np.isfinite(chunk.Ask) & chunk.Bid.gt(0) & chunk.Ask.ge(chunk.Bid)
            excluded += int((~valid).sum())
            chunk = chunk.loc[valid, ['Bid','Ask']].assign(at=times[valid])
            if chunk.empty:
                continue
            if not chunk['at'].is_monotonic_increasing:
                chunk = chunk.sort_values('at', kind='stable')
            ticks += len(chunk)
            grouped = chunk.assign(spread=chunk.Ask-chunk.Bid).groupby(chunk['at'].dt.floor(base_period))
            frame = grouped.Bid.ohlc()
            frame['spread'] = grouped.spread.first()
            frame['first_tick'] = grouped['at'].first()
            frame['last_tick'] = grouped['at'].last()
            parts.append(frame)
    aggregation = dict(open='first', high='max', low='min', close='last', spread='first')
    pieces = pd.concat(parts)
    minutes = pieces.sort_values('first_tick',kind='stable').groupby(level=0).agg(aggregation)
    minutes['close'] = pieces.sort_values('last_tick',kind='stable').groupby(level=0).close.last()

    def bars(period):
        frame = minutes.resample(period).agg(aggregation).dropna()
        return [Candle(int(at.timestamp()), *values) for at, *values in frame.itertuples()]

    return ticks, excluded, [bars(period) for period in periods]


def study(symbol, paths, ticks, excluded, frames):
    result = analyze(*frames,symbol=symbol)
    retest = next(row for row in result['strategies'] if row['name'] == 'Breakout retest')
    return dict(symbol=symbol, archives=[p.name for p in paths], ticks=ticks,
                excluded_quotes=excluded,
                **{k: result[k] for k in ('first','last','split','candles')},
                **{k: retest[k] for k in ('outcome_model','raw_holdout','holdout','diagnostics')})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path, help='Folder containing consecutive full monthly archives')
    args = parser.parse_args()
    expected_months = None
    for symbol in ('XAUUSDm', 'BTCUSDm'):
        paths = sorted(args.folder.glob(f'Exness_{symbol}_????_??.zip'))
        if not paths:
            parser.error(f'No monthly tick archives for {symbol}')
        months = [pd.Period(path.stem[-7:].replace('_','-'), freq='M') for path in paths]
        if expected_months is None:
            expected_months = list(pd.period_range(months[0], months[-1], freq='M'))
        if months != expected_months:
            parser.error('Both markets must cover the same consecutive months.')
        print(json.dumps(study(symbol, paths, *load_market(paths, symbol)), allow_nan=False), flush=True)


if __name__ == '__main__':
    main()
