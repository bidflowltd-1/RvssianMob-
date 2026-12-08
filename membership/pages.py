import html
from datetime import datetime, timezone
from time import time
from urllib.parse import quote


def esc(value):
    return html.escape(str(value),quote=True)


def date(seconds):
    return datetime.fromtimestamp(seconds,timezone.utc).strftime("%d %b %Y %H:%M UTC") if seconds else "—"


def page(title,body):
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<link rel='stylesheet' href='/style.css'><title>"+esc(title)+" · Aurum</title></head><body><header>"
            "<a class='brand' href='/'>Aurum</a><span>Members</span></header><main><h1>"+esc(title)+"</h1>"+body+"</main></body></html>")


def field(label,name,kind="text",required=True):
    return f"<label>{esc(label)}<input type='{kind}' name='{name}' {'required' if required else ''}></label>"


def form(path,csrf,fields,action):
    return f"<form method='post' action='{path}'><input type='hidden' name='csrf' value='{esc(csrf)}'>{fields}<button>{esc(action)}</button></form>"


def table(headers,rows):
    if not rows:return "<p>No records yet.</p>"
    return "<div class='scroll'><table><thead><tr>"+''.join("<th>"+esc(h)+"</th>" for h in headers)+"</tr></thead><tbody>"+''.join(
        "<tr>"+''.join("<td>"+c+"</td>" for c in row)+"</tr>" for row in rows)+"</tbody></table></div>"


def invoice_rows(db,user=None):
    sql="SELECT i.*,m.email FROM invoices i JOIN members m ON m.id=i.uid"
    args=()
    if user:
        sql+=" WHERE i.uid=?"
        args=(user["id"],)
    items=db.execute(sql+" ORDER BY created DESC LIMIT 100",args).fetchall()
    return table(["Invoice","Account","USD","Status","Created"],[
        [f"<a href='/invoice?id={r['id']}'>{r['id'][:10]}</a>",esc(r["email"]),esc(r["usd"]),esc(r["status"]),date(r["created"])] for r in items])


def dashboard(db,u,csrf,mode,price):
    paid=u['until']>time()
    account="<div class='bar'><span>"+esc(u['email'])+"</span>"+("<a href='/admin'>Administration</a>" if u["admin"] else "")+form("/logout",csrf,"","Sign out")+"</div>"
    cards=[]
    for symbol,title in [('XAUUSDm','Gold'),('BTCUSDm','Bitcoin')]:
        m=db.execute("SELECT * FROM market WHERE symbol=?",(symbol,)).fetchone()
        cards.append("<article><small>"+symbol+"</small><h2>"+title+"</h2><p>"+(esc(m['headline']) if m else "Waiting for a published market update.")+"</p>"+("<small>Last candle · "+date(m['at'])+"</small>" if m else "")+"</article>")
    plan="<h2>"+("Premium" if paid else "Free membership")+"</h2><p>"+("Access through "+date(u['until']) if paid else "Premium includes Main and Scalp selection and Windows terminal pairing.")+"</p>"
    if mode=="preview":
        plan+="<small>Hosted preview. Checkout is disabled.</small>"
    else:
        plan+=form("/checkout",csrf,"",("Renew" if paid else "Get Premium")+f" · USDC equivalent of US${price} / 30 days")
        if mode=="demo":plan+="<small>Test checkout · No funds required</small>"
    controls="<h2>My bots</h2>"
    if paid:
        switches=""
        for key,title,description in [('main','Aurum Main','Higher-timeframe strategy · paper execution'),('scalp','Aurum Scalp','Gold M3/M5 Fibonacci signals · open the Scalp tab on your paired terminal')]:
            switches+=f"<label class='choice'><input type='checkbox' name='{key}' {'checked' if u[key] else ''}><span><b>{title}</b><small>{description}</small></span></label>"
        controls+=form("/preferences",csrf,switches,"Save bot choices")
    else:controls+="<p>Premium members can select Main, Scalp, or both.</p>"
    d=db.execute("SELECT * FROM devices WHERE uid=?",(u['id'],)).fetchone()
    terminal="<h2>MT5 connection</h2>"
    if d and d['token']:
        terminal+="<p>"+("Online" if time()-d['seen']<70 else "Offline")+" · "+esc(d['terminal'])+"</p><p>"+esc(d['detail'])+"</p><small>Last contact · "+date(d['seen'])+"</small>"+form("/unlink",csrf,"","Disconnect terminal")
    elif paid:terminal+="<p>Pair the connector on the Windows PC or VPS running your MT5 account.</p>"
    else:terminal+="<p>Available with Premium.</p>"
    if paid:terminal+=form("/new-code",csrf,"","Create pairing code")
    return page("Member dashboard",account+"<div class='grid'>"+''.join(cards)+"<article>"+plan+"</article><article>"+controls+"</article><article>"+terminal+"</article></div><section><h2>Payment history</h2>"+invoice_rows(db,u)+"</section>")


def admin_page(db,csrf):
    members=db.execute("""SELECT m.email,m.until,m.admin,d.seen FROM members m
       LEFT JOIN devices d ON m.id=d.uid ORDER BY m.id DESC""").fetchall()
    rows=[[esc(r['email']),('Premium' if r['until']>time() else 'Free'),date(r['until']),date(r['seen'])] for r in members]
    return page("Administration","<a href='/'>Return to dashboard</a><section><h2>Members</h2>"+
                table(["Email","Membership","Expires","Connector last seen"],rows)+"</section><section><h2>Crypto invoices</h2>"+
                invoice_rows(db)+"</section>")


def invoice_page(r,csrf,admin=False,review=None,demo=False):
    content=f"<p><a href='/'>Member dashboard</a></p><article><small>Premium · 30 days</small><h2>US${esc(r['usd'])} in USDC</h2><p>Status · {esc(r['status'])}</p>"
    if r['mode']=='demo':
        content+="<p>Simulated invoice. No payment address is issued.</p>"
        if demo and not r['paid']:
            content+=form("/simulate",csrf,f"<input type='hidden' name='id' value='{r['id']}'>","Simulate payment confirmation")
    elif r['address'] and not r['paid'] and r['status']=='waiting' and (r['expires'] or 0)>time():
        content+=f"<p>Send exactly <b>{esc(r['amount'])} USDC on Solana</b> before {date(r['expires'])}.</p><img width='172' height='172' alt='Solana receiving address' src='/qr?id={r['id']}'><p><code>{esc(r['address'])}</code></p>"
    elif r['status']=='partially_paid':
        content+="<p>The provider received a partial payment. Ask the administrator to review this invoice before sending more.</p>"
    elif r['status']=='waiting':
        content+="<p>This quote has expired. Check payment status if you already paid.</p>"
    if r['mode']=='live' and r['provider'] and not r['paid']:
        content+=form("/recheck",csrf,f"<input type='hidden' name='id' value='{esc(r['id'])}'>","Check payment")
    if admin:
        content+="<h2>Admin review</h2>"
        if review:content+="<p>"+esc(review['note'])+"</p>"
        content+=form("/review",csrf,f"<input type='hidden' name='id' value='{r['id']}'>"+field("Review note","note"),"Save note")
    return page("Crypto invoice",content+"<p><small>Invoice "+esc(r['id'])+"</small></p></article>")
