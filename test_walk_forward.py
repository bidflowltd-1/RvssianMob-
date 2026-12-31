"""Causality, cost accounting and walk-forward split checks."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from analyzer import Candle, LOOKBACK, SETUPS, signal, structure_context
from broker import order_deviation
from forward_validation import evaluate_promotion
from history_data import aggregate_ticks, dedupe_bars, parse_timestamp, save_market
from outcome_model import learn_setups
from walk_forward import (DEFAULT_ACCOUNT, DEFAULT_COSTS, Book, adverse_slippage,
                          commission_cost, prepare_signals, run_combined, run_isolated,
                          size_volume, summarize_trades, swap_cost, walk_forward_windows,
                          window_for)


def ts(text):
    return int(datetime.strptime(text, '%Y-%m-%d %H:%M').replace(tzinfo=timezone.utc).timestamp())


def make_bars(count, start=1_704_067_200, period=900, price=2000.0, spread=0.16, drift=0.15):
    bars = []
    value = price
    for i in range(count):
        close = value + ((i % 7) - 3) * drift
        high = max(value, close) + 0.4
        low = min(value, close) - 0.4
        bars.append(Candle(start + i * period, value, high, low, close, spread))
        value = close
    return bars


def frames_from_m15(m15):
    def aggregate(period):
        groups = {}
        order = []
        for bar in m15:
            bucket = bar.time - bar.time % period
            if bucket not in groups:
                groups[bucket] = [bar.open, bar.high, bar.low, bar.close, bar.spread]
                order.append(bucket)
            else:
                row = groups[bucket]
                row[1] = max(row[1], bar.high)
                row[2] = min(row[2], bar.low)
                row[3] = bar.close
        return [Candle(bucket, *groups[bucket]) for bucket in order]
    return {'M15': m15, 'H1': aggregate(3600), 'H4': aggregate(14400)}


class WalkForwardSplitTests(unittest.TestCase):
    def test_train_then_unseen_test_then_roll(self):
        first = ts('2024-12-01 00:00')
        last = ts('2026-11-30 00:00')
        windows = walk_forward_windows(first, last, train_months=6, test_months=3)
        self.assertGreaterEqual(len(windows), 4)
        self.assertEqual(windows[0]['train_end'], windows[0]['test_start'])
        for earlier, later in zip(windows, windows[1:]):
            self.assertLessEqual(earlier['test_end'], later['test_start'])
            self.assertLess(earlier['train_end'], later['train_end'])
        for window in windows:
            self.assertLess(window['train_start'], window['train_end'])
            self.assertLess(window['test_start'], window['test_end'])
            self.assertIsNone(window_for(window['train_end'] - 1, windows) if window is windows[0] else None)
        self.assertIsNone(window_for(windows[0]['train_end'] - 900, windows))
        self.assertEqual(window_for(windows[0]['test_start'], windows)['index'], 1)

    def test_rejects_zero_length_windows(self):
        with self.assertRaises(ValueError):
            walk_forward_windows(0, 100, train_months=0, test_months=3)


class CausalityTests(unittest.TestCase):
    def test_out_of_order_month_overlap_is_sorted_without_lookahead_merge(self):
        bars = [
            Candle(1800, 2, 3, 1, 2.5, 0.1),
            Candle(900, 1, 2, 0.5, 1.5, 0.2),
            Candle(1800, 2.5, 4, 1.5, 3.0, 0.3),
        ]
        merged = dedupe_bars(bars)
        self.assertEqual([bar.time for bar in merged], [900, 1800])
        self.assertEqual(merged[1].high, 4)
        self.assertEqual(merged[1].close, 3.0)
        self.assertEqual(merged[1].spread, 0.1)

    def test_future_ticks_do_not_change_closed_bars(self):
        rows = [
            (ts('2025-01-02 00:00'), 2000.0, 2000.2),
            (ts('2025-01-02 00:10'), 2001.0, 2001.2),
            (ts('2025-01-02 00:14'), 1999.5, 1999.7),
        ]
        first = aggregate_ticks(rows)[2]['M15']
        later = aggregate_ticks(rows + [(ts('2025-01-02 00:16'), 2010.0, 2010.3)])[2]['M15']
        self.assertEqual(first[0], later[0])
        self.assertEqual(len(later), 2)

    def test_h1_confirmation_waits_for_the_hour_to_close(self):
        hourly = [Candle(i * 3600, 100, 101, 99, 100, 0.1) for i in range(24)]
        hourly[20] = Candle(20 * 3600, 100, 110, 99, 109, 0.1)
        before_close = structure_context(hourly, 3600, [20 * 3600])
        during_hour = structure_context(hourly, 3600, [20 * 3600 + 1800])
        after_close = structure_context(hourly, 3600, [21 * 3600])
        self.assertEqual(during_hour, before_close)
        self.assertIsNotNone(after_close[0])

    def test_future_m15_bars_do_not_change_earlier_forecasts(self):
        bars = make_bars(800, drift=0.8)
        setups = [signal(bars[i - LOOKBACK:i], bars[i], SETUPS[1]) for i in range(LOOKBACK, len(bars))]
        later, _ = learn_setups(bars, setups, LOOKBACK, symbol='XAUUSDm')
        earlier, _ = learn_setups(bars[:500], setups[:480], LOOKBACK, symbol='XAUUSDm')
        self.assertEqual(earlier, later[:480])

    def test_prepared_signals_are_stable_when_future_bars_are_appended(self):
        base = frames_from_m15(make_bars(900, drift=0.9))
        extra = frames_from_m15(make_bars(980, drift=0.9))
        first = prepare_signals(base, 'XAUUSDm')
        second = prepare_signals(extra, 'XAUUSDm')
        cut = first['candles'][400].time
        for name in SETUPS:
            left = [row['qualified'] for row in first['strategies'][name].values() if row['time'] <= cut]
            right = [row['qualified'] for row in second['strategies'][name].values() if row['time'] <= cut]
            self.assertEqual(left, right)


class CostAccountingTests(unittest.TestCase):
    def test_standard_commission_default_is_zero_and_raw_is_configurable(self):
        self.assertEqual(commission_cost('XAUUSDm', 0.2, DEFAULT_COSTS), 0.0)
        raw = json.loads(json.dumps(DEFAULT_COSTS))
        raw['commission_per_lot_side']['XAUUSDm'] = 3.5
        self.assertAlmostEqual(commission_cost('XAUUSDm', 0.2, raw), 1.4)

    def test_swap_charges_overnight_and_wednesday_triple_for_gold(self):
        opened = ts('2025-01-07 18:00')  # Tuesday
        closed = ts('2025-01-09 10:00')  # Thursday, crosses Tue 21:00 and Wed 21:00
        cost = swap_cost('XAUUSDm', 1, 1.0, opened, closed, DEFAULT_COSTS)
        self.assertAlmostEqual(cost, 47.66 + 47.66 * 3)
        short = swap_cost('XAUUSDm', -1, 1.0, opened, closed, DEFAULT_COSTS)
        self.assertEqual(short, 0.0)

    def test_btc_weekend_rollover_still_counts(self):
        opened = ts('2025-01-10 20:00')  # Friday
        closed = ts('2025-01-12 22:00')  # Sunday after 21:00
        cost = swap_cost('BTCUSDm', 1, 1.0, opened, closed, DEFAULT_COSTS)
        # Friday triple plus Saturday and Sunday nights.
        self.assertAlmostEqual(cost, 11.24 * 3 + 11.24 + 11.24)

    def test_intraday_trade_pays_no_swap(self):
        opened = ts('2025-01-08 10:00')
        closed = ts('2025-01-08 15:00')
        self.assertEqual(swap_cost('XAUUSDm', 1, 0.5, opened, closed, DEFAULT_COSTS), 0.0)

    def test_slippage_follows_live_atr_spread_deviation(self):
        quiet, quiet_dev = adverse_slippage('XAUUSDm', 0.2, 0.02, DEFAULT_COSTS)
        wide, wide_dev = adverse_slippage('XAUUSDm', 8.0, 0.4, DEFAULT_COSTS)
        self.assertEqual(quiet_dev, order_deviation('XAUUSDm', 0.001, 0.2, 0.02))
        self.assertEqual(wide_dev, order_deviation('XAUUSDm', 0.001, 8.0, 0.4))
        self.assertGreater(wide_dev, quiet_dev)
        self.assertLess(quiet_dev, 80)
        self.assertAlmostEqual(quiet, 0.5 * quiet_dev * 0.001)

    def test_sizing_includes_commission_and_swap(self):
        cheap = size_volume('XAUUSDm', 10000, 25, 2000.0, 1998.0, 1, DEFAULT_COSTS, 1.0)
        raw = json.loads(json.dumps(DEFAULT_COSTS))
        raw['commission_per_lot_side']['XAUUSDm'] = 3.5
        costly = size_volume('XAUUSDm', 10000, 25, 2000.0, 1998.0, 1, raw, 1.0)
        self.assertGreater(cheap, 0)
        self.assertLessEqual(costly, cheap)

    def test_spread_and_slippage_reduce_long_pnl(self):
        book = Book(DEFAULT_ACCOUNT, DEFAULT_COSTS)
        position = dict(symbol='XAUUSDm', strategy='Range breakout', side=1, volume=0.1,
                        entry=2000.30, stop=1998.0, target=2004.0, risk_cash=25.0, reserved=25.0,
                        entry_time=ts('2025-01-08 10:00'), entry_index=1, window='test',
                        deviation=10, mid_entry=2000.08, spread_cost=1.6, entry_slip_cash=0.5,
                        atr=2.0, mid_exit=lambda fill, reason, slip: fill + slip,
                        raw_entry=2000.16, raw_exit_price=lambda fill, reason: fill)
        book.open_position(position)
        trade = book.close_position('XAUUSDm', 2003.70, 'target', ts('2025-01-08 12:00'), 8, 0.0)
        self.assertLess(trade['net_cash'], trade['gross_cash'])
        self.assertGreater(trade['costs'], 0)
        self.assertAlmostEqual(trade['commission'], 0.0)


class AccountWideRiskTests(unittest.TestCase):
    def test_open_gold_risk_reduces_bitcoin_budget(self):
        book = Book(DEFAULT_ACCOUNT, DEFAULT_COSTS, account_wide=True)
        book.positions['XAUUSDm'] = dict(reserved=90.0, side=1, entry=2000.0, volume=0.1)
        allowed, equity = book.can_enter(ts('2025-01-08 10:00'), {'XAUUSDm': 2000.0})
        self.assertTrue(allowed)
        self.assertLess(book.risk_budget(equity), 25.0)

    def test_drawdown_breaker_blocks_new_entries(self):
        book = Book(DEFAULT_ACCOUNT, DEFAULT_COSTS, account_wide=True)
        book.can_enter(ts('2025-01-08 09:00'), {})
        book.balance = 9800.0
        allowed, _ = book.can_enter(ts('2025-01-08 10:00'), {})
        self.assertFalse(allowed)
        self.assertEqual(book.blocked['drawdown'], 1)


class SyntheticReplayTests(unittest.TestCase):
    def test_isolated_and_combined_runs_score_only_test_windows(self):
        frames = frames_from_m15(make_bars(2500, start=ts('2024-12-01 00:00'), drift=1.1, spread=0.12))
        prepared = {'XAUUSDm': prepare_signals(frames, 'XAUUSDm')}
        windows = walk_forward_windows(frames['M15'][0].time, frames['M15'][-1].time, 1, 1)
        isolated = run_isolated(prepared, windows, DEFAULT_COSTS, DEFAULT_ACCOUNT)
        combined = run_combined(prepared, windows, DEFAULT_COSTS, DEFAULT_ACCOUNT)
        for item in isolated.values():
            for trade in item['trades']:
                self.assertIsNotNone(trade['window'])
                self.assertGreaterEqual(trade['entry_time'], windows[0]['test_start'])
        for trade in combined['trades']:
            self.assertIsNotNone(trade['window'])
        summary = summarize_trades(combined['trades'], DEFAULT_ACCOUNT['equity'])
        self.assertEqual(summary['trades'], len(combined['trades']))

    def test_cached_fixture_round_trip(self):
        frames = frames_from_m15(make_bars(120, start=ts('2025-01-01 00:00')))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'XAUUSDm.json'
            save_market(path, 'XAUUSDm', frames, {'source': 'synthetic'})
            loaded = json.loads(path.read_text())
            self.assertEqual(loaded['symbol'], 'XAUUSDm')
            self.assertEqual(len(loaded['frames']['M15']), 120)


class PromotionGateTests(unittest.TestCase):
    def report(self, expectancy=0.2, trades=40, low=0.05, pf=1.4, dd=4.0, cost=0.2, window_net=1.0):
        summary = dict(trades=trades, expectancy_r=expectancy, profit_factor=pf,
                       max_drawdown_r=dd, cost_share=cost,
                       bootstrap_expectancy_r=dict(low=low, high=0.4, mean=expectancy))
        return dict(protocol='aurum-walk-forward-v1',
                    combined=dict(summary=summary, windows=[dict(trades=20, net_r=window_net),
                                                            dict(trades=20, net_r=window_net)]))

    def test_passing_frozen_results_clear_the_gate(self):
        decision = evaluate_promotion(self.report())
        self.assertTrue(decision['passed'])
        self.assertEqual(decision['failed'], [])

    def test_negative_or_thin_results_fail_the_gate(self):
        self.assertFalse(evaluate_promotion(self.report(expectancy=-0.1, low=-0.2, pf=0.8))['passed'])
        self.assertFalse(evaluate_promotion(self.report(trades=4))['passed'])
        self.assertIn('protocol', evaluate_promotion({'protocol': 'other', 'combined': {}})['failed'])

    def test_thresholds_are_configurable(self):
        decision = evaluate_promotion(self.report(trades=12), thresholds={'min_oos_trades': 10})
        self.assertTrue(decision['checks']['trades'])


class TimestampTests(unittest.TestCase):
    def test_exness_timestamp_parser(self):
        expected = int(datetime(2025, 11, 2, 23, 1, 30, tzinfo=timezone.utc).timestamp())
        self.assertEqual(parse_timestamp('2025-11-02 23:01:30.013Z'), expected)


if __name__ == '__main__':
    unittest.main()
