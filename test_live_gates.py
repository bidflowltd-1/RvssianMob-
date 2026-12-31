"""Live gate recalibration, per-symbol setup config, and adaptive deviation."""
import unittest
from analyzer import Candle, LOOKBACK, SETUPS, signal
from broker import DEVIATION_LIMITS, order_deviation, typical_conditions_from_bars
from execution import choose_pattern
from outcome_model import MIN_RESOLVED, MIN_SCORED_FORECASTS, learn_setups, training_readiness
from patterns import required_rate
from strategies import DEFAULT_ENABLED_SETUPS, enabled_setups_for
from walk_forward import DEFAULT_ACCOUNT, deviation_distribution


class GateCalibrationTests(unittest.TestCase):
    def test_history_minimum_matches_the_scoring_start(self):
        self.assertEqual(MIN_RESOLVED, 40)
        self.assertEqual(MIN_SCORED_FORECASTS, 40)
        ready = training_readiness(dict(outcome_model=dict(
            resolved=40, recent=dict(scored=40, brier=.22, baseline_brier=.21, expectancy_r=.05))))
        self.assertTrue(ready['checks']['history'])
        self.assertFalse(ready['checks']['model_quality'])
        self.assertTrue(ready['model_ready'])

    def test_model_that_loses_to_baseline_does_not_block_by_itself(self):
        bars = []
        price = 2000.0
        for i in range(5000):
            # Periodic wide directional closes create resolvable range breakouts.
            drift = 6.0 if i % 35 == 0 else ((i % 7) - 3) * 0.35
            close = price + drift
            bars.append(Candle(i * 900, price, max(price, close) + 0.8, min(price, close) - 0.8, close, 0.16))
            price = close
        setups = [signal(bars[i - LOOKBACK:i], bars[i], SETUPS[0]) for i in range(LOOKBACK, len(bars))]
        forecasts, model = learn_setups(bars, setups, LOOKBACK, symbol='XAUUSDm')
        scored = [row for row in forecasts if row.get('checks')]
        self.assertGreaterEqual(model['resolved'], MIN_RESOLVED)
        blocked_only_by_quality = [
            row for row in scored
            if row['checks']['history'] and not row['checks']['model_quality'] and row.get('blocked_by') == 'model_quality'
        ]
        self.assertEqual(blocked_only_by_quality, [])
        fallback = [row for row in scored if row['checks']['history'] and not row['checks']['model_quality']]
        for row in fallback:
            self.assertEqual(row['decision_probability'], row['baseline'])
            self.assertNotEqual(row.get('blocked_by'), 'model_quality')

    def test_pattern_threshold_follows_the_causal_baseline(self):
        self.assertEqual(required_rate('XAUUSDm', 0.25), 0.25)
        self.assertLess(required_rate('XAUUSDm', 0.25), required_rate('XAUUSDm'))


class StrategyConfigTests(unittest.TestCase):
    def test_default_book_is_gold_range_breakout_only(self):
        self.assertEqual(enabled_setups_for({}, 'XAUUSDm'), ['Range breakout'])
        self.assertEqual(enabled_setups_for({}, 'BTCUSDm'), [])
        self.assertEqual(DEFAULT_ACCOUNT['enabled_setups'], DEFAULT_ENABLED_SETUPS)
        self.assertEqual(DEFAULT_ACCOUNT['symbols'], ['XAUUSDm'])

    def test_disabled_setups_are_skipped_even_when_qualified(self):
        signal = dict(direction=1, side='BUY', time=900, atr=1, zone=[99, 101], stop=98, target=103,
                      why='Qualified.', assessment=dict(qualified=True, probability=.6, baseline=.4,
                                                       decision_probability=.6, probability_floor=.4,
                                                       pattern=dict(qualified=True)))
        report = dict(account=1, server='backtest', last=900, context={'H1': 1, 'H4': 1},
                      strategies=[dict(name='Liquidity sweep', signal=signal)])
        chosen, reason = choose_pattern(report, (1, 'backtest'), now=1800, symbol='XAUUSDm',
                                        enabled_setups=['Range breakout'])
        self.assertIsNone(chosen)
        self.assertIn('disabled', reason)
        chosen, _ = choose_pattern(report, (1, 'backtest'), now=1800, symbol='XAUUSDm',
                                   enabled_setups=['Liquidity sweep'])
        self.assertEqual(chosen['name'], 'Liquidity sweep')

    def test_retests_stay_off_unless_the_revision_enables_them(self):
        rules = dict(include_retests=False, symbols=['XAUUSDm'],
                     enabled_setups={'XAUUSDm': ['Range breakout', 'Breakout retest']})
        self.assertEqual(enabled_setups_for(rules, 'XAUUSDm'), ['Range breakout'])
        rules['include_retests'] = True
        self.assertEqual(enabled_setups_for(rules, 'XAUUSDm'), ['Range breakout', 'Breakout retest'])


class DeviationFormulaTests(unittest.TestCase):
    def test_gold_spread_no_longer_saturates_the_cap(self):
        typical = order_deviation('XAUUSDm', 0.001, 3.92, 0.16)
        quiet = order_deviation('XAUUSDm', 0.001, 2.0, 0.16)
        wide = order_deviation('XAUUSDm', 0.001, 8.0, 0.32)
        self.assertEqual(DEVIATION_LIMITS['XAUUSDm']['ceiling'], 80)
        self.assertGreater(typical, 10)
        self.assertLess(typical, 80)
        self.assertLessEqual(quiet, typical)
        self.assertGreaterEqual(wide, typical)
        self.assertLessEqual(wide, 80)

    def test_bitcoin_deviation_moves_with_relative_volatility(self):
        quiet = order_deviation('BTCUSDm', 0.01, 120, 12)
        typical = order_deviation('BTCUSDm', 0.01, 302.53, 28.81)
        stressed = order_deviation('BTCUSDm', 0.01, 700, 60)
        self.assertEqual(DEVIATION_LIMITS['BTCUSDm']['ceiling'], 1500)
        self.assertGreaterEqual(typical, quiet)
        self.assertLess(typical, 1500)
        self.assertEqual(stressed, 1500)

    def test_rolling_typicals_use_closed_bar_medians(self):
        bars = [Candle(i * 900, 100, 102, 99, 101, 0.16) for i in range(20)]
        atr, spread = typical_conditions_from_bars(bars)
        self.assertGreater(atr, 0)
        self.assertAlmostEqual(spread, 0.16)

    def test_distribution_reports_cap_share(self):
        trades = [dict(symbol='XAUUSDm', deviation=value) for value in (20, 33, 40, 80)]
        row = deviation_distribution(trades)['XAUUSDm']
        self.assertEqual(row['min'], 20)
        self.assertEqual(row['max'], 80)
        self.assertEqual(row['at_cap'], 1)
        self.assertAlmostEqual(row['cap_share'], 0.25)


if __name__ == '__main__':
    unittest.main()
