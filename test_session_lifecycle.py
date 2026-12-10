import unittest
from collections import namedtuple
from session_lifecycle import SessionHistory,simulate,evaluate,choose,POLICIES,HORIZON
from market_risk import PROFILES,FORWARD_FROM
Bar=namedtuple("Bar","time open high low close spread")

def bars(n=100,origin=0):
    return [Bar(origin+i*900,100.,100.2,99.5,100.,0.) for i in range(n)]

def plan():
    return dict(direction=1,stop=97.,atr=2.,zone=[99.,101.],boundary=100.)

class LifecycleTests(unittest.TestCase):
    def test_expected_session_only_after_two_past_breaks(self):
        data=[b for b in bars(96*4) if b.time//900%96 not in (40,41,42,43)]
        lookup={b.time:i for i,b in enumerate(data)}
        schedule=SessionHistory(data)
        self.assertEqual(schedule.horizon(lookup[35*900]),HORIZON)
        self.assertEqual(schedule.horizon(lookup[(96+35)*900]),HORIZON)
        self.assertEqual(schedule.horizon(lookup[(192+35)*900]),4)

    def test_structure_exit_at_next_open(self):
        data=bars()
        data[11]=Bar(9900,100.,100.2,98.5,98.9,0.)
        data[12]=Bar(10800,99.,102.,98.5,101.,0.)
        result,reason=simulate(data,10,plan(),POLICIES["filtered 3R 4h invalidation"],PROFILES["gold"],0.,24)
        self.assertIsNone(reason)
        self.assertEqual(result["reason"],"structure invalidation")
        self.assertEqual(result["bars"],2)
        self.assertAlmostEqual(result["net_r"],-1/3-.02)

    def test_stall_exit_at_next_open(self):
        data=bars()
        data[19]=Bar(17100,99.5,100.,99.,99.5,0.)
        result,reason=simulate(data,10,plan(),POLICIES["filtered 3R 4h stall"],PROFILES["gold"],0.,24)
        self.assertIsNone(reason)
        self.assertEqual(result["reason"],"momentum stall")
        self.assertEqual(result["bars"],9)

    def test_stop_priority_and_closure(self):
        data=bars()
        data[11]=Bar(9900,100.,110.,96.,100.,0.)
        result,_=simulate(data,10,plan(),POLICIES["filtered 3R 4h combined"],PROFILES["gold"],0.,24)
        self.assertEqual(result["reason"],"stop")
        self.assertAlmostEqual(result["net_r"],-1.02)
        result,_=simulate(bars(),10,plan(),POLICIES["baseline 2R 6h"],PROFILES["gold"],0.,4)
        self.assertEqual(result["reason"],"scheduled closure")
        self.assertEqual(result["bars"],4)

    def test_unanticipated_gap_censored(self):
        data=bars()
        data[12]=data[12]._replace(time=data[12].time+900)
        result=evaluate(data,{10:[("a",plan())]},"btc",0.)
        self.assertEqual(result["counts"]["unanticipated gap; censored matched cohort"],1)
        self.assertEqual(result["adaptive"]["trades"],0)

    def test_future_period_excluded(self):
        data=bars(200,FORWARD_FROM-100*900)
        result=evaluate(data,{10:[("a",plan())],110:[("a",plan())]},"btc",0.)
        self.assertEqual(result["counts"]["usable"],1)

    def test_selection_needs_history(self):
        rows=[(i,{p:1. for p in POLICIES},"range",{},24) for i in range(99)]
        self.assertIsNone(choose(rows))
        rows.append((100,{p:1. for p in POLICIES},"range",{},24))
        self.assertIn(choose(rows),POLICIES)

if __name__=="__main__":
    unittest.main()
