"""One user-authorized demo batch, genuine quote timestamps and guarded continuation."""
import sqlite3
import unittest
from unittest.mock import Mock,patch
from types import SimpleNamespace as Row

import instant_demo as demo
from instant_scalp import Engine
from instant_intelligence import SignalJournal
from live_feed import LiveFeed,sample_market
from test_instant_demo import Adapter,ACCOUNT,NOW
from test_instant_scalp import report
import server

KEY=demo.identity(ACCOUNT)

class BatchTests(unittest.TestCase):
    def setUp(self):
        self.adapter=Adapter()
        self.adapter.for_symbol=lambda s:self.adapter
        self.arm=dict(account=ACCOUNT,at=NOW-1,count=2,profile='standard')
        self.state=dict(server.DEFAULT,instant_demo_ledger={})
        self.observer=Mock()
        self.journal=SignalJournal()
        self.snapshot=dict(connection='connected',account=dict(account=ACCOUNT[0],server=ACCOUNT[1],
                            is_demo=True,trade_allowed=True,connected=True))
        ctx=patch.multiple(server,state=self.state,instant_demo_arm=self.arm,instant_demo_status={},
            instant_observer=self.observer,signal_journal=self.journal,broker=self.adapter,legacy_recovery={},
            snapshot=self.snapshot,account_trades={},demo_arm={},premium=Mock(return_value=True),
            write_state=Mock(),log=Mock(),restart_required=False,training_status={'status':'completed'})
        ctx.start();self.addCleanup(ctx.stop)
        self.journal.arm(KEY,'standard',NOW-1)

    def candidate(self,t):
        c=dict(account=KEY,symbol='XAUUSDm',stamp=t,direction=1,price=2000.01,distance=1.)
        self.observer.read.return_value=dict(candidates={'XAUUSDm':c},markets={})
        return c

    def cycle(self,t):
        with patch('time.time',return_value=t):server.process_instant(ACCOUNT)

    def test_batch_stays_armed_then_requires_fresh_explicit_approval(self):
        self.candidate(NOW)
        self.cycle(NOW)
        self.assertEqual(len(self.adapter.mt5.sent),2)
        self.assertTrue(self.arm)
        first=server.instant_status()['batch_confirmation']
        self.assertEqual(first['phase'],'managing')
        with self.assertRaises(ValueError):server.approve_instant_batch(ACCOUNT,first['id'])
        # Broker closes only our batch; the owner verifies the new inventory.
        self.adapter.mt5.positions.clear()
        self.candidate(NOW+10);self.cycle(NOW+10)
        waiting=server.instant_status()['batch_confirmation']
        self.assertEqual(waiting['phase'],'awaiting_approval')
        self.assertEqual(len(self.adapter.mt5.sent),2)
        self.candidate(NOW+80);self.cycle(NOW+80)
        self.assertEqual(len(self.adapter.mt5.sent),2)
        with self.assertRaises(ValueError):server.approve_instant_batch(ACCOUNT,'stale-id')
        with patch('time.time',return_value=NOW+81):server.approve_instant_batch(ACCOUNT,waiting['id'])
        with self.assertRaises(ValueError):server.approve_instant_batch(ACCOUNT,waiting['id'])
        self.cycle(NOW+81) # Pre-approval signal cannot be reused.
        self.assertEqual(len(self.adapter.mt5.sent),2)
        self.candidate(NOW+82);self.adapter.mt5.tick.time=NOW+82
        self.cycle(NOW+82)
        self.assertEqual(len(self.adapter.mt5.sent),4)
        self.assertNotEqual(server.instant_status()['batch_confirmation']['id'],waiting['id'])

    def test_partial_batch_consumes_one_permission(self):
        self.candidate(NOW)
        original=self.adapter.mt5.order_send
        def send(request):
            result=original(request)
            self.adapter.mt5.tick.ask+=.5
            return result
        self.adapter.mt5.order_send=send
        self.cycle(NOW)
        self.assertEqual(len(self.adapter.mt5.sent),1)
        self.assertEqual(server.instant_status()['batch_confirmation']['sent'],1)
        self.assertTrue(self.arm)

    def test_stale_management_quote_holds_without_disarming_or_sending(self):
        self.candidate(NOW);self.cycle(NOW)
        self.candidate(NOW+5);self.cycle(NOW+5)
        self.assertTrue(self.arm)
        self.assertEqual(len(self.adapter.mt5.sent),2)
        self.assertIn('waiting for fresh quotes',server.instant_demo_status['message'])
        self.assertEqual(server.instant_status()['batch_confirmation']['phase'],'managing')

    def test_no_fill_keeps_initial_permission_and_account_change_revokes(self):
        self.candidate(NOW);self.adapter.mt5.tick.ask+=.5;self.cycle(NOW)
        self.assertTrue(self.arm)
        self.assertIsNone(server.instant_status()['batch_confirmation'])
        self.assertFalse(self.adapter.mt5.sent)
        with patch('time.time',return_value=NOW+1):server.process_instant((999,'Other'))
        self.assertFalse(self.arm)


class PipelineTests(unittest.TestCase):
    def test_quote_only_read_does_not_touch_scalp_analysis(self):
        feed=LiveFeed()
        quote=dict(account=42,server='Demo',sampled_at=NOW,reader_running=True,stale=False,
                   quotes={'BTCUSDm':dict(bid=1,ask=2,time_msc=int(NOW*1000))})
        feed.quotes.read=Mock(return_value=quote)
        feed.analysis.read=Mock(side_effect=AssertionError('Heavy analysis must not be read.'))
        with patch('time.time',return_value=NOW):self.assertEqual(feed.read_quotes()['quotes'],quote['quotes'])
        feed.analysis.read.assert_not_called()

    def test_native_positions_read_before_fresh_ticks_with_capture_timestamp(self):
        calls=[]
        a=Row(login=42,server='Demo',currency='USD',equity=1000)
        mt=Row(account_info=lambda:a,terminal_info=lambda:Row(connected=True),
            positions_get=lambda:(calls.append('inventory') or []),symbol_info=lambda s:Row(digits=2),
            symbol_select=lambda *args:True,
            symbol_info_tick=lambda s:(calls.append(s) or Row(bid=1.,ask=2.,time_msc=int(NOW*1000),time=NOW)))
        with patch('time.time',return_value=NOW+.125):r=sample_market(mt)
        self.assertEqual(calls[0],'inventory')
        self.assertEqual(r['quotes']['BTCUSDm']['captured_at'],NOW+.125)
        self.assertEqual(r['quotes']['BTCUSDm']['time_msc'],int(NOW*1000))

    def test_broker_tick_milliseconds_avoid_truncated_false_expiration(self):
        a=Adapter();a.mt5.tick.time_msc=int((NOW+.8)*1000)
        self.assertIs(demo.quote(a,NOW+3.5),a.mt5.tick)
        with self.assertRaises(demo.QuoteUnavailable):demo.quote(a,NOW+3.81)

    def test_signal_snapshot_is_db_free_and_stale_capture_never_wakes(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        e=Engine(db)
        for t in range(-310,1):
            r=report(NOW+t,2000+t*.02,2000+t*.02+.01,account=ACCOUNT[0]);r['server']=ACCOUNT[1]
            r['quotes']['XAUUSDm']['captured_at']=NOW+t+.05
            e.advance(r,NOW+t+.1,False,1)
        db.set_authorizer(lambda *args:sqlite3.SQLITE_DENY)
        market=e.signal_snapshot(False,1)
        self.assertTrue(market['candidate'])
        j=SignalJournal();j.arm(KEY,'standard',NOW-1);j.wake.clear()
        with patch('time.time',return_value=NOW+3.06):j.publish(market)
        self.assertFalse(j.wake.is_set())
        row=j.read(KEY,[],NOW+3.06)['XAUUSDm'][0]
        self.assertIn('expired before publication',row['reason'])
        self.assertEqual(row['captured_at'],NOW+.05)
        self.assertEqual(row['stamp'],NOW)
