"""Verify install resources are served while account data remains authenticated."""
import json
import threading
import unittest
from unittest.mock import patch,Mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from http.server import ThreadingHTTPServer
import server


class WebAppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.token=server.TOKEN
        server.TOKEN='test-token-for-local-http-check'
        cls.http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        cls.thread=threading.Thread(target=cls.http.serve_forever,daemon=True)
        cls.thread.start()
        cls.url='http://127.0.0.1:'+str(cls.http.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()
        cls.thread.join()
        server.TOKEN=cls.token

    @patch.object(server,'premium',return_value=True)
    def test_live_scalpers_require_independent_fresh_review(self,paid):
        import time
        headers={'X-Admin-Token':server.TOKEN,'Content-Type':'application/json','Origin':self.url}
        def post(route,**body):
            with urlopen(Request(self.url+'/api/'+route,json.dumps(body).encode(),headers)) as resp:
                return json.load(resp)
        a=dict(account=42,server='Live',currency='USD',account_type='real',is_demo=False,
               connected=True,trade_allowed=True)
        snapshot=dict(connection='connected',account=a,bars=100,main_checked_at=time.monotonic())
        state=dict(server.DEFAULT,live=False,armed=False)
        key='Live:42'
        review=['USD']+[state[k] for k in server.SCALPER_LIMITS]
        observer=Mock()
        observer.read.return_value={}
        with patch.multiple(server,state=state,snapshot=snapshot,broker=Mock(),instant_observer=observer,
                scalp_access=Mock(return_value=dict(enabled=True,account=key)),instant_demo_arm={},
                instant_demo_status={},demo_arm={},scalper_sessions={},real_session={},member_lease={},log=Mock(),write_state=Mock(),
                signal_journal=Mock(),training_status={'status':'completed'},restart_required=False):
            plan=dict(account=key,variant='daily')
            with self.assertRaises(HTTPError):post('scalp-demo',**plan)
            plan.update(confirm='REAL Scalp',real_review=review)
            def arm_main():
                post('settings',live=True,expected_main=['Live',42,'real',False])
                post('settings',armed=True,expected_main=['Live',42,'real',True],real_review=review)
            arm_main()
            with patch.dict(server.real_session,identity=('Other',42,'real','USD')):
                with self.assertRaises(HTTPError):post('scalp-demo',**plan)
            post('scalp-demo',**plan)
            self.assertEqual(set(server.scalper_sessions),{'Scalp'})
            batch=dict(account=key,count=2,batches=dict(XAUUSDm=5,BTCUSDm=10),armed=True,real_review=review)
            for confirm in ('DEMO','REAL Scalp'):
                with self.assertRaises(HTTPError):post('instant-demo',confirm=confirm,**batch)
            batch.update(confirm='REAL Instant')
            with self.assertRaises(HTTPError):post('instant-demo',demo_budget=3,confirm_budget='DEMO-3',**batch)
            snapshot['main_checked_at']-=30
            with self.assertRaises(HTTPError):post('instant-demo',**batch)
            snapshot['main_checked_at']=time.monotonic()
            self.assertTrue(post('instant-demo',**batch)['armed'])
            self.assertNotIn('instant_demo_resume',state)
            self.assertTrue(server.real_authority(a,True))
            self.assertIsNone(server.instant_conflict())
            post('hub-main',armed=False)
            self.assertFalse(state['live'])
            self.assertTrue(server.demo_arm and server.instant_demo_arm)
            with patch.dict(server.demo_arm,real=None):
                with self.assertRaises(HTTPError):arm_main()
            arm_main()
            self.assertTrue(server.real_authority(a,True))
            for engine in ('Scalp','Instant'):
                self.assertTrue(server.scoped_broker(engine,(42,'Live')).real_authority(a,True))
            post('instant-demo',armed=False)
            self.assertTrue(server.real_authority(a,True))
            self.assertTrue(server.demo_arm)
            self.assertFalse(server.instant_demo_arm)
            post('instant-manage',account=key,confirm='REAL Instant',real_review=review)
            self.assertFalse(server.instant_demo_arm)
            server.verify_scalper_sessions(dict(a,account=99))
            self.assertFalse(server.scalper_sessions or server.demo_arm)

    def test_fixed_usd_profile_is_account_bound_and_reviewed(self):
        import time
        headers={'X-Admin-Token':server.TOKEN,'Content-Type':'application/json','Origin':self.url}
        def save(profile,key='Live:42'):
            body=dict(fixed_usd=profile,usd_account=key)
            with urlopen(Request(self.url+'/api/settings',json.dumps(body).encode(),headers)) as r:
                return json.load(r)
        a=dict(account=42,server='Live',currency='USD',account_type='real',connected=True,trade_allowed=True)
        snapshot=dict(connection='connected',account=a,main_checked_at=time.monotonic(),bars=100)
        state=dict(server.DEFAULT,live=True,armed=False)
        p=dict(lots=.01,batch=3,daily=4,adaptive_sl=True)
        with patch.multiple(server,state=state,snapshot=snapshot,instant_demo_arm={},demo_arm={},
                log=Mock(),write_state=Mock(),scalper_sessions={}):
            with self.assertRaises(HTTPError):save(p,'Live:43')
            for bad in (dict(daily=0),dict(batch=5),dict(lots=True),dict(batch=1.005),dict(adaptive_sl=1)):
                with self.assertRaises(HTTPError):save(p|bad)
            save(p)
            self.assertEqual(server.fixed_usd(state,a),p)
            self.assertIsNone(server.fixed_usd(state,dict(a,server='Other')))
            self.assertIsNone(server.fixed_usd(state,dict(a,account_type='demo')))
            old=['USD']+[state[k] for k in server.SCALPER_LIMITS]
            body=dict(armed=True,expected_main=['Live',42,'real',True],real_review=old)
            with self.assertRaises(ValueError):server.validate_main_request(body,state,a,0)
            body['real_review']=old+[dict(p,adaptive_sl=False)]
            with self.assertRaises(ValueError):server.validate_main_request(body,state,a,0)
            body['real_review']=old+[p]
            server.validate_main_request(body,state,a,0)
            with patch.dict(server.instant_demo_arm,account=(42,'Live')):
                with self.assertRaises(HTTPError):save(None)
            with patch.object(server,'write_state',side_effect=OSError('Disk unavailable')):
                with self.assertRaises(HTTPError):save(None)
            self.assertEqual(server.fixed_usd(state,a),p)
            save(None)
            self.assertIsNone(server.fixed_usd(state,a))

    def test_size_preview_worker_read_only_and_expiry(self):
        from test_instant_demo import Adapter,ACCOUNT,NOW
        adapter=Adapter()
        adapter.for_symbol=lambda s:adapter
        observer=Mock()
        observer.read.return_value={'markets':{'XAUUSDm':{'size_sample':dict(account=server.instant_demo.identity(ACCOUNT),direction=1,distance=1,stamp=NOW)}}}
        options=dict(count=5,max_lot=.05,group_lots=.25,sizing='fixed')
        with patch.multiple(server,broker=adapter,instant_observer=observer,state=dict(server.DEFAULT),size_interest={},size_cache={}),patch('time.time',return_value=NOW) as clock:
            self.assertIsNone(server.size_preview(ACCOUNT,options)['XAUUSDm']['volume'])
            server.update_size_cache(ACCOUNT)
            self.assertEqual(server.size_preview(ACCOUNT,options)['XAUUSDm']['volume'],.05)
            self.assertIsNone(server.size_preview(ACCOUNT,options)['BTCUSDm']['volume'])
            self.assertIsNone(server.size_preview((124,'Other'),options)['XAUUSDm']['volume'])
            # The same fresh broker cache supports a draft risk change without writing or trading.
            risk_options=dict(count=10,max_lot=.1,group_lots=.1,sizing='fixed',auto_group=True)
            server.state['enforce_percent_risk']=True
            base=server.size_preview(ACCOUNT,risk_options)['XAUUSDm']
            higher=server.size_preview(ACCOUNT,dict(risk_options,group_risk_percent=.5))['XAUUSDm']
            self.assertLess(base['volume'],higher['volume'])
            self.assertEqual(higher['volume'],.1)
            self.assertEqual(higher['requested_total'],1.)
            self.assertEqual(higher['group_cap'],1.)
            server.state['daily_limit']=.05
            limited=server.size_preview(ACCOUNT,dict(risk_options,group_risk_percent=.5))['XAUUSDm']
            self.assertLess(limited['volume'],higher['volume'])
            self.assertEqual(limited['effective_daily_risk_percent'],.05)
            clock.return_value=NOW+5
            self.assertIsNone(server.size_preview(ACCOUNT,options)['XAUUSDm']['volume'])
            self.assertFalse(adapter.mt5.sent)

    @patch.object(server,'premium',return_value=True)
    def test_hub_three_demo_arms_and_independent_stops(self,paid_access):
        pair=(42,'Demo')
        a=dict(account=42,server='Demo',is_demo=True,connected=True,trade_allowed=True)
        state=dict(server.DEFAULT)
        headers={'X-Admin-Token':server.TOKEN,'Content-Type':'application/json','Origin':self.url}
        def post(path,**body):
            req=Request(self.url+'/api/'+path,json.dumps(body).encode(),headers)
            with urlopen(req) as resp:return json.load(resp)
        observer=Mock()
        observer.read.return_value={}
        body=dict(account='Demo:42',armed=True,confirm='DEMO')
        with patch.multiple(server,state=state,snapshot=dict(connection='connected',account=a,bars=100),
                broker=Mock(),instant_observer=observer,instant_demo_arm={},instant_demo_status={},demo_arm={},
                member_lease={},training_status={'status':'completed'},restart_required=False), patch.object(server,'write_state'), patch.object(server,'log'), patch.object(server,'scalp_access',return_value=dict(enabled=True,account='Demo:42')):
            a['is_demo']=False
            with self.assertRaises(HTTPError):post('hub-main',**body)
            a['is_demo']=True
            post('hub-main',**body)
            post('member-permit',account='Demo:42')
            self.assertEqual(post('member-control',account='Demo:42',main=True,scalp=True,premium=True),dict(main=False,scalp=True))
            post('scalp-demo',account='Demo:42',variant='daily')
            with self.assertRaises(HTTPError):
                post('instant-demo',batches=dict(XAUUSDm=1,BTCUSDm=1),count=3,adaptive='false',**body)
            for extra in [dict(zones='yes'),dict(zones=True,adaptive=True),dict(zones=True,profile='superficial')]:
                with self.assertRaises(HTTPError):
                    post('instant-demo',batches=dict(XAUUSDm=1,BTCUSDm=1),count=3,**extra,**body)
            post('instant-demo',batches=dict(XAUUSDm=1,BTCUSDm=1),count=3,zones=True,**body)
            self.assertTrue(server.instant_status()['zones'])
            post('instant-demo',armed=False)
            post('instant-demo',batches=dict(XAUUSDm=1,BTCUSDm=1),count=3,adaptive=True,**body)
            self.assertFalse(server.instant_status()['zones'])
            self.assertTrue(server.instant_status()['adaptive'])
            with urlopen(Request(self.url+'/api/engine-hub',headers=headers)) as resp:hub=json.load(resp)
            self.assertTrue(hub['main_demo'] and hub['instant']['armed'] and hub['scalp'])
            self.assertEqual(hub['daily'],.5)
            pause=dict(account='Demo:42',symbol='BTCUSDm',token=hub['instant']['batch_markets']['BTCUSDm']['token'])
            lanes=post('instant-pause-market',**pause)['batch_markets']
            self.assertEqual(lanes['BTCUSDm']['remaining'],0)
            self.assertEqual(lanes['XAUUSDm']['remaining'],1)
            self.assertTrue(state['armed'] and server.demo_arm)
            with self.assertRaises(HTTPError):post('instant-pause-market',**pause)
            lanes=post('instant-next-batch',account='Demo:42',approval=lanes['BTCUSDm']['id'],confirm='DEMO',batches=5)['batch_markets']
            self.assertEqual(lanes['BTCUSDm']['remaining'],5)
            self.assertEqual(lanes['XAUUSDm']['remaining'],1)
            post('instant-demo',armed=False)
            self.assertTrue(state['armed'] and state['live'] and server.demo_arm)
            self.assertFalse(server.instant_demo_arm)
            post('instant-settings',account='Demo:42',count=10,max_lot=.1,sizing='fixed',auto_group=True,
                 group_lots=.1,group_risk_percent=.25,daily_risk_percent=.75)
            post('instant-demo',batches=dict(XAUUSDm=1,BTCUSDm=1),count=10,max_lot=.1,sizing='fixed',auto_group=True,group_lots=1,**body)
            with urlopen(Request(self.url+'/api/engine-hub',headers=headers)) as resp:hub=json.load(resp)
            self.assertFalse(hub['instant']['adaptive'])
            self.assertEqual(hub['daily'],.75)
            self.assertEqual(hub['instant']['group_risk_percent'],.25)
            self.assertEqual(hub['instant']['group_lots'],1.)
            self.assertEqual(server.hub_gate(Mock(),pair,526041,'limit',1),.75)
            post('hub-main',armed=False)
            self.assertFalse(state['armed'])
            self.assertTrue(server.demo_arm and server.instant_demo_arm)
            post('scalp-demo',variant=None)
            self.assertTrue(server.instant_demo_arm)
            post('settings',armed=False)
            self.assertFalse(server.instant_demo_arm)

    @patch.object(server,'premium',return_value=True)
    def test_next_batch_endpoint_requires_local_origin_and_matching_single_use_approval(self,paid):
        account=dict(account=42,server='Demo',is_demo=True,connected=True,trade_allowed=True)
        group=dict(symbol='BTCUSDm',stamp=1,time=1,count=3,sent=3,status='complete',outstanding=False,receipts=[])
        state=dict(server.DEFAULT,instant_demo_ledger={'Demo:42':dict(groups=[group])})
        arm=dict(account=(42,'Demo'),at=0,count=3,permissions=dict(XAUUSDm=dict(remaining=1,at=0),BTCUSDm=dict(id='consent',remaining=0,at=0,stamp=1)))
        headers={'X-Admin-Token':server.TOKEN,'Content-Type':'application/json','Origin':self.url}
        body=dict(account='Demo:42',approval='consent',confirm='DEMO')
        def post(data=body,extra=None):
            request=Request(self.url+'/api/instant-next-batch',json.dumps(data).encode(),{**headers,**(extra or {})})
            with urlopen(request) as response:return json.load(response)
        with patch.multiple(server,state=state,snapshot=dict(connection='connected',account=account),
                 instant_demo_arm=arm,instant_demo_status={},demo_arm={},training_status={'status':'completed'},
                 signal_journal=Mock(),restart_required=False,write_state=Mock(),log=Mock()):
            with self.assertRaises(HTTPError) as error:post(extra={'X-Forwarded-For':'192.0.2.1'})
            self.assertEqual(error.exception.code,403)
            with self.assertRaises(HTTPError):post(dict(body,account='Demo:999'))
            group['outstanding']=True
            with self.assertRaises(HTTPError):post()
            group['outstanding']=False
            self.assertTrue(post()['armed'])
            self.assertEqual(arm['permissions']['BTCUSDm']['remaining'],1)
            with self.assertRaises(HTTPError):post()

    def test_hub_pattern_order_gate_propagates_and_rechecks_demo(self):
        from test_execution import FakeMT5
        from broker import MT5Broker
        pair=(123,'Exness-test')
        mt=FakeMT5()
        mt.ACCOUNT_TRADE_MODE_DEMO=0
        mt.account.trade_mode=0
        parent=object.__new__(MT5Broker)
        parent.mt5=mt
        parent.entry_gate=server.hub_gate
        adapter=parent.for_symbol('XAUUSDm')
        state=dict(server.DEFAULT,armed=True,live=True,hub_demo='Exness-test:123')
        def submit():
            return adapter.execute(1,1,.25,1,1,526041,dry_run=False,expected_account=pair)
        with patch.multiple(server,state=state,instant_demo_arm={'account':pair},demo_arm={}),patch.object(server,'write_state'):
            mt.account.trade_mode=2
            with self.assertRaisesRegex(RuntimeError,'no real-money approval'):submit()
            self.assertFalse(mt.sent)
            mt.account.trade_mode=0
            mt.history_deals_get=lambda *args,**kwargs:[]
            submit()
            self.assertEqual(len(mt.sent),1)
            with self.assertRaisesRegex(RuntimeError,'appear in history'):submit()
            self.assertEqual(len(mt.sent),1)

    def test_hub_allows_manual_pending_but_keeps_unresolved_receipt(self):
        from types import SimpleNamespace as Row
        pair=(42,'Demo')
        adapter=Mock()
        adapter.symbol='BTCUSDm'
        adapter.mt5.ACCOUNT_TRADE_MODE_DEMO=0
        adapter.mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING=2
        adapter.mt5.account_info.return_value=Row(login=42,server='Demo',trade_mode=0,margin_mode=2)
        order=Row(symbol='BTCUSDm',ticket=987654,magic=0,type=2,reason=0,state=1,position_id=0,position_by_id=0)
        adapter.mt5.positions_get.return_value=[]
        adapter.mt5.orders_get.return_value=[order]
        with patch.multiple(server,state=dict(server.DEFAULT,hub_demo='Demo:42'),instant_demo_arm={'account':pair}),patch.object(server,'write_state'):
            self.assertIsNone(server.hub_wait(adapter,pair))
            order.reason=3
            self.assertIn('1 pending',server.hub_wait(adapter,pair))
            order.reason=0
            server.hub_gate(adapter,pair,526041,'reserve')
            self.assertIn('Uncertain',server.hub_wait(adapter,pair))
            server.hub_gate(adapter,pair,526041,'received',Row(order=123))
            entry=Row(order=123,entry=0,magic=526041,symbol='BTCUSDm',position_id=44,ticket=1,type=0,volume=.01)
            exit_row=Row(entry=1,symbol='BTCUSDm',position_id=44,ticket=2,type=1,volume=.01)
            adapter.mt5.history_deals_get.side_effect=lambda **kw:[entry] if 'ticket' in kw else [entry,exit_row]
            self.assertIsNone(server.hub_wait(adapter,pair))
            self.assertFalse(server.state['hub_receipts'])
            adapter.mt5.order_send.assert_not_called()

    def test_hub_blocks_other_market_and_uncertain_receipt(self):
        from types import SimpleNamespace as Row
        adapter=Mock()
        pair=(42,'Demo')
        adapter.symbol='BTCUSDm'
        adapter.mt5.positions_get.return_value=[Row(symbol='XAUUSDm')]
        adapter.mt5.orders_get.return_value=[]
        with patch.multiple(server,state=dict(server.DEFAULT,hub_demo='Demo:42'),instant_demo_arm={'account':pair}),patch.object(server,'write_state'):
            with self.assertRaisesRegex(RuntimeError,'exposure'):
                server.hub_gate(adapter,pair,526041,'reserve')
            adapter.mt5.positions_get.return_value=[]
            server.hub_gate(adapter,pair,526041,'reserve')
            self.assertIn('Uncertain',server.hub_wait(adapter,pair))
            server.hub_gate(adapter,pair,526041,'received',Row(order=123))
            adapter.mt5.history_deals_get.return_value=[]
            self.assertIn('history',server.hub_wait(adapter,pair))
            entry=Row(order=123,entry=0,magic=526041,symbol='BTCUSDm',position_id=44,ticket=1,type=0,volume=.01)
            exit_row=Row(entry=1,symbol='BTCUSDm',position_id=44,ticket=2,type=1,volume=.01)
            adapter.mt5.history_deals_get.side_effect=lambda **kw:[entry] if 'ticket' in kw else [entry,exit_row]
            self.assertIsNone(server.hub_wait(adapter,pair))
            self.assertFalse(server.state['hub_receipts'])
            self.assertEqual(server.hub_gate(adapter,pair,526041,'limit',1),.5)
            adapter.mt5.order_send.assert_not_called()

    def test_disarm_clears_live_flag_and_allows_paired_paper_control(self):
        account=dict(server='Demo',account=42,connected=True)
        state=dict(server.DEFAULT,armed=True,live=True,member_permit=None)
        snapshot=dict(connection='connected',account=account)
        headers={'X-Admin-Token':server.TOKEN,'Content-Type':'application/json'}
        def post(path,body):
            request=Request(self.url+'/api/'+path,json.dumps(body).encode(),headers)
            with urlopen(request) as response:
                return json.load(response)
        permit={'account':'Demo:42'}
        with patch.multiple(server,state=state,snapshot=snapshot,member_lease={},
                            training_status={'status':'completed'}), patch.object(server,'write_state'), patch.object(server,'log'):
            with self.assertRaises(HTTPError):
                post('member-permit',permit)
            result=post('settings',{'armed':False})['settings']
            self.assertFalse(result['armed'])
            self.assertFalse(result['live'])
            self.assertTrue(post('member-permit',permit)['ok'])
            control=post('member-control',{**permit,'premium':True,'main':True,'scalp':True})
            self.assertEqual(control,{'main':True,'scalp':True})
            self.assertFalse(state['live'])

    @patch.object(server,'premium',return_value=True)
    def test_instant_modes_disable_paper_entries_and_report_broker_attempts(self,paid_access):
        observer=Mock()
        observer.read.return_value={'enabled':False,'model':'Research','markets':{'XAUUSDm':{'decision':'Wait'},'BTCUSDm':{'decision':'Wait'}}}
        observer.control.return_value={'enabled':False}
        account=dict(server='Demo',account=42,connected=True)
        now=__import__('time').time()
        state=dict(server.DEFAULT,instant_demo_ledger={'Demo:42':{'groups':[
            dict(time=now-1,count=1,sent=1,status='complete'),
            dict(time=now,count=3,sent=2,status='reserved',symbol='BTCUSDm')]}})
        headers={'X-Admin-Token':server.TOKEN,'Content-Type':'application/json'}
        def post(body):
            request=Request(self.url+'/api/instant-scalp',json.dumps(body).encode(),headers)
            with urlopen(request) as response:return json.load(response)
        with patch.multiple(server,instant_observer=observer,state=state,
                            snapshot=dict(connection='connected',account=account)):
            request=Request(self.url+'/api/instant-scalp',headers=headers)
            with urlopen(request) as response:report=json.load(response)
            self.assertFalse(report['live']['available'])
            self.assertIsNone(report['demo']['open'])
            self.assertEqual(report['demo']['budget']['positions_minute'],4)
            self.assertEqual(set(report['markets']),{'XAUUSDm','BTCUSDm'})
            self.assertEqual(report['demo']['recent'][0]['symbol'],'BTCUSDm')
            self.assertEqual(report['demo']['recent'][1]['symbol'],'XAUUSDm')
            self.assertEqual(report['demo']['recent'][0]['sent'],2)
            with self.assertRaises(HTTPError) as error:post({'enabled':True,'count':3})
            self.assertEqual(error.exception.code,400)
            observer.control.assert_not_called()
            post({'enabled':False,'count':3})
            observer.control.assert_called_once_with(False,3)
    @patch.object(server,'premium',return_value=True)
    def test_receipt_wait_retains_existing_arm_and_blocks_new_entries(self,paid_access):
        account=(42,'Demo')
        receipt=dict(time=1,accepted_at=1,confirmed=False)
        group=dict(symbol='BTCUSDm',time=1,stamp=1,count=3,sent=1,status='awaiting_confirmation',outstanding=True,tickets=[],receipts=[receipt])
        state=dict(server.DEFAULT,instant_demo_ledger={'Demo:42':dict(groups=[group],exits={},last_flat=0)})
        arm=dict(permissions=server.market_permissions(dict(XAUUSDm=1,BTCUSDm=1),1),account=account,count=3,at=1)
        observer=Mock()
        observer.read.return_value={}
        with patch.multiple(server,state=state,instant_demo_arm=arm,instant_demo_status={},legacy_recovery={},
                            broker=Mock(),demo_arm={},member_lease={},instant_observer=observer,training_status={'status':'completed'},restart_required=False), patch.object(server,'write_state'), patch.object(server,'log'), patch.object(server.instant_demo,'manage',return_value=0), patch.object(server.instant_demo,'guard'), patch.object(server,'choose_candidate',return_value=None) as choose, patch.object(server.instant_demo,'run') as run:
            server.process_instant(account)
            self.assertTrue(server.instant_demo_arm)
            self.assertIn('temporarily held',server.instant_demo_status['message'])
            choose.assert_not_called()
            run.assert_not_called()
            group.update(status='complete',outstanding=False)
            receipt['confirmed']=True
            server.process_instant(account)
            self.assertTrue(server.instant_demo_arm)
            self.assertEqual(choose.call_count,2)
            run.assert_not_called()

    def test_disarmed_worker_reports_receipt_recovered_without_rearming(self):
        account=(42,'Demo')
        group=dict(symbol='BTCUSDm',time=1,stamp=1,count=3,sent=1,status='awaiting_confirmation',outstanding=True,tickets=[],receipts=[dict(confirmed=False)])
        state=dict(server.DEFAULT,instant_demo_ledger={'Demo:42':dict(groups=[group],exits={},last_flat=0)})
        def reconcile(*args,**kwargs):
            group.update(status='complete',outstanding=False)
            group['receipts'][0]['confirmed']=True
            return 0
        with patch.multiple(server,state=state,instant_demo_arm={},instant_demo_status={},legacy_recovery={},
                            broker=Mock(),demo_arm={},member_lease={},training_status={'status':'completed'},restart_required=False), patch.object(server.instant_demo,'manage',side_effect=reconcile), patch.object(server.instant_demo,'run') as run:
            server.process_instant(account)
            self.assertFalse(server.instant_demo_arm)
            self.assertIn('receipt verified',server.instant_demo_status['message'])
            run.assert_not_called()

    def test_legacy_worker_recovers_without_arming(self):
        account=(42,'Demo')
        group=dict(symbol='BTCUSDm',time=1,stamp=1,count=3,sent=1,status='reserved',outstanding=True,tickets=[])
        state=dict(server.DEFAULT,instant_demo_ledger={'Demo:42':dict(groups=[group],exits={},last_flat=0)})
        def recover(*args,**kwargs):
            group.update(status='complete',outstanding=False)
            return 1
        with patch.multiple(server,state=state,instant_demo_arm={},instant_demo_status={},legacy_recovery={},
                            broker=Mock(),demo_arm={},member_lease={},training_status={'status':'completed'},restart_required=False), patch.object(server,'write_state'), patch.object(server,'log'), patch.object(server.instant_demo,'reconcile_legacy_history',side_effect=recover):
            server.process_instant(account)
            self.assertEqual(group['status'],'complete')
            self.assertFalse(server.instant_demo_arm)
            self.assertIn('Arm Demo to resume',server.instant_demo_status['message'])
            self.assertEqual(server.legacy_recovery['Demo:42']['status'],'complete')

    @patch.object(server,'premium',return_value=True)
    def test_instant_arm_allows_main_paper_not_broker_controls(self,paid_access):
        account=dict(server='Demo',account=42,connected=True,trade_allowed=True,is_demo=True)
        state=dict(server.DEFAULT,armed=True,live=False)
        observer=Mock()
        observer.read.return_value={'enabled':False}
        headers={'X-Admin-Token':server.TOKEN,'Content-Type':'application/json','Origin':self.url}
        body=dict(armed=True,batches=dict(XAUUSDm=1,BTCUSDm=1),count=3,confirm='DEMO',account='Demo:42',max_lot=.02)
        def post(route,body):
            req=Request(self.url+'/api/'+route,json.dumps(body).encode(),headers)
            with urlopen(req) as response:return json.load(response)
        with patch.multiple(server,state=state,snapshot=dict(connection='connected',account=account,bars=10),
                            broker=Mock(),instant_observer=observer,instant_demo_arm={},instant_demo_status={},
                            demo_arm={},training_status={'status':'completed'},restart_required=False), patch.object(server,'write_state'), patch.object(server,'log'):
            state['instant_demo_ledger']={'Demo:42':dict(groups=[dict(status='awaiting_confirmation',receipts=[],time=1,count=1,sent=1)])}
            with self.assertRaises(HTTPError) as error:post('instant-demo',body)
            self.assertIn('still unresolved',error.exception.read().decode())
            self.assertFalse(server.instant_demo_arm)
            self.assertTrue(server.instant_status()['receipt_blocked'])
            state.pop('instant_demo_ledger')
            self.assertTrue(post('instant-demo',body)['armed'])
            self.assertEqual(server.instant_demo_arm['profile'],'standard')
            self.assertEqual(server.instant_demo_arm['max_lot'],.02)
            self.assertEqual(server.instant_status()['max_lot'],.02)
            self.assertEqual(server.instant_status()['group_lots'],.1)
            post('instant-demo',{'armed':False})
            post('instant-demo',dict(body,group_lots=.25,sizing='fixed',profile='superficial'))
            self.assertEqual(server.instant_demo_arm['profile'],'superficial')
            self.assertEqual(server.instant_status()['profile'],'superficial')
            self.assertEqual(server.instant_status()['group_lots'],.25)
            self.assertEqual(server.instant_demo_arm['sizing'],'fixed')
            self.assertTrue(post('settings',{'armed':True})['settings']['armed'])
            with self.assertRaises(HTTPError):post('settings',{'live':True})
            post('instant-demo',{'armed':False})
            with self.assertRaises(HTTPError):post('instant-demo',dict(body,max_lot=1.1))
            self.assertFalse(server.instant_demo_arm)
            state['live']=True
            with self.assertRaises(HTTPError) as err:post('instant-demo',body)
            self.assertIn('Aurum Main broker orders',err.exception.read().decode())
            state['live']=False
            server.demo_arm['variant']='test'
            with self.assertRaises(HTTPError) as err:post('instant-demo',body)
            self.assertIn('Regular Aurum Scalp MT5 demo',err.exception.read().decode())

    @patch.object(server,'premium',return_value=True)
    def test_instant_settings_save_without_arming_or_resetting_budget(self,paid_access):
        from test_instant_demo import NOW
        account=dict(server='Demo',account=42,connected=True,trade_allowed=True,is_demo=True)
        groups=[dict(symbol='BTCUSDm',status='complete',stamp=NOW-100-i,time=NOW-100-i,count=count,sent=0)
                for i,count in enumerate([10]*11+[9])]
        state=dict(server.DEFAULT,instant_demo_ledger={'Demo:42':dict(groups=groups,exits={},last_flat=0)})
        headers={'X-Admin-Token':server.TOKEN,'Content-Type':'application/json','Origin':self.url}
        body=dict(account='Demo:42',count=3,max_lot=.2,group_lots=.6,sizing='fixed',day_limit=240)
        def post(route,body,origin=self.url):
            req=Request(self.url+'/api/'+route,json.dumps(body).encode(),dict(headers,Origin=origin))
            with urlopen(req) as response:return json.load(response)
        with patch.multiple(server,state=state,snapshot=dict(connection='connected',account=account,bars=10),
                            broker=Mock(),instant_observer=Mock(),instant_demo_arm={},instant_demo_status={},demo_arm={},
                            restart_required=False),patch.object(server,'write_state'),patch.object(server,'log'),patch('time.time',return_value=NOW):
            original=server.instant_status()
            self.assertEqual(original['profile'],'standard')
            self.assertEqual(original['budget']['day_limit'],120)
            self.assertGreater(original['timing']['daily_wait_seconds'],0)
            saved=post('instant-settings',dict(body,profile='superficial'))
            self.assertEqual(saved['profile'],'superficial')
            self.assertEqual(post('instant-settings',body)['profile'],'superficial')
            for mode in ['live','extended',None,True,{}]:
                with self.assertRaises(HTTPError):post('instant-settings',dict(body,profile=mode))
            self.assertFalse(saved['armed'])
            self.assertEqual(saved['budget'],dict(positions_minute=0,minute_limit=12,positions_today=119,day_limit=240))
            self.assertEqual(saved['timing']['daily_wait_seconds'],0)
            self.assertEqual(saved['max_lot'],.2)
            self.assertEqual(saved['group_lots'],.6)
            self.assertEqual(state['instant_demo_preferences']['Demo:42']['day_limit'],240)
            self.assertEqual(len(groups),12)
            custom=post('instant-settings',dict(body,group_lots=.01,auto_group=True,group_risk_percent=.25,daily_risk_percent=.75))
            self.assertEqual(custom['group_lots'],.6)
            self.assertTrue(custom['auto_group'])
            self.assertEqual(custom['group_risk_percent'],.25)
            self.assertEqual(custom['daily_risk_percent'],.75)
            self.assertFalse(custom['armed'])
            self.assertEqual(custom['budget']['positions_today'],119)
            for bad in (dict(body,group_risk_percent=1.01),dict(body,daily_risk_percent=0),
                        dict(body,auto_group='yes'),dict(body,sizing='auto',auto_group=True)):
                with self.assertRaises(HTTPError):post('instant-settings',bad)
            for bad in (dict(body,day_limit=1201),dict(body,account='Other:42'),dict(body,max_lot=1.01)):
                with self.assertRaises(HTTPError):post('instant-settings',bad)
            with self.assertRaises(HTTPError):post('instant-settings',body,'https://remote.example')
            account['is_demo']=False
            with self.assertRaises(HTTPError):post('instant-settings',body)
            account['is_demo']=True
            server.instant_demo_arm['account']=(42,'Demo')
            with self.assertRaises(HTTPError):post('instant-settings',body)
            server.instant_demo_arm.clear()
            # Lowering the cap below already used attempts blocks new groups, without erasing history.
            saved=post('instant-settings',dict(body,day_limit=100))
            self.assertEqual(saved['budget']['positions_today'],119)
            self.assertGreater(saved['timing']['daily_wait_seconds'],0)
    @patch.object(server,'premium',return_value=True)
    def test_instant_wait_keeps_armed_and_hard_stop_persists(self,paid_access):
        pair=(42,'Demo')
        arm=dict(permissions=server.market_permissions(dict(XAUUSDm=1,BTCUSDm=1),1),account=pair,count=3,at=1)
        state=dict(server.DEFAULT,armed=True,live=False,instant_demo_ledger={'Demo:42':{'groups':[]}})
        observer=Mock()
        observer.read.return_value={}
        with patch.multiple(server,state=state,instant_demo_arm=arm,instant_demo_status={},
                            demo_arm={},broker=Mock(),instant_observer=observer,
                            training_status={'status':'completed'},restart_required=False), patch.object(server,'log'), \
             patch.object(server.instant_demo,'guard'), patch.object(server,'choose_candidate',side_effect=[None,{'symbol':'BTCUSDm'},None,{'symbol':'BTCUSDm'}]), \
             patch.object(server.instant_demo,'run',side_effect=[server.instant_demo.EntryWait('Price moved'),RuntimeError('Broker outcome uncertain')]):
            server.process_instant(pair)
            self.assertTrue(arm)
            self.assertIn('Price moved',server.instant_demo_status['last_entry_wait'])
            server.process_instant(pair)
            self.assertFalse(arm)
            self.assertIn('Broker outcome uncertain',server.instant_demo_status['stop_reason'])
            server.process_instant(pair)
            self.assertEqual(server.instant_demo_status['message'],'Broker outcome uncertain')
    def test_instant_timing_reports_only_known_constraints(self):
        now=2000000000
        groups=[dict(time=now-50,count=10,status='complete')]
        result=server.instant_timing(dict(last_flat=now-2),groups,now,3)
        self.assertEqual(result['minute_wait_seconds'],10)
        self.assertEqual(result['cooldown_seconds'],3)
        self.assertEqual(result['daily_wait_seconds'],0)
        self.assertFalse(result['outstanding'])
        groups[0]['outstanding']=True
        self.assertTrue(server.instant_timing({},groups,now,3)['outstanding'])
        self.assertEqual(server.instant_timing({},groups,now+11,3)['minute_wait_seconds'],0)
        daily=[dict(time=now-100,count=120,status='complete')]
        self.assertEqual(server.instant_timing({},daily,now,1)['daily_wait_seconds'],(int(now//86400)+1)*86400-now)
    def test_instant_exposure_distinguishes_flat_pending_and_receipt(self):
        now=__import__('time').time()
        account=dict(account=42,server='Demo',connected=True)
        trades=dict(account=42,server='Demo',updated_at=now,positions=[],orders=[])
        state=dict(server.DEFAULT,hub_receipts={'Demo:42':dict(order=12345)})
        with patch.multiple(server,snapshot=dict(account=account,connection='connected'),account_trades=trades,state=state):
            report=server.instant_status()
            self.assertEqual(report['exposure']['orders'],0)
            self.assertTrue(report['hub_receipt'])
            state['hub_receipts'].clear()
            self.assertFalse(server.instant_status()['hub_receipt'])
            trades['orders']=[dict(ticket=12345,symbol='BTCUSDm',source='Manual',side='Buy Limit')]
            report=server.instant_status()
            self.assertEqual(report['exposure']['orders'],1)
            self.assertEqual(report['exposure']['pending'][0]['ticket'],12345)
            trades['updated_at']=now-30
            self.assertIsNone(server.instant_status()['exposure'])
            trades.update(updated_at=now,account=43)
            self.assertIsNone(server.instant_status()['exposure'])
            trades['account']=42
            server.snapshot['connection']='disconnected'
            self.assertIsNone(server.instant_status()['exposure'])

    def test_flow_control_isolated_and_requires_local_admin(self):
        with self.assertRaises(HTTPError) as err:
            urlopen(self.url+'/api/flow')
        self.assertEqual(err.exception.code,401)
        err.exception.close()
        with self.assertRaises(HTTPError) as err:
            urlopen(Request(self.url+'/api/flow',b'{"enabled":true}',
                            {'Content-Type':'application/json'}))
        self.assertEqual(err.exception.code,401)
        self.assertEqual(json.load(err.exception),{'error':'Enter the admin token.'})
        err.exception.close()
        observer=Mock()
        observer.read.return_value=dict(enabled=False,status='Off')
        observer.control.return_value=dict(enabled=True)
        headers={'X-Admin-Token':server.TOKEN,'Content-Type':'application/json','Origin':self.url}
        state=dict(server.DEFAULT)
        with patch.multiple(server,flow_observer=observer,state=state,broker=Mock()):
            with urlopen(Request(self.url+'/api/flow',headers=headers)) as r:
                self.assertFalse(json.load(r)['enabled'])
            with urlopen(Request(self.url+'/api/flow',b'{"enabled":true}',headers)) as r:
                self.assertTrue(json.load(r)['enabled'])
            observer.control.assert_called_once_with(True)
            self.assertEqual(state,server.DEFAULT)
            self.assertFalse(server.broker.mock_calls)
            with self.assertRaises(HTTPError) as err:
                urlopen(Request(self.url+'/api/flow',b'{"enabled":true}',dict(headers,Origin='https://other.invalid')))
            self.assertEqual(err.exception.code,403);err.exception.close()

    def test_instant_performance_fresh_matching_account_only(self):
        now=__import__('time').time()
        account=dict(account=42,server='Demo',connected=True)
        trades=dict(account=42,server='Demo',updated_at=now,currency='USD',positions=[],
                    history_from=now-100,instant_performance={'BTCUSDm':{'closed':2}})
        with patch.multiple(server,snapshot=dict(account=account,connection='connected'),account_trades=trades):
            self.assertEqual(server.instant_status()['performance']['markets']['BTCUSDm']['closed'],2)
            trades['updated_at']=now-30
            self.assertIsNone(server.instant_status()['performance'])
            trades['updated_at']=now
            trades['account']=43
            self.assertIsNone(server.instant_status()['performance'])
    def test_manifest_and_icons(self):
        with urlopen(self.url+'/manifest.webmanifest') as response:
            manifest=json.load(response)
            self.assertEqual(response.headers['Cache-Control'],'no-store')
        self.assertEqual(manifest['display'],'standalone')
        for icon in manifest['icons']:
            with urlopen(self.url+icon['src']) as response:
                self.assertEqual(response.headers['Content-Type'],'image/png')
                self.assertTrue(response.read().startswith(b'\x89PNG'))

    def test_worker_is_available(self):
        with urlopen(self.url+'/service-worker.js') as response:
            self.assertIn(b'Aurum is offline',response.read())
            self.assertEqual(response.headers['Cache-Control'],'no-store')

    @patch.object(server,'premium',return_value=False)
    def test_free_member_access(self,check):
        headers={'X-Admin-Token':server.TOKEN,'Content-Type':'application/json','Origin':self.url}
        for route,body in [('trendline-main',None),('instant-scalp',None),('instant-size',b'{}'),('instant-demo',b'{"armed":true}')]:
            with self.assertRaises(HTTPError) as err:
                urlopen(Request(self.url+'/api/'+route,body,headers))
            self.assertEqual(err.exception.code,403)
            err.exception.close()
        feed=dict(scalp=dict(markets={'BTCUSDm':dict(trendline='restricted',quote=1)}))
        self.assertEqual(server.member_feed(feed)['scalp']['markets']['BTCUSDm'],dict(quote=1))
        self.assertIn('trendline',feed['scalp']['markets']['BTCUSDm'])

    def test_premium_pairing_is_independent_of_quote_reader(self):
        account=dict(account=42,server='Demo',connected=True)
        runtime=dict(connection='connected',account=account)
        with patch.object(server,'snapshot',runtime), patch.object(server,'premium',return_value=True) as entitled:
            result=server.member_feed(dict(error='Reader recovering',stale=True))
            self.assertFalse(result['premium_tools'])
            self.assertEqual(result['premium_access'],dict(state='granted',account=42,server='Demo'))
            entitled.assert_called_with((42,'Demo'))
            result=server.member_feed(dict(account=43,server='Demo',scalp=dict(markets={'BTCUSDm':dict(trendline='restricted')})))
            self.assertFalse(result['premium_tools'])
            self.assertNotIn('trendline',result['scalp']['markets']['BTCUSDm'])
            self.assertTrue(server.member_feed(dict(account=42,server='Demo'))['premium_tools'])
            entitled.return_value=False
            self.assertEqual(server.member_feed({})['premium_access']['state'],'denied')
            runtime.update(connection='error',account=None)
            self.assertEqual(server.member_feed({})['premium_access']['state'],'unavailable')

    def test_premium_expiry_keeps_management(self):
        account=(42,'Demo')
        state=dict(server.DEFAULT,instant_demo_ledger={'Demo:42':dict(groups=[dict(symbol='BTCUSDm',outstanding=True,receipts=[],status='open')],exits={},last_flat=0)})
        with patch.multiple(server,state=state,instant_demo_arm=dict(account=account),instant_demo_status={},
                            broker=Mock(),demo_arm={},member_lease={},training_status={'status':'completed'},
                            premium=Mock(return_value=False),write_state=Mock(),log=Mock(),restart_required=False),patch.object(
                            server.instant_demo,'manage',return_value=0) as manage,patch.object(server.instant_demo,'run') as run:
            server.process_instant(account)
            self.assertFalse(server.instant_demo_arm)
            manage.assert_called_once()
            run.assert_not_called()

    def test_trades_still_need_admin_token(self):
        with self.assertRaises(HTTPError) as error:
            urlopen(self.url+'/api/trades')
        self.assertEqual(error.exception.code,401)
        request=Request(self.url+'/api/trades',headers={'X-Admin-Token':server.TOKEN})
        with urlopen(request) as response:
            self.assertIsInstance(json.load(response),dict)
            self.assertEqual(response.headers['Cache-Control'],'no-store')

    def test_live_prices_respond_while_training_lock_is_held(self):
        request=Request(self.url+'/api/live',headers={'X-Admin-Token':server.TOKEN})
        with server.lock:
            with urlopen(request,timeout=1) as response:
                self.assertIsInstance(json.load(response),dict)
        with self.assertRaises(HTTPError) as error:
            urlopen(self.url+'/api/live')
        self.assertEqual(error.exception.code,401)


if __name__=='__main__':
    unittest.main()
