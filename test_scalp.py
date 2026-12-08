import unittest
from scalp import Candle, DAY, aggregate, daily_review
from outcome_model import trade_outcome


class ScalpTests(unittest.TestCase):
    def test_aggregation_excludes_partial_and_missing_buckets(self):
        bars = [Candle(t,100,101,99,100,.1) for t in (0,60,120,180,300,360)]
        self.assertEqual([bar.time for bar in aggregate(bars,2)],[0,120])
        self.assertEqual([bar.time for bar in aggregate(bars,3)],[0])

    def test_new_day_review_uses_only_prior_completed_trades(self):
        day=30*DAY
        rows=[{'closed': day-1, 'net_r': 1} for _ in range(12)]
        rows.extend([{'closed': day, 'net_r': -99},{'closed': day-21*DAY,'net_r': -99}])
        result=daily_review({'fib-balanced': rows, 'fib-deep': []},day)
        self.assertEqual(result['preferred'],'fib-balanced')
        self.assertEqual(result['variants']['fib-balanced']['net_r'],12)

    def test_m1_replay_charges_spread_and_checks_stop_first(self):
        bars=[Candle(0,100,101,99.5,100,.1),Candle(60,100,105,98,102,.1)]
        setup=dict(direction=1, stop=99, target=103, zone=(99.9,100.2))
        self.assertEqual(trade_outcome(bars,0,setup,len(bars),period=60,max_hold=12)['reason'],'stop')
        self.assertIsNone(trade_outcome(bars,0,setup,len(bars)))
