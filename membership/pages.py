import html
from datetime import datetime, timezone
from time import time
from urllib.parse import quote


def esc(value):
    return html.escape(str(value),quote=True)


def date(seconds):
    return datetime.fromtimestamp(seconds,timezone.utc).strftime("%d %b %Y %H:%M UTC") if seconds else "—"


# The member portal is server-rendered. No client scripts or trading credentials.
ICONS = {
    'LayoutDashboard': '<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect width="7" height="9" x="3" y="3" rx="1"/><rect width="7" height="5" x="14" y="3" rx="1"/><rect width="7" height="9" x="14" y="12" rx="1"/><rect width="7" height="5" x="3" y="16" rx="1"/></svg>',
    'Bot': '<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 8V4H8"/><rect width="16" height="12" x="4" y="8" rx="2"/><path d="M2 14h2"/><path d="M20 14h2"/><path d="M15 13v2"/><path d="M9 13v2"/></svg>',
    'Monitor': '<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect width="20" height="14" x="2" y="3" rx="2"/><line x1="8" x2="16" y1="21" y2="21"/><line x1="12" x2="12" y1="17" y2="21"/></svg>',
    'ChartCandlestick': '<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 5v4"/><rect width="4" height="6" x="7" y="9" rx="1"/><path d="M9 15v2"/><path d="M17 3v2"/><rect width="4" height="8" x="15" y="5" rx="1"/><path d="M17 13v3"/><path d="M3 3v16a2 2 0 0 0 2 2h16"/></svg>',
    'Wallet': '<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M19 7V4a1 1 0 0 0-1-1H5a2 2 0 0 0 0 4h15a1 1 0 0 1 1 1v4h-3a2 2 0 0 0 0 4h3a1 1 0 0 0 1-1v-2a1 1 0 0 0-1-1"/><path d="M3 5v14a2 2 0 0 0 2 2h15a1 1 0 0 0 1-1v-4"/></svg>',
    'ShieldCheck': '<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/></svg>',
    'Layers': '<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83z"/><path d="M2 12a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 12"/><path d="M2 17a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 17"/></svg>',
    'Bitcoin': '<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M11.767 19.089c4.924.868 6.14-6.025 1.216-6.894m-1.216 6.894L5.86 18.047m5.908 1.042-.347 1.97m1.563-8.864c4.924.869 6.14-6.025 1.215-6.893m-1.215 6.893-3.94-.694m5.155-6.2L8.29 4.26m5.908 1.042.348-1.97M7.48 20.364l3.126-17.727"/></svg>',
    'Zap': '<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 14a1 1 0 0 1-.78-1.63l9.9-10.2a.5.5 0 0 1 .86.46l-1.92 6.02A1 1 0 0 0 13 10h7a1 1 0 0 1 .78 1.63l-9.9 10.2a.5.5 0 0 1-.86-.46l1.92-6.02A1 1 0 0 0 11 14z"/></svg>',
    'ArrowRight': '<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14"/><path d="m12 5 7 7-7 7"/></svg>',
    'Radio': '<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M16.247 7.761a6 6 0 0 1 0 8.478"/><path d="M19.075 4.933a10 10 0 0 1 0 14.134"/><path d="M4.925 19.067a10 10 0 0 1 0-14.134"/><path d="M7.753 16.239a6 6 0 0 1 0-8.478"/><circle cx="12" cy="12" r="2"/></svg>',
    'Activity': '<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2"/></svg>',
    'History': '<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l4 2"/></svg>',
}


def icon(key):
    return ICONS[key]


def brand():
    return "<a class='brand' href='/'><img width='40' height='40' src='/icon-192.png' alt=''>Aurum</a>"


def document(title, body):
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<meta name='theme-color' content='#0c1016'><link rel='icon' href='/icon-192.png'>"
            "<link rel='stylesheet' href='/style.css'><title>"+esc(title)+" · Aurum Members</title>"
            "</head><body>"+body+"</body></html>")


def page(title,body):
    size="wide" if title=="Administration" else "narrow"
    return document(title,f"<header>{brand()}<a href='/'>Member dashboard</a></header>"
                    f"<main class='{size}'><h1>{esc(title)}</h1>{body}</main>")


def access_page(csrf,signup=False,error=None):
    title="Create your account" if signup else "Welcome back"
    subtitle="Follow Gold and Bitcoin with a free account. No payment details required." if signup else "Use your Aurum member email and password. Keep your MT5 credentials on your PC."
    fields=field("Email","email","email",attrs="autocomplete='username' autocapitalize='none' spellcheck='false'")
    if signup:
        fields+=field("Password","password","password",attrs="minlength='12' maxlength='200' autocomplete='new-password' aria-describedby='pw-help'")
        fields+="<small id='pw-help'>Use 12–200 characters and a unique password.</small>"
        action=form("/signup",csrf,fields,"Create free account")
        link="Already a member? <a href='/'>Sign in</a>"
    else:
        fields+=field("Password","password","password",attrs="maxlength='200' autocomplete='current-password'")
        opened=" open" if error and "authenticator" in str(error).lower() else ""
        fields+=f"<details{opened}><summary>Administrator sign-in</summary>"
        fields+=field("Authenticator code","otp","text",False,"autocomplete='one-time-code' inputmode='numeric' maxlength='6' pattern='[0-9]{6}'")+"</details>"
        action=form("/login",csrf,fields,"Sign in")
        link="New to Aurum? <a href='/?view=signup'>Create an account</a>"
    notice=f"<p class='warning' role='alert'>{esc(error)}</p>" if error else ""
    return document(title,f"""<main class="access"><article>{brand()}<small class="kicker">Member portal</small>
        <h1>{title}</h1><p>{subtitle}</p>{notice}{action}<p class="foot">{link}</p>
        </article></main>""")


def pairing_page(code):
    return page("Pair MT5",f"""<article><small class="kicker">One-time pairing code</small>
        <code>{esc(code)}</code><p>Use this private code within 10 minutes. Keep it on your own devices.</p>
        <ol><li>On the PC running MT5, check the account and disarm Aurum.</li>
        <li>Open <b>Pair-Member-Terminal.cmd</b> in your Aurum folder.</li>
        <li>Enter this portal’s address, then the code above. Keep the connector running.</li></ol>
        <p>Pairing replaces the previous connection and resets both selections.</p>
        <a class="button" href="/?view=terminal">Check connection</a></article>""")


ROUTES = {
    "overview": ("Overview","LayoutDashboard","Your membership, saved choices and Windows connection"),
    "bots": ("My bots","Bot","Select paper trading and signal preferences"),
    "terminal": ("MT5 connection","Monitor","Pair and manage your Windows connector"),
    "markets": ("Markets","ChartCandlestick","Published updates from completed 15-minute candles"),
    "billing": ("Membership","Wallet","Plan, renewal and payment history"),
}


def link(view):
    return "/" if view=="overview" else "/?view="+view


def navigation(u,csrf,view):
    links=""
    for key,(label,glyph,_) in ROUTES.items():
        active=" aria-current='page'" if key==view else ""
        links+=f"<a href='{link(key)}'{active}>{icon(glyph)}{label}</a>"
    if u["admin"]:
        links+="<a href='/admin'>"+icon("ShieldCheck")+"Administration</a>"
    return f"""<aside>{brand()}<small class="kicker">Member portal</small>
        <nav aria-label="Member navigation">{links}</nav>
        <footer><span>{esc(u['email'])}</span>{form('/logout',csrf,'','Sign out')}</footer></aside>"""


def metric(glyph,label,value,detail):
    return f"<article class='metric'><small class='kicker'>{icon(glyph)}{label}</small><strong>{esc(value)}</strong><small>{esc(detail)}</small></article>"


def markets(db):
    cards=[]
    for symbol,title,glyph in [('XAUUSDm','Gold','Layers'),('BTCUSDm','Bitcoin','Bitcoin')]:
        m=db.execute("SELECT * FROM market WHERE symbol=?",(symbol,)).fetchone()
        caption="M15 close · "+date(m['at']) if m else "No published candle"
        text=esc(m['headline']) if m else "Waiting for the next published market update."
        cards.append(f"""<article class="market"><h3>{icon(glyph)}{title}<small>{symbol}</small></h3>
            <p>{text}</p><small>{caption}</small></article>""")
    return "<div class='grid'>"+''.join(cards)+"</div>"


def bot_panel(u,csrf,paid,paired,editable):
    choices=""
    for key,title,glyph,description in [
        ('main','Aurum Main','Bot','Gold and Bitcoin · Paper trading'),
        ('scalp','Aurum Scalp','Zap','Gold and Bitcoin · Scalp signals')]:
        saved=paid and bool(u[key])
        text=f"<span class='tile'>{icon(glyph)}</span><span><b>{title}</b><small>{description}</small></span>"
        if editable and paid and paired:
            checked=" checked" if saved else ""
            choices+=f"<label class='choice'>{text}<input type='checkbox' name='{key}'{checked}></label>"
        else:
            state=("Selected" if saved else "Off") if paid else "Premium"
            choices+=f"<div class='choice'>{text}<span class='badge {'ok' if saved else ''}'>{state}</span></div>"
    if editable and paid and paired:
        choices=form("/preferences",csrf,choices,"Save bot choices")
    elif paid and not paired:
        choices+="<a class='jump' href='/?view=terminal'>Pair a terminal "+icon("ArrowRight")+"</a>"
    elif paid:
        choices+="<a class='jump' href='/?view=bots'>Manage choices "+icon("ArrowRight")+"</a>"
    else:
        choices+="<a class='jump' href='/?view=billing'>Explore Premium "+icon("ArrowRight")+"</a>"
    if paid:
        choices+="<h3>Premium desktop tools</h3>"
        for title,glyph,detail in [
            ("Instant Scalp","Zap","Gold and Bitcoin · MT5 demo entries"),
            ("Chart Studio","ChartCandlestick","Drawing alerts · Approve each MT5 demo entry"),
            ("Aurum Trendline","Layers","M1, M15 and H1 · Research only")]:
            choices+=f"<div class='choice'><span class='tile'>{icon(glyph)}</span><span><b>{title}</b><small>{detail}</small></span><span class='badge ok'>Premium</span></div>"
        choices+="<p class='fine'>Use the paired desktop for these tools. Instant Scalp requires separate demo arming.</p>" if paired else "<p class='fine'>Pair your terminal to use these tools.</p>"
    if not paid:
        note="Premium unlocks bot selection and terminal pairing."
    elif not paired:
        note="Pairing starts with both choices off. You can select them after pairing."
    else:
        note="These are saved choices. Check the connector report for applied settings."
    return f"<article><h2>{icon('Bot')}My bots</h2>{choices}<p class='fine'>{note}</p></article>"


def terminal_panel(d,csrf,paid,status,full):
    paired=d and d['token']
    online=status=='Online'
    title=f"<h2>{icon('Monitor')}MT5 connection<span class='badge {'ok' if online else ''}'>{status}</span></h2>"
    if paired:
        body=f"""<small>Paired terminal</small><h3>{esc(d['terminal'])}</h3>
            <div class="report"><small>Last connector report</small><p>{esc('Awaiting first sync' if status=='Awaiting sync' else d['detail'] or 'No details reported')}</p></div>
            <small>Last contact · {date(d['seen'])}</small>"""
        if not paid:
            body+="<p>Premium has ended. Saved bot controls are inactive.</p>"
        elif not online:
            body+="<p>Open Start-Member-Connector.cmd on the paired PC and refresh this page.</p>"
    elif paid:
        body="<p>Connect the Windows PC running Aurum and MT5. Once paired, you can save your choices in My bots.</p>"
    else:
        body="<p>Connect one Windows terminal with Premium. You can still read market updates on the free plan.</p>"
    if not full:
        body+=f"<a class='jump' href='/?view=terminal'>Connection details {icon('ArrowRight')}</a>"
    else:
        if paid:
            body+="<p>Pairing a replacement disconnects the previous terminal and clears both bot choices.</p>"
            body+=form("/new-code",csrf,"","Create pairing code")
        else:
            body+="<a class='jump' href='/?view=billing'>View membership</a>"
        if paired:
            body+="<details><summary>Disconnect terminal</summary><p>This revokes the connector and clears both saved choices. It does not close MT5 positions.</p>"+form("/unlink",csrf,"","Disconnect terminal")+"</details>"
    return "<article>"+title+body+"</article>"


def membership(u,csrf,paid,mode,price):
    import stripe_checkout as stripe
    name="Premium" if paid else "Free membership"
    if paid:
        expiry="Premium ends "+date(u['until'])+". Renewing adds 30 days to this date."
    elif u['until']:
        expiry="Premium ended "+date(u['until'])+". Market updates remain available. After renewing, select your bots again."
    else:
        expiry="Your free plan includes published Gold and Bitcoin updates."
    action="Renew Premium" if paid else "Get Premium"
    if mode=="preview":
        checkout="<p>Checkout is disabled on this preview.</p>"
    elif mode=='demo' and stripe.configured():
        checkout="<p>Stripe test mode · UK cards · No real charge or automatic renewal.</p>"
        checkout+=form('/checkout',csrf,"<input type='hidden' name='method' value='stripe_test'>",f"Test Stripe checkout · £{stripe.pence()/100:.2f}")
    elif mode=='demo' and not stripe.simulator():
        checkout="<p class='report'>Stripe requires a valid test key. Checkout disabled.</p>"
    elif mode=="demo":
        checkout="<p class='report'>Stripe test key missing. Local simulation only. No funds are required.</p>"+form("/checkout",csrf,"","Create test invoice")
    else:
        checkout=form("/checkout",csrf,"<input type='hidden' name='method' value='crypto'>",action+" · USDC on Solana")
    display_price=f"£{stripe.pence()/100:.2f} test" if mode=='demo' and stripe.configured() else "US$"+esc(price)
    return f"""<div class="grid"><article><h2>{icon('ShieldCheck')}Current plan</h2>
        <h3>{name}</h3><p>{expiry}</p><small>{esc(u['email'])}</small>
        <a class="jump" href="{link('bots' if paid else 'markets')}">{'My bots' if paid else 'View markets'} {icon('ArrowRight')}</a></article>
        <article class="offer"><h2>{icon('Wallet')}Premium</h2><h3>{display_price} <small>/ 30 days</small></h3>
        <small>One-time payment · No automatic renewal</small>
        <ul><li>Main paper trading and Scalp signals</li><li>Premium desktop tools</li><li>One paired Windows terminal</li></ul>
        {checkout}</article></div>"""


def guidance(paid,expired,status,count):
    if expired:
        title,detail,action,target=("Premium has ended","Market updates are still available. Renew and reselect your bots to resume connector controls.","Review membership","billing")
    elif not paid:
        title,detail,action,target=("Follow Gold and Bitcoin","Your free account includes 15-minute candle updates. Premium adds Windows pairing and bot controls.","View markets","markets")
    elif status=="Not paired":
        title,detail,action,target=("Pair your Windows PC","Sign in to MT5 on the PC running Aurum. Use a private, single-use code to link that account.","Set up MT5","terminal")
    elif status=="Awaiting sync":
        title,detail,action,target=("Waiting for the first report","Pairing succeeded. Start the connector on the paired PC, then refresh to check its report.","Check connection","terminal")
    elif status=="Offline":
        title,detail,action,target=("Check your connection","Your last report is out of date. Verify MT5 and the connector on the paired PC. Your choices are saved.","View connection","terminal")
    elif not count:
        title,detail,action,target=("Both choices are off","Select Main paper trading or Scalp signals when you’re ready. Review the connector report after saving.","Choose bots","bots")
    else:
        title,detail,action,target=("Check your saved choices","Compare the latest connector report with your selections. An online connector can still report a problem.","Review choices","bots")
    return f"""<section class="guide"><div><h2>{title}</h2><p>{detail}</p></div>
        <a class="button" href="{link(target)}">{action} {icon('ArrowRight')}</a></section>"""


def dashboard(db,u,csrf,mode,price,view="overview",saved=False):
    if view not in ROUTES:view="overview"
    now=time()
    paid=u['until']>now
    d=db.execute("SELECT * FROM devices WHERE uid=?",(u['id'],)).fetchone()
    paired=bool(d and d['token'])
    status="Not paired"
    if paired:
        status="Online" if 0<=now-d['seen']<70 else "Offline"
        if not d['seen'] or d['detail']=="Connected":
            status="Awaiting sync"
    plan="Premium" if paid else "Free"
    title,_,subtitle=ROUTES[view]
    body=""
    if view=="overview":
        count=int(bool(u['main']))+int(bool(u['scalp'])) if paid else 0
        body="<div class='metrics'>"+metric('ShieldCheck','Membership',plan,'Until '+date(u['until']) if paid else 'Market access')
        body+=metric('Layers','Saved switches',f'{count} of 2','Saved selections' if paid else 'Premium feature')
        body+=metric('Radio','Connector',status,'Last contact '+date(d['seen']) if paired else 'Windows terminal')+"</div>"
        body+=guidance(paid,bool(u['until'] and not paid),status,count)
        body+="<div class='grid'>"+bot_panel(u,csrf,paid,paired,False)+terminal_panel(d,csrf,paid,status,False)+"</div>"
        body+="<div class='row'><h2>"+icon('Activity')+"Market updates</h2><a href='/?view=markets'>View markets →</a></div>"+markets(db)
    elif view=="bots":
        if saved and paid and paired:
            body="<p class='notice' role='status'>Choices saved. Check the next connector report to confirm which settings were applied.</p>"
        body+="<div class='grid'>"+bot_panel(u,csrf,paid,paired,True)+terminal_panel(d,csrf,paid,status,False)+"</div>"
        body+="<article><h2>How choices work</h2><p>Save your Main and Scalp selections here. Additional Premium tools use desktop controls. Keep the connector running and refresh to see its next report. Main uses paper mode. Scalp sends signals to the paired dashboard. Broker orders require separate controls on your Windows PC.</p></article>"
    elif view=="terminal":
        body="<div class='grid'>"+terminal_panel(d,csrf,paid,status,True)+"""<article>
            <h2>Connect your PC</h2><ol><li>Sign in to MT5 and check the account. Disarm the local bot and disable order sending.</li>
            <li>Create a code here. Open <b>Pair-Member-Terminal.cmd</b> on Windows and enter this portal’s address and the code.</li>
            <li>Keep the connector running. Refresh this page to check its report, then save your choices in <a href="/?view=bots">My bots</a>.</li></ol>
            <p>For later sessions use <b>Start-Member-Connector.cmd</b>. Online means the connector checked in within 70 seconds. Review its report for any errors.</p></article></div>"""
    elif view=="markets":
        body=markets(db)+"<article><h2>Reading the updates</h2><p>Each update describes the latest published 15-minute candle. Check its time in UTC. These are market observations, not live quotes or instructions to trade.</p></article>"
    else:
        body=membership(u,csrf,paid,mode,price)+"<article><h2>"+icon('History')+"Payment history</h2>"+invoice_rows(db,u)+"</article>"
    label={"demo":"Test billing","preview":"Preview"}.get(mode,"")
    tag=f"<span class='badge'>{label}</span>" if label else ""
    return document(title,navigation(u,csrf,view)+f"""<main class="workspace">
        <div class="row"><div><h1>{title}</h1><p>{subtitle}</p></div>{tag}</div>
        {body}<small class="stamp">Updated {date(now)} · <a href="{link(view)}">Refresh</a></small></main>""")



def field(label,name,kind="text",required=True,attrs=""):
    return f"<label>{esc(label)}<input type='{kind}' name='{name}' {'required' if required else ''} {attrs}></label>"


def form(path,csrf,fields,action):
    return f"<form method='post' action='{path}'><input type='hidden' name='csrf' value='{esc(csrf)}'>{fields}<button>{esc(action)}</button></form>"


def table(headers,rows):
    if not rows:return "<p class='empty'>No records yet.</p>"
    return "<div class='scroll'><table><thead><tr>"+''.join("<th>"+esc(h)+"</th>" for h in headers)+"</tr></thead><tbody>"+''.join(
        "<tr>"+''.join("<td>"+c+"</td>" for c in row)+"</tr>" for row in rows)+"</tbody></table></div>"


def invoice_amount(r):
    return f"£{int(r['amount'])/100:.2f} · Stripe test" if r['mode']=='stripe_test' else 'US$'+esc(r['usd'])


def invoice_rows(db,user=None):
    sql="SELECT i.*,m.email FROM invoices i JOIN members m ON m.id=i.uid"
    args=()
    if user:
        sql+=" WHERE i.uid=?"
        args=(user["id"],)
    items=db.execute(sql+" ORDER BY created DESC LIMIT 100",args).fetchall()
    return table(["Invoice","Account","Amount","Status","Created"],[
        [f"<a href='/invoice?id={r['id']}'>{r['id'][:10]}</a>",esc(r["email"]),invoice_amount(r),esc(r["status"]),date(r["created"])] for r in items])


def admin_page(db,csrf):
    members=db.execute("""SELECT m.email,m.until,m.admin,d.seen FROM members m
       LEFT JOIN devices d ON m.id=d.uid ORDER BY m.id DESC""").fetchall()
    rows=[[esc(r['email']),('Premium' if r['until']>time() else 'Free'),date(r['until']),date(r['seen'])] for r in members]
    return page("Administration","<section><h2>Members</h2>"+
                table(["Email","Membership","Expires","Connector last seen"],rows)+"</section><section><h2>Payment invoices</h2>"+
                invoice_rows(db)+"</section>")


def invoice_page(r,csrf,admin=False,review=None,demo=False):
    content=f"<article><small>Premium · 30 days</small><h2>{invoice_amount(r)}</h2><p>Status · {esc(r['status'])}</p>"
    if r['mode']=='stripe_test':
        import stripe_checkout as stripe
        content+="<p>Stripe sandbox · Test cards only · No real money.</p>"
        if r['paid']:
            content+="<p>Payment verified. Your test Premium membership has been extended by 30 days.</p><a href='/?view=bots'>Open My bots</a>"
        elif r['provider']:
            if r['status']=='waiting' and (r['expires'] or 0)>time() and stripe.valid_link(r['address']):
                content+=f"<p><a class='jump' href='{esc(r['address'])}'>Continue to Stripe Checkout →</a></p>"
            content+=form('/recheck',csrf,f"<input type='hidden' name='id' value='{esc(r['id'])}'>","Verify Stripe payment")
        else:
            content+="<p>Return to Membership to retry checkout.</p>"
    elif r['mode']=='demo':
        content+="<p>Simulated invoice. No payment address is issued.</p>"
        if r['paid']:
            content+="<p class='notice'>Simulation complete. This invoice added 30 days of test Premium.</p>"
        elif demo:
            content+=form("/simulate",csrf,f"<input type='hidden' name='id' value='{r['id']}'>","Simulate payment confirmation")
    elif r['paid'] and r['status']=='paid':
        content+="<p class='notice'>Payment verified. This invoice added 30 days of Premium.</p>"
    elif r['address'] and not r['paid'] and r['status']=='waiting' and (r['expires'] or 0)>time():
        content+=f"<p>Send exactly <b>{esc(r['amount'])} USDC on Solana</b> before {date(r['expires'])}.</p><img width='172' height='172' alt='Solana receiving address' src='/qr?id={r['id']}'><p><code>{esc(r['address'])}</code></p>"
    elif r['status']=='partially_paid':
        content+="<p>The provider received a partial payment. Ask the administrator to review this invoice before sending more.</p>"
    elif r['status']=='waiting':
        content+="<p>This quote has expired. Check payment status if you already paid.</p>"
    elif r['status'] in ('needs review','wrong_asset_confirmed','refund review'):
        content+="<p class='warning'>This invoice needs review. Contact the administrator with the invoice ID before taking further action.</p>"
    elif r['status'] in ('confirming','confirmed','sending'):
        content+="<p>Payment is processing. Check again later. Do not send another payment.</p>"
    if r['mode']=='live' and r['provider'] and not r['paid']:
        content+=form("/recheck",csrf,f"<input type='hidden' name='id' value='{esc(r['id'])}'>","Check payment")
    if admin:
        content+="<h2>Admin review</h2>"
        if review:content+="<p>"+esc(review['note'])+"</p>"
        content+=form("/review",csrf,f"<input type='hidden' name='id' value='{r['id']}'>"+field("Review note","note"),"Save note")
    content+="<a class='jump' href='/?view=billing'>Back to membership</a>"
    return page("Premium invoice",content+"<p><small>Invoice "+esc(r['id'])+"</small></p></article>")

