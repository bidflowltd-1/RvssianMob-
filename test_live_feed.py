import queue
import threading
import time
import unittest
from types import SimpleNamespace as Row
from unittest.mock import patch
from live_feed import LiveFeed,_Reader,combine,fresh_prices,sample_market
import multiprocessing
import tempfile
from pathlib import Path
from native_worker import LatestFile,FileStop


def fake_feed(channel,stop):
    channel.put({'sampled_at':time.time(),'account':123,'quotes':{}})
    stop.wait(10)


def fake_analysis(channel,stop):
    channel.put({'sampled_at':time.time(),'account':123,'server':'test','scalp':{'signals':{}}})
    stop.wait(10)


def stalled_analysis(channel,stop):
    stop.wait(20)


class LiveFeedTests(unittest.TestCase):
    def terminal(self):
        account=Row(login=123,server='Exness-test',currency='GBP',equity=1500)
        return Row(account_info=lambda:account,terminal_info=lambda:Row(connected=True),
                   symbol_select=lambda *args:True,symbol_info=lambda s:Row(digits=3 if s=='XAUUSDm' else 2),
                   symbol_info_tick=lambda s:Row(bid=3794.610,ask=3794.830,time_msc=1700000000123,time=1700000000),
                   positions_get=lambda:[])

    def test_broker_precision_and_tick_timestamp_are_preserved(self):
        report=sample_market(self.terminal())
        self.assertEqual(report['quotes']['XAUUSDm']['digits'],3)
        self.assertEqual(report['quotes']['BTCUSDm']['digits'],2)
        self.assertEqual(report['quotes']['XAUUSDm']['time_msc'],1700000000123)

    def test_atomic_local_worker_snapshot_and_stop(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'quote.json'
            writer=LatestFile(path)
            reader=LatestFile(path)
            writer.put_nowait({'bid':1.2})
            self.assertEqual(reader.get_nowait(),{'bid':1.2})
            with self.assertRaises(queue.Empty):reader.get_nowait()
            writer.put_nowait({'bid':1.3})
            self.assertEqual(reader.get_nowait(),{'bid':1.3})
            stop=FileStop(Path(folder)/'stop')
            self.assertFalse(stop.wait(.01))
            stop.set()
            self.assertTrue(stop.wait(.01))

    def test_recovery_lock_never_blocks_read(self):
        reader=_Reader(multiprocessing.get_context('spawn'),fake_feed,20,'test')
        with reader.lock:
            report=reader.read()
        self.assertTrue(report['stale'])
        self.assertFalse(report['reader_running'])

    def test_primary_broker_fallback_uses_real_fresh_prices_only(self):
        feed=LiveFeed()
        now=time.time()
        terminal=self.terminal()
        terminal.symbol_info_tick=lambda s:Row(bid=3794.6,ask=3794.8,time_msc=int(now*1000),time=int(now))
        feed.capture_from_broker(terminal,(123,'Exness-test'))
        r=feed.read()
        self.assertEqual(r['quote_source'],'existing_mt5_connection')
        self.assertEqual(r['quotes']['XAUUSDm']['bid'],3794.6)
        self.assertTrue(fresh_prices(r,time.time()))
        self.assertEqual(r['scalp']['signals'],{})
        feed.fallback['sampled_at']=now-5
        self.assertFalse(fresh_prices(feed.read(),time.time()))
        feed.clear_fallback()
        self.assertEqual(feed.read()['quote_source'],'independent_reader')

    def test_fallback_rejects_wrong_account_and_old_ticks(self):
        feed=LiveFeed()
        terminal=self.terminal()
        feed.capture_from_broker(terminal,(456,'Exness-test'))
        self.assertFalse(feed.fallback)
        feed.last_fallback_attempt=0
        feed.capture_from_broker(terminal,(123,'Exness-test'))
        self.assertFalse(fresh_prices(feed.read(),time.time()))

    def test_prefer_independent_reader_when_fresh(self):
        feed=LiveFeed()
        now=time.time()
        fresh=dict(account=123,server='Exness-test',sampled_at=now,reader_running=True,stale=False,
                   quotes={'XAUUSDm':dict(bid=1,ask=2,time_msc=int(now*1000))})
        feed.quotes.read=lambda:dict(fresh)
        feed.fallback=dict(fresh,quote_source='existing_mt5_connection')
        self.assertEqual(feed.read()['quote_source'],'independent_reader')

    def test_account_change_is_rejected(self):
        terminal=self.terminal()
        accounts=iter([Row(login=1,server='a'),Row(login=2,server='a')])
        terminal.account_info=lambda:next(accounts)
        with self.assertRaisesRegex(RuntimeError,'Account changed'):
            sample_market(terminal)

    def test_independent_spawned_reader_starts_and_stops(self):
        with patch('live_feed.feed_worker',fake_feed), patch('live_feed.scalp_worker',fake_analysis):
            feed=LiveFeed()
        feed.start()
        try:
            deadline=time.monotonic()+30
            while time.monotonic()<deadline:
                report=feed.read()
                if report.get('account')==123:break
                time.sleep(.02)
            self.assertEqual(report.get('account'),123)
            self.assertFalse(report['stale'])
        finally:
            feed.close()
        self.assertIsNone(feed.quotes.process)
        self.assertIsNone(feed.analysis.process)

    def test_stale_reader_never_looks_fresh(self):
        feed=_Reader(multiprocessing.get_context('spawn'),fake_feed,20,'test')
        feed.process=Row(is_alive=lambda:True)
        feed.report={'sampled_at':time.time()-10,'quotes':{}}
        self.assertTrue(feed.read()['stale'])

    def test_stale_or_mismatched_signal_is_dropped(self):
        quote=dict(account=123,server='test',sampled_at=100,stale=False)
        scalp=dict(quote,scalp={'signals':{'x':'plan'}},reader_restarts=2)
        self.assertEqual(combine(quote,scalp)['scalp']['signals'],{'x':'plan'})
        for changes in (dict(stale=True),dict(account=456),dict(sampled_at=96),dict(error='failed'),dict(server='other')):
            self.assertEqual(combine(quote,dict(scalp,**changes))['scalp']['signals'],{})
        self.assertEqual(combine(dict(quote,stale=True),scalp)['scalp']['signals'],{})

    def test_hung_analysis_does_not_block_quote_reader(self):
        with patch('live_feed.feed_worker',fake_feed),patch('live_feed.scalp_worker',stalled_analysis):
            feed=LiveFeed()
        feed.start()
        try:
            deadline=time.monotonic()+30
            while time.monotonic()<deadline:
                report=feed.read()
                if report.get('account')==123:break
                time.sleep(.02)
            self.assertEqual(report.get('account'),123)
            self.assertFalse(report['stale'])
            self.assertEqual(report['scalp']['signals'],{})
            self.assertTrue(feed.analysis.process.is_alive())
        finally:
            feed.close()

    def test_unresponsive_reader_is_replaced(self):
        reader=_Reader(multiprocessing.get_context('spawn'),stalled_analysis,20,'test')
        reader.start()
        try:
            old=reader.process.pid
            reader.last_heartbeat=time.monotonic()-21
            reader.maintain()
            self.assertEqual(reader.restarts,1)
            self.assertNotEqual(reader.process.pid,old)
            self.assertTrue(reader.read()['stale'])
        finally:
            reader.close()

    def test_exited_reader_is_replaced(self):
        reader=_Reader(multiprocessing.get_context('spawn'),fake_feed,20,'test')
        reader.start()
        try:
            old=reader.process.pid
            reader.process.terminate()
            reader.process.join(timeout=5)
            self.assertTrue(reader.read()['stale'])
            reader.maintain()
            self.assertEqual(reader.restarts,1)
            self.assertNotEqual(reader.process.pid,old)
            deadline=time.monotonic()+30
            while time.monotonic()<deadline:
                report=reader.read()
                if report.get('account')==123:break
                time.sleep(.02)
            self.assertEqual(report.get('account'),123)
            self.assertFalse(report['stale'])
        finally:
            reader.close()


if __name__=='__main__':
    unittest.main()
