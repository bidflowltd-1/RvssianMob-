import math
import unittest

from analyzer import Candle
from btc_pullback import evaluate


class PullbackTests(unittest.TestCase):
    def test_raw_entries_count_once_and_shadow_waits_for_training(self):
        bars = []
        for i in range(700):
            close = 100+i*.08+2*math.sin(i*.5)
            opened = bars[-1].close if bars else close
            bars.append(Candle(i*900,opened,max(close,opened)+.2,min(close,opened)-.2,close,.02))
        report = evaluate(bars,200*900)
        self.assertGreater(report['all_aligned']['trades'],0)
        self.assertEqual(sum(row['trades'] for row in report['aligned_by_utc'].values()),
                         report['all_aligned']['trades'])
        self.assertLess(report['resolved'],100)
        self.assertEqual(report['selected']['trades'],0)

    def test_no_trend_yields_no_forecast(self):
        bars=[Candle(i*900,100,101,99,100,.02) for i in range(500)]
        report=evaluate(bars,300*900)
        self.assertEqual(report['latest']['side'],'WAIT')
        self.assertEqual(report['scored'],0)
        self.assertIsNone(report['brier'])
