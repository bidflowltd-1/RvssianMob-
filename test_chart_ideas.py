import unittest
from analyzer import Candle
from chart_ideas import discover
from execution import choose_pattern


class ChartIdeaTests(unittest.TestCase):
    def test_monotone_history_suggests_blocking_sells(self):
        bars = [Candle(900*i, 100+i, 101+i, 100+i, 101+i, 0) for i in range(1200)]
        report = discover(bars, 900)
        self.assertEqual(report['current'], 'UUU')
        self.assertTrue(report['idea']['confirmed'])
        self.assertEqual(report['idea']['side'], 'SELL')
        bars[-1] = bars[-1]._replace(time=bars[-1].time+900)
        self.assertIsNone(discover(bars, 900)['current'])

    def test_guard_explains_block(self):
        report = dict(account=1,server='demo',last=900,chart_study={'current':'DDD'},
                      strategies=[dict(name='Range breakout',signal={'side':'BUY'})])
        choice, why = choose_pattern(report,(1,'demo'),1800,guard=dict(motif='DDD',side='BUY'))
        self.assertIsNone(choice)
        self.assertIn('approved chart filter',why)
