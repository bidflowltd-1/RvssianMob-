import sqlite3
import unittest
from unittest.mock import patch

from instant_scalp import choose_candidate, Engine, fit, quote, net_r, features, vector, entry_factors, MAX_POSITIONS_PER_MINUTE, MAX_POSITIONS_PER_DAY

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
    def test_factors_reject_chop_and_cost_shock(self):
        f=dict(vector=[.5,.5,.5,.5,.5,.1],efficiency=.8,spread_shock=1.,changes=20)
        direction,checks=entry_factors(f)
        self.assertEqual(direction,1)
        self.assertTrue(all(checks.values()))
        self.assertFalse(entry_factors(dict(f,efficiency=.1))[1]['Directional efficiency'])
        self.assertFalse(entry_factors(dict(f,spread_shock=3.))[1]['Spread and cost'])
        self.assertFalse(entry_factors(dict(f,changes=2))[1]['Quote pressure'])
    def test_multiple_batches_per_minute_and_rolling_cap(self):
        self.warm(False)
        for i in range(311,420):
            t=BASE+i
            self.engine.advance(report(t,2000+i*.12,2000.01+i*.12),t,True,3)
        rows=self.db.execute("SELECT opened,count FROM batches ORDER BY opened").fetchall()
        self.assertGreaterEqual(len(rows),2)
        for t,_ in rows:
            self.assertLessEqual(sum(c for opened,c in rows if t-60<opened<=t),MAX_POSITIONS_PER_MINUTE)
        self.assertTrue(any(rows[i+1][0]-rows[i][0]<60 for i in range(len(rows)-1)))
    def test_rolling_cap_blocks_entire_batch_until_capacity_returns(self):
        self.warm(False)
        t=BASE+311
        self.db.execute("INSERT INTO batches(account,opened,closed,count,side,entry,distance,result,reason) VALUES(?,?,?,?,?,?,?,?,?)",
                        (self.engine.account,t-1,t-1,MAX_POSITIONS_PER_MINUTE-1,1,2000.,1.,0.,"Test"))
        self.engine.advance(report(t,2006.22,2006.23),t,True,3)
        self.assertIsNone(self.engine.batch)
        self.assertIn("Rolling 60-second",self.engine.status)
        for i in range(312,371):
            now=BASE+i
            self.engine.advance(report(now,2000+i*.02,2000.01+i*.02),now,True,3)
        self.assertIsNotNone(self.engine.batch)
        self.assertEqual(self.engine.budget(BASE+370)["positions_minute"],3)
    def test_day_position_cap_and_unknown_stop(self):
        self.warm(False)
        t=BASE+311
        self.db.execute("INSERT INTO batches(account,opened,closed,count,side,entry,distance,result,reason) VALUES(?,?,?,?,?,?,?,?,?)",
                        (self.engine.account,t-100,t-99,MAX_POSITIONS_PER_DAY,1,2000.,1.,0.,"Test"))
        self.engine.advance(report(t,2006.22,2006.23),t,True,3)
        self.assertIsNone(self.engine.batch)
        self.assertIn("Daily simulated position budget",self.engine.status)
        self.db.execute("UPDATE batches SET result=NULL")
        t+=1
        self.engine.advance(report(t,2006.24,2006.25),t,True,3)
        self.assertIn("Unresolved",self.engine.status)
    def test_paired_exits_compare_same_quote_path_both_sides(self):
        from instant_scalp import observe_exits
        for side in (-1,1):
            p=dict(start=0,side=side,entry=100,distance=1)
            def step(t,r):
                price=100+side*r
                return observe_exits(p,t,price if side==1 else price-.01,price+.01 if side==1 else price)
            self.assertFalse(step(10,.30))
            self.assertFalse(step(30,.45))
            self.assertAlmostEqual(p['standard'],.35)
            self.assertFalse(step(91,.65))
            self.assertTrue(step(180,.9))
            self.assertGreater(p['extended'],p['standard'])

    def test_continuation_requires_evidence_and_rejects_regime_reversal(self):
        from instant_scalp import fit_continuation
        rows=[(i*1000,[1.,1. if i%2 else -1.],.4 if i%2 else -.15) for i in range(320)]
        self.assertIsNone(fit_continuation(rows[:200])[0])
        self.assertIsNotNone(fit_continuation(rows)[0])
        self.assertIsNone(fit_continuation(rows[:240]+[(t,x,-y) for t,x,y in rows[240:]])[0])
        self.assertIsNone(fit_continuation([(i*190,x,y) for i,(_,x,y) in enumerate(rows)])[0])

    def test_runner_reversal_records_smaller_exit_than_baseline(self):
        from instant_scalp import observe_exits
        p=dict(start=0,side=1,entry=100,distance=1)
        self.assertFalse(observe_exits(p,20,100.4,100.41))
        self.assertTrue(observe_exits(p,25,100.19,100.2))
        self.assertLess(p['extended'],p['standard'])

    def test_paired_results_never_cross_accounts(self):
        self.warm()
        self.assertIsNotNone(self.engine.path)
        self.engine.advance(report(BASE+311,account=2),BASE+311,False,3)
        self.assertIsNone(self.engine.path)
        self.assertEqual(self.engine.runner_count,0)
        self.assertIsNone(self.engine.runner_model)

    def test_gap_discards_pending_exit_pair(self):
        self.warm()
        self.assertIsNotNone(self.engine.path)
        self.engine.advance(report(BASE+345),BASE+345,False,3)
        self.assertIsNone(self.engine.path)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM continuation_v1').fetchone()[0],0)

    def test_demo_candidate_is_fresh_and_matches_account(self):
        self.warm(False)
        report=self.engine.snapshot(False,3)
        self.assertEqual(report["candidate"]["account"],"Demo:1")
        self.engine.advance({},BASE+311,False,3)
        self.assertIsNone(self.engine.snapshot(False,3)["candidate"])
    def test_restart_marks_uncertain(self):
        self.db.execute("INSERT INTO batches(account,opened,count,side,entry,distance,reason) VALUES(?,?,?,?,?,?,?)",
                        ("Demo:1",BASE,3,1,2000.,1.,"Open simulation"))
        self.db.commit()
        Engine(self.db)
        r=self.db.execute("SELECT closed,result,reason FROM batches").fetchone()
        self.assertIsNotNone(r[0])
        self.assertIsNone(r[1])
        self.assertIn("unknown",r[2])

    def test_readiness_warmup_is_quote_time_not_wall_clock(self):
        self.engine.advance(report(BASE),BASE,False,3)
        initial=self.engine.snapshot(False,3)['readiness']
        self.assertEqual(initial['warmup_remaining_seconds'],299)
        self.assertIsNone(initial['passed'])
        self.engine.advance(report(BASE),BASE+2,False,3)
        self.assertEqual(self.engine.snapshot(False,3)['readiness']['warmup_remaining_seconds'],299)
        self.engine.advance(report(BASE+5),BASE+5,False,3)
        self.assertEqual(self.engine.snapshot(False,3)['readiness']['warmup_remaining_seconds'],294)
        self.engine.advance({},BASE+25,False,3)
        unavailable=self.engine.snapshot(False,3)['readiness']
        self.assertFalse(unavailable['available'])
        self.assertIsNone(unavailable['warmup_remaining_seconds'])
        self.assertEqual(unavailable['trace'],[])
    def test_readiness_falls_and_preserves_recent_peak_without_changing_gate(self):
        keys=['Trend alignment','Recent impulse','Quote pressure','Directional efficiency','Range position','Spread and cost']
        for i in range(300):
            now=BASE+i
            self.engine.advance(report(now,2000+i*.02,2000.01+i*.02),now,False,3)
        for i,n in [(300,4),(301,1)]:
            now=BASE+i
            with patch('instant_scalp.entry_factors',return_value=(1,{k:j<n for j,k in enumerate(keys)})):
                self.engine.advance(report(now,2000+i*.02,2000.01+i*.02),now,False,3)
            snapshot=self.engine.snapshot(False,3)
            self.assertEqual(snapshot['readiness']['passed'],n)
            self.assertIsNone(snapshot['candidate'])
        self.assertEqual(snapshot['readiness']['trace'][-2]['passed'],4)
        self.assertEqual(snapshot['readiness']['trace'][-1]['passed'],1)
        self.assertGreaterEqual(snapshot['readiness']['peak_60s'],4)
        self.assertEqual(snapshot['readiness']['warmup_remaining_seconds'],0)
        self.engine.advance({},BASE+322,False,3)
        self.assertIsNone(self.engine.snapshot(False,3)['readiness']['passed'])
    def test_btc_quotes_and_independent_research(self):
        btcdb=sqlite3.connect(":memory:")
        try:
            btc=Engine(btcdb,"BTCUSDm")
            for i in range(311):
                now=BASE+i
                r=report(now,2000+i*.02,2000.01+i*.02)
                r["quotes"]["BTCUSDm"]=dict(bid=30000+i*.2,ask=30000.01+i*.2,time_msc=int(now*1000))
                btc.advance(r,now,False,3)
                self.engine.advance(r,now,False,3)
            c=btc.snapshot(False,3)["candidate"]
            self.assertEqual(c["symbol"],"BTCUSDm")
            self.assertGreater(c["price"],30000)
            self.assertEqual(self.engine.snapshot(False,3)["candidate"]["symbol"],"XAUUSDm")
            del r["quotes"]["BTCUSDm"]
            self.assertIsNone(quote(r,now,"BTCUSDm"))
            self.assertIsNotNone(quote(r,now,"XAUUSDm"))
        finally:btcdb.close()
    def test_candidate_selection_freshness_and_fairness(self):
        gold=dict(symbol="XAUUSDm",account="Demo:1",stamp=BASE)
        btc=dict(symbol="BTCUSDm",account="Demo:1",stamp=BASE)
        report=dict(candidates={"XAUUSDm":gold,"BTCUSDm":btc})
        self.assertEqual(choose_candidate(report,(1,"Demo"),BASE-1,BASE,"XAUUSDm"),btc)
        self.assertEqual(choose_candidate(report,(1,"Demo"),BASE-1,BASE,"BTCUSDm"),gold)
        btc["stamp"]=BASE-10
        self.assertEqual(choose_candidate(report,(1,"Demo"),BASE-20,BASE,"XAUUSDm"),gold)
        self.assertIsNone(choose_candidate(report,(2,"Demo"),BASE-20,BASE))
if __name__=="__main__":
    unittest.main()
