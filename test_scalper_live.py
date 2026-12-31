"""Real-mode tests use in-memory MT5 doubles. No terminal connection."""
import unittest
from unittest.mock import patch, Mock
from types import SimpleNamespace
import server
import instant_demo
import test_instant_demo as instant
import test_demo_execution as scalp
from broker import MT5Broker, check_scalper


def swing_bars(stamp,price,minutes=1):
    period=minutes*60
    return [dict(time=int(stamp)//period*period-(16-i)*period,
                 low=price-(.65 if i==12 else .2),high=price+(.65 if i==12 else .2),close=price)
            for i in range(17)]


class LiveScalpers(unittest.TestCase):
    def setUp(self):
        self.state=dict(server.DEFAULT,live=False,armed=False,risk_percent=.25,daily_limit=1,
                        max_lots=.02,equity_drawdown_limit=5,equity_drawdown_disarm=True)
        ctx=patch.multiple(server,scalper_sessions={},real_session={},instant_demo_arm={},demo_arm={},
                           broker=None,state=self.state,write_state=Mock(),log=Mock(),NEWS_BLACKOUT_ENABLED=False)
        ctx.start()
        self.addCleanup(ctx.stop)

    def authorize(self,adapter,engine):
        server.broker=adapter
        a=adapter.status()
        pair=a['account'],a['server']
        ident=server.real_identity(a)
        server.scalper_sessions[engine]=ident
        arm=server.demo_arm if engine=='Scalp' else server.instant_demo_arm
        arm.update(real=ident,account=pair)
        return server.scoped_broker(engine,pair)

    def test_main_and_scalpers_share_receipts_and_block_overlapping_entries(self):
        from test_execution import FakeMT5
        main=object.__new__(MT5Broker)
        main.mt5=FakeMT5()
        main.symbol='XAUUSDm'
        main.real_authority=server.real_authority
        main.entry_gate=server.hub_gate
        pair=(123,'Exness-test')
        server.real_session.update(identity=server.real_identity(main.status()))
        self.state.update(armed=True,live=True,hub_receipts={})
        def send():
            return main.execute(1,1,.25,1,1,self.state['magic'],dry_run=False,expected_account=pair)
        send()
        scalp_adapter=self.authorize(main,'Scalp')
        instant_adapter=self.authorize(main,'Instant')
        m=main.mt5
        m.history_deals_get=lambda *args,**kw:[]
        self.assertIn('history',server.hub_wait(scalp_adapter,pair))
        self.assertIn('history',server.hub_wait(instant_adapter,pair))
        with self.assertRaisesRegex(RuntimeError,'history'):send()
        entry=SimpleNamespace(order=111,entry=0,magic=self.state['magic'],symbol=main.symbol,
                              position_id=44,ticket=222,type=0,volume=.01)
        closed=SimpleNamespace(entry=1,symbol=main.symbol,position_id=44,ticket=223,type=1,volume=.01)
        m.history_deals_get=lambda *args,**kw:[] if args else [entry] if 'ticket' in kw else [entry,closed]
        self.assertIsNone(server.hub_wait(scalp_adapter,pair))
        self.assertFalse(self.state['hub_receipts'])
        self.state['instant_demo_ledger']={'Exness-test:123':{'groups':[dict(status='complete',outstanding=True)]}}
        with self.assertRaisesRegex(RuntimeError,'Instant positions'):send()
        self.state['instant_demo_ledger'].clear()
        server.hub_gate(scalp_adapter,pair,scalp.MAGIC,'reserve')
        with self.assertRaisesRegex(RuntimeError,'Uncertain'):send()
        self.assertEqual(len(m.sent),1)
        self.assertTrue(server.demo_arm and server.instant_demo_arm and self.state['armed'])

    def test_main_and_scalp_keep_lots_and_targets_with_structural_stop(self):
        from broker import fixed_usd
        t=scalp.DemoChecks()
        self.addCleanup(t.doCleanups)
        t.setUp()
        m=t.m
        vars(m.account).update(trade_mode=2,balance=40,equity=40,currency='USD')
        policy=dict(lots=.01,batch=3,daily=4,adaptive_sl=True)
        self.state.update(fixed_usd_accounts={'Exness-test:123':policy},live=True,armed=True)
        t.state=self.state
        main=t.b
        main.usd_policy=lambda status:fixed_usd(self.state,status)
        main.real_authority=server.real_authority
        server.real_session.update(identity=server.real_identity(main.status()))
        m.copy_rates_from_pos=Mock(side_effect=lambda s,f,start,n:swing_bars(3651,100,f))
        t.plan.update(stop=96)
        for plan in (None,t.plan):
            order=main.execute(1,3,.25,1,1,self.state['magic'],dry_run=False,expected_account=t.account,plan=plan)
            self.assertLessEqual(order['stop_adjustment']['loss'],3.0000001)
            self.assertEqual(order['stop_adjustment']['minutes'],15 if plan else 60)
        t.b=self.authorize(main,'Scalp')
        t.attempt()
        self.assertEqual(len(m.sent),3)
        self.assertEqual(t.plan['stop'],96)
        for row in m.sent:
            self.assertEqual(row['volume'],.01)
            self.assertTrue(96<row['sl']<99.35)
        self.assertEqual(m.sent[-1]['tp'],102)

    @patch('time.time',return_value=instant.NOW)
    def test_structural_instant_batches(self,clock):
        for direction in (1,-1):
            ad=self.instant_adapter()
            m=ad.mt5
            vars(m.a).update(balance=40,equity=40)
            m.DEAL_TYPE_BUY,m.DEAL_TYPE_SELL=0,1
            m.history_deals_get=lambda *args,**kw:[] if args else m.deals
            m.TIMEFRAME_M1=1
            bars=swing_bars(instant.NOW,2000)
            m.copy_rates_from_pos=lambda *args:bars
            policy=dict(lots=.01,batch=3,daily=4,adaptive_sl=True)
            key=instant.identity(instant.ACCOUNT)
            self.state.update(fixed_usd_accounts={key:policy},instant_demo_ledger={})
            price=m.tick.ask if direction==1 else m.tick.bid
            c=dict(symbol=ad.symbol,account=key,stamp=instant.NOW,direction=direction,price=price,distance=2.)
            def send():
                return instant_demo.run(ad,instant.ACCOUNT,c,instant.NOW-1,2,self.state,Mock(),Mock(),
                                        now=instant.NOW,independent=True)
            field='low' if direction==1 else 'high'
            previous=bars[-1][field]
            bars[-1][field]=2000-direction
            with self.assertRaises(instant_demo.EntryWait):send()
            bars[-1][field]=previous
            self.assertFalse(m.sent)
            send()
            self.assertEqual(len(m.sent),2)
            group=self.state['instant_demo_ledger'][key]['groups'][0]
            change=group['stop_adjustment']
            self.assertGreater(change['initial_loss'],3)
            self.assertLessEqual(group['sized']['estimated_stop_loss'],3.0000001)
            self.assertGreater(group['sized']['estimated_stop_loss'],2.97)
            self.assertGreater(direction*(change['pivot']-change['adjusted']),.05)
            for row in m.sent:
                self.assertEqual(row['sl'],change['adjusted'])
                self.assertEqual(row['volume'],.01)
                self.assertAlmostEqual(row['tp'],instant_demo.price_round(price+direction*.78,m.info,direction==1))

    def test_stop_fit_fails_closed_and_never_tightens_a_fitting_stop(self):
        from broker import fit_batch_stop, NoStructuralStop, recheck_structure
        m=instant.Fake()
        m.TIMEFRAME_M1=1
        policy=dict(lots=.01,batch=3,daily=4,adaptive_sl=True)
        bars=swing_bars(instant.NOW,2000)
        m.copy_rates_from_pos=Mock(return_value=bars)
        def fit(stop=1998,**kw):
            return fit_batch_stop(m,'XAUUSDm',m.info,m.tick,1,stop,2000.3,policy,2,1,**kw)
        self.assertEqual(fit(1999.1),(1999.1,None))
        m.copy_rates_from_pos.assert_not_called()
        with self.assertRaises(NoStructuralStop):fit(boundary=1998.5)
        bars[-1]['time']-=60
        with self.assertRaises(NoStructuralStop):fit()
        bars[-1]['time']+=60
        _,details=fit()
        bars[-1]['low']=1999
        with self.assertRaises(NoStructuralStop):recheck_structure(m,'XAUUSDm',m.tick,1,details)
        policy['adaptive_sl']=False
        self.assertEqual(fit(),(1998,None))

    def test_fixed_usd_main_and_scalp(self):
        from broker import fixed_usd
        t=scalp.DemoChecks()
        self.addCleanup(t.doCleanups)
        t.setUp()
        m=t.m
        vars(m.account).update(trade_mode=2,balance=40,equity=40,currency='USD')
        policy=dict(lots=.01,batch=3,daily=4)
        self.state.update(fixed_usd_accounts={'Exness-test:123':policy},live=True,armed=True)
        t.state=self.state
        main=t.b
        main.usd_policy=lambda status:fixed_usd(self.state,status)
        main.real_authority=server.real_authority
        server.real_session.update(identity=server.real_identity(main.status()))
        def send():
            return main.execute(1,1,.25,1,1,self.state['magic'],dry_run=False,expected_account=t.account)
        send()
        self.assertEqual(m.sent[0]['volume'],.01)
        t.b=self.authorize(main,'Scalp')
        t.attempt()
        self.assertEqual(m.sent[1]['volume'],.01)
        policy.update(lots=.015)
        with self.assertRaisesRegex(RuntimeError,'step'):send()
        policy.update(lots=.01,batch=.50)
        with self.assertRaisesRegex(RuntimeError,'stop risk'):send()
        policy.update(batch=3)
        main.day_net=lambda:-3.75
        with self.assertRaisesRegex(RuntimeError,'stop risk'):send()
        self.assertEqual(len(m.sent),2)

    @patch('time.time',return_value=instant.NOW)
    def test_fixed_instant_batch_budget(self,clock):
        ad=self.instant_adapter()
        m=ad.mt5
        vars(m.a).update(balance=40,equity=40)
        m.DEAL_TYPE_BUY=0
        m.DEAL_TYPE_SELL=1
        m.history_deals_get=lambda *args,**kw:[] if args else m.deals
        policy=dict(lots=.01,batch=3,daily=4)
        self.state.update(fixed_usd_accounts={instant.identity(instant.ACCOUNT):policy})
        self.group(ad)
        self.assertEqual([r['volume'] for r in m.sent],[.01,.01])

    def test_exact_volume_or_skip(self):
        inputs=dict(minimum=.01,step=.01,maximum=1.,equity=40,balance=40,currency='USD',
                    account_daily_limit=1,realized=0,loss_per_lot=111)
        policy=dict(lots=.01,batch=3,daily=4)
        def preview():
            return instant_demo.size_result(inputs,2,policy=policy,auto_reduce=True)
        self.assertAlmostEqual(preview()['estimated_stop_loss'],2.22)
        self.assertEqual(preview()['approved_count'],2)
        for lots in (.02,.015,.001):
            policy['lots']=lots
            self.assertEqual(preview()['volume'],0)
        policy['lots']=.01
        inputs['reserved_risk']=2
        self.assertEqual(preview()['approved_count'],0)
        inputs.update(reserved_risk=0,equity=38)
        self.assertEqual(preview()['volume'],0)
        inputs.update(equity=40,realized=-2)
        self.assertEqual(preview()['volume'],0)

    def test_scalp_submission_and_scope(self):
        t=scalp.DemoChecks()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.m.account.trade_mode=2
        t.state=self.state
        t.b=self.authorize(t.b,'Scalp')
        self.assertFalse(server.real_authority(t.b.status(),True))
        with self.assertRaises(RuntimeError):instant_demo.guard(t.b,t.account)
        t.attempt()
        self.assertEqual(len(t.m.sent),1)
        self.assertEqual(t.m.sent[0]['comment'],'Aurum scalp live')
        server.demo_arm.clear()
        self.assertTrue(check_scalper(t.b,t.account))
        with self.assertRaises(RuntimeError):check_scalper(t.b,t.account,True)
        server.verify_scalper_sessions({})
        with self.assertRaises(RuntimeError):check_scalper(t.b,t.account)

    def instant_adapter(self):
        adapter=object.__new__(MT5Broker)
        adapter.symbol='XAUUSDm'
        m=adapter.mt5=instant.Fake()
        m.ACCOUNT_TRADE_MODE_REAL=2
        m.symbol_select=lambda *args:True
        m.terminal_info=lambda:SimpleNamespace(connected=True,trade_allowed=True,tradeapi_disabled=False)
        vars(m.a).update(currency='USD',trade_mode=2,trade_allowed=True,trade_expert=True)
        return self.authorize(adapter,'Instant').for_symbol(adapter.symbol)

    def group(self,adapter,save=None,**kw):
        c=dict(symbol=adapter.symbol,account=instant.identity(instant.ACCOUNT),stamp=instant.NOW,
               direction=1,price=2000.01,distance=1.)
        return instant_demo.run(adapter,instant.ACCOUNT,c,instant.NOW-1,2,self.state,
                                save or Mock(),Mock(),now=instant.NOW,independent=True,**kw)

    @patch('time.time',return_value=instant.NOW)
    def test_instant_session_only_and_risk(self,clock):
        ad=self.instant_adapter()
        with self.assertRaises(RuntimeError):self.group(ad,demo_budget=3)
        with self.assertRaises(RuntimeError):self.group(ad,group_risk_percent=.5)
        self.assertFalse(ad.mt5.sent)
        self.group(ad)
        self.assertEqual(len(ad.mt5.sent),2)
        self.assertTrue(all(0<x['volume']<=.02 and 0<x['sl']<x['price']<x['tp'] for x in ad.mt5.sent))
        server.instant_demo_arm.clear()
        instant_demo.guard(ad,instant.ACCOUNT)
        with self.assertRaises(RuntimeError):instant_demo.guard(ad,instant.ACCOUNT,True)
        with self.assertRaises(RuntimeError):instant_demo.guard(server.broker,instant.ACCOUNT)

    @patch('time.time',return_value=instant.NOW)
    def test_switch_or_lost_permission_before_send(self,clock):
        for field,value in [('currency','EUR'),('trade_mode',0),('login',234),('trade_expert',False)]:
            self.state.pop('instant_demo_ledger',None)
            ad=self.instant_adapter()
            with self.assertRaises(RuntimeError):
                self.group(ad,lambda:setattr(ad.mt5.a,field,value))
            self.assertFalse(ad.mt5.sent)
