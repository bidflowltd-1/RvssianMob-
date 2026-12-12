import unittest
from unittest.mock import patch

from intraday_scalp import SWEEP, latest_plan
from scalp import Candle, DAY
from scalp_review import order_review, replay_day


class ScalpReviewTests(unittest.TestCase):
    def test_review_limits_history_and_separates_final_week(self):
        end = 40*DAY
        bars = [Candle(i*DAY,100,101,99,100,.1) for i in range(42)]
        with patch('scalp_review.replay_day',return_value=([-.2],0)):
            review = order_review(bars,end)
        stats = review['variants']['intraday']
        self.assertEqual(review['days'],30)
        self.assertEqual(stats['earlier']['trades'],23)
        self.assertEqual(stats['recent']['trades'],7)
        self.assertEqual(stats['health_trades'],10)
        self.assertAlmostEqual(stats['health_r'],-2.3)
        self.assertTrue(stats['weak'])

    def test_missing_exit_minutes_do_not_create_a_win(self):
        bars = [Candle(t,100,101,99,100,.01) for t in (0,60,180)]
        bars[-1] = Candle(180,100,105,99,104,.01)
        plan = dict(time=0,direction=1,stop=98,target=104,zone=(99,101),atr=1)
        with patch('scalp_review.strategy_plans',return_value=[plan]):
            self.assertEqual(replay_day(bars,0,'intraday'),([],1))

    def test_sweep_requires_closed_reclaim_and_following_minute(self):
        start = 6*3600
        bars = []
        for i in range(60):
            price = 110 if i<30 else 100
            bars.append(Candle(start+60*i,price,price+1,price-1,price,.02))
        for i in range(5):
            bars.append(Candle(7*3600+60*i,99,100,98,99.5,.02))
        self.assertIsNone(latest_plan(bars,SWEEP))
        bars.append(Candle(7*3600+300,99.5,101,99,100.5,.02))
        plan = latest_plan(bars,SWEEP)
        self.assertEqual(plan['direction'],1)
        self.assertEqual(plan['target'],111)
        self.assertIsNone(latest_plan(bars[1:],SWEEP))
