"""Deterministic research, selection and mock MT5 checks. No broker connection."""
import json
import sqlite3
import unittest
from unittest.mock import Mock, patch

import instant_demo
import instant_scalp as scalp
from test_instant_demo import Adapter, ACCOUNT, NOW
from test_instant_scalp import BASE, report


class StudyTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.engine=scalp.Engine(self.db)

    def advance(self,i,side=1):
        t=BASE+i
        bid=2000+side*.02*i
        self.engine.advance(report(t,bid,bid+.01),t,False,3)

    def test_new_study_failure_cannot_stop_standard(self):
        # Each failure is injected into the optional study with the original
        # six-factor policy and original model untouched.
        for method in ('review','observe','evaluate'):
            with self.subTest(method=method):
                other=sqlite3.connect(':memory:')
                reference=scalp.Engine(other)
                db=sqlite3.connect(':memory:')
                try:
                    broken=scalp.Engine(db)
                    with patch.object(broken.superficial,method,side_effect=ValueError('optional research error')):
                        for i in range(311):
                            t=BASE+i
                            q=report(t,2000+i*.02,2000+i*.02+.01)
                            reference.advance(q,t,False,3)
                            broken.advance(q,t,False,3)
                            self.assertEqual(broken.candidate,reference.candidate)
                            self.assertEqual(broken.factors,reference.factors)
                        self.assertIsNotNone(broken.candidate)
                        self.assertIsNone(broken.study_snapshot()['candidate'])
                        self.assertIn('Standard continues',broken.study_snapshot()['reason'])
                        research=dict(candidates={'XAUUSDm':broken.candidate},
                                      markets={'XAUUSDm':broken.snapshot(False,3)})
                        self.assertEqual(scalp.choose_candidate(research,(1,'Demo'),BASE,BASE+310,
                                                                profile='standard'),broken.candidate)
                        self.assertIsNone(scalp.choose_candidate(research,(1,'Demo'),BASE,BASE+310,
                                                                profile='superficial'))
                    for i in range(311,346):
                        t=BASE+i
                        broken.advance(report(t,2000+i*.02,2000+i*.02+.01),t,False,3)
                    self.assertIsNotNone(broken.superficial.candidate)
                finally:
                    db.close()
                    other.close()

    def test_both_windows_and_conflicting_three_minute_trend(self):
        for side in (1,-1):
            history=[(i,2000+side*i,2000.1+side*i) for i in range(181)]
            self.assertEqual(scalp.rolling_trends(history),(side,side))
            self.assertIsNone(scalp.rolling_trends(history[20:]))
            self.assertIsNone(scalp.rolling_trends(history[:20]+history[31:]))
        for i in range(311):
            t=BASE+i
            # The 30s/120s/300s trend is up, but price is below its 180s high.
            bid=2000+i*.02+10*max(0,1-abs(i-130)/25)
            self.engine.advance(report(t,bid,bid+.01),t,False,3)
        self.assertIsNotNone(self.engine.candidate)
        study=self.engine.superficial
        self.assertGreater(study.trends[0],.15)
        self.assertLess(study.trends[1],0)
        self.assertIsNone(study.candidate)

    def test_unvalidated_holds_default_to_90_and_do_not_inherit_runner(self):
        for i in range(310):self.advance(i,-1)
        self.engine.runner_model=[5.]+[0.]*10
        self.advance(310,-1)
        self.assertTrue(self.engine.candidate['runner'])
        c=self.engine.superficial.candidate
        self.assertFalse(c['runner'])
        self.assertEqual((c['direction'],c['hold_seconds']),(-1,90))
        self.assertIsNone(self.engine.batch)
        self.engine.superficial.models={'entry':[-5.]+[0.]*12}
        self.advance(311,-1)
        self.assertIsNone(self.engine.superficial.candidate)
        self.assertIsNotNone(self.engine.candidate)
        self.engine.model=[-5.]+[0.]*6
        self.engine.superficial.models={}
        self.advance(312,-1)
        self.assertIsNone(self.engine.superficial.candidate)
        self.assertIsNone(self.engine.candidate)

    def test_training_while_disarmed_is_scoped_and_gap_discards_paths(self):
        for i in range(311):self.advance(i)
        self.assertIsNotNone(self.engine.superficial.path)
        self.advance(340)
        self.assertIsNone(self.engine.superficial.path)
        for i in range(341,1000):self.advance(i)
        rows=self.db.execute('SELECT account,symbol,moment,features FROM superficial_v1 ORDER BY moment').fetchall()
        self.assertGreaterEqual(len(rows),2)
        self.assertTrue(all(b[2]-a[2]>=190 for a,b in zip(rows,rows[1:])))
        self.assertEqual(rows[0][:2],('Demo:1','XAUUSDm'))
        self.assertEqual(len(json.loads(rows[0][3])),13)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM batches').fetchone()[0],0)
        self.engine.advance(report(BASE+1000,account=2),BASE+1000,False,3)
        self.assertEqual(self.engine.superficial.count,0)
        self.assertIsNone(self.engine.superficial.candidate)
        self.assertIsNone(self.engine.superficial.path)
        other=scalp.SuperficialStudy(self.db,'BTCUSDm')
        other.switch('Demo:1')
        other.review(BASE//86400+1)
        self.assertEqual(other.count,0)

    def test_quote_path_stop_target_and_exact_time_limits_both_sides(self):
        for side in (-1,1):
            p=dict(start=0,entry=100,side=side,distance=1,compare_mid=True)
            def step(t,r):
                price=100+side*r
                return scalp.observe_exits(p,t,price if side==1 else price-.01,price+.01 if side==1 else price)
            for t,r in [(20,.30),(60,.45),(90,.56),(119,.65)]:
                self.assertFalse(step(t,r))
            self.assertNotIn('medium',p)
            self.assertFalse(step(120,.70))
            self.assertAlmostEqual(p['medium'],.66)
            self.assertNotIn('extended',p)
            self.assertTrue(step(180,.9))
            self.assertAlmostEqual(p['standard'],.35)
            self.assertAlmostEqual(p['extended'],.86)
            p=dict(start=0,entry=100,side=side,distance=1,compare_mid=True)
            self.assertTrue(step(90,.10))
            self.assertEqual(p['standard'],p['extended'])
            self.assertEqual(p['standard'],p['medium'])

    def test_daily_training_embargo_and_regime_reversal(self):
        day=BASE//86400
        rows=[]
        for i in range(320):
            signal=1 if i%2 else -1
            base=.35 if signal==1 else -.35
            rows.append((day*86400-(321-i)*1000,[1.,signal],base,base+.25*signal,base+.45*signal))
        self.assertFalse(scalp.fit_superficial(rows[:239])[0])
        self.assertFalse(scalp.fit_superficial([(i*200,*row[1:]) for i,row in enumerate(rows)])[0])
        self.db.executemany("INSERT INTO superficial_v1 VALUES(?,?,?,?,?,?,?)",
            [('Demo:1','XAUUSDm',t,json.dumps(x),a,b,c) for t,x,a,b,c in rows])
        self.db.execute("INSERT INTO superficial_v1 VALUES(?,?,?,?,?,?,?)",
            ('Demo:1','XAUUSDm',day*86400-150,'[1, 1]',0.,0.,0.))
        study=self.engine.superficial
        study.switch('Demo:1')
        study.review(day)
        self.assertTrue(all(study.models.values()),study.evidence)
        self.assertIn('80 held-out',study.evidence)
        reversed_rows=rows[:240]+[(t,x,-a,-b,-c) for t,x,a,b,c in rows[240:]]
        self.assertFalse(any(scalp.fit_superficial(reversed_rows)[0].values()))

    def test_hold_models_require_each_step_and_current_conditions(self):
        for i in range(310):self.advance(i)
        study=self.engine.superficial
        positive=[3.]+[0.]*12
        for i,(models,limit) in enumerate([({'long':positive},90),({'medium':positive},120),
                                          ({'medium':positive,'long':positive},180)]):
            study.models=models
            self.advance(310+i)
            self.assertEqual(study.candidate['hold_seconds'],limit)
        base=self.engine.candidate
        study.evaluate(base,dict(scalp.features(self.engine.history),spread_shock=1.8))
        self.assertEqual(study.candidate['hold_seconds'],90)
        self.engine.advance({},BASE+313,False,3)
        self.assertIsNone(study.candidate)

    def test_selection_isolated_stale_foreign_and_alternating(self):
        for i in range(311):self.advance(i)
        snap=self.engine.snapshot(False,3)
        c=snap['superficial']['candidate']
        btc=dict(c,symbol='BTCUSDm')
        research={'markets':{'XAUUSDm':snap,'BTCUSDm':{'superficial':{'candidate':btc}}},
                  'candidates':{'XAUUSDm':snap['candidate']}}
        def pick(profile='superficial',account=1,age=0):
            return scalp.choose_candidate(research,(account,'Demo'),BASE,BASE+310+age,'XAUUSDm',profile)
        self.assertEqual(pick(),btc)
        self.assertEqual(pick('standard'),snap['candidate'])
        self.assertIsNone(pick(account=2))
        self.assertIsNone(pick(age=4))
        self.assertIsNone(pick('unknown'))
        research['markets']={}
        self.assertIsNone(pick())


class DemoTests(unittest.TestCase):
    def enter(self,side=1,limit=120,**changes):
        self.adapter=Adapter()
        self.state={}
        self.m=self.adapter.mt5
        c=dict(symbol='XAUUSDm',account=instant_demo.identity(ACCOUNT),stamp=NOW,direction=side,
               price=2000.01 if side==1 else 2000.,distance=1.,profile='superficial',
               trend_120=side*.4,trend_180=side*.3,hold_seconds=limit,runner=True,
               runner_score=.8,long_score=.75)
        c.update(changes)
        with patch('time.time',return_value=NOW):
            return instant_demo.run(self.adapter,ACCOUNT,c,NOW-1,1,self.state,Mock(),Mock(),profile='superficial')

    def step(self,side,elapsed,movement):
        p=self.m.positions[0]
        t=self.m.tick
        t.time=NOW+elapsed
        t.bid=p.price_open+side*movement-(.01 if side==-1 else 0)
        t.ask=t.bid+.01
        instant_demo.manage(self.adapter,ACCOUNT,self.state,Mock(),Mock(),t.time)

    def test_both_sides_use_original_limit_and_never_loosen_stop(self):
        for side in (1,-1):
            for limit in (120,180):
                self.enter(side,limit)
                p=self.m.positions[0]
                group=self.state['instant_demo_ledger'][instant_demo.identity(ACCOUNT)]['groups'][0]
                self.assertEqual((group['profile'],group['hold_seconds']),('superficial',limit))
                self.state['instant_demo_preferences']={instant_demo.identity(ACCOUNT):{'profile':'standard'}}
                for elapsed,movement in [(40,.35),(91,.60),(limit-1,.75)]:
                    stop=p.sl
                    self.step(side,elapsed,movement)
                    self.assertEqual(len(self.m.positions),1)
                    self.assertGreaterEqual(side*(p.sl-stop),0)
                self.step(side,limit,.76)
                self.assertFalse(self.m.positions)

    def test_no_extension_on_missing_protection_or_reversal(self):
        self.enter()
        self.step(1,90,.7)
        self.assertFalse(self.m.positions)
        self.enter()
        self.step(1,50,.33)
        self.step(1,91,.38)
        self.assertFalse(self.m.positions)

    def test_invalid_extension_or_trend_does_not_submit(self):
        for changes in [dict(trend_120=-.5),dict(trend_180=None),dict(runner_score=.59),
                        dict(limit=180,long_score=None),dict(limit=181),dict(profile='standard')]:
            self.enter(**changes)
            self.assertFalse(self.m.sent)

    def test_saved_profile_through_worker_to_mock_broker(self):
        import server
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        engine=scalp.Engine(db)
        adapter=Adapter()
        adapter.for_symbol=lambda symbol:adapter
        observer=Mock()
        runtime=dict(connection='connected',account=dict(account=ACCOUNT[0],server=ACCOUNT[1],connected=True))
        with patch.multiple(server,broker=adapter,state=dict(server.DEFAULT),snapshot=runtime,
                 instant_demo_arm={},instant_demo_status={},demo_arm={},instant_observer=observer,
                 premium=Mock(return_value=True),write_state=Mock(),log=Mock(),
                 training_status={'status':'completed'},restart_required=False),patch('time.time',return_value=NOW):
            server.save_instant_settings(ACCOUNT,server.instant_settings(dict(count=1,profile='superficial'),ACCOUNT))
            options=server.instant_settings(dict(count=1),ACCOUNT)
            self.assertEqual(options['profile'],'superficial')
            server.instant_demo_arm.update(permissions=server.market_permissions(dict(XAUUSDm=1,BTCUSDm=1),NOW-1),account=ACCOUNT,at=NOW-1,**options)
            for i in range(311):
                t=NOW-310+i
                bid=2000+(i-310)*.02
                r=report(t,bid,bid+.01,account=ACCOUNT[0])
                r['server']=ACCOUNT[1]
                if i==310:engine.superficial.models={'medium':[3.]+[0.]*12}
                engine.advance(r,t,False,1)
            market=engine.snapshot(False,1)
            observer.read.return_value=dict(candidates={'XAUUSDm':market['candidate']},markets={})
            server.process_instant(ACCOUNT)
            self.assertFalse(adapter.mt5.sent)
            observer.read.return_value['markets']['XAUUSDm']=market
            server.process_instant(ACCOUNT)
            self.assertEqual(len(adapter.mt5.sent),1,server.instant_demo_status)
            result=server.instant_status()['recent'][0]
            self.assertEqual(result['profile'],'superficial')
            self.assertEqual(result['hold_seconds'],120)
            self.assertTrue(result['runner'])
            self.assertEqual(len(adapter.mt5.positions),1)
