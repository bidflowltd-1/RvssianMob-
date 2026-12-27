"""Offline bid/ask replay fixtures and local-only control checks. No broker access."""
from contextlib import closing
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
from urllib.error import HTTPError
from urllib.request import Request,urlopen

from instant_history import DAY,HOUR,SPACE,Replay,train_market,verify_terminal
from instant_scalp import Engine,SymbolObserver,SYMBOL,SuperficialStudy
import server

TODAY=21000
ACCOUNT=(42,'Demo')
KEY='Demo:42'


def burst(start,good):
    slope=.02 if good else .002
    for i in range(0,485,5):
        bid=2000+slope*(min(i,300) if good else max(0,min(i,300)-240))+(.0045 if good else -.01)*max(0,i-300)
        yield dict(time_msc=(start+i)*1000,bid=bid,ask=bid+.01)


class Terminal:
    ACCOUNT_TRADE_MODE_DEMO=0
    COPY_TICKS_ALL=-1
    def __init__(self):
        self.info=SimpleNamespace(login=42,server='Demo',trade_mode=0)
        self.calls=[]
    def account_info(self):return self.info
    def terminal_info(self):return SimpleNamespace(connected=True)
    def positions_get(self):return ()
    def orders_get(self):return ()
    def copy_ticks_range(self,symbol,start,end,flags):
        assert flags==self.COPY_TICKS_ALL and end-start==HOUR and end<=TODAY*DAY
        self.calls.append((symbol,start,end))
        if start<(TODAY-4)*DAY or start%DAY>=12*HOUR:return []
        return [tick for i in range(6) for tick in burst(start+600*i,bool(i%2))]


class HistoryTests(unittest.TestCase):
    def setUp(self):
        directory=TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.worker=SymbolObserver(Path(directory.name)/'study.sqlite',None,SYMBOL)
        self.mt=Terminal()
        self.db=sqlite3.connect(self.worker.path)
        self.addCleanup(self.db.close)
        Engine(self.db)

    def train(self):
        return train_market(self.mt,ACCOUNT,self.worker,TODAY,
            lambda:verify_terminal(self.mt,ACCOUNT),lambda message:None)

    def test_same_day_review_validation_persistence_and_repeat(self):
        result=self.train()
        self.assertEqual((result['days_scanned'],result['days'],result['added'],result['eligible']),(7,4,288,288))
        self.assertTrue(self.worker.review_requested.is_set())
        self.assertTrue(all(result['validated'].values()),result)
        self.assertIn('72 held',result['evidence'])
        self.assertEqual(self.train()['added'],0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM superficial_imports_v1').fetchone()[0],288)
        for name in ('batches','observations','continuation_v1','models'):
            self.assertEqual(self.db.execute('SELECT count(*) FROM '+name).fetchone()[0],0)
        for key,symbol in [(KEY,SYMBOL),('Demo:43',SYMBOL),(KEY,'BTCUSDm')]:
            study=SuperficialStudy(self.db,symbol)
            study.switch(key)
            study.review(TODAY)
            self.assertEqual(study.count,288 if (key,symbol)==(KEY,SYMBOL) else 0)
            self.assertIsNone(study.candidate)

    def test_observer_reloads_without_waiting_for_midnight_or_replaying_a_signal(self):
        from test_instant_scalp import report
        from time import monotonic,sleep
        now=TODAY*DAY+600
        self.worker.feed=Mock()
        self.worker.feed.read.return_value=report(now,account=42)
        def wait_for(count):
            deadline=monotonic()+5
            while monotonic()<deadline:
                view=self.worker.read().get('superficial',{})
                if view.get('account')==KEY and view.get('eligible')==count:return view
                sleep(.02)
            self.fail(self.worker.read())
        with patch('time.time',return_value=now):
            self.worker.start()
            try:
                wait_for(0)
                self.train()
                view=wait_for(288)
                self.assertTrue(all(view['validated'].values()))
                self.assertIsNone(view['candidate'])
            finally:
                self.worker.close()

    def test_archived_veto_unavailable_ticks_and_live_neighbours(self):
        self.db.execute("INSERT INTO model_history VALUES(?,?,?,?)",(KEY,TODAY-1,'[-8]','veto'))
        self.db.execute("INSERT INTO model_history VALUES(?,?,?,?)",(KEY,TODAY,'[-8]','future'))
        old=(TODAY-2)*DAY+280
        self.db.execute("INSERT INTO superficial_v1 VALUES(?,?,?,?,?,?,?)",(KEY,SYMBOL,old,'[1]',0,0,0))
        self.db.commit()
        result=self.train()
        self.assertEqual(result['days_scanned'],30)
        self.assertEqual(result['added'],215)
        rows=self.db.execute('SELECT moment FROM superficial_v1 ORDER BY moment').fetchall()
        self.assertIn((old,),rows)
        self.assertTrue(all(b[0]-a[0]>=SPACE for a,b in zip(rows,rows[1:])))
        self.assertLess(rows[-1][0],(TODAY-1)*DAY)
        self.mt.copy_ticks_range=lambda *args:None
        result=self.train()
        self.assertEqual((result['added'],result['ticks'],result['failed_hours']),(0,0,6))
        self.assertFalse(any(result['validated'].values()))

    def test_crossed_invalid_backwards_gap_and_missing_exit(self):
        for bad in (dict(bid=float('nan')),dict(ask=10),dict(time_msc=100),dict(time_msc=None),None):
            with closing(sqlite3.connect(':memory:')) as db:
                replay=Replay(db,KEY,SYMBOL,[],None)
                data=list(burst(0,True))
                if bad is None:del data[62:66]
                else:data[62].update(bad)
                replay.consume(data,0,HOUR,HOUR)
                self.assertEqual(replay.study.count,0)
        with closing(sqlite3.connect(':memory:')) as db:
            replay=Replay(db,KEY,SYMBOL,[],None)
            replay.consume(list(burst(0,True))[:-1],0,HOUR,HOUR)
            self.assertEqual(replay.study.count,0)

    def test_subsecond_stop_before_recovery(self):
        with closing(sqlite3.connect(':memory:')) as db:
            replay=Replay(db,KEY,SYMBOL,[],None)
            data=list(burst(0,True))
            data.insert(61,dict(time_msc=300100,bid=2003,ask=2003.01))
            replay.consume(data,0,HOUR,HOUR)
            row=db.execute('SELECT standard,medium,extended FROM superficial_v1').fetchone()
            self.assertTrue(all(v<-1 for v in row))

    def test_switch_during_read_and_unknown_exposure(self):
        def switch(*args):
            self.mt.info.login=77
            return list(burst(args[1],True))
        self.mt.copy_ticks_range=switch
        with self.assertRaises(ValueError):self.train()
        self.assertEqual(self.db.execute('SELECT count(*) FROM superficial_v1').fetchone()[0],0)
        self.mt=Terminal()
        self.mt.info.trade_mode=2
        with self.assertRaises(ValueError):self.train()
        self.mt.info.trade_mode=0
        self.mt.orders_get=lambda:None
        with self.assertRaises(ValueError):self.train()
        self.mt.orders_get=lambda:()
        self.mt.positions_get=lambda:(1,)
        with self.assertRaises(ValueError):self.train()
        self.assertFalse(self.mt.calls)

    def test_local_queue_and_serial_worker(self):
        http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        thread=threading.Thread(target=http.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        base='http://127.0.0.1:'+str(http.server_port)
        def post(origin=base,account=KEY,token='test-only',**options):
            headers={'X-Admin-Token':token,'Content-Type':'application/json','Origin':origin}
            with urlopen(Request(base+'/api/instant-history',json.dumps(dict(account=account,**options)).encode(),headers)) as response:
                return response.status
        a=dict(account=42,server='Demo',is_demo=True,connected=True)
        state=dict(server.DEFAULT)
        observer=SimpleNamespace(markets={SYMBOL:self.worker})
        with patch.multiple(server,TOKEN='test-only',state=state,broker=Mock(),instant_observer=observer,
                premium=Mock(return_value=True),instant_demo_arm={},demo_arm={},instant_demo_status={},
                snapshot=dict(account=a,connection='connected'),history_status={},training_status=dict(status='completed'),
                restart_required=False),patch('time.time',return_value=TODAY*DAY):
            for bad in [dict(origin='https://remote.example'),dict(account='Demo:1'),dict(token='bad'),dict(armed=True)]:
                with self.assertRaises(HTTPError):post(**bad)
            state['armed']=True
            with self.assertRaises(HTTPError):post()
            state['armed']=False
            a['is_demo']=False
            with self.assertRaises(HTTPError):post()
            a['is_demo']=True
            self.assertEqual(post(),202)
            with self.assertRaises(HTTPError):post()
            self.assertFalse(self.mt.calls)
            server.run_training(self.mt)
            report=server.instant_modes({})['history_training']
            self.assertEqual(report['status'],'completed',report)
            self.assertEqual(report['results'][SYMBOL]['eligible'],288)
            self.assertFalse(report['busy'] or state['armed'] or server.instant_demo_arm)
            self.assertEqual(post(kind='adaptive_exit'),202)
            self.assertEqual(server.history_status['kind'],'adaptive_exit')
            with patch('adaptive_exit.train_market',return_value={'ticks':1000,'failed_hours':0,'signals':5}):
                server.run_training(self.mt)
            result=server.instant_modes({})
            self.assertEqual(result['adaptive_exit_review']['status'],'completed')
            self.assertEqual(result['adaptive_exit_review']['results'][SYMBOL]['signals'],5)
            self.assertNotIn('results',result['history_training'])
            a['account']=123
            self.assertNotIn('results',server.instant_modes({})['history_training'])
            self.assertNotIn('results',server.instant_modes({})['adaptive_exit_review'])
