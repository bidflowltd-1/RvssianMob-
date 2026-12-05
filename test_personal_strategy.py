import unittest

from analyzer import Candle
from personal_strategy import evaluate, History, estimate


class PersonalStrategyTests(unittest.TestCase):
    @staticmethod
    def candles(count):
        return [Candle(i * 900, 100, 101.2, 99.9, 100, 0) for i in range(count)]

    def test_forecast_learns_only_after_exit(self):
        bars = self.candles(150)
        setup = dict(direction=1, side="BUY", stop=99, target=102, zone=[99.9, 100.1])
        candidates = {i: [("breakout", setup, None)] for i in range(150)}
        for length in (1, 2, 60, 120):
            snapshot, _ = evaluate(bars[:length], candidates, 0)
            self.assertEqual(snapshot["resolved"], length - 1)
        # Replacing the last candle's range can alter an earlier label,
        # while the decision made at the previous close remains reproducible.
        neutral = [b._replace(high=100.1) for b in bars[:10]]
        pending, _ = evaluate(neutral, candidates, 0)
        self.assertEqual(pending["resolved"], 0)
        closed, _ = evaluate(neutral + [bars[10]], candidates, 0)
        self.assertEqual(closed["resolved"], 10)

    def test_competing_setups_choose_before_fill_and_keep_one_position(self):
        bars = self.candles(110)
        buy = dict(direction=1, side="BUY", stop=99, target=102, zone=[99.9, 100.1])
        candidates = {
            i: [("breakout", buy, None), ("sweep", buy, None)] for i in range(110)
        }
        result, ledger = evaluate(bars, candidates, 0)
        entries = [t for t, _ in ledger["all_1r"]]
        self.assertTrue(entries)
        self.assertTrue(all(b - a >= 1800 for a, b in zip(entries, entries[1:])))
        candidates = {
            1: [("breakout", dict(buy, zone=[102, 103]), None), ("sweep", buy, None)]
        }
        self.assertEqual(
            evaluate(bars, candidates, 0)[0]["results"]["all_1r"]["trades"], 0
        )
        self.assertEqual(result["results"]["aurum_qualified"]["trades"], 0)

    def test_pooling_excludes_group_from_prior(self):
        group = History(12, 12, 12.0)
        p, mean = estimate(group, group)
        self.assertAlmostEqual(p, 24 / 36)
        self.assertAlmostEqual(mean, 12 / 36)
