import json
import sqlite3
import tempfile
import unittest
import time
from pathlib import Path
from predictive_v3 import DAY, Shadow, Study, review, decide, compare

X = [1,.4,.8,.9,.3,.4,.1,.6,0,.6,.2]
GOLD = 'XAUUSDm'
NOW = 10*DAY

class Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source=Path(tmp.name)/'quotes.sqlite'
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.history=sqlite3.connect(self.source)
        self.addCleanup(self.history.close)
        self.history.execute('CREATE TABLE continuation_v1(account,symbol,moment,features,standard,extended)')
        with self.history:
            self.history.executemany('INSERT INTO continuation_v1 VALUES(?,?,?,?,?,?)',
              [('a',GOLD,d*DAY+i*200,json.dumps(X),.10,.4 if d<9 else -1.) for d in range(6,10) for i in range(42)])
        self.study=Study(self.source,GOLD,self.db)

    def test_future_loss_and_isolation(self):
        r,m=review(self.source,'a',GOLD,NOW)
        self.assertEqual(r['test_days'],1)
        self.assertEqual(r['v3']['count'],42)
        self.assertEqual(r['v3']['net_r'],-42.)
        self.assertEqual(r['matched']['net_r'],4.2)
        self.assertEqual(r['stress']['net_r'],-44.1)
        self.assertFalse(review(self.source,'b',GOLD,NOW)[1])
        self.assertFalse(review(self.source,'a','BTCUSDm',NOW)[1])
        self.assertFalse(decide(m,X[:6]+[.19]+X[7:])['take'])

    def test_btc_freezes_before_loss_and_tracks_new_signals_only(self):
        self.assertNotIn('btc',review(self.source,'a',GOLD,NOW)[0])
        with self.history:
            self.history.execute("INSERT INTO continuation_v1 SELECT account,'BTCUSDm',moment,features,extended,extended FROM continuation_v1")
        r,_=review(self.source,'a','BTCUSDm',NOW)
        self.assertEqual(r['btc']['selected']['net_r'],-42.)
        with self.history:
            self.history.execute("DELETE FROM continuation_v1 WHERE moment>=?",(9*DAY,))
        s=Study(self.source,'BTCUSDm',self.db)
        signal=dict(self.signal(),symbol='BTCUSDm')
        s.step('a',(NOW,100,100.01),signal)
        d=json.loads(self.db.execute('SELECT decision FROM predictions').fetchone()[0])
        self.assertTrue(d.pop('btc')['take'])
        r=s.step('a',(NOW+1,101.5,101.51),None)
        self.assertEqual(r['forward']['btc']['selected']['count'],1)
        self.db.execute('UPDATE predictions SET decision=?',(json.dumps(d),))
        self.assertEqual(s.summary()['btc']['all']['count'],0)

    def signal(self,t=NOW,runner=False):
        return dict(account='a',symbol=GOLD,stamp=t,x=X,direction=1,price=100.01,distance=1.,runner=runner)

    def test_precommit_before_prices_and_match_original_runner(self):
        s=self.study
        # Only earlier profitable training days remain.
        with self.history:self.history.execute('DELETE FROM continuation_v1 WHERE moment>=?',(9*DAY,))
        r=s.step('a',(NOW,100,100.01),self.signal(runner=True))
        self.assertTrue(r['current']['take'])
        self.assertEqual(r['current']['hold'],180)
        self.assertIsNone(self.db.execute('select standard from predictions').fetchone()[0])
        r=s.step('a',(NOW+1,101.5,101.51),None)
        self.assertEqual(r['forward']['baseline']['net_r'],1.16)
        self.assertEqual(r['forward']['v3']['net_r'],1.16)
        self.assertEqual(r['forward']['matched']['count'],1)
        self.assertFalse(s.step('a',(NOW+2,100,100.01),self.signal(NOW+2))['tracking'])
        fresh=Study(self.source,GOLD,self.db)
        self.assertFalse(fresh.step('a',(NOW+3,100,100.01),self.signal(NOW+3))['tracking'])

    def test_gap_and_switch_drop_path(self):
        s=self.study
        s.step('a',(NOW,100,100.01),self.signal())
        r=s.step('a',(NOW+20,101.5,101.51),None)
        self.assertFalse(r['tracking'])
        self.assertEqual(r['forward']['baseline']['count'],0)
        self.assertTrue(s.step('a',(NOW+220,100,100.01),self.signal(NOW+220))['tracking'])
        r=s.step('b',(NOW+221,101.5,101.51),None)
        self.assertFalse(r['tracking'])
        self.assertFalse(r['trained'])

    def test_skips_not_counted_as_wins(self):
        r=compare([(.4,dict(take=False,reason='Spread'),None)])
        self.assertEqual(r['baseline']['count'],1)
        self.assertEqual(r['matched']['count'],0)
        self.assertEqual(r['skips'],{'Spread':1})

    def test_background_worker_records_both_sides_without_mutating_signal(self):
        worker=Shadow(self.source,GOLD)
        try:
            signal=self.signal()
            before=dict(signal)
            worker.submit('a',(NOW,100,100.01),signal)
            worker.submit('a',(NOW+1,98.,98.01),None)
            deadline=time.monotonic()+5
            while time.monotonic()<deadline and (worker.report or {}).get('stamp')!=NOW+1:
                time.sleep(.01)
            self.assertEqual(worker.report['forward']['baseline']['count'],1)
            self.assertEqual(before,signal)
            self.assertIsNone(worker.submit('other',None,None))
        finally:
            worker.close()
            self.assertFalse(worker.thread.is_alive())

class Sessions(unittest.TestCase):
    def test_btc_session_stress(self):
        from predictive_v3 import btc_sessions,btc_pick
        def fit(v):
            return btc_sessions([(d*DAY+i*200,X,(v,2)) for d in range(3) for i in range(10)])
        self.assertFalse(btc_pick(fit(.04),NOW,X)['take'])
        self.assertTrue(btc_pick(fit(.1),NOW,X)['take'])
        self.assertFalse(btc_pick(fit(.1),NOW+14400,X)['take'])
        self.assertFalse(btc_pick(fit(.1),NOW,X[:6]+[.19]+X[7:])['take'])
