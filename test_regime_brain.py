"""Regime labels, lagged macro features and model causality."""
import unittest
from datetime import datetime, timezone

from analyzer import Candle
from regime_brain import (FEATURE_NAMES, MacroStore, NetReturnModel, allow_trade,
                          classify_regime, feature_vector, lagged_change)


def bars(count, start=1_704_067_200, drift=0.4, width=1.2):
    rows = []
    price = 2000.0
    for i in range(count):
        close = price + drift
        rows.append(Candle(start + i * 900, price, max(price, close) + width,
                           min(price, close) - width, close, 0.16))
        price = close
    return rows


def choppy(count, start=1_704_067_200):
    rows = []
    price = 2000.0
    for i in range(count):
        close = price + (1.5 if i % 2 == 0 else -1.5)
        rows.append(Candle(start + i * 900, price, max(price, close) + 0.3,
                           min(price, close) - 0.3, close, 0.16))
        price = close
    return rows


class RegimeClassificationTests(unittest.TestCase):
    def test_trending_series_is_labelled_trend(self):
        candles = bars(80, drift=1.2, width=0.4)
        label = classify_regime(candles, 79)
        self.assertEqual(label['trend'], 'trend')
        self.assertIn(label['volatility'], ('high', 'low'))
        self.assertTrue(label['label'].startswith('trend_'))

    def test_choppy_series_is_labelled_range(self):
        candles = choppy(80)
        label = classify_regime(candles, 79)
        self.assertEqual(label['trend'], 'range')

    def test_classification_ignores_future_bars(self):
        candles = bars(90, drift=1.0)
        first = classify_regime(candles[:80], 79)
        second = classify_regime(candles, 79)
        self.assertEqual(first['label'], second['label'])
        self.assertEqual(first['adx'], second['adx'])
        self.assertEqual(first['efficiency'], second['efficiency'])


class MacroCausalityTests(unittest.TestCase):
    def test_lagged_change_ignores_same_day_and_future_prints(self):
        day = int(datetime(2025, 6, 11, tzinfo=timezone.utc).timestamp())
        series = [(day - 86400 * i, 100.0 + i) for i in range(10, 0, -1)]
        series.append((day, 999.0))
        series.append((day + 86400, 1000.0))
        change = lagged_change(series, day + 3600, lag_days=1)
        known = [item for item in series if item[0] <= day - 86400]
        expected = (known[-1][1] - known[-6][1]) / abs(known[-6][1])
        self.assertAlmostEqual(change, expected)
        self.assertNotAlmostEqual(change, (999.0 - known[-6][1]) / abs(known[-6][1]))

    def test_feature_vector_is_stable_when_future_macro_arrives(self):
        candles = bars(80)
        day = candles[79].time
        past = [(day - 86400 * i, 120.0 - 0.1 * i) for i in range(12, 0, -1)]
        future = past + [(day + 86400, 80.0)]
        left, _ = feature_vector(candles, 79, macro=MacroStore(past, past))
        right, _ = feature_vector(candles, 79, macro=MacroStore(future, future))
        self.assertEqual(left, right)
        self.assertEqual(len(left), len(FEATURE_NAMES))


class ModelCausalityTests(unittest.TestCase):
    def test_untrained_model_does_not_gate(self):
        model = NetReturnModel()
        self.assertIsNone(model.predict([1.0] * len(FEATURE_NAMES)))
        self.assertTrue(allow_trade(None, shadow=False))
        self.assertTrue(allow_trade(-1.0, shadow=True))
        self.assertFalse(allow_trade(-0.1, shadow=False))

    def test_fit_uses_only_supplied_rows(self):
        model = NetReturnModel()
        rows = []
        for i in range(50):
            features = [1.0] + [0.1 * ((i + k) % 5) for k in range(len(FEATURE_NAMES) - 1)]
            rows.append((features, 0.2 if features[1] > 0.2 else -0.1))
        model.fit(rows)
        self.assertTrue(model.trained)
        later = NetReturnModel()
        later.fit(rows[:40])
        # Extra future rows can change weights; the first fit must not see them.
        self.assertEqual(model.n, 50)
        self.assertEqual(later.n, 40)
        self.assertNotEqual(model.weights, later.weights)


if __name__ == '__main__':
    unittest.main()
