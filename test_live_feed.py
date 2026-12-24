import queue
import threading
import time
import unittest
from types import SimpleNamespace as Row
from unittest.mock import patch
from live_feed import LiveFeed,_Reader,combine,sample_market
import multiprocessing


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
