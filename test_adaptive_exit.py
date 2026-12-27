import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from adaptive_exit import DAY, Comparison, Replay, Sleeve, plan, summarize
from instant_archive import Archive


def history(high=105., mirror=False):
    # Past-only, confirmed peak and trough; no future bars.
    marks=[(0,100.),(90,high),(275,98.8),(310,100.3)]
    result=[]
    for (start,a),(end,b) in zip(marks,marks[1:]):
        for t in range(start,end):
            mid=a+(b-a)*(t-start)/(end-start)
            bid,ask=mid-.05,mid+.05
            result.append((t,200-ask,200-bid) if mirror else (t,bid,ask))
    result.append((310,99.65,99.75) if mirror else (310,100.25,100.35))
    return result


def factors(side=1, distance=3.):
    return dict(distance=distance,efficiency=.6*side,pressure=.4*side,spread_shock=1.)


class AdaptiveExitTests(unittest.TestCase):
    def test_swing_stop_and_target_bounded_on_both_sides(self):
        for side in (1,-1):
            with self.subTest(side=side):
                p,reason=plan(history(mirror=side==-1),factors(side),side)
                self.assertIsNone(reason)
                self.assertGreater(p["risk"],0)
                self.assertLessEqual(p["risk"],p["base"])
                self.assertLess(p["stop"],p["entry"])
                self.assertGreater(p["target"],p["entry"])
                self.assertLessEqual(p["target"],p["runner_target"])
                self.assertGreaterEqual(p["net_rr"],1.10)

    def test_nearby_target_rejected_not_forced_through_structure(self):
        p,reason=plan(history(high=100.55),factors(),1)
        self.assertIsNone(p)
        self.assertIn("Insufficient net reward",reason)

    def test_no_valid_swing_never_widens_stop(self):
        p,reason=plan(history(),factors(distance=.20),1)
        self.assertIsNone(p)
        self.assertIn("original risk",reason)

    def test_two_legs_can_exit_independently_and_never_widen(self):
        p=dict(entry=100.,stop=99.,target=101.35,runner_target=102.,risk=1.,cost=.04,strong=True)
        first,runner=Sleeve(p,0,False),Sleeve(p,0,True)
        first.advance(10,100.6,.8);runner.advance(10,100.6,.8)
        self.assertGreater(first.stop,runner.stop)
        original=runner.stop
        first.advance(20,100.25,.8);runner.advance(20,100.25,.8)
        self.assertIsNotNone(first.result)
        self.assertIsNone(runner.result)
        self.assertEqual(runner.stop,original)
        runner.advance(90,100.9,.8)
        self.assertIsNone(runner.result)
        runner.advance(180,101.1,.8)
        self.assertEqual(runner.reason,"Time/momentum exit")

    def test_adverse_gap_and_cost_are_not_clipped(self):
        p=dict(entry=100.,stop=99.,target=101.4,runner_target=102.,risk=1.,cost=.04,strong=True)
        x=Sleeve(p,0,False)
        x.advance(1,98.4,0)
        self.assertAlmostEqual(x.result,-1.64)
        y=Sleeve(p,0,False)
        y.advance(1,103,0)
        self.assertAlmostEqual(y.result,1.36)

    def test_chronological_holdout_and_rejected_entries_count_zero(self):
        rows=[]
        for day in range(8):
            for i in range(30):
                accept=i%3!=0
                rows.append(dict(stamp=day*DAY+i*200,baseline=-.1,adaptive=.4 if accept else 0.,
                                 same_volume=.2 if accept else 0.,accepted=accept,
                                 veto=None if accept else "No structure",runner=False))
        result=summarize(rows)
        self.assertEqual(result["holdout_days"],2)
        self.assertEqual(result["holdout_signals"],60)
        self.assertEqual(result["holdout_accepted"],40)
        self.assertEqual(result["adaptive"]["count"],60)
        self.assertEqual(result["adaptive"]["flat"],20)
        self.assertEqual(result["matched_adaptive"]["count"],40)
        self.assertEqual(result["validation"],"candidate for demo review")
        self.assertEqual(summarize(rows[:30])["validation"],"insufficient evidence")
        for r in rows:r["adaptive"]=-.4 if r["accepted"] else 0.
        self.assertEqual(summarize(rows)["validation"],"not validated")

    def test_replay_uses_same_entry_rules_and_does_not_invent_missing_exit(self):
        f=dict(distance=1.,efficiency=.5,pressure=.3,spread_shock=1.)
        ticks=[dict(time_msc=1000*t,bid=100.,ask=100.1) for t in range(370)]
        with patch("adaptive_exit.features",return_value=f),patch("adaptive_exit.entry_factors",return_value=(1,dict(a=True))),patch("adaptive_exit.plan",return_value=(None,"No structure")):
            r=Replay()
            r.consume(ticks,0,370,1000)
            self.assertIsNotNone(r.active)
            r.finish()
            self.assertEqual(r.incomplete,1)
            self.assertFalse(r.rows)
            r=Replay()
            ticks.extend(dict(time_msc=1000*t,bid=100.6,ask=100.7) for t in range(370,410))
            r.consume(ticks,0,410,1000)
            self.assertEqual(len(r.rows),1)
            self.assertFalse(r.rows[0]["accepted"])
            self.assertEqual(r.rows[0]["adaptive"],0.)
            self.assertAlmostEqual(r.rows[0]["baseline"],.35)

    def test_accepted_replay_advances_both_sleeves_with_quote_deque(self):
        # Exercise the actual accepted Comparison path, not just vetoes or Sleeve in isolation.
        for side in (1, -1):
            with self.subTest(side=side):
                h=history(mirror=side==-1)
                stamp,bid,ask=h[-1]
                comparison=Comparison(stamp,bid,ask,h,factors(side),side,False)
                self.assertIsNotNone(comparison.plan)
                self.assertEqual(len(comparison.sleeves),2)
                p=comparison.plan
                for i in range(1,11):
                    price=side*(p["entry"]+i*(p["runner_target"]-p["entry"])/10)
                    edge=.1
                    row=comparison.advance(stamp+i,price if side==1 else price-edge,
                                           price+edge if side==1 else price)
                    if row is not None:
                        break
                self.assertIsNotNone(row)
                self.assertTrue(row["accepted"])
                self.assertEqual(row["exit_reasons"],["Target","Target"])
                self.assertGreater(row["adaptive"],0.)

    def test_archive_preserves_separate_superficial_and_adaptive_results(self):
        with tempfile.TemporaryDirectory() as folder:
            a=Archive(Path(folder)/"test.sqlite")
            try:
                a.save_review(dict(account="Demo:42",status="completed",results={"old":1}))
                a.save_review(dict(account="Demo:42",kind="adaptive_exit",status="completed",results={"new":2}))
                self.assertEqual(a.review("Demo:42")["results"],{"old":1})
                self.assertEqual(a.review("Demo:42","adaptive_exit")["results"],{"new":2})
                self.assertFalse(a.review("Demo:99","adaptive_exit"))
            finally:a.close()


if __name__ == "__main__":
    unittest.main()
