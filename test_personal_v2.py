import unittest
from collections import namedtuple
from unittest.mock import patch
from personal_v2 import Memory, HALF_LIFE, regime, evaluate

Bar = namedtuple("Bar", "time open high low close spread")

def bars(n):
    return [Bar(i*900,100+i,102+i,99+i,101+i,.01) for i in range(n)]

class PersonalV2Tests(unittest.TestCase):
    def test_regime_uses_only_closed_prefix(self):
        data=bars(100)
        self.assertEqual(regime(data,50),"bullish")
        self.assertEqual(regime(data[:51],50),regime(data,50))

    def test_memory_decay(self):
        m=Memory()
        m.add(1,0)
        e=m.estimate(HALF_LIFE)
        self.assertAlmostEqual(e["recent_weight"],.5)
        self.assertAlmostEqual(e["effective_n"],1)
        self.assertEqual(e["count"],1)

    def test_no_learning_before_exit(self):
        data=bars(150)
        candidates={i:[("test",{"direction":1},None)] for i in range(45,150)}
        def outcome(c,i,s,end):
            return {"exit_index":i+2,"net_r":1.} if i+2<end else None
        with patch("personal_v2.trade_outcome",side_effect=outcome):
            first=evaluate(data[:46],candidates,40)
            later=evaluate(data,candidates,40)
        self.assertEqual(first["latest"][0]["count"],0)
        self.assertFalse(first["latest"][0]["eligible"])
        self.assertGreater(later["results"]["contextual"]["trades"],0)

    def test_no_candidates(self):
        result=evaluate(bars(100),{},75)
        self.assertEqual(result["results"]["contextual"]["trades"],0)
        self.assertIsNone(result["forecast"]["brier"])

if __name__ == "__main__":
    unittest.main()
