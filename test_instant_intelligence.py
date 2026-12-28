"""Exercise real observer decisions through the serial worker using an offline MT5 adapter."""
from copy import deepcopy
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
from concurrent.futures import ThreadPoolExecutor
from threading import Event, get_ident

import instant_demo as demo
from instant_intelligence import SignalJournal, PriorityCycle
from instant_scalp import Engine,SYMBOL,choose_candidate
import server
from test_instant_demo import Adapter,ACCOUNT,NOW
from test_instant_scalp import report

KEY=demo.identity(ACCOUNT)
BTC='BTCUSDm'


class IntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.engine=Engine(self.db)
        self.j=SignalJournal()
        self.j.arm(KEY,'superficial',NOW-1)
        self.adapter=Adapter()
        self.adapter.for_symbol=lambda s:self.adapter
        self.observer=Mock()
        self.arm=dict(permissions=server.market_permissions(dict(XAUUSDm=1,BTCUSDm=1),NOW-1),account=ACCOUNT,at=NOW-1,count=1,profile='superficial')
        self.state=dict(server.DEFAULT,instant_demo_ledger={})
        self.patch=patch.multiple(server,signal_journal=self.j,state=self.state,
            broker=self.adapter,instant_observer=self.observer,instant_demo_arm=self.arm,
            snapshot={'account':dict(account=ACCOUNT[0],server=ACCOUNT[1],connected=True)},
            instant_demo_status={},demo_arm={},premium=Mock(return_value=True),
            account_trades={},write_state=Mock(),log=Mock(),restart_required=False,
            training_status=dict(status='completed'))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        for i in range(-310,0):self.tick(NOW+i)
        self.engine.superficial.models={'medium':[3.]+[0.]*12,'long':[3.]+[0.]*12}

    def tick(self,stamp,price=None):
        bid=2000+(stamp-NOW)*.02 if price is None else price
        r=report(stamp,bid,bid+.01,account=ACCOUNT[0])
        r['server']=ACCOUNT[1]
        self.engine.advance(r,stamp,False,1)
        return self.engine.snapshot(False,1)

    def publish(self,t=NOW):
        market=self.tick(t)
        self.j.publish(market)
        self.observer.read.return_value=dict(markets={SYMBOL:market},candidates={SYMBOL:market['candidate']})
        return market

    def rows(self,t=NOW):
        with patch('time.time',return_value=t):
            return server.instant_modes({})['decisions'][SYMBOL]

    def cycle(self,t=NOW):
        with patch('time.time',return_value=t):server.process_instant(ACCOUNT)
        return self.rows(t)[0]

    def test_six_before_poll_replaced_by_red_and_same_second_history(self):
        first=self.publish()
        self.j.publish(first)
        self.assertEqual(len(self.rows()),1)
        self.assertEqual(self.rows()[0]['state'],'ready')
        self.publish(NOW+.5)
        red=self.tick(NOW+1,1999.0)
        self.assertLess(red['readiness']['passed'],6)
        self.j.publish(red)
        rows=self.rows(NOW+1)
        self.assertEqual([r['stamp'] for r in rows],[NOW+.5,NOW])
        self.assertTrue(all('newer quote' in r['reason'] for r in rows))
        self.assertFalse(self.adapter.mt5.sent)

    def test_timed_out_before_worker_and_account_isolation(self):
        self.publish()
        row=self.cycle(NOW+4)
        self.assertIn('expired',row['reason'])
        self.assertFalse(self.adapter.mt5.sent)
        self.assertFalse(self.j.read('Demo:432',[],NOW)[SYMBOL])
        self.assertFalse(self.j.read(KEY,[],NOW)[BTC])
        self.assertFalse(self.j.read(None,[],NOW))

    def test_fresh_candidate_wakes_serial_worker_and_old_candidate_still_expires(self):
        self.arm['profile']='standard'
        self.j.arm(KEY,'standard',NOW-1)
        priority=PriorityCycle(self.j.wake,lambda:server.process_instant(ACCOUNT))
        self.j.wake.clear()
        with patch('time.time',return_value=NOW+.2):self.publish(NOW)
        self.assertTrue(self.j.wake.is_set())
        # Even with the new priority lane, 60 milliseconds past the limit is stale.
        with patch('time.time',return_value=NOW+3.06):priority.checkpoint()
        row=self.rows(NOW+3.06)[0]
        self.assertIn('3.06s',row['reason'])
        self.assertAlmostEqual(row['worker_at']-row['stamp'],3.06,places=5)
        self.assertFalse(self.adapter.mt5.sent)
        with patch('time.time',return_value=NOW+4):
            self.publish(NOW+4)
            self.adapter.mt5.tick.time=NOW+4
            self.adapter.mt5.tick.bid=2000.08
            self.adapter.mt5.tick.ask=2000.09
            priority.checkpoint()
        row=self.rows(NOW+4)[0]
        self.assertEqual(row['state'],'executed',row)
        self.assertEqual(row['worker_at'],NOW+4)
        self.assertEqual(len(self.adapter.mt5.sent),1)
        self.assertEqual(row['accepted_at'],NOW+4)

    def test_research_disarmed_and_rearm_same_quote(self):
        self.j.disarm('Paused')
        self.publish()
        self.assertEqual(self.rows()[0]['state'],'off')
        self.j.arm(KEY,'standard',NOW+.5)
        self.publish(NOW+.5)
        self.assertIn('predates',self.rows()[0]['reason'])
        self.publish(NOW+1)
        self.j.disarm('Manual pause')
        self.assertEqual(self.rows()[0]['reason'],'Manual pause')

    def test_precise_model_and_trend_vetoes(self):
        self.engine.model=[-5.]+[0.]*6
        self.publish()
        self.assertIn('Standard entry score',self.rows()[0]['reason'])
        self.engine.model=None
        self.engine.superficial.models['entry']=[-5.]+[0.]*12
        self.publish(NOW+.5)
        self.assertIn('Superficial entry score',self.rows()[0]['reason'])
        with patch('instant_scalp.rolling_trends',return_value=(.75,-.25)):self.publish(NOW+1)
        self.assertIn('3m -0.250',self.rows()[0]['reason'])
        self.assertFalse(self.adapter.mt5.sent)

    def test_exact_late_quote_gate_then_new_signal_executes(self):
        self.publish()
        mt=self.adapter.mt5
        mt.tick.bid+=1
        mt.tick.ask+=1
        row=self.cycle()
        self.assertEqual(row['state'],'blocked')
        self.assertIn('Price moved',row['reason'])
        self.assertFalse(mt.sent)
        mt.tick.bid=2000.02
        mt.tick.ask=2000.03
        self.publish(NOW+1)
        row=self.cycle(NOW+1)
        self.assertEqual(row['state'],'executed',row)
        self.assertEqual(row['hold'],180)
        self.assertIn('Price moved',self.rows()[1]['reason'])
        self.assertEqual(len(mt.sent),1)
        server.account_trades.update(account=ACCOUNT[0],server=ACCOUNT[1],updated_at=NOW+110,
            positions=[dict(source='Aurum Instant Scalp',symbol=SYMBOL,ticket=101,opened=NOW)])
        with patch('time.time',return_value=NOW+111):
            self.assertEqual(server.instant_modes({})['holds'][SYMBOL]['elapsed'],110)
        with patch('time.time',return_value=NOW+150):
            self.assertFalse(server.instant_modes({})['holds'])

    def test_spread_broker_stop_and_budget_details(self):
        self.publish()
        mt=self.adapter.mt5
        mt.tick.bid=1999.6
        self.assertIn('Spread widened',self.cycle()['reason'])
        mt.tick.bid=2000
        mt.info.trade_stops_level=10000
        self.publish(NOW+.5)
        self.assertIn('protection distance',self.cycle(NOW+.5)['reason'])
        mt.info.trade_stops_level=1
        book=demo.ledger(self.state,ACCOUNT)
        book['groups'].append(dict(stamp=NOW-200,time=NOW-200,count=119,status='complete',receipts=[]))
        self.arm['count']=3
        self.publish(NOW+1)
        self.assertIn('119/120',self.cycle(NOW+1)['reason'])
        book['groups'][0].update(time=NOW-10,count=11)
        self.publish(NOW+2)
        self.assertIn('11/12',self.cycle(NOW+2)['reason'])
        self.assertFalse(mt.sent)

    def test_standard_branch_cooldown_exposure_and_retcode(self):
        self.arm['profile']='standard'
        self.j.arm(KEY,'standard',NOW-1)
        mt=self.adapter.mt5
        mt.orders=[SimpleNamespace(symbol=BTC)]
        self.publish()
        row=self.cycle()
        self.assertIn('1 pending',row['reason'])
        self.assertEqual(row['profile'],'standard')
        mt.orders=[]
        book=demo.ledger(self.state,ACCOUNT)
        book['last_flat']=NOW-1
        self.publish(NOW+1)
        self.assertIn('3.0s left',self.cycle(NOW+1)['reason'])
        book['last_flat']=0
        mt.TRADE_RETCODE_MARKET_CLOSED=10018
        mt.order_check=lambda req:SimpleNamespace(retcode=10018)
        self.publish(NOW+2)
        row=self.cycle(NOW+2)
        self.assertIn('Market closed',row['reason'])
        self.assertIn('10018',row['reason'])
        self.assertFalse(mt.sent)

    def test_snapshot_race_and_competing_markets(self):
        market=self.publish()
        other=deepcopy(market)
        other['symbol']=BTC
        other['superficial']['candidate']['symbol']=BTC
        self.j.publish(other)
        snap=self.observer.read.return_value
        snap['markets'][BTC]=other
        selected=choose_candidate(snap,ACCOUNT,NOW-1,NOW,BTC,'superficial')
        self.publish(NOW+.5)
        self.j.select(KEY,snap,'superficial',selected,NOW)
        self.j.finish(KEY,selected,'Wait for broker')
        rows=self.j.read(KEY,[],NOW)
        self.assertEqual(rows[SYMBOL][0]['state'],'ready')
        self.assertEqual(rows[SYMBOL][1]['reason'],'Wait for broker')
        self.assertIn('Both markets qualified',rows[BTC][0]['reason'])

    def test_pending_ambiguous_and_partial_never_claim_full_execution(self):
        self.publish()
        g=dict(symbol=SYMBOL,profile='superficial',stamp=NOW,count=2,sent=1,receipts=[dict(confirmed=False)])
        def outcome():return self.j.read(KEY,[g],NOW)[SYMBOL][0]['state']
        self.assertEqual(outcome(),'pending')
        g['receipts'][0]['confirmed']=True
        self.assertEqual(outcome(),'partial')
        g['pending_send']={'child':2}
        self.assertEqual(outcome(),'uncertain')
        del g['pending_send']
        g['sent']=2
        g['receipts'].append(dict(confirmed=True))
        self.assertEqual(outcome(),'executed')
        self.j.receipt(KEY,'Waiting for a previous order.')
        self.publish(NOW+.5)
        self.assertIn('previous order',self.rows()[0]['reason'])

    def test_ambiguous_mt5_result_disarms_and_stays_uncertain(self):
        self.publish()
        self.adapter.mt5.fail=True
        row=self.cycle()
        self.assertFalse(self.arm)
        self.assertEqual(row['state'],'uncertain',row)
        self.assertIn('No MT5 response',row['reason'])
        self.assertEqual(len(self.adapter.mt5.sent),1)


class PriorityCycleTests(unittest.TestCase):
    def test_fresh_publication_is_not_lost_while_owner_is_busy(self):
        wake=Event()
        calls=[]
        def service():
            calls.append('check')
            if len(calls)==1:wake.set()
        cycle=PriorityCycle(wake,service,clock=lambda:10.)
        cycle.checkpoint(force=True)
        self.assertTrue(wake.is_set())
        cycle.checkpoint()
        self.assertEqual(calls,['check','check'])
        cycle.checkpoint()
        self.assertEqual(len(calls),2)

    def test_slow_pure_analysis_yields_to_same_order_owner(self):
        wake,started,serviced=Event(),Event(),Event()
        owner=get_ident()
        order_threads=[]
        analysis_threads=[]
        def service():
            order_threads.append(get_ident())
            if started.is_set():serviced.set()
        def analyze():
            analysis_threads.append(get_ident())
            started.set()
            wake.set()
            if not serviced.wait(2.):raise AssertionError('Signal waited behind analysis')
            return 'report'
        cycle=PriorityCycle(wake,service)
        with ThreadPoolExecutor(max_workers=1) as executor:
            self.assertEqual(cycle.compute(executor,analyze),'report')
        self.assertTrue(serviced.is_set())
        self.assertTrue(all(t==owner for t in order_threads))
        self.assertNotEqual(analysis_threads,[owner])

    def test_periodic_management_even_without_wake(self):
        now=[10.]
        service=Mock()
        cycle=PriorityCycle(Event(),service,clock=lambda:now[0])
        cycle.checkpoint()
        now[0]+=.5
        cycle.checkpoint()
        self.assertEqual(service.call_count,1)
        now[0]+=.5
        cycle.checkpoint()
        self.assertEqual(service.call_count,2)
