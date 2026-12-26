import unittest
from unittest import mock
from dataclasses import replace
from scalp import Candle
from trend_channels import dual, classify, pair
import main_trendline as lab


def channel(slope=0,period=900):
    bars=[]
    for i in range(80):
        mid=100+i*slope
        hi=mid+(5 if i in (10,35,60) else 2)
        lo=mid-(5 if i in (15,40,65) else 2)
        bars.append(Candle(i*period,mid,hi,lo,mid,.01))
    return bars


class ChannelTests(unittest.TestCase):
    def test_both_boundaries_and_price_reflection(self):
        for period in (60,900,3600):
            for slope,label in [(.15,'Ascending'),(-.15,'Descending'),(0,'Horizontal')]:
                r=dual(channel(slope,period),period)
                self.assertEqual(r['line'],label+' channel')
                u,l=r['edges']['upper'],r['edges']['lower']
                self.assertEqual(u['touches'],[10,35,60])
                self.assertEqual(l['touches'],[15,40,65])
                self.assertAlmostEqual(u['last']-l['last'],10)
                self.assertEqual(r['location'],50)

    def test_shapes(self):
        for u,l,name in [(0,.1,'Ascending triangle'),(-.1,0,'Descending triangle'),
                         (-.1,.1,'Symmetrical triangle'),(.1,.2,'Rising wedge'),
                         (-.2,-.1,'Falling wedge'),(.3,-.1,'Expanding range')]:
            self.assertEqual(classify(dict(slope=u),dict(slope=l),1)[0],name)

    def test_no_crossed_or_invented_lines(self):
        u=dict(start=10,first=105,slope=-.2,last=91.2)
        l=dict(start=10,first=95,slope=.2,last=108.8)
        self.assertEqual(pair([((2,40),u)],[((2,41),l)],.1),(None,None))
        bars=[replace(b,high=103) for b in channel()]
        r=dual(bars,900)
        self.assertEqual(set(r['edges']),{'lower'})
        self.assertNotIn('direction',r)

    def test_reactions_on_each_side_and_sweep(self):
        bars=channel()
        for o,h,l,c,d,kind in [(96,98,95,97,1,'Bounce'),(104,105,102,103,-1,'Bounce'),
                              (96,98,94,97,1,'Sweep reclaim')]:
            bars[-1]=Candle(79*900,o,h,l,c,.01)
            r=dual(bars,900)
            self.assertEqual((r['direction'],r['kind']),(d,kind))
            self.assertGreater(d*(r['target']-r['entry']),0)

    def test_first_break_and_later_retest_or_failure(self):
        bars=channel()
        bars[-1]=Candle(79*900,104,108,103,107,.01)
        r=dual(bars,900)
        self.assertEqual(r['edges']['upper']['event'],'Break close')
        self.assertNotIn('direction',r)
        bars[-2]=replace(bars[-1],time=78*900)
        bars[-1]=Candle(79*900,106,108,105,107,.01)
        r=dual(bars,900)
        self.assertEqual((r['kind'],r['direction']),('Break and retest',1))
        bars[-1]=Candle(79*900,106,106,102,103,.01)
        self.assertEqual(dual(bars,900)['kind'],'Failed break')

    def test_conflict_and_room(self):
        bars=channel()
        bars[-1]=Candle(79*900,96,105,95,98,.01)
        self.assertNotIn('direction',dual(bars,900))
        bars[-1]=Candle(79*900,96,102,95,101,.01)
        self.assertIn('Insufficient room',dual(bars,900)['status'])

    def test_default_worker_returns_both_replays_and_closed_h1(self):
        bars=channel()
        hours=channel(period=3600)
        bars=[replace(b,time=b.time+60*3600) for b in bars]
        with mock.patch.multiple(lab,_inputs={},_results={},_running=set()):
            lab.supply('XAUUSDm',(1,'A'),bars,hours)
            lab._build('XAUUSDm',lab._inputs['XAUUSDm'])
            result=lab.dashboard((1,'A'))['XAUUSDm']
            self.assertEqual(result['hour_close'],80*3600)
            self.assertEqual(len(result['h1']['edges']),2)
            self.assertEqual(len(result['m15']['edges']),2)
            self.assertIn('baseline',result)
            self.assertIn('comparison',result)

