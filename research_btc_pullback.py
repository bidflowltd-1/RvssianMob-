"""Evaluate BTC-USD using Coinbase Exchange 15-minute spot candles."""
import argparse
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from analyzer import Candle, analyze

START = 1638748800  # 2021-12-06 UTC
TEST_START = 1764979200  # 2025-12-06 UTC
END = 1796572800  # 2026-12-06 16:00 UTC, exclusive
SOURCE = 'https://api.exchange.coinbase.com/products/BTC-USD/candles'


def iso(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def load_bars(folder):
    folder.mkdir(parents=True, exist_ok=True)
    bars = []
    for start in range(START, END, 299*900):
        end = min(END, start+299*900)
        path = folder/f'{start}.json'
        if path.exists():
            rows = json.loads(path.read_text())
        else:
            params = urlencode(dict(granularity=900, start=iso(start), end=iso(end)))
            with urlopen(SOURCE+'?'+params, timeout=45) as response:
                rows = json.load(response)
            rows = sorted(row for row in rows if start <= row[0] < end)
            path.write_text(json.dumps(rows))
        for at, low, high, opened, close, volume in rows:
            if (not all(map(math.isfinite,(at,low,high,opened,close,volume)))
                    or not start <= at < end or at%900 or volume < 0
                    or not 0 < low <= min(opened,close) <= max(opened,close) <= high
                    or (bars and at <= bars[-1].time)):
                raise ValueError(f'Invalid BTC-USD candle in {path}')
            bars.append(Candle(at,opened,high,low,close,opened*.0005))
    return bars


def aggregate(bars,size):
    groups = defaultdict(list)
    for b in bars:
        groups[b.time//size*size].append(b)
    return [Candle(t,g[0].open,max(b.high for b in g),min(b.low for b in g),g[-1].close,g[0].spread)
            for t,g in groups.items() if len(g)==size//900]


def study(bars):
    report = analyze(bars,aggregate(bars,3600),aggregate(bars,14400),
                     symbol='BTCUSDm',personal_test_time=TEST_START)
    moves = defaultdict(list)
    for i in range(96,len(bars)-1):
        b=bars[i]
        if b.time<TEST_START or bars[i+1].time-bars[i-96].time!=97*900:
            continue
        ranges=[(a.high-a.low)/a.close for a in bars[i-96:i]]
        regime='elevated' if sum(ranges[-16:])/16>sum(ranges)/96 else 'quieter'
        moves[regime].append((bars[i+1].close/b.close-1)*100)
    return dict(source=SOURCE,product='BTC-USD',spread_assumption_bps=5,extra_cost_r=.02,
                first=bars[0].time,last=bars[-1].time+900,bars=len(bars),
                missing_slots=(END-START)//900-len(bars),candidate=report['btc_pullback'],
                reference=report['personal']['results']['aurum_qualified'],
                next_m15_by_prior_range={k:dict(bars=len(v),mean_absolute_percent=sum(map(abs,v))/len(v),
                                              mean_signed_percent=sum(v)/len(v)) for k,v in moves.items()})


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path,help='Dedicated Coinbase BTC-USD candle cache')
    args=parser.parse_args()
    dest=Path(__file__).parent/'research/btc-five-year.json'
    dest.write_text(json.dumps(study(load_bars(args.folder)),indent=2,allow_nan=False)+'\n')
    print(dest)
