"""Instant Scalp broker executor. Real accounts require a scoped adapter.
Called only by the existing serial MT5 owner; no independent MT5 connection.
"""
from math import ceil, floor, isfinite, isclose
import time
import instant_zones as zones
from broker import fit_batch_stop, recheck_structure, NoStructuralStop, fixed_usd, usd_remaining, check_drawdown, check_equity_drawdown, reserved_open_risk, expected_trade_costs, check_scalper, select_filling, pending_blockers, demo_day
from instant_scalp import HORIZON, MID_HOLD, RUNNER_HOLD, RUNNER_TARGET, RUNNER_THRESHOLD, EXTRA_COST_R

MAGIC = 526043
TAG = "Aurum instant"
SYMBOL = "XAUUSDm"
CONTRACTS = {"XAUUSDm": "XAU", "BTCUSDm": "BTC"}
MAX_MINUTE = 12
MAX_DAY = 120
MAX_DAILY_ATTEMPTS = 1200
MAX_GROUP = 10
GROUP_RISK = .001       # provisional demo-only fraction of equity
DAILY_RISK = .005       # account-wide realized loss guard
MAX_GROUP_LOTS = .10
COOLDOWN = 5
MAX_AGE = 3
HOLD = HORIZON
RECEIPT_WAIT_LIMIT = 120

class EntryWait(RuntimeError):
    """Expected entry invalidation; no unconfirmed order may be retried."""

class EntryDeclined(EntryWait):
    """An explicit, unfilled price rejection. No resend of this child."""

class TrailDeferred(RuntimeError):
    """The broker rejected a tighter stop. Recheck the existing protection."""

class PositionGone(RuntimeError):
    """A management request found no position. Require independent broker proof."""

class QuoteUnavailable(RuntimeError):
    pass

def identity(account):
    return f"{account[1]}:{account[0]}"

def guard(adapter, account, entry=False):
    real=check_scalper(adapter,account,entry,'Instant')
    mode=adapter.mt5.ACCOUNT_TRADE_MODE_REAL if real else adapter.mt5.ACCOUNT_TRADE_MODE_DEMO
    a = adapter.mt5.account_info()
    if (not a or (a.login, a.server) != account
            or a.trade_mode != mode
            or a.margin_mode != adapter.mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING):
        raise RuntimeError("Instant Scalp requires the same MT5 hedging account.")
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

def entry_portfolio(adapter,account,protected=()):
    positions,orders=portfolio(adapter)
    return positions,pending_blockers(adapter.mt5,orders,account,protected)

def manual_position(p):
    return (all(type(getattr(p,k,None)) is int for k in ('ticket','magic','reason','type'))
            and p.ticket>0 and p.magic==0 and p.reason in (0,1,2) and p.type in (0,1)
            and not str(getattr(p,'comment','')).lower().startswith('aurum'))

def manual_key(p):
    return (p.symbol,p.ticket,getattr(p,'identifier',None),p.type,p.reason,
            getattr(p,'volume',None),getattr(p,'price_open',None),getattr(p,'sl',None))

def valid_manual_stop(p):
    return (all(type(v) in (float,int) and isfinite(v) and v>0 for v in
                (getattr(p,'volume',None),getattr(p,'price_open',None),
                 getattr(p,'price_current',None),getattr(p,'sl',None)))
            and (p.price_current-p.sl)*(1 if p.type==0 else -1)>0)

def manual_reservations(adapter,positions):
    """On guarded demo accounts, reserve downside without ever taking ownership."""
    risk=dict.fromkeys(CONTRACTS,0.)
    keys=set()
    for p in positions:
        if not manual_position(p):continue
        label=f"Manual {p.symbol} #{p.ticket}"
        if not getattr(p,'sl',None):
            raise EntryWait(f"{label} has no stop-loss. Cannot reserve daily risk.")
        if (type(getattr(p,'identifier',None)) is not int or p.identifier<=0
                or not valid_manual_stop(p)
                or manual_key(p) in keys):
            raise EntryWait(f"{label} position or stop cannot be verified.")
        # A locked profit cannot fund a new batch before it is realized.
        if (p.price_open-p.sl)*(1 if p.type==0 else -1)>0:
            loss=adapter.mt5.order_calc_profit(p.type,p.symbol,p.volume,p.price_open,p.sl)
            if type(loss) not in (float,int) or not isfinite(loss) or loss>=0:
                raise EntryWait(f"{label} stop risk unavailable from MT5.")
            risk[p.symbol]-=loss
        keys.add(manual_key(p))
    return keys,risk

def verified_demo_positions(adapter,positions,account):
    """Exclude only verified human positions. Broker sizing still reserves open risk."""
    guard(adapter,account)
    try:
        keys,_=manual_reservations(adapter,positions)
    except EntryWait:
        return positions
    return batch_positions(positions,keys)


def batch_positions(positions,keys):
    """Only the unchanged manual snapshot used at sizing may coexist."""
    return [p for p in positions if not (manual_position(p) and manual_key(p) in keys)]

def exposure_message(positions,orders,main_magic=526041):
    """Explain verified broker exposure without closing, cancelling or bypassing it."""
    symbols=", ".join(sorted({p.symbol for p in positions+orders}))
    message=f"Waiting for existing Gold or Bitcoin exposure to clear. {symbols} · {len(positions)} open, {len(orders)} pending."
    if orders:
        order=orders[0]
        ticket=getattr(order,'ticket',None)
        magic=getattr(order,'magic',None)
        owner={MAGIC:'Instant',526042:'Scalp',main_magic:'Main',0:'manual or unlabelled'}.get(magic,'other or unknown')
        message+=f" Pending {order.symbol} #{ticket if ticket else '?'} ({owner})."
    return message

def group_symbol(group):
    return group.get("symbol", SYMBOL)

def owned(position):
    return position.magic==MAGIC and position.comment.startswith(TAG)

def quote(adapter, now):
    tick=adapter.mt5.symbol_info_tick(adapter.symbol)
    # MT5's integer seconds truncate up to 999ms of genuine quote freshness.
    # The candidate and the executing tick must use the same millisecond clock.
    stamp=(getattr(tick,'time_msc',0) or 0)/1000 if tick else 0
    if tick and not stamp:stamp=tick.time
    if (not tick or not all(isfinite(float(v)) for v in (tick.bid,tick.ask,tick.time))
            or not isfinite(stamp) or not 0<tick.bid<=tick.ask or not -2<=now-stamp<=MAX_AGE):
        raise QuoteUnavailable("Fresh broker quotes required.")
    return tick

def filling(m, info):
    return select_filling(m,info,allow_return=False)

def price_round(value, info, up):
    tick=float(info.trade_tick_size)
    if not isfinite(tick) or tick<=0:
        raise RuntimeError("Broker price increment unavailable.")
    return round((ceil if up else floor)(value/tick)*tick,info.digits)

def checked_send(adapter, account, request, reserve, verify, entry=False, before_send=None):
    m=adapter.mt5
    guard(adapter,account)
    check=m.order_check(request)
    if check is None or check.retcode not in (0,m.TRADE_RETCODE_DONE):
        if not entry and check is not None and request.get("position"):
            if check.retcode==getattr(m,"TRADE_RETCODE_POSITION_CLOSED",10036):
                raise PositionGone()
            if (request['action']==m.TRADE_ACTION_SLTP and
                    check.retcode==getattr(m,'TRADE_RETCODE_INVALID_STOPS',10016)):
                raise TrailDeferred()
            # A stop/target can trigger between the initial snapshot and preflight.
            # Only a missing ticket can enter reconciliation. Other errors stay hard.
            verify()
        transient={getattr(m,k,None) for k in ("TRADE_RETCODE_REQUOTE","TRADE_RETCODE_PRICE_CHANGED",
                   "TRADE_RETCODE_PRICE_OFF","TRADE_RETCODE_INVALID_STOPS","TRADE_RETCODE_MARKET_CLOSED")}
        if entry and check is not None and check.retcode in transient-{None}:
            labels={'TRADE_RETCODE_REQUOTE':'Requote','TRADE_RETCODE_PRICE_CHANGED':'Price changed',
                    'TRADE_RETCODE_PRICE_OFF':'Quotes unavailable','TRADE_RETCODE_INVALID_STOPS':'Invalid stops',
                    'TRADE_RETCODE_MARKET_CLOSED':'Market closed'}
            detail=next(label for name,label in labels.items() if getattr(m,name,None)==check.retcode)
            raise EntryWait(f"Broker preflight waiting (code {check.retcode}). {detail}.")
        raise RuntimeError("Instant broker order check failed." if check is None else f"Instant broker order check failed (code {check.retcode}).")
    reserve() # durable reservation before any ambiguous broker call
    guard(adapter,account)
    verify()
    # Persist a per-child intent before the only ambiguous native call.
    if before_send:before_send()
    guard(adapter,account,entry)
    result=m.order_send(request)
    if (not entry and request.get("position") and result is not None
            and result.retcode==getattr(m,"TRADE_RETCODE_POSITION_CLOSED",10036)
            and not getattr(result,"deal",0) and not getattr(result,"order",0)):
        raise PositionGone()
    if (not entry and request.get("position") and result is not None
            and result.retcode==getattr(m,"TRADE_RETCODE_INVALID_STOPS",10016)
            and not getattr(result,"deal",0) and not getattr(result,"order",0)):
        if request['action']==m.TRADE_ACTION_SLTP:
            raise TrailDeferred()
        verify()  # Never retry an uncertain close.
    # Limit recovery to explicit price/stop refusals with no execution identifiers.
    # Timeouts, missing fields, partial fills and accepted orders stay unresolved.
    if (entry and result is not None and result.retcode in (10004,10015,10016,10020,10021)
            and getattr(result,'order',None)==0 and getattr(result,'deal',None)==0
            and getattr(result,'volume',None)==0 and getattr(result,'retcode_external',0)==0):
        guard(adapter,account)
        raise EntryDeclined(f"MT5 declined entry (code {result.retcode}). No fill. Waiting for a new signal.")
    if (result is None or result.retcode!=m.TRADE_RETCODE_DONE
            or (request['action']==m.TRADE_ACTION_DEAL and not result.deal)):
        code=f" MT5 code {result.retcode}." if result is not None else " No MT5 response."
        raise RuntimeError("Instant order outcome uncertain or rejected; entries disarmed, inspect MT5."+code)
    return result

def ledger(state,account):
    return state.setdefault("instant_demo_ledger",{}).setdefault(identity(account),{"groups":[],"exits":{},"last_flat":0})

def budget(book, now):
    day=int(now//86400)*86400
    return (sum(x["count"] for x in book["groups"] if x["time"]>now-60),
            sum(x["count"] for x in book["groups"] if x["time"]>=day))

def validate_day_limit(value):
    if type(value) is not int or not 1 <= value <= MAX_DAILY_ATTEMPTS:
        raise ValueError(f"Daily demo attempts must be a whole number from 1 to {MAX_DAILY_ATTEMPTS}.")
    return value

def configured_day_limit(state, account):
    prefs=state.get("instant_demo_preferences",{}).get(identity(account),{})
    try:return validate_day_limit(prefs.get("day_limit",MAX_DAY))
    except ValueError:return MAX_DAY

def entry_tick(adapter,candidate,now):
    try:tick=quote(adapter,now)
    except QuoteUnavailable as exc:raise EntryWait(str(exc)) from exc
    distance=candidate["distance"]
    direction=candidate["direction"]
    price=float(tick.ask if direction==1 else tick.bid)
    age=now-candidate["stamp"]
    if candidate.get('studio_rule'):
        from chart_studio import matches
        rule=candidate['studio_rule']
        stamp=(getattr(tick,'time_msc',0) or 0)/1000 or tick.time
        if (stamp < candidate['stamp'] or not matches(rule,stamp,tick.bid,tick.ask)
                or abs(tick.bid-rule['trigger'])>.10*distance):
            raise EntryWait('Chart setup no longer matches the broker quote.')
    moved=abs(price-candidate["price"])
    spread=tick.ask-tick.bid
    if not -1<=age<=MAX_AGE:
        raise EntryWait(f"Signal age {age:.2f}s outside the allowed −1 to {MAX_AGE}s window.")
    if moved>.10*distance:
        raise EntryWait(f"Price moved {moved:.5f}, above the {distance*.10:.5f} limit.")
    if 'zone_reference' in candidate and direction*(price-candidate['zone_reference'])>.10*distance:
        raise EntryWait("Price moved beyond the risk allowance for this zone plan.")
    if spread>.20*distance:
        raise EntryWait(f"Spread widened to {spread:.5f}, above the {distance*.20:.5f} limit.")
    if candidate.get('zone_entry') or candidate.get('structure_minutes'):
        ctx=candidate['zone_context']
        for minutes in (candidate.get('zone_minutes'),candidate.get('structure_minutes')):
            if minutes is not None and not zones.confirmed(ctx,direction,tick.bid,tick.ask,minutes):
                raise EntryWait(f"Price left the {minutes}m zone or lost the swing break.")
    if 'zone_reference' in candidate:
        check_zone_cost(candidate,tick)
    return tick,price


def check_zone_cost(candidate,tick):
    if not zones.covers_cost(candidate['zone_context'],candidate['direction'],tick.bid,tick.ask,
                             candidate['distance'],EXTRA_COST_R):
        raise EntryWait("Waiting for a 20s directional move to cover spread and estimated costs.")

def position_id(p):
    return int(getattr(p,"identifier",p.ticket))

def receipt_history(m,receipt):
    """Bounded fallback to the same date-range history used by the account report."""
    accepted=receipt.get("accepted_at",receipt.get("time"))
    if type(accepted) not in (int,float) or not isfinite(accepted) or accepted<=0:
        return None
    return m.history_deals_get(int(accepted)-120,int(time.time())+60)

def merge_deal_rows(*sources):
    rows={}
    for source in sources:
        for d in source or ():
            key=int(d.ticket)
            if key in rows and rows[key]!=d:
                raise RuntimeError("Instant broker returned inconsistent deal records; inspect MT5.")
            rows[key]=d
    return tuple(rows.values())

def entry_deal(m,symbol,receipt,rows=None):
    if rows is None:rows=m.history_deals_get(ticket=int(receipt["order"]))
    if rows is None:return None
    matches=[d for d in rows if int(d.ticket)==receipt["deal"] and int(d.order)==receipt["order"]
             and d.symbol==symbol and d.magic==MAGIC and d.entry==0
             and int(d.position_id)>0 and isfinite(float(d.volume))
             and abs(float(d.volume)-receipt["volume"])<=1e-8]
    if len(matches)!=1:return None
    return matches[0]

def position_closed(m,symbol,receipt,deal,rows=None):
    if deal is None:return False
    pid=int(deal.position_id)
    if rows is None:rows=m.history_deals_get(position=pid)
    if rows is None:return False
    related=[d for d in rows if int(d.position_id)==pid and d.symbol==symbol and d.type in (0,1)]
    entries=[d for d in related if d.entry==0]
    exits=[d for d in related if d.entry in (1,3)]
    return (len(entries)==1 and int(entries[0].ticket)==receipt["deal"]
            and int(entries[0].order)==receipt["order"] and entries[0].magic==MAGIC and bool(exits)
            and all(d.entry in (0,1,3) and isfinite(float(d.volume)) and d.volume>0 for d in related)
            and abs(float(entries[0].volume)-receipt["volume"])<=1e-8
            and all(d.type!=entries[0].type for d in exits)
            and abs(sum(float(d.volume) for d in exits)-receipt["volume"])<=1e-8)

def confirm_receipt(adapter,account,receipt,positions,orders):
    """Match exact accepted IDs. Date-range history is a fallback for delayed ticket lookups."""
    guard(adapter,account)
    m=adapter.mt5
    pid=int(receipt["order"])
    orders=pending_blockers(m,orders,account,(pid,))
    matched=[p for p in positions if position_id(p)==pid]
    deal=None
    ranged=None
    if not matched:
        direct=m.history_deals_get(ticket=int(receipt["order"]))
        deal=entry_deal(m,adapter.symbol,receipt,direct or ())
        if deal is None:
            ranged=receipt_history(m,receipt)
            exact=merge_deal_rows(
                [d for d in direct or () if int(d.ticket)==receipt["deal"]],
                [d for d in ranged or () if int(d.ticket)==receipt["deal"]])
            deal=entry_deal(m,adapter.symbol,receipt,exact)
            if exact and deal is None:
                raise RuntimeError("Instant accepted deal differs from the journaled order, symbol, magic or volume; inspect MT5.")
        if deal is not None:
            pid=int(deal.position_id)
            matched=[p for p in positions if position_id(p)==pid]
    guard(adapter,account)
    if len(matched)>1:
        raise RuntimeError("Instant receipt matches multiple positions; inspect MT5.")
    if not matched:
        if deal is not None and not orders:
            direct_position=m.history_deals_get(position=pid)
            rows=merge_deal_rows(direct_position)
            closed=position_closed(m,adapter.symbol,receipt,deal,rows)
            if not closed:
                if ranged is None:ranged=receipt_history(m,receipt)
                rows=merge_deal_rows(rows,[d for d in ranged or () if int(d.position_id)==pid])
                closed=position_closed(m,adapter.symbol,receipt,deal,rows)
            if closed:
                guard(adapter,account)
                direction=1 if receipt["side"]==m.ORDER_TYPE_BUY else -1
                if deal.type!=receipt["side"] or not isfinite(float(deal.price)) or float(deal.price)<=0:
                    raise RuntimeError("Invalid closed Instant fill side or price; inspect MT5.")
                breach=direction*(float(deal.price)-receipt["worst"])>receipt["tick_size"]/2
                # Confirm fresh inventory too: a stale flat snapshot cannot prove closure.
                current,pending=inventory(adapter)
                pending=pending_blockers(m,pending,account,(int(receipt['order']),))
                guard(adapter,account)
                if any(position_id(p)==pid for p in current) or pending:
                    receipt["waiting_for"]="Fresh flat position and order inventory"
                    return None
                result=dict(position_id=pid,ticket=None,closed=True)
                if breach:
                    if current:
                        receipt["waiting_for"]="Flat symbol inventory after an execution price breach"
                        return None
                    result.update(price_breach=True,fill_price=float(deal.price))
                return result
        receipt["waiting_for"]=("Linked position closure and full exit volume" if deal is not None
                                else "Exact accepted opening order and deal in broker history")
        return None
    p=matched[0]
    direction=1 if receipt["side"]==m.ORDER_TYPE_BUY else -1
    if not owned(p) or p.symbol!=adapter.symbol or p.type!=receipt["side"]:
        raise RuntimeError("Instant receipt position identity differs; inspect MT5.")
    if not all(isfinite(float(v)) and float(v)>0 for v in (p.volume,p.sl,p.tp,p.price_open)):
        raise RuntimeError("Invalid Instant volume, stop, target or price; inspect MT5.")
    if direction*(float(p.price_open)-receipt["worst"])>receipt["tick_size"]/2:
        raise RuntimeError(f"Instant {adapter.symbol} fill {p.price_open} outside price limit {receipt['worst']:.5f}. Entries stopped. Checking MT5 for closure.")
    if (abs(float(p.volume)-receipt["volume"])>1e-8 or p.sl<=0 or p.tp<=0
         or abs(float(p.sl)-receipt["sl"])>receipt["tick_size"]/2
         or abs(float(p.tp)-receipt["tp"])>receipt["tick_size"]/2):
        raise RuntimeError("Instant broker fill matched, but volume, stop, target or execution price differs; inspect MT5.")
    return dict(position_id=pid,ticket=int(p.ticket),closed=False)

def record_confirmation(group,receipt,confirmation,save):
    previous=dict(receipt)
    tickets=list(group["tickets"])
    receipt.update(confirmation,confirmed=True)
    receipt.pop("waiting_for",None)
    if confirmation["ticket"] is not None and confirmation["ticket"] not in group["tickets"]:
        group["tickets"].append(confirmation["ticket"])
    try:save()
    except Exception:
        receipt.clear();receipt.update(previous)
        group["tickets"][:]=tickets
        raise

def price_stop(group):
    for r in group.get("receipts",[]):
        if r.get("confirmed") and r.get("closed") and r.get("price_breach"):
            return (f"{group_symbol(group)} order {r['order']} closed. Fill {r['fill_price']} outside price limit "
                    f"{r['worst']:.5f}. Review in MT5 before manually arming Demo.")
    return None

def reconcile_group(adapter,account,group,positions,orders,save,log):
    if group.get("pending_send"):
        raise RuntimeError("Uncertain Instant order submission; reconcile MT5 before new entries.")
    if "receipts" not in group:
        return False
    if len(group["receipts"])!=group["sent"]:
        raise RuntimeError("Instant receipt journal incomplete; inspect MT5.")
    for receipt in group["receipts"]:
        if receipt.get("confirmed"):continue
        found=confirm_receipt(adapter,account,receipt,positions,orders)
        if found is None:
            if time.time()-receipt.get("accepted_at",receipt["time"])>RECEIPT_WAIT_LIMIT:
                raise RuntimeError("Broker accepted Instant order but confirmation is delayed beyond 120 seconds; "+receipt.get("waiting_for","broker receipt")+"; inspect MT5.")
            return False
        record_confirmation(group,receipt,found,save)
    previous=dict(group)
    group["status"]="complete"
    group["outstanding"]=bool(positions or pending_blockers(adapter.mt5,orders,account,tuple(r["order"] for r in group["receipts"])))
    try:save()
    except Exception:
        group.clear();group.update(previous)
        raise
    log("instant_demo_reconciled",dict(symbol=adapter.symbol,sent=group["sent"]))
    return True

def reconcile_legacy_closed(adapter,account,group,events,positions,orders,save,log):
    """Old ledgers lacked receipts. Only resolve a proven flat group, never adopt an open legacy position."""
    if positions or orders or not group.get("sent") or events is None:return False
    matches={}
    for event in events:
        row=event.get("detail")
        if (event.get("kind")!="instant_demo_fill" or not isinstance(row,dict)
                or row.get("symbol")!=adapter.symbol or row.get("account",identity(account))!=identity(account) or not group["stamp"]-2<=event.get("time",0)<=group["time"]+30):
            continue
        child=row.get("child")
        if type(child) is not int or not 1<=child<=group["sent"]:continue
        if child in matches:return False
        matches[child]=row
    if len(matches)!=group["sent"]:return False
    # Old batches did not journal individual send intents. A partial batch is
    # only recoverable if its original post-fill verification failure proves
    # that the loop stopped before another child could have been submitted.
    if group["sent"]<group["count"] and not any(
        e.get("kind")=="instant_demo_blocked"
        and str(e.get("detail","")).startswith("Broker did not confirm a distinct protected fill")
        and group["time"]-2<=e.get("time",0)<=group["time"]+30 for e in events):
        return False
    m=adapter.mt5
    guard(adapter,account)
    ids=set()
    for row in matches.values():
        if not all(type(row.get(k)) is int and row[k]>0 for k in ("order","deal")):return False
        if type(row.get("volume")) not in (int,float) or not isfinite(row["volume"]) or row["volume"]<=0:return False
        deal=entry_deal(m,adapter.symbol,row)
        if deal is None or int(deal.position_id) in ids or not position_closed(m,adapter.symbol,row,deal):return False
        ids.add(int(deal.position_id))
    guard(adapter,account)
    group.update(status="complete",outstanding=False,legacy_reconciled=True)
    save()
    log("instant_demo_legacy_closed_reconciled",dict(symbol=adapter.symbol,sent=group["sent"]))
    return True

def reconcile_legacy_history(adapter,account,state,save,log,now=None):
    """Recover only flat *legacy* groups from the current account's broker evidence.
    No trade requests, no deletion, no automatic arming; original reservations remain.
    """
    now=time.time() if now is None else now
    book=state.get("instant_demo_ledger",{}).get(identity(account))
    if not book:return 0
    groups=book["groups"]
    pending=[(i,g) for i,g in enumerate(groups) if g["status"]!="complete" and "receipts" not in g]
    if not pending:return 0
    if any(g["status"]!="complete" and "receipts" in g for g in groups):
        raise RuntimeError("Modern receipt reconciliation is still pending; legacy recovery deferred.")
    guard(adapter,account)
    positions,orders=entry_portfolio(adapter,account)
    if positions or orders:
        raise RuntimeError("Gold or Bitcoin still has broker positions or pending orders.")
    for _,g in pending:
        if (type(g.get("count")) is not int or not 1<=g["count"]<=MAX_GROUP
                or type(g.get("sent")) is not int or not 0<=g["sent"]<=g["count"]
                or group_symbol(g) not in CONTRACTS or
                any(type(g.get(k)) not in (int,float) or not isfinite(g[k]) or g[k]<=0 for k in ("time","stamp"))):
            raise RuntimeError("Legacy group metadata is incomplete; inspect the journal.")
        if now-max(g["time"],g["stamp"])<120:
            raise RuntimeError("Waiting for broker history to settle (two minutes from the legacy attempt).")
    m=adapter.mt5
    start=int(min(min(g["time"],g["stamp"]) for _,g in pending))-3
    deal_rows=m.history_deals_get(start,int(now)+1)
    order_rows=m.history_orders_get(start,int(now)+1)
    guard(adapter,account)
    if deal_rows is None or order_rows is None:
        raise RuntimeError("Broker order or deal history is unavailable.")
    deals=[x for x in deal_rows if x.symbol in CONTRACTS and x.type in (0,1)]
    historical=[o for o in order_rows if o.symbol in CONTRACTS and o.magic==MAGIC]
    terminal={getattr(m,"ORDER_STATE_CANCELED",2),getattr(m,"ORDER_STATE_FILLED",4),
              getattr(m,"ORDER_STATE_REJECTED",5),getattr(m,"ORDER_STATE_EXPIRED",6)}
    filled=getattr(m,"ORDER_STATE_FILLED",4)
    if any(o.state not in terminal for o in historical):
        raise RuntimeError("An Instant historical order is not in a final broker state.")
    order_map={int(o.ticket):o for o in historical}
    if len(order_map)!=len(historical):
        raise RuntimeError("Broker order history has duplicate ticket records.")
    deal_order_ids={int(x.order) for x in deals}
    if any(o.state==filled and int(o.ticket) not in deal_order_ids for o in historical):
        raise RuntimeError("A filled Instant order is missing its linked broker deal.")
    opened=[x for x in deals if x.entry==0 and x.magic==MAGIC]
    by_position={}
    for entry in opened:
        pid=int(entry.position_id)
        order=order_map.get(int(entry.order))
        if (pid<=0 or not order or int(order.position_id)!=pid or order.symbol!=entry.symbol
                or not str(order.comment).startswith(TAG) or order.type!=entry.type
                or not isfinite(float(entry.volume)) or entry.volume<=0):
            raise RuntimeError("An Instant opening deal cannot be matched to its historical order.")
        by_position.setdefault(pid,[]).append(entry)
    verified={}
    for pid,entries in by_position.items():
        symbol=entries[0].symbol
        opening_orders={int(e.order) for e in entries}
        rows=m.history_deals_get(position=pid)
        if rows is None:raise RuntimeError("Broker position history is unavailable.")
        rows=[r for r in rows if int(r.position_id)==pid and r.symbol==symbol and r.type in (0,1)]
        ins=[r for r in rows if r.entry==0]
        outs=[r for r in rows if r.entry in (1,3)]
        if (len(opening_orders)!=1 or not ins or not outs
                or any(r.entry not in (0,1,3) for r in rows)
                or any(r.magic!=MAGIC or int(r.order) not in opening_orders for r in ins)
                or {int(r.ticket) for r in ins}!={int(e.ticket) for e in entries}
                or any(not isfinite(float(r.volume)) or r.volume<=0 for r in rows)
                or abs(sum(float(r.volume) for r in ins)-sum(float(r.volume) for r in outs))>1e-7):
            raise RuntimeError("Instant position history does not prove complete closure.")
        verified[pid]=dict(symbol=symbol,time=min(int(e.time) for e in entries),order=next(iter(opening_orders)))
    plan=[]
    claimed=set()
    for i,g in pending:
        lower=min(g["time"],g["stamp"])-2
        # No overlapping windows or guessing between nearby recorded groups.
        later=[min(h.get("time",now),h.get("stamp",now)) for h in groups[i+1:]
               if group_symbol(h)==group_symbol(g)]
        upper=min(later) if later else now+1
        matches=[pid for pid,r in verified.items() if r["symbol"]==group_symbol(g) and lower<=r["time"]<upper]
        if not matches or len(matches)<g["sent"] or len(matches)>g["count"] or claimed.intersection(matches):
            raise RuntimeError(f"Legacy {group_symbol(g)}: history proves {len(matches)} closed openings for {g['sent']} recorded fills / {g['count']} reserved attempts. Manual journal review needed.")
        if any(int(ticket) not in matches and int(ticket) not in {verified[pid]["order"] for pid in matches}
               for ticket in g.get("tickets",[])):
            raise RuntimeError("Recorded legacy position tickets do not match closed broker history.")
        # A fully proven history may include an acknowledged fill that had not yet been journaled,
        # but it may never exceed the originally reserved group's count.
        claimed.update(matches)
        plan.append((g,matches))
    guard(adapter,account)
    positions,orders=entry_portfolio(adapter,account)
    guard(adapter,account)
    if positions or orders:
        raise RuntimeError("Broker exposure changed during legacy reconciliation.")
    prior=[(g,dict(g)) for g,_ in plan]
    old_flat=book.get("last_flat",0)
    for g,matches in plan:
        g["legacy_reconciliation"]={"at":now,"method":"broker_closed_history","previous_status":g["status"],
            "position_ids":sorted(matches),"order_ids":sorted(verified[pid]["order"] for pid in matches)}
        g.update(status="complete",outstanding=False,legacy_reconciled=True)
    book["last_flat"]=now
    old_times=book.pop("flat_by_symbol",None)
    try:save()
    except Exception:
        for g,previous in prior:
            g.clear();g.update(previous)
        book["last_flat"]=old_flat
        if old_times is not None:book["flat_by_symbol"]=old_times
        raise
    log("instant_demo_legacy_history_reconciled",dict(account=identity(account),groups=len(plan),
                                                    closed_positions=len(claimed)))
    return len(plan)

DEFAULT_GROUP_LOTS=MAX_GROUP_LOTS
DEFAULT_POSITION_LIMIT=.10
MAX_POSITION_LOTS=1.0
DEMO_GROUP_LIMIT=1.0

# Percent inputs, not fractions; defaults preserve the original policy.
MAX_DEMO_RISK_PERCENT = 1.0
DEFAULT_GROUP_RISK_PERCENT = GROUP_RISK*100
DEFAULT_DAILY_RISK_PERCENT = DAILY_RISK*100

def demo_policy(demo_budget=None,gold_pause=COOLDOWN,btc_pause=COOLDOWN):
    if demo_budget is not None and (type(demo_budget) is not int or demo_budget not in (3,5)):
        raise ValueError('Select the standard daily guard, 3% or 5% for Instant Demo.')
    for seconds in (gold_pause,btc_pause):
        if type(seconds) is not int or seconds not in (COOLDOWN,30,60,180,300):
            raise ValueError('Select a valid re-entry cooldown.')
    return dict(demo_budget=demo_budget,gold_pause=gold_pause,btc_pause=btc_pause)

def risk_options(group_risk_percent=DEFAULT_GROUP_RISK_PERCENT,daily_risk_percent=DEFAULT_DAILY_RISK_PERCENT):
    for value,name in ((group_risk_percent,'Group equity risk'),(daily_risk_percent,'Daily loss limit')):
        if type(value) not in (int,float) or not isfinite(value) or not 0<value<=MAX_DEMO_RISK_PERCENT:
            raise ValueError(f"{name} must be greater than zero and at most {MAX_DEMO_RISK_PERCENT:g}% on demo.")
    return dict(group_risk_percent=group_risk_percent,daily_risk_percent=daily_risk_percent)

def sizing_options(count,max_lot=None,group_lots=DEFAULT_GROUP_LOTS,sizing='auto',auto_group=False):
    if type(count) is not int or not 1<=count<=MAX_GROUP:
        raise ValueError("Invalid Instant group size.")
    if sizing not in ('auto','fixed') or (sizing=='fixed' and max_lot is None):
        raise ValueError("Choose automatic sizing or enter a fixed lot request.")
    if type(auto_group) is not bool or (auto_group and sizing!='fixed'):
        raise ValueError("Automatic group cap requires fixed lot sizing.")
    if max_lot is not None and (type(max_lot) not in (int,float) or not isfinite(max_lot) or not 0<max_lot<=MAX_POSITION_LOTS):
        raise ValueError(f"Position size must be greater than zero and at most {MAX_POSITION_LOTS:.2f}.")
    if auto_group:
        group_lots=min(DEMO_GROUP_LIMIT,round(count*max_lot,8))
    if type(group_lots) not in (int,float) or not isfinite(group_lots) or not 0<group_lots<=DEMO_GROUP_LIMIT:
        raise ValueError(f"Group cap must be greater than zero and at most {DEMO_GROUP_LIMIT:.2f}.")
    return dict(count=count,max_lot=max_lot,group_lots=group_lots,sizing=sizing,auto_group=auto_group)

def size_inputs(adapter,a,state,info,side,worst,stop,realized):
    """Raw account and contract inputs; a draft risk policy is applied at calculation time."""
    m=adapter.mt5
    equity,balance,realized=map(float,(a.equity,a.balance,realized))
    minvol,step,maximum=map(float,(info.volume_min,info.volume_step,info.volume_max))
    if not all(isfinite(v) and v>0 for v in (equity,balance-realized,minvol,step,maximum,float(info.point))):
        raise RuntimeError("Broker equity, loss budget or volume inputs unavailable.")
    loss=m.order_calc_profit(side,adapter.symbol,minvol,worst,stop)
    if loss is None or not isfinite(loss) or loss>=0:
        raise RuntimeError("Broker loss estimate unavailable.")
    return dict(minimum=minvol,step=step,maximum=maximum,equity=equity,balance=balance,
                realized=realized,account_daily_limit=float(state.get("daily_limit",100)),
                currency=getattr(a,'currency',None),loss_per_lot=-loss/minvol)

def allocation_options(gold_share=None,auto_reduce=False):
    if gold_share is not None and (type(gold_share) is not int or not 1<=gold_share<=99):
        raise ValueError("Gold allocation must be a whole percent from 1 to 99.")
    if type(auto_reduce) is not bool:
        raise ValueError("Confirm whether smaller groups are allowed.")
    return dict(gold_share=gold_share,auto_reduce=auto_reduce)

def demo_cap(state,account):
    cap=state.get('demo_account_caps',{}).get(identity(account))
    if cap is not None and (type(cap) is not int or cap not in (1,3,5)):
        raise RuntimeError('Check the saved demo account safety limit.')
    return cap


def risk_totals(adapter,state,account):
    cap=None if getattr(adapter,"live_engine",None)=="Instant" else demo_cap(state,account)
    if cap is None:
        net,markets=daily_totals(adapter)
        return net,markets,{}
    net,own,markets=demo_day(adapter.mt5,account,MAGIC)
    return net,markets,dict(bot_net=own,account_cap=cap)


def daily_totals(adapter):
    if hasattr(adapter,'day_totals'):
        return adapter.day_totals()
    return adapter.day_net(),None

def size_result(inputs,count,max_lot=None,group_lots=DEFAULT_GROUP_LOTS,sizing='auto',auto_group=False,
                group_risk_percent=DEFAULT_GROUP_RISK_PERCENT,daily_risk_percent=DEFAULT_DAILY_RISK_PERCENT,
                account_daily_limit=None,gold_share=None,auto_reduce=False,symbol=None,demo_budget=None,policy=None,
                enforce_percent_risk=True,fixed_lot=0.01):
    if policy:
        sizing,max_lot,auto_reduce='fixed',policy['lots'],False
        if demo_budget is not None:raise ValueError('Demo budgets cannot replace USD limits.')
        enforce_percent_risk=True
    demo_policy(demo_budget)
    allocation_options(gold_share,auto_reduce)
    options=sizing_options(count,max_lot,group_lots,sizing,auto_group)
    group_lots=options['group_lots']
    risk_options(group_risk_percent,daily_risk_percent)
    requested=max_lot if sizing=='fixed' else None
    result=dict(requested_each=requested,requested_total=round(count*requested,8) if requested is not None else None,
                group_cap=group_lots,group_cap_each=group_lots/count,
                group_risk_percent=group_risk_percent,daily_risk_percent=daily_risk_percent)
    limits={'Group cap':group_lots/count,'Position limit':MAX_POSITION_LOTS if max_lot is not None else DEFAULT_POSITION_LIMIT}
    if max_lot is not None:limits['Fixed request' if sizing=='fixed' else 'Position cap']=max_lot
    if not enforce_percent_risk:
        from lot_policy import DEFAULT_FIXED_LOT
        requested=float(max_lot if max_lot is not None else fixed_lot or DEFAULT_FIXED_LOT)
        limits={'Fixed request':requested,'Broker maximum':inputs['maximum'] if inputs else requested}
    if inputs:
        if 'equity' in inputs:
            account_limit=inputs['account_daily_limit'] if account_daily_limit is None else account_daily_limit
            # An explicitly confirmed demo preset replaces the standard daily
            # percentage only for Instant. The entire account P/L still counts.
            if demo_budget is None and (not isfinite(float(account_limit)) or float(account_limit)<=0):
                raise RuntimeError("Account daily loss limit unavailable.")
            effective=demo_budget or min(daily_risk_percent,float(account_limit))
            if not isfinite(effective) or effective<=0:raise RuntimeError("Account daily loss limit unavailable.")
            risk=inputs['equity']*(group_risk_percent/100)
            opening=inputs['balance']-inputs['realized']
            result.update(daily_allowance=opening*effective/100,day_net=inputs['realized'],
                          reserved_risk=inputs.get('reserved_risk',0))
            remaining=result['daily_allowance']+inputs['realized']
            remaining-=inputs.get("reserved_risk",0)
            if policy:
                risk=policy['batch']
                remaining=usd_remaining(policy,inputs,inputs['realized'],inputs.get('reserved_risk',0))
                result.update(daily_allowance=policy['daily'],fixed_usd=policy)
                effective=None
            elif 'account_cap' in inputs:
                account_left=opening*inputs['account_cap']/100+inputs['realized']-inputs['reserved_risk']
                bot_left=opening*effective/100+inputs['bot_net']-inputs['bot_reserved']
                if not all(map(isfinite,(account_left,bot_left))):
                    raise RuntimeError('Invalid demo budget.')
                remaining=min(bot_left,account_left)
                result.update(bot_remaining=max(0.,bot_left),account_remaining=max(0.,account_left),
                              day_net=inputs['bot_net'],account_net=inputs['realized'],
                              budget_scope='Account safety' if account_left<=bot_left else 'Instant')
            if gold_share is not None:
                totals=inputs.get('market_totals')
                if symbol not in CONTRACTS or totals is None or None in totals:
                    raise RuntimeError('Market deal history unavailable.')
                net=totals.get(symbol,0.)
                if not isfinite(net):raise RuntimeError('Invalid market result.')
                share=gold_share if symbol=='XAUUSDm' else 100-gold_share
                allocation=result['daily_allowance']*share/100
                available=max(0.,allocation+min(net,0.)-inputs.get('own_reserved',0.))
                result.update(allocation=allocation,market_remaining=available)
                limits['Market loss budget']=available/(inputs['loss_per_lot']*count)
            result.update(effective_daily_risk_percent=effective,currency=inputs.get('currency'))
        else:
            if gold_share is not None:raise RuntimeError('Market history required.')
            # Legacy/test inputs already carry calculated monetary budgets.
            risk,remaining=inputs['risk'],inputs['remaining']
            result.update(currency=inputs.get('currency'))
        loss=inputs['loss_per_lot']*count
        if policy:
            if not all(isfinite(v) for v in (risk,remaining,loss)) or loss<=0:
                raise RuntimeError("Risk inputs unavailable.")
            limits.update({'Broker maximum':inputs['maximum'],'USD batch limit':risk/loss,
                           'Daily loss budget':max(0,remaining)/loss})
            result.update(group_risk_budget=risk,daily_remaining=max(0,remaining),
                          daily_exhausted=remaining<=0,
                          requested_stop_loss=loss*requested if requested is not None else None)
        elif not enforce_percent_risk:
            if not isfinite(loss) or loss<=0:
                raise RuntimeError("Risk inputs unavailable.")
            result.update(group_risk_budget=float('inf'),daily_remaining=float('inf'),
                          daily_exhausted=False,
                          requested_stop_loss=loss*(requested or fixed_lot or 0.01))
        else:
            if not all(isfinite(v) for v in (risk,remaining,loss)) or risk<=0 or loss<=0:
                raise RuntimeError("Risk inputs unavailable.")
            limits.update({'Broker maximum':inputs['maximum'],'Equity risk limit':risk/loss,
                           'Daily loss budget':max(0,remaining)/loss})
            result.update(group_risk_budget=risk,daily_remaining=max(0,remaining),
                          daily_exhausted=remaining<=0,
                          requested_stop_loss=loss*requested if requested is not None else None)
    raw=min(limits.values())
    reason=', '.join(k for k,v in limits.items() if abs(v-raw)<1e-10)
    if not inputs:return dict(result,ceiling=raw,volume=None,reason=reason)
    minimum,step=inputs['minimum'],inputs['step']
    # Only shrink a group that would otherwise fail minimum volume.
    # Never redistribute the removed positions' lots over the survivors.
    unit=inputs['loss_per_lot']*minimum
    daily=min(result['daily_remaining'],result.get('market_remaining',float('inf')))
    affordable=next((n for n in range(count,0,-1) if unit*n<=min(daily,risk)
                     and n*minimum<=group_lots+1e-10 and minimum<=inputs['maximum']
                     and minimum<=(max_lot if max_lot is not None else DEFAULT_POSITION_LIMIT)),0)
    result.update(required_minimum=unit*count,affordable=affordable,requested_count=count,
                  approved_count=count if raw+1e-10>=minimum else 0,minimum=minimum)
    if policy:
        steps=(requested-minimum)/step
        if requested<minimum or not isclose(steps,round(steps),abs_tol=1e-8,rel_tol=0):
            reason='Fixed lot does not match broker minimum or step'
        elif raw+1e-10>=requested:
            return dict(result,volume=requested,total=round(count*requested,8),
                        estimated_stop_loss=loss*requested,reason='Fixed USD sizing')
        return dict(result,volume=0,total=0,estimated_stop_loss=0,approved_count=0,reason=reason+' · fixed batch skipped')
    if raw+1e-10<minimum:
        if auto_reduce and 0<affordable<count and daily<unit*count:
            return dict(result,volume=minimum,total=round(minimum*affordable,8),
                        estimated_stop_loss=unit*affordable,approved_count=affordable,
                        reason=reason+' · reduced to broker minimum lots')
        return dict(result,volume=0,total=0,estimated_stop_loss=0,reason=reason+' below broker minimum lot '+str(minimum))
    volume=round(minimum+floor((raw-minimum+1e-10)/step)*step,8)
    if volume>raw+1e-10 or volume<=0:raise RuntimeError("Invalid broker lot increment.")
    if volume+1e-10<raw:reason+=' · rounded down to broker step'
    return dict(result,volume=volume,total=round(volume*count,8),estimated_stop_loss=loss*volume,reason=reason)

def mark_flat(book,symbol,now):
    times=book.setdefault("flat_by_symbol",{s:book.get("last_flat",0) for s in CONTRACTS})
    times[symbol]=book["last_flat"]=now

def flat_time(book,symbol):
    return book.get("flat_by_symbol",{}).get(symbol,book.get("last_flat",0))

def companion_exposure(book,symbol,positions):
    """Only confirmed, protected peer tickets can coexist. Reserve full group downside."""
    peers=[g for g in book["groups"] if group_symbol(g)!=symbol and g.get("outstanding")]
    if not peers:return positions,0,()
    if len(peers)!=1:raise EntryWait("Verify other Instant groups before entry.")
    peer=peers[0]
    risk=peer.get("sized",{}).get("estimated_stop_loss",0)
    receipts=peer.get("receipts",[])
    if (peer.get("status")!="complete" or peer.get("pending_send") or not receipts
            or len(receipts)!=peer.get("sent") or not all(r.get("confirmed") for r in receipts)
            or not isfinite(risk) or risk<=0):
        raise EntryWait("Waiting for verified protection on the other market.")
    remaining=[]
    verified=[]
    for pos in positions:
        if pos.symbol!=group_symbol(peer) or not owned(pos):
            remaining.append(pos)
            continue
        r=next((x for x in receipts if not x.get("closed") and x["position_id"]==position_id(pos)
                and x["ticket"]==pos.ticket),None)
        direction=1 if pos.type==0 else -1
        if (not r or pos.type!=r["side"] or not all(isfinite(v) and v>0 for v in
                (pos.volume,pos.sl,pos.tp,pos.price_open)) or abs(pos.volume-r["volume"])>1e-8
                or direction*(pos.sl-r["sl"]) < -r["tick_size"]/2
                or direction*(pos.price_open-r["worst"])>r["tick_size"]/2
                or abs(pos.tp-r["tp"])>r["tick_size"]/2):
            raise EntryWait("Other Instant position or protection changed. Verify MT5.")
        verified.append(pos.ticket)
    if not verified:raise EntryWait("Waiting for other market closure verification.")
    return remaining,risk,tuple(sorted(verified))

# Session opt-in. Store the version on each group so later arms never change open trades.
ADAPTIVE_EXIT="adaptive_v1"
ADAPTIVE_LIMIT=300
# Minimum gain and broker-confirmed stop lock in multiples of original fill risk.
EXIT_GATES=((90,.45,.10),(150,.75,.35),(210,1.05,.60))

def adaptive_exit(age,gain,locked,spread,*,zone_plan=False,structure_limit=None):
    """Continuously recheck progress, protection and retracement after each checkpoint."""
    limit=zones.LIMIT if zone_plan else ADAPTIVE_LIMIT
    if zone_plan and structure_limit in zones.HORIZONS:limit=structure_limit
    if age>=limit:return f"{limit}s time limit"
    if age<HOLD:return None
    if not all(isfinite(n) for n in (gain,locked,spread)) or spread<0 or spread>.20:
        return "Extension ended because spread or quote quality failed"
    gates=EXIT_GATES+zones.structure_gates(limit) if zone_plan else EXIT_GATES
    for seconds,min_gain,min_lock in reversed(gates):
        if age<seconds:continue
        if locked+1e-9<min_lock:return f"{seconds}s check · stop locked less than {min_lock:g}R"
        if gain+1e-9<min_gain:return f"{seconds}s check · gain below {min_gain:g}R"
        # Current executable price near a previously tightened stop implies a pullback.
        if gain-locked<.08:return "Extension ended on a pullback toward the protected stop"
        break
    return None

def run(adapter,account,candidate,armed,count,state,save,log,now=None,max_lot=None,group_lots=DEFAULT_GROUP_LOTS,sizing='auto',entry_allowed=None,profile='standard',auto_group=False,
        group_risk_percent=DEFAULT_GROUP_RISK_PERCENT,daily_risk_percent=DEFAULT_DAILY_RISK_PERCENT,independent=False,adaptive=False,zone_plan=False,gold_share=None,auto_reduce=False,
        demo_budget=None,gold_pause=COOLDOWN,btc_pause=COOLDOWN):
    demo_policy(demo_budget,gold_pause,btc_pause)
    now=time.time() if now is None else now
    if adapter.symbol not in CONTRACTS:raise RuntimeError("Unsupported Instant symbol.")
    a=guard(adapter,account,True)
    real=getattr(adapter,'live_engine',None)=='Instant'
    policy=fixed_usd(state,adapter.status()) if real else None
    if policy:
        sizing,max_lot,auto_reduce='fixed',policy['lots'],False
    if real and (demo_budget is not None or (not policy and group_risk_percent>state['risk_percent'])):
        raise RuntimeError('Live group risk cannot exceed account risk. Demo budgets are unavailable.')
    if type(count) is not int or not 1<=count<=MAX_GROUP:
        raise RuntimeError("Invalid Instant group size.")
    try:
        options=sizing_options(count,max_lot,group_lots,sizing,auto_group)
        group_lots=options['group_lots']
        risk_options(group_risk_percent,daily_risk_percent)
    except ValueError as exc:raise RuntimeError(str(exc)) from exc
    book=ledger(state,account)
    positions,orders=entry_portfolio(adapter,account)
    reserved=0
    peer_tickets=()
    manual=set()
    manual_risk=dict.fromkeys(CONTRACTS,0.)
    if independent:
        try:
            manual,manual_risk=manual_reservations(adapter,positions)
        except EntryWait as exc:
            return str(exc)
        positions=batch_positions(positions,manual)
        positions,reserved,peer_tickets=companion_exposure(book,adapter.symbol,positions)
    if positions or orders:
        return exposure_message(positions,orders,state.get("magic",526041))
    if any(g["status"]!="complete" or g.get("pending_send") or
           (g.get("outstanding") and (not independent or group_symbol(g)==adapter.symbol)) for g in book["groups"]):
        raise RuntimeError("Unresolved or outstanding Instant group; wait for reconciliation before further entries.")
    if not candidate or not -1<=now-candidate.get("stamp",0)<=MAX_AGE:
        return "Waiting for a fresh six-factor candidate."
    if (candidate.get("symbol")!=adapter.symbol or candidate.get("account")!=identity(account) or candidate["stamp"]<=armed
            or candidate.get("direction") not in (-1,1)
            or not isfinite(candidate.get("distance",0)) or candidate["distance"]<=0):
        return "Waiting for a new matching candidate after arming."
    if profile not in ('standard','superficial') or candidate.get('profile','standard')!=profile:
        return "Waiting for a matching Instant profile."
    if candidate.get('zone_entry') and zone_plan is not True:
        return "Adaptive zones are off."
    if candidate.get('zone_entry') and candidate.get('zone_minutes') not in (5,15,60):
        return "Waiting for a verified zone timeframe."
    if zone_plan and (profile!='standard' or adaptive or candidate.get('studio_rule') or candidate.get('studio_reason')
                      or not zones.valid(candidate.get('zone_context'),candidate['stamp'])):
        return "Waiting for a fresh Standard zone plan."
    if profile=='superficial':
        trends=(candidate.get('trend_120'),candidate.get('trend_180'))
        if not all(type(v) in (float,int) and .15<=candidate['direction']*v<=1 for v in trends):
            return "Waiting for both 2m and 3m confirmations."
    if any(group_symbol(g)==adapter.symbol and g["stamp"]>=candidate["stamp"] for g in book["groups"]):
        return "Candidate already attempted."
    last_flat=flat_time(book,adapter.symbol)
    cooldown=gold_pause if adapter.symbol==SYMBOL else btc_pause
    if now-last_flat<cooldown:
        return f"Re-entry cooldown. {cooldown-(now-last_flat):.1f}s left."
    minute,day=budget(book,now)
    daily=configured_day_limit(state,account)
    limits=[]
    if minute+count>MAX_MINUTE:limits.append(f"Last 60s · {minute}/{MAX_MINUTE} used")
    if day+count>daily:limits.append(f"UTC day · {day}/{daily} used")
    if limits:return f"Attempt limit reached for a group of {count}. "+". ".join(limits)+"."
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
    score=candidate.get('runner_score')
    runner=(candidate.get('runner') is True and type(score) in (int,float) and RUNNER_THRESHOLD<=score<=1)
    target_r=None
    if zone_plan:
        minimum=max(info.trade_stops_level*info.point,info.trade_tick_size)
        distance,target_r=zones.plan(candidate['zone_context'],direction,entry,tick.ask-tick.bid,distance,minimum,runner)
        # All child checks use the tighter distance and the quote used to size
        # this group. Preserve the original signal price for the drift check.
        candidate=dict(candidate,distance=distance,zone_reference=entry)
        check_zone_cost(candidate,tick)
    stop=price_round(entry-direction*distance,info,not buy)
    hold=RUNNER_HOLD if runner else HOLD
    if profile=='superficial':
        limit=candidate.get('hold_seconds')
        long_score=candidate.get('long_score')
        if (type(limit) is not int or limit not in (HOLD,MID_HOLD,RUNNER_HOLD)
                or runner!=(limit>HOLD)
                or (limit==RUNNER_HOLD and not (type(long_score) in (int,float) and RUNNER_THRESHOLD<=long_score<=1))):
            return "Waiting for a validated Superficial exit plan."
        hold=limit
    target=price_round(entry+direction*distance*(RUNNER_TARGET if runner else .39),info,buy)
    deviation=10
    worst=entry+direction*(deviation*float(info.point)+.10*distance)
    plan=candidate.get('studio_rule') or {}
    drawn=plan.get('shape')=='position'
    if drawn:
        # A position drawing has absolute protections. Never substitute a scalp target.
        stop,target=plan['stop'],plan['target']
        increment=float(info.trade_tick_size)
        if (not isfinite(increment) or increment<=0 or
                any(abs(v/increment-round(v/increment))>1e-6 for v in (plan['points'][0][1],stop,target))):
            raise EntryWait('Align entry, stop and target to the broker tick size.')
        if (adaptive or runner or count!=1 or direction*(entry-stop)<=0 or direction*(target-worst)<=0):
            raise EntryWait('Insufficient room for the drawn protections and fill allowance.')
    extension=None
    if zone_plan and not candidate.get('triangle_close'):
        extension=zones.extension(candidate['zone_context'],direction,tick.bid,tick.ask,worst,stop)
        if extension:
            hold,target_r=extension
            candidate['structure_minutes']=zones.HORIZONS[hold][0]
    quick=zone_plan and target_r in (zones.BREAKOUT_TARGET,zones.FAST_TARGET)
    if adaptive is True or zone_plan:
        if not zone_plan:target_r=2.0 if runner else 1.5
        # Include the permitted adverse fill and rounded stop in the planned reward.
        target=price_round(worst+direction*target_r*abs(worst-stop),info,buy)
        if not extension and not quick:hold=zones.LIMIT if zone_plan else ADAPTIVE_LIMIT
    adjustment=None
    if policy and policy.get('adaptive_sl') and not candidate.get('studio_rule'):
        boundary=None
        if zone_plan:
            boundary=candidate['zone_context']['support' if buy else 'resistance']
        try:
            stop,adjustment=fit_batch_stop(m,adapter.symbol,info,tick,direction,stop,worst,
                policy,count,1,boundary=boundary,scale_minimum=True)
        except NoStructuralStop as exc:raise EntryWait(str(exc)) from exc
        if adjustment:
            # Keep the original TP and conservative worst-fill allowance. Use
            # the actual tighter stop for drift, spread, receipt and trail checks.
            distance=direction*(entry-stop)
            candidate=dict(candidate,distance=distance)
            entry_tick(adapter,candidate,time.time())
    realized,totals,split=risk_totals(adapter,state,account)
    if real and policy:
        check_drawdown(adapter.status(),realized,state['equity_drawdown_limit'],state['equity_drawdown_disarm'],policy)
    elif real and state.get('enforce_equity_drawdown_breaker'):
        check_equity_drawdown(adapter.status(),realized,state['equity_drawdown_limit'],state['equity_drawdown_disarm'])
    inputs=size_inputs(adapter,a,state,info,side,worst,stop,realized)
    if real:inputs['maximum']=min(inputs['maximum'],state['max_lots'])
    inputs['market_totals']=totals
    if split:
        inputs.update(split,bot_reserved=reserved)
    reserved+=sum(manual_risk.values())
    if policy:
        reserved=max(reserved,reserved_open_risk(m))
        inputs['loss_per_lot']+=expected_trade_costs(m,adapter.symbol,info,buy,1.)
    inputs["reserved_risk"]=reserved
    inputs["own_reserved"]=0. if split else manual_risk[adapter.symbol]
    enforce=bool(policy) or bool(state.get('enforce_percent_risk'))
    sized=size_result(inputs,**options,symbol=adapter.symbol,policy=policy,demo_budget=demo_budget,gold_share=gold_share,auto_reduce=auto_reduce,group_risk_percent=group_risk_percent,daily_risk_percent=daily_risk_percent,
                      enforce_percent_risk=enforce,fixed_lot=state.get('fixed_lot',0.01))
    if enforce:
        if split and sized.get("daily_exhausted"):
            scope=sized['budget_scope']
            raw=(a.balance-realized)*split['account_cap']/100+realized if scope=='Account safety' else sized['daily_allowance']+split['bot_net']
            if raw>0:return scope+' budget reserved by open positions.'
            raise RuntimeError(scope+' daily loss limit reached.')
        if reserved and sized.get("daily_exhausted") and sized["daily_allowance"]+realized>0:
            return "Daily loss budget reserved by open positions."
        if sized.get('daily_exhausted'):raise RuntimeError('Daily USD loss budget exhausted.' if policy else 'Daily demo loss budget exhausted.')
    volume=sized['volume']
    if not volume:return sized['reason']+'. Entry skipped.'
    if drawn and abs(volume-plan['lots'])>1e-9:
        raise EntryWait('Broker step or risk limit would change the requested lots. Adjust the drawing.')
    count=sized['approved_count']
    # The account-currency cost for one minimum lot can be rounded. Price the
    # actual child size too, then reserve the more conservative group estimate.
    pnl=m.order_calc_profit(side,adapter.symbol,volume,worst,stop)
    if type(pnl) not in (int,float) or not isfinite(pnl) or pnl>=0:
        raise RuntimeError('Broker loss estimate unavailable for the approved lots.')
    fees=expected_trade_costs(m,adapter.symbol,info,buy,volume) if policy else 0.
    loss=max(sized['estimated_stop_loss'],(-pnl+fees)*count)
    if enforce:
        budget_limit=min(sized['group_risk_budget'],sized['daily_remaining'],sized.get('market_remaining',float('inf')))
        if loss>budget_limit and not isclose(loss,budget_limit,rel_tol=1e-12):
            raise EntryWait('Loss at the stop for the approved lots exceeds the group or daily risk budget.')
    sized['estimated_stop_loss']=loss
    group={"symbol":adapter.symbol,"time":now,"stamp":candidate["stamp"],"count":count,"status":"reserved","sent":0,"outstanding":True,"tickets":[],"receipts":[],"max_lot":max_lot,"sizing":sizing,"group_lots":group_lots,"auto_group":auto_group,"group_risk_percent":group_risk_percent,"daily_risk_percent":daily_risk_percent,"sized":sized,"runner":runner,"runner_score":score,"initial_distance":distance,"profile":profile,"hold_seconds":hold}
    if adjustment:
        group.update(stop_adjustment=adjustment,planned_stop=stop,planned_target=target)
    # Display metadata travels with the existing reservation, with no extra writes.
    if target_r:group.update(exit_policy=zones.FAST if quick else zones.POLICY if zone_plan else ADAPTIVE_EXIT,target_r=target_r)
    if extension:group.update(exit_policy=zones.STRUCTURE,structure_minutes=candidate['structure_minutes'])
    if zone_plan:
        group.update(zone_entry=bool(candidate.get('zone_entry')),zone_minutes=candidate.get('zone_minutes'),zone_context=candidate['zone_context'],
                     planned_stop=stop,planned_target=target)
    group['entry_side']='Buy' if buy else 'Sell'
    if drawn:
        group['studio_plan']=dict(entry=plan['points'][0][1],stop=stop,target=target,lots=volume,
                                  event=plan['event'],confirm_move=plan['confirm_move'])
    if candidate.get('studio_reason'):
        group['studio_reason']=candidate['studio_reason']
    if candidate.get('triangle_close'):
        group['triangle_close']=candidate['triangle_close']
        group['triangle_levels']=candidate.get('triangle_levels')
    if profile=='superficial':
        group['entry_trends']=[candidate.get('trend_120'),candidate.get('trend_180')]
    # Reserve the entire requested group, including unsubmitted children, on the first attempt.
    def reserve_group():
        group['time']=time.time() # conservative pace accounting through last reserved child
        if group not in book["groups"]:
            book["groups"].append(group)
        save()
    known=set()
    minimum=max(float(info.trade_stops_level)*float(info.point),float(info.trade_tick_size))
    if not isfinite(minimum) or minimum<=0:
        raise RuntimeError('Invalid broker protection distance.')
    def checked_price():
        tick,price=entry_tick(adapter,candidate,time.time())
        if adjustment:
            try:recheck_structure(m,adapter.symbol,tick,direction,adjustment)
            except NoStructuralStop as exc:raise EntryWait(str(exc)) from exc
        # The signal and first sizing tick can be on opposite sides of the
        # permitted drift band. Keep the full deviation inside the priced risk.
        if direction*(price-entry)>.10*distance+1e-10:
            raise EntryWait('Price moved beyond the sized risk allowance.')
        current=float(tick.bid if buy else tick.ask)
        if direction*(current-stop)<minimum or direction*(target-current)<minimum:
            which="stop" if direction*(current-stop)<minimum else "target"
            raise EntryWait(f"Broker protection distance not met. The {which} needs at least {minimum:.5f}.")
        return price
    try:
        for i in range(count):
            price=checked_price()
            request=dict(action=m.TRADE_ACTION_DEAL,symbol=adapter.symbol,volume=volume,type=side,price=price,
                         sl=stop,tp=target,deviation=deviation,magic=MAGIC,comment=TAG,type_filling=filling(m,info))
            def verify():
                verify_inventory()
                checked_price()
            def verify_inventory():
                existing,pending=entry_portfolio(adapter,account)
                if manual:
                    current_manual=[p for p in existing if manual_position(p)]
                    if (len(current_manual)!=len(manual) or not all(map(valid_manual_stop,current_manual))
                            or {manual_key(p) for p in current_manual}!=manual):
                        raise EntryWait("Manual exposure changed. Recheck daily risk before another entry.")
                    existing=batch_positions(existing,manual)
                if peer_tickets:
                    existing,_,current_peer=companion_exposure(book,adapter.symbol,existing)
                    if peer_tickets!=current_peer:raise EntryWait("Other market changed. Recheck daily risk.")
                actual={int(p.ticket) for p in existing}
                unexpected=[p for p in existing if p.symbol!=adapter.symbol or not owned(p) or int(p.ticket) not in known]
                if unexpected and not pending and all(manual_position(p) for p in unexpected):
                    raise EntryWait("Manual exposure changed. Recheck daily risk before another entry.")
                if pending or unexpected:
                    raise RuntimeError("Portfolio exposure changed during the batch.")
                if actual!=known:
                    raise EntryWait("A confirmed position closed before the next child; remaining entries skipped.")
                for p in existing:
                    r=next((r for r in group["receipts"] if r.get('ticket')==p.ticket),None)
                    if (not r or position_id(p)!=r['position_id'] or p.type!=r['side']
                            or not all(isfinite(v) and v>0 for v in (p.volume,p.sl,p.tp,p.price_open))
                            or abs(p.volume-r['volume'])>1e-8 or abs(p.sl-r['sl'])>r['tick_size']/2
                            or abs(p.tp-r['tp'])>r['tick_size']/2
                            or direction*(p.price_open-r['worst'])>r['tick_size']/2):
                        raise EntryWait("Earlier child position or protection changed. Remaining entries skipped.")
            def before_send():
                if policy:
                    # Already filled children are in the live inventory. Price
                    # only the remaining children against the unreserved budget.
                    current=adapter.status()
                    available=usd_remaining(policy,current,adapter.day_net(),reserved_open_risk(m))
                    if (loss/count)*(count-i)>available+1e-9:
                        raise EntryWait('Remaining fixed positions exceed the current daily USD budget.')
                if entry_allowed is not None and not entry_allowed():
                    raise EntryWait('Premium ended before submission. New entries stopped.')
                group["pending_send"]=dict(child=i+1,side=side,volume=volume,sl=stop,tp=target,
                    worst=worst,tick_size=float(info.trade_tick_size),time=time.time())
                save()
                try:
                    verify()
                except EntryWait:
                    # The native send has not been called yet. Retire only this
                    # unsent intent through the normal complete-group path.
                    group.pop("pending_send")
                    raise
            try:
                result=checked_send(adapter,account,request,reserve_group,verify,entry=True,before_send=before_send)
            except EntryDeclined as exc:
                # Recheck the entire inventory against the pre-send snapshot, including
                # any earlier children, before retiring this one unfilled intent.
                verify_inventory()
                guard(adapter,account)
                group["declined"]=dict(child=i+1,reason=str(exc),time=time.time())
                group.pop("pending_send")
                raise
            if not getattr(result,"order",0):
                raise RuntimeError("Instant broker did not return an opening order identifier; inspect MT5.")
            receipt=dict(group["pending_send"],order=int(result.order),deal=int(result.deal),accepted_at=time.time(),confirmed=False)
            group["receipts"].append(receipt)
            group["sent"]+=1
            group.pop("pending_send")
            group["status"]="awaiting_confirmation"
            save()
            log("instant_demo_fill",dict(symbol=adapter.symbol,order=int(result.order),deal=int(result.deal),
                                       volume=volume,child=i+1,account=identity(account)))
            guard(adapter,account)
            existing,pending=inventory(adapter)
            found=confirm_receipt(adapter,account,receipt,existing,pending)
            if found is None:
                return f"Broker accepted {group['sent']}/{count} positions; awaiting receipt confirmation. Remaining entries skipped."
            record_confirmation(group,receipt,found,save)
            pending=pending_blockers(m,pending,account,tuple(r["order"] for r in group["receipts"]))
            if manual:existing=batch_positions(existing,manual)
            unexpected=[p for p in existing if not owned(p) or (int(p.ticket) not in known and int(p.ticket)!=found["ticket"])]
            if unexpected and not pending and all(manual_position(p) for p in unexpected) and not price_stop(group):
                raise EntryWait("Manual exposure changed. Recheck daily risk before another entry.")
            if pending or unexpected:
                raise RuntimeError("Portfolio changed after Instant fill; inspect MT5.")
            if found["closed"]:
                group["status"]="complete"
                group["outstanding"]=bool(existing or pending)
                if not group["outstanding"]:mark_flat(book,adapter.symbol,time.time())
                save()
                if price_stop(group):raise RuntimeError(price_stop(group))
                return f"Broker confirmed {group['sent']}/{count} positions; a position closed before confirmation. Remaining entries skipped."
            known.add(found["ticket"])
            group["status"]="reserved"
            save()
    except EntryWait as exc:
        # Only expected pre-send or fully confirmed post-fill waits reach here. Confirmed children retain their
        # protection and full group attempt reservation; no ambiguous send is retried.
        if group in book["groups"]:
            if group.get("pending_send") or group["sent"]!=sum(1 for receipt in group["receipts"] if receipt.get("confirmed")):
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

def wait_for_close(group,p,book,now,save):
    if (not group.get('outstanding') or group.get('pending_send')
            or group.get('status') not in ('complete','verifying_close')):
        raise RuntimeError("Cannot identify closing Instant batch. Inspect MT5.")
    matches=[r for r in group['receipts'] if r.get('confirmed') and not r.get('closed')
             and r.get('position_id')==position_id(p) and r.get('ticket')==p.ticket
             and r['side']==p.type and abs(r['volume']-p.volume)<=1e-8]
    if len(matches)!=1:raise RuntimeError("Instant closing receipt mismatch. Inspect MT5.")
    matches[0]['close_check_at']=now
    group['status']='verifying_close'
    book['exits'][str(p.ticket)]='verifying_close'
    save()

def verify_closes(adapter,account,book,group,now,save,log):
    """A missing ticket alone never proves a fill or authorizes a replacement order."""
    guard(adapter,account)
    waiting=[r for r in group['receipts'] if 'close_check_at' in r]
    if not waiting:raise RuntimeError("Missing Instant closure journal. Inspect MT5.")
    for r in waiting:
        pid=r['position_id']
        rows=adapter.mt5.history_deals_get(position=pid) or ()
        deal=entry_deal(adapter.mt5,adapter.symbol,r,rows)
        if (not deal or int(deal.position_id)!=pid or deal.type!=r['side']
                or not position_closed(adapter.mt5,adapter.symbol,r,deal,rows)):
            if now-r['close_check_at']>RECEIPT_WAIT_LIMIT:
                raise RuntimeError(f"{adapter.symbol} #{r['ticket']} closure unverified after 120s. Inspect MT5.")
            return
    positions,orders=inventory(adapter)
    guard(adapter,account)
    for r in waiting:
        ids=(r['position_id'],r['ticket'])
        if any(p.ticket in ids or position_id(p) in ids for p in positions):
            raise RuntimeError("Closed Instant ticket still in MT5 inventory. Inspect MT5.")
        if any(getattr(o,'position_id',0) in ids for o in orders):
            raise RuntimeError("Pending order still references closing Instant position. Inspect MT5.")
    for r in waiting:
        r.pop('close_check_at')
        r['closed']=True
        book['exits'][str(r['ticket'])]='complete'
    group['status']='complete'
    if not positions and not pending_blockers(adapter.mt5,orders,account,tuple(r['order'] for r in group['receipts'])):
        group['outstanding']=False
        mark_flat(book,adapter.symbol,now)
    save()
    log('instant_close_verified',dict(symbol=adapter.symbol,tickets=[r['ticket'] for r in waiting]))

def manage(adapter,account,state,save,log,now=None,legacy_events=None):
    """Only own demo tickets. Broker SL/TP survive a host interruption."""
    now=time.time() if now is None else now
    if adapter.symbol not in CONTRACTS:raise RuntimeError("Unsupported Instant symbol.")
    guard(adapter,account)
    book=ledger(state,account)
    positions,orders=inventory(adapter)
    groups=[g for g in book["groups"] if group_symbol(g)==adapter.symbol]
    protected={r["order"] for g in groups for r in g.get("receipts",[])}
    blockers=pending_blockers(adapter.mt5,orders,account,protected)
    for group in groups:
        if group["status"]=="verifying_close":
            verify_closes(adapter,account,book,group,now,save,log)
            positions,orders=inventory(adapter)
            blockers=pending_blockers(adapter.mt5,orders,account,protected)
            continue
        if group["status"]=="complete":continue
        was_outstanding=group.get("outstanding")
        if "receipts" in group:
            if not reconcile_group(adapter,account,group,positions,orders,save,log):
                return len([p for p in positions if owned(p)])
        elif not reconcile_legacy_closed(adapter,account,group,legacy_events,positions,blockers,save,log):
            raise RuntimeError("Legacy Instant group cannot be verified yet. Inspect MT5; blocked until confirmed flat.")
        if was_outstanding and not group.get("outstanding"):
            mark_flat(book,adapter.symbol,now)
            save()
        if price_stop(group):raise RuntimeError(price_stop(group))
    tickets={t for g in groups for t in g.get("tickets",[])}
    identifiers={r["position_id"] for g in groups for r in g.get("receipts",[]) if r.get("confirmed")}
    own=[p for p in positions if owned(p) and (int(p.ticket) in tickets or position_id(p) in tickets or position_id(p) in identifiers)]
    if any(owned(p) and p not in own for p in positions):
        raise RuntimeError("Unrecognized Instant position; inspect MT5. No new entries or automatic management.")
    if not own:
        # Persist closure once, so restarts cannot bypass a group cooldown.
        if groups and groups[-1]["status"]=="complete" and groups[-1].get("outstanding") and not blockers:
            groups[-1]["outstanding"]=False
            mark_flat(book,adapter.symbol,now)
            save()
        return 0
    m=adapter.mt5
    info=m.symbol_info(adapter.symbol)
    if not info:
        raise RuntimeError("Instant contract unavailable for exit.")
    closed_during_check=set()
    deferred=[]
    for p in own:
        ticket=str(p.ticket)
        if ticket in book["exits"] or any(getattr(o,"position_id",0)==p.ticket for o in orders):
            continue
        tick=quote(adapter,now)
        buy=p.type==m.ORDER_TYPE_BUY
        direction=1 if buy else -1
        current=float(tick.bid if buy else tick.ask)
        # Only a confirmed receipt in this account's original group can extend a hold.
        group=next((g for g in reversed(groups) if any(r.get("confirmed") and
                    r.get("position_id")==position_id(p) for r in g.get("receipts",[]))),{})
        runner=bool(group.get("runner") and group.get("initial_distance",0)>0)
        cost_distance=group["initial_distance"] if runner else abs(p.tp-p.price_open)/.39
        if group.get('stop_adjustment'):
            cost_distance=direction*(p.price_open-group['planned_stop'])
        if group.get('studio_plan'):
            # Scale the existing protective trail to original fill risk, independently of reward.
            cost_distance=direction*(p.price_open-group['studio_plan']['stop'])
        movement=direction*(current-p.price_open)
        # Old extended groups retain their 180-second plan. A malformed new plan
        # cannot keep a ticket beyond the normal 90-second timeout.
        limit=group.get('hold_seconds',HOLD if group.get('profile')=='superficial' else RUNNER_HOLD)
        if type(limit) is not int or limit not in (MID_HOLD,RUNNER_HOLD):limit=HOLD
        protected=(runner and p.sl>0 and p.tp>0 and direction*(p.sl-p.price_open)>=.09*cost_distance
                   and movement>=.39*cost_distance and now-p.time<limit)
        spread_trail=group.get("exit_policy")==zones.FAST
        loss_review=spread_trail or group.get("exit_policy")==zones.FIXED_FAST
        fast=loss_review or group.get("exit_policy")==zones.PREVIOUS_FAST
        if fast or group.get("exit_policy")==zones.QUICK:
            cost_distance=group["initial_distance"]
        structure=group.get("exit_policy") in (zones.STRUCTURE,zones.LEGACY_STRUCTURE)
        structure_limit=zones.verified_limit(group) if structure else None
        zone_plan=structure or group.get("exit_policy")==zones.POLICY
        adaptive=zone_plan or group.get("exit_policy")==ADAPTIVE_EXIT
        reason=None
        if adaptive:
            receipt=next(r for r in group["receipts"] if r.get("confirmed") and r.get("position_id")==position_id(p))
            cost_distance=direction*(p.price_open-receipt["sl"])
            plan_valid=(structure_limit is not None and group['planned_stop']==receipt['sl']
                        and group['planned_target']==receipt['tp'] and group['entry_side']==('Buy' if buy else 'Sell') if structure else
                        group.get("hold_seconds")==(zones.LIMIT if zone_plan else ADAPTIVE_LIMIT)
                        and group.get("target_r") in (zones.TARGETS if zone_plan else (1.5,2.)))
            valid=(plan_valid
                   and isfinite(cost_distance) and cost_distance>0 and p.type==receipt["side"]
                   and p.sl>0 and p.tp>0 and abs(p.tp-receipt["tp"])<=receipt["tick_size"]/2)
            if valid:
                reason=adaptive_exit(now-p.time,movement/cost_distance,
                    direction*(p.sl-p.price_open)/cost_distance,(tick.ask-tick.bid)/cost_distance,
                    zone_plan=zone_plan,structure_limit=structure_limit)
            elif now-p.time>=HOLD:reason="Adaptive plan or broker protection could not be verified"
            else:continue
        elif loss_review and cost_distance>0:
            reason=zones.fast_exit(now-p.time,movement/cost_distance)
        if reason or (not adaptive and now-p.time>=HOLD and not protected):
            request=dict(action=m.TRADE_ACTION_DEAL,position=int(ticket),symbol=adapter.symbol,volume=float(p.volume),
                 type=m.ORDER_TYPE_SELL if buy else m.ORDER_TYPE_BUY,price=current,deviation=10,magic=MAGIC,
                 comment=TAG+" timeout",type_filling=filling(m,info))
            def reserve():
                book["exits"][ticket]="reserved";save()
            def verify():
                actual,pending=inventory(adapter)
                match=[q for q in actual if int(q.ticket)==int(ticket) and owned(q) and position_id(q)==position_id(p)]
                if not match and not any(q.ticket==p.ticket or position_id(q)==position_id(p) for q in actual):
                    raise PositionGone()
                if len(match)!=1 or abs(match[0].volume-p.volume)>1e-8 or any(getattr(o,"position_id",0)==p.ticket for o in pending):
                    raise RuntimeError("Instant exit inventory changed.")
            try:result=checked_send(adapter,account,request,reserve,verify)
            except PositionGone:
                wait_for_close(group,p,book,now,save)
                closed_during_check.add(ticket)
                continue
            if not adaptive and not reason:
                if not runner:reason="90s time limit"
                elif now-p.time>=limit:reason=f"{limit}s time limit"
                elif p.sl<=0 or p.tp<=0:reason="Extension ended because broker protection was missing"
                elif direction*(p.sl-p.price_open)<.09*cost_distance:reason="Extension ended because the stop locked less than 0.09R"
                else:reason="Extension ended because price gained less than 0.39R"
            detail=dict(symbol=adapter.symbol,position=int(ticket),deal=int(result.deal),
                        time=now,seconds=int(now-p.time),reason=reason)
            if group:group.setdefault('timed_exits',[]).append(detail)
            book["exits"][ticket]="complete";save()
            log("instant_demo_exit",detail)
        elif p.sl>0 and p.tp>0:
            # Trail only when it tightens the broker stop and remains outside freeze/stops levels.
            activation=zones.FAST_START if loss_review else .20 if fast else .40 if adaptive else .24
            if cost_distance>0 and movement>=activation*cost_distance:
                if adaptive:
                    # More space at speed. Tighten again as the target approaches.
                    gain=movement/cost_distance
                    gap=.20 if gain>=group["target_r"]*.85 else .35 if gain>=.75 else .25
                    if structure_limit:gap=zones.trail_gap(gain,group['target_r'],group['exit_policy']==zones.LEGACY_STRUCTURE)
                elif spread_trail:
                    gap=zones.fast_trail_gap(movement/cost_distance,(tick.ask-tick.bid)/cost_distance)
                    if gap is None:continue
                elif fast:gap=zones.FAST_GAP
                else:gap=.30 if runner and movement>=.54*cost_distance else .15
                proposed=price_round(current-direction*gap*cost_distance,info,not buy)
                minimum=max(info.trade_stops_level,getattr(info,"trade_freeze_level",0))*info.point
                if direction*(proposed-p.sl)>info.trade_tick_size and direction*(current-proposed)>=minimum:
                    request=dict(action=m.TRADE_ACTION_SLTP,position=int(ticket),symbol=adapter.symbol,sl=proposed,tp=float(p.tp),magic=MAGIC)
                    def verify_trail(rejected=False):
                        actual,pending=inventory(adapter)
                        match=[q for q in actual if int(q.ticket)==int(ticket) and owned(q) and position_id(q)==position_id(p)]
                        if not match and not any(q.ticket==p.ticket or position_id(q)==position_id(p) for q in actual):
                            raise PositionGone()
                        if len(match)!=1 or direction*(proposed-match[0].sl)<=0:
                            raise RuntimeError("Position changed before trailing update.")
                        if rejected:
                            guard(adapter,account)
                            q=match[0]
                            r=next((r for r in group.get('receipts',[]) if r.get('confirmed') and
                                    not r.get('closed') and r['position_id']==position_id(q) and r['ticket']==q.ticket),None)
                            if (not r or q.type!=r['side'] or q.volume!=r['volume'] or q.sl!=p.sl or
                                    q.tp!=r['tp'] or not all(isfinite(v) and v>0 for v in (q.sl,q.tp)) or
                                    direction*(q.sl-r['sl'])<0 or any(getattr(o,'position_id',0)==q.ticket for o in pending)):
                                raise RuntimeError("Cannot verify existing protection after rejected trail.")
                    try:
                        try:checked_send(adapter,account,request,lambda:None,verify_trail)
                        except TrailDeferred:
                            verify_trail(rejected=True)
                            deferred.append(ticket)
                            continue
                    except PositionGone:
                        wait_for_close(group,p,book,now,save)
                        closed_during_check.add(ticket)
                        continue
                    log("instant_demo_trail",dict(symbol=adapter.symbol,position=int(ticket),stop=proposed))
    if closed_during_check:
        for group in groups:
            if group['status']=='verifying_close':
                verify_closes(adapter,account,book,group,now,save,log)
    if deferred:
        raise TrailDeferred(f"{adapter.symbol} · MT5 rejected a tighter stop (10016). Existing stops verified. Entries paused for this check.")
    return len(own)-sum(book['exits'][ticket]=='complete' for ticket in closed_during_check)
