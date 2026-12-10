import unittest
from collections import namedtuple
from unittest.mock import patch
from personal_v21 import Evidence, assess, evaluate

Bar = namedtuple("Bar","time open high low close spread")
def bars(n):
    return [Bar(i*900,100+i,102+i,99+i,101+i,.01) for i in range(n)]

def evidence(n,value):
    e=Evidence()
    for i in range(n):
        e.add(value,i*900)
    return e.read(100*900)

class PersonalV21Tests(unittest.TestCase):
    def test_family_fallback(self):
        v=assess([evidence(0,0),evidence(5,1),evidence(40,1)],"bullish")
        self.assertEqual((v["level"],v["reason"]),("family","eligible"))

    def test_adverse_context_veto(self):
        v=assess([evidence(8,-1),evidence(5,1),evidence(40,1)],"bullish")
        self.assertEqual(v["reason"],"adverse narrower context")

    def test_unknown_regime_veto(self):
        self.assertEqual(assess([evidence(40,1)]*3,"unknown")["reason"],"unknown regime")

    def test_causal_and_target_matched(self):
        data=bars(300)
        candidates={i:[("test",{"direction":1,"stop":data[i].close-1},None)] for i in range(45,300)}
        def outcome(c,i,s,end):
            return {"exit_index":i+2,"net_r":1.} if i+2<end else None
        with patch("personal_v21.trade_outcome",side_effect=outcome):
            early=evaluate(data[:46],candidates,40)
            late=evaluate(data,candidates,150)
        self.assertTrue(all(x["n"]==0 for x in early["latest"]))
        self.assertEqual(set(late["results"]),{"1.0","1.5","2.0"})
        for target in late["results"].values():
            self.assertGreater(target["adaptive"]["trades"],0)
            self.assertLessEqual(target["adaptive"]["trades"],target["baseline"]["trades"])

    def test_empty_holdout(self):
        report=evaluate(bars(100),{},75)
        self.assertEqual(report["forecast"]["scored"],0)
        self.assertEqual(report["rejections"],{})

if __name__=="__main__":
    unittest.main()
