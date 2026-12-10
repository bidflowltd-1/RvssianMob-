import unittest
from collections import namedtuple
from movement_research import exit_result, path, evaluate
Bar=namedtuple("Bar","time open high low close spread")

class MovementTests(unittest.TestCase):
    def test_ambiguous_stop_first(self):
        self.assertEqual(exit_result([(0.,2.,-1.,0.)],(2.,1,"fixed"),.02),(-1.02,1,False))
    def test_stop_gap(self):
        self.assertEqual(exit_result([(-2.,1.,-3.,0.)],(2.,1,"fixed"),0.),(-2.,1,False))
    def test_partial_next_bar(self):
        rows=[(0.,1.1,-.5,.5),(.5,.7,-.1,.1)]
        self.assertEqual(exit_result(rows,(2.,2,"partial"),0.),(.5,2,False))
    def test_trailing_next_bar(self):
        rows=[(0.,1.8,-.5,1.5),(1.5,1.6,.2,.7)]
        self.assertEqual(exit_result(rows,(2.,2,"trail"),0.),(.5,2,False))
    def test_window_and_spread(self):
        bars=[Bar(i*900,100,102,99,101,.5) for i in range(50)]
        setup=dict(direction=1,stop=99,zone=[99,101])
        rows,ratio=path(bars,0,setup)
        self.assertEqual(len(rows),48)
        self.assertAlmostEqual(rows[0][1],1.)
        bars[10]=bars[10]._replace(time=bars[10].time+900)
        self.assertIsNone(path(bars,0,setup))
    def test_no_learning_from_unresolved(self):
        bars=[Bar(i*900,100,102,99.5,101,0.) for i in range(110)]
        setup=dict(direction=1,stop=99,zone=[99,101])
        out=evaluate(bars,{0:[("a",setup)],1:[("a",setup)],49:[("a",setup)]},0)
        self.assertEqual(out["baseline"]["trades"],2)
        self.assertEqual(out["adaptive"]["trades"],0)
        self.assertEqual(out["excursion"]["samples"],2)

if __name__=="__main__":
    unittest.main()
