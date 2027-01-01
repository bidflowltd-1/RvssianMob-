import unittest
from types import SimpleNamespace as R
from unittest.mock import Mock,patch
from instant_demo import run,manage,MAGIC,TAG,identity,budget,EntryWait,reconcile_legacy_history

NOW=2000000000.
ACCOUNT=(123,'Exness-Demo')
class Fake:
    ACCOUNT_TRADE_MODE_DEMO=0
    ACCOUNT_MARGIN_MODE_RETAIL_HEDGING=2
    ORDER_TYPE_BUY=0
    ORDER_TYPE_SELL=1
    TRADE_ACTION_DEAL=1
    TRADE_ACTION_SLTP=6
    ORDER_FILLING_FOK=0
    ORDER_FILLING_IOC=1
    TRADE_RETCODE_DONE=10009
    def __init__(self):
        self.a=R(login=123,server='Exness-Demo',trade_mode=0,margin_mode=2,equity=100000,balance=100000)
        self.info=R(currency_base='XAU',currency_profit='USD',trade_tick_size=.01,digits=2,point=.01,
                    volume_min=.01,volume_step=.01,volume_max=1.,trade_stops_level=1,trade_freeze_level=1,filling_mode=1)
        self.tick=R(bid=2000.,ask=2000.01,time=NOW)
        self.btc_info=R(**vars(self.info));self.btc_info.currency_base="BTC"
        self.btc_tick=R(bid=30000.,ask=30000.01,time=NOW)
        self.positions=[];self.orders=[];self.sent=[];self.deals=[];self.historical_orders=[]
        self.fail=False
    def account_info(self):return self.a
    def symbol_info(self,s):return self.btc_info if s=="BTCUSDm" else self.info
    def symbol_info_tick(self,s):return self.btc_tick if s=="BTCUSDm" else self.tick
    def positions_get(self,**kw):return tuple(p for p in self.positions if not kw.get("symbol") or p.symbol==kw["symbol"])
    def orders_get(self,**kw):return tuple(p for p in self.orders if not kw.get("symbol") or p.symbol==kw["symbol"])
    def history_deals_get(self,*args,**kw):
        return tuple(d for d in self.deals if ('ticket' not in kw or d.order==kw['ticket']) and ('position' not in kw or d.position_id==kw['position']))
    def history_orders_get(self,*args,**kw):return tuple(self.historical_orders)
    def order_calc_profit(self,side,s,volume,price,stop):return -abs(price-stop)*100*volume
    def order_check(self,r):return R(retcode=0)
    def order_send(self,r):
        self.sent.append(dict(r))
        if self.fail:return None
        ticket=100+len(self.sent)
        if r['action']==self.TRADE_ACTION_SLTP:
            p=next(p for p in self.positions if p.ticket==r['position'])
            p.sl=r['sl']
        elif 'position' in r:
            self.positions=[p for p in self.positions if p.ticket!=r['position']]
        else:
            self.positions.append(R(symbol=r["symbol"],ticket=ticket,identifier=ticket,magic=r['magic'],comment=r['comment'],sl=r['sl'],tp=r['tp'],
                volume=r['volume'],price_open=r['price'],time=NOW,type=r['type']))
            self.deals.append(R(ticket=ticket,order=ticket,position_id=ticket,symbol=r['symbol'],magic=MAGIC,
                entry=0,volume=r['volume'],type=r['type'],price=r['price']))
        return R(retcode=self.TRADE_RETCODE_DONE,order=ticket,deal=ticket)
class Adapter:
    symbol='XAUUSDm'
    def __init__(self):self.mt5=Fake()
    def day_net(self):return 0.
    def check_demo(self,account):
        a=self.mt5.a
        if a.trade_mode!=0 or (a.login,a.server)!=account:raise RuntimeError("Not matching demo")
class Tests(unittest.TestCase):
    def setUp(self):
        self.clock=patch('time.time',return_value=NOW)
        self.clock.start();self.addCleanup(self.clock.stop)
        self.a=Adapter();self.m=self.a.mt5;self.state={};self.save=Mock();self.log=Mock()
        self.c=dict(symbol="XAUUSDm",account=identity(ACCOUNT),stamp=NOW,direction=1,price=2000.01,distance=1.)
    def run_group(self,n=3):
        return run(self.a,ACCOUNT,self.c,NOW-1,n,self.state,self.save,self.log)
    def test_pending_order_explained_and_standard_resumes_when_flat(self):
        self.m.orders=[R(symbol='BTCUSDm',ticket=987654,magic=526041)]
        message=self.run_group(3)
        self.assertIn('0 open, 1 pending',message)
        self.assertIn('BTCUSDm #987654 (Main)',message)
        self.assertFalse(self.m.sent)
        self.m.orders[0].magic=0  # Manual Buy Limit has no Aurum magic number.
        self.assertIn('manual or unlabelled',self.run_group(3))
        self.assertFalse(self.m.sent)
        self.m.orders.clear()
        self.run_group(3)
        self.assertEqual(len(self.m.sent),3)

    def manual_pending(self, symbol='BTCUSDm'):
        return R(symbol=symbol,ticket=987654,magic=0,type=2,reason=0,
                 state=1,position_id=0,position_by_id=0)

    def test_verified_manual_pending_does_not_block_groups_or_closure(self):
        for symbol in ('XAUUSDm','BTCUSDm'):
            with self.subTest(symbol=symbol):
                self.setUp_for_independent_market()
                manual=self.manual_pending(symbol)
                self.m.orders=[manual]
                self.assertIn('Submitted 3',self.run_group())
                self.assertEqual(len(self.m.sent),3)
                book=self.state['instant_demo_ledger'][identity(ACCOUNT)]
                self.m.tick.time=NOW+91
                manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+91)
                self.assertEqual(self.m.positions,[])
                self.assertEqual(self.m.orders,[manual])
                manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+92)
                self.assertFalse(book['groups'][0]['outstanding'])
                self.assertEqual(book['last_flat'],NOW+92)
                with patch('time.time',return_value=NOW+100):
                    self.m.tick.time=NOW+100
                    self.c['stamp']=NOW+100
                    self.assertIn('Submitted 1',self.run_group(1))
                self.assertEqual(self.m.orders,[manual])
                self.assertEqual(len(self.m.sent),7)

    def setUp_for_independent_market(self):
        self.a=Adapter();self.m=self.a.mt5;self.state={}
        self.c=dict(symbol='XAUUSDm',account=identity(ACCOUNT),stamp=NOW,direction=1,price=2000.01,distance=1.)

    def test_manual_pending_does_not_strand_immediately_closed_receipt(self):
        self.m.orders=[self.manual_pending('XAUUSDm')]
        original=self.m.order_send
        def closed(request):
            result=original(request)
            pos=self.m.positions.pop()
            self.m.deals.append(R(ticket=201,order=201,position_id=pos.identifier,symbol=pos.symbol,
                magic=0,entry=1,volume=pos.volume,type=1,price=pos.tp))
            return result
        self.m.order_send=closed
        self.assertIn('closed before confirmation',self.run_group())
        group=self.state['instant_demo_ledger'][identity(ACCOUNT)]['groups'][0]
        self.assertFalse(group['outstanding'])
        self.assertTrue(group['receipts'][0]['confirmed'])
        self.assertEqual(len(self.m.sent),1)
        self.assertEqual(len(self.m.orders),1)

    def test_unverified_pending_orders_still_block(self):
        for key,value in [('reason',3),('magic',526041),('position_id',19),
                          ('position_by_id',19),('state',0),('type',0),('ticket',0),('reason',None)]:
            with self.subTest(key=key,value=value):
                order=self.manual_pending()
                setattr(order,key,value)
                self.m.orders=[order]
                self.assertIn('1 pending',self.run_group())
                self.assertFalse(self.m.sent)

    def test_regular_broker_only_exempts_verified_hedging_demo_pending(self):
        from broker import MT5Broker
        adapter=object.__new__(MT5Broker);adapter.mt5=self.m;adapter.symbol='XAUUSDm'
        self.m.orders=[self.manual_pending('XAUUSDm')]
        self.assertFalse(adapter.occupied())
        self.m.a.margin_mode=0
        self.assertTrue(adapter.occupied())
        self.m.a.margin_mode=2
        self.m.a.trade_mode=2
        self.assertTrue(adapter.occupied())
        self.m.a.trade_mode=0
        self.m.orders[0].reason=3
        self.assertTrue(adapter.occupied())

    def test_manual_pending_fill_mid_batch_skips_remaining_but_manages_own(self):
        self.m.orders=[self.manual_pending('XAUUSDm')]
        send=self.m.order_send
        manual=R(symbol='XAUUSDm',ticket=987654,magic=0,reason=0,type=0,
                 comment='manual',time=NOW-100,volume=.5,sl=0.,tp=0.)
        def fill(request):
            result=send(request)
            if len(self.m.sent)==1:
                self.m.orders.clear()
                self.m.positions.append(manual)
            return result
        self.m.order_send=fill
        self.assertIn('remaining entries skipped',self.run_group(3))
        self.assertEqual(len(self.m.sent),1)
        self.assertIn('2 open',self.run_group())
        self.m.tick.time=NOW+91
        manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+91)
        self.assertEqual(self.m.positions,[manual])
        self.assertEqual(self.m.sent[-1]['position'],101)
        self.assertEqual(manual.sl,0.)
        self.assertEqual(manual.tp,0.)

    def test_trailing_and_timeout_do_not_modify_other_engines_or_manual(self):
        self.run_group(2)
        outsiders=[R(symbol='XAUUSDm',ticket=i,magic=magic,comment=tag,
                     time=NOW-100,volume=.1,sl=1998.,tp=2004.,type=0,price_open=2000.)
                   for i,magic,tag in [(501,0,'manual'),(502,526041,'Aurum Main'),(503,526042,'Aurum Scalp')]]
        self.m.positions.extend(outsiders)
        self.m.orders=[self.manual_pending('XAUUSDm')]
        self.m.tick.bid=2000.30;self.m.tick.ask=2000.31
        manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW)
        self.assertEqual({r['position'] for r in self.m.sent[2:]},{101,102})
        self.m.tick.time=NOW+91
        manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+91)
        self.assertEqual(self.m.positions,outsiders)
        self.assertEqual({r['position'] for r in self.m.sent[2:]},{101,102})
        self.assertTrue(all(p.sl==1998. and p.tp==2004. for p in outsiders))
        self.assertEqual(self.m.orders[0].ticket,987654)

    def test_second_fill_price_stop_then_verified_flat_does_not_loop(self):
        original=self.m.order_send
        def slipped(request):
            result=original(request)
            if len(self.m.sent)==2:
                self.m.positions[-1].price_open+=2
                self.m.deals[-1].price+=2
            return result
        self.m.order_send=slipped
        with self.assertRaisesRegex(RuntimeError,'outside price limit'):
            self.run_group(5)
        book=self.state['instant_demo_ledger'][identity(ACCOUNT)]
        g=book['groups'][0]
        self.assertEqual(g['sent'],2)
        self.assertEqual(g['status'],'awaiting_confirmation')
        self.m.positions.clear()
        for d in list(self.m.deals):
            self.m.deals.append(R(ticket=d.ticket+100,order=d.order+100,position_id=d.position_id,
                                  symbol=d.symbol,magic=0,entry=1,volume=d.volume,type=1,price=1999))
        self.m.history_deals_get=lambda *args,**kw: tuple(self.m.deals) if args else ()
        with self.assertRaisesRegex(RuntimeError,'closed.*outside price limit'):
            manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+300)
        self.assertEqual(g['status'],'complete')
        self.assertFalse(g['outstanding'])
        self.assertTrue(g['receipts'][1]['price_breach'])
        self.assertEqual(book['last_flat'],NOW+300)
        self.assertEqual(manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+301),0)
        self.assertEqual(len(self.m.sent),2)

    def test_immediately_closed_adverse_fill_requires_manual_arm(self):
        original=self.m.order_send
        def closed(request):
            result=original(request)
            pos=self.m.positions.pop()
            self.m.deals[-1].price+=2
            self.m.deals.append(R(ticket=201,order=201,position_id=pos.identifier,symbol=pos.symbol,
                                  magic=0,entry=1,volume=pos.volume,type=1,price=pos.sl))
            return result
        self.m.order_send=closed
        with self.assertRaisesRegex(RuntimeError,'closed.*outside price limit'):
            self.run_group()
        self.assertEqual(len(self.m.sent),1)
        self.assertEqual(manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+1),0)

    def test_delayed_receipt_holds_new_entries_without_disarm_then_recovers(self):
        original=self.m.order_send
        delayed=[]
        def lag(request):
            result=original(request)
            delayed.append(self.m.positions.pop())
            return result
        self.m.order_send=lag
        self.assertIn('awaiting receipt',self.run_group())
        g=self.state['instant_demo_ledger'][identity(ACCOUNT)]['groups'][0]
        with patch('time.time',return_value=NOW+16):
            self.assertEqual(manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+16),0)
        self.assertEqual(g['status'],'awaiting_confirmation')
        self.assertEqual(len(self.m.sent),1)
        with self.assertRaisesRegex(RuntimeError,'Unresolved'):
            self.run_group()
        self.m.positions.extend(delayed)
        self.m.tick.time=NOW+20
        with patch('time.time',return_value=NOW+20):
            self.assertEqual(manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+20),1)
        self.assertEqual(g['status'],'complete')
        self.assertEqual(len(self.m.sent),1)

    def test_closed_receipt_recovers_when_ticket_and_position_queries_stale(self):
        original=self.m.order_send
        def closed(request):
            result=original(request)
            pos=self.m.positions.pop()
            self.m.deals.append(R(ticket=201,order=201,position_id=pos.identifier,symbol=pos.symbol,magic=0,
                                  entry=1,volume=pos.volume,type=1,price=pos.tp))
            return result
        self.m.order_send=closed
        self.m.history_deals_get=lambda *args,**kw: tuple(self.m.deals) if args else ()
        self.assertIn('closed before confirmation',self.run_group())
        g=self.state['instant_demo_ledger'][identity(ACCOUNT)]['groups'][0]
        self.assertEqual(g['status'],'complete')
        self.assertFalse(g['outstanding'])
        self.assertEqual(len(self.m.sent),1)

    def test_range_history_wrong_order_cannot_confirm(self):
        original=self.m.order_send
        def wrong(request):
            result=original(request)
            self.m.positions.clear()
            self.m.deals[0].order=888
            return result
        self.m.order_send=wrong
        self.m.history_deals_get=lambda *args,**kw: tuple(self.m.deals) if args else ()
        with self.assertRaisesRegex(RuntimeError,'accepted deal differs'):
            self.run_group()
        self.assertEqual(len(self.m.sent),1)

    def test_range_history_partial_close_stays_unconfirmed(self):
        original=self.m.order_send
        def partial(request):
            result=original(request)
            pos=self.m.positions.pop()
            self.m.deals.append(R(ticket=201,order=201,position_id=pos.identifier,symbol=pos.symbol,magic=0,
                                  entry=1,volume=pos.volume/2,type=1,price=pos.tp))
            return result
        self.m.order_send=partial
        self.m.history_deals_get=lambda *args,**kw: tuple(self.m.deals) if args else ()
        self.assertIn('awaiting receipt',self.run_group())
        g=self.state['instant_demo_ledger'][identity(ACCOUNT)]['groups'][0]
        self.assertFalse(g['receipts'][0]['confirmed'])
        self.assertEqual(len(self.m.sent),1)

    def test_receipts_persisted_before_delayed_position_confirmation(self):
        original=self.m.order_send
        delayed=[]
        def lag(request):
            result=original(request)
            delayed.append(self.m.positions.pop())
            return result
        self.m.order_send=lag
        self.assertIn('awaiting receipt',self.run_group())
        g=self.state["instant_demo_ledger"][identity(ACCOUNT)]["groups"][0]
        self.assertEqual(g['status'],'awaiting_confirmation')
        self.assertEqual(g['receipts'][0]['deal'],101)
        self.assertFalse(g['receipts'][0]['confirmed'])
        self.assertEqual(len(self.m.sent),1)
        self.m.positions.extend(delayed)
        self.m.positions[0].ticket=999 # position ticket can differ from opening-order identifier
        manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW)
        self.assertTrue(g['receipts'][0]['confirmed'])
        self.assertEqual(g['tickets'],[999])
        self.assertEqual(g['status'],'complete')
        self.assertEqual(len(self.m.sent),1)

    def test_same_magic_wrong_order_cannot_be_adopted(self):
        original=self.m.order_send
        def wrong(request):
            result=original(request)
            self.m.positions[0].identifier=888
            self.m.positions[0].ticket=888
            self.m.deals=[]
            return result
        self.m.order_send=wrong
        self.assertIn('awaiting receipt',self.run_group())
        g=self.state["instant_demo_ledger"][identity(ACCOUNT)]["groups"][0]
        self.assertFalse(g['receipts'][0]['confirmed'])
        self.assertFalse(g['tickets'])
        with patch('time.time',return_value=NOW+121):
            with self.assertRaisesRegex(RuntimeError,'confirmation is delayed'):
                manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+121)
        self.assertFalse(g['tickets'])

    def test_receipt_with_missing_stop_disarms_without_adoption(self):
        original=self.m.order_send
        def bad(request):
            result=original(request);self.m.positions[0].sl=0;return result
        self.m.order_send=bad
        with self.assertRaisesRegex(RuntimeError,'stop, target'):
            self.run_group()
        group=self.state["instant_demo_ledger"][identity(ACCOUNT)]["groups"][0]
        self.assertEqual(group['sent'],1)
        self.assertEqual(group['receipts'][0]['order'],101)
        self.assertFalse(group['tickets'])

    def test_closed_before_position_snapshot_is_reconciled(self):
        original=self.m.order_send
        def instantly_closed(request):
            result=original(request)
            p=self.m.positions.pop()
            self.m.deals.append(R(ticket=200,order=200,position_id=p.identifier,symbol=p.symbol,magic=MAGIC,
                                  entry=1,volume=p.volume,type=1,price=p.tp))
            return result
        self.m.order_send=instantly_closed
        self.assertIn('closed before confirmation',self.run_group())
        group=self.state["instant_demo_ledger"][identity(ACCOUNT)]["groups"][0]
        self.assertEqual(group['status'],'complete')
        self.assertFalse(group['outstanding'])
        self.assertEqual(len(self.m.sent),1)

    def test_legacy_only_reconciled_with_exact_closed_history(self):
        book=self.state.setdefault('instant_demo_ledger',{}).setdefault(identity(ACCOUNT),dict(groups=[],exits={},last_flat=0))
        group=dict(time=NOW,stamp=NOW-1,count=3,sent=1,status='reserved',outstanding=True,tickets=[],symbol='XAUUSDm')
        book['groups'].append(group)
        events=[dict(time=NOW,kind='instant_demo_fill',detail=dict(symbol='XAUUSDm',order=101,deal=102,volume=.01,child=1)),
                dict(time=NOW,kind='instant_demo_blocked',detail='Broker did not confirm a distinct protected fill; inspect MT5.')]
        self.m.deals=[R(ticket=102,order=101,position_id=101,symbol='XAUUSDm',magic=MAGIC,entry=0,volume=.01,type=0),
                      R(ticket=103,order=103,position_id=101,symbol='XAUUSDm',magic=0,entry=1,volume=.01,type=1)]
        with self.assertRaisesRegex(RuntimeError,'Legacy'):
            manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW)
        self.assertEqual(manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW,legacy_events=events),0)
        self.assertEqual(group['status'],'complete')
        self.assertTrue(group['legacy_reconciled'])

    def legacy_fixture(self):
        group=dict(symbol='BTCUSDm',time=NOW-300,stamp=NOW-301,count=3,sent=1,status='reserved',outstanding=True,tickets=[])
        self.state['instant_demo_ledger']={identity(ACCOUNT):dict(groups=[group],exits={},last_flat=0)}
        for pid in (501,502):
            self.m.deals.extend([R(ticket=pid,order=pid,position_id=pid,symbol='BTCUSDm',magic=MAGIC,entry=0,volume=.01,type=0,time=NOW-299),
                                 R(ticket=pid+100,order=pid+100,position_id=pid,symbol='BTCUSDm',magic=0,entry=1,volume=.01,type=1,time=NOW-200)])
            self.m.historical_orders.append(R(ticket=pid,position_id=pid,symbol='BTCUSDm',magic=MAGIC,state=4,comment=TAG,type=0))
        return group

    def recover_legacy(self):
        return reconcile_legacy_history(self.a,ACCOUNT,self.state,self.save,self.log,NOW)

    def test_broker_history_recovers_closed_legacy_without_logs(self):
        g=self.legacy_fixture()
        self.assertEqual(self.recover_legacy(),1)
        self.assertEqual(g['status'],'complete')
        self.assertFalse(g['outstanding'])
        self.assertEqual(g['legacy_reconciliation']['position_ids'],[501,502])
        self.assertEqual((g['sent'],g['count']),(1,3))
        self.assertFalse(self.m.sent)
        self.save.assert_called_once()

    def test_broker_history_open_exposure_blocks(self):
        g=self.legacy_fixture()
        self.m.positions.append(R(symbol='BTCUSDm'))
        with self.assertRaisesRegex(RuntimeError,'positions or pending'):
            self.recover_legacy()
        self.assertEqual(g['status'],'reserved')
        self.save.assert_not_called()

    def test_broker_history_partial_close_blocks(self):
        g=self.legacy_fixture()
        self.m.deals[1].volume=.005
        with self.assertRaisesRegex(RuntimeError,'complete closure'):
            self.recover_legacy()
        self.assertEqual(g['status'],'reserved')

    def test_broker_history_missing_order_blocks(self):
        g=self.legacy_fixture()
        self.m.historical_orders.pop()
        with self.assertRaisesRegex(RuntimeError,'matched'):
            self.recover_legacy()
        self.assertEqual(g['status'],'reserved')

    def test_broker_history_excess_positions_blocks(self):
        g=self.legacy_fixture()
        g['count']=1
        with self.assertRaisesRegex(RuntimeError,'history proves'):
            self.recover_legacy()
        self.assertEqual(g['status'],'reserved')

    def test_broker_history_never_clears_unresolved_modern_receipt(self):
        g=self.legacy_fixture()
        self.state['instant_demo_ledger'][identity(ACCOUNT)]['groups'].append(dict(g,receipts=[]))
        with self.assertRaisesRegex(RuntimeError,'Modern receipt'):
            self.recover_legacy()
        self.assertEqual(g['status'],'reserved')

    def test_broker_history_failed_save_restores_legacy_group(self):
        g=self.legacy_fixture()
        self.save.side_effect=RuntimeError('disk failure')
        with self.assertRaisesRegex(RuntimeError,'disk failure'):
            self.recover_legacy()
        self.assertEqual(g['status'],'reserved')
        self.assertTrue(g['outstanding'])
        self.assertNotIn('legacy_reconciliation',g)

    def test_requested_size_and_group_budget(self):
        from instant_demo import size_result
        inputs=dict(minimum=.01,step=.01,maximum=1,risk=100,remaining=500,loss_per_lot=100)
        sized=size_result
        self.assertEqual(sized(inputs,10,.1)['volume'],.01)
        self.assertEqual(sized(inputs,5,.1)['volume'],.02)
        self.assertEqual(sized(inputs,5,.05,.25,'fixed')['volume'],.05)
        self.assertEqual(sized(inputs,5,.055,.5,'fixed')['volume'],.05)
        self.assertEqual(sized(inputs,2,.25,.5,'fixed')['volume'],.25)
        self.assertEqual(sized(inputs,2,None,.5,'auto')['volume'],.10)
        self.assertEqual(sized(dict(inputs,risk=4),2,.25,.5,'fixed')['volume'],.02)
        self.assertEqual(sized(dict(inputs,risk=6),5,.05,.25,'fixed')['volume'],.01)
        self.assertEqual(sized(dict(inputs,remaining=2),5,.05,.25,'fixed')['volume'],0)
        self.assertIsNone(sized(None,5,.05,.25,'fixed')['volume'])
        for cap in (0,1.1,True,float('nan')):
            with self.assertRaises(ValueError):size_result(inputs,3,.05,cap,'fixed')
        with self.assertRaises(ValueError):size_result(inputs,3,None,.25,'fixed')

    def test_fixed_execution_uses_preview_size(self):
        run(self.a,ACCOUNT,self.c,NOW-1,5,self.state,self.save,self.log,max_lot=.05,group_lots=.25,sizing='fixed')
        g=self.state['instant_demo_ledger'][identity(ACCOUNT)]['groups'][0]
        self.assertEqual(g['sized']['total'],.25)
        self.assertEqual([r['volume'] for r in self.m.sent],[.05]*5)

    def test_larger_explicit_demo_request_preserves_group_and_risk(self):
        run(self.a,ACCOUNT,self.c,NOW-1,2,self.state,self.save,self.log,max_lot=.2,group_lots=.4,sizing='fixed')
        self.assertEqual([r['volume'] for r in self.m.sent],[.2,.2])

    def test_requested_vs_approved_and_explicit_demo_risk(self):
        from instant_demo import size_result
        raw=dict(minimum=.01,step=.01,maximum=1,equity=3600,balance=3600,realized=0,
                 account_daily_limit=1,currency='USD',loss_per_lot=36)
        options=dict(count=10,max_lot=.1,group_lots=.1,sizing='fixed',auto_group=True)
        result=size_result(raw,**options)
        self.assertEqual(result['requested_each'],.1)
        self.assertEqual(result['requested_total'],1.)
        self.assertEqual(result['group_cap'],1.)
        self.assertEqual(result['volume'],.01)
        self.assertIn('Equity risk limit',result['reason'])
        self.assertAlmostEqual(result['estimated_stop_loss'],3.6)
        self.assertAlmostEqual(result['requested_stop_loss'],36.)
        self.assertAlmostEqual(result['group_risk_budget'],3.6)
        higher=size_result(raw,**options,group_risk_percent=1,daily_risk_percent=1)
        self.assertEqual(higher['volume'],.1)
        self.assertAlmostEqual(higher['estimated_stop_loss'],36)
        account_guard=size_result(raw,**options,group_risk_percent=1,daily_risk_percent=1,account_daily_limit=.1)
        self.assertEqual(account_guard['volume'],.01)
        self.assertIn('Daily loss budget',account_guard['reason'])
        self.assertEqual(account_guard['effective_daily_risk_percent'],.1)
        exhausted=size_result(dict(raw,realized=-50),**options,group_risk_percent=1,daily_risk_percent=.5)
        self.assertEqual(exhausted['volume'],0)
        self.assertTrue(exhausted['daily_exhausted'])
        ceiling=size_result(None,**options)
        self.assertEqual(ceiling['ceiling'],.1)
        self.assertIsNone(ceiling['volume'])
        over=size_result(None,**dict(options,max_lot=.2))
        self.assertEqual(over['group_cap'],1.)
        self.assertEqual(over['ceiling'],.1)
        for bad in (0,-.1,1.1,True,None,float('nan')):
            with self.assertRaises(ValueError):size_result(raw,**options,group_risk_percent=bad)
            with self.assertRaises(ValueError):size_result(raw,**options,daily_risk_percent=bad)
        with self.assertRaises(ValueError):size_result(raw,**dict(options,sizing='auto'))

    def test_explicit_bounded_demo_risk_changes_volume_not_signal_or_stops(self):
        outcome=run(self.a,ACCOUNT,self.c,NOW-1,10,self.state,self.save,self.log,max_lot=.1,
                    group_lots=.1,sizing='fixed',auto_group=True,group_risk_percent=.25,daily_risk_percent=.5)
        self.assertIn('Submitted 10',outcome)
        self.assertEqual([r['volume'] for r in self.m.sent],[.1]*10)
        g=self.state['instant_demo_ledger'][identity(ACCOUNT)]['groups'][0]
        self.assertEqual(g['group_lots'],1)
        self.assertEqual(g['sized']['requested_each'],.1)
        self.assertEqual(g['sized']['total'],1)
        self.assertAlmostEqual(g['group_risk_percent'],.25)
        self.assertTrue(all(r['sl']==self.m.sent[0]['sl'] and r['tp']==self.m.sent[0]['tp'] for r in self.m.sent))
        self.assertTrue(all(r['magic']==MAGIC for r in self.m.sent))

    def test_daily_budget_still_blocks_new_demo_orders(self):
        self.state['enforce_percent_risk']=True
        self.a.day_net=lambda:-2000.
        with self.assertRaisesRegex(RuntimeError,'Daily demo loss budget exhausted'):
            run(self.a,ACCOUNT,self.c,NOW-1,10,self.state,self.save,self.log,max_lot=.1,
                sizing='fixed',auto_group=True,group_risk_percent=1,daily_risk_percent=1)
        self.assertFalse(self.m.sent)

    def test_explicit_lot_cap_never_exceeds_auto_risk(self):
        result=run(self.a,ACCOUNT,self.c,NOW-1,3,self.state,self.save,self.log,max_lot=.02)
        self.assertIn('3 individual',result)
        self.assertTrue(all(p.volume<=.02 for p in self.m.positions))
    def test_lot_cap_below_minimum_skips(self):
        result=run(self.a,ACCOUNT,self.c,NOW-1,3,self.state,self.save,self.log,max_lot=.005)
        self.assertIn('minimum lot',result)
        self.assertFalse(self.m.sent)
    def test_invalid_lot_cap_is_rejected(self):
        with self.assertRaises(RuntimeError):
            run(self.a,ACCOUNT,self.c,NOW-1,3,self.state,self.save,self.log,max_lot=1.1)
        self.assertFalse(self.m.sent)
    def test_broker_python_package_missing_symbol_flags(self):
        self.assertFalse(hasattr(self.m,'SYMBOL_FILLING_FOK'))
        self.assertFalse(hasattr(self.m,'SYMBOL_FILLING_IOC'))
        self.m.info.filling_mode=2
        self.assertIn("3 individual",self.run_group())
        self.assertTrue(all(r['type_filling']==self.m.ORDER_FILLING_IOC for r in self.m.sent))
    def test_fok_is_preferred_when_both_allowed(self):
        self.m.info.filling_mode=3
        self.run_group(1)
        self.assertEqual(self.m.sent[0]['type_filling'],self.m.ORDER_FILLING_FOK)
    def test_unsupported_filling_never_sends(self):
        self.m.info.filling_mode=4
        with self.assertRaisesRegex(RuntimeError,'fill policy'):self.run_group()
        self.assertFalse(self.m.sent)
    def test_individual_protected_orders(self):
        self.assertIn("3 individual",self.run_group())
        self.assertEqual(len(self.m.positions),3)
        self.assertEqual(len({p.ticket for p in self.m.positions}),3)
        self.assertTrue(all(p.magic==MAGIC and p.sl<2000. and p.tp>2000.01 for p in self.m.positions))
        self.assertLessEqual(sum(p.volume for p in self.m.positions),.1)
        self.run_group();self.assertEqual(len(self.m.sent),3)
    def test_live_account_rejected(self):
        self.m.a.trade_mode=2
        with self.assertRaises(RuntimeError):self.run_group()
        self.assertFalse(self.m.sent)
    def test_netting_rejected(self):
        self.m.a.margin_mode=0
        with self.assertRaises(RuntimeError):self.run_group()
        self.assertFalse(self.m.sent)
    def test_switch_after_reservation(self):
        self.save.side_effect=lambda:setattr(self.m.a,'trade_mode',2)
        with self.assertRaises(RuntimeError):self.run_group()
        self.assertFalse(self.m.sent)
    def protected_manual(self,i=0):
        return R(symbol='XAUUSDm',ticket=800+i,identifier=800+i,magic=0,reason=i,type=0,
                 comment='',price_open=2000.,price_current=2000.,volume=.01,sl=1999.,tp=0.)

    def independent(self,n=2):
        return run(self.a,ACCOUNT,self.c,NOW-1,n,self.state,self.save,self.log,independent=True)

    def test_three_manual_gold_positions_allow_both_markets_and_stay_untouched(self):
        manual=[self.protected_manual(i) for i in range(3)]
        self.m.positions.extend(manual)
        self.assertIn('Submitted 2',self.independent())
        book=self.state['instant_demo_ledger'][identity(ACCOUNT)]
        self.assertEqual(book['groups'][0]['sized']['reserved_risk'],3.)
        a,c=self.btc()
        self.assertIn('Submitted 2',run(a,ACCOUNT,c,NOW-1,2,self.state,self.save,self.log,independent=True))
        self.assertAlmostEqual(book['groups'][1]['sized']['reserved_risk'],
                               3+book['groups'][0]['sized']['estimated_stop_loss'])
        self.m.tick.time=self.m.btc_tick.time=NOW+91
        for ad in (a,self.a):manage(ad,ACCOUNT,self.state,self.save,self.log,NOW+91)
        self.assertEqual(self.m.positions,manual)
        self.assertFalse(any(r.get('position') in (800,801,802) for r in self.m.sent))

    def test_manual_stops_and_identity_required(self):
        for change,why in [({'sl':0},'no stop-loss'),({'reason':3},'existing'),
                           ({'magic':526042},'existing'),({'reason':True},'existing'),
                           ({'comment':'Aurum instant'},'existing'),({'sl':2001},'cannot be verified'),
                           ({'volume':10},'reserved'),({'identifier':None},'cannot be verified')]:
            with self.subTest(change=change):
                p=self.protected_manual()
                vars(p).update(change)
                self.state['enforce_percent_risk']=True
                self.m.positions=[p]
                self.assertIn(why,self.independent())
                self.assertFalse(self.m.sent)

    def test_protected_manual_does_not_override_realized_guard(self):
        self.state['enforce_percent_risk']=True
        self.m.positions=[self.protected_manual()]
        self.a.day_net=lambda:-900.
        with self.assertRaisesRegex(RuntimeError,'loss budget exhausted'):self.independent()
        self.assertFalse(self.m.sent)

    def test_manual_stop_crossing_before_send_waits(self):
        p=self.protected_manual()
        self.m.positions=[p]
        self.save.side_effect=lambda:setattr(p,'price_current',p.sl)
        with self.assertRaisesRegex(EntryWait,'Manual exposure changed'):self.independent()
        self.assertFalse(self.m.sent)

    def test_short_manual_reserves_only_its_market_and_account(self):
        p=self.protected_manual()
        p.type,p.sl=1,2002.
        self.m.positions=[p]
        self.a.day_totals=lambda:(0.,{})
        self.state['enforce_percent_risk']=True
        self.assertIn('Submitted',run(self.a,ACCOUNT,self.c,NOW-1,1,self.state,self.save,self.log,
                                      independent=True,gold_share=50))
        sized=self.state['instant_demo_ledger'][identity(ACCOUNT)]['groups'][0]['sized']
        self.assertEqual(sized['market_remaining'],sized['allocation']-2)
        self.assertEqual(sized['daily_remaining'],sized['daily_allowance']-2)

    def test_manual_stop_change_interrupts_remaining_children(self):
        p=self.protected_manual()
        self.m.positions=[p]
        send=self.m.order_send
        def change(request):
            result=send(request)
            p.sl=1990.
            return result
        self.m.order_send=change
        self.assertIn('remaining entries skipped',self.independent())
        self.assertEqual(len(self.m.sent),1)

    def test_existing_manual_position_blocks(self):
        self.m.positions=[R(symbol="XAUUSDm",ticket=1,magic=0,comment='manual')]
        self.assertIn("existing",self.run_group())
        self.assertFalse(self.m.sent)
    def test_stale_and_spread(self):
        self.c['stamp']=NOW-30
        self.assertIn('fresh',self.run_group())
        self.c['stamp']=NOW
        self.m.tick.ask=2000.5
        with self.assertRaises(RuntimeError):self.run_group()
        self.assertFalse(self.m.sent)
    def test_price_rejection_requires_no_fill_evidence_and_clean_inventory(self):
        for change in ({'order':800},{'deal':900},{'volume':.01},{'retcode':10012},{'retcode_external':1},{}):
            with self.subTest(change=change):
                self.state={}
                result=dict(retcode=10020,deal=0,order=0,volume=0.)
                result.update(change)
                def reply(req):
                    if not change:self.m.positions.append(R(ticket=44,magic=MAGIC,symbol='XAUUSDm',comment='Aurum instant'))
                    return R(**result)
                self.m.order_send=reply
                with self.assertRaises(RuntimeError):self.run_group()
                self.assertIn('pending_send',self.state['instant_demo_ledger'][identity(ACCOUNT)]['groups'][0])

    def test_ambiguous_submit_blocks_retries(self):
        self.m.fail=True
        with self.assertRaises(RuntimeError):self.run_group()
        self.assertEqual(len(self.m.sent),1)
        with self.assertRaises(RuntimeError):self.run_group()
        self.assertEqual(len(self.m.sent),1)
    def test_limited_minimum_lot(self):
        self.m.a.equity=5.
        self.state['enforce_percent_risk']=True
        self.assertIn('minimum lot',self.run_group())
        self.assertFalse(self.m.sent)
        self.state['enforce_percent_risk']=False
        self.assertIn('Submitted',self.run_group())
        self.assertEqual(self.m.sent[0]['volume'],.01)
    def test_rate_reserves_entire_group(self):
        self.state={'instant_demo_ledger':{identity(ACCOUNT):{'groups':[dict(time=NOW-10,stamp=NOW-10,count=10,status='complete')],'exits':{},'last_flat':0}}}
        self.assertIn('limit',self.run_group())
        self.assertFalse(self.m.sent)
    def test_unknown_matching_magic_ticket_is_not_managed(self):
        self.run_group(1)
        self.m.positions.append(R(symbol="XAUUSDm",ticket=500,magic=MAGIC,comment=TAG,time=NOW-100))
        self.m.tick.time=NOW+91
        with self.assertRaises(RuntimeError):manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+91)
        self.assertEqual(len(self.m.sent),1)
    def test_timed_exit_only_owned_positions(self):
        self.run_group(2)
        self.m.positions.append(R(symbol="XAUUSDm",ticket=1,magic=0,comment='manual',time=NOW-100))
        self.m.tick.time=NOW+91
        manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+91)
        self.assertEqual([p.ticket for p in self.m.positions],[1])
        self.assertEqual(len(self.m.sent),4)
    def test_adaptive_buy_extends_only_while_progress_is_protected(self):
        from instant_cards import describe
        run(self.a,ACCOUNT,self.c,NOW-1,1,self.state,self.save,self.log,adaptive=True)
        p=self.m.positions[0]
        group=self.state['instant_demo_ledger'][identity(ACCOUNT)]['groups'][0]
        self.assertAlmostEqual(p.sl,1999.01,places=1)
        self.assertGreaterEqual(p.tp-p.price_open,1.5*(p.price_open-p.sl))
        cards=describe([group],[dict(symbol=p.symbol,ticket=p.ticket,source='Aurum Instant Scalp',
                               side='Buy',opened=NOW)],NOW+20)
        self.assertEqual(cards[p.symbol]['limit'],300)
        self.assertEqual([v['seconds'] for v in cards[p.symbol]['gates']],[90,150,210])
        target=p.tp
        for seconds,gain in [(50,.51),(90,.61),(149,.93),(150,.94),(209,1.13),(210,1.16),(299,1.24)]:
            self.m.tick.time=NOW+seconds
            self.m.tick.bid=p.price_open+gain
            self.m.tick.ask=self.m.tick.bid+.01
            old=p.sl
            manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+seconds)
            self.assertGreaterEqual(p.sl,old)
            self.assertEqual(p.tp,target)
            self.assertEqual(len(self.m.positions),1)
        self.m.tick.time=NOW+300
        manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+300)
        self.assertFalse(self.m.positions)
        self.assertEqual(group['timed_exits'][0]['reason'],'300s time limit')

    def test_adaptive_btc_sell_runner_retracement(self):
        a,c=self.btc()
        c.update(direction=-1,price=30000.,runner=True,runner_score=.8)
        run(a,ACCOUNT,c,NOW-1,1,self.state,self.save,self.log,adaptive=True)
        p=self.m.positions[0]
        self.assertGreaterEqual(p.price_open-p.tp,2*(p.sl-p.price_open))
        for seconds,gain in [(60,.8),(91,.91),(100,.61)]:
            self.m.btc_tick.time=NOW+seconds
            self.m.btc_tick.ask=p.price_open-gain
            self.m.btc_tick.bid=self.m.btc_tick.ask-.01
            old=p.sl
            manage(a,ACCOUNT,self.state,self.save,self.log,NOW+seconds)
            self.assertLessEqual(p.sl,old)
            self.assertEqual(len(self.m.positions),int(seconds<100))
        self.assertIn('pullback',self.state['instant_demo_ledger'][identity(ACCOUNT)]['groups'][0]['timed_exits'][0]['reason'])

    def test_adaptive_requires_existing_broker_lock_at_ninety(self):
        run(self.a,ACCOUNT,self.c,NOW-1,1,self.state,self.save,self.log,adaptive=True)
        self.m.tick.time=NOW+90
        self.m.tick.bid=2001.
        self.m.tick.ask=2001.01
        manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+90)
        self.assertFalse(self.m.positions)

    def test_adaptive_gates_and_spread(self):
        from instant_demo import adaptive_exit
        self.assertIsNone(adaptive_exit(89,-.2,-1,.01))
        self.assertIn('spread',adaptive_exit(93,.6,.2,.21))
        self.assertIn('gain',adaptive_exit(151,.7,.4,.01))
        self.assertIn('stop',adaptive_exit(211,1.2,.59,.01))

    def test_runner_only_extends_after_locked_profit(self):
        self.c.update(runner=True,runner_score=.78)
        self.run_group(1)
        p=self.m.positions[0]
        self.assertAlmostEqual(p.sl,1999.01,places=1)
        self.assertGreaterEqual(p.tp,2001.20)
        for seconds,price in [(50,2000.51),(95,2000.81),(120,2000.72)]:
            self.m.tick.time=NOW+seconds
            self.m.tick.bid=price
            self.m.tick.ask=price+.01
            old=p.sl
            manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+seconds)
            self.assertGreaterEqual(p.sl,old)
            self.assertGreater(p.sl,p.price_open)
            self.assertEqual(len(self.m.positions),1)
        self.m.tick.time=NOW+180
        manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+180)
        self.assertFalse(self.m.positions)

    def test_runner_without_protected_profit_times_out_normally(self):
        self.c.update(runner=True,runner_score=.8)
        self.run_group(1)
        self.m.tick.time=NOW+90
        manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW+90)
        self.assertFalse(self.m.positions)

    def test_low_score_preserves_standard_target(self):
        self.c.update(runner=True,runner_score=.4)
        self.run_group(1)
        self.assertLess(self.m.positions[0].tp,2000.5)

    def test_trailing_tightens_only_owned(self):
        self.run_group(1)
        old=self.m.positions[0].sl
        self.m.tick.bid=2000.30
        self.m.tick.ask=2000.31
        manage(self.a,ACCOUNT,self.state,self.save,self.log,NOW)
        self.assertGreater(self.m.positions[0].sl,old)
    def test_wrong_candidate_account(self):
        self.c['account']='different'
        self.assertIn('matching',self.run_group())
        self.assertFalse(self.m.sent)
    def btc(self):
        adapter=Adapter();adapter.mt5=self.m;adapter.symbol="BTCUSDm"
        candidate=dict(self.c,symbol="BTCUSDm",price=30000.01)
        return adapter,candidate
    def test_market_move_is_a_wait_without_submission(self):
        self.m.tick.bid=2000.2
        self.m.tick.ask=2000.21
        with self.assertRaises(EntryWait):self.run_group()
        self.assertFalse(self.m.sent)
        self.assertFalse(self.state["instant_demo_ledger"][identity(ACCOUNT)]["groups"])
    def test_preflight_price_off_is_wait_not_an_order_attempt(self):
        self.m.TRADE_RETCODE_PRICE_OFF=10021
        self.m.order_check=lambda req:R(retcode=10021)
        with self.assertRaises(EntryWait):self.run_group()
        self.assertFalse(self.m.sent)
    def test_wait_after_reservation_is_reconciled_without_submission(self):
        def move_after_reservation():
            self.m.tick.bid=2000.5
            self.m.tick.ask=2000.51
        self.save.side_effect=move_after_reservation
        with self.assertRaises(EntryWait):self.run_group()
        self.assertFalse(self.m.sent)
        g=self.state["instant_demo_ledger"][identity(ACCOUNT)]["groups"][0]
        self.assertEqual(g["status"],"complete")
        self.assertFalse(g["outstanding"])
        self.assertEqual((g["sent"],g["count"]),(0,3))
        self.assertEqual(budget(self.state["instant_demo_ledger"][identity(ACCOUNT)],NOW)[0],3)
    def test_partial_protected_group_on_market_move_does_not_retry(self):
        original=self.m.order_send
        def move_after_first(request):
            result=original(request)
            self.m.tick.bid=2000.5
            self.m.tick.ask=2000.51
            return result
        self.m.order_send=move_after_first
        self.assertIn("1/3 protected",self.run_group())
        self.assertEqual(len(self.m.sent),1)
        g=self.state["instant_demo_ledger"][identity(ACCOUNT)]["groups"][0]
        self.assertEqual(g["status"],"complete")
        self.assertTrue(g["outstanding"])
        self.assertEqual((g["sent"],len(g["tickets"]),g["count"]),(1,1,3))
        self.assertTrue(g["entry_wait"])
        self.assertIn("existing",self.run_group())
        self.assertEqual(len(self.m.sent),1)
    def test_btc_protected_group(self):
        a,c=self.btc()
        self.assertIn("BTCUSDm",run(a,ACCOUNT,c,NOW-1,3,self.state,self.save,self.log))
        self.assertTrue(all(p.symbol=="BTCUSDm" and p.sl<30000 and p.tp>30000.01 for p in self.m.positions))
        self.assertEqual(self.state["instant_demo_ledger"][identity(ACCOUNT)]["groups"][0]["symbol"],"BTCUSDm")
        self.assertIn("existing",self.run_group())
    def test_gold_blocks_btc_and_wrong_symbol_rejected(self):
        a,c=self.btc()
        self.assertIn("matching",run(a,ACCOUNT,self.c,NOW-1,3,self.state,self.save,self.log))
        self.run_group()
        self.assertIn("existing",run(a,ACCOUNT,c,NOW-1,3,self.state,self.save,self.log))
        self.assertEqual(len(self.m.sent),3)
    def test_shared_attempt_limit(self):
        a,c=self.btc()
        self.state={"instant_demo_ledger":{identity(ACCOUNT):{"groups":[dict(symbol="XAUUSDm",time=NOW-10,stamp=NOW-10,count=10,status="complete")],"exits":{},"last_flat":0}}}
        self.assertIn("limit",run(a,ACCOUNT,c,NOW-1,3,self.state,self.save,self.log))
        self.assertFalse(self.m.sent)
    def test_daily_attempt_limit_is_account_specific_without_reset(self):
        from instant_demo import configured_day_limit,validate_day_limit,MAX_DAY
        key=identity(ACCOUNT)
        groups=[dict(symbol="XAUUSDm" if i%2 else "BTCUSDm",time=NOW-120-i,
                     stamp=NOW-120-i,count=count,status="complete") for i,count in enumerate([10]*11+[9])]
        book=dict(groups=groups,exits={},last_flat=0)
        self.state={"instant_demo_ledger":{key:book}}
        self.assertEqual(budget(book,NOW),(0,119))
        self.assertIn("limit",self.run_group())
        self.assertFalse(self.m.sent)
        self.state["instant_demo_preferences"]={key:{"day_limit":150}}
        self.assertEqual(configured_day_limit(self.state,(456,"Other")),MAX_DAY)
        self.assertEqual(configured_day_limit(self.state,ACCOUNT),150)
        self.assertIn("3 individual",self.run_group())
        self.assertEqual(budget(book,NOW),(3,122))
        for limit in (0,1201,1.5,True,"150",None):
            with self.assertRaises(ValueError):validate_day_limit(limit)
    def test_btc_management_does_not_clear_gold(self):
        self.run_group(1)
        a,c=self.btc()
        manage(a,ACCOUNT,self.state,self.save,self.log,NOW)
        self.assertTrue(self.state["instant_demo_ledger"][identity(ACCOUNT)]["groups"][0]["outstanding"])
    def test_btc_timed_exit_only_btc(self):
        a,c=self.btc()
        run(a,ACCOUNT,c,NOW-1,1,self.state,self.save,self.log)
        self.m.positions.append(R(symbol="XAUUSDm",ticket=1,magic=0,comment="manual"))
        self.m.btc_tick.time=NOW+91
        manage(a,ACCOUNT,self.state,self.save,self.log,NOW+91)
        self.assertEqual([p.ticket for p in self.m.positions],[1])
        self.assertEqual(self.m.sent[-1]["symbol"],"BTCUSDm")
    def test_wrong_btc_contract_rejected(self):
        a,c=self.btc()
        self.m.btc_info.currency_base="XAU"
        with self.assertRaises(RuntimeError):run(a,ACCOUNT,c,NOW-1,3,self.state,self.save,self.log)
        self.assertFalse(self.m.sent)
if __name__=='__main__':unittest.main()
