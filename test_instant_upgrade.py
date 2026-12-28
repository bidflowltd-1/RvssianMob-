"""Upgrade and fallback checks use temporary data and a mock MT5 terminal."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch,Mock

from instant_archive import Archive
from instant_intelligence import SignalJournal
import instant_demo as demo
from instant_scalp import SuperficialStudy,Engine,SYMBOL
from instant_triangle import detect,choose
from scalp import Candle
from test_instant_demo import Adapter,ACCOUNT,NOW
import server

KEY=demo.identity(ACCOUNT)
CLOSE=int(NOW//120)*120


def make_bars(side):
    rows=[]
    for i in range(60):
        upper=2012-.1*i
        lower=1988+.1*i
        o,h,l,c=2000.,2001.,1999.,2000.
        if i in (4,24,44):h=upper
        if i in (8,28,48):l=lower
        if i==59:
            if side==1:o,h,l,c=lower+.4,lower+2,lower,lower+1.7
            else:o,h,l,c=upper-.4,upper,upper-2,upper-1.7
        t=CLOSE-7200+120*i
        rows.extend([Candle(t,o,h,l,c,.01),Candle(t+60,c,h,l,c,.01)])
    return rows


def context(side=1):
    plan=detect(make_bars(side),CLOSE)
    price=plan['price']+side*.1
    f=dict(vector=[side*.5,-side*.2,-side,.3*side,.3*side,.01],distance=1,
           changes=20,efficiency=side*.4,spread_shock=1.)
    q=dict(features=f,account=KEY,bid=price,ask=price+.01,stamp=NOW,
           trends=(side*.25,side*.3),model=None,entry=None)
    a=dict(server=ACCOUNT[1],account=ACCOUNT[0],sampled_at=NOW,
           scalp=dict(markets={SYMBOL:dict(triangle=plan)}))
    r=dict(markets={SYMBOL:dict(triangle_quote=q,readiness=dict(passed=3))})
    return r,a,q


class TriangleTests(unittest.TestCase):
    def test_closed_bounce_and_rejection_no_lookahead_or_breakout(self):
        for side in (-1,1):
            bars=make_bars(side)
            plan=detect(bars,CLOSE)
            self.assertEqual(plan['side'],side)
            self.assertEqual(plan,detect(bars+[Candle(CLOSE,2000,5000,1,1,0)],CLOSE))
            self.assertIsNone(detect(bars[:-1],CLOSE))
            self.assertIsNone(detect(bars[:24]+bars[25:],CLOSE))
            self.assertIsNone(detect(bars+[Candle(CLOSE,2000,2010,1990,2000,.01),
                Candle(CLOSE+60,2000,2010,1990,2010,.01)],CLOSE+120))

    def test_quote_engine_can_find_a_real_reversal_without_changing_normal_signals(self):
        for side in (1,-1):
            with closing(sqlite3.connect(':memory:')) as db:
                e=Engine(db,SYMBOL)
                research,analysis,q=context(side)
                for age in range(305,-1,-1):
                    t=NOW-age
                    mid=q['bid']+side*((age-180)*.025-1.8 if age>180 else -age*.01)
                    report=dict(account=ACCOUNT[0],server=ACCOUNT[1],reader_running=True,sampled_at=t,
                        quotes={SYMBOL:dict(bid=mid-.005,ask=mid+.005,time_msc=int(t*1000))})
                    e.advance(report,t,False,1)
                market=e.signal_snapshot(False,1)
                self.assertIsNone(market['candidate'])
                self.assertNotIn('triangle_quote',e.snapshot(False,1))
                market['triangle_quote']=e.triangle_quote
                research['markets'][SYMBOL]=market
                for profile in ('standard','superficial'):
                    candidate,reason=choose(research,analysis,KEY,profile,CLOSE-1,NOW,[])
                    self.assertIsNotNone(candidate,reason)
                    self.assertEqual(candidate['direction'],side)

    def test_preferences_upgrade_and_account_isolation(self):
        previous=dict(count=2,profile='superficial',day_limit=180,sizing='fixed',max_lot=.02,group_lots=.05)
        state=dict(instant_demo_preferences={KEY:previous})
        with patch.multiple(server,state=state,write_state=Mock()):
            upgraded=server.instant_settings(previous,ACCOUNT)
            self.assertIs(upgraded['triangle'],False)
            self.assertEqual({k:upgraded[k] for k in previous},previous)
            server.save_instant_settings(ACCOUNT,dict(upgraded,triangle=True))
            self.assertIs(server.instant_settings(previous,ACCOUNT)['triangle'],True)
            self.assertIs(server.instant_settings(previous,(100,'Other'))['triangle'],False)
            with self.assertRaises(ValueError):server.instant_settings(dict(previous,triangle='false'),ACCOUNT)

    def test_freshness_account_discipline_trends_and_vetoes(self):
        for side in (1,-1):
            r,a,q=context(side)
            def check(at=CLOSE-1,groups=()):
                return choose(r,a,KEY,'superficial',at,NOW,groups)[0]
            self.assertEqual(check()['direction'],side)
            self.assertIsNone(check(CLOSE))
            self.assertIsNone(check(groups=[dict(symbol=SYMBOL,triangle_close=CLOSE)]))
            for obj,name,value in [(q,'stamp',NOW-4),(a,'sampled_at',NOW-4),(q,'account','Other:1'),
                    (a,'account',333),(q,'trends',(.3,-.114)),(q,'model',[-7.]),(q,'entry',[-7.]),
                    (q['features'],'spread_shock',2.1),(q['features'],'changes',1)]:
                with patch.dict(obj,{name:value}):self.assertIsNone(check(),name)
            r['markets'][SYMBOL]['readiness']['passed']=6
            self.assertIsNone(check())

    def test_normal_wins_opt_in_and_approval_still_required(self):
        for enabled,normal in ((False,False),(True,True),(True,False)):
            r,a,q=context()
            adapter=Adapter()
            adapter.for_symbol=lambda s:adapter
            mt=adapter.mt5
            mt.tick.bid=q['bid'];mt.tick.ask=q['ask']
            if normal:r['candidates']={SYMBOL:dict(symbol=SYMBOL,account=KEY,direction=1,price=q['ask'],distance=1.,stamp=NOW)}
            feed=SimpleNamespace(analysis=SimpleNamespace(report=a))
            state=dict(server.DEFAULT,instant_demo_ledger={})
            arm=dict(permissions=server.market_permissions(dict(XAUUSDm=1,BTCUSDm=1),CLOSE-1),account=ACCOUNT,profile='standard',count=1,at=CLOSE-1,triangle=enabled)
            obs=Mock()
            obs.read.return_value=r
            with patch.multiple(server,state=state,instant_demo_arm=arm,instant_demo_status={},instant_observer=obs,
                    broker=adapter,signal_journal=SignalJournal(),demo_arm={},premium=Mock(return_value=True),
                    restart_required=False,training_status={'status':'completed'},live_feed=feed,write_state=Mock(),log=Mock()),\
                    patch('time.time',return_value=NOW),patch('instant_triangle.choose',wraps=choose) as fallback:
                server.process_instant(ACCOUNT)
                self.assertEqual(fallback.call_count,int(enabled and not normal))
                self.assertEqual(len(mt.sent),int(enabled))
                if enabled:
                    g=demo.ledger(state,ACCOUNT)['groups'][0]
                    self.assertEqual(g.get('triangle_close'),None if normal else CLOSE)
                    self.assertEqual(g['hold_seconds'],90)
                    self.assertEqual(arm['permissions'][SYMBOL]['remaining'],0)
                    mt.positions.clear()
                    server.process_instant(ACCOUNT)
                    self.assertEqual(len(mt.sent),1)

    def test_timeout_saved_only_after_confirmed_exit(self):
        a=Adapter()
        c=dict(symbol=SYMBOL,account=KEY,stamp=NOW,direction=1,price=2000.01,distance=1.)
        state={}
        with patch('time.time',return_value=NOW):
            demo.run(a,ACCOUNT,c,NOW-1,1,state,Mock(),Mock())
        g=demo.ledger(state,ACCOUNT)['groups'][0]
        self.assertNotIn('timed_exits',g)
        a.mt5.tick.time=NOW+91
        with patch('time.time',return_value=NOW+91):
            demo.manage(a,ACCOUNT,state,Mock(),Mock())
        self.assertEqual(g['timed_exits'][0]['seconds'],91)
        self.assertEqual(g['timed_exits'][0]['reason'],'90s time limit')


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path=Path(d.name)/'instant-decisions.sqlite'

    def journal(self):
        archive=Archive(self.path)
        self.addCleanup(archive.close)
        self.assertIsNone(archive.problem)
        return SignalJournal(archive)

    def market(self,t):
        return dict(symbol=SYMBOL,superficial=dict(account=KEY,candidate=None,reason='3m -0.114 must reach -0.15'),
            readiness=dict(evaluated_at=t,available=True,passed=6,model_veto=False),
            size_sample=dict(direction=-1),candidate=dict(stamp=t,account=KEY,symbol=SYMBOL))

    def test_more_than_one_page_report_and_repeated_tick(self):
        j=self.journal()
        j.arm(KEY,'superficial',NOW-2)
        for i in range(210):j.publish(self.market(NOW+i))
        j.archive.save_review(dict(status='completed',account=KEY,message='Review complete',finished_at=NOW,
                                   results={SYMBOL:dict(eligible=250)}))
        j.archive.close()
        restored=self.journal()
        restored.publish(self.market(NOW+209))
        self.assertFalse(restored.armed)
        self.assertFalse(restored.wake.is_set())
        page=restored.read(KEY,[],NOW+500)[SYMBOL]
        self.assertEqual(len(page),180)
        self.assertEqual(page[0]['state'],'blocked')
        self.assertIn('-0.114',page[0]['reason'])
        self.assertTrue(all(r['restored'] for r in page))
        older=restored.read(KEY,[],NOW+500,before=page[-1]['stamp'],symbol=SYMBOL)[SYMBOL]
        self.assertEqual(len(older),30)
        self.assertFalse(restored.read('Other:5',[],NOW)[SYMBOL])
        self.assertFalse(restored.read(KEY,[],NOW)['BTCUSDm'])
        self.assertEqual(restored.archive.review(KEY)['results'][SYMBOL]['eligible'],250)
        self.assertFalse(restored.archive.review('Other:5'))

    def test_passive_history_never_prunes_armed_skips(self):
        j=self.journal()
        j.arm(KEY,'superficial',NOW-1)
        j.publish(self.market(NOW))
        j.disarm('Stopped')
        for i in range(1,201):j.publish(self.market(NOW+i))
        j.archive.close()
        rows=self.journal().read(KEY,[],NOW+500,limit=250)[SYMBOL]
        self.assertEqual(len(rows),181)
        self.assertEqual(rows[-1]['state'],'blocked')
        self.assertTrue(all(r['state']=='off' for r in rows[:-1]))

    def test_completion_and_interrupted_checks_never_replay(self):
        j=self.journal()
        j.arm(KEY,'standard',NOW-1)
        for i in range(3):
            m=self.market(NOW+i)
            j.publish(m)
            if i<2:j.select(KEY,dict(markets={SYMBOL:m}),'standard',m['candidate'],NOW+i)
            if i==0:j.finish(KEY,m['candidate'],'Group cap exceeded')
        j.archive.close()
        other=self.journal()
        rows=other.read(KEY,[],NOW+20)[SYMBOL]
        self.assertEqual([r['state'] for r in rows],['skipped','uncertain','blocked'])
        self.assertIn('Group cap',rows[2]['reason'])
        groups=[dict(stamp=NOW+1,symbol=SYMBOL,count=1,sent=1,receipts=[dict(confirmed=True)])]
        self.assertEqual(other.read(KEY,groups,NOW+20)[SYMBOL][1]['state'],'executed')
        self.assertFalse(other.wake.is_set())

    def test_old_schema_review_rebuild_and_daily_expiry(self):
        path=self.path.with_name('instant-scalp.sqlite')
        day=int(NOW//86400)
        with closing(sqlite3.connect(path)) as db:
            db.execute('CREATE TABLE superficial_v1(account TEXT,symbol TEXT,moment REAL,features TEXT,standard REAL,medium REAL,extended REAL,PRIMARY KEY(account,symbol,moment))')
            for i in range(320):
                side=1 if i%2 else -1
                db.execute('INSERT INTO superficial_v1 VALUES(?,?,?,?,?,?,?)',
                    (KEY,SYMBOL,day*86400-(321-i)*1000,json.dumps([1.,side]),.35*side,.6*side,.8*side))
            db.commit()
        for i in range(2):
            with closing(sqlite3.connect(path)) as db:
                study=Engine(db).superficial
                study.switch(KEY)
                study.review(day)
                self.assertEqual(study.eligible,320)
                self.assertTrue(all(study.models.values()))
                if i:self.assertEqual(first,study.models)
                first=study.models
                self.assertIsNone(study.candidate)
                self.assertIsNone(study.path)
                self.assertEqual(json.loads(db.execute('SELECT models FROM superficial_reviews_v1').fetchone()[0]),first)
        with closing(sqlite3.connect(path)) as db:
            study=SuperficialStudy(db,SYMBOL)
            study.switch(KEY)
            study.review(day+31)
            self.assertFalse(study.models)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM superficial_v1').fetchone()[0],320)


class MeasuredResults(unittest.TestCase):
    def test_only_matched_confirmed_positions_are_attributed(self):
        from instant_triangle import performance
        groups=[dict(symbol=SYMBOL,triangle_close=CLOSE if i==2 else None,
            receipts=[dict(confirmed=i!=4,position_id=i)]) for i in (1,2,3,4)]
        closed=[dict(position=str(i),symbol=SYMBOL,source='Aurum Instant Scalp' if i!=3 else 'Manual',
                    net=i-1.5) for i in (1,2,3,4,5)]
        self.assertEqual(performance(groups,closed),{SYMBOL:dict(
            normal=dict(count=1,net=-.5),triangle=dict(count=1,net=.5))})

    def test_delayed_storage_never_delays_signal_wake(self):
        with tempfile.TemporaryDirectory() as folder:
            archive=Archive(Path(folder)/'decisions.sqlite')
            try:
                j=SignalJournal(archive)
                j.arm(KEY,'standard',NOW-1)
                with closing(sqlite3.connect(archive.path)) as db:
                    db.execute('BEGIN IMMEDIATE')
                    m=ArchiveTests().market(NOW)
                    j.publish(m)
                    self.assertTrue(j.wake.is_set())
                    j.select(KEY,dict(markets={SYMBOL:m}),'standard',m['candidate'],NOW)
                    j.finish(KEY,m['candidate'],'Quote moved')
                    db.rollback()
            finally:archive.close()
            self.assertFalse(archive.problem)
            self.assertEqual(archive.page(KEY,SYMBOL,float('inf'),1)[0]['reason'],'Quote moved')
