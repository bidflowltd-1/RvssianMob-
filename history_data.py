"""Load Exness tick archives or exported candles for research backtests.

No MT5 connection or account credentials are required. Monthly public archives
use the same naming scheme as the existing retest study:
https://ticks.ex2archive.com/ticks/XAUUSDm/2025/11/Exness_XAUUSDm_2025_11.zip
"""
from __future__ import annotations

import csv
import io
import json
import zipfile
from calendar import timegm
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

from analyzer import Candle

SYMBOLS = ('XAUUSDm', 'BTCUSDm')
ARCHIVE_ROOT = 'https://ticks.ex2archive.com/ticks'
PERIODS = (('M15', 900), ('H1', 3600), ('H4', 14400))
MAX_ARCHIVE_BYTES = 250 * 1024 * 1024


def month_range(first, last):
    start = datetime.strptime(first, '%Y-%m').replace(tzinfo=timezone.utc)
    end = datetime.strptime(last, '%Y-%m').replace(tzinfo=timezone.utc)
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        yield year, month
        month += 1
        if month == 13:
            year, month = year + 1, 1


def archive_url(symbol, year, month):
    return f'{ARCHIVE_ROOT}/{symbol}/{year}/{month:02d}/Exness_{symbol}_{year}_{month:02d}.zip'


def archive_name(symbol, year, month):
    return f'Exness_{symbol}_{year}_{month:02d}.zip'


def parse_timestamp(value):
    """Parse Exness ISO timestamps without depending on fromisoformat variants."""
    text = value.strip().rstrip('Z')
    date, clock = text.split(' ')
    year, month, day = (int(part) for part in date.split('-'))
    hour, minute, second = clock.split(':')
    stamp = timegm((year, month, day, int(hour), int(minute), int(float(second)), 0, 0, 0))
    return stamp


def download_archive(symbol, year, month, folder, timeout=120):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / archive_name(symbol, year, month)
    if path.exists() and path.stat().st_size > 0:
        return path
    request = Request(archive_url(symbol, year, month), headers={'User-Agent': 'Aurum research'})
    with urlopen(request, timeout=timeout) as response:
        data = response.read(MAX_ARCHIVE_BYTES + 1)
    if len(data) > MAX_ARCHIVE_BYTES:
        raise ValueError(f'Archive exceeds size limit: {path.name}')
    if data[:2] != b'PK':
        raise ValueError(f'Archive is not a zip file: {path.name}')
    temporary = path.with_suffix('.tmp')
    temporary.write_bytes(data)
    temporary.replace(path)
    return path


def _new_bar(bucket, bid, spread):
    return [bucket, bid, bid, bid, bid, spread]


def aggregate_ticks(rows, periods=PERIODS):
    """Build bid OHLC bars. Spread is the first valid quote in each bar."""
    states = {name: None for name, _ in periods}
    frames = {name: [] for name, _ in periods}
    ticks = excluded = 0
    for stamp, bid, ask in rows:
        ticks += 1
        if not (bid > 0 and ask >= bid):
            excluded += 1
            continue
        spread = ask - bid
        for name, period in periods:
            bucket = stamp - stamp % period
            current = states[name]
            if current is None or current[0] != bucket:
                if current is not None:
                    frames[name].append(Candle(*current))
                states[name] = _new_bar(bucket, bid, spread)
            else:
                if bid > current[2]:
                    current[2] = bid
                if bid < current[3]:
                    current[3] = bid
                current[4] = bid
    for name, _ in periods:
        if states[name] is not None:
            frames[name].append(Candle(*states[name]))
    return ticks, excluded, frames


def iter_archive_ticks(path, symbol):
    path = Path(path)
    with zipfile.ZipFile(path) as archive:
        names = [info for info in archive.infolist() if info.filename.lower().endswith('.csv')]
        if len(names) != 1:
            raise ValueError(f'Expected one CSV inside {path.name}')
        with archive.open(names[0]) as raw:
            reader = csv.reader(io.TextIOWrapper(raw, encoding='utf-8', newline=''))
            header = next(reader)
            lowered = [cell.strip().strip('"').lower() for cell in header]
            try:
                symbol_i = lowered.index('symbol')
                time_i = lowered.index('timestamp')
                bid_i = lowered.index('bid')
                ask_i = lowered.index('ask')
            except ValueError as exc:
                raise ValueError(f'Unexpected archive header in {path.name}') from exc
            for row in reader:
                if not row:
                    continue
                if row[symbol_i].strip().strip('"') != symbol:
                    raise ValueError(f'Unexpected symbol in {path.name}')
                yield parse_timestamp(row[time_i].strip().strip('"')), float(row[bid_i]), float(row[ask_i])


def iter_tick_csv(path, symbol=None):
    path = Path(path)
    with path.open(newline='', encoding='utf-8') as handle:
        reader = csv.reader(handle)
        header = next(reader)
        lowered = [cell.strip().strip('"').lower() for cell in header]
        time_key = 'timestamp' if 'timestamp' in lowered else 'time'
        symbol_i = lowered.index('symbol') if 'symbol' in lowered else None
        time_i = lowered.index(time_key)
        bid_i = lowered.index('bid')
        ask_i = lowered.index('ask')
        for row in reader:
            if not row:
                continue
            if symbol and symbol_i is not None and row[symbol_i].strip().strip('"') != symbol:
                raise ValueError(f'Unexpected symbol in {path.name}')
            raw_time = row[time_i].strip().strip('"')
            stamp = int(raw_time) if raw_time.isdigit() else parse_timestamp(raw_time)
            yield stamp, float(row[bid_i]), float(row[ask_i])


def load_candle_csv(path):
    """Load M15/H1/H4 candles exported from MT5 or a previous aggregation.

    Required columns: time, open, high, low, close. Optional: spread.
    time may be a unix timestamp or an ISO-8601 UTC value.
    """
    bars = []
    with Path(path).open(newline='', encoding='utf-8') as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f'Empty candle file: {path}')
        fields = {name.strip().lower(): name for name in reader.fieldnames}
        required = ('time', 'open', 'high', 'low', 'close')
        if any(key not in fields for key in required):
            raise ValueError('Candle CSV needs time, open, high, low and close columns.')
        for row in reader:
            raw_time = row[fields['time']].strip()
            stamp = int(float(raw_time)) if raw_time.replace('.', '', 1).isdigit() else parse_timestamp(raw_time)
            spread = float(row[fields['spread']]) if 'spread' in fields and row[fields['spread']] else 0.0
            bars.append(Candle(stamp, float(row[fields['open']]), float(row[fields['high']]),
                               float(row[fields['low']]), float(row[fields['close']]), spread))
    bars.sort(key=lambda bar: bar.time)
    return bars


def candles_to_rows(bars):
    return [[bar.time, bar.open, bar.high, bar.low, bar.close, bar.spread] for bar in bars]


def rows_to_candles(rows):
    return [Candle(int(row[0]), float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5]))
            for row in rows]


def save_market(path, symbol, frames, meta=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(symbol=symbol, frames={name: candles_to_rows(bars) for name, bars in frames.items()},
                   meta=meta or {})
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(payload, separators=(',', ':')), encoding='utf-8')
    temporary.replace(path)


def load_market_file(path):
    payload = json.loads(Path(path).read_text(encoding='utf-8'))
    frames = {name: rows_to_candles(rows) for name, rows in payload['frames'].items()}
    return payload['symbol'], frames, payload.get('meta') or {}


def dedupe_bars(bars):
    """Merge duplicate timestamps and keep chronological order."""
    by_time = {}
    for bar in bars:
        previous = by_time.get(bar.time)
        if previous is None:
            by_time[bar.time] = bar
            continue
        by_time[bar.time] = Candle(
            bar.time,
            previous.open,
            max(previous.high, bar.high),
            min(previous.low, bar.low),
            bar.close,
            previous.spread,
        )
    return [by_time[stamp] for stamp in sorted(by_time)]


def merge_frames(parts):
    merged = {name: [] for name, _ in PERIODS}
    for frames in parts:
        for name, _ in PERIODS:
            merged[name].extend(frames[name])
    return {name: dedupe_bars(bars) for name, bars in merged.items()}


def aggregate_archives(paths, symbol):
    parts = []
    ticks = excluded = 0
    sources = []
    for path in paths:
        month_ticks, month_excluded, frames = aggregate_ticks(iter_archive_ticks(path, symbol))
        frames = {name: dedupe_bars(bars) for name, bars in frames.items()}
        ticks += month_ticks
        excluded += month_excluded
        sources.append(dict(file=Path(path).name, ticks=month_ticks, excluded=month_excluded,
                            m15=len(frames['M15'])))
        parts.append(frames)
    return ticks, excluded, merge_frames(parts), sources


def prepare_exness_history(cache, first, last, symbols=SYMBOLS, download=True):
    cache = Path(cache)
    zip_dir = cache / 'zips'
    candle_dir = cache / 'candles'
    candle_dir.mkdir(parents=True, exist_ok=True)
    markets = {}
    for symbol in symbols:
        target = candle_dir / f'{symbol}-{first}-{last}.json'
        if target.exists():
            markets[symbol] = load_market_file(target)
            continue
        paths = []
        for year, month in month_range(first, last):
            path = zip_dir / archive_name(symbol, year, month)
            if download:
                path = download_archive(symbol, year, month, zip_dir)
            elif not path.exists():
                raise FileNotFoundError(f'Missing archive {path}')
            paths.append(path)
        ticks, excluded, frames, sources = aggregate_archives(paths, symbol)
        meta = dict(source='exness-public-ticks', first_month=first, last_month=last,
                    ticks=ticks, excluded=excluded, archives=sources,
                    candles={name: len(bars) for name, bars in frames.items()})
        save_market(target, symbol, frames, meta)
        markets[symbol] = (symbol, frames, meta)
    return markets
