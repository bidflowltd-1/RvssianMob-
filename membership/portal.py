"""Aurum membership service. Local by default, HTTPS public origin for deployment."""
import argparse
import stripe_checkout as stripe
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import struct
import time
from contextlib import closing
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from pages import page, esc, pairing_page, access_page

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get("AURUM_MEMBER_DB", ROOT.parent / "private" / ("membership-"+os.environ.get("AURUM_PAYMENTS","demo")+".sqlite")))
ORIGIN = os.environ.get("AURUM_PUBLIC_ORIGIN", "http://127.0.0.1:8790").rstrip("/")
MODE = os.environ.get("AURUM_PAYMENTS", "demo")
PRICE = os.environ.get("AURUM_MONTHLY_USD", "19.00")
COIN = "usdcsol"
PERIOD = 30 * 86400


def now():
    return int(time.time())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()


def connect():
    db = sqlite3.connect(DB, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def init():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect()) as db:
        db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS members(id INTEGER PRIMARY KEY,email TEXT UNIQUE,salt TEXT,pw TEXT,
          admin INTEGER DEFAULT 0,otp TEXT,last_step INTEGER DEFAULT -1,until INTEGER DEFAULT 0,
          main INTEGER DEFAULT 0,scalp INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,uid INTEGER REFERENCES members(id),csrf TEXT,expires INTEGER);
        CREATE TABLE IF NOT EXISTS invoices(id TEXT PRIMARY KEY,uid INTEGER REFERENCES members(id),mode TEXT,
          usd TEXT,provider TEXT UNIQUE,address TEXT,amount TEXT,status TEXT,created INTEGER,paid INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS devices(uid INTEGER PRIMARY KEY REFERENCES members(id),code TEXT UNIQUE,deadline INTEGER,
          token TEXT UNIQUE,terminal TEXT,seen INTEGER DEFAULT 0,detail TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS attempts(key TEXT PRIMARY KEY,count INTEGER,window INTEGER);
        CREATE TABLE IF NOT EXISTS market(symbol TEXT PRIMARY KEY,at INTEGER,headline TEXT);
        CREATE TABLE IF NOT EXISTS reviews(invoice TEXT PRIMARY KEY REFERENCES invoices(id),admin INTEGER REFERENCES members(id),note TEXT,at INTEGER);
        """)
        if "expires" not in {col[1] for col in db.execute("PRAGMA table_info(invoices)")}:
            db.execute("ALTER TABLE invoices ADD COLUMN expires INTEGER")
        db.execute("DELETE FROM sessions WHERE expires<?",(now(),))
        db.execute("DELETE FROM attempts WHERE window<?",(now()-3600,))
        db.commit()


class Invalid(Exception):
    def __init__(self, message, status=400):
        self.status = status
        super().__init__(message)


def need(condition, message, status=400):
    if not condition:
        raise Invalid(message, status)


def limit(db, key, maximum):
    at = now()
    db.execute("""INSERT INTO attempts VALUES(?,1,?) ON CONFLICT(key) DO UPDATE SET
      count=CASE WHEN window<? THEN 1 ELSE count+1 END,
      window=CASE WHEN window<? THEN excluded.window ELSE window END""",
      (digest(key),at,at-600,at-600))
    count = db.execute("SELECT count FROM attempts WHERE key=?",(digest(key),)).fetchone()[0]
    db.commit()
    need(count<=maximum,"Too many attempts. Try again later.",429)


def totp(secret, step):
    key = base64.b32decode(secret)
    mac = hmac.digest(key,struct.pack(">Q",step),"sha1")
    offset = mac[-1]&15
    value = int.from_bytes(mac[offset:offset+4],"big")&0x7fffffff
    return f"{value%1000000:06d}"


def canonical(value):
    if isinstance(value,dict):
        return {k:canonical(v) for k,v in sorted(value.items())}
    if isinstance(value,list):
        return [canonical(v) for v in value]
    if isinstance(value,float) and value.is_integer():
        return int(value)
    return value


def provider(path, payload=None):
    key=os.environ.get("NOWPAYMENTS_API_KEY")
    need(key,"The payment provider has not been configured.",503)
    data=None if payload is None else json.dumps(payload).encode()
    req=Request("https://api.nowpayments.io/v1/"+path,data=data,headers={
        "x-api-key":key,"Content-Type":"application/json"})
    try:
        with urlopen(req,timeout=12) as response:
            return json.load(response)
    except (OSError,ValueError):
        raise Invalid("Payment provider unavailable. Check the invoice again shortly.",503) from None


def credit_once(db,invoice):
    changed=db.execute("UPDATE invoices SET paid=?,status='paid' WHERE id=? AND paid=0",
                       (now(),invoice["id"])).rowcount
    if changed:
        at=now()
        db.execute("""UPDATE members SET main=CASE WHEN until>? THEN main ELSE 0 END,
                   scalp=CASE WHEN until>? THEN scalp ELSE 0 END,until=max(until,?)+? WHERE id=?""",
                   (at,at,at,PERIOD,invoice["uid"]))


def settle(db, invoice, event):
    """Credit once, in the same transaction as the membership extension."""
    need(invoice['mode'] in ('demo','live'),"Wrong payment rail.")
    need(str(event.get("order_id"))==invoice["id"] and
         str(event.get("payment_id"))==invoice["provider"],"Payment identity mismatch.")
    status=event.get("payment_status")
    need(status in {"waiting","confirming","confirmed","sending","finished","expired","failed",
                    "partially_paid","refunded","wrong_asset_confirmed"},"Unknown payment status.")
    if invoice["paid"]:
        if status=="refunded":
            db.execute("UPDATE invoices SET status='refund review' WHERE id=?",(invoice["id"],))
        return
    if status=="finished":
        try:
            correct=(event.get("pay_currency")==COIN and event.get("price_currency","").lower()=="usd"
                     and Decimal(str(event["price_amount"]))==Decimal(invoice["usd"])
                     and Decimal(str(event["actually_paid"])).is_finite() and Decimal(str(event["actually_paid"]))>=Decimal(invoice["amount"])>0
                     and (invoice["mode"]=="demo" or (event.get("pay_address")==invoice["address"]
                          and Decimal(str(event["pay_amount"]))==Decimal(invoice["amount"]))))
        except (KeyError, InvalidOperation, ValueError):
            correct=False
        if correct:
            credit_once(db,invoice)
            return
        status="needs review"
    db.execute("UPDATE invoices SET status=? WHERE id=? AND paid=0",(status,invoice["id"]))


def issue(db, uid):
    # Serialize invoice reservation before contacting the payment processor.
    db.execute("BEGIN IMMEDIATE")
    old=db.execute("""SELECT * FROM invoices WHERE uid=? AND mode=? AND status IN
        ('creating','waiting','confirming','confirmed','sending','partially_paid')
        AND created>? AND (expires IS NULL OR expires>?) ORDER BY created DESC LIMIT 1""",(uid,MODE,now()-1800,now())).fetchone()
    if old:
        db.commit()
        return old["id"]
    ref=secrets.token_hex(16)
    db.execute("INSERT INTO invoices(id,uid,mode,usd,status,created) VALUES(?,?,?,?,?,?)",
               (ref,uid,MODE,PRICE,"creating",now()))
    db.commit()
    if MODE=="demo":
        db.execute("UPDATE invoices SET provider=?,amount=?,status='waiting' WHERE id=?",
                   ("demo-"+ref,PRICE,ref))
    else:
        try:
            p=provider("payment",dict(price_amount=float(PRICE),price_currency="usd",pay_currency=COIN,
                     order_id=ref,order_description="Aurum Premium, 30 days",ipn_callback_url=ORIGIN+"/ipn"))
            need(p.get("pay_currency")==COIN and Decimal(str(p["pay_amount"]))>0 and
                 p.get("pay_address") and str(p["payment_id"]).isdigit(),"Invalid provider invoice.",502)
            deadline=p.get("valid_until") or p.get("expiration_estimate_date")
            expires=now()+900
            if deadline:
                when=datetime.fromisoformat(deadline.replace("Z","+00:00"))
                expires=int(when.replace(tzinfo=timezone.utc).timestamp()) if when.tzinfo is None else int(when.timestamp())
            db.execute("UPDATE invoices SET provider=?,address=?,amount=?,expires=?,status='waiting' WHERE id=?",
                       (str(p["payment_id"]),p["pay_address"],str(p["pay_amount"]),expires,ref))
        except Exception:
            db.execute("UPDATE invoices SET status='creation review' WHERE id=?",(ref,))
            db.commit()
            raise
    db.commit()
    return ref


def authenticate(db,data,signup):
    email=data.get("email","").strip().lower()
    pw=data.get("password","")
    need(re.fullmatch(r"[^@\s]{1,100}@[^@\s]{1,100}\.[^@\s]{1,30}",email) and 1<=len(pw)<=200,"Check email and password.")
    if signup:
        need(len(pw)>=12,"Use a password of at least 12 characters.")
        salt=secrets.token_hex(16)
        try:
            with db:uid=db.execute("INSERT INTO members(email,salt,pw) VALUES(?,?,?)",
                    (email,salt,password_hash(pw,salt))).lastrowid
        except sqlite3.IntegrityError:raise Invalid("Account unavailable. Try signing in.")
    else:
        person=db.execute("SELECT * FROM members WHERE email=?",(email,)).fetchone()
        hashed=password_hash(pw,person["salt"] if person else "00"*16)
        need(person and hmac.compare_digest(hashed,person["pw"]),"Sign-in failed.",403)
        uid=person["id"]
        if person["admin"]:
            need(re.fullmatch(r"[0-9]{6}",data.get("otp","")),"Authenticator code required.",403)
            steps=[s for s in range(now()//30-1,now()//30+2) if hmac.compare_digest(totp(person["otp"],s),data.get("otp",""))]
            need(steps,"Authenticator code required.",403)
            with db:need(db.execute("UPDATE members SET last_step=? WHERE id=? AND last_step<?",
                              (steps[0],uid,steps[0])).rowcount,"Use a fresh authenticator code.",403)
    return uid


class Site(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def send(self,status,body="",content="text/html; charset=utf-8",location=None):
        data=body if isinstance(body,bytes) else body.encode()
        self.send_response(status)
        self.send_header("Content-Type",content)
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        if getattr(self,"new_cookie",None):
            secure="; Secure" if ORIGIN.startswith("https:") else ""
            self.send_header("Set-Cookie",f"aurum_member={self.new_cookie}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200{secure}")
        if location:
            self.send_header("Location",location)
        self.end_headers()
        self.wfile.write(data)

    def reply(self,obj):
        self.send(200,json.dumps(obj),"application/json")

    def session(self,db):
        jar=SimpleCookie()
        jar.load(self.headers.get("Cookie",""))
        value=jar.get("aurum_member")
        if value:
            row=db.execute("SELECT * FROM sessions WHERE token=? AND expires>?",(digest(value.value),now())).fetchone()
            if row:return row
        return self.rotate(db,None)

    def rotate(self,db,uid,old=None):
        if old:db.execute("DELETE FROM sessions WHERE token=?",(old,))
        token=secrets.token_urlsafe(32)
        self.new_cookie=token
        hashed=digest(token)
        db.execute("INSERT INTO sessions VALUES(?,?,?,?)",(hashed,uid,secrets.token_urlsafe(24),now()+43200))
        db.commit()
        return db.execute("SELECT * FROM sessions WHERE token=?",(hashed,)).fetchone()

    def do_GET(self):
        self.handle_request(False)

    def do_POST(self):
        self.handle_request(True)

    def handle_request(self,post):
        try:
            with closing(connect()) as db:
                self.route(db,post)
        except stripe.StripeError:
            self.send(502,page('Checkout', '<p>Stripe test verification unavailable. Check the invoice again.</p>'))
        except Invalid as error:
            self.send(error.status,page("Request",f"<p>{esc(error)}</p><a href='/'>Return to Aurum</a>"))
        except (ValueError,TypeError,KeyError,UnicodeError):
            self.send(400,page("Request","<p>Invalid request.</p><a href='/'>Return to Aurum</a>"))
        except Exception:
            import traceback
            traceback.print_exc()
            self.send(500,page("Service unavailable","<p>Try again shortly.</p>"))

    def route(self,db,post):
        path=urlsplit(self.path).path
        if path=="/icon-192.png" and not post:
            return self.send(200,(ROOT.parent/"icon-192.png").read_bytes(),"image/png")
        if path=="/style.css" and not post:
            return self.send(200,(ROOT/"style.css").read_text(encoding="utf8"),"text/css")
        if not post and path=='/stripe-return':
            ref=parse_qs(urlsplit(self.path).query).get('id',[''])[0]
            need(re.fullmatch('[0-9a-f]{32}',ref),'Invalid invoice.')
            # No session cookie changes on the cross-site return from Checkout.
            return self.send(200,page('Aurum Premium',f"<article><h2>Stripe test checkout</h2><a href='/invoice?id={ref}&amp;returned=1'>Return to Aurum and verify payment</a></article>"))
        raw=b""
        if post:
            size=int(self.headers.get("Content-Length",0))
            need(0<size<=32768,"Invalid request size.",413)
            raw=self.rfile.read(size)
        if post and path=='/stripe/webhook':
            need(MODE=='demo','Test payments only.',403)
            stripe.webhook(db,raw,self.headers.get('Stripe-Signature',''),credit_once)
            return self.reply({'ok':True})
        if post and path in ("/ipn","/pair","/sync","/market","/entitlement"):
            payload=json.loads(raw)
            need(isinstance(payload,dict),"Invalid payload.")
            if path=="/ipn":
                secret=os.environ.get("NOWPAYMENTS_IPN_SECRET","")
                need(MODE=="live" and secret,"Payments disabled.",403)
                signed=json.dumps(canonical(payload),ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()
                need(hmac.compare_digest(hmac.new(secret.encode(),signed,"sha512").hexdigest(),
                     self.headers.get("x-nowpayments-sig","")),"Invalid notification.",403)
                payid=str(payload.get("payment_id",""))
                need(payid.isdigit(),"Invalid payment identifier.")
                invoice=db.execute("SELECT * FROM invoices WHERE id=? AND mode='live'",(str(payload.get("order_id")),)).fetchone()
                need(invoice,"Unknown invoice.",404)
                event=provider("payment/"+payid)
                with db:settle(db,invoice,event)
                return self.reply({"ok":True})
            if path=="/market":
                key=os.environ.get("AURUM_MARKET_KEY","")
                need(key and hmac.compare_digest(self.headers.get("Authorization",""),"Bearer "+key),"Publisher required.",403)
                with db:
                    for symbol in ("XAUUSDm","BTCUSDm"):
                        r=payload.get(symbol)
                        if r and type(r.get("at")) is int and isinstance(r.get("headline"),str):
                            db.execute("INSERT OR REPLACE INTO market VALUES(?,?,?)",(symbol,r["at"],r["headline"][:180]))
                return self.reply({"ok":True})
            if path=="/pair":
                limit(db,"pair:"+self.client_address[0],20)
                terminal=payload.get("terminal","")
                need(isinstance(terminal,str) and 0<len(terminal)<=160,"Terminal required.")
                token=secrets.token_urlsafe(32)
                with db:
                    n=db.execute("""UPDATE devices SET code=NULL,token=?,terminal=?,seen=0,detail=''
                          WHERE code=? AND deadline>? AND uid IN(SELECT id FROM members WHERE until>?)""",
                         (digest(token),terminal,digest(str(payload.get("code","")).strip()),now(),now())).rowcount
                    need(n==1,"Pairing code expired or invalid.",403)
                    db.execute("UPDATE members SET main=0,scalp=0 WHERE id=(SELECT uid FROM devices WHERE token=?)",
                               (digest(token),))
                return self.reply({"token":token})
            credential=self.headers.get("Authorization","")
            need(credential.startswith("Bearer "),"Connector credential required.",401)
            # Read the choices and update the heartbeat against the same pairing.
            if path=="/sync":
                db.execute("BEGIN IMMEDIATE")
            row=db.execute("""SELECT d.*,m.until,m.main,m.scalp FROM devices d JOIN members m ON m.id=d.uid
                          WHERE d.token=?""",(digest(credential[7:]),)).fetchone()
            need(row and payload.get("terminal")==row["terminal"],"Connector revoked or account changed.",403)
            paid=row["until"]>now()
            if path=="/entitlement":
                return self.reply(dict(premium=paid,until=row["until"] if paid else 0))
            with db:db.execute("UPDATE devices SET seen=?,detail=? WHERE uid=?",(now(),str(payload.get("detail",""))[:180],row["uid"]))
            return self.reply(dict(main=paid and bool(row["main"]),scalp=paid and bool(row["scalp"]),premium=paid,lease=60))
        need(path in ("/","/admin","/login","/signup","/logout","/checkout","/preferences","/new-code","/unlink","/invoice","/recheck","/review","/qr","/simulate"),"Page unavailable.",404)
        sess=self.session(db)
        user=db.execute("SELECT * FROM members WHERE id=?",(sess["uid"],)).fetchone()
        csrf=sess["csrf"]
        if post:
            data={k:v[-1] for k,v in parse_qs(raw.decode()).items()}
            need(hmac.compare_digest(data.get("csrf",""),csrf),"Reload the page and retry.",403)
            if path in ("/signup","/login"):
                limit(db,"login:"+self.client_address[0],35)
                try:
                    uid=authenticate(db,data,path=="/signup")
                except Invalid as error:
                    return self.send(error.status,access_page(csrf,path=="/signup",error))
                self.rotate(db,uid,sess["token"])
                return self.send(303,location="/")
            need(user,"Sign in first.",401)
            uid=user["id"]
            if path=="/logout":
                self.rotate(db,None,sess["token"])
            elif path=="/checkout":
                method=data.get('method','crypto' if MODE=='live' else 'demo')
                if method=='stripe_test':
                    need(MODE=='demo' and stripe.configured(),'Stripe sandbox unavailable.',403)
                    ref=stripe.issue(db,uid,ORIGIN)
                else:
                    need((method=='demo' and MODE=='demo' and stripe.simulator()) or
                         (method=='crypto' and MODE=='live'),'Checkout method unavailable.',403)
                    ref=issue(db,uid)
                return self.send(303,location="/invoice?id="+ref)
            elif path=="/simulate":
                need(MODE=="demo" and stripe.simulator() and urlsplit(ORIGIN).hostname in ("localhost","127.0.0.1"),"Local demo only.",403)
                inv=db.execute("SELECT * FROM invoices WHERE id=? AND uid=? AND mode='demo'",(data.get("id"),uid)).fetchone()
                need(inv,"Invoice unavailable.",404)
                with db:settle(db,inv,dict(order_id=inv["id"],payment_id=inv["provider"],payment_status="finished",
                    pay_currency=COIN,price_currency="usd",price_amount=inv["usd"],actually_paid=inv["amount"]))
            elif path=="/preferences":
                need(user["until"]>now(),"Premium required.",403)
                with db:
                    changed=db.execute("""UPDATE members SET main=?,scalp=? WHERE id=? AND until>?
                        AND EXISTS(SELECT 1 FROM devices WHERE uid=members.id AND token IS NOT NULL)""",
                        (int("main" in data),int("scalp" in data),uid,now())).rowcount
                    need(changed==1,"Check Premium and pair a terminal before saving bot choices.",409)
                return self.send(303,location="/?view=bots&saved=1")
            elif path=="/new-code":
                need(user["until"]>now(),"Premium required.",403)
                code=secrets.token_hex(8).upper()
                with db:
                    db.execute("INSERT INTO devices(uid,code,deadline) VALUES(?,?,?) ON CONFLICT(uid) DO UPDATE SET code=excluded.code,deadline=excluded.deadline",
                               (uid,digest(code),now()+600))
                return self.send(200,pairing_page(code))
            elif path=="/unlink":
                with db:
                    db.execute("DELETE FROM devices WHERE uid=?",(uid,))
                    db.execute("UPDATE members SET main=0,scalp=0 WHERE id=?",(uid,))
            elif path=="/recheck":
                invoice=db.execute("SELECT * FROM invoices WHERE id=?",(data.get("id"),)).fetchone()
                need(invoice and (invoice["uid"]==uid or user["admin"]),"Invoice unavailable.",404)
                if invoice['mode']=='stripe_test':
                    need(MODE=='demo' and invoice['uid']==uid,'Test invoice unavailable.',403)
                    stripe.verify(db,invoice,credit_once)
                    return self.send(303,location='/invoice?id='+invoice['id'])
                need(invoice["mode"]==MODE=="live"  and invoice["provider"],"No provider payment to check.")
                event=provider("payment/"+invoice["provider"])
                with db:settle(db,invoice,event)
                return self.send(303,location="/invoice?id="+invoice["id"])
            elif path=="/review":
                need(user["admin"],"Administrator access required.",403)
                ref=data.get("id","")
                note=data.get("note","").strip()
                need(0<len(note)<=500 and db.execute("SELECT 1 FROM invoices WHERE id=?",(ref,)).fetchone(),"Invoice and review note required.")
                with db:db.execute("INSERT OR REPLACE INTO reviews VALUES(?,?,?,?)",(ref,uid,note,now()))
                return self.send(303,location="/invoice?id="+ref)
            else:raise Invalid("Unknown action.",404)
            return self.send(303,location="/")
        view=parse_qs(urlsplit(self.path).query).get("view",["overview"])[0]
        if not user:
            return self.send(200,access_page(csrf,view=="signup"))
        from pages import dashboard, admin_page, invoice_page
        if path=="/admin":
            need(user["admin"],"Administrator access required.",403)
            return self.send(200,admin_page(db,csrf))
        if path in ("/invoice","/qr"):
            ref=parse_qs(urlsplit(self.path).query).get("id",[""])[0]
            inv=db.execute("SELECT * FROM invoices WHERE id=?",(ref,)).fetchone()
            need(inv and (user["admin"] or inv["uid"]==user["id"]),"Invoice unavailable.",404)
            if inv['mode']=='live':
                need(MODE=='live',"Live invoice unavailable.",403)
            if path=="/qr":
                need(inv['mode']=='live' and inv['address'] and inv['status']=='waiting' and (inv['expires'] or 0)>now(),"QR unavailable.",404)
                import io, qrcode, qrcode.image.svg
                buffer=io.BytesIO()
                img=qrcode.make(inv['address'],image_factory=qrcode.image.svg.SvgPathImage)
                img.save(buffer)
                return self.send(200,buffer.getvalue().decode(),"image/svg+xml")
            review=db.execute("SELECT note FROM reviews WHERE invoice=?",(ref,)).fetchone() if user["admin"] else None
            if inv['mode']=='stripe_test':
                need(MODE=='demo','Test invoice unavailable.',403)
                if (not inv['paid'] and inv['uid']==user['id'] and
                        parse_qs(urlsplit(self.path).query).get('returned')==['1']):
                    stripe.verify(db,inv,credit_once)
                    return self.send(303,location='/invoice?id='+ref)
            demo=MODE=="demo" and stripe.simulator() and urlsplit(ORIGIN).hostname in ("localhost","127.0.0.1") and inv["uid"]==user["id"]
            return self.send(200,invoice_page(inv,csrf,user["admin"],review,demo))
        saved=parse_qs(urlsplit(self.path).query).get("saved")==["1"]
        return self.send(200,dashboard(db,user,csrf,MODE,PRICE,view,saved=saved))


def reset_password(email, password):
    """Operator recovery on the same machine and database as the portal."""
    need(12<=len(password)<=200,"Use a password between 12 and 200 characters.")
    with closing(connect()) as db, db:
        member=db.execute("SELECT id FROM members WHERE email=?",(email.strip().lower(),)).fetchone()
        need(member,"Account not found in this portal database.")
        salt=secrets.token_hex(16)
        db.execute("UPDATE members SET salt=?,pw=? WHERE id=?",
                   (salt,password_hash(password,salt),member["id"]))
        db.execute("DELETE FROM sessions WHERE uid=?",(member["id"],))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=["serve","admin","reset-password","demo-credit"],default="serve",nargs="?")
    parser.add_argument("value",nargs="?")
    args=parser.parse_args()
    init()
    if args.action=="admin":
        import getpass
        email=(args.value or input("Admin email: ")).strip().lower()
        pw=getpass.getpass("New admin password: ")
        need(len(pw)>=12,"Password too short.")
        salt=secrets.token_hex(16)
        otp=base64.b32encode(secrets.token_bytes(20)).decode()
        with closing(connect()) as db, db:
            db.execute("INSERT INTO members(email,salt,pw,admin,otp) VALUES(?,?,?,1,?)",
                       (email,salt,password_hash(pw,salt),otp))
        print("Save this authenticator setup key privately:",otp)
    elif args.action=="reset-password":
        import getpass
        email=args.value or input("Member or admin email: ")
        password=getpass.getpass("New password: ")
        confirmation=getpass.getpass("Confirm new password: ")
        try:
            need(password==confirmation,"Passwords do not match.")
            reset_password(email,password)
        except Invalid as error:
            raise SystemExit(str(error)) from None
        print("Password reset. Sign in with the new password.")
    elif args.action=="demo-credit":
        need(MODE=="demo","Demo mode required.")
        with closing(connect()) as db,db:
            inv=db.execute("SELECT * FROM invoices WHERE id=? AND mode='demo'",(args.value,)).fetchone()
            need(inv,"Unknown demo invoice.")
            settle(db,inv,dict(order_id=inv["id"],payment_id=inv["provider"],payment_status="finished",
                   pay_currency=COIN,price_currency="usd",price_amount=inv["usd"],actually_paid=inv["amount"]))
    else:
        need(MODE in ("live","demo") and Decimal(PRICE)>0,"Invalid payment configuration.")
        if MODE=="live":
            import qrcode.image.svg
            need(ORIGIN.startswith("https://") and os.environ.get("NOWPAYMENTS_API_KEY") and
                 os.environ.get("NOWPAYMENTS_IPN_SECRET"),"Live mode requires HTTPS and provider credentials.")
        ThreadingHTTPServer(("127.0.0.1",int(os.environ.get("AURUM_MEMBER_PORT","8790"))),Site).serve_forever()

