import unittest
from unittest.mock import patch
from scalp import Candle, all_plans
from scalp_feed import MarketFeed
from live_feed import combine


class Diagnostics(unittest.TestCase):
    def test_trace_matches_engine_and_price_filter(self):
        bars=[Candle(i*60,98,99,97,98,.01) for i in range(200,600)]
        bars[-1]=Candle(35940,98,101,97,100,.01)
        swing=dict(direction=1,low=dict(time=34200,price=90),high=dict(time=35700,price=110))
        trace={}
        with patch('scalp.track_swings',side_effect=lambda frame:[swing]*len(frame)):
            actual=list(all_plans(bars,True,trace))
            self.assertEqual(actual,list(all_plans(bars,True)))
        self.assertEqual(trace['trends'],[1,1])
        self.assertTrue(trace['m1'] and trace['m2'])
        self.assertAlmostEqual(trace['retrace'],.65)
        market=MarketFeed()
        market.account=('Demo',42)
        market.minute=36000
        market.trace=trace
        market.latest={key:p for _,key,p in actual}
        sample=dict(server='Demo',account=42,sampled_at=36000,
                    quotes={'BTCUSDm':dict(time_msc=36000000,bid=120,ask=120.01)})
        report=market.update(None,sample,'BTCUSDm')
        self.assertIn('outside',report['blocked']['fib-balanced'])
        self.assertFalse(report['signals'])

    def test_delayed_or_busy_never_exposes_old_signal(self):
        quote=dict(account=42,server='Demo',sampled_at=36000)
        analysis=dict(quote,reader_running=True,scalp={'markets':{'BTCUSDm':{}}})
        self.assertEqual(combine(quote,analysis)['scalp_reader_state'],'current')
        for state,change in [('busy',dict(busy=True,error='busy')),('delayed',dict(sampled_at=35996))]:
            result=combine(quote,dict(analysis,**change))
            self.assertEqual(result['scalp_reader_state'],state)
            self.assertNotIn('markets',result['scalp'])
