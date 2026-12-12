import unittest
from prospective import open_db,observe,settle
from forward_validation import PROTOCOL,RESERVE,score
from test_prospective import BAR,NOW,report

def msg(bar=BAR,aligned=True,stop=97.1):
    return dict(account=123,server="demo",symbol="XAUUSDm",bar=bar,setups=[
        dict(setup="Range breakout",plan=dict(direction=1,stop=stop,atr=2.,zone=[99.,101.]),
             aligned=aligned,forecast_qualified=False,close=100.,reason="forecast rejected"),
        dict(setup="Liquidity sweep",plan=None,aligned=False,forecast_qualified=False,close=100.,reason="WAIT"),
        dict(setup="Breakout retest",plan=None,aligned=False,forecast_qualified=False,close=100.,reason="WAIT")])

class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.db=open_db(":memory:")
        self.db.execute("UPDATE forward_protocol SET started=?",(BAR,))
    def tearDown(self):self.db.close()
    def read(self,t=NOW):return score(self.db,123,"demo","XAUUSDm",t)
    def test_register_before_outcome_and_cost(self):
        observe(self.db,msg(),report(),NOW)
        s=self.read()
        self.assertEqual(s["outcomes"],{"open":1})
        self.assertEqual(s["known_pairs"],0)
        settle(self.db,report(NOW+1,106.2,106.3),NOW+1)
        s=self.read(NOW+1)
        self.assertEqual(s["filtered_outcomes"],{"resolved":1})
        self.assertAlmostEqual(s["scenarios"]["0"]["baseline"]["net_r"],6.1/3)
        self.assertAlmostEqual(s["scenarios"]["10"]["filtered"]["net_r"],6.1/3-.001*100.1/3)
        self.assertFalse(s["review_ready"])
    def test_no_fill_reserves_window(self):
        observe(self.db,msg(),report(NOW,105.,105.1),NOW)
        s=self.read()
        self.assertEqual(s["outcomes"],{"rejected":1})
        self.assertEqual(s["known_pairs"],1)
        self.assertEqual(s["scenarios"]["0"]["baseline"]["net_r"],0)
        observe(self.db,msg(BAR+900),report(NOW+900),NOW+900)
        self.assertEqual(self.read(NOW+900)["states"],{"scheduled":1,"overlap skipped":1})
    def test_filter_skip_and_censor_unknown(self):
        observe(self.db,msg(stop=98.),report(),NOW)
        settle(self.db,report(NOW+1,104.5,104.6),NOW+1)
        s=self.read(NOW+1)
        self.assertEqual(s["filtered_outcomes"],{})
        self.assertGreater(s["scenarios"]["0"]["baseline"]["net_r"],0)
        self.assertEqual(s["scenarios"]["0"]["filtered"]["net_r"],0)
        later=BAR+25*900
        observe(self.db,msg(later),report(later+910),later+910)
        settle(self.db,report(later+941),later+941)
        s=self.read(later+941)
        self.assertEqual(s["outcomes"],{"resolved":1,"censored":1})
        self.assertEqual(s["known_pairs"],1)
        self.assertEqual(s["milestones"]["censored_fraction"],.5)
    def test_old_records_never_join_protocol(self):
        self.db.execute("UPDATE forward_protocol SET started=?",(NOW+1,))
        observe(self.db,msg(),report(),NOW)
        self.db.execute("UPDATE forward_protocol SET started=?",(BAR,))
        observe(self.db,msg(),report(NOW+1),NOW+1)
        self.assertEqual(self.read(NOW+1)["states"],{})
    def test_fixed_priority_no_substitution(self):
        m=msg()
        m["setups"][0]["plan"]["zone"]=[200.,201.]
        m["setups"][1]=dict(m["setups"][0],setup="Liquidity sweep",
                            plan=dict(direction=1,stop=97.1,atr=2.,zone=[99.,101.]))
        observe(self.db,m,report(),NOW)
        row=self.db.execute("SELECT setup FROM forward_validation").fetchone()
        self.assertEqual(row["setup"],"Range breakout")
        self.assertEqual(self.read()["outcomes"],{"rejected":1})
    def test_missing_and_wait_are_not_scheduled(self):
        m=msg()
        m["setups"].pop()
        observe(self.db,m,report(),NOW)
        observe(self.db,msg(BAR+900,False),report(NOW+900),NOW+900)
        self.assertEqual(self.read(NOW+900)["states"],{"incomplete setup list":1,"no aligned setup":1})
    def test_protocol_start_is_persistent(self):
        from forward_validation import init
        self.db.commit()
        init(self.db,NOW+10000)
        self.assertEqual(self.read()["started"],BAR)

if __name__=="__main__":
    unittest.main()
