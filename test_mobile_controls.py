import json
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import patch,Mock

import mobile_controls as auth
import server

HOST='host.example.ts.net'
LOGIN='owner@example.org'


class Phone(unittest.TestCase):
    def setUp(self):
        self.http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        threading.Thread(target=self.http.serve_forever,daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.flow=Mock()
        self.flow.control.return_value={'enabled':True}
        self.flow.read.return_value={}
        self.enterContext(patch.multiple(server,TOKEN='testing',flow_observer=self.flow))
        self.enterContext(patch.object(auth,'local_identity',return_value=(HOST,LOGIN)))
        self.h={'Host':HOST,'Origin':'https://'+HOST,'X-Admin-Token':'testing',
                'Tailscale-User-Login':LOGIN,'X-Forwarded-Proto':'https',
                'X-Forwarded-For':'100.64.0.10','Content-Type':'application/json'}

    def request(self,path='flow',data=None,headers=None):
        con=HTTPConnection(*self.http.server_address,timeout=3)
        try:
            con.request('GET' if data is None else 'POST','/api/'+path,
                        None if data is None else json.dumps(data),headers or self.h)
            r=con.getresponse()
            r.read()
            self.cookie=r.getheader('Set-Cookie')
            return r.status,r.getheader('X-Aurum-Controls')
        finally:
            con.close()

    def remember(self):
        self.assertEqual(self.request('phone-session',{'action':'start'})[0],200)
        for attr in ('HttpOnly','Secure','SameSite=Strict','Max-Age=28800','Path=/'):
            self.assertIn(attr,self.cookie)
        h=dict(self.h)
        del h['X-Admin-Token']
        h['Cookie']=self.cookie.split(';')[0]
        return h

    def test_private_session_survives_reopen_and_revokes_without_touching_bot(self):
        with patch.object(server,'instant_demo_arm',{'approved':5}),patch.object(server,'stop_instant') as stop:
            h=self.remember()
            self.assertEqual(self.request(headers=h)[0],401)
            h['X-Aurum-Session']='phone'
            with patch.object(auth,'local_identity',return_value=None):
                self.assertEqual(self.request(headers=h)[0],503)
                self.assertEqual(self.request(data={'enabled':True},headers=h)[0],503)
                self.flow.control.assert_not_called()
            self.assertEqual(self.request(headers=h),(200,'private'))
            self.assertEqual(self.request('phone-session',{'action':'start'},h)[0],403)
            self.assertEqual(self.request(data={'enabled':True},headers=h)[0],200)
            for k,v in [('Host','wrong'),('Origin','https://wrong'),('Tailscale-User-Login','wrong')]:
                self.assertEqual(self.request(data={'enabled':True},headers={**h,k:v})[0],401)
            self.assertEqual(self.request('phone-session',{'action':'end'},h)[0],200)
            self.assertIn('Max-Age=0',self.cookie)
            self.assertEqual(self.request(headers=h)[0],401)
            stop.assert_not_called()
            self.assertEqual(server.instant_demo_arm,{'approved':5})

    def test_unauthorized_post_returns_401_and_keeps_the_response_readable(self):
        h=dict(self.h)
        del h['X-Admin-Token']
        for _ in range(25):
            self.assertEqual(self.request(data={'enabled':True},headers=h)[0],401)
            self.assertEqual(self.request(data={'enabled':True},headers={**h,'Host':'wrong'})[0],401)
        self.flow.control.assert_not_called()

    def test_private_session_expiry_and_token_rotation(self):
        h=self.remember()
        h['X-Aurum-Session']='phone'
        with patch.object(server,'TOKEN','changed'):
            self.assertEqual(self.request(headers=h)[0],401)
        with patch.object(auth.time,'monotonic',return_value=auth.time.monotonic()+auth.PHONE_TTL+1):
            self.assertEqual(self.request(headers=h)[0],401)
        self.assertEqual(self.request('phone-session',{'action':'start'},
            {**self.h,'X-Admin-Token':'wrong'})[0],401)
        self.assertIsNone(self.cookie)

    def test_verified_owner(self):
        self.assertEqual(self.request(),(200,'private'))
        self.assertEqual(self.request(data={'enabled':True})[0],200)
        self.flow.control.assert_called_once_with(True)
        self.assertEqual(self.request(headers={**self.h,'X-Admin-Token':'invalid'})[0],401)

    def test_wrong_identity_and_origin(self):
        for key,value in [('Tailscale-User-Login','other'),('Host','different.example.ts.net'),
                          ('Origin','https://other.example.ts.net'),('X-Forwarded-Proto','http'),
                          ('Sec-Fetch-Site','cross-site'),('X-Forwarded-Host','wrong')]:
            h={**self.h,key:value}
            self.assertIsNone(self.request(headers=h)[1])
            self.assertEqual(self.request(data={'enabled':True},headers=h)[0],403)
        self.flow.control.assert_not_called()

    def test_all_phone_routes_and_confirmations(self):
        invalid={**self.h,'Tailscale-User-Login':'wrong'}
        with patch.multiple(server,premium=Mock(return_value=True),snapshot={},instant_demo_arm={},
                            state=dict(server.DEFAULT),training_status={'status':'completed'}):
            for path,body in [('instant-demo',{'armed':True}),('hub-main',{'armed':True}),
                              ('scalp-demo',{'variant':'daily'}),('instant-next-batch',{}),
                              ('instant-settings',{}),('instant-history',{}),('settings',{'live':True})]:
                self.assertEqual(self.request(path,body,invalid)[0],403,path)
                self.assertIn(self.request(path,body)[0],(400,409),path)
            self.assertEqual(self.request('member-control',{})[0],403)

    def test_confirmed_demo_arms_through_private_link(self):
        a=dict(account=42,server='Demo',connected=True,is_demo=True,trade_allowed=True)
        snapshot=dict(account=a,bars=True,connection='connected')
        obs=Mock()
        obs.read.return_value={}
        request=dict(account='Demo:42',armed=True,confirm='DEMO')
        with patch.multiple(server,broker=Mock(),instant_observer=obs,snapshot=snapshot,
                state=dict(server.DEFAULT,live=False,armed=False),instant_demo_arm={},demo_arm={},
                instant_demo_status={},signal_journal=Mock(),log=Mock(),write_state=Mock(),
                training_status=dict(status='completed'),restart_required=False,member_lease={},
                premium=Mock(return_value=True),instant_status=Mock(return_value={}),
                scalp_access=Mock(return_value=dict(enabled=True,account='Demo:42'))):
            self.assertEqual(self.request('hub-main',request)[0],200)
            self.assertTrue(server.state['armed'])
            self.assertEqual(self.request('scalp-demo',dict(account='Demo:42',variant=next(iter(server.demo.OPTIONS))))[0],200)
            self.assertTrue(server.demo_arm)
            self.assertEqual(self.request('instant-demo',dict(request,count=1))[0],400)
            counts=dict(XAUUSDm=5,BTCUSDm=10)
            self.assertEqual(self.request('instant-demo',dict(request,count=1,batches=counts))[0],200)
            self.assertEqual({k:v['remaining'] for k,v in server.instant_demo_arm['permissions'].items()},counts)
            self.assertTrue(server.instant_demo_arm)
            server.broker.order_send.assert_not_called()

    def test_no_remote_peer_or_wildcard_listener(self):
        from email.message import Message
        h=Message()
        for name,value in self.h.items():h[name]=value
        r=SimpleNamespace(headers=h,server=self.http,client_address=('100.64.1.1',1))
        self.assertFalse(auth.private_owner(r,write=True))
        r.client_address=('127.0.0.1',1)
        r.server=SimpleNamespace(server_address=('0.0.0.0',8765))
        self.assertFalse(auth.private_owner(r,write=True))
        r.server=self.http
        h['Origin']='https://other.invalid'
        self.assertFalse(auth.private_owner(r,write=True))


class Identity(unittest.TestCase):
    def test_local_status(self):
        d={'BackendState':'Running','Self':{'UserID':7,'DNSName':HOST+'.'},
           'User':{'7':{'LoginName':LOGIN}}}
        with patch.object(auth,'_cached',(0,None)),patch.object(auth.subprocess,'run') as run:
            run.return_value.stdout=json.dumps(d)
            self.assertEqual(auth.local_identity(),(HOST,LOGIN))
            auth._cached=(0,None)
            run.side_effect=OSError()
            self.assertIsNone(auth.local_identity())
