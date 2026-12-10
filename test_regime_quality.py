import unittest
from collections import namedtuple
from regime_quality import classify

Bar = namedtuple("Bar","time open high low close spread")
def series(n, breaks=()):
    skip=set(breaks)
    return [Bar(i*900,100+i,102+i,99+i,101+i,.01) for i in range(n) if i not in skip]

class RegimeQualityTests(unittest.TestCase):
    def test_continuous(self):
        data=series(80)
        self.assertEqual(classify(data,79),("bullish","continuous"))

    def test_recurring_break_and_prefix_causality(self):
        gaps=[d*96+j for d in range(3) for j in (40,41,42,43)]
        data=series(300,gaps)
        i=next(i for i,b in enumerate(data) if b.time==250*900)
        self.assertEqual(classify(data,i),("bullish","recurring short break"))
        self.assertEqual(classify(data[:i+1],i),classify(data,i))
        first=next(i for i,b in enumerate(data) if b.time==58*900)
        self.assertEqual(classify(data,first),("unknown","unverified historical gap"))

    def test_missing_unverified(self):
        data=series(100,[70])
        self.assertEqual(classify(data,len(data)-1),("unknown","unverified historical gap"))

    def test_recent_break(self):
        data=series(100,[95])
        self.assertEqual(classify(data,len(data)-1),("unknown","reopening warm-up"))

    def test_long_gap(self):
        data=series(120,range(65,80))
        i=next(i for i,b in enumerate(data) if b.time==95*900)
        self.assertEqual(classify(data,i),("unknown","long or excessive gaps"))

    def test_invalid_ohlc(self):
        data=series(80)
        data[-1]=data[-1]._replace(high=0)
        self.assertEqual(classify(data,79),("unknown","invalid OHLC"))

if __name__=="__main__":
    unittest.main()
