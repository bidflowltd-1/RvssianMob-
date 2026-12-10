import unittest
from collections import namedtuple
from entry_research import features,simulate,evaluate,WINDOW

Bar=namedtuple("Bar","time open high low close spread")

def series(n=100):
    return [Bar(i*900,100,102,99.5,100,0.) for i in range(n)]

def plan():
    return dict(direction=1,stop=98.,atr=2.,zone=[99.,101.],boundary=99.5)

class EntryTests(unittest.TestCase):
    def test_cost_cap(self):
        bars=series()
        p=plan()
        f=features(bars,0,p,100.)
        self.assertAlmostEqual(f["cost_r"],.52)
        self.assertEqual(simulate(bars,0,p,"cost cap 0.20R",100.,f),(None,"decision cost"))

    def test_stop_first(self):
        bars=series()
        bars[1]=Bar(900,100,105,97,101,0.)
        p=plan()
        r,reason=simulate(bars,0,p,"baseline",0.,features(bars,0,p,0.))
        self.assertIsNone(reason)
        self.assertAlmostEqual(r["net_r"],-1.02)

    def test_pullback_waits_for_close(self):
        bars=series()
        bars[1]=Bar(900,99.5,101,99.,100.2,0.)
        bars[2]=Bar(1800,100.2,105,99.,101.,0.)
        p=plan()
        r,reason=simulate(bars,0,p,"pullback reclaim",0.,features(bars,0,p,0.))
        self.assertIsNone(reason)
        self.assertEqual(r["delay_minutes"],15)
        self.assertAlmostEqual(r["net_r"],1.98)

    def test_preentry_invalidation(self):
        bars=series()
        bars[1]=Bar(900,99.5,102,97.,101.,0.)
        p=plan()
        self.assertEqual(simulate(bars,0,p,"pullback reclaim",0.,features(bars,0,p,0.)),(None,"stop invalidated before entry"))

    def test_matched_cohort_and_boundary(self):
        bars=series(300)
        rows={i:[("breakout",plan())] for i in range(0,270,30)}
        report=evaluate(bars,rows,150,0.)
        self.assertIsNone(report["selected_policy"])
        counts={r["holdout"]["opportunities"] for r in report["policies"].values()}
        self.assertEqual(len(counts),1)
        self.assertGreater(counts.pop(),0)

    def test_gap_exclusion(self):
        bars=series()
        bars[10]=bars[10]._replace(time=bars[10].time+900)
        report=evaluate(bars,{0:[("a",plan())]},0)
        self.assertEqual(report["counts"]["incomplete windows"],1)
        self.assertEqual(report["policies"]["baseline"]["holdout"]["trades"],0)

if __name__=="__main__":
    unittest.main()
