"""Stripe-hosted sandbox checkout for one 30-day UK membership."""
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from urllib.parse import urlencode,urlsplit
from urllib.request import Request,HTTPRedirectHandler,build_opener


class StripeError(Exception):
    pass


def require(value):
    if not value:
        raise StripeError('Stripe test checkout could not be verified.')


def configured():
    return os.getenv('STRIPE_TEST_SECRET_KEY','').startswith(('sk_test_','rk_test_'))


def simulator():
    return not os.getenv('STRIPE_TEST_SECRET_KEY')


def pence():
    value=os.getenv('AURUM_STRIPE_TEST_PENCE','1900')
    require(value.isdigit() and len(value)<=8 and 30<=int(value)<=99999999)
    return int(value)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None


def api(path,fields=None,nonce=None):
    require(configured())
    headers={'Authorization':'Bearer '+os.environ['STRIPE_TEST_SECRET_KEY']}
    if nonce:
        headers['Idempotency-Key']='aurum-uk-'+nonce
    req=Request('https://api.stripe.com/v1/checkout/sessions'+path,
                data=urlencode(fields).encode() if fields else None,headers=headers)
    try:
        with build_opener(NoRedirect()).open(req,timeout=10) as reply:
            result=json.load(reply)
    except (ValueError,OSError):
        raise StripeError('Stripe unavailable. Retry the same invoice.') from None
    require(isinstance(result,dict) and result.get('livemode') is False)
    return result


def check(session,invoice):
    require(isinstance(session,dict) and session.get('livemode') is False
            and session.get('mode')=='payment' and session.get('currency')=='gbp'
            and session.get('client_reference_id')==invoice['id']
            and session.get('amount_total')==int(invoice['amount'])
            and re.fullmatch(r'cs_test_[A-Za-z0-9_]+',str(session.get('id','')))
            and (not invoice['provider'] or session['id']==invoice['provider']))


def issue(db,uid,origin):
    require(configured())
    amount=pence()
    db.execute('BEGIN IMMEDIATE')
    stamp=int(time.time())
    old=db.execute("""SELECT * FROM invoices WHERE uid=? AND mode='stripe_test'
        AND paid=0 AND (status='creating' OR (status='waiting' AND expires>?)) AND created>? ORDER BY created DESC LIMIT 1""",
        (uid,stamp,stamp-86400)).fetchone()
    if old:
        db.commit()
        if old['provider']:
            return old['id']
        ref=old['id']
        amount=int(old['amount'])
    else:
        ref=secrets.token_hex(16)
        db.execute("""INSERT INTO invoices (id,uid,mode,usd,amount,status,created)
                      VALUES(?,?,'stripe_test','',?,'creating',?)""",(ref,uid,str(amount),stamp))
        db.commit()
    invoice=db.execute('SELECT * FROM invoices WHERE id=?',(ref,)).fetchone()
    back=origin+'/stripe-return?id='+ref
    session=api('',{'mode':'payment','client_reference_id':ref,
        'line_items[0][price_data][currency]':'gbp',
        'line_items[0][price_data][unit_amount]':amount,
        'line_items[0][price_data][product_data][name]':'Aurum Premium · 30 days (test)',
        'line_items[0][quantity]':1,'payment_method_types[0]':'card',
        'success_url':back+'&returned=1','cancel_url':back},ref)
    check(session,invoice)
    url=session.get('url') or ''
    require(valid_link(url) and type(session.get('expires_at')) is int)
    with db:
        db.execute("""UPDATE invoices SET provider=?,address=?,expires=?,status='waiting'
                      WHERE id=? AND paid=0 AND status='creating'""",
                   (session['id'],url,session['expires_at'],ref))
    return ref


def valid_link(url):
    return isinstance(url,str) and urlsplit(url).scheme=='https' and urlsplit(url).netloc=='checkout.stripe.com'


def verify(db,invoice,credit):
    sid=invoice['provider']
    require(invoice['mode']=='stripe_test' and re.fullmatch(r'cs_test_[A-Za-z0-9_]+',sid or ''))
    session=api('/'+sid)
    check(session,invoice)
    with db:
        if session.get('status')=='complete' and session.get('payment_status')=='paid':
            credit(db,invoice)
        elif session.get('status')=='expired':
            db.execute("UPDATE invoices SET status='expired' WHERE id=? AND paid=0",(invoice['id'],))


def webhook(db,raw,signature,credit):
    secret=os.getenv('STRIPE_TEST_WEBHOOK_SECRET','')
    require(secret.startswith('whsec_') and configured())
    parts=[x.strip().partition('=') for x in signature.split(',')]
    stamp=next((v for k,_,v in parts if k=='t'),'')
    require(re.fullmatch('[0-9]{1,12}',stamp) and abs(time.time()-int(stamp))<=300)
    expected=hmac.new(secret.encode(),stamp.encode()+b'.'+raw,hashlib.sha256).hexdigest()
    require(any(k=='v1' and re.fullmatch("[0-9a-f]{64}",v) and hmac.compare_digest(v,expected) for k,_,v in parts))
    event=json.loads(raw)
    require(event.get('livemode') is False)
    if event.get('type') not in ('checkout.session.completed','checkout.session.async_payment_succeeded',
                                  'checkout.session.expired'):
        return
    session=event['data']['object']
    row=db.execute("SELECT * FROM invoices WHERE id=? AND mode='stripe_test'",
                   (session.get('client_reference_id'),)).fetchone()
    if row and not row['paid']:
        require(row['provider']==session['id'])
        verify(db,row,credit)

