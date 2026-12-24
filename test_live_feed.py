import queue
import threading
import time
import unittest
from types import SimpleNamespace as Row
from unittest.mock import patch
from live_feed import LiveFeed,sample_market


def fake_feed(channel,stop):
    channel.put({'sampled_at':time.time(),'account':123,'quotes':{}})
    stop.wait(10)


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
        with patch('live_feed.feed_worker',fake_feed):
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
        self.assertFalse(feed.process.is_alive())

    def test_stale_reader_never_looks_fresh(self):
        feed=object.__new__(LiveFeed)
        feed.channel=queue.Queue()
        feed.lock=threading.Lock()
        feed.process=Row(is_alive=lambda:True)
        feed.report={'sampled_at':time.time()-10,'quotes':{}}
        self.assertTrue(feed.read()['stale'])


if __name__=='__main__':
    unittest.main()
