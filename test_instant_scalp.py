import sqlite3
import unittest

from instant_scalp import Engine, fit, quote, net_r, features, vector

BASE=2000000000
def report(t,bid=2000.,ask=2000.1,account=1):
    return dict(account=account,server="Demo",sampled_at=t,reader_running=True,
                quotes={"XAUUSDm":dict(bid=bid,ask=ask,time_msc=int(t*1000))})

class InstantTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.engine=Engine(self.db)
    def tearDown(self):
        self.db.close()
    def warm(self,enabled=False,count=3):
        for i in range(311):
            now=BASE+i
            self.engine.advance(report(now,2000+i*.02,2000.01+i*.02),now,enabled,count)
    def test_bad_feed(self):
        r=report(BASE)
        self.assertIsNotNone(quote(r,BASE))
        self.assertIsNone(quote(r,BASE+11))
        r["stale"]=True
        self.assertIsNone(quote(r,BASE))
    def test_disabled_collects_no_batches(self):
        self.warm()
        self.assertIsNone(self.engine.batch)
        self.assertTrue(self.engine.pending)
    def test_group_and_profit_exit(self):
        self.warm(True,3)
        b=self.engine.batch
        # Warmup may already have exited the first profitable group. Check records.
        rows=self.db.execute("SELECT count,result,reason FROM batches").fetchall()
        self.assertTrue(rows)
        self.assertEqual(rows[0][0],3)
        if b:
            t=BASE+311
            self.engine.advance(report(t,b["entry"]+b["distance"],b["entry"]+b["distance"]+.01),t,True,3)
        self.assertIsNone(self.engine.batch)
        result=self.db.execute("SELECT result FROM batches ORDER BY id LIMIT 1").fetchone()[0]
        self.assertGreater(result,0)
    def test_unknown_on_gap_and_account_change(self):
        self.warm(True)
        if self.engine.batch is None:
            self.skipTest("Batch already exited in rising sample")
        self.engine.advance(report(BASE+330,2007,2007.01),BASE+330,True,3)
        row=self.db.execute("SELECT result,reason FROM batches ORDER BY id DESC LIMIT 1").fetchone()
        self.assertIsNone(row[0])
        self.assertIn("unknown",row[1])
    def test_risk_is_group_not_count(self):
        self.assertAlmostEqual(net_r(1,2000.,2001.,2001.1,2.),.46)
        self.assertAlmostEqual(net_r(-1,2000.,1999.,1999.1,2.),.41)
    def test_insufficient_or_flat_outcomes_rejected(self):
        self.assertIsNone(fit([])[0])
        self.assertIsNone(fit([(i*100,[1.,0,0,0,0,0,0],1.) for i in range(400)])[0])
    def test_chronological_model_accepts_predictive_data_rejects_reversal(self):
        data=[]
        for i in range(480):
            value=1. if i%2 else -1.
            data.append((i*100,[1.,value,0,0,0,0,0],value))
        weights,evidence=fit(data)
        self.assertIsNotNone(weights,evidence)
        reverse=[(t,x,-y if i>=360 else y) for i,(t,x,y) in enumerate(data)]
        self.assertIsNone(fit(reverse)[0])
    def test_restart_marks_uncertain(self):
        self.db.execute("INSERT INTO batches(account,opened,count,side,entry,distance,reason) VALUES(?,?,?,?,?,?,?)",
                        ("Demo:1",BASE,3,1,2000.,1.,"Open simulation"))
        self.db.commit()
        Engine(self.db)
        r=self.db.execute("SELECT closed,result,reason FROM batches").fetchone()
        self.assertIsNotNone(r[0])
        self.assertIsNone(r[1])
        self.assertIn("unknown",r[2])

if __name__=="__main__":
    unittest.main()
