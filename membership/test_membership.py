import html, http.cookiejar, json, os, re, sys, tempfile, threading, unittest
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request,build_opener,HTTPCookieProcessor
from unittest.mock import patch
import portal as app


class MembershipTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.patch=patch.multiple(app,DB=Path(self.temp.name)/'test.sqlite',MODE='demo')
        self.patch.start();app.init()
        self.server=app.ThreadingHTTPServer(('127.0.0.1',0),app.Site)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.url=f'http://127.0.0.1:{self.server.server_port}'
        self.client=build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.patch.stop();self.temp.cleanup()
    def get(self,path='/'):
        return self.client.open(self.url+path).read().decode()
    def form(self,path,values):
        token=re.search("name='csrf' value='([^']+)'",self.get()).group(1)
        return self.client.open(self.url+path,urlencode(dict(csrf=token,**values)).encode()).read().decode()
    def rpc(self,path,payload,headers=None):
        req=Request(self.url+path,json.dumps(payload).encode(),{'Content-Type':'application/json',**(headers or {})})
        return json.load(self.client.open(req))
    def denied(self,code,fn,*args):
        with self.assertRaises(HTTPError) as caught:fn(*args)
        self.assertEqual(caught.exception.code,code)
        caught.exception.close()
    def test_member_lifecycle(self):
        self.form('/signup',dict(email='one@example.test',password='long-test-password'))
        self.denied(403,self.get,'/admin')
        self.denied(403,self.form,'/new-code',{})
        self.form('/checkout',{})
        with closing(app.connect()) as db,db:
            inv=db.execute('SELECT * FROM invoices').fetchone()
            event=dict(payment_id=inv['provider'],order_id=inv['id'],pay_currency=app.COIN,price_currency='usd',price_amount=inv['usd'],actually_paid='0.10',payment_status='finished')
            app.settle(db,inv,event)
            self.assertEqual(db.execute('SELECT until FROM members').fetchone()[0],0)
            event['actually_paid']=inv['amount']
            app.settle(db,inv,event);app.settle(db,inv,event)
            until=db.execute('SELECT until FROM members').fetchone()[0]
            self.assertAlmostEqual(until,app.now()+app.PERIOD,delta=2)
        code=re.search('<code>([A-F0-9]+)</code>',self.form('/new-code',{})).group(1)
        pairing=dict(terminal='Demo:123',code=code)
        token=self.rpc('/pair',pairing)['token']
        self.denied(403,self.rpc,'/pair',pairing)
        bearer={'Authorization':'Bearer '+token}
        self.form('/preferences',dict(main='on',scalp='on'))
        self.assertTrue(self.rpc('/sync',dict(terminal='Demo:123'),bearer)['main'])
        self.denied(403,self.rpc,'/sync',dict(terminal='Demo:456'),bearer)
        self.form('/preferences',dict(scalp='on'))
        result=self.rpc('/sync',dict(terminal='Demo:123'),bearer)
        self.assertTrue(result['scalp']);self.assertFalse(result['main'])
        with closing(app.connect()) as db, db:db.execute('UPDATE members SET until=0')
        self.assertFalse(self.rpc('/sync',dict(terminal='Demo:123'),bearer)['scalp'])
        self.form('/unlink',{})
        self.denied(403,self.rpc,'/sync',dict(terminal='Demo:123'),bearer)
        self.form('/logout',{})
        self.form('/signup',dict(email='two@example.test',password='long-test-password'))
        self.denied(404,self.get,'/invoice?id='+inv['id'])
    def test_hosted_preview_health_and_checkout(self):
        with patch.object(app,'MODE','preview'):
            self.assertEqual(json.loads(self.get('/healthz')),{'ok':True})
            with closing(app.connect()) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0],0)
            page=self.form('/signup',dict(email='preview@example.test',password='long-test-password'))
            self.assertIn('Checkout is disabled',page)
            self.assertNotIn("action='/checkout'",page)
            self.denied(403,self.form,'/checkout',{})

    def test_hosted_bind_requires_https_and_disallows_local_demo_mode(self):
        with patch.dict(os.environ,{'AURUM_MEMBER_BIND':'0.0.0.0','AURUM_MEMBER_PORT':'','PORT':'10000'}):
            with patch.multiple(app,MODE='preview',ORIGIN='https://members.example.test'):
                self.assertEqual(app.service_address(),('0.0.0.0',10000))
            with patch.multiple(app,MODE='preview',ORIGIN='http://members.example.test'):
                with self.assertRaises(app.Invalid):
                    app.service_address()
            with patch.multiple(app,MODE='demo',ORIGIN='https://members.example.test'):
                with self.assertRaises(app.Invalid):
                    app.service_address()

    def test_settlement_reloads_invoice_and_rejects_nonfinite_payment(self):
        self.form('/signup',dict(email='audit@example.test',password='long-test-password'))
        self.form('/checkout',{})
        with closing(app.connect()) as db, db:
            old=db.execute('SELECT * FROM invoices').fetchone()
            event=dict(payment_id=old['provider'],order_id=old['id'],pay_currency=app.COIN,
                       price_currency='usd',price_amount=old['usd'],actually_paid='Infinity',
                       payment_status='finished')
            app.settle(db,old,event)
            self.assertEqual(db.execute('SELECT until FROM members').fetchone()[0],0)
            event['actually_paid']=old['amount']
            app.settle(db,old,event)
            app.settle(db,old,dict(event,payment_status='refunded'))
            app.settle(db,old,event)
            self.assertEqual(db.execute('SELECT status FROM invoices').fetchone()[0],'refund review')
            self.assertAlmostEqual(db.execute('SELECT until FROM members').fetchone()[0],
                                   app.now()+app.PERIOD,delta=2)

    def test_verified_webhook(self):
        self.form('/signup',dict(email='one@example.test',password='long-test-password'))
        self.form('/checkout',{})
        with closing(app.connect()) as db,db:
            db.execute("UPDATE invoices SET mode='live',provider='12345',address='test-wallet'")
            i=db.execute('SELECT * FROM invoices').fetchone()
        data=dict(payment_id=12345,order_id=i['id'],payment_status='finished',price_currency='usd',pay_currency=app.COIN,
                  price_amount=float(i['usd']),actually_paid=float(i['amount']),pay_amount=i['amount'],pay_address='test-wallet')
        import hashlib,hmac
        sig=hmac.new(b'test-key',json.dumps(app.canonical(data),sort_keys=True,separators=(',',':')).encode(),'sha512').hexdigest()
        with patch.object(app,'MODE','live'),patch.dict(os.environ,{'NOWPAYMENTS_IPN_SECRET':'test-key'}),patch.object(app,'provider',return_value=data):
            self.denied(403,self.rpc,'/ipn',data)
            self.rpc('/ipn',data,{'x-nowpayments-sig':sig})
            self.rpc('/ipn',data,{'x-nowpayments-sig':sig})
        with closing(app.connect()) as db:
            self.assertAlmostEqual(db.execute('SELECT until FROM members').fetchone()[0],app.now()+app.PERIOD,delta=2)
    def test_admin_two_factors(self):
        import base64,secrets
        secret=base64.b32encode(secrets.token_bytes(20)).decode()
        self.form('/signup',dict(email='owner@example.test',password='long-test-password'))
        with closing(app.connect()) as db,db:
            db.execute('UPDATE members SET admin=1,otp=?',(secret,))
        self.form('/logout',{})
        auth=dict(email='owner@example.test',password='long-test-password')
        self.denied(403,self.form,'/login',auth)
        auth['otp']=app.totp(secret,app.now()//30)
        self.form('/login',auth)
        self.assertIn('Administration',self.get('/admin'))
        self.form('/logout',{})
        self.denied(403,self.form,'/login',auth)


if __name__=='__main__':unittest.main()
