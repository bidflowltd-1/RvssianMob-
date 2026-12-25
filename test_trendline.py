import unittest
from dataclasses import replace
from scalp import Candle
from trendline import inspect_line, replay, snapshot


def rising():
    bars=[]
    for k in range(80):
        base=100+k*.1
        bars.append(Candle(k*60,base+.8,base+1.2,base if k in (20,60,79) else base+.5,base+1,.01))
    return bars


class TrendlineTests(unittest.TestCase):
    def test_bounce_and_mirror(self):
        bars=rising()
        for side in [1,-1]:
            signal=inspect_line(bars)
            self.assertEqual(signal['kind'],'Bounce')
            self.assertEqual(signal['direction'],side)
            self.assertEqual((signal['start'],signal['pivot']),(20,60))
            self.assertAlmostEqual(signal['target']-signal['entry'],1.5*(signal['entry']-signal['stop']))
            bars=[Candle(b.time,300-b.open,300-b.low,300-b.high,300-b.close,b.spread) for b in bars]

    def test_break_then_retest(self):
        bars=rising()
        bars[-2]=Candle(78*60,108,108.1,105,105.5,.01)
        bars[-1]=Candle(79*60,107,107.9,104,104.5,.01)
        signal=inspect_line(bars)
        self.assertEqual(signal['kind'],'Break and retest')
        self.assertEqual(signal['direction'],-1)
        bars[-1]=replace(bars[-1],high=107.1)
        self.assertNotIn('direction',inspect_line(bars))

    def test_sweep_spread_and_gap(self):
        bars=rising()
        bars[-1]=replace(bars[-1],low=106)
        self.assertEqual(inspect_line(bars)['kind'],'Sweep reclaim')
        bars[-1]=replace(bars[-1],spread=1)
        self.assertNotIn('direction',inspect_line(bars))
        bars[-1]=replace(bars[-1],time=99*60,spread=.01)
        self.assertNotIn('direction',snapshot(bars))
        self.assertNotIn('direction',snapshot(bars[-30:]))

    def test_replay_stop_first_and_no_lookahead(self):
        bars=rising()+[Candle(k*60,109,115,103,109,.01) for k in range(80,92)]
        self.assertEqual(replay(bars[:-1])['count'],0)
        self.assertEqual(replay(bars)['net_r'],-1)
        bars[80]=replace(bars[80],low=108.9)
        self.assertEqual(replay(bars)['wins'],1)

    def test_study_cannot_grant_entry(self):
        import demo_execution as demo
        from unittest.mock import Mock
        adapter=Mock()
        feed=dict(scalp=dict(markets={'BTCUSDm':dict(trendline=snapshot(rising()),signals={})}))
        state={}
        demo.route(adapter,(123,'test'),feed,'fib-balanced',0,state,Mock(),Mock())
        self.assertEqual(state,{})
        adapter.for_symbol.assert_not_called()
