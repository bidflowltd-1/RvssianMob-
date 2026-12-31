"""Walk-forward tick evaluation of the adaptive scalp and instant-scalp modes."""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from forward_validation import DEFAULT_PROMOTION_THRESHOLDS
from history_data import SYMBOLS, archive_name, download_archive, month_range
from news_calendar import NewsCalendar
from scalp_backtest import TickBacktester, iter_archive_ticks_ms, simulate_small_account, summarize_scalp
from scalp_config import COSTS, default_config
from walk_forward import walk_forward_windows

PROTOCOL = 'aurum-scalp-walk-forward-v1'


def month_bounds(year, month):
    start = int(datetime(year, month, 1, tzinfo=timezone.utc).timestamp() * 1000)
    if month == 12:
        end = int(datetime(year + 1, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    else:
        end = int(datetime(year, month + 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    return start, end


def iter_range_ticks(cache, symbol, first, last, download=False):
    zip_dir = Path(cache) / 'zips'
    for year, month in month_range(first, last):
        path = zip_dir / archive_name(symbol, year, month)
        if download:
            path = download_archive(symbol, year, month, zip_dir)
        elif not path.exists():
            raise FileNotFoundError(path)
        yield from iter_archive_ticks_ms(path, symbol)


def evaluate_scalp_promotion(summary, windows, thresholds=None):
    limits = dict(DEFAULT_PROMOTION_THRESHOLDS)
    if thresholds:
        limits.update(thresholds)
    trades = summary.get('trades') or 0
    expectancy = summary.get('expectancy_r')
    profit_factor = summary.get('profit_factor')
    drawdown = summary.get('max_drawdown_r')
    cost_share = summary.get('cost_share')
    interval = summary.get('bootstrap_expectancy_r') or {}
    scored = [row for row in windows if row.get('trades')]
    positive = sum(1 for row in scored if (row.get('net_r') or 0) > 0)
    fraction = (positive / len(scored)) if scored else None
    checks = {
        'trades': trades >= limits['min_oos_trades'],
        'expectancy': expectancy is not None and expectancy > limits['min_expectancy_r'],
        'profit_factor': profit_factor is not None and profit_factor >= limits['min_profit_factor'],
        'drawdown': drawdown is not None and drawdown <= limits['max_drawdown_r'],
        'bootstrap': interval.get('low') is not None and interval['low'] > limits['require_bootstrap_ci_low_above'],
        'costs': cost_share is None or cost_share <= limits['max_cost_share'],
        'windows': fraction is not None and fraction >= limits['min_positive_window_fraction'],
    }
    failed = [name for name, passed in checks.items() if not passed]
    return dict(passed=not failed, checks=checks, failed=failed, thresholds=limits,
                positive_window_fraction=fraction)


def verdict_for(summary, promotion):
    trades = summary.get('trades') or 0
    expectancy = summary.get('expectancy_cash')
    if trades < 30:
        return 'not viable', 'Too few out-of-sample trades to judge a live edge.'
    if expectancy is None or expectancy <= 0:
        return 'not viable', 'Out-of-sample expectancy after costs is not positive.'
    if promotion.get('passed'):
        return 'demo-test first', 'OOS edge passed the promotion gate, but live enablement still needs a demo forward test on this account.'
    return 'demo-test first', 'Positive average after costs, but the promotion gate did not pass.'


def run_book(cache, symbol, mode, first, last, config, latency_ms=150, cost_mult=1.0,
             equity=10000.0, download=False, news=True):
    costs = json.loads(json.dumps(COSTS))
    if cost_mult != 1.0:
        costs['commission_per_lot_side'] = {
            key: value * cost_mult for key, value in costs['commission_per_lot_side'].items()
        }
        costs['slippage_fraction'] = costs['slippage_fraction'] * cost_mult
    calendar = NewsCalendar() if news else None
    last_year, last_month = (int(part) for part in last.split('-'))
    if last_month == 12:
        window_last = int(datetime(last_year + 1, 1, 1, tzinfo=timezone.utc).timestamp()) - 1
    else:
        window_last = int(datetime(last_year, last_month + 1, 1, tzinfo=timezone.utc).timestamp()) - 1
    windows = walk_forward_windows(
        int(datetime.strptime(first, '%Y-%m').replace(tzinfo=timezone.utc).timestamp()),
        window_last,
    )
    tester = TickBacktester(mode, symbol, config, costs=costs, latency_ms=latency_ms,
                            news_calendar=calendar, equity=equity)
    window_rows = []
    scored = []
    # Stream ticks once. Train windows warm the online model; test windows are scored.
    first_stamp = int(datetime.strptime(first, '%Y-%m').replace(tzinfo=timezone.utc).timestamp())
    last_stamp = window_last
    active = None
    current_trades_start = 0
    for time_ms, bid, ask in iter_range_ticks(cache, symbol, first, last, download=download):
        stamp = time_ms // 1000
        window = None
        for item in windows:
            if item['test_start'] <= stamp < item['test_end']:
                window = item
                break
        score = window is not None
        before = len(tester.trades)
        tester.on_tick(time_ms, bid, ask, score=score)
        if window is not active:
            if active is not None:
                rows = [trade for trade in tester.trades[current_trades_start:] if not trade.get('warmup')]
                days = max((active['test_end'] - active['test_start']) / 86400.0, 1.0)
                summary = summarize_scalp(rows, equity, days)
                window_rows.append(dict(
                    test_start=active['test_start'], test_end=active['test_end'],
                    trades=summary['trades'], net_r=summary['net_r'], net_cash=summary['net_cash'],
                    expectancy_r=summary['expectancy_r'], profit_factor=summary['profit_factor'],
                ))
                scored.extend(rows)
            active = window
            current_trades_start = before
        if stamp > last_stamp + 32 * 86400:
            break
    if active is not None:
        rows = [trade for trade in tester.trades[current_trades_start:] if not trade.get('warmup')]
        days = max((active['test_end'] - active['test_start']) / 86400.0, 1.0)
        summary = summarize_scalp(rows, equity, days)
        window_rows.append(dict(
            test_start=active['test_start'], test_end=active['test_end'],
            trades=summary['trades'], net_r=summary['net_r'], net_cash=summary['net_cash'],
            expectancy_r=summary['expectancy_r'], profit_factor=summary['profit_factor'],
        ))
        scored.extend(rows)
    oos_days = sum(max((row['test_end'] - row['test_start']) / 86400.0, 0.0) for row in window_rows) or 1.0
    summary = summarize_scalp(scored, equity, oos_days)
    promotion = evaluate_scalp_promotion(summary, window_rows)
    verdict, reason = verdict_for(summary, promotion)
    small = simulate_small_account(scored, start_equity=40.0, symbol=symbol)
    return dict(
        symbol=symbol, mode=mode, latency_ms=latency_ms, cost_mult=cost_mult,
        summary=summary, windows=window_rows, promotion=promotion,
        verdict=verdict, reason=reason, small_account=small,
        ticks_note='Exness public ticks, bid/ask fills, causal latency.',
    )


def render_markdown(report):
    lines = [
        '# Adaptive scalp walk-forward',
        '',
        f"Protocol: `{report['protocol']}`",
        f"Built: {report['built']}",
        '',
        '## Verdicts',
        '',
        '| Mode | Symbol | Trades | Trades/day | Net R | Net USD | PF | Expectancy USD | Max DD R | Cost share | Win rate | Hold ms | Gate | Verdict |',
        '|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|',
    ]
    for book in report['books']:
        s = book['summary']
        lines.append(
            f"| {book['mode']} | {book['symbol']} | {s['trades']} | {s.get('trades_per_day') or 0:.2f} | "
            f"{s['net_r']:.4f} | {s['net_cash']:.2f} | {s['profit_factor'] if s['profit_factor'] is not None else '—'} | "
            f"{s['expectancy_cash'] if s['expectancy_cash'] is not None else '—'} | {s['max_drawdown_r']:.4f} | "
            f"{s['cost_share'] if s['cost_share'] is not None else '—'} | "
            f"{s['win_rate'] if s['win_rate'] is not None else '—'} | "
            f"{s['average_hold_ms'] if s['average_hold_ms'] is not None else '—'} | "
            f"{'pass' if book['promotion']['passed'] else 'fail'} | {book['verdict']} |"
        )
    lines += ['', '## $40 minimum-lot simulation', '']
    lines.append('| Mode | Symbol | End equity | Max DD $ | Max DD % | Ruin prob | Trades/day | Ruined in path |')
    lines.append('|---|---|---:|---:|---:|---:|---:|---|')
    for book in report['books']:
        a = book['small_account']
        lines.append(
            f"| {book['mode']} | {book['symbol']} | {a['end_equity']:.2f} | {a['max_drawdown_cash']:.2f} | "
            f"{a['max_drawdown_percent']:.2f} | {a['ruin_probability'] if a['ruin_probability'] is not None else '—'} | "
            f"{a['trades_per_day']:.2f} | {a['ruined']} |"
        )
    if report.get('sensitivity'):
        lines += ['', '## Sensitivity', '']
        lines.append('| Mode | Symbol | Case | Trades | Net USD | Expectancy USD | PF |')
        lines.append('|---|---|---|---:|---:|---:|---:|')
        for row in report['sensitivity']:
            s = row['summary']
            lines.append(
                f"| {row['mode']} | {row['symbol']} | {row['case']} | {s['trades']} | {s['net_cash']:.2f} | "
                f"{s['expectancy_cash'] if s['expectancy_cash'] is not None else '—'} | "
                f"{s['profit_factor'] if s['profit_factor'] is not None else '—'} |"
            )
    lines += ['', '## Notes', '', report.get('notes', ''), '']
    return '\n'.join(lines)


def _job_worker(payload):
    cache, symbol, mode, first, last, config, latency_ms, cost_mult, equity, download, case = payload
    print(f'Running {mode} {symbol} latency={latency_ms} cost_mult={cost_mult}', flush=True)
    row = run_book(cache, symbol, mode, first, last, config, latency_ms=latency_ms,
                   cost_mult=cost_mult, equity=equity, download=download)
    row['case'] = case
    return row


def _run_jobs(args, config, jobs):
    payloads = [
        (args.cache, symbol, mode, args.first, args.last, config, latency, cost_mult,
         args.equity, args.download, case)
        for mode, symbol, latency, cost_mult, case in jobs
    ]
    if args.jobs <= 1 or len(payloads) == 1:
        return [_job_worker(payload) for payload in payloads]
    from multiprocessing import Pool
    with Pool(processes=min(args.jobs, len(payloads))) as pool:
        return pool.map(_job_worker, payloads)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', default='private/history')
    parser.add_argument('--from', dest='first', default='2024-12')
    parser.add_argument('--to', dest='last', default='2026-11')
    parser.add_argument('--download', action='store_true')
    parser.add_argument('--out', default='research/scalp-walk-forward')
    parser.add_argument('--latency', type=int, default=150)
    parser.add_argument('--sensitivity', action='store_true')
    parser.add_argument('--modes', default='scalp,instant_scalp')
    parser.add_argument('--symbols', default='XAUUSDm,BTCUSDm')
    parser.add_argument('--equity', type=float, default=10000.0,
                        help='Research equity for strategy scoring. The $40 path is simulated separately.')
    parser.add_argument('--jobs', type=int, default=1)
    args = parser.parse_args(argv)
    config = default_config()
    jobs = []
    for mode in args.modes.split(','):
        for symbol in args.symbols.split(','):
            jobs.append((mode, symbol, args.latency, 1.0, 'base'))
    books = _run_jobs(args, config, jobs)
    sensitivity = []
    if args.sensitivity:
        sens_jobs = []
        for mode in args.modes.split(','):
            for symbol in args.symbols.split(','):
                for latency in (50, 150, 300):
                    if latency == args.latency:
                        continue
                    sens_jobs.append((mode, symbol, latency, 1.0, f'latency_{latency}ms'))
                sens_jobs.append((mode, symbol, args.latency, 1.25, 'costs_+25pct'))
        sensitivity = _run_jobs(args, config, sens_jobs)
    report = dict(
        protocol=PROTOCOL,
        built=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        first=args.first, last=args.last, equity=args.equity,
        books=books, sensitivity=sensitivity,
        notes=(
            'Walk-forward uses a 6-month warmup then 3-month unseen windows. '
            'Hyperparameters were frozen before OOS scoring. Online model updates continue '
            'during OOS with the frozen learning rule. Costs use bid/ask fills, configured '
            'commission, latency and slippage. The $40 path uses minimum-lot cash results. '
            'Ruin means equity falling below the margin needed for 0.01 lot at the assumed leverage.'
        ),
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    Path(str(out) + '.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    Path(str(out) + '.md').write_text(render_markdown(report), encoding='utf-8')
    print(render_markdown(report))
    return report


if __name__ == '__main__':
    main()
