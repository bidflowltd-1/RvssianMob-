"""Dedicated Instant Scalp DEMO broker executor. Never permits a real account.
Called only by the existing serial MT5 owner; no independent MT5 connection.
"""
from math import ceil, floor, isfinite
import time

MAGIC = 526043
TAG = "Aurum instant"
SYMBOL = "XAUUSDm"
CONTRACTS = {"XAUUSDm": "XAU", "BTCUSDm": "BTC"}
MAX_MINUTE = 12
MAX_DAY = 120
MAX_GROUP = 10
GROUP_RISK = .001       # provisional demo-only fraction of equity
DAILY_RISK = .005       # account-wide realized loss guard
MAX_GROUP_LOTS = .10
COOLDOWN = 5
MAX_AGE = 3
HOLD = 90

class EntryWait(RuntimeError):
    """Expected market-side entry invalidation; no order submission occurred."""

class QuoteUnavailable(RuntimeError):
    pass

def identity(account):
    return f"{account[1]}:{account[0]}"

def guard(adapter, account):
    adapter.check_demo(account)
    a = adapter.mt5.account_info()
    if (not a or (a.login, a.server) != account
            or a.trade_mode != adapter.mt5.ACCOUNT_TRADE_MODE_DEMO
            or a.margin_mode != adapter.mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING):
        raise RuntimeError("Instant Scalp requires the same MT5 hedging demo account.")
    return a

def inventory(adapter):
    m=adapter.mt5
    positions=m.positions_get(symbol=adapter.symbol)
    orders=m.orders_get(symbol=adapter.symbol)
    if positions is None or orders is None:
        raise RuntimeError("Cannot verify symbol exposure.")
    return list(positions),list(orders)

def portfolio(adapter):
    m=adapter.mt5
    positions=m.positions_get()
    orders=m.orders_get()
    if positions is None or orders is None:
        raise RuntimeError("Cannot verify Instant portfolio exposure.")
    return ([p for p in positions if p.symbol in CONTRACTS],
            [o for o in orders if o.symbol in CONTRACTS])

def group_symbol(group):
    return group.get("symbol", SYMBOL)

def owned(position):
    return position.magic==MAGIC and position.comment.startswith(TAG)

def quote(adapter, now):
    tick=adapter.mt5.symbol_info_tick(adapter.symbol)
    if (not tick or not all(isfinite(float(v)) for v in (tick.bid,tick.ask,tick.time))
            or not 0<tick.bid<=tick.ask or not -2<=now-tick.time<=MAX_AGE):
        raise QuoteUnavailable("Fresh broker quotes required.")
    return tick

def filling(m, info):
    if info.filling_mode & m.SYMBOL_FILLING_FOK:
        return m.ORDER_FILLING_FOK
    if info.filling_mode & m.SYMBOL_FILLING_IOC:
        return m.ORDER_FILLING_IOC
    raise RuntimeError("Broker fill mode unavailable.")

def price_round(value, info, up):
    tick=float(info.trade_tick_size)
    if not isfinite(tick) or tick<=0:
        raise RuntimeError("Broker price increment unavailable.")
    return round((ceil if up else floor)(value/tick)*tick,info.digits)

def checked_send(adapter, account, request, reserve, verify, entry=False):
    m=adapter.mt5
    guard(adapter,account)
    check=m.order_check(request)
    if check is None or check.retcode not in (0,m.TRADE_RETCODE_DONE):
        transient={getattr(m,k,None) for k in ("TRADE_RETCODE_REQUOTE","TRADE_RETCODE_PRICE_CHANGED",
                   "TRADE_RETCODE_PRICE_OFF","TRADE_RETCODE_INVALID_STOPS","TRADE_RETCODE_MARKET_CLOSED")}
        if entry and check is not None and check.retcode in transient-{None}:
            raise EntryWait(f"Broker preflight waiting (code {check.retcode}): price, protection or session changed.")
        raise RuntimeError("Instant broker order check failed." if check is None else f"Instant broker order check failed (code {check.retcode}).")
    reserve() # durable reservation before any ambiguous broker call
    guard(adapter,account)
    verify()
    # Recheck demo account as close as possible to submission.
    guard(adapter,account)
    result=m.order_send(request)
    if (result is None or result.retcode!=m.TRADE_RETCODE_DONE
            or (request['action']==m.TRADE_ACTION_DEAL and not result.deal)):
        raise RuntimeError("Instant order outcome uncertain or rejected; entries disarmed, inspect MT5.")
    return result

def ledger(state,account):
    return state.setdefault("instant_demo_ledger",{}).setdefault(identity(account),{"groups":[],"exits":{},"last_flat":0})

def budget(book, now):
    day=int(now//86400)*86400
    return (sum(x["count"] for x in book["groups"] if x["time"]>now-60),
            sum(x["count"] for x in book["groups"] if x["time"]>=day))

def entry_tick(adapter,candidate,now):
    try:tick=quote(adapter,now)
    except QuoteUnavailable as exc:raise EntryWait(str(exc)) from exc
    distance=candidate["distance"]
    direction=candidate["direction"]
    price=float(tick.ask if direction==1 else tick.bid)
    if (not -1<=now-candidate["stamp"]<=MAX_AGE
            or abs(price-candidate["price"])>.10*distance
            or tick.ask-tick.bid>.20*distance):
        raise EntryWait("Candidate expired, moved or widened before submission.")
    return tick,price

def run(adapter,account,candidate,armed,count,state,save,log,now=None):
    now=time.time() if now is None else now
    if adapter.symbol not in CONTRACTS:raise RuntimeError("Unsupported Instant symbol.")
    a=guard(adapter,account)
    if type(count) is not int or not 1<=count<=MAX_GROUP:
        raise RuntimeError("Invalid Instant group size.")
    book=ledger(state,account)
    positions,orders=portfolio(adapter)
    if positions or orders:
        return "Waiting for existing Gold or Bitcoin exposure to clear."
    if any(g["status"]!="complete" or g.get("outstanding") for g in book["groups"]):
        raise RuntimeError("Unresolved or outstanding Instant group; wait for reconciliation before further entries.")
    if not candidate or not -1<=now-candidate.get("stamp",0)<=MAX_AGE:
        return "Waiting for a fresh six-factor candidate."
    if (candidate.get("symbol")!=adapter.symbol or candidate.get("account")!=identity(account) or candidate["stamp"]<=armed
            or candidate.get("direction") not in (-1,1)
            or not isfinite(candidate.get("distance",0)) or candidate["distance"]<=0):
        return "Waiting for a new matching candidate after arming."
    if any(group_symbol(g)==adapter.symbol and g["stamp"]>=candidate["stamp"] for g in book["groups"]):
        return "Candidate already attempted."
    if now-book.get("last_flat",0)<COOLDOWN:
        return "Re-entry cooldown."
    minute,day=budget(book,now)
    if minute+count>MAX_MINUTE or day+count>MAX_DAY:
        return "Instant demo position-attempt limit reached."
    # The entire demo group shares a budget, including a deviation allowance.
    m=adapter.mt5
    info=m.symbol_info(adapter.symbol)
    if not info or info.currency_base!=CONTRACTS[adapter.symbol] or info.currency_profit!="USD":
        raise RuntimeError("Unexpected Instant contract.")
    direction=candidate["direction"]
    buy=direction==1
    side=m.ORDER_TYPE_BUY if buy else m.ORDER_TYPE_SELL
    tick,entry=entry_tick(adapter,candidate,now)
    distance=candidate["distance"]
    stop=price_round(entry-direction*distance,info,not buy)
    target=price_round(entry+direction*distance*.39,info,buy)
    deviation=10
    worst=entry+direction*(deviation*float(info.point)+.10*distance)
    realized=adapter.day_net()
    cash=min(float(a.equity)*GROUP_RISK,(float(a.balance)-realized)*DAILY_RISK+realized)
    minvol=float(info.volume_min)
    step=float(info.volume_step)
    if not all(isfinite(v) and v>0 for v in (cash,minvol,step,float(info.point))):
        raise RuntimeError("Daily demo loss budget or broker sizing unavailable.")
    loss=m.order_calc_profit(side,adapter.symbol,minvol,worst,stop)
    if loss is None or not isfinite(loss) or loss>=0:
        raise RuntimeError("Broker loss estimate unavailable.")
    raw=min(float(info.volume_max),MAX_GROUP_LOTS/count,cash*minvol/(-loss*count))
    if raw+1e-10<minvol:
        return "Group minimum lot would exceed risk budget; reduce group size."
    volume=round(minvol+floor((raw-minvol)/step+1e-9)*step,8)
    group={"symbol":adapter.symbol,"time":now,"stamp":candidate["stamp"],"count":count,"status":"reserved","sent":0,"outstanding":True,"tickets":[]}
    # Reserve the entire requested group, including unsubmitted children, on the first attempt.
    def reserve_group():
        group['time']=time.time() # conservative pace accounting through last reserved child
        if group not in book["groups"]:
            book["groups"].append(group)
        save()
    known=set()
    try:
        for i in range(count):
            tick,price=entry_tick(adapter,candidate,time.time())
            current=float(tick.bid if buy else tick.ask)
            minimum=max(float(info.trade_stops_level)*float(info.point),float(info.trade_tick_size))
            if direction*(current-stop)<minimum or direction*(target-current)<minimum:
                raise EntryWait("Broker protection distance not met; waiting for a new signal.")
            request=dict(action=m.TRADE_ACTION_DEAL,symbol=adapter.symbol,volume=volume,type=side,price=price,
                         sl=stop,tp=target,deviation=deviation,magic=MAGIC,comment=TAG,type_filling=filling(m,info))
            def verify():
                entry_tick(adapter,candidate,time.time())
                existing,pending=portfolio(adapter)
                if pending or any(p.symbol!=adapter.symbol or not owned(p) for p in existing) or {int(p.ticket) for p in existing}!=known:
                    raise RuntimeError("Portfolio exposure changed during the batch.")
            result=checked_send(adapter,account,request,reserve_group,verify,entry=True)
            group["sent"]+=1
            save()
            log("instant_demo_fill",dict(symbol=adapter.symbol,order=int(result.order),deal=int(result.deal),volume=volume,child=i+1))
            guard(adapter,account)
            existing,pending=inventory(adapter)
            new=[p for p in existing if int(p.ticket) not in known]
            if (pending or len(new)!=1 or not owned(new[0]) or new[0].sl<=0 or new[0].tp<=0
                    or abs(float(new[0].volume)-volume)>1e-8
                    or abs(float(new[0].sl)-stop)>info.trade_tick_size/2
                    or abs(float(new[0].tp)-target)>info.trade_tick_size/2
                    or direction*(float(new[0].price_open)-worst)>info.trade_tick_size/2
                    or any(not owned(p) for p in existing)):
                raise RuntimeError("Broker did not confirm a distinct protected fill; inspect MT5.")
            known.add(int(new[0].ticket))
            group["tickets"].append(int(new[0].ticket))
            save()
    except EntryWait as exc:
        # Only expected pre-send waits reach here. Confirmed children retain their
        # protection and full group attempt reservation; no ambiguous send is retried.
        if group in book["groups"]:
            if group["sent"]!=len(group["tickets"]):
                raise RuntimeError("Instant group confirmation incomplete; inspect MT5.") from exc
            group["status"]="complete"
            group["outstanding"]=bool(group["tickets"])
            group["entry_wait"]=str(exc)
            save()
            log("instant_demo_entry_wait",dict(symbol=adapter.symbol,sent=group["sent"],count=count,reason=str(exc)))
            if group["sent"]:
                return f"Submitted {group['sent']}/{count} protected {adapter.symbol} demo positions; remaining entries skipped: {exc}"
        raise
    group["status"]="complete"
    save()
    return f"Submitted {group['sent']} individual protected {adapter.symbol} demo positions."

def manage(adapter,account,state,save,log,now=None):
    """Only own demo tickets. Broker SL/TP survive a host interruption."""
    now=time.time() if now is None else now
    if adapter.symbol not in CONTRACTS:raise RuntimeError("Unsupported Instant symbol.")
    guard(adapter,account)
    book=ledger(state,account)
    positions,orders=inventory(adapter)
    groups=[g for g in book["groups"] if group_symbol(g)==adapter.symbol]
    tickets={t for g in groups for t in g.get("tickets",[])}
    own=[p for p in positions if owned(p) and int(p.ticket) in tickets]
    if any(owned(p) and int(p.ticket) not in tickets for p in positions):
        raise RuntimeError("Unrecognized Instant position; inspect MT5. No new entries or automatic management.")
    if not own:
        # Persist closure once, so restarts cannot bypass a group cooldown.
        if groups and groups[-1].get("outstanding") and not orders:
            groups[-1]["outstanding"]=False
            book["last_flat"]=now
            save()
        return 0
    m=adapter.mt5
    info=m.symbol_info(adapter.symbol)
    if not info:
        raise RuntimeError("Instant contract unavailable for exit.")
    for p in own:
        ticket=str(p.ticket)
        if ticket in book["exits"] or any(getattr(o,"position_id",0)==p.ticket for o in orders):
            continue
        tick=quote(adapter,now)
        buy=p.type==m.ORDER_TYPE_BUY
        direction=1 if buy else -1
        current=float(tick.bid if buy else tick.ask)
        if now-p.time>=HOLD:
            request=dict(action=m.TRADE_ACTION_DEAL,position=int(ticket),symbol=adapter.symbol,volume=float(p.volume),
                 type=m.ORDER_TYPE_SELL if buy else m.ORDER_TYPE_BUY,price=current,deviation=10,magic=MAGIC,
                 comment=TAG+" timeout",type_filling=filling(m,info))
            def reserve():
                book["exits"][ticket]="reserved";save()
            def verify():
                actual,pending=inventory(adapter)
                match=[q for q in actual if int(q.ticket)==int(ticket) and owned(q)]
                if len(match)!=1 or abs(match[0].volume-p.volume)>1e-8 or any(getattr(o,"position_id",0)==p.ticket for o in pending):
                    raise RuntimeError("Instant exit inventory changed.")
            result=checked_send(adapter,account,request,reserve,verify)
            book["exits"][ticket]="complete";save()
            log("instant_demo_exit",dict(symbol=adapter.symbol,position=int(ticket),deal=int(result.deal)))
        elif p.sl>0 and p.tp>0:
            # Trail only when it tightens the broker stop and remains outside freeze/stops levels.
            # Derive initial distance from original TP; no fictitious fill or market-wide volume.
            cost_distance=abs(p.tp-p.price_open)/.39
            movement=direction*(current-p.price_open)
            if cost_distance>0 and movement>=.24*cost_distance:
                proposed=price_round(current-direction*.15*cost_distance,info,not buy)
                minimum=max(info.trade_stops_level,getattr(info,"trade_freeze_level",0))*info.point
                if direction*(proposed-p.sl)>info.trade_tick_size and direction*(current-proposed)>=minimum:
                    request=dict(action=m.TRADE_ACTION_SLTP,position=int(ticket),symbol=adapter.symbol,sl=proposed,tp=float(p.tp),magic=MAGIC)
                    def verify_trail():
                        actual,_=inventory(adapter)
                        match=[q for q in actual if int(q.ticket)==int(ticket) and owned(q)]
                        if len(match)!=1 or direction*(proposed-match[0].sl)<=0:
                            raise RuntimeError("Position changed before trailing update.")
                    checked_send(adapter,account,request,lambda:None,verify_trail)
                    log("instant_demo_trail",dict(symbol=adapter.symbol,position=int(ticket),stop=proposed))
    return len(own)
