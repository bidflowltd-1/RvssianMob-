"""Local, read-only prospective research. No MT5 order API is imported.
Quotes are sampled, not tick-complete; simulated outcomes are NOT executions.
Each setup is an independent diagnostic, not an additive portfolio return.
"""
import json
import queue
import sqlite3
import threading
import time
from math import isfinite
from statistics import median
from collections import Counter, defaultdict
from market_risk import PROFILES
import forward_validation

VERSION="prospective-v1.2"
MAX_SIGNAL_AGE=120
MAX_QUOTE_AGE=10
MAX_GAP=30
HOLD=6*3600
MARKETS=("XAUUSDm","BTCUSDm")
SCHEMA="""
CREATE TABLE IF NOT EXISTS quotes(
 account INTEGER, server TEXT, symbol TEXT, minute INTEGER, tick REAL, spread_bps REAL,
 PRIMARY KEY(account,server,symbol,minute));
CREATE TABLE IF NOT EXISTS observations(
 account INTEGER, server TEXT, symbol TEXT, bar INTEGER, setup TEXT,
 observed REAL, payload TEXT, status TEXT, reason TEXT, side INTEGER,
 entry REAL, stop REAL, target REAL, risk REAL, last_tick REAL,
 exit REAL, resolved REAL, r REAL, max_fav REAL DEFAULT 0, max_adv REAL DEFAULT 0,
 filtered INTEGER DEFAULT 0,
 PRIMARY KEY(account,server,symbol,bar,setup));
CREATE INDEX IF NOT EXISTS observations_status ON observations(status);
CREATE TABLE IF NOT EXISTS coverage_minutes(
 account INTEGER, server TEXT, symbol TEXT, minute INTEGER, status TEXT,
 PRIMARY KEY(account,server,symbol,minute));
CREATE TABLE IF NOT EXISTS decision_coverage(
 account INTEGER, server TEXT, symbol TEXT, bar INTEGER, status TEXT, delay REAL,
 PRIMARY KEY(account,server,symbol,bar));
CREATE TABLE IF NOT EXISTS fills(
 account INTEGER, server TEXT, symbol TEXT, deal INTEGER, observed REAL,
 requested REAL, filled REAL, adverse_bps REAL,
 PRIMARY KEY(account,server,deal));
"""

def valid_quote(report,symbol,now):
    if report.get("error") or report.get("stale") or not report.get("account") or not report.get("server"):
        return None
    q=report.get("quotes",{}).get(symbol,{})
    try:
        bid,ask,t=float(q["bid"]),float(q["ask"]),float(q["time_msc"])/1000
        if all(map(isfinite,(bid,ask,t))) and bid>0 and ask>=bid and -2<=now-t<=MAX_QUOTE_AGE:
            return bid,ask,t
    except (KeyError,TypeError,ValueError):pass
    return None

def quote_status(report,symbol,now):
    if report.get("error"):return "reader error"
    if report.get("stale"):return "reader stale"
    if not report.get("account") or not report.get("server"):return "account unavailable"
    q=report.get("quotes",{}).get(symbol,{})
    if valid_quote(report,symbol,now):return "fresh"
    if q.get("error"):return "symbol quote unavailable"
    try:
        t=float(q["time_msc"])/1000
        if t>now+2:return "future quote timestamp"
        if now-t>MAX_QUOTE_AGE:return "old quote timestamp"
    except (KeyError,TypeError,ValueError):pass
    return "invalid quote"

def mark_minute(db,account,server,symbol,now,status):
    # Fresh means at least one fresh sample in the minute, not continuous coverage.
    db.execute("""INSERT INTO coverage_minutes VALUES(?,?,?,?,?)
       ON CONFLICT(account,server,symbol,minute) DO UPDATE SET status=excluded.status
       WHERE coverage_minutes.status!='fresh'""",(account,server,symbol,int(now//60),status))

def mark_decision(db,message,status,now):
    db.execute("""INSERT INTO decision_coverage VALUES(?,?,?,?,?,?)
       ON CONFLICT(account,server,symbol,bar) DO UPDATE SET status=excluded.status,delay=excluded.delay
       WHERE decision_coverage.status!='observed'""",
       (message["account"],message["server"],message["symbol"],message["bar"],status,now-message["bar"]-900))

def process_pending(db,pending,report,now):
    """Retry temporary quote failures only within the original fresh-decision window."""
    completed=0
    missed=0
    for key,message in list(pending.items()):
        age=now-message["bar"]-900
        if age>MAX_SIGNAL_AGE or age<0:
            mark_decision(db,message,"expired before fresh quote",now)
            pending.pop(key)
            missed+=1
        elif (report.get("account") and report.get("server") and
              (message["account"],message["server"])!=(report["account"],report["server"])):
            mark_decision(db,message,"account changed before observation",now)
            pending.pop(key)
            missed+=1
        elif observe(db,message,report,now):
            original=db.execute("SELECT MIN(observed) FROM observations WHERE account=? AND server=? AND symbol=? AND bar=?",
                                tuple(message[k] for k in ("account","server","symbol","bar"))).fetchone()[0]
            mark_decision(db,message,"observed",original if original is not None else now)
            pending.pop(key)
            completed+=1
    return completed,missed

def open_db(path):
    db=sqlite3.connect(path,timeout=2)
    db.row_factory=sqlite3.Row
    db.executescript(SCHEMA)
    forward_validation.init(db,time.time())
    return db

def quote_sample(db,report,symbol,q,now):
    bid,ask,t=q
    db.execute("INSERT OR IGNORE INTO quotes VALUES(?,?,?,?,?,?)",
               (report["account"],report["server"],symbol,int(now//60),t,(ask-bid)/((ask+bid)/2)*10000))

def observe(db,message,report,now):
    account,server,symbol,bar=(message[k] for k in ("account","server","symbol","bar"))
    if (account,server)!=(report.get("account"),report.get("server")) or symbol not in MARKETS:
        return False
    if not 0<=now-(bar+900)<=MAX_SIGNAL_AGE:return False
    q=valid_quote(report,symbol,now)
    if q is None:return False
    bid,ask,t=q
    if t<bar+900:return False
    new_candle=db.execute("SELECT 1 FROM observations WHERE account=? AND server=? AND symbol=? AND bar=? LIMIT 1", (account,server,symbol,bar)).fetchone() is None
    profile=PROFILES["gold" if symbol=="XAUUSDm" else "btc"]
    for item in message["setups"]:
        plan=item.get("plan") or {}
        side=plan.get("direction")
        status,reason="rejected",item.get("reason","No raw setup")
        entry=stop=target=risk=None
        filtered=0
        if side in (-1,1):
            entry=ask if side>0 else bid
            stop=plan.get("stop")
            atr=plan.get("atr")
            zone=plan.get("zone",[])
            if (stop is not None and atr is not None and len(zone)==2
                    and all(map(isfinite,(stop,atr,*zone))) and atr>0):
                risk=side*(entry-stop)
                if risk>0 and zone[0]<=entry<=zone[1]:
                    target=entry+side*2*risk
                    # Paper entry at actually observed executable side; spread is captured in exits.
                    cost_proxy=(ask-bid)/risk+.02
                    decision_width=side*(item["close"]-stop)/atr
                    filtered=int(bool(item.get("aligned")) and
                                 profile["min_atr"]<=decision_width<=4. and cost_proxy<=profile["cap"])
                    status,reason="open","sampled quote paper entry"
                else:reason="observed quote outside zone or invalid risk"
            else:reason="invalid plan"
        payload=dict(item,quote_bid=bid,quote_ask=ask,quote_tick=t)
        db.execute("""INSERT OR IGNORE INTO observations
          (account,server,symbol,bar,setup,observed,payload,status,reason,side,entry,stop,target,risk,last_tick,filtered)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
          (account,server,symbol,bar,item["setup"],now,json.dumps(payload,allow_nan=False),status,reason,
           side,entry,stop,target,risk,t,filtered))
    if new_candle:forward_validation.register(db,message,now)
    return True

def settle(db,report,now):
    # Only the original connected account may supply a quote for an open record.
    for row in db.execute("SELECT * FROM observations WHERE status='open'").fetchall():
        key=(row["account"],row["server"],row["symbol"],row["bar"],row["setup"])
        q=valid_quote(report,row["symbol"],now) if (row["account"],row["server"])==(report.get("account"),report.get("server")) else None
        def censor(reason):
            db.execute("""UPDATE observations SET status='censored',reason=?,resolved=?
                         WHERE account=? AND server=? AND symbol=? AND bar=? AND setup=?""",(reason,now,*key))
        if now-row["last_tick"]>MAX_GAP:
            reason=("account changed" if report.get("account") and report.get("server") and
                    (row["account"],row["server"])!=(report["account"],report["server"])
                    else quote_status(report,row["symbol"],now))
            censor("quote observation gap; outcome unknown: "+("fresh quote after interruption" if reason=="fresh" else reason))
            continue
        if q is None:continue
        bid,ask,t=q
        if t<=row["last_tick"]:continue
        if t-row["last_tick"]>MAX_GAP:
            censor("quote observation gap; outcome unknown")
            continue
        price=bid if row["side"]>0 else ask
        r=row["side"]*(price-row["entry"])/row["risk"]
        fav=max(row["max_fav"],r)
        adv=max(row["max_adv"],-r)
        reason=("stop observed" if r<=-1 else "target observed" if r>=2 else
                "six-hour timeout" if t>=row["observed"]+HOLD else None)
        if reason:
            # Use observed quote, not a fictitious fill at a crossed stop or target.
            db.execute("""UPDATE observations SET status='resolved',reason=?,exit=?,resolved=?,r=?,
                         last_tick=?,max_fav=?,max_adv=? WHERE account=? AND server=? AND symbol=? AND bar=? AND setup=?""",
                       (reason,price,t,r,t,fav,adv,*key))
        else:
            db.execute("""UPDATE observations SET last_tick=?,max_fav=?,max_adv=?
                         WHERE account=? AND server=? AND symbol=? AND bar=? AND setup=?""",(t,fav,adv,*key))

def record_fill(db,detail,now):
    # Existing execution log reports requested and returned entry prices.
    # No order requests are sent or changed by this module.
    if detail.get("mode")!="live" or not detail.get("deal"):return
    request=detail.get("request") or {}
    symbol=request.get("symbol")
    if symbol not in MARKETS or request.get("type") not in (0,1):return
    try:
        account=int(detail["account"]);server=detail["server"]
        requested=float(request["price"]);filled=float(detail["fill_price"])
        deal=int(detail["deal"])
        if not server or not all(map(isfinite,(requested,filled))) or min(requested,filled)<=0:return
    except (KeyError,ValueError,TypeError):return
    adverse=(filled-requested)*(1 if request["type"]==0 else -1)/requested*10000
    db.execute("INSERT OR IGNORE INTO fills VALUES(?,?,?,?,?,?,?,?)",
               (account,server,symbol,deal,now,requested,filled,adverse))

def summary(db,account,server,symbol,now):
    key=(account,server,symbol)
    quotes=db.execute("""SELECT minute,spread_bps FROM quotes WHERE account=? AND server=? AND symbol=?
                         AND minute>=? ORDER BY minute""",(*key,int((now-7*86400)//60))).fetchall()
    spreads=sorted(x["spread_bps"] for x in quotes)
    sessions=defaultdict(list)
    for q in quotes:sessions[(q["minute"]//60%24)//8].append(q["spread_bps"])
    rows=db.execute("SELECT * FROM observations WHERE account=? AND server=? AND symbol=? ORDER BY observed",key).fetchall()
    counts=Counter(r["status"] for r in rows)
    reasons=Counter(r["reason"] for r in rows if r["status"] in ("rejected","censored"))
    groups=defaultdict(list)
    qualification=Counter()
    blocked=Counter()
    for r in rows:
        data=json.loads(r["payload"])
        qualification["raw directional"]+=int(r["side"] in (-1,1))
        qualification["H1/H4 aligned"]+=int(bool(data.get("aligned")))
        qualification["historical forecast qualified"]+=int(bool(data.get("forecast_qualified")))
        qualification["cost and risk filtered quote entries"]+=int(bool(r["filtered"]))
        if not data.get("forecast_qualified"):blocked[data.get("reason","not qualified")]+=1
        if r["status"]=="resolved":
            groups["all raw quote entries"].append(r["r"])
            if data.get("aligned"):groups["H1/H4 aligned"].append(r["r"])
            if data.get("forecast_qualified"):groups["historical forecast qualified"].append(r["r"])
            if r["filtered"]:groups["cost and risk filtered"].append(r["r"])
    fills=db.execute("SELECT adverse_bps FROM fills WHERE account=? AND server=? AND symbol=?",key).fetchall()
    slip=[r[0] for r in fills]
    minutes=db.execute("SELECT minute,status FROM coverage_minutes WHERE account=? AND server=? AND symbol=? AND minute>=? ORDER BY minute",(*key,int((now-7*86400)//60))).fetchall()
    coverage=Counter(r["status"] for r in minutes)
    decisions=db.execute("SELECT status,delay FROM decision_coverage WHERE account=? AND server=? AND symbol=?",key).fetchall()
    delays=[r["delay"] for r in decisions if r["status"]=="observed"]
    decision_counts=Counter(r["status"] for r in decisions)
    return_coverage=dict(minutes=dict(coverage),monitored_minutes=len(minutes),
                         unmonitored_minutes=minutes[-1]["minute"]-minutes[0]["minute"]+1-len(minutes) if minutes else None,
                         decisions=dict(decision_counts),median_decision_delay_seconds=median(delays) if delays else None)
    validation=forward_validation.score(db,account,server,symbol,now)
    return dict(version=VERSION,updated_at=now,validation=validation,first_observed=rows[0]["observed"] if rows else None,
                coverage=return_coverage,counts=dict(counts),reasons=dict(reasons),qualification=dict(qualification),blocked_reasons=dict(blocked),observed_candles=len({r["bar"] for r in rows}),
                last_observed=rows[-1]["observed"] if rows else None,
                spreads=dict(samples=len(spreads),median_bps=median(spreads) if spreads else None,
                             p90_bps=spreads[int(.9*(len(spreads)-1))] if spreads else None,
                             sessions=[dict(session=f"{k*8:02d}-{(k+1)*8:02d} UTC",samples=len(v),median_bps=median(v))
                                       for k,v in sorted(sessions.items())]),
                paper={k:dict(resolved=len(v),mean_r=sum(v)/len(v),wins=sum(x>0 for x in v)) for k,v in groups.items()},
                execution=dict(fills=len(slip),median_adverse_bps=median(slip) if slip else None),
                note="Independent sampled-quote outcomes, overlapping setups; no portfolio total. Spread included; commissions, swap and slippage not applied to paper results. Gaps censored; no retroactive observations.")

class Observer:
    def __init__(self,path,feed):
        self.path=path;self.feed=feed
        self.queue=queue.Queue(maxsize=128)
        self.stop=threading.Event()
        self.lock=threading.Lock()
        self.reports={}
        self.error=None
        self.dropped=0
        self.missed=0
        self.thread=threading.Thread(target=self.run,daemon=True)
    def start(self):self.thread.start()
    def submit(self,kind,data):
        try:self.queue.put_nowait((kind,data));return True
        except queue.Full:
            self.dropped+=1
            return False
    def read(self,account,server,symbol):
        with self.lock:
            return dict(self.reports.get((account,server,symbol),{}),error=self.error,dropped_messages=self.dropped,missed_decisions=self.missed)
    def close(self):
        self.stop.set();self.thread.join(timeout=3)
    def run(self):
        db=None
        last_summary=0
        pending={}
        last_account=None
        last_minute={}
        try:
            db=open_db(self.path)
            while not self.stop.is_set():
                try:
                    now=time.time()
                    report=self.feed.read()
                    with db:
                        settle(db,report,now)
                        if report.get("account") and report.get("server"):
                            last_account=(report["account"],report["server"])
                        for symbol in MARKETS:
                            q=valid_quote(report,symbol,now)
                            if q:quote_sample(db,report,symbol,q,now)
                            if last_account:
                                status=quote_status(report,symbol,now)
                                key=(*last_account,symbol)
                                minute=int(now//60)
                                old=last_minute.get(key)
                                if old!=(minute,"fresh") and old!=(minute,status):
                                    mark_minute(db,*key,now,status)
                                    last_minute[key]=(minute,status)
                        for _ in range(128):
                            try:kind,data=self.queue.get_nowait()
                            except queue.Empty:break
                            if kind=="decision":
                                key=tuple(data[k] for k in ("account","server","symbol","bar"))
                                pending.setdefault(key,data)
                            elif kind=="coverage":
                                mark_decision(db,data,data["status"],now)
                            elif kind=="fill":record_fill(db,data,now)
                        _,missed=process_pending(db,pending,report,now)
                        self.missed+=missed
                        if now-last_summary>=15:
                            db.execute("DELETE FROM quotes WHERE minute<?",(int((now-30*86400)//60),))
                            db.execute("DELETE FROM coverage_minutes WHERE minute<?",(int((now-30*86400)//60),))
                            if last_account:
                                account,server=last_account
                                results={(account,server,s):summary(db,account,server,s,now) for s in MARKETS}
                                with self.lock:self.reports=results
                            last_summary=now
                    with self.lock:self.error=None
                except Exception as exc:
                    with self.lock:self.error=type(exc).__name__+": "+str(exc)
                self.stop.wait(1)
        except Exception as exc:
            with self.lock:self.error=type(exc).__name__+": "+str(exc)
        finally:
            if db is not None:db.close()
