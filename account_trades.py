"""Read positions, pending orders and execution history from the signed-in MT5 account."""
from datetime import datetime, timedelta, timezone
from time import time
from demo_execution import MAGIC as SCALP_MAGIC
from instant_demo import MAGIC as INSTANT_MAGIC
from broker import hedging_demo,manual_entry_pending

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
    """Summarize completed Instant positions only; include all linked execution costs.
    History may start mid-position. Missing/ambiguous records are excluded, never guessed.
    Drawdown is measured on closed-position net outcomes, not account equity.
    """
    by_position = {}
    active = {(p.symbol, int(getattr(p, 'identifier', p.ticket))) for p in positions}
    for d in deals:
        by_position.setdefault((d.symbol, int(d.position_id)), []).append(d)
    out = {}
    for symbol in SYMBOLS:
        closed, incomplete = [], 0
        for key, rows in by_position.items():
            if key[0] != symbol:
                continue
            entries = [d for d in rows if d.entry == 0]
            if not any(d.magic == INSTANT_MAGIC for d in entries):
                continue
            if key in active:
                continue
            exits = [d for d in rows if d.entry in (1, 3)]
            if (not exits or any(d.magic != INSTANT_MAGIC for d in entries)
                    or any(d.entry not in (0, 1, 3) for d in rows)
                    or abs(sum(d.volume for d in entries)-sum(d.volume for d in exits)) > 1e-7):
                incomplete += 1
                continue
            cost = sum(float(d.commission+d.swap+d.fee) for d in rows)
            net = sum(float(d.profit) for d in rows) + cost
            closed.append((max(d.time_msc for d in exits), key[1], net, cost,
                           max(d.time for d in exits)-min(d.time for d in entries)))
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

def trade_snapshot(mt5, magic):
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
    executions = sorted([d for d in deals if d.symbol in SYMBOLS and d.type in (0,1)],
                        key=lambda d:(d.time_msc,d.ticket),reverse=True)
    history = [
        dict(ticket=int(d.ticket),position_id=int(d.position_id),symbol=d.symbol,
             side=ORDER_TYPES[d.type],event=ENTRIES.get(d.entry,str(d.entry)),
             time=int(d.time),volume=float(d.volume),price=float(d.price),
             profit=float(d.profit),commission=float(d.commission),swap=float(d.swap),
             fee=float(d.fee),net=float(d.profit+d.commission+d.swap+d.fee),source=origin(d))
        for d in executions[:500]
    ]
    try:
        from trade_review import summarize
        review=summarize(mt5,executions,positions,origin)
    except Exception:
        review=None  # Diagnostics must never suppress the broker snapshot.
    return dict(review=review,positions_updated_at=captured,updated_at=time(),account=int(after.login),server=after.server,currency=after.currency,
                positions=open_positions,orders=pending_orders,deals=history,
                total_positions=len(positions),total_orders=len(orders),
                history_from=int(start.timestamp()),history_total=len(executions),
                instant_performance=instant_performance(executions,positions),
                floating=sum(p['profit']+p['swap'] for p in open_positions))
