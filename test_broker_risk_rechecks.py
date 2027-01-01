"""Regression tests for Main and regular Scalp. The MT5 double has no network path."""
import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

from broker import MT5Broker
from test_execution import FakeMT5


class OrderRiskChecks(unittest.TestCase):
    def setUp(self):
        clock=patch('time.time',return_value=3651)
        clock.start()
        self.addCleanup(clock.stop)
        self.broker=object.__new__(MT5Broker)
        self.broker.symbol='XAUUSDm'
        self.mt=self.broker.mt5=FakeMT5()
        self.broker.real_authority=lambda status,entry: status['account']==123
        self.account=(123,'Exness-test')
        self.plan=dict(time=3540,zone=[99.5,100.5],stop=99,target=102)

    def submit(self,**options):
        settings=dict(direction=1,atr=1,risk_percent=.25,daily_limit=1,max_lots=2,
                      magic=526041,dry_run=False,expected_account=self.account,
                      sizing_mode='percent',enforce_percent_risk=True,
                      enforce_account_open_risk_cap=True,enforce_equity_drawdown_breaker=True)
        return self.broker.execute(**dict(settings,**options))

    def mutate_during_check(self,change):
        def checking(request):
            change()
            return Row(retcode=0)
        self.mt.order_check=checking

    def test_invalid_loss_estimate_never_falls_back_to_max_lots(self):
        self.mt.order_check=Mock()
        for amount in (None,float('nan'),float('inf'),-float('inf'),0,1):
            with self.subTest(amount=amount):
                self.mt.order_calc_profit=Mock(return_value=amount)
                with self.assertRaisesRegex(RuntimeError,'calculate loss'):
                    self.submit()
        self.mt.order_check.assert_not_called()
        self.assertFalse(self.mt.sent)

    def test_invalid_broker_and_daily_inputs_never_bypass_limits(self):
        nan=float('nan')
        for kwargs in ({'max_lots':nan},{'daily_limit':nan},{'risk_percent':float('inf')}):
            with self.subTest(**kwargs), self.assertRaises(RuntimeError):
                self.submit(**kwargs)
        with patch.object(self.mt.account,'balance',nan), self.assertRaises(RuntimeError):
            self.submit()
        self.mt.history_deals_get=lambda *args:[Row(type=0,profit=nan,swap=0,commission=0,fee=0)]
        with self.assertRaisesRegex(RuntimeError,'deal history'):
            self.submit()
        self.assertFalse(self.mt.sent)

    def test_check_actual_volume_at_adverse_entry_in_both_directions(self):
        for direction in (1,-1):
            with self.subTest(direction=direction):
                self.mt.order_calc_profit=Mock(side_effect=[-1.,-25.01])
                with self.assertRaisesRegex(RuntimeError,'exceeds the available risk'):
                    self.submit(direction=direction)
                first,second=self.mt.order_calc_profit.call_args_list
                self.assertEqual(first.args[2],.01)
                self.assertEqual(second.args[2],.25)
                self.assertAlmostEqual(second.args[3],100.11 if direction==1 else 99.90)
        self.assertFalse(self.mt.sent)

    def test_h1_rechecks_quotes_even_without_a_pattern(self):
        for quote in (Row(bid=100,ask=100.01,time=3600),Row(bid=99.7,ask=100.01,time=3651),
                      Row(bid=100.2,ask=100.21,time=3651),Row(bid=100.02,ask=100.01,time=3651),
                      Row(bid=float('nan'),ask=100.01,time=3651)):
            with self.subTest(quote=quote), patch.object(self.mt,'symbol_info_tick',side_effect=[self.mt.tick,quote]):
                with self.assertRaises(RuntimeError):
                    self.submit()
        self.assertFalse(self.mt.sent)

    def test_pattern_rechecks_spread_and_broker_distance_before_intent(self):
        intent=Mock()
        for spread,minimum in ((.20,0),(.08,97)):
            info=self.mt.symbol_info(self.broker.symbol)
            info.trade_stops_level=minimum
            self.mutate_during_check(lambda:setattr(self.mt.tick,'bid',100.01-spread))
            with self.subTest(spread=spread), patch.object(self.mt.tick,'bid',100), \
                    patch.object(self.mt,'symbol_info',return_value=info),self.assertRaises(RuntimeError):
                self.submit(plan=self.plan,before_submit=intent)
        self.assertFalse(self.mt.sent)
        intent.assert_not_called()

    def test_new_daily_loss_blocks_submission_before_receipt_reservation(self):
        stages=[]
        def gate(adapter,account,magic,stage,result=None):
            stages.append(stage)
            if stage=='limit':return result
        self.broker.entry_gate=gate
        def reserve(request):
            self.mt.history_deals_get=lambda *args:[Row(type=1,profit=-99,swap=0,commission=0,fee=0)]
            self.mt.account.balance-=99
        with self.assertRaisesRegex(RuntimeError,'exceeds the available risk'):
            self.submit(plan=self.plan,before_submit=reserve)
        self.assertEqual(stages,['limit','check'])
        self.assertFalse(self.mt.sent)

    def test_post_intent_account_switch_and_new_scalp_exposure_block_send(self):
        with self.assertRaisesRegex(RuntimeError,'account'):
            self.submit(plan=self.plan,before_submit=lambda r:setattr(self.mt.account,'login',456))
        self.mt.account.login=123
        self.mt.account.trade_mode=self.mt.ACCOUNT_TRADE_MODE_DEMO=0
        with self.assertRaisesRegex(RuntimeError,'position'):
            self.submit(plan=self.plan,scalp_demo=True,magic=526042,
                        before_submit=lambda r:self.mt.positions.append(Row(ticket=7)))
        self.assertFalse(self.mt.sent)

    def test_hub_rechecks_after_reservation_and_only_releases_proven_no_send(self):
        import server
        self.mt.account.trade_mode=self.mt.ACCOUNT_TRADE_MODE_DEMO=0
        self.broker.entry_gate=server.hub_gate
        key='Exness-test:123'
        state=dict(server.DEFAULT,hub_demo=key,hub_receipts={})
        with patch.multiple(server,state=state,instant_demo_arm={},demo_arm={}),patch.object(server,'write_state') as save:
            save.side_effect=lambda:setattr(self.mt.tick,'time',3500)
            with self.assertRaisesRegex(RuntimeError,'fresh valid broker quote'):
                self.submit()
            self.assertFalse(self.mt.sent)
            self.assertFalse(state['hub_receipts'])
            self.assertEqual(save.call_count,2)

    def test_hub_receipts_survive_ambiguous_rejections_and_failed_persistence(self):
        import server
        key='Exness-test:123'
        receipt=dict(magic=526041,symbol=self.broker.symbol,time=3651)
        def receive(**changes):
            response=Row(**dict(dict(retcode=10006,order=0,deal=0,volume=0),**changes))
            server.hub_gate(self.broker,self.account,526041,'received',response)
        with patch.multiple(server,state=dict(server.DEFAULT,hub_receipts={key:receipt})),patch.object(server,'write_state') as save:
            for delta in (dict(retcode=10012),dict(retcode=10009),dict(volume=None),dict(deal=4),dict(retcode_external=4)):
                receive(**delta)
                self.assertIs(server.state['hub_receipts'][key],receipt)
            server.hub_gate(self.broker,self.account,526041,'unsent',dict(receipt))
            save.assert_not_called()
            save.side_effect=OSError('disk full')
            with self.assertRaises(OSError):receive()
            self.assertIs(server.state['hub_receipts'][key],receipt)
            save.side_effect=None
            receive()
            self.assertFalse(server.state['hub_receipts'])
        self.assertFalse(self.mt.sent)

    def test_h1_valid_price_still_uses_existing_risk_and_volume_limits(self):
        result=self.submit(max_lots=.04)
        self.assertEqual(result['risk_budget'],25)
        self.assertEqual(self.mt.sent[0]['volume'],.04)
        self.assertEqual(self.mt.sent[0]['comment'],'Aurum structure')

    def test_timed_exit_rechecks_position_and_pending_exits_after_broker_check(self):
        for change in (lambda:self.mt.positions.clear(),lambda:setattr(self.mt.positions[0],'volume',.02),
                       lambda:setattr(self.mt.positions[0],'magic',0),lambda:setattr(self.mt.positions[0],'type',1),
                       lambda:setattr(self.mt.positions[0],'identifier',456),
                       lambda:self.mt.orders.append(Row(position_id=8)),
                       lambda:self.mt.orders.append(Row(position_by_id=8))):
            self.mt.positions=[Row(ticket=8,identifier=123,magic=526041,comment='Aurum pattern',
                                   time=3600-24*900,type=0,volume=.22)]
            self.mt.orders=[]
            self.mutate_during_check(change)
            self.assertEqual(self.broker.close_expired_patterns(526041,self.account),[])
        self.assertFalse(self.mt.sent)


class InstantRiskChecks(unittest.TestCase):
    def setUp(self):
        from test_instant_demo import Adapter, ACCOUNT, NOW
        from instant_demo import identity
        clock=patch('time.time',return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        self.adapter=Adapter()
        self.mt=self.adapter.mt5
        self.account=ACCOUNT
        self.signal=dict(symbol=self.adapter.symbol,account=identity(ACCOUNT),stamp=NOW,
                         direction=1,price=self.mt.tick.ask,distance=1.)
        self.state={'enforce_percent_risk':True}
        self.save=Mock()

    def submit(self,**settings):
        from instant_demo import run
        return run(self.adapter,self.account,self.signal,self.signal['stamp']-1,3,
                   self.state,self.save,Mock(),**settings)

    def group(self):
        return self.state['instant_demo_ledger'][self.signal['account']]['groups'][0]

    def test_corrupt_account_loss_limit_blocks_standard_budget(self):
        self.state['daily_limit']=float('nan')
        with self.assertRaisesRegex(RuntimeError,'Account daily loss limit'):
            self.submit()
        self.assertFalse(self.mt.sent)
        self.save.assert_not_called()

    def test_approved_group_cost_checked_before_any_child_is_reserved(self):
        from instant_demo import EntryWait
        for actual,error in ((-34.,EntryWait),(float('nan'),RuntimeError)):
            with self.subTest(actual=actual):
                self.mt.order_calc_profit=Mock(side_effect=[-1.,actual])
                with self.assertRaises(error):
                    self.submit()
                first,second=self.mt.order_calc_profit.call_args_list
                self.assertEqual(first.args[2],.01)
                self.assertEqual(second.args[2],.03)
        self.assertFalse(self.mt.sent)
        self.save.assert_not_called()

    def test_actual_cost_can_raise_the_peer_reservation(self):
        self.mt.order_calc_profit=Mock(side_effect=[-1.,-3.01])
        self.submit()
        self.assertAlmostEqual(self.group()['sized']['estimated_stop_loss'],9.03)
        self.assertEqual(len(self.mt.sent),3)

    def test_both_directions_respect_sizing_tick_when_signal_still_matches(self):
        from instant_demo import EntryWait
        for direction in (1,-1):
            with self.subTest(direction=direction):
                original=self.mt.tick
                self.signal.update(direction=direction,price=original.ask if direction==1 else original.bid)
                def tick(delta):
                    return Row(time=original.time,bid=original.bid+delta,ask=original.ask+delta)
                self.mt.symbol_info_tick=Mock(side_effect=[tick(-direction*.09),tick(direction*.09)])
                with self.assertRaisesRegex(EntryWait,'sized risk'):
                    self.submit()
        self.assertFalse(self.mt.sent)
        self.save.assert_not_called()

    def test_stale_quote_during_intent_write_retires_only_unsent_child(self):
        from instant_demo import EntryWait
        def stale():
            if self.group().get('pending_send'):
                self.mt.tick.time-=10
        self.save.side_effect=stale
        with self.assertRaises(EntryWait):self.submit()
        self.assertFalse(self.mt.sent)
        self.assertNotIn('pending_send',self.group())
        self.assertEqual(self.group()['status'],'complete')
        self.assertEqual(self.group()['count'],3)
        self.assertEqual(self.group()['sent'],0)

    def test_removed_stop_on_confirmed_child_blocks_following_children(self):
        def removed():
            if self.group().get('pending_send',{}).get('child')==2:
                self.mt.positions[0].sl=0.
        self.save.side_effect=removed
        self.assertIn('protection changed',self.submit())
        self.assertEqual(len(self.mt.sent),1)
        self.assertNotIn('pending_send',self.group())
        self.assertTrue(self.group()['outstanding'])
        self.assertEqual(self.group()['sent'],1)
        self.assertTrue(self.group()['receipts'][0]['confirmed'])
