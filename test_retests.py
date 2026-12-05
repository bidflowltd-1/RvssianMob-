import unittest
from random import Random
from pathlib import Path
from tempfile import TemporaryDirectory

from analyzer import Candle, LOOKBACK, M15, SETUPS, retest_signals, replay, signal
from outcome_model import learn_setups
from strategies import StrategyBook


def detect(bars):
    breaks = [signal(bars[i-LOOKBACK:i], bars[i], SETUPS[0])
              for i in range(LOOKBACK, len(bars))]
    return list(retest_signals(bars, breaks))


class RetestTests(unittest.TestCase):
    def setUp(self):
        self.bars = [Candle(i*M15, 100, 101, 99, 100, .02) for i in range(20)]
        self.bars.extend([Candle(20*M15, 100, 103.2, 99.9, 103, .02),
                          Candle(21*M15, 103, 103.6, 102, 103.3, .02),
                          Candle(22*M15, 101.5, 102.8, 100.8, 102.6, .02)])

    def test_first_revisit_uses_original_level_on_both_sides(self):
        for side in (1, -1):
            bars = self.bars if side == 1 else [
                Candle(b.time, 200-b.open, 200-b.low, 200-b.high, 200-b.close, b.spread)
                for b in self.bars]
            signals = detect(bars + [bars[-1]._replace(time=23*M15)])
            self.assertEqual([s.get('direction') for s in signals], [None, None, side, None])
            evidence = signals[2]['retest']
            self.assertEqual((evidence['level'], evidence['age'], evidence['breakout_time']),
                             (100+side, 2, 20*M15))
            self.assertAlmostEqual(evidence['touch_atr'], -.1)

    def test_failed_first_touch_cannot_be_reused(self):
        for failed in (self.bars[-1]._replace(low=99), self.bars[-1]._replace(close=101.1)):
            result = detect(self.bars[:-1] + [failed, self.bars[-1]._replace(time=23*M15)])
            self.assertEqual(result[-2]['rejection'], 'entry_filter')
            self.assertNotIn('direction', result[-1])

    def test_breakout_must_leave_touch_band_before_retest(self):
        shallow = self.bars[20]._replace(high=101.3,close=101.25)
        bars = self.bars[:20]+[shallow,self.bars[-1]._replace(time=21*M15)]
        self.assertEqual(signal(bars[:20],shallow,SETUPS[0])['side'],'BUY')
        self.assertNotIn('direction',detect(bars)[-1])

    def test_expired_and_gapped_levels_are_discarded(self):
        quiet = self.bars[-2]
        expired = self.bars[:21] + [quiet._replace(time=i*M15) for i in range(21,29)]
        self.assertNotIn('direction', detect(expired+[self.bars[-1]._replace(time=29*M15)])[-1])
        self.assertNotIn('direction', detect(self.bars[:-1]+[self.bars[-1]._replace(time=24*M15)])[-1])
        self.assertNotIn('direction', detect([b._replace(time=b.time-M15) for b in self.bars[:10]]
                                             + self.bars[10:])[-1])

    def test_retest_learning_is_independent_of_future_candles(self):
        rng = Random(24)
        bars = []
        price = 100.
        for i in range(4000):
            close = price + rng.uniform(-1, 1)
            bars.append(Candle(i*M15, price, max(price,close)+rng.random()/3,
                               min(price,close)-rng.random()/3, close, .01))
            price = close
        setups = detect(bars)
        first = detect(bars[:2500])
        self.assertEqual(first, setups[:len(first)])
        forecasts, model = learn_setups(bars, setups, LOOKBACK, retest=True)
        previous, _ = learn_setups(bars[:2500], first, LOOKBACK, retest=True)
        self.assertEqual(previous, forecasts[:len(first)])
        self.assertGreater(model['resolved'], 10)
        self.assertEqual(len(model['weights']), 11)
        stats = replay(bars, setups, LOOKBACK, len(bars), retest_regimes=True)
        self.assertGreater(stats['trades'],0)
        for key in ('trades','target_hits','net_r'):
            self.assertAlmostEqual(sum(group[key] for group in stats['regimes'].values()), stats[key])

    def test_restore_previous_revision_restores_entry_set(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/'strategies.json'
            book = StrategyBook(path)
            rules = dict(book.active()['rules'], engine='patterns')
            book.create('Original patterns', rules)
            with self.assertRaises(ValueError):
                book.create('Invalid selection', dict(rules, include_retests='false'))
            book.create('With retests', dict(rules, include_retests=True))
            restored = StrategyBook(path)
            self.assertTrue(restored.active()['rules']['include_retests'])
            self.assertFalse(restored.rollback()['rules'].get('include_retests',False))

