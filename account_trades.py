"""Read positions, pending orders and execution history from the signed-in MT5 account."""
from datetime import datetime, timedelta, timezone
from time import time
from math import isfinite
from types import SimpleNamespace
from demo_execution import MAGIC as SCALP_MAGIC
from instant_demo import MAGIC as INSTANT_MAGIC, identity
from broker import demo_deal_totals, hedging_demo,manual_entry_pending

SYMBOLS = ('XAUUSDm','BTCUSDm')
ORDER_TYPES = {0:'Buy',1:'Sell',2:'Buy limit',3:'Sell limit',4:'Buy stop',
               5:'Sell stop',6:'Buy stop limit',7:'Sell stop limit'}
ENTRIES = {0:'Entry',1:'Exit',2:'Reversal',3:'Close by'}


def trade_source(identifier, main_magic):
    """Identify the sender of this MT5 record, including manual exits."""
    if identifier == INSTANT_MAGIC:
        return 'Aurum Instant Scalp'
    if identifier == SCALP_MAGIC:
        return 'Aurum Scalp'
    if identifier == 0:
        return 'Manual'
    if identifier is not None and identifier == main_magic:
        return 'Aurum Main'
    return 'Other'


def label_live_positions(feed, main_magic):
    result = dict(feed, bot_magic=main_magic)
    if feed.get('positions') is not None:
        result['positions'] = [
            dict(p, source=trade_source(p.get('magic'), main_magic))
            for p in feed['positions']
        ]
    return result


def instant_performance(deals, positions):
    """Apply the same closed-position validation as Trade Autopsy."""
    from trade_review import summarize
    return instant_results(summarize(None,deals,positions,lambda d:trade_source(d.magic,None),full=True))


def instant_results(review):
    out = {}
    for symbol in SYMBOLS:
        incomplete = review['rejected'][symbol]
        closed=[(p['_closed_msc'],int(p['position']),p['net'],p['costs'],p['seconds'])
                for p in review['positions'] if p['symbol']==symbol and p['source']=='Aurum Instant Scalp']
        closed.sort()
        total = peak = drawdown = 0.
        for _, _, net, _, _ in closed:
            total += net
            peak = max(peak, total)
            drawdown = max(drawdown, peak-total)
        n = len(closed)
        wins = sum(r[2] > 0 for r in closed)
        losses = sum(r[2] < 0 for r in closed)
        gains=sum(r[2] for r in closed if r[2]>0)
        loss=-sum(r[2] for r in closed if r[2]<0)
        streak=worst=0
        for row in closed:
            streak=streak+1 if row[2]<0 else 0
            worst=max(worst,streak)
        out[symbol] = dict(expectancy=total/n if n else None,
            profit_factor=gains/loss if loss else None,
            average_win=gains/wins if wins else None,average_loss=-loss/losses if losses else None,
            last20_net=sum(r[2] for r in closed[-20:]) if n else None,
            loss_streak=streak,worst_loss_streak=worst,closed=n, wins=wins, losses=losses, breakeven=n-wins-losses,
            win_rate=wins/n if n else None, net=total if n else None,
            costs=sum(r[3] for r in closed) if n else None,
            closed_drawdown=drawdown if n else None,
            average_hold_seconds=sum(r[4] for r in closed)/n if n else None,
            excluded_incomplete=incomplete)
    return out

def daily_realized_snapshot(deals, now, before, after, magic):
    """Use the full account history, before the dashboard symbol and row filters."""
    try:
        balance=float(after.balance)
        if not isfinite(balance) or before.balance!=after.balance:
            return None
        stamp=now.timestamp()
        start=stamp//86400*86400
        net=manual=instant=other=0.
        for d in deals:
            if d.type not in (0,1) or d.time<start:
                continue
            if not isfinite(d.time) or d.time>stamp:
                return None
            value=float(d.profit+d.swap+d.commission+d.fee)
            net+=value
            sender=trade_source(getattr(d,'magic',None),magic)
            if sender=='Manual':
                manual+=value
            elif sender=='Aurum Instant Scalp':
                instant+=value
            else:
                other+=value
        if all(map(isfinite,(net,manual,instant,other))):
            row=dict(captured_at=stamp,balance=balance,net=net,manual=manual,instant=instant,other=other)
            try:
                _,bots,_=demo_deal_totals(deals,start,stamp)
                row['owners']=[bots.get(key,0.) for key in (magic,SCALP_MAGIC,INSTANT_MAGIC,0)]
            except (AttributeError,TypeError,ValueError,RuntimeError,OverflowError):
                pass  # Keep the account guard available if ownership is incomplete.
            return row
    except (TypeError,ValueError,AttributeError,OverflowError):
        return None


def trade_snapshot(mt5, magic, ledger=None, *, compute=None):
    before = mt5.account_info()
    terminal = mt5.terminal_info()
    if not before or not terminal or not terminal.connected:
        raise RuntimeError('Waiting for a connected MT5 account.')
    now = datetime.now(timezone.utc)
    start = now-timedelta(days=90)
    captured=time()
    positions = mt5.positions_get()
    orders = mt5.orders_get()
    deals = mt5.history_deals_get(start,now)
    if positions is None or orders is None or deals is None:
        raise RuntimeError('MT5 could not load positions, orders or history. Try again after the terminal syncs.')
    after = mt5.account_info()
    if not after or (before.login,before.server)!=(after.login,after.server):
        raise RuntimeError('MT5 account changed while loading trades. Waiting for a fresh snapshot.')

    def origin(row):
        return trade_source(getattr(row, 'magic', None), magic)

    open_positions = [
        dict(ticket=int(p.ticket),position_id=int(getattr(p,'identifier',0) or 0),
             symbol=p.symbol,side=ORDER_TYPES.get(p.type,str(p.type)),
             volume=float(p.volume),opened=int(p.time),entry=float(p.price_open),
             current=float(p.price_current),stop=float(p.sl),target=float(p.tp),
             profit=float(p.profit),swap=float(p.swap),source=origin(p))
        for p in positions if p.symbol in SYMBOLS
    ]
    pending_orders = [
        dict(ticket=int(o.ticket),symbol=o.symbol,side=ORDER_TYPES.get(o.type,str(o.type)),
             volume=float(o.volume_current),created=int(o.time_setup),entry=float(o.price_open),
             stop=float(o.sl),target=float(o.tp),source=origin(o),
             blocks_aurum=not (hedging_demo(mt5,after) and manual_entry_pending(o)))
        for o in orders if o.symbol in SYMBOLS
    ]
    # Snapshot receipt facts on the owner. Never hand the CPU pool the MT5
    # module or a mutable batch that can change while urgent orders are managed.
    book=(ledger or {}).get(identity((after.login,after.server)),{})
    groups=tuple(dict(g,receipts=tuple(dict(r) for r in g.get('receipts',())))
                 for g in book.get('groups',()))
    reasons=SimpleNamespace(**{name:getattr(mt5,name) for name in (
        'DEAL_REASON_SL','DEAL_REASON_TP','DEAL_REASON_SO','DEAL_REASON_CLIENT',
        'DEAL_REASON_MOBILE','DEAL_REASON_WEB','DEAL_REASON_EXPERT') if hasattr(mt5,name)})
    args=(reasons,tuple(deals),tuple(positions),groups,magic)
    stats=compute(history_stats,*args) if compute else history_stats(*args)
    if compute:
        current=mt5.account_info()
        if not current or (current.login,current.server)!=(after.login,after.server):
            raise RuntimeError('MT5 account changed during review. Waiting for a fresh snapshot.')
    return dict(**stats,hedging_demo=hedging_demo(mt5,after),daily_realized=daily_realized_snapshot(deals,now,before,after,magic),
                positions_updated_at=captured,updated_at=time(),account=int(after.login),
                server=after.server,currency=after.currency,positions=open_positions,orders=pending_orders,
                total_positions=len(positions),total_orders=len(orders),history_from=int(start.timestamp()),
                floating=sum(p['profit']+p['swap'] for p in open_positions))


def history_stats(reasons, deals, positions, groups, magic):
    """Pure analysis of the same broker snapshot for all three account views."""
    def origin(row):
        return trade_source(getattr(row, 'magic', None), magic)

    executions = sorted([d for d in deals if d.symbol in SYMBOLS and d.type in (0,1)],
                        key=lambda d:(d.time_msc,d.ticket),reverse=True)
    history = [
        dict(ticket=int(d.ticket),position_id=int(d.position_id),symbol=d.symbol,
             side=ORDER_TYPES[d.type],event=ENTRIES.get(d.entry,str(d.entry)),
             time=int(d.time),time_msc=int(d.time_msc),volume=float(d.volume),price=float(d.price),
             profit=float(d.profit),commission=float(d.commission),swap=float(d.swap),
             fee=float(d.fee),net=float(d.profit+d.commission+d.swap+d.fee),source=origin(d))
        for d in executions[:500] if all(map(isfinite,(d.time,d.volume,d.price,d.profit,d.commission,
            d.swap,d.fee,d.profit+d.commission+d.swap+d.fee)))
    ]
    review=performance=lab=closed_rows=None
    try:
        from trade_review import summarize, LIMIT
        full=summarize(reasons,executions,positions,origin,full=True)
        review=dict(total=full['total'],excluded=full['excluded'],positions=[
            dict({k:v for k,v in p.items() if not k.startswith('_')},closed_msc=p['_closed_msc']) for p in full['positions'][:LIMIT]])
        # Compact full-window facts for demo reviews, independent of the UI row limit.
        closed_rows=tuple((p['source'],p['symbol'],p['_closed_msc'],p['net']) for p in full['positions'])
        performance=instant_results(full)
        from performance_lab import analyze
        lab=analyze(full['positions'],groups)
    except Exception:
        pass  # An unavailable review must never suppress the broker snapshot.
    return dict(review=review,_closed_rows=closed_rows,performance_lab=lab,deals=history,history_total=len(executions),
                history_invalid=min(len(executions),500)-len(history),
                instant_performance=performance)
