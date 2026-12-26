import unittest
from dataclasses import replace
from unittest.mock import patch
import main_trendline as lab
from test_trendline import rising
from scalp import Candle


def sample(period):
    return [replace(b,time=i*period) for i,b in enumerate(rising())]


class MainLineTests(unittest.TestCase):
    def test_standalone_without_h1(self):
        bars=sample(900)
        result=lab.study(bars,[])
        self.assertEqual(result['m15']['direction'],1)
        self.assertFalse(result['aligned'])
        self.assertIsNone(result['h1'])
        bars.extend(Candle(i*900,109,114,108.9,111,.01) for i in range(80,104))
        replay=lab.compare(bars,[])['rows']
        self.assertEqual(replay[0]['count'],1)
        self.assertEqual(replay[0]['wins'],1)
        self.assertFalse(any(r['count'] for r in replay[1:]))

    def test_hour_boundary_and_forming_bar_ignored(self):
        bars=sample(3600)
        bars.append(Candle(80*3600,90,91,89,90,.01))
        times=[b.time for b in bars]
        for offset in [0,900,1800,2700]:
            self.assertEqual(lab.confirm(bars,times,80*3600+offset),(1,1,80*3600))
        self.assertEqual(lab.confirm(bars,times,81*3600)[0],-1)
        self.assertEqual(lab.confirm(bars,times,82*3600),(0,0,None))

    def test_strict_requires_matching_line_and_direction(self):
        bars=[replace(b,time=b.time+60*3600) for b in sample(900)]
        self.assertTrue(lab.study(bars,sample(3600))['strict'])
        with patch.object(lab,'confirm',return_value=(1,-1,80*3600)):
            result=lab.study(bars,sample(3600))
            self.assertTrue(result['aligned'])
            self.assertFalse(result['strict'])

    def test_price_gaps_and_same_bar_stop_first(self):
        plan=dict(direction=1,stop=99,target=101.5)
        first=Candle(900,100,102,98,100,0)
        self.assertEqual(lab.simulate(plan,[first],900,900),(1,-1.03))
        self.assertIsNone(lab.simulate(plan,[first],0,900))
        self.assertIsNone(lab.simulate(plan,[replace(first,spread=.5)],900,900))
        self.assertIsNone(lab.simulate(plan,[replace(first,open=102)],900,900))

    def test_no_stale_worker_results(self):
        with patch.multiple(lab,_inputs={},_results={},_running=set()):
            lab.supply('BTCUSDm',(1,'A'),sample(900),[])
            old=lab._inputs['BTCUSDm']
            lab.supply('BTCUSDm',(2,'B'),sample(900),[])
            lab._build('BTCUSDm',old)
            self.assertFalse(lab._results)
            self.assertEqual(lab.dashboard((1,'A')),{})
            lab._build('BTCUSDm',lab._inputs['BTCUSDm'])
            self.assertIn('BTCUSDm',lab.dashboard((2,'B')))

    def test_invalid_and_missing_data(self):
        bars=sample(900)
        bars[-1]=replace(bars[-1],time=bars[-1].time+900)
        self.assertNotIn('direction',lab.inspect_line(bars,900))
        bars[-1]=replace(bars[-1],time=79*900,high=float('nan'))
        self.assertNotIn('direction',lab.inspect_line(bars,900))


    def test_unchanged_gold_replay_does_not_restart_when_bitcoin_updates(self):
        with patch.multiple(lab,_inputs={},_results={},_running=set()):
            gold,btc=sample(900),sample(900)
            key=(1,'A')
            lab.supply('XAUUSDm',key,gold,[])
            lab.supply('BTCUSDm',key,btc,[])
            prior=lab._inputs['XAUUSDm']
            lab._build('XAUUSDm',prior)
            result=lab._results['XAUUSDm']
            lab.supply('XAUUSDm',key,list(gold),[])
            lab.supply('BTCUSDm',key,btc+[replace(btc[-1],time=btc[-1].time+900)],[])
            self.assertIs(lab._inputs['XAUUSDm'],prior)
            self.assertIs(lab._results['XAUUSDm'],result)
            self.assertNotIn('BTCUSDm',lab._results)
            lab.supply('XAUUSDm',key,gold[:-1]+[replace(gold[-1],close=gold[-1].close+.1)],[])
            self.assertNotIn('XAUUSDm',lab._results)
