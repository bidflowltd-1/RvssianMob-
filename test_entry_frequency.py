"""Adaptive Main pattern fallback and Scalp compression overlay."""
import unittest
from unittest.mock import patch

from execution import choose_pattern
from outcome_model import learn_setups
from patterns import MIN_MATCHES
from scalp import COMPRESSION, DAY, allowed_variants, daily_review
from analyzer import Candle, LOOKBACK, SETUPS, signal


def winning_breakouts(cycles=180):
    bars = []
    price = 2000.0
    stamp = 0
    for _ in range(cycles):
        for _ in range(20):
            close = price + 0.05
            bars.append(Candle(stamp, price, close + 0.2, price - 0.2, close, 0.12))
            price = close
            stamp += 900
        close = price + 8
        bars.append(Candle(stamp, price, close + 0.3, price - 0.2, close, 0.12))
        price = close
        stamp += 900
        for _ in range(8):
            close = price + 3
            bars.append(Candle(stamp, price, close + 0.2, price - 0.1, close, 0.12))
            price = close
            stamp += 900
    setups = [signal(bars[i - LOOKBACK:i], bars[i], SETUPS[0]) for i in range(LOOKBACK, len(bars))]
    return bars, setups


class MainAdaptivePatternTests(unittest.TestCase):
    def test_thin_pattern_sample_does_not_block_when_other_gates_pass(self):
        bars, setups = winning_breakouts()
        forecasts, _ = learn_setups(bars, setups, LOOKBACK, symbol='XAUUSDm')
        thin = [
            row for row in forecasts
            if row.get('checks') and row['checks']['history'] and row['checks']['costs']
            and row['checks']['probability'] and (row.get('pattern') or {}).get('matches', 0) < MIN_MATCHES
        ]
        self.assertTrue(thin)
        for row in thin:
            self.assertTrue(row['checks']['patterns'])
            self.assertTrue(row['qualified'])
            self.assertNotEqual(row.get('blocked_by'), 'patterns')

    def test_complete_adverse_pattern_sample_still_blocks(self):
        bars, setups = winning_breakouts()
        adverse_pattern = dict(qualified=False, matches=24, mean_r=-0.2, target_rate=0.1,
                               reason='Similar historical patterns have non-positive average net return.')
        with patch('outcome_model.PatternMemory.search', return_value=adverse_pattern):
            forecasts, _ = learn_setups(bars, setups, LOOKBACK, symbol='XAUUSDm')
        adverse = [
            row for row in forecasts
            if row.get('checks') and row['checks']['history'] and row['checks']['costs']
            and row['checks']['probability']
        ]
        self.assertTrue(adverse)
        for row in adverse:
            self.assertFalse(row['checks']['patterns'])
            self.assertEqual(row.get('blocked_by'), 'patterns')
            self.assertFalse(row['qualified'])

    def test_choose_pattern_trusts_adaptive_assessment(self):
        signal = dict(direction=1, side='BUY', time=900, atr=1, zone=[99, 101], stop=98, target=103,
                      why='Thin pattern sample.',
                      assessment=dict(qualified=True, probability=.4, baseline=.3,
                                      decision_probability=.4, probability_floor=.3,
                                      pattern=dict(qualified=False, matches=11, target_rate=.27)))
        report = dict(account=1, server='backtest', last=900, context={'H1': 1, 'H4': 1},
                      strategies=[dict(name='Range breakout', signal=signal)])
        chosen, _ = choose_pattern(report, (1, 'backtest'), now=1800, symbol='XAUUSDm',
                                   enabled_setups=['Range breakout'])
        self.assertEqual(chosen['name'], 'Range breakout')

    def test_choose_pattern_still_requires_assessment_qualification(self):
        signal = dict(direction=1, side='BUY', time=900, atr=1, zone=[99, 101], stop=98, target=103,
                      why='Costs failed.',
                      assessment=dict(qualified=False, probability=.4, baseline=.3,
                                      pattern=dict(qualified=True, matches=20, target_rate=.4)))
        report = dict(account=1, server='backtest', last=900, context={'H1': 1, 'H4': 1},
                      strategies=[dict(name='Range breakout', signal=signal)])
        chosen, reason = choose_pattern(report, (1, 'backtest'), now=1800, symbol='XAUUSDm',
                                        enabled_setups=['Range breakout'])
        self.assertIsNone(chosen)
        self.assertIn('Costs failed', reason)


class ScalpCompressionOverlayTests(unittest.TestCase):
    def test_profitable_compression_sample_is_allowed_without_the_fib_win_rate(self):
        day = 30 * DAY
        fib = [{'closed': day - 1, 'net_r': -0.2} for _ in range(12)]
        compression = [{'closed': day - 1, 'net_r': 0.4} for _ in range(4)]
        result = daily_review({'fib-balanced': fib, 'fib-deep': [], COMPRESSION: compression}, day)
        self.assertIsNone(result['preferred'])
        self.assertEqual(result['allowed'], [COMPRESSION])
        self.assertTrue(result['variants'][COMPRESSION]['overlay'])
        self.assertEqual(allowed_variants(result), [COMPRESSION])

    def test_losing_or_thin_compression_sample_stays_blocked(self):
        day = 30 * DAY
        thin = [{'closed': day - 1, 'net_r': 0.5} for _ in range(3)]
        losing = [{'closed': day - 1, 'net_r': -0.3} for _ in range(6)]
        self.assertEqual(daily_review({COMPRESSION: thin}, day)['allowed'], [])
        self.assertEqual(daily_review({COMPRESSION: losing}, day)['allowed'], [])

    def test_overlay_keeps_the_existing_preferred_fib_variant(self):
        day = 30 * DAY
        fib = [{'closed': day - 1, 'net_r': 1} for _ in range(12)]
        compression = [{'closed': day - 1, 'net_r': 0.4} for _ in range(4)]
        result = daily_review({'fib-balanced': fib, 'fib-deep': [], COMPRESSION: compression}, day)
        self.assertEqual(result['preferred'], 'fib-balanced')
        self.assertEqual(result['allowed'], ['fib-balanced', COMPRESSION])


if __name__ == '__main__':
    unittest.main()
