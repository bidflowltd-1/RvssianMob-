"""Training on closed broker candles, with saved model snapshots and coverage."""
import json
import os
import time
from core import Bar, inspect

H1_HISTORY = 43848


def closed_rates(mt5, symbol, timeframe, requested, checkpoint=None):
    terminal = mt5.terminal_info()
    limit = min(requested, max(0, int(getattr(terminal, 'maxbars', 5000))-1))
    rows = []
    # Small batches allow MT5 to return the history it actually has.
    for offset in range(1, limit+1, 5000):
        count = min(5000, limit-offset+1)
        batch = mt5.copy_rates_from_pos(symbol, timeframe, offset, count)
        if batch is None:
            if not rows:
                raise RuntimeError(f'Cannot load {symbol} history from MT5. {mt5.last_error()}')
            break
        rows.extend(batch)
        if checkpoint:checkpoint()
        if len(batch) < count:
            break
    return sorted({int(row['time']): row for row in rows}.values(), key=lambda row: row['time'])


def train_hourly(mt5, symbol, folder):
    if not mt5.symbol_select(symbol, True):
        raise RuntimeError(f'{symbol} is unavailable in this MT5 account.')
    rows = closed_rates(mt5, symbol, mt5.TIMEFRAME_H1, H1_HISTORY)
    bars = [Bar(int(r['time']), float(r['open']), float(r['high']), float(r['low']), float(r['close']))
            for r in rows]
    if len(bars) < 200:
        raise RuntimeError(f'Only {len(bars)} H1 candles available for {symbol}; at least 200 are required.')
    _, model = inspect(bars)
    report = dict(symbol=symbol, timeframe='H1', candles=len(bars), requested=H1_HISTORY,
                  first=bars[0].time, last=bars[-1].time, trained_at=time.time(), model=model)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder/(symbol+'.json')
    if path.exists():
        previous = json.loads(path.read_text(encoding='utf8'))
        report['previous'] = {key: previous.get(key) for key in ('candles','first','last','trained_at','model')}
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(report, indent=2), encoding='utf8')
    os.replace(temporary, path)
    return report
