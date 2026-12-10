import unittest
from collections import namedtuple
from market_risk import (BASE,PROFILES,WINDOW,FORWARD_FROM,planned_stop,run_policy,
                         qualification,evaluate,label,POLICIES)
Bar=namedtuple("Bar","time open high low close spread")

def bars(n=160,start=0):
    return [Bar(start+i*900,100.,102.,99.,100.,0.) for i in range(n)]

def plan():
    return dict(direction=1,stop=98.,atr=2.,zone=[99.,101.])

class MarketRiskTests(unittest.TestCase):
    def test_wider_stop_keeps_equal_initial_risk(self):
        b=bars()
        b[11]=Bar(9900,100.,105.,96.,101.,0.)
        for policy in (BASE,("atr 1.5",2.,24)):
            value,reason=run_policy(b,10,plan(),policy,PROFILES["gold"],0.)
            self.assertIsNone(reason)
            self.assertAlmostEqual(value,-1.02)

    def test_atr_target_measured_from_actual_fill(self):
        b=bars()
        b[11]=Bar(9900,100.5,108.,99.,107.,0.)
        value,reason=run_policy(b,10,plan(),("atr 1.5",2.,24),PROFILES["gold"],0.)
        self.assertIsNone(reason)
        self.assertAlmostEqual(value,1.98)

    def test_structural_stop_uses_past_only(self):
        b=bars()
        b[7]=b[7]._replace(low=96.)
        expected=95.7
        self.assertAlmostEqual(planned_stop(b,10,plan(),"structure buffered"),expected)
        b[11]=b[11]._replace(low=1.)
        self.assertAlmostEqual(planned_stop(b,10,plan(),"structure buffered"),expected)

    def test_market_profiles(self):
        b=bars()
        self.assertEqual(run_policy(b,10,plan(),("filter",2.,24),PROFILES["gold"],0.),(None,"risk width"))
        self.assertIsNone(run_policy(b,10,plan(),("filter",2.,24),PROFILES["btc"],0.)[1])

    def test_cost_gate_and_gap(self):
        b=bars()
        self.assertEqual(run_policy(b,10,plan(),("atr 1.5",2.,24),PROFILES["btc"],100.),(None,"decision cost"))
        b[20]=b[20]._replace(time=b[20].time+900)
        r=evaluate(b,{10:[("a",plan())]},0,"btc",10.)
        self.assertEqual(r["counts"]["incomplete or gapped window"],1)

    def test_training_diagnostics(self):
        q=qualification([1.]*39,[1.]*19)
        self.assertIn("fewer than 40 training fills",q["reasons"])
        self.assertIn("fewer than 20 validation fills",q["reasons"])
        self.assertFalse(qualification([1.]*50,[1.]*20)["reasons"])

    def test_forward_excluded_from_selection(self):
        b=bars(220,FORWARD_FROM-100*900)
        c={i:[("a",plan())] for i in (0,50,100,150)}
        r=evaluate(b,c,75,"btc",10.)
        self.assertIsNone(r["selected_policy"])
        self.assertEqual(r["forward"]["results"][label(BASE)]["opportunities"],2)
        self.assertEqual(len(r["policies"]),37)
        self.assertEqual(len(POLICIES),37)

if __name__=="__main__":
    unittest.main()
