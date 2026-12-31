"""Real-mode tests use in-memory MT5 doubles. No terminal connection."""
import unittest
from unittest.mock import patch, Mock
from types import SimpleNamespace
import server
import instant_demo
import test_instant_demo as instant
import test_demo_execution as scalp
from broker import MT5Broker, check_scalper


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
