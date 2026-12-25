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

    def test_instant_modes_disable_paper_entries_and_report_broker_attempts(self):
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
    def test_receipt_wait_retains_existing_arm_and_blocks_new_entries(self):
        account=(42,'Demo')
        receipt=dict(time=1,accepted_at=1,confirmed=False)
        group=dict(symbol='BTCUSDm',time=1,stamp=1,count=3,sent=1,status='awaiting_confirmation',outstanding=True,tickets=[],receipts=[receipt])
        state=dict(server.DEFAULT,instant_demo_ledger={'Demo:42':dict(groups=[group],exits={},last_flat=0)})
        arm=dict(account=account,count=3,at=1)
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
            choose.assert_called_once()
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

    def test_instant_arm_allows_main_paper_not_broker_controls(self):
        account=dict(server='Demo',account=42,connected=True,trade_allowed=True)
        state=dict(server.DEFAULT,armed=True,live=False)
        observer=Mock()
        observer.read.return_value={'enabled':False}
        headers={'X-Admin-Token':server.TOKEN,'Content-Type':'application/json','Origin':self.url}
        body=dict(armed=True,count=3,confirm='DEMO',account='Demo:42',max_lot=.02)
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
            self.assertEqual(server.instant_demo_arm['max_lot'],.02)
            self.assertEqual(server.instant_status()['max_lot'],.02)
            self.assertTrue(post('settings',{'armed':True})['settings']['armed'])
            with self.assertRaises(HTTPError):post('settings',{'live':True})
            post('instant-demo',{'armed':False})
            with self.assertRaises(HTTPError):post('instant-demo',dict(body,max_lot=.2))
            self.assertFalse(server.instant_demo_arm)
            state['live']=True
            with self.assertRaises(HTTPError) as err:post('instant-demo',body)
            self.assertIn('Aurum Main broker orders',err.exception.read().decode())
            state['live']=False
            server.demo_arm['variant']='test'
            with self.assertRaises(HTTPError) as err:post('instant-demo',body)
            self.assertIn('Regular Aurum Scalp MT5 demo',err.exception.read().decode())
    def test_instant_wait_keeps_armed_and_hard_stop_persists(self):
        pair=(42,'Demo')
        arm=dict(account=pair,count=3,at=1)
        state=dict(server.DEFAULT,armed=True,live=False,instant_demo_ledger={'Demo:42':{'groups':[]}})
        observer=Mock()
        observer.read.return_value={}
        with patch.multiple(server,state=state,instant_demo_arm=arm,instant_demo_status={},
                            demo_arm={},broker=Mock(),instant_observer=observer,
                            training_status={'status':'completed'},restart_required=False), patch.object(server,'log'), \
             patch.object(server.instant_demo,'guard'), patch.object(server,'choose_candidate',return_value={'symbol':'BTCUSDm'}), \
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
