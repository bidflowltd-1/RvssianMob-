"""One user-authorized demo batch, genuine quote timestamps and guarded continuation."""
import sqlite3
import json
import tempfile
from pathlib import Path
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
write_to_disk=server.write_state

class BatchTests(unittest.TestCase):
    def setUp(self):
        self.adapter=Adapter()
        self.adapter.for_symbol=lambda s:self.adapter
        self.arm=dict(account=ACCOUNT,at=NOW-1,count=2,profile='standard')
        self.arm['permissions']=server.market_permissions(dict(XAUUSDm=1,BTCUSDm=1),NOW-1)
        self.state=dict(server.DEFAULT,instant_demo_ledger={},enforce_percent_risk=True)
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

    def test_zones_adds_fresh_opportunities_without_replacing_normal_signals(self):
        from test_instant_zones import sample
        from instant_scalp import zone_signal
        q,ctx=sample()
        market=dict(zone_context=ctx,zone_signal=zone_signal('XAUUSDm',q,ctx))
        self.observer.read.return_value=dict(markets={'XAUUSDm':market},candidates={})
        self.cycle(NOW)
        self.assertFalse(self.adapter.mt5.sent)
        self.arm['zones']=True
        self.cycle(NOW)
        groups=demo.ledger(self.state,ACCOUNT)['groups']
        self.assertEqual(len(groups),1)
        self.assertTrue(groups[0]['zone_entry'])
        self.assertEqual(self.arm['permissions']['XAUUSDm']['remaining'],0)
        self.cycle(NOW)
        self.assertEqual(len(self.adapter.mt5.sent),2)

    def test_normal_instant_still_qualifies_outside_discount(self):
        self.arm['zones']=True
        self.candidate(NOW)
        ctx=dict(stamp=NOW,low=1998.,high=2000.5,support=1999.5,resistance=2000.3)
        self.observer.read.return_value['markets']['XAUUSDm']=dict(zone_context=ctx)
        self.cycle(NOW)
        group=demo.ledger(self.state,ACCOUNT)['groups'][0]
        self.assertFalse(group['zone_entry'])
        self.assertEqual(group['target_r'],1.25)
        self.assertEqual(group['hold_seconds'],90)
        p=self.adapter.mt5.positions[0]
        risk=group['initial_distance']
        worst=p.price_open+10*self.adapter.mt5.info.point+.10*risk
        self.assertGreaterEqual(p.tp-worst,1.25*(worst-p.sl)-1e-9)
        self.assertAlmostEqual(p.tp-worst,1.25*(worst-p.sl),delta=.011)
        tick=self.adapter.mt5.tick
        tick.time=NOW+2
        tick.bid=p.price_open+.22*risk
        tick.ask=tick.bid+.01
        self.cycle(NOW+2)
        self.assertAlmostEqual(p.sl-p.price_open,.17*risk,delta=.011)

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

    def test_first_fill_followed_by_explicit_price_refusal(self):
        self.candidate(NOW)
        mt=self.adapter.mt5
        send=mt.order_send
        def decline_second(r):
            if len(mt.sent)==1:return Row(retcode=10020,deal=0,order=0,volume=0.)
            return send(r)
        mt.order_send=decline_second
        self.cycle(NOW)
        report=server.instant_status()
        self.assertTrue(report['armed'])
        self.assertFalse(report['receipt_blocked'])
        self.assertEqual(report['batch_markets']['BTCUSDm']['remaining'],1)
        self.assertEqual(report['batch_markets']['XAUUSDm']['remaining'],0)
        card=report['receipts_by_symbol']['XAUUSDm']
        self.assertEqual(card['orders'][0]['ticket'],101)
        self.assertEqual(card['declined']['child'],2)
        self.assertEqual(len(mt.sent),1)
        quote=dict(account=ACCOUNT[0],server=ACCOUNT[1],sampled_at=NOW,
                   positions=[dict(ticket=101,symbol='XAUUSDm',magic=demo.MAGIC,side='Buy',opened=NOW)])
        feed=Mock()
        feed.read_quotes.return_value=quote
        with patch.object(server,'live_feed',feed),patch('time.time',return_value=NOW+1):
            self.assertEqual(server.instant_modes({})['holds']['XAUUSDm']['count'],1)
            quote['account']+=1
            self.assertEqual(server.instant_modes({})['holds'],{})
        mt.positions.clear()
        self.cycle(NOW+10)
        self.assertEqual(server.instant_status()['receipts_by_symbol']['XAUUSDm']['orders'],card['orders'])

    def test_ambiguous_second_child_preserves_receipt_and_blocks_both(self):
        self.candidate(NOW)
        mt=self.adapter.mt5
        send=mt.order_send
        mt.order_send=lambda r:send(r) if not mt.sent else None
        self.cycle(NOW)
        report=server.instant_status()
        self.assertFalse(report['armed'])
        self.assertTrue(report['receipt_blocked'])
        self.assertIn('XAUUSDm',report['receipt_reason'])
        card=report['receipts_by_symbol']['XAUUSDm']
        self.assertEqual(card['uncertain']['child'],2)
        self.assertEqual(card['orders'][0]['order'],101)

    def test_update_check_preserves_both_lanes_and_excludes_old_signal(self):
        self.candidate(NOW)
        with server.update_lock:self.cycle(NOW)
        self.assertIn('update check',server.instant_demo_status['message'])
        self.assertEqual([x['remaining'] for x in self.arm['permissions'].values()],[1,1])
        self.cycle(NOW+1)
        self.assertFalse(self.adapter.mt5.sent)
        self.candidate(NOW+2)
        self.cycle(NOW+2)
        self.assertEqual(len(self.adapter.mt5.sent),2)

    def test_rejected_tighter_stop_does_not_clear_permissions(self):
        self.candidate(NOW)
        self.cycle(NOW)
        mt=self.adapter.mt5
        mt.tick.bid,mt.tick.ask=2000.30,2000.31
        mt.order_check=Mock(return_value=Row(retcode=10016))
        self.cycle(NOW+1)
        self.assertEqual(mt.order_check.call_count,2)
        self.assertTrue(self.arm)
        self.assertIn('10016',server.instant_demo_status['message'])
        self.assertEqual(len(mt.sent),2)
        mt.positions[0].sl-=.01
        self.cycle(NOW+2)
        self.assertFalse(self.arm)
        self.assertIn('protection',server.instant_demo_status['stop_reason'])

    def test_rejected_trail_after_send_requires_verified_broker_stop(self):
        self.candidate(NOW)
        self.cycle(NOW)
        mt=self.adapter.mt5
        mt.tick.bid,mt.tick.ask=2000.30,2000.31
        mt.order_send=Mock(return_value=Row(retcode=10016,order=0,deal=0))
        self.cycle(NOW+1)
        self.assertIn('10016',server.instant_demo_status['message'])
        self.assertTrue(self.arm)
        mt.order_send.return_value=None
        self.cycle(NOW+2)
        self.assertFalse(self.arm)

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


    def both(self,t):
        a=Adapter()
        a.mt5=self.adapter.mt5
        a.symbol='BTCUSDm'
        self.adapter.for_symbol=lambda symbol:a if symbol==a.symbol else self.adapter
        c=self.candidate(t)
        self.observer.read.return_value['candidates'][a.symbol]=dict(c,symbol=a.symbol,price=30000.01)
        a.mt5.tick.time=a.mt5.btc_tick.time=t
        return a.mt5

    def test_explicit_second_gold_rejection_allows_eligible_bitcoin_batch(self):
        mt=self.both(NOW)
        send=mt.order_send
        mt.order_send=lambda req:(Row(retcode=10020,order=0,deal=0,volume=0.)
            if req['symbol']=='XAUUSDm' and mt.sent else send(req))
        self.cycle(NOW)
        self.assertEqual([r['symbol'] for r in mt.sent],['XAUUSDm','BTCUSDm','BTCUSDm'])
        self.assertTrue(self.arm)
        self.assertEqual([self.arm['permissions'][s]['remaining'] for s in demo.CONTRACTS],[0,0])

    def test_dual_signal_and_independent_renewal(self):
        m=self.both(NOW)
        self.state['hub_demo']=True
        self.cycle(NOW)
        self.assertEqual([r['symbol'] for r in m.sent],['XAUUSDm']*2+['BTCUSDm']*2)
        groups=self.state['instant_demo_ledger'][KEY]['groups']
        self.assertAlmostEqual(groups[0]['sized']['daily_remaining']-groups[1]['sized']['daily_remaining'],
                               groups[0]['sized']['estimated_stop_loss'])
        self.assertEqual(server.instant_demo_status['open'],4)
        m.positions=m.positions[2:]
        self.both(NOW+2);self.cycle(NOW+2)
        lanes=server.instant_status()['batch_markets']
        gold,btc=lanes['XAUUSDm'],lanes['BTCUSDm']
        self.assertEqual((gold['phase'],btc['phase']),('awaiting_approval','managing'))
        with patch('time.time',return_value=NOW+3):
            server.approve_instant_batch(ACCOUNT,gold['id'],5)
            with self.assertRaises(ValueError):server.approve_instant_batch(ACCOUNT,gold['id'],10)
        self.both(NOW+9);self.cycle(NOW+9)
        self.assertEqual(len(m.sent),6)
        self.assertEqual(m.sent[-1]['symbol'],'XAUUSDm')
        self.assertEqual([self.arm['permissions'][s]['remaining'] for s in demo.CONTRACTS],[4,0])

    def test_stale_btc_does_not_prevent_gold_exit(self):
        m=self.both(NOW);self.cycle(NOW)
        m.tick.time=NOW+91
        self.cycle(NOW+91)
        self.assertEqual([p.symbol for p in m.positions],['BTCUSDm']*2)
        self.assertTrue(self.arm)

    def test_second_market_reread_and_no_stale_execution(self):
        m=self.both(NOW)
        self.observer.read.side_effect=[self.observer.read.return_value,dict(markets={},candidates={})]
        self.cycle(NOW)
        self.assertEqual([p.symbol for p in m.positions],['XAUUSDm']*2)
        self.assertEqual(self.arm['permissions']['BTCUSDm']['remaining'],1)

    def test_only_explicit_offline_status_qualifies_for_batch_pause(self):
        adapter=object.__new__(server.MT5Broker)
        adapter.symbol='XAUUSDm'
        adapter.mt5=Mock()
        adapter.mt5.terminal_info.return_value=Row(connected=False)
        adapter.mt5.account_info.return_value=None
        with patch('terminal_guard.verify_process'):
            with self.assertRaises(server.TerminalOffline):adapter.status()
            adapter.mt5.terminal_info.return_value=None
            with self.assertRaisesRegex(RuntimeError,'info unavailable') as caught:adapter.status()
            self.assertFalse(server.pause_instant_link(caught.exception))

    def test_disconnect_during_ten_batches_keeps_exact_remaining_and_requires_new_quote(self):
        self.arm['permissions']=server.market_permissions(dict(XAUUSDm=10,BTCUSDm=10),NOW-1)
        m=self.both(NOW)
        status=self.snapshot['account'].copy()
        self.adapter.status=Mock(return_value=status)
        for i in range(11):
            t=NOW+70*i
            if i==3:
                self.both(t-1)
                self.adapter.status.side_effect=server.TerminalOffline('MT5 terminal is disconnected.')
                stop=Mock()
                stop.is_set.side_effect=[False,False,True]
                with patch.object(server,'live_feed',None),patch.object(server,'studio',Mock(items={})),\
                     patch.object(server,'market_reports',{}),patch('time.sleep'):
                    server.worker('XAUUSDm',stop)
                self.assertTrue(self.arm['link_paused'])
                self.assertIn('XAUUSDm 7',server.instant_demo_status['message'])
                self.assertEqual([l['remaining'] for l in self.arm['permissions'].values()],[7,7])
                self.assertEqual(self.snapshot['connection'],'error')
                self.adapter.status.side_effect=None
                with patch('time.time',return_value=t),patch.object(server,'studio',Mock(items={})):
                    server.service_instant_cycle()
                self.assertNotIn('link_paused',self.arm)
                self.assertEqual(self.snapshot['connection'],'connected')
                self.assertEqual(len(m.sent),12)
            self.both(t+2);self.cycle(t+2)
            m.positions.clear();self.cycle(t+3)
        self.assertEqual(len(m.sent),40)
        self.assertEqual([l['remaining'] for l in self.arm['permissions'].values()],[0,0])

    def test_disconnect_never_rearms_after_manual_stop_or_account_change(self):
        self.assertFalse(server.pause_instant_link(RuntimeError('uncertain submission')))
        self.adapter.status=Mock(return_value=self.snapshot['account'].copy())
        self.candidate(NOW)
        with patch.object(server,'studio',Mock(items={})):
            self.assertTrue(server.pause_instant_link(server.TerminalOffline()))
            saved=dict(self.arm)
            server.stop_instant('Manual stop',blocked=False)
            server.service_instant_cycle()
            self.assertFalse(self.arm)
            self.arm.update(saved)
            self.adapter.status.return_value['account']+=1
            server.service_instant_cycle()
            self.assertFalse(self.arm)
        self.assertFalse(self.adapter.mt5.sent)

    def test_reconnect_cannot_bypass_trade_or_premium_permission(self):
        self.candidate(NOW)
        saved=self.arm.copy()
        with patch.object(server,'studio',Mock(items={})):
            for change in ({'trade_allowed':False},{'is_demo':False},{}):
                self.arm.update(saved)
                server.premium.return_value=bool(change)
                self.adapter.status=Mock(return_value=dict(self.snapshot['account'],**change))
                server.pause_instant_link(server.TerminalOffline())
                server.service_instant_cycle()
                self.assertFalse(self.arm)
                self.assertFalse(self.adapter.mt5.sent)

    def persistent_session(self,gold=10,btc=5):
        opts=server.instant_settings(dict(count=2,btc_count=1,triangle=True),ACCOUNT)
        server.save_instant_settings(ACCOUNT,opts)
        self.arm.update(**opts,account=ACCOUNT,at=NOW-1,persistent=True,zones=False,adaptive=False,
            permissions=server.market_permissions(dict(XAUUSDm=gold,BTCUSDm=btc),NOW-1))
        server.save_batches()
        self.adapter.status=Mock(return_value=self.snapshot['account'].copy())

    def test_disk_restart_resumes_exact_counts_and_never_reuses_a_signal(self):
        with tempfile.TemporaryDirectory() as folder,patch.multiple(server,DATA=Path(folder),
                STATE_FILE=Path(folder)/'state.json',LOG_FILE=Path(folder)/'events.jsonl',
                write_state=write_to_disk,strategy_book=None,studio=Mock(items={})):
            self.persistent_session()
            for n in range(3):
                t=NOW+n*70
                m=self.both(t);self.cycle(t)
                m.positions.clear();self.cycle(t+1)
            self.assertEqual(len(m.sent),9)
            self.arm.clear();self.journal.disarm('restart')
            server.load_market('XAUUSDm')
            self.assertTrue(self.arm['resume_pending'])
            self.assertEqual([self.arm['permissions'][s]['remaining'] for s in demo.CONTRACTS],[7,2])
            self.assertTrue(self.arm['triangle'])
            with patch('time.time',return_value=NOW+200):server.service_instant_cycle()
            self.assertNotIn('resume_pending',self.arm)
            self.assertEqual(len(m.sent),9)
            for n in range(3,11):
                t=NOW+n*70
                self.both(t);self.cycle(t)
                m.positions.clear();self.cycle(t+1)
            self.assertEqual(len(m.sent),25)
            self.assertNotIn('instant_demo_resume',json.loads(server.STATE_FILE.read_text()))
            self.arm.clear();server.load_market('XAUUSDm')
            self.assertFalse(self.arm)

    def test_first_receipt_and_batch_debit_are_saved_together(self):
        self.persistent_session()
        images=[]
        server.write_state.side_effect=lambda:images.append(json.loads(json.dumps(self.state)))
        self.candidate(NOW);self.cycle(NOW)
        self.assertTrue(images)
        for image in images:
            group=image['instant_demo_ledger'][KEY]['groups'][0]
            lane=image['instant_demo_resume']['markets']['XAUUSDm']
            self.assertEqual(lane['remaining'],9 if group['sent'] else 10)
        self.arm.clear()
        uncertain=next(v for v in images if v['instant_demo_ledger'][KEY]['groups'][0].get('pending_send'))
        with patch.object(server,'state',uncertain),patch.object(server,'write_state'):
            server.load_batches()
            self.assertFalse(self.arm)
            self.assertNotIn('instant_demo_resume',uncertain)

    def test_resume_rejects_wrong_account_invalid_counts_and_manual_disarm(self):
        for case in ('different','live','invalid','stop'):
            self.persistent_session()
            if case=='stop':server.stop_instant('Stopped',blocked=False)
            if case=='invalid':self.state['instant_demo_resume']['markets']['XAUUSDm']['remaining']=11
            self.arm.clear();server.load_batches()
            if case in ('different','live'):
                self.adapter.status.return_value.update({'server':'Other'} if case=='different' else {'is_demo':False})
                with patch.object(server,'studio',Mock(items={})):server.service_instant_cycle()
            self.assertFalse(self.arm)
            self.assertNotIn('instant_demo_resume',self.state)
            self.assertFalse(self.adapter.mt5.sent)

    def test_restart_after_breached_fill_cannot_resume(self):
        self.persistent_session()
        self.candidate(NOW);self.cycle(NOW)
        group=self.state['instant_demo_ledger'][KEY]['groups'][0]
        group.update(outstanding=False,status='complete')
        group['receipts'][0].update(closed=True,price_breach=True,fill_price=2010.)
        self.arm.clear();server.load_batches()
        self.assertFalse(self.arm)
        self.assertNotIn('instant_demo_resume',self.state)

    def test_ten_batches_do_not_roll_over(self):
        self.arm['permissions']=server.market_permissions(dict(XAUUSDm=5,BTCUSDm=10),NOW-1)
        for i in range(11):
            t=NOW+70*i
            m=self.both(t)
            self.cycle(t)
            m.positions.clear()
            self.cycle(t+1)
        self.assertEqual(len(m.sent),30)
        self.assertTrue(all(l['phase']=='awaiting_approval' for l in server.instant_status()['batch_markets'].values()))

    def test_invalid_counts_and_missing_market_rejected(self):
        for val in [True,0,2,11,'5',None,1.0]:
            with self.assertRaises(ValueError):server.market_permissions(dict(XAUUSDm=val,BTCUSDm=1),NOW)
        with self.assertRaises(ValueError):server.market_permissions(dict(BTCUSDm=5),NOW)

    def test_peer_protection_change_blocks_second_order(self):
        self.candidate(NOW);self.cycle(NOW)
        m=self.both(NOW+1)
        m.positions[0].sl-=1
        self.cycle(NOW+1)
        self.assertEqual(len(m.sent),2)
        self.assertEqual(self.arm['permissions']['BTCUSDm']['remaining'],1)

    def test_shared_limit_retains_unsent_approval(self):
        self.arm['count']=10
        m=self.both(NOW);self.cycle(NOW)
        self.assertEqual(len(m.sent),10)
        self.assertEqual(self.arm['permissions']['BTCUSDm']['remaining'],1)
        self.assertIn('Attempt limit',server.instant_demo_status['message'])

    def test_other_market_cooldown_does_not_block(self):
        self.candidate(NOW);self.cycle(NOW)
        m=self.both(NOW+1);m.positions.clear()
        self.cycle(NOW+1)
        self.assertEqual(len(m.sent),4)
        self.assertEqual(m.sent[-1]['symbol'],'BTCUSDm')


    def test_reduced_group_uses_one_approval_and_actual_count(self):
        self.candidate(NOW)
        self.arm.update(count=10,auto_reduce=True,gold_share=50)
        self.adapter.day_totals=lambda:(-248.,{'XAUUSDm':-248.})
        self.cycle(NOW)
        orders=self.adapter.mt5.sent
        self.assertEqual([r['volume'] for r in orders],[.01,.01])
        group=self.state['instant_demo_ledger'][KEY]['groups'][0]
        self.assertEqual((group['count'],group['sent'],group['sized']['requested_count']),(2,2,10))
        self.assertEqual(server.instant_status()['batch_markets']['XAUUSDm']['remaining'],0)

    def test_allocations_and_shared_guard(self):
        raw=dict(minimum=.01,maximum=1,step=.01,equity=10000,balance=9976,realized=-24,
                 market_totals={'BTCUSDm':-24},loss_per_lot=100,account_daily_limit=.5)
        def size(symbol='BTCUSDm',reduce=True,**changes):
            return demo.size_result(dict(raw,**changes),10,gold_share=50,symbol=symbol,auto_reduce=reduce)
        self.assertEqual(size()['approved_count'],1)
        self.assertEqual(size(reduce=False)['volume'],0)
        self.assertEqual(size('XAUUSDm')['approved_count'],10)
        self.assertEqual(size('XAUUSDm',reserved_risk=24)['approved_count'],2)
        self.assertEqual(size('XAUUSDm',reserved_risk=26)['volume'],0)
        self.assertEqual(size('XAUUSDm',account_daily_limit=.2)['volume'],0)
        self.assertEqual(size(market_totals={'BTCUSDm':-25})['volume'],0)
        with self.assertRaises(RuntimeError):size(market_totals=None)
        for n in [0,100,False,1.5]:
            with self.assertRaises(ValueError):demo.allocation_options(n)
        with self.assertRaises(ValueError):demo.allocation_options(50,1)

    def test_daily_deal_costs_and_account_result(self):
        from broker import MT5Broker
        from types import SimpleNamespace as Row
        broker=object.__new__(MT5Broker)
        broker.mt5=Mock(DEAL_TYPE_BUY=0,DEAL_TYPE_SELL=1)
        broker.mt5.history_deals_get.return_value=[
            Row(symbol='XAUUSDm',type=0,profit=5,commission=-1,swap=0,fee=-1),
            Row(symbol='BTCUSDm',type=1,profit=-7,commission=-1,swap=-1,fee=0),
            Row(type=2)]
        self.assertEqual(broker.day_totals(),(-6,{'XAUUSDm':3,'BTCUSDm':-9}))

    def test_market_sizes_apply_to_simultaneous_entries(self):
        m=self.both(NOW)
        self.state['hub_demo']=True
        self.arm.update(server.instant_settings(dict(count=1,btc_count=3),ACCOUNT))
        self.cycle(NOW)
        self.assertEqual([r['symbol'] for r in m.sent],['XAUUSDm']+['BTCUSDm']*3)
        groups=self.state['instant_demo_ledger'][KEY]['groups']
        self.assertEqual([g['count'] for g in groups],[1,3])

    def test_market_size_validation_and_legacy(self):
        self.assertEqual(server.instant_settings(dict(count=4),ACCOUNT)['btc_count'],4)
        for invalid in (0,-1,11,None,True,1.5,'3'):
            with self.assertRaises(ValueError):
                server.instant_settings(dict(count=2,btc_count=invalid),ACCOUNT)
        body=dict(count=2,btc_count=5,max_lot=.1,auto_group=True,sizing='fixed')
        options=server.instant_settings(body,ACCOUNT)
        server.save_instant_settings(ACCOUNT,options)
        self.arm.clear()
        status=server.instant_status()
        self.assertEqual((status['count'],status['btc_count']),(2,5))
        with self.assertRaises(ValueError):
            server.instant_settings(dict(count=2),ACCOUNT)
        preview=server.size_preview(ACCOUNT,server.instant_sizing(body,{}))
        self.assertEqual(preview['XAUUSDm']['requested_total'],.2)
        self.assertEqual(preview['BTCUSDm']['requested_total'],.5)
        self.assertEqual(preview['BTCUSDm']['group_cap'],.5)
        self.assertEqual(preview['XAUUSDm']['group_cap'],.2)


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
