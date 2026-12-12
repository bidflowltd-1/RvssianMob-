"""Verify install resources are served while account data remains authenticated."""
import json
import threading
import unittest
from unittest.mock import patch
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

    def test_scalp_orders_require_the_connected_account_mode_and_exclude_main(self):
        account=dict(server='Demo',account=42,connected=True,trade_allowed=True,order_mode='demo')
        state=dict(server.DEFAULT)
        snapshot=dict(connection='connected',account=account,bars=100)
        headers={'X-Admin-Token':server.TOKEN,'Content-Type':'application/json'}
        def post(path,body):
            request=Request(self.url+'/api/'+path,json.dumps(body).encode(),headers)
            with urlopen(request) as response:
                return json.load(response)
        request=dict(account='Demo:42',mode='demo',confirm='DEMO',strategy='intraday')
        with patch.multiple(server,state=state,snapshot=snapshot,member_lease={},scalp_control={},
                            scalp_order_status='off',training_status={'status':'completed'}), patch.object(server,'write_state'), patch.object(server,'log'):
            with self.assertRaises(HTTPError):
                post('scalp-orders',{**request,'mode':'live','confirm':'LIVE'})
            self.assertEqual(post('scalp-orders',request)['mode'],'demo')
            with self.assertRaises(HTTPError):
                post('settings',{'armed':True})
            self.assertIsNone(post('scalp-orders',{'mode':'off'})['mode'])

            state.update(armed=True,live=True,member_permit='Demo:42')
            with self.assertRaises(HTTPError):
                post('scalp-orders',request)
            with self.assertRaises(HTTPError):
                post('scalp-orders',{**request,'account':'Demo:43','switch_main':True})
            self.assertTrue(state['armed'])
            self.assertTrue(state['live'])
            self.assertEqual(post('scalp-orders',{**request,'switch_main':True})['mode'],'demo')
            self.assertFalse(state['armed'])
            self.assertFalse(state['live'])
            self.assertIsNone(state['member_permit'])

            with self.assertRaises(HTTPError):
                post('settings',{'armed':True,'live':True,'switch_scalp':True})
            self.assertEqual(server.scalp_control['mode'],'demo')
            result=post('settings',{'armed':True,'live':False,'switch_scalp':True})['settings']
            self.assertTrue(result['armed'])
            self.assertFalse(result['live'])
            self.assertFalse(server.scalp_control)

            account.update(server='Live',order_mode='live')
            with self.assertRaises(HTTPError):
                post('scalp-orders',{**request,'switch_main':True})
            live={**request,'account':'Live:42','mode':'live','confirm':'LIVE','switch_main':True}
            with self.assertRaises(HTTPError):
                post('scalp-orders',{**live,'strategy':'hour-sweep'})
            self.assertTrue(state['armed'])
            with self.assertRaises(HTTPError):
                post('scalp-orders',{**live,'pause_weak':'false'})
            self.assertEqual(post('scalp-orders',live)['mode'],'live')
            self.assertFalse(state['armed'])

    def test_order_controls_require_a_json_object(self):
        headers={'X-Admin-Token':server.TOKEN,'Content-Type':'application/json'}
        request=Request(self.url+'/api/scalp-orders',b'[]',headers)
        with self.assertRaises(HTTPError) as caught:
            urlopen(request)
        with caught.exception as response:
            self.assertEqual(response.code,400)
            self.assertIn('JSON object',json.load(response)['error'])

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
