import unittest
from predictive import evaluate, forecast, train, opportunities, DAY
import json


class TestPredictive(unittest.TestCase):
    def setUp(self):
        self.x=[1,.3,.5,.6,.25,.4,.1,.5,0,.5,.2,.3,.4]
        self.rows=[(d*DAY+i*210,self.x,(.1,.4,.2)) for d in range(5) for i in range(50)]

    def test_future_losses_cannot_change_first_test_day_selection(self):
        rows=[(t,x,(-1.,-1.,-1.) if t>=3*DAY else y) for t,x,y in self.rows]
        r,_=evaluate(rows,4*DAY)
        self.assertEqual(r['predictive']['count'],50)
        self.assertEqual(r['predictive']['net_r'],-50)
        self.assertEqual(r['stress']['net_r'],-52.5)

    def test_no_duplicate_or_incomplete_paths(self):
        r,_=evaluate(self.rows*2,4*DAY)
        self.assertEqual(r['observations'],200)
        self.assertEqual(r['test_days'],1)
        self.assertEqual(r['standard']['count'],50)
        self.assertEqual(r['predictive']['net_r'],20)
        self.assertEqual(r['matched']['net_r'],5)

    def test_unseen_or_negative_buckets_abstain(self):
        m=train(self.rows)
        self.assertTrue(forecast(m,self.x)['take'])
        self.assertFalse(forecast(m,self.x[:6]+[.2]+self.x[7:])['take'])
        loss=train([(t,x,(-1,-1,-1)) for t,x,_ in self.rows])
        self.assertFalse(forecast(loss,self.x)['take'])

    def test_alternatives_do_not_double_count(self):
        x=json.dumps([1,-.4,.5,.6,-.2,-.2,.1])
        r=opportunities([(t,1,x,.5) for t in (100,110,201)])
        self.assertEqual(r['Pullback']['count'],2)

    def test_empty_market(self):
        r,m=evaluate([],10*DAY)
        self.assertIsNone(m)
        self.assertEqual(r['status'],'Insufficient evidence')
