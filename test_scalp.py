import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from market_sessions import session, session_totals
from scalp_feed import reserve_signal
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
        self.assertEqual(result['allowed'],['fib-balanced'])
        self.assertEqual(result['variants']['fib-balanced']['net_r'],12)

    def test_m1_replay_charges_spread_and_checks_stop_first(self):
        bars=[Candle(0,100,101,99.5,100,.1),Candle(60,100,105,98,102,.1)]
        setup=dict(direction=1, stop=99, target=103, zone=(99.9,100.2))
        self.assertEqual(trade_outcome(bars,0,setup,len(bars),period=60,max_hold=12)['reason'],'stop')
        self.assertIsNone(trade_outcome(bars,0,setup,len(bars)))

    def test_daily_signal_cap_survives_new_connections(self):
        with TemporaryDirectory() as folder:
            database=Path(folder)/'signals.sqlite'
            account=('Demo',55)
            for i in range(5):
                self.assertEqual(reserve_signal(database,account,i*60,True),(True,i+1))
            self.assertEqual(reserve_signal(database,account,4*60,True),(True,5))
            self.assertEqual(reserve_signal(database,account,5*60,True),(False,5))
            self.assertEqual(reserve_signal(database,account,DAY,True),(True,1))

    def test_session_reports_setup_frequency_and_profit_independently(self):
        asia=3600
        overlap=13*3600
        totals=session_totals([asia,asia,overlap],[(asia,-1),(overlap,2)])
        self.assertEqual(totals[session(asia)]['setups'],2)
        self.assertEqual(totals[session(overlap)]['net_r'],2)

    def test_stale_market_keeps_only_historical_study_and_resets_on_account_switch(self):
        from scalp_feed import MarketFeed
        market=MarketFeed()
        market.account=('ExnessDemo',42)
        market.trendline={'as_of':60,'stats':{}}
        market.latest={'fib-balanced':{'direction':1}}
        feed={'account':42,'server':'ExnessDemo','sampled_at':120,'quotes':{'XAUUSDm':{'time_msc':60000}}}
        report=market.update(None,feed,'XAUUSDm')
        self.assertEqual(report['trendline'],market.trendline)
        self.assertFalse(report['trendline_current'])
        self.assertEqual(report['signals'],{})
        feed['account']=43
        report=market.update(None,feed,'XAUUSDm')
        self.assertIsNone(report['trendline'])
        self.assertEqual(report['signals'],{})
