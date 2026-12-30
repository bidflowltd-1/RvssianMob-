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
    def test_inline_sign_in_retry(self):
        credentials=dict(email='user@example.test',password='long-test-password')
        self.assertIn("autocomplete='new-password'",self.get('/?view=signup'))
        self.form('/signup',credentials)
        self.form('/logout',{})
        with self.assertRaises(HTTPError) as caught:
            self.form('/login',dict(credentials,password='private-wrong-password'))
        with caught.exception as response:
            self.assertEqual(response.code,403)
            page=response.read().decode()
        self.assertIn("role='alert'",page)
        self.assertIn("action='/login'",page)
        self.assertIn("autocomplete='current-password'",page)
        self.assertNotIn("private-wrong-password",page)
        token=re.search("name='csrf' value='([^']+)'",page).group(1)
        body=urlencode(dict(csrf=token,**credentials)).encode()
        self.assertIn('Overview',self.client.open(self.url+'/login',body).read().decode())

    def test_guidance_through_pairing_and_expiry(self):
        page=self.form('/signup',dict(email='run@example.test',password='long-test-password'))
        self.assertIn('Follow Gold and Bitcoin',page)
        self.assertIn('No automatic renewal',self.get('/?view=billing'))
        self.form('/checkout',{})
        with closing(app.connect()) as db:
            ref=db.execute("SELECT id FROM invoices").fetchone()[0]
        self.form('/simulate',dict(id=ref))
        receipt=self.get('/invoice?id='+ref)
        self.assertIn('Simulation complete',receipt)
        self.assertNotIn("action='/simulate'",receipt)
        self.assertIn('Pair your Windows PC',self.get())
        self.assertNotIn("action='/preferences'",self.get('/?view=bots'))
        self.denied(409,self.form,'/preferences',dict(main='on'))
        code=re.search('<code>([A-F0-9]+)</code>',self.form('/new-code',{})).group(1)
        self.denied(409,self.form,'/preferences',dict(main='on'))
        token=self.rpc('/pair',dict(terminal='Demo:123',code=code))['token']
        self.assertIn('Waiting for the first report',self.get())
        self.assertNotIn("badge ok'>Online",self.get('/?view=terminal'))
        self.rpc('/sync',dict(terminal='Demo:123',detail='Main off'),{'Authorization':'Bearer '+token})
        self.assertIn('Both choices are off',self.get())
        self.assertIn('Choices saved',self.form('/preferences',dict(main='on')))
        self.assertIn('Check your saved choices',self.get())
        with closing(app.connect()) as db,db:
            db.execute('UPDATE members SET until=?',(app.now()-1,))
        self.assertIn('Premium has ended',self.get())
        self.assertIn('Premium ended',self.get('/?view=billing'))
        self.denied(403,self.form,'/preferences',dict(main='on'))

    def test_live_invoice_isolation_and_status(self):
        self.form('/signup',dict(email='billing@example.test',password='long-test-password'))
        self.form('/checkout',{})
        with closing(app.connect()) as db,db:
            db.execute("UPDATE invoices SET mode='live',address='example-wallet',expires=?",(app.now()+300,))
            ref=db.execute("SELECT id FROM invoices").fetchone()[0]
        self.denied(403,self.get,'/invoice?id='+ref)
        self.denied(403,self.get,'/qr?id='+ref)
        with patch.object(app,'MODE','live'):
            self.assertIn('example-wallet',self.get('/invoice?id='+ref))
            for status,notice in [('confirming','Do not send another payment'),('needs review','Contact the administrator')]:
                with closing(app.connect()) as db,db:
                    db.execute("UPDATE invoices SET status=?",(status,))
                page=self.get('/invoice?id='+ref)
                self.assertIn(notice,page)
                self.assertNotIn('example-wallet',page)
                self.denied(404,self.get,'/qr?id='+ref)

    def test_member_navigation_and_checkout_modes(self):
        logo=self.client.open(self.url+'/icon-192.png')
        self.assertEqual(logo.headers['Content-Type'],'image/png')
        self.assertTrue(logo.read().startswith(b'\x89PNG'))
        self.form('/signup',dict(email='free@example.test',password='long-test-password'))
        self.assertNotIn("action='/preferences'",self.get('/?view=bots'))
        self.assertNotIn("action='/new-code'",self.get('/?view=terminal'))
        self.assertIn('Create test invoice',self.get('/?view=billing'))
        with patch.object(app,'MODE','preview'):
            page=self.get('/?view=billing')
            self.assertIn('Checkout is disabled',page)
            self.assertNotIn("action='/checkout'",page)

    def test_offline_report_and_saved_choice(self):
        self.form('/signup',dict(email='paid@example.test',password='long-test-password'))
        with closing(app.connect()) as db,db:
            db.execute('UPDATE members SET until=?',(app.now()+3600,))
        code=re.search('<code>([A-F0-9]+)</code>',self.form('/new-code',{})).group(1)
        token=self.rpc('/pair',dict(terminal='Demo:123',code=code))['token']
        self.form('/preferences',dict(scalp='on'))
        self.rpc('/sync',dict(terminal='Demo:123',detail='<b>pending</b>'),{'Authorization':'Bearer '+token})
        self.assertIn('Online',self.get())
        with closing(app.connect()) as db,db:
            db.execute('UPDATE devices SET seen=?',(app.now()-80,))
        page=self.get('/?view=bots')
        self.assertIn('Offline',page)
        self.assertIn("name='scalp' checked",page)
        self.assertNotIn("name='main' checked",page)
        self.assertIn('&lt;b&gt;pending&lt;/b&gt;',page)
        self.assertNotIn(token,page)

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
    def test_stripe_sandbox(self):
        import hashlib,hmac
        self.form('/signup',dict(email='stripe@example.test',password='long-test-password'))
        self.assertNotIn('Instant Scalp',self.get('/?view=bots'))
        session=dict(id='cs_test_example',livemode=False,amount_total=1900,mode='payment',currency='gbp',
                     url='https://checkout.stripe.com/c/pay/cs_test_example',expires_at=app.now()+3600,
                     status='open',payment_status='unpaid')
        def checkout(path,fields=None,nonce=None):
            if fields:
                self.assertEqual(fields['line_items[0][price_data][unit_amount]'],1900)
                self.assertIn('/stripe-return?',fields['success_url'])
                session.update(client_reference_id=nonce)
            return session
        with patch.dict(os.environ,STRIPE_TEST_SECRET_KEY='sk_live_invalid'):
            self.denied(403,self.form,'/checkout',dict(method='stripe_test'))
            self.denied(403,self.form,'/checkout',{})
        with patch.dict(os.environ,STRIPE_TEST_SECRET_KEY='sk_test_mock',STRIPE_TEST_WEBHOOK_SECRET='whsec_mock',
                        AURUM_STRIPE_TEST_PENCE='1900'),patch.object(app.stripe,'api',side_effect=checkout):
            self.assertIn('Continue to Stripe Checkout',self.form('/checkout',dict(method='stripe_test')))
            ref=session['client_reference_id']
            self.assertIn('verify payment',self.get('/stripe-return?id='+ref))
            self.denied(403,self.form,'/simulate',dict(id=ref))
            self.form('/recheck',dict(id=ref))
            self.assertNotIn('Aurum Trendline',self.get('/?view=bots'))
            session.update(status='complete',payment_status='paid')
            for invalid in [dict(livemode=True),dict(amount_total=1),dict(currency='usd'),dict(client_reference_id='another'),dict(id='cs_test_wrong')]:
                with patch.dict(session,invalid):
                    self.denied(502,self.form,'/recheck',dict(id=ref))
            event=dict(type='checkout.session.completed',livemode=False,data=dict(object=session))
            stamp=str(app.now())
            sig=hmac.new(b'whsec_mock',stamp.encode()+b'.'+json.dumps(event).encode(),hashlib.sha256).hexdigest()
            self.denied(502,self.rpc,'/stripe/webhook',event)
            self.assertNotIn('Aurum Trendline',self.get('/?view=bots'))
            for _ in range(2):
                self.rpc('/stripe/webhook',event,{'Stripe-Signature':'t='+stamp+',v1='+sig})
            self.form('/recheck',dict(id=ref))
            bots=self.get('/?view=bots')
            for name in ('Instant Scalp','Aurum Trendline'):
                self.assertIn(name,bots)
            code=re.search('<code>([A-F0-9]+)</code>',self.form('/new-code',{})).group(1)
            token=self.rpc('/pair',dict(terminal='Demo:123',code=code))['token']
            proof=self.rpc('/entitlement',dict(terminal='Demo:123'),{'Authorization':'Bearer '+token})
            self.assertTrue(proof['premium'])
            self.assertAlmostEqual(proof['until']-app.now(),app.PERIOD,delta=15)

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

