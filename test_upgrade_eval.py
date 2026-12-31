"""Upgrade comparison stays causal and selects exits on the train window only."""
import unittest
from datetime import datetime, timezone

from analyzer import Candle
from upgrade_eval import compare_upgrades, run_gold_book, select_exit_variant
from walk_forward import DEFAULT_ACCOUNT, DEFAULT_COSTS, prepare_signals, walk_forward_windows


def ts(text):
    return int(datetime.strptime(text, '%Y-%m-%d %H:%M').replace(tzinfo=timezone.utc).timestamp())


def make_bars(count, start, drift=0.9, spread=0.12):
    bars = []
    value = 2000.0
    for i in range(count):
        close = value + ((i % 7) - 3) * drift
        bars.append(Candle(start + i * 900, value, max(value, close) + 0.5,
                           min(value, close) - 0.5, close, spread))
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


class UpgradeEvalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        frames = frames_from_m15(make_bars(2800, ts('2024-12-01 00:00')))
        cls.prepared = prepare_signals(frames, 'XAUUSDm')
        cls.windows = walk_forward_windows(frames['M15'][0].time, frames['M15'][-1].time, 1, 1)

    def test_exit_selection_uses_train_window_only(self):
        chosen, scores = select_exit_variant(self.prepared, self.windows, DEFAULT_COSTS, DEFAULT_ACCOUNT)
        self.assertEqual(len(scores), 6)
        self.assertIn(chosen, {row['variant'] for row in scores})
        train = run_gold_book(self.prepared, self.windows, DEFAULT_COSTS, DEFAULT_ACCOUNT,
                              qualified=False, score='train')
        for trade in train['trades']:
            self.assertLess(trade['entry_time'], self.windows[0]['train_end'])

    def test_news_blackout_never_increases_trade_count(self):
        base = run_gold_book(self.prepared, self.windows, DEFAULT_COSTS, DEFAULT_ACCOUNT, qualified=False)
        news = run_gold_book(self.prepared, self.windows, DEFAULT_COSTS, DEFAULT_ACCOUNT,
                             qualified=False, news=True)
        self.assertLessEqual(news['summary']['trades'], base['summary']['trades'])
        for trade in news['trades']:
            self.assertGreaterEqual(trade['entry_time'], self.windows[0]['test_start'])

    def test_compare_upgrades_reports_all_requested_books(self):
        report = compare_upgrades({'XAUUSDm': self.prepared}, self.windows, DEFAULT_COSTS, DEFAULT_ACCOUNT)
        for key in ('a_unfiltered', 'b_live_gates', 'c_news', 'c_live_news', 'd_best_exit', 'e_regime_gate', 'f_combined'):
            self.assertIn(key, report['books'])
        self.assertIn(report['defaults']['regime_mode'], ('shadow', 'gate'))
        self.assertEqual(len(report['exit_oos']), 6)


if __name__ == '__main__':
    unittest.main()
