import unittest
from unittest.mock import patch, Mock
from types import SimpleNamespace as Row
from test_execution import FakeMT5
from broker import MT5Broker
from demo_execution import run, MAGIC
from market_clock import read_candle_clock

class DemoChecks(unittest.TestCase):
    def setUp(self):
        clock=patch('time.time',return_value=3651)
        clock.start()
        self.addCleanup(clock.stop)
        self.b=object.__new__(MT5Broker)
        self.b.symbol='XAUUSDm'
        m=self.b.mt5=FakeMT5()
        m.ACCOUNT_TRADE_MODE_DEMO=0
        m.account.trade_mode=0
        m.TIMEFRAME_M1=1
        self.m=m
        self.state=dict(max_lots=1,daily_limit=1,risk_percent=.5)
        self.plan=dict(time=3540,entry=100.01,zone=[100,100.2],direction=1,stop=99,target=102)
        self.report=dict(daily_count=1,signals={'fib-balanced':self.plan},review=dict(preferred='fib-balanced'))
        self.feed=dict(account=123,server='Exness-test',sampled_at=3651,scalp=self.report)
        self.account=(123,'Exness-test')
        self.save=Mock()
    def attempt(self):
        return run(self.b,self.account,self.feed,'daily',3599,self.state,self.save,Mock())
    def test_single_entry(self):
        self.attempt()
        self.attempt()
        self.assertEqual(len(self.m.sent),1)
        self.assertEqual(self.m.sent[0]['sl'],99)
        self.assertEqual(self.m.sent[0]['tp'],102)
        self.save.assert_called_once()
    def test_real(self):
        self.m.account.trade_mode=2
        with self.assertRaises(RuntimeError):self.attempt()
        self.assertFalse(self.m.sent)
    def test_switch_at_save(self):
        self.save.side_effect=lambda:setattr(self.m.account,'trade_mode',2)
        with self.assertRaises(RuntimeError):self.attempt()
        self.assertFalse(self.m.sent)
    def test_no_signal_or_wrong_feed(self):
        for k,v in [('account',999),('sampled_at',3600),('stale',True)]:
            with patch.dict(self.feed,{k:v}):self.attempt()
        self.report['review']['preferred']=None
        self.attempt()
        self.assertFalse(self.m.sent)
    def test_stale_and_spread(self):
        self.m.tick.time=3599
        with self.assertRaises(RuntimeError):self.attempt()
        self.m.tick.time=3651
        self.m.tick.bid=99.7
        with self.assertRaises(RuntimeError):self.attempt()
        self.assertFalse(self.m.sent)
    def test_timeout(self):
        self.m.positions=[Row(ticket=i,magic=magic,comment='Aurum scalp demo',time=2880,type=0,volume=.1) for i,magic in enumerate([123,MAGIC])]
        self.m.copy_rates_from_pos=lambda *args:[dict(time=t) for t in range(2880,3600,60)]
        self.b.close_expired_patterns(MAGIC,self.account,scalp_demo=True)
        self.assertEqual([x['position'] for x in self.m.sent],[1])
    def test_rollover(self):
        self.m.copy_rates_from_pos=Mock(side_effect=[[dict(time=1800),dict(time=2700)],[dict(time=2700),dict(time=3600)]])
        with patch('time.time',return_value=3601):
            self.m.tick.time=3600
            self.assertTrue(read_candle_clock(self.m,'XAUUSDm')['ready'])
    def test_stale_stays_blocked(self):
        self.m.copy_rates_from_pos=lambda *args:[dict(time=2700),dict(time=3600)]
        self.m.tick.time=3601
        self.assertFalse(read_candle_clock(self.m,'XAUUSDm')['ready'])
    def test_existing_position_is_a_wait(self):
        self.m.positions=[Row(ticket=1)]
        self.assertIn('Waiting',self.attempt())
        self.assertFalse(self.m.sent)
        self.save.assert_not_called()
    def test_previous_minute_never_enters(self):
        self.plan['time']=3480
        self.attempt()
        self.assertFalse(self.m.sent)
