import unittest
from prospective import (open_db,observe,settle,quote_sample,valid_quote,record_fill,summary,
                         mark_minute,mark_decision,process_pending,quote_status)

BAR=1800000000
NOW=BAR+910

def report(t=NOW,bid=100.,ask=100.1,account=123):
    return dict(account=account,server="demo",quotes={"XAUUSDm":dict(bid=bid,ask=ask,time_msc=int(t*1000))})

def message():
    return dict(account=123,server="demo",symbol="XAUUSDm",bar=BAR,setups=[
        dict(setup="breakout",plan=dict(direction=1,stop=97.1,atr=2.,zone=[99.,101.]),
             aligned=True,forecast_qualified=False,close=100.,reason="forecast rejected"),
        dict(setup="sweep",plan=None,aligned=False,forecast_qualified=False,close=100.,reason="WAIT")])

class ProspectiveTests(unittest.TestCase):
    def setUp(self):self.db=open_db(":memory:")
    def tearDown(self):self.db.close()

    def test_stale_and_wrong_account_are_not_backfilled(self):
        self.assertFalse(observe(self.db,message(),report(account=9),NOW))
        self.assertFalse(observe(self.db,message(),report(NOW-11),NOW))
        self.assertFalse(observe(self.db,message(),report(NOW+121),NOW+121))
        self.assertEqual(self.db.execute("SELECT count(*) FROM observations").fetchone()[0],0)

    def test_before_close_quote_rejected(self):
        self.assertFalse(observe(self.db,message(),report(BAR+899),BAR+900))

    def test_duplicate_never_overwrites_observation(self):
        self.assertTrue(observe(self.db,message(),report(),NOW))
        self.assertTrue(observe(self.db,message(),report(NOW+1,100.5,100.6),NOW+1))
        r=self.db.execute("SELECT entry,observed FROM observations WHERE status='open'").fetchone()
        self.assertAlmostEqual(r["entry"],100.1)
        self.assertEqual(r["observed"],NOW)
        self.assertEqual(self.db.execute("SELECT count(*) FROM observations").fetchone()[0],2)

    def test_target_observed_and_quote_spread(self):
        observe(self.db,message(),report(),NOW)
        settle(self.db,report(NOW+1,106.2,106.3),NOW+1)
        s=summary(self.db,123,"demo","XAUUSDm",NOW+1)
        self.assertEqual(s["counts"],{"rejected":1,"resolved":1})
        self.assertAlmostEqual(s["paper"]["all raw quote entries"]["mean_r"],6.1/3)
        self.assertEqual(s["qualification"]["historical forecast qualified"],0)
        self.assertEqual(s["qualification"]["H1/H4 aligned"],1)

    def test_gap_censored_not_profitable(self):
        observe(self.db,message(),report(),NOW)
        settle(self.db,report(NOW+31,106.2,106.3),NOW+31)
        s=summary(self.db,123,"demo","XAUUSDm",NOW+31)
        self.assertEqual(s["counts"]["censored"],1)
        self.assertEqual(s["paper"],{})

    def test_other_account_cannot_resolve(self):
        observe(self.db,message(),report(),NOW)
        settle(self.db,report(NOW+1,106.2,106.3,account=9),NOW+1)
        self.assertEqual(summary(self.db,123,"demo","XAUUSDm",NOW+1)["counts"]["open"],1)

    def test_sample_minute_deduplication(self):
        q=valid_quote(report(),"XAUUSDm",NOW)
        quote_sample(self.db,report(),"XAUUSDm",q,NOW)
        quote_sample(self.db,report(),"XAUUSDm",q,NOW+1)
        s=summary(self.db,123,"demo","XAUUSDm",NOW+1)
        self.assertEqual(s["spreads"]["samples"],1)
        self.assertAlmostEqual(s["spreads"]["median_bps"],.1/100.05*10000)

    def test_fill_is_actual_entry_only_and_deduplicated(self):
        d=dict(mode="live",deal=1,account=123,server="demo",fill_price=100.1,
               request=dict(symbol="XAUUSDm",type=0,price=100.))
        record_fill(self.db,d,NOW)
        record_fill(self.db,d,NOW)
        record_fill(self.db,dict(d,mode="paper",deal=2),NOW)
        record_fill(self.db,dict(d,deal=3,fill_price=None),NOW)
        s=summary(self.db,123,"demo","XAUUSDm",NOW)
        self.assertEqual(s["execution"]["fills"],1)
        self.assertAlmostEqual(s["execution"]["median_adverse_bps"],10.)
        self.assertEqual(summary(self.db,9,"demo","XAUUSDm",NOW)["execution"]["fills"],0)

    def test_retry_fresh_quote_and_persist_delay(self):
        pending={1:message()}
        self.assertEqual(process_pending(self.db,pending,report(NOW-11),NOW),(0,0))
        self.assertEqual(len(pending),1)
        self.assertEqual(process_pending(self.db,pending,report(NOW+3),NOW+3),(1,0))
        self.assertFalse(pending)
        h=summary(self.db,123,"demo","XAUUSDm",NOW+3)["coverage"]
        self.assertEqual(h["decisions"],{"observed":1})
        self.assertEqual(h["median_decision_delay_seconds"],13)

    def test_retry_expires_without_backfill(self):
        pending={1:message()}
        self.assertEqual(process_pending(self.db,pending,report(NOW+121),NOW+121),(0,1))
        self.assertFalse(pending)
        s=summary(self.db,123,"demo","XAUUSDm",NOW+121)
        self.assertEqual(s["observed_candles"],0)
        self.assertEqual(s["coverage"]["decisions"],{"expired before fresh quote":1})

    def test_account_switch_terminates_pending(self):
        pending={1:message()}
        self.assertEqual(process_pending(self.db,pending,report(account=99),NOW),(0,1))
        self.assertFalse(pending)
        self.assertEqual(summary(self.db,123,"demo","XAUUSDm",NOW)["coverage"]["decisions"],
                         {"account changed before observation":1})

    def test_minute_coverage_and_no_downgrade(self):
        mark_minute(self.db,123,"demo","XAUUSDm",NOW,"reader stale")
        mark_minute(self.db,123,"demo","XAUUSDm",NOW,"fresh")
        mark_minute(self.db,123,"demo","XAUUSDm",NOW,"reader error")
        mark_minute(self.db,123,"demo","XAUUSDm",NOW+120,"old quote timestamp")
        h=summary(self.db,123,"demo","XAUUSDm",NOW+120)["coverage"]
        self.assertEqual(h["minutes"],{"fresh":1,"old quote timestamp":1})
        self.assertEqual(h["unmonitored_minutes"],1)

    def test_late_coverage_not_trade(self):
        mark_decision(self.db,message(),"analysis or timing late: ready",NOW+121)
        self.assertEqual(summary(self.db,123,"demo","XAUUSDm",NOW+121)["observed_candles"],0)

    def test_quote_status_distinguishes_clock_and_reader(self):
        self.assertEqual(quote_status(report(NOW-11),"XAUUSDm",NOW),"old quote timestamp")
        self.assertEqual(quote_status(report(NOW+3),"XAUUSDm",NOW),"future quote timestamp")
        self.assertEqual(quote_status(dict(report(),stale=True),"XAUUSDm",NOW),"reader stale")
        self.assertEqual(quote_status(report(),"XAUUSDm",NOW),"fresh")

if __name__=="__main__":
    unittest.main()
