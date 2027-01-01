"""MetaTrader 5 terminal adapter. Import occurs only on a Windows installation with MT5."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from core import Bar
from training import closed_rates,H1_HISTORY
from math import ceil, floor, isfinite, isclose
from pathlib import Path
import json
import time

SUPPORTED_SYMBOLS = {'XAUUSDm': 'XAU', 'BTCUSDm': 'BTC'}
# Conservative adverse-fill allowances in broker points. Floors keep quiet gold
# markets at the previous 10-point buffer; Bitcoin needs a wider floor because
# the same point count is a much smaller cash move.
DEVIATION_LIMITS = {
    'XAUUSDm': dict(floor=10, ceiling=80),
    'BTCUSDm': dict(floor=40, ceiling=1500),
}
# Warmup-window medians from Exness M15 candles, Dec 2024-May 2025. Used only
# when a rolling typical cannot be measured. Live and backtest otherwise pass
# causal rolling medians from already closed bars.
TYPICAL_CONDITIONS = {
    'XAUUSDm': dict(atr=3.92, spread=0.16),
    'BTCUSDm': dict(atr=302.53, spread=28.81),
}
TYPICAL_LOOKBACK = 96
DEFAULT_EQUITY_DRAWDOWN_LIMIT = 1.5
COMMISSION_LOOKBACK_DAYS = 7

class TerminalOffline(RuntimeError):
    """An offline status read, never an order submission failure."""

class DrawdownLimit(RuntimeError):
    """Floating equity drawdown blocked a new entry."""
    def __init__(self, message, disarm=False):
        super().__init__(message)
        self.disarm = bool(disarm)

def _finite(value):
    return isinstance(value,(int,float)) and not isinstance(value,bool) and isfinite(value)

def _fresh_quote(tick):
    return (tick is not None and all(_finite(getattr(tick,key,None)) for key in ('bid','ask','time'))
            and 0<tick.bid<=tick.ask and -2<=time.time()-tick.time<=10)

def _bar_value(bar, key, index):
    if isinstance(bar, dict):
        return bar.get(key)
    if getattr(getattr(bar,'dtype',None),'names',None):
        # MT5 stores tick_volume before spread. Convert NumPy scalars to Python.
        return bar[key].item() if key in bar.dtype.names else None
    try:
        return bar[index]
    except Exception:
        return getattr(bar, key, None)

def typical_conditions_from_bars(bars):
    """Median true range and spread from already closed candles."""
    ranges, spreads = [], []
    previous_close = None
    for bar in (() if bars is None else bars):
        high, low, close, spread = (_bar_value(bar, 'high', 2), _bar_value(bar, 'low', 3),
                                    _bar_value(bar, 'close', 4), _bar_value(bar, 'spread', 5))
        if not all(_finite(v) for v in (high, low, close)) or high < low:
            previous_close = close if _finite(close) else previous_close
            continue
        true_range = high - low
        if previous_close is not None:
            true_range = max(true_range, abs(high - previous_close), abs(low - previous_close))
        ranges.append(true_range)
        if _finite(spread) and spread >= 0:
            spreads.append(spread)
        previous_close = close
    if not ranges:
        return None, None
    ranges.sort(); spreads.sort()
    typical_atr = ranges[len(ranges)//2]
    typical_spread = spreads[len(spreads)//2] if spreads else None
    if typical_atr <= 0:
        return None, typical_spread
    return typical_atr, typical_spread

def recent_typical_conditions(mt5, symbol, lookback=TYPICAL_LOOKBACK):
    """Read closed M15 bars when the terminal provides OHLC; otherwise fall back."""
    try:
        frame = getattr(mt5, 'TIMEFRAME_M15', 15)
        bars = mt5.copy_rates_from_pos(symbol, frame, 1, lookback)
    except Exception:
        bars = None
    typical_atr, typical_spread = typical_conditions_from_bars(bars)
    fallback = TYPICAL_CONDITIONS[symbol]
    return (typical_atr or fallback['atr'],
            typical_spread if typical_spread and typical_spread > 0 else fallback['spread'])

def order_deviation(symbol, point, atr, spread, typical_atr=None, typical_spread=None):
    """Scale MT5 deviation by volatility and spread relative to typical conditions.

    Raw spread in broker points saturates the old formula on gold and Bitcoin,
    so the allowance now rises when ATR or spread is high versus typical
    conditions and falls when the market is quiet. Floors and ceilings are unchanged.
    """
    if symbol not in DEVIATION_LIMITS:
        raise RuntimeError('Unsupported trading symbol.')
    if not all(_finite(v) and v>0 for v in (point, atr)) or not _finite(spread) or spread<0:
        raise RuntimeError('Invalid quote or volatility for the slippage allowance.')
    limits = DEVIATION_LIMITS[symbol]
    fallback = TYPICAL_CONDITIONS[symbol]
    typical_atr = typical_atr if _finite(typical_atr) and typical_atr > 0 else fallback['atr']
    typical_spread = typical_spread if _finite(typical_spread) and typical_spread > 0 else fallback['spread']
    atr_ratio = atr / typical_atr
    spread_ratio = spread / typical_spread
    stress = max(atr_ratio, spread_ratio)
    # Half of typical -> floor; typical -> about one third of the band; twice typical -> ceiling.
    unit = min(1.0, max(0.0, (stress - 0.5) / 1.5))
    raw = limits['floor'] + unit * (limits['ceiling'] - limits['floor'])
    return int(min(limits['ceiling'], max(limits['floor'], round(raw))))

def start_of_day_balance(status, net):
    if not _finite(net) or not all(_finite(status.get(k)) for k in ('balance', 'equity')):
        raise RuntimeError('Invalid account balance, equity or daily result.')
    start = status['balance'] - net
    if not _finite(start) or start <= 0:
        raise RuntimeError('Invalid account balance, equity, daily result or risk limit.')
    return start

def equity_drawdown_percent(status, net):
    start = start_of_day_balance(status, net)
    drawdown = (start - status['equity']) / start * 100
    if not _finite(drawdown):
        raise RuntimeError('Invalid account balance, equity or daily result.')
    return max(0.0, drawdown)

def check_equity_drawdown(status, net, limit, disarm=False):
    if not _finite(limit) or limit <= 0:
        raise RuntimeError('Invalid equity drawdown limit.')
    drawdown = equity_drawdown_percent(status, net)
    if drawdown + 1e-12 >= limit:
        raise DrawdownLimit(
            f'Floating equity drawdown {drawdown:.2f}% reached the {limit:g}% limit.',
            disarm=disarm)
    return drawdown

def validate_fixed_usd(policy,max_lots):
    if (not isinstance(policy,dict) or set(policy)-{'adaptive_sl'}!={'lots','batch','daily'}
            or type(policy.get('adaptive_sl',False)) is not bool):
        raise ValueError('Enter fixed lots and both USD limits.')
    if any(not _finite(policy[k]) or policy[k]<=0 for k in ('lots','batch','daily')):
        raise ValueError('Fixed lots and USD limits must be positive numbers.')
    if not _finite(max_lots) or policy['lots']>min(max_lots,1.) or round(policy['lots'],8)!=policy['lots']:
        raise ValueError('Fixed lots exceed the account or 1 lot position ceiling.')
    if any(round(policy[k],2)!=policy[k] for k in ('batch','daily')) or policy['batch']>policy['daily']:
        raise ValueError('Use USD cents and a daily limit at least as large as one batch.')
    return policy


def fixed_usd(settings,status):
    if status.get('account_type')!='real':return None
    key=f"{status.get('server')}:{status.get('account')}"
    profiles=settings.get('fixed_usd_accounts',{})
    if key not in profiles:return None
    if status.get('currency')!='USD':raise ValueError('Fixed dollar sizing requires a USD account.')
    return validate_fixed_usd(profiles[key],settings['max_lots'])


class NoStructuralStop(RuntimeError):
    """A fresh signal is required before reconsidering this setup."""


def stop_structure(m,symbol,minutes,tick,direction):
    """Confirm a two-sided pivot with closed bars. The open bar can veto it."""
    period=minutes*60
    try:
        frame=getattr(m,f'TIMEFRAME_M{minutes}' if minutes<60 else 'TIMEFRAME_H1')
        bars=m.copy_rates_from_pos(symbol,frame,0,17)
        if bars is None or len(bars)!=17:raise ValueError
        current=int(tick.time)//period*period
        for i,bar in enumerate(bars):
            stamp=_bar_value(bar,'time',0)
            high,low,close=(_bar_value(bar,k,j) for k,j in [('high',2),('low',3),('close',4)])
            if (stamp!=current-(16-i)*period or not all(_finite(x) for x in (high,low,close))
                    or not 0<low<=close<=high):raise ValueError
        typical,_=typical_conditions_from_bars(bars[:-1])
        if not typical:raise ValueError
    except Exception as exc:
        raise NoStructuralStop('Adaptive SL needs fresh, continuous candle history.') from exc
    # Transform highs so buys and sells use the same strict pivot test.
    values=[direction*(_bar_value(b,'low',3) if direction==1 else _bar_value(b,'high',2)) for b in bars]
    for i in range(13,3,-1):
        if values[i]<min(values[i-2:i]+values[i+1:i+3]):
            if min(*values[i+1:],direction*tick.bid)<=values[i]:break
            return direction*values[i],typical,current
    raise NoStructuralStop('Adaptive SL found no intact confirmed swing.')


def fit_batch_stop(m,symbol,info,tick,direction,original,worst,policy,count,minutes,
                   *,boundary=None,spread_multiple=5,scale_minimum=False):
    """Keep the widest affordable tick outside the buffered invalidation level."""
    if not policy or not policy.get('adaptive_sl'):return original,None
    buy=direction==1
    side=m.ORDER_TYPE_BUY if buy else m.ORDER_TYPE_SELL
    lots=policy['lots']
    fees=expected_trade_costs(m,symbol,info,buy,lots)
    def cost(price):
        def loss(volume):
            pnl=m.order_calc_profit(side,symbol,volume,worst,price)
            if not _finite(pnl) or pnl>=0:raise NoStructuralStop('Adaptive SL risk estimate unavailable.')
            return -pnl
        amount=loss(lots)
        if scale_minimum and lots!=info.volume_min:
            amount=max(amount,loss(info.volume_min)*lots/info.volume_min)
        return (amount+fees)*count
    initial=cost(original)
    if initial<=policy['batch']+1e-12:return original,None
    pivot,typical,bar=stop_structure(m,symbol,minutes,tick,direction)
    step=float(info.trade_tick_size)
    spread=tick.ask-tick.bid
    entry=tick.ask if buy else tick.bid
    # MT5 candles are bid prices. Short stops trigger on ask.
    edge=pivot if buy else pivot+spread
    if boundary is not None:
        edge=min(edge,boundary) if buy else max(edge,boundary)
    buffer=max(step,spread,.15*typical)
    required=max(direction*(entry-edge)+buffer,spread_multiple*spread,
                 spread+max(info.trade_stops_level*info.point,step),.5*typical)
    limit=entry-direction*required
    start=round(original/step)
    end=floor(direction*limit/step+1e-9)
    last=end-direction*start
    def price(n):return round((start+direction*n)*step,info.digits)
    if last<1 or cost(price(last))>policy['batch']+1e-12:
        raise NoStructuralStop('Batch limit would put the stop inside protected structure. Entry skipped.')
    lo,hi=1,last
    while lo<hi:
        mid=(lo+hi)//2
        if cost(price(mid))<=policy['batch']+1e-12:hi=mid
        else:lo=mid+1
    adjusted=price(lo)
    if direction*(adjusted-original)<=0 or direction*(entry-adjusted)+1e-10<required:
        raise NoStructuralStop('No valid structural stop on the broker tick grid.')
    return adjusted,dict(original=original,adjusted=adjusted,pivot=pivot,minutes=minutes,
                         bar=bar,initial_loss=initial,loss=cost(adjusted),buffer=buffer)


def recheck_structure(m,symbol,tick,direction,details):
    if not details:return
    pivot,_,bar=stop_structure(m,symbol,details['minutes'],tick,direction)
    if (bar!=details['bar'] or pivot!=details['pivot'] or tick.ask-tick.bid>details['buffer']+1e-10):
        raise NoStructuralStop('Market structure or spread changed before submission.')


def usd_remaining(policy,status,net,reserved=0.):
    start=start_of_day_balance(status,net)
    if status.get('currency')!='USD' or not _finite(reserved) or reserved<0:
        raise RuntimeError('Cannot verify USD exposure.')
    # Profits never increase the approved amount. Include current floating losses.
    return policy['daily']+min(0.,net,status['equity']-start)-reserved


def check_drawdown(status,net,limit,disarm,policy=None):
    if not policy:return check_equity_drawdown(status,net,limit,disarm)
    if usd_remaining(policy,status,net)<=0:
        raise DrawdownLimit('Daily USD equity loss limit reached.',disarm=disarm)


def _risk_budget(status,net,risk_percent,daily_limit,reserved=0.):
    # Never let min(finite, NaN) silently select the larger allowance.
    if (not _finite(net) or not _finite(reserved) or reserved < 0
            or not all(_finite(v) and v>0 for v in
            (status['balance'],status['equity'],risk_percent,daily_limit))):
        raise RuntimeError('Invalid account balance, equity, daily result or risk limit.')
    start_balance=status['balance']-net
    remaining=start_balance*daily_limit/100+net-reserved
    risk=status['equity']*risk_percent/100
    if not all(_finite(v) and v>0 for v in (start_balance,risk)):
        raise RuntimeError('Daily loss budget is exhausted or unavailable.')
    if not _finite(remaining) or remaining<=0:
        raise RuntimeError('Daily loss budget is exhausted or reserved by open positions.')
    return min(risk,remaining)

def _inventory(getter, symbols=SUPPORTED_SYMBOLS):
    try:
        rows = getter()
        if rows is not None:
            return list(rows)
    except TypeError:
        rows = None
    collected = []
    for symbol in symbols:
        part = getter(symbol=symbol)
        if part is None:
            return None
        collected.extend(part)
    return collected

def _commission_per_lot(m, symbol):
    now = datetime.now(timezone.utc)
    deals = m.history_deals_get(now - timedelta(days=COMMISSION_LOOKBACK_DAYS), now)
    if deals is None:
        raise RuntimeError('Cannot read account deal history for commission estimates.')
    lots = commission = 0.0
    for deal in deals:
        if getattr(deal, 'symbol', None) != symbol:
            continue
        if getattr(deal, 'type', None) not in (getattr(m, 'DEAL_TYPE_BUY', 0), getattr(m, 'DEAL_TYPE_SELL', 1)):
            continue
        volume = getattr(deal, 'volume', None)
        fee = getattr(deal, 'commission', 0.0)
        if not _finite(volume) or volume <= 0 or not _finite(fee):
            continue
        lots += volume
        commission += abs(float(fee))
    if lots <= 0 or not _finite(commission):
        return 0.0
    return commission / lots

def _swap_cost(info, buy, volume):
    raw = getattr(info, 'swap_long' if buy else 'swap_short', None)
    if not _finite(raw) or raw >= 0 or not _finite(volume) or volume <= 0:
        return 0.0
    mode = getattr(info, 'swap_mode', None)
    if mode in (None, 1, 2, 3):
        cost = -float(raw) * volume
        return cost if _finite(cost) and cost > 0 else 0.0
    if mode == 0:
        tick_size = getattr(info, 'trade_tick_size', None)
        tick_value = getattr(info, 'trade_tick_value_loss', None)
        if tick_value is None:
            tick_value = getattr(info, 'trade_tick_value', None)
        point = getattr(info, 'point', None)
        if all(_finite(v) and v > 0 for v in (tick_size, tick_value, point)):
            cost = (-float(raw)) * (point / tick_size) * tick_value * volume
            return cost if _finite(cost) and cost > 0 else 0.0
    return 0.0

def expected_trade_costs(m, symbol, info, buy, volume):
    """Round-trip commission plus one day of adverse swap, when the broker reports them."""
    commission = 2.0 * _commission_per_lot(m, symbol) * volume
    swap = _swap_cost(info, buy, volume)
    total = commission + swap
    if not _finite(total) or total < 0:
        raise RuntimeError('Expected commission or swap is unavailable.')
    return total

def _stop_risk_amount(m, side, symbol, volume, price, stop):
    pnl = m.order_calc_profit(side, symbol, volume, price, stop)
    if not _finite(pnl):
        raise RuntimeError('Broker cannot calculate loss to the stop.')
    return max(0.0, -pnl)

def reserved_open_risk(m, extra=0.0):
    """Cash still at risk if every open stop is hit, plus any caller-supplied paper risk."""
    if not _finite(extra) or extra < 0:
        raise RuntimeError('Invalid reserved paper risk.')
    positions = _inventory(m.positions_get)
    orders = _inventory(m.orders_get)
    if positions is None or orders is None:
        raise RuntimeError('Cannot read account exposure for the daily risk budget.')
    reserved = float(extra)
    for position in positions:
        stop = getattr(position, 'sl', None)
        volume = getattr(position, 'volume', None)
        side = getattr(position, 'type', None)
        symbol = getattr(position, 'symbol', None)
        if (side not in (getattr(m, 'ORDER_TYPE_BUY', 0), getattr(m, 'ORDER_TYPE_SELL', 1))
                or not _finite(volume) or volume <= 0 or not symbol):
            raise RuntimeError('Open position risk cannot be verified.')
        if not _finite(stop) or stop <= 0:
            raise RuntimeError('An open position has no stop-loss. New entries are blocked.')
        tick = m.symbol_info_tick(symbol)
        if not _fresh_quote(tick):
            raise RuntimeError('A fresh valid broker quote is required to reserve open risk.')
        price = tick.bid if side == getattr(m, 'ORDER_TYPE_BUY', 0) else tick.ask
        reserved += _stop_risk_amount(m, side, symbol, volume, price, stop)
    for order in orders:
        stop = getattr(order, 'sl', None)
        volume = getattr(order, 'volume_current', None)
        if volume is None:
            volume = getattr(order, 'volume', None)
        side = getattr(order, 'type', None)
        symbol = getattr(order, 'symbol', None)
        price = getattr(order, 'price_open', None)
        if price is None:
            price = getattr(order, 'price', None)
        # Closing orders inherit the position stop; only working entries add risk.
        if getattr(order, 'position_id', 0) or getattr(order, 'position_by_id', 0):
            continue
        # Human pending entries without a stop still occupy a symbol, but their
        # unbounded risk cannot be reserved. Block additional bot entries.
        if not _finite(stop) or stop <= 0:
            raise RuntimeError('A pending order has no stop-loss. New entries are blocked.')
        if (not _finite(volume) or volume <= 0 or not symbol or not _finite(price) or price <= 0
                or side not in range(8)):
            raise RuntimeError('Pending order risk cannot be verified.')
        buy = side in (getattr(m, 'ORDER_TYPE_BUY', 0), 2, 4, 6)
        reserved += _stop_risk_amount(
            m, getattr(m, 'ORDER_TYPE_BUY', 0) if buy else getattr(m, 'ORDER_TYPE_SELL', 1),
            symbol, volume, price, stop)
    if not _finite(reserved) or reserved < 0:
        raise RuntimeError('Open risk reservation is unavailable.')
    return reserved

def paper_reserved_risk(m, positions, account):
    reserved = 0.0
    for position in positions or ():
        if (position.get('account'), position.get('server')) != tuple(account):
            continue
        symbol = position.get('symbol')
        volume = position.get('volume')
        stop = position.get('sl')
        direction = position.get('direction')
        if (symbol not in SUPPORTED_SYMBOLS or direction not in (-1, 1)
                or not _finite(volume) or volume <= 0 or not _finite(stop) or stop <= 0):
            raise RuntimeError('Paper position risk cannot be verified.')
        tick = m.symbol_info_tick(symbol)
        if not _fresh_quote(tick):
            raise RuntimeError('A fresh valid broker quote is required to reserve paper risk.')
        side = getattr(m, 'ORDER_TYPE_BUY', 0) if direction == 1 else getattr(m, 'ORDER_TYPE_SELL', 1)
        price = tick.bid if direction == 1 else tick.ask
        reserved += _stop_risk_amount(m, side, symbol, volume, price, stop)
    return reserved

# SYMBOL_FILLING_MODE is a bit mask (MQL5 flags 1 and 2), not the
# ORDER_FILLING_* enumeration. Python MT5 wheels need not export the symbol flags.
def select_filling(m, info, allow_return=False):
    mask=getattr(info,'filling_mode',None)
    if type(mask) is not int or mask<0:
        raise RuntimeError('Broker filling policy is unavailable.')
    if mask & 1:return m.ORDER_FILLING_FOK
    if mask & 2:return m.ORDER_FILLING_IOC
    # RETURN may leave a partially filled order active; Instant deliberately forbids it.
    execution=getattr(info,'trade_exemode',None)
    market=getattr(m,'SYMBOL_TRADE_EXECUTION_MARKET',2)
    if allow_return and execution in (0,1,2,3) and execution!=market:
        return m.ORDER_FILLING_RETURN
    raise RuntimeError('No supported broker order fill policy.')

def manual_entry_pending(order):
    """Only explicitly human, placed entry orders are independent of demo engines.
    MT5 order reasons CLIENT/MOBILE/WEB=0/1/2, types LIMIT/STOP/STOP_LIMIT=2..7,
    state PLACED=1. Missing or contradictory metadata remains a blocker.
    """
    return (type(getattr(order,'ticket',None)) is int and order.ticket>0
            and type(getattr(order,'magic',None)) is int and order.magic==0
            and type(getattr(order,'reason',None)) is int and order.reason in (0,1,2)
            and type(getattr(order,'type',None)) is int and order.type in (2,3,4,5,6,7)
            and getattr(order,'state',None)==1
            and getattr(order,'position_id',None)==0
            and getattr(order,'position_by_id',None)==0)

def hedging_demo(m,account,expected=None):
    return bool(account and (expected is None or (account.login,account.server)==expected)
                and getattr(account,'trade_mode',None)==getattr(m,'ACCOUNT_TRADE_MODE_DEMO',0)
                and getattr(account,'margin_mode',None)==getattr(m,'ACCOUNT_MARGIN_MODE_RETAIL_HEDGING',2))

def pending_blockers(m,orders,expected=None,protected=()):
    rows=list(orders)
    if not any(manual_entry_pending(o) for o in rows):return rows
    if not hedging_demo(m,m.account_info(),expected):return rows
    return [o for o in rows if not manual_entry_pending(o) or o.ticket in protected]

def demo_deal_totals(deals,start,end,lookup=None):
    """Attribute today's cash flows to the position opener, including manual exits."""
    owners={}
    today=[]
    for d in deals:
        if d.type not in (0,1):
            continue
        if d.entry==0:
            owners.setdefault(d.position_id,set()).add(d.magic)
        if start<=d.time<=end:
            today.append(d)
    net=0.
    by_bot={}
    markets={}
    for d in today:
        pid=d.position_id
        if pid not in owners and lookup and pid>0:
            previous=lookup(position=pid)
            owners[pid]={x.magic for x in previous or () if x.position_id==pid and x.type in (0,1) and x.entry==0}
        if (pid<=0 or d.entry not in (0,1,3) or len(owners.get(pid,()))!=1):
            raise RuntimeError('Cannot verify demo position ownership. Check MT5 history.')
        owner=next(iter(owners[pid]))
        if type(owner) is not int:
            raise RuntimeError('Missing demo position owner.')
        value=float(d.profit+d.swap+d.commission+d.fee)
        net+=value
        by_bot[owner]=by_bot.get(owner,0.)+value
        symbols=markets.setdefault(owner,{})
        symbols[d.symbol]=symbols.get(d.symbol,0.)+value
        if not all(map(isfinite,(net,by_bot[owner],symbols[d.symbol]))):
            raise RuntimeError('Invalid demo deal history.')
    return net,by_bot,markets


def demo_day(m,account,magic):
    if not hedging_demo(m,m.account_info(),account):
        raise RuntimeError('Separate budgets require a matching hedging demo account.')
    now=datetime.now(timezone.utc)
    start=now.replace(hour=0,minute=0,second=0,microsecond=0)
    rows=m.history_deals_get(start,now)
    if rows is None:
        raise RuntimeError('Demo history unavailable.')
    net,bots,markets=demo_deal_totals(rows,start.timestamp(),now.timestamp(),m.history_deals_get)
    if not hedging_demo(m,m.account_info(),account) or datetime.now(timezone.utc).date()!=now.date():
        raise RuntimeError('Account or UTC day changed during demo risk check.')
    return net,bots.get(magic,0.),markets.get(magic,{})


def demo_cash(status,net,own,risk_percent,bot_limit,account_limit,reserved,extra):
    cash=_risk_budget(status,net,risk_percent,account_limit,reserved)
    available=(status['balance']-net)*bot_limit/100+own-extra
    if not isfinite(available) or available<=0:
        raise RuntimeError('Bot daily loss budget exhausted.')
    return min(cash,available)


def check_scalper(adapter, account, entry=False, engine=None):
    """Only an explicitly scoped engine adapter can authorize real execution."""
    if getattr(adapter,'live_engine',None) not in ('Scalp','Instant'):
        adapter.check_demo(account)
        return False
    if engine and adapter.live_engine!=engine:
        raise RuntimeError('Wrong engine for this approval.')
    status=adapter.status()
    if ((status['account'],status['server'])!=account or status.get('account_type')!='real'
            or not adapter.real_authority(status,entry)):
        raise RuntimeError('Missing or stale real-money approval for '+adapter.live_engine+'.')
    return True


class MT5Broker:
    def __init__(self,symbol='XAUUSDm'):
        if symbol not in SUPPORTED_SYMBOLS:
            raise ValueError('Choose XAUUSDm or BTCUSDm.')
        import MetaTrader5 as mt5
        self.mt5=mt5
        from terminal_guard import attach
        if not attach(mt5,register=True):
            raise RuntimeError(f'MT5 terminal connection failed: {mt5.last_error()}')
        info=mt5.symbol_info(symbol)
        if info is None:
            mt5.shutdown()
            raise RuntimeError(f'{symbol} is unavailable on this MT5 account.')
        if info.currency_profit != 'USD' or info.currency_base != SUPPORTED_SYMBOLS[symbol]:
            mt5.shutdown()
            raise RuntimeError(f'{symbol} does not match the expected USD contract.')
        if not mt5.symbol_select(symbol,True):
            mt5.shutdown()
            raise RuntimeError(f'Cannot select {symbol} in MT5 Market Watch.')
        self.symbol=symbol
    def close(self):self.mt5.shutdown()
    def for_symbol(self,symbol):
        if symbol not in SUPPORTED_SYMBOLS:raise ValueError('Unsupported trading symbol.')
        info=self.mt5.symbol_info(symbol)
        if (not info or info.currency_profit!='USD' or info.currency_base!=SUPPORTED_SYMBOLS[symbol]
                or not self.mt5.symbol_select(symbol,True)):
            raise RuntimeError(f'{symbol} is unavailable on the current account.')
        adapter=object.__new__(MT5Broker)
        adapter.mt5=self.mt5
        adapter.demo_cap=getattr(self,'demo_cap',None)
        adapter.entry_gate=getattr(self,'entry_gate',None)
        adapter.real_authority=getattr(self,'real_authority',None)
        adapter.live_engine=getattr(self,"live_engine",None)
        adapter.usd_policy=getattr(self,'usd_policy',None)
        adapter.symbol=symbol
        return adapter
    def bars(self,count=H1_HISTORY,checkpoint=None):
        rates=closed_rates(self.mt5,self.symbol,self.mt5.TIMEFRAME_H1,count,checkpoint=checkpoint)
        return [Bar(int(r['time']),float(r['open']),float(r['high']),float(r['low']),float(r['close']))
                for r in sorted(rates,key=lambda r:r['time'])]
    def status(self):
        m=self.mt5
        from terminal_guard import verify_process,verify_current
        verify_process()
        account=m.account_info();terminal=m.terminal_info();symbol=m.symbol_info(self.symbol)
        if terminal and getattr(terminal,'connected',None) is False:
            raise TerminalOffline('MT5 terminal is disconnected.')
        if not account or not terminal or not symbol:raise RuntimeError('MT5 account, terminal or symbol info unavailable.')
        verify_current(account,terminal)
        mode = getattr(account, 'trade_mode', None)
        account_type = {
            getattr(m, 'ACCOUNT_TRADE_MODE_DEMO', 0): 'demo',
            getattr(m, 'ACCOUNT_TRADE_MODE_CONTEST', 1): 'contest',
            getattr(m, 'ACCOUNT_TRADE_MODE_REAL', 2): 'real',
        }.get(mode, 'unknown') if type(mode) is int else 'unknown'
        expert = getattr(account,'trade_expert',None)
        api_disabled = getattr(terminal,'tradeapi_disabled',None)
        permissions = (expert is True and api_disabled is False if account_type=='real'
                       else expert is not False and api_disabled is not True)
        return dict(account=int(account.login),server=account.server,currency=account.currency,
                    account_type=account_type,expert_allowed=expert,api_disabled=api_disabled,
                    is_demo=getattr(account,'trade_mode',None)==getattr(m,'ACCOUNT_TRADE_MODE_DEMO',0),
                    equity=float(account.equity),balance=float(account.balance),
                    connected=bool(terminal.connected),trade_allowed=bool(terminal.trade_allowed and account.trade_allowed and permissions and account_type!='unknown'),
                    terminal_trade_allowed=bool(terminal.trade_allowed),account_trade_allowed=bool(account.trade_allowed),
                    symbol=self.symbol,digits=symbol.digits)
    def verify_real_authority(self,status,entry=False):
        if status.get('account_type')!='real':
            return
        authority=getattr(self,'real_authority',None)
        if not authority or not authority(status,entry):
            raise RuntimeError('Main has no real-money approval for this MT5 account.')

    def day_net(self):
        return self.day_totals()[0]

    def day_totals(self):
        m=self.mt5
        now=datetime.now(timezone.utc);start=now.replace(hour=0,minute=0,second=0,microsecond=0)
        deals=m.history_deals_get(start,now)
        if deals is None:raise RuntimeError('Cannot read account deal history for the daily loss limit.')
        total,markets=0.,{}
        for d in deals:
            if d.type in (m.DEAL_TYPE_BUY,m.DEAL_TYPE_SELL):
                value=float(d.profit+d.swap+d.commission+d.fee)
                total+=value
                symbol=getattr(d,'symbol',None)
                markets[symbol]=markets.get(symbol,0.)+value
                if not isfinite(total) or not isfinite(markets[symbol]):
                    raise RuntimeError('Invalid account deal history for the daily loss limit.')
        return total,markets
    def occupied(self,expected=None):
        m=self.mt5
        positions=m.positions_get(symbol=self.symbol);orders=m.orders_get(symbol=self.symbol)
        if positions is None or orders is None:raise RuntimeError(f'Cannot read {self.symbol} exposure.')
        if positions and expected and getattr(self,'demo_cap',None) and self.demo_cap(expected):
            from instant_demo import verified_demo_positions
            positions=verified_demo_positions(self,positions,expected)
        return bool(positions or pending_blockers(m,orders,expected))
    def execute(self,direction,atr,risk_percent,daily_limit,max_lots,magic,dry_run=True,rules=None,
                plan=None,expected_account=None,before_submit=None,scalp_demo=False,
                equity_drawdown_limit=DEFAULT_EQUITY_DRAWDOWN_LIMIT,equity_drawdown_disarm=False,
                extra_reserved_risk=0.,sizing_mode='fixed',fixed_lot=0.01,
                enforce_percent_risk=False,enforce_account_open_risk_cap=False,
                enforce_equity_drawdown_breaker=False,max_loss_per_day_usd=None,
                max_loss_per_batch_usd=None,day_loss_usd=0.0,batch_loss_usd=0.0):
        from strategies import DEFAULT_RULES
        rules = rules or DEFAULT_RULES
        m=self.mt5;status=self.status();symbol=m.symbol_info(self.symbol);tick=m.symbol_info_tick(self.symbol)
        if direction not in (-1,1) or not isfinite(atr) or atr<=0:
            raise RuntimeError('Invalid direction or volatility measurement.')
        if expected_account and (status['account'],status['server'])!=expected_account:
            raise RuntimeError('MT5 account changed before order preparation.')
        if not tick or not status['connected'] or (not dry_run and not status['trade_allowed']):
            raise RuntimeError(f'Terminal, account or {self.symbol} quote is not ready for trading.')
        if not dry_run:
            self.verify_real_authority(status,entry=True)
        if not _fresh_quote(tick):
            raise RuntimeError('A fresh valid broker quote is required.')
        if self.occupied(expected_account if not dry_run else None):raise RuntimeError(f'{self.symbol} already has an open position or pending order.')
        if scalp_demo:
            if not plan or self.symbol not in SUPPORTED_SYMBOLS or plan.get('symbol','XAUUSDm')!=self.symbol:
                raise RuntimeError('Scalp requires a matching market setup.')
            check_scalper(self,expected_account,True,'Scalp')
            validate_scalp_tick(tick,plan,direction)
        elif tick.ask-tick.bid>atr*rules['max_spread_atr']:raise RuntimeError('Current spread exceeds the active strategy limit.')
        from lot_policy import dollar_block, fixed_volume
        use_percent = sizing_mode == 'percent' or enforce_percent_risk
        use_open_risk = use_percent or enforce_account_open_risk_cap
        use_drawdown = use_percent or enforce_equity_drawdown_breaker
        cap=None
        if not dry_run and getattr(self,'entry_gate',None):
            if status.get('is_demo') and expected_account and getattr(self,'demo_cap',None):
                cap=self.demo_cap(expected_account)
            if cap is None:
                daily_limit=self.entry_gate(self,expected_account,magic,'limit',daily_limit)
        policy=self.usd_policy(status) if not dry_run and getattr(self,'usd_policy',None) else None
        def available_cash(current):
            if cap is None:
                net=self.day_net()
            else:
                net,own,_=demo_day(m,expected_account,magic)
            reserved=reserved_open_risk(m,extra_reserved_risk)
            if policy:
                # Saved USD limits are the only cash gates for a fixed-lot profile.
                check_drawdown(current,net,equity_drawdown_limit,equity_drawdown_disarm,policy)
                return min(policy['batch'],usd_remaining(policy,current,net,reserved))
            if sizing_mode != 'percent' and not enforce_percent_risk:
                if enforce_equity_drawdown_breaker:
                    check_equity_drawdown(current,net,equity_drawdown_limit,equity_drawdown_disarm)
                return None
            check_equity_drawdown(current,net,equity_drawdown_limit,equity_drawdown_disarm)
            if cap is not None:
                return demo_cash(current,net,own,risk_percent,daily_limit,cap,reserved,extra_reserved_risk)
            return _risk_budget(current,net,risk_percent,daily_limit,reserved)
        cash=available_cash(status)
        buy=direction==1;entry=float(tick.ask if buy else tick.bid)
        if plan:
            if not all(isfinite(v) for v in (*plan['zone'],plan['stop'],plan['target'])):
                raise RuntimeError('Setup contains invalid price levels.')
            if not plan['zone'][0]<=entry<=plan['zone'][1]:
                raise RuntimeError('Current executable price is outside the qualified entry zone.')
        side=m.ORDER_TYPE_BUY if buy else m.ORDER_TYPE_SELL
        if (not symbol or not all(_finite(v) and v>0 for v in
                (symbol.trade_tick_size,symbol.point,symbol.volume_step,symbol.volume_min,symbol.volume_max,max_lots))
                or not _finite(symbol.trade_stops_level) or symbol.trade_stops_level<0
                or symbol.volume_max<symbol.volume_min):
            raise RuntimeError('Invalid broker contract increments or lot limits.')
        step_price=symbol.trade_tick_size
        from math import floor,ceil
        round_price=lambda value,up:round((ceil if up else floor)(value/step_price)*step_price,symbol.digits)
        stop=round_price(plan['stop'] if plan else entry-direction*rules['stop_atr']*atr,not buy)
        target=round_price(plan['target'] if plan else entry+direction*rules['target_r']*abs(entry-stop),buy)
        minvol=float(symbol.volume_min)
        typical_atr,typical_spread=recent_typical_conditions(m,self.symbol)
        deviation=order_deviation(self.symbol,symbol.point,atr,tick.ask-tick.bid,typical_atr,typical_spread)
        worst_entry=entry+direction*deviation*symbol.point
        def check_levels(quote):
            price=quote.ask if buy else quote.bid
            market_exit=quote.bid if buy else quote.ask
            minimum=symbol.trade_stops_level*symbol.point
            if direction*(price-stop)<=0 or direction*(target-price)<=0:
                raise RuntimeError('Stop and target do not bracket the executable entry.')
            if min(direction*(market_exit-stop),direction*(target-market_exit))<minimum:
                raise RuntimeError('Stop or target violates broker minimum distance.')
        check_levels(tick)
        adjustment=None
        def stop_cost(lots):
            pnl=m.order_calc_profit(side,self.symbol,lots,worst_entry,stop)
            if not _finite(pnl) or pnl>=0:
                raise RuntimeError('Broker cannot calculate loss to the stop.')
            return -pnl+expected_trade_costs(m,self.symbol,symbol,buy,lots)
        if policy:
            volume=policy['lots']
            steps=(volume-minvol)/symbol.volume_step
            if not isclose(steps,round(steps),abs_tol=1e-8,rel_tol=0):
                raise RuntimeError('Fixed lots do not match the broker volume step.')
        elif sizing_mode != 'percent' and not enforce_percent_risk:
            volume=fixed_volume(fixed_lot,minvol,symbol.volume_step,symbol.volume_max,max_lots)
        else:
            per_min=stop_cost(minvol)
            raw=min(float(max_lots),float(symbol.volume_max),cash*minvol/per_min)
            if raw<minvol:raise RuntimeError('Minimum lot exceeds remaining risk budget.')
            volume=round(minvol+floor((raw-minvol)/symbol.volume_step+1e-9)*symbol.volume_step,8)
        if not minvol<=volume<=min(max_lots,symbol.volume_max):
            raise RuntimeError('Rounded volume exceeds the allowed lot limits.')
        if policy and policy.get('adaptive_sl'):
            minutes=1 if scalp_demo else 15 if plan else 60
            boundary=(min(plan['zone']) if buy else max(plan['zone'])) if plan else None
            try:
                stop,adjustment=fit_batch_stop(m,self.symbol,symbol,tick,direction,stop,worst_entry,
                    policy,1,minutes,boundary=boundary,spread_multiple=10 if scalp_demo else 5)
            except NoStructuralStop as exc:
                if scalp_demo:raise ScalpQuoteWait(str(exc)) from exc
                raise
            if adjustment:
                check_levels(tick)
                if scalp_demo:
                    plan=dict(plan,stop=stop)
                    validate_scalp_tick(tick,plan,direction,worst_entry)
        def check_cost(budget):
            # MT5 may round a minimum-lot estimate in the account currency.
            loss=stop_cost(volume)
            if budget is None:
                return loss
            if loss>budget and not isclose(loss,budget,rel_tol=1e-12):
                if policy:raise RuntimeError(f'Fixed lot stop risk ${loss:.2f} exceeds available ${max(0,budget):.2f}.')
                raise RuntimeError('Loss at the stop exceeds the available risk budget.')
            return loss
        expected_loss=check_cost(cash) if cash is not None or max_loss_per_day_usd or max_loss_per_batch_usd else stop_cost(volume)
        blocked=dollar_block(day_loss_usd,batch_loss_usd,max_loss_per_day_usd,max_loss_per_batch_usd,expected_loss)
        if blocked:
            raise RuntimeError(blocked)
        request=dict(action=m.TRADE_ACTION_DEAL,symbol=self.symbol,volume=volume,type=side,
                     price=entry,sl=stop,tp=target,deviation=deviation,magic=magic,
                     comment=('Aurum scalp live' if status.get('account_type')=='real' else 'Aurum scalp demo') if scalp_demo else 'Aurum pattern' if plan else 'Aurum structure')
        request['type_filling']=select_filling(m,symbol,allow_return=True)
        if dry_run:
            if before_submit:before_submit(request)
            return dict(mode='paper',request=request,risk_budget=cash)
        check=m.order_check(request)
        if check is None or check.retcode not in (0,m.TRADE_RETCODE_DONE):
            raise RuntimeError(f'Broker order check failed: {check}')
        def check_submission(reprice=False):
            final_status=self.status()
            if (final_status.get('account_type')!=status.get('account_type') or any(final_status[k]!=status[k] for k in ('account','server','is_demo','currency'))
                    or not final_status['connected'] or not final_status['trade_allowed']):
                raise RuntimeError('MT5 account or order permissions changed during order checking.')
            self.verify_real_authority(final_status,entry=True)
            if scalp_demo:check_scalper(self,expected_account,True,'Scalp')
            if reprice:
                latest=available_cash(final_status)
                if cash is not None and latest is not None:
                    check_cost(min(cash,latest))
                elif max_loss_per_day_usd or max_loss_per_batch_usd:
                    check_cost(None)
            if self.occupied(expected_account if not dry_run else None):raise RuntimeError('A position or pending order appeared during order checking.')
            final_tick=m.symbol_info_tick(self.symbol)
            if scalp_demo:validate_scalp_tick(final_tick,plan,direction,worst_entry)
            if not _fresh_quote(final_tick):
                raise RuntimeError('A fresh valid broker quote is required after order checking.')
            if not scalp_demo and final_tick.ask-final_tick.bid>atr*rules['max_spread_atr']:
                raise RuntimeError('Current spread exceeds the active strategy limit.')
            final_price=final_tick.ask if buy else final_tick.bid
            if plan and not plan['zone'][0]<=final_price<=plan['zone'][1]:
                raise RuntimeError('Price left the entry zone during order checking.')
            check_levels(final_tick)
            if adjustment:
                try:recheck_structure(m,self.symbol,final_tick,direction,adjustment)
                except NoStructuralStop as exc:
                    if scalp_demo:raise ScalpQuoteWait(str(exc)) from exc
                    raise
            if direction*(final_price-worst_entry)>0:
                raise RuntimeError('Price moved beyond the sized risk allowance.')
        gate=getattr(self,'entry_gate',None)
        if gate:gate(self,expected_account,magic,'check')
        if before_submit:
            check_submission()
            before_submit(request)
        check_submission(reprice=True)
        reservation=gate(self,expected_account,magic,'reserve') if gate else None
        if reservation is not None:
            # The durable hub write can outlast the signal. An exception here
            # is known to precede order_send. Never release a timeout below.
            try:
                check_submission(reprice=True)
            except Exception:
                gate(self,expected_account,magic,'unsent',reservation)
                raise
        result=m.order_send(request)
        if gate:gate(self,expected_account,magic,'received',result)
        if result is None or result.retcode not in (m.TRADE_RETCODE_DONE,m.TRADE_RETCODE_DONE_PARTIAL,m.TRADE_RETCODE_PLACED):
            raise RuntimeError(f'Broker rejected order: {result}')
        return dict(mode='live',order=int(result.order),deal=int(result.deal),retcode=int(result.retcode),
                    broker_comment=result.comment,fill_price=float(result.price) if result.deal else None,
                    request=request,risk_budget=cash,stop_adjustment=adjustment)

    def check_demo(self,expected_account):
        m=self.mt5
        t=m.terminal_info()
        a=m.account_info()
        if (not t or not t.connected or not t.trade_allowed or getattr(t,'tradeapi_disabled',False)
            or not a or a.trade_mode!=m.ACCOUNT_TRADE_MODE_DEMO or not a.trade_allowed
            or not getattr(a,'trade_expert',True) or (a.login,a.server)!=expected_account):
            raise RuntimeError('A trade-enabled matching MT5 demo account is required.')

    def close_expired_patterns(self,magic,expected_account,scalp_demo=False):
        """Close owned pattern positions after 24 completed M15 candles."""
        m=self.mt5
        status=self.status()
        if (status['account'],status['server'])!=expected_account or not status['trade_allowed']:
            raise RuntimeError('Account or trading permissions changed before timed exits.')
        self.verify_real_authority(status)
        positions=m.positions_get(symbol=self.symbol)
        orders=m.orders_get(symbol=self.symbol)
        if positions is None or orders is None:
            raise RuntimeError('Cannot verify open positions and pending exits.')
        if scalp_demo:check_scalper(self,expected_account,engine='Scalp')
        tag=('Aurum scalp live' if status.get('account_type')=='real' else 'Aurum scalp demo') if scalp_demo else 'Aurum pattern'
        owned=[p for p in positions if p.magic==magic and p.comment.startswith(tag)]
        if not owned:return []
        from scalp import HOLD
        frame,period,count=(m.TIMEFRAME_M1,60,HOLD) if scalp_demo else (m.TIMEFRAME_M15,900,24)
        bars=m.copy_rates_from_pos(self.symbol,frame,1,count)
        if bars is None:raise RuntimeError('M15 history is unavailable for timed exits.')
        results=[]
        for position in owned:
            if sum(int(bar['time'])>=position.time//period*period for bar in bars)<count:
                continue
            if any(getattr(order,'position_id',0)==position.ticket for order in orders):
                continue
            tick=m.symbol_info_tick(self.symbol)
            if not _fresh_quote(tick):
                raise RuntimeError('Timed exit is waiting for a fresh quote.')
            if (position.type not in (m.ORDER_TYPE_BUY,m.ORDER_TYPE_SELL)
                    or not _finite(position.volume) or position.volume<=0):
                raise RuntimeError('Invalid position type or size for timed exit.')
            info=m.symbol_info(self.symbol)
            point=getattr(info,'point',None)
            spread=tick.ask-tick.bid
            atr=max(spread*10, point or 0)
            try:
                bars_for_atr=m.copy_rates_from_pos(self.symbol,frame,1,14)
                if bars_for_atr:
                    ranges=[float(bar['high'])-float(bar['low']) for bar in bars_for_atr
                            if _finite(bar.get('high')) and _finite(bar.get('low'))]
                    if ranges:atr=max(atr,sum(ranges)/len(ranges))
            except Exception:
                pass
            typical_atr,typical_spread=recent_typical_conditions(m,self.symbol)
            deviation=order_deviation(self.symbol,point,atr,spread,typical_atr,typical_spread)
            original_side=position.type
            identifier=getattr(position,'identifier',None)
            side=m.ORDER_TYPE_SELL if position.type==m.ORDER_TYPE_BUY else m.ORDER_TYPE_BUY
            request=dict(action=m.TRADE_ACTION_DEAL,position=int(position.ticket),symbol=self.symbol,
                         volume=float(position.volume),type=side,price=float(tick.bid if side==m.ORDER_TYPE_SELL else tick.ask),
                         deviation=deviation,magic=magic,comment=tag+' timeout')
            request['type_filling']=select_filling(m,info,allow_return=True)
            check=m.order_check(request)
            if check is None or check.retcode not in (0,m.TRADE_RETCODE_DONE):
                raise RuntimeError(f'Timed exit check failed: {check}')
            # The position might have hit its stop, been reduced manually, or
            # acquired a pending exit while the broker checked the request.
            latest=m.positions_get(symbol=self.symbol)
            pending=m.orders_get(symbol=self.symbol)
            if latest is None or pending is None:
                raise RuntimeError('Cannot recheck open positions and pending exits.')
            ticket=request['position']
            matches=[p for p in latest if p.ticket==ticket]
            if (len(matches)!=1 or matches[0].magic!=magic or not matches[0].comment.startswith(tag)
                    or getattr(matches[0],'identifier',None)!=identifier or matches[0].type!=original_side
                    or matches[0].volume!=request['volume']
                    or any(getattr(o,'position_id',0)==ticket or getattr(o,'position_by_id',0)==ticket for o in pending)):
                continue
            if not _fresh_quote(m.symbol_info_tick(self.symbol)):
                raise RuntimeError('Timed exit is waiting for a fresh quote.')
            current=self.status()
            if ((current['account'],current['server'])!=expected_account or not current['trade_allowed']
                    or not current['connected'] or current.get('account_type')!=status.get('account_type') or current['is_demo']!=status['is_demo']):
                raise RuntimeError('Account changed before timed exit submission.')
            if scalp_demo:check_scalper(self,expected_account,engine='Scalp')
            result=m.order_send(request)
            if result is None or result.retcode not in (m.TRADE_RETCODE_DONE,m.TRADE_RETCODE_DONE_PARTIAL,m.TRADE_RETCODE_PLACED):
                raise RuntimeError(f'Timed exit rejected: {result}')
            results.append(dict(position=int(position.ticket),order=int(result.order),deal=int(result.deal),
                                retcode=int(result.retcode),request=request,reason=f'{count} completed M{period//60} candles elapsed.'))
        return results

    def manage_pattern_exits(self, magic, expected_account, state_path, news_flatten=False, calendar=None):
        """Tighten broker stops, take optional partials, and flatten into news if configured.

        Runs after disarm and after restart. Broker-held stops remain the hard risk limit.
        """
        from upgrade_defaults import EXIT_MANAGEMENT_ENABLED, EXIT_VARIANT, NEWS_TIGHTEN
        if self.symbol != 'XAUUSDm' or not (EXIT_MANAGEMENT_ENABLED or news_flatten or NEWS_TIGHTEN):
            return []
        m = self.mt5
        status = self.status()
        if (status['account'], status['server']) != expected_account or not status['trade_allowed']:
            raise RuntimeError('Account or trading permissions changed before exit management.')
        self.verify_real_authority(status)
        def send_exit(request):
            current=self.status()
            if (not current['connected'] or not current['trade_allowed']
                    or (current['account'],current['server'])!=expected_account
                    or current.get('account_type')!=status.get('account_type')):
                raise RuntimeError('Account or permissions changed before exit submission.')
            self.verify_real_authority(current)
            return m.order_send(request)
        positions = m.positions_get(symbol=self.symbol)
        if positions is None:
            raise RuntimeError('Cannot verify open positions for exit management.')
        owned = [p for p in positions if p.magic == magic and str(p.comment).startswith('Aurum pattern')]
        if not owned:
            return []
        path = Path(state_path)
        if status.get('account_type')=='real':
            import hashlib
            scope=hashlib.sha256(json.dumps(expected_account).encode()).hexdigest()
            path=path.with_name('real_exits_'+scope+'.json')
        stored = {}
        if path.exists():
            try:
                stored = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, json.JSONDecodeError):
                stored = {}
        from breakout_exits import apply_quote, new_state, persistable, variant_config
        results = []
        changed = False
        tick = m.symbol_info_tick(self.symbol)
        if not _fresh_quote(tick):
            raise RuntimeError('Exit management is waiting for a fresh quote.')
        flatten = bool(news_flatten and calendar and calendar.in_blackout(time.time()))
        tighten_news = bool(NEWS_TIGHTEN and calendar and calendar.in_blackout(time.time()))
        for position in owned:
            key = str(int(position.ticket))
            side = 1 if position.type == m.ORDER_TYPE_BUY else -1
            state = stored.get(key)
            if not state:
                atr = abs(float(position.price_open) - float(position.sl or position.price_open)) or 1.0
                state = persistable(new_state(position.price_open, position.sl or position.price_open,
                                              position.tp or position.price_open, side, atr,
                                              position.volume, EXIT_VARIANT if EXIT_MANAGEMENT_ENABLED else 'baseline'))
            if flatten:
                close_side = m.ORDER_TYPE_SELL if side == 1 else m.ORDER_TYPE_BUY
                request = dict(action=m.TRADE_ACTION_DEAL, position=int(position.ticket), symbol=self.symbol,
                               volume=float(position.volume), type=close_side,
                               price=float(tick.bid if side == 1 else tick.ask),
                               deviation=20, magic=magic, comment='Aurum pattern news')
                info = m.symbol_info(self.symbol)
                request['type_filling'] = select_filling(m, info, allow_return=True)
                result = send_exit(request)
                if result is None or result.retcode not in (m.TRADE_RETCODE_DONE, m.TRADE_RETCODE_DONE_PARTIAL, m.TRADE_RETCODE_PLACED):
                    raise RuntimeError(f'News flatten rejected: {result}')
                stored.pop(key, None)
                changed = True
                results.append(dict(position=int(position.ticket), reason='news_flatten', request=request))
                continue
            config = variant_config(state.get('variant') or 'baseline')
            if tighten_news and state.get('stop') is not None:
                # Optional tighten: pull the stop halfway toward entry while the window is active.
                entry = state['entry']
                state['stop'] = (state['stop'] + entry) / 2.0
            state, actions = apply_quote(state, tick.bid, tick.ask, config)
            stored[key] = persistable(state)
            changed = True
            for action in actions:
                if action['type'] == 'modify_stop' or (tighten_news and action['type'] != 'close'):
                    request = dict(action=getattr(m, 'TRADE_ACTION_SLTP', 6), position=int(position.ticket),
                                   symbol=self.symbol, sl=float(state['stop']), tp=float(position.tp or 0.0),
                                   magic=magic)
                    check = m.order_check(request)
                    if check is None or check.retcode not in (0, m.TRADE_RETCODE_DONE):
                        continue
                    result = send_exit(request)
                    if result is None or result.retcode not in (m.TRADE_RETCODE_DONE, m.TRADE_RETCODE_DONE_PARTIAL, m.TRADE_RETCODE_PLACED):
                        raise RuntimeError(f'Stop modification rejected: {result}')
                    results.append(dict(position=int(position.ticket), reason='tighten_stop', sl=state['stop']))
                elif action['type'] == 'partial':
                    close_side = m.ORDER_TYPE_SELL if side == 1 else m.ORDER_TYPE_BUY
                    request = dict(action=m.TRADE_ACTION_DEAL, position=int(position.ticket), symbol=self.symbol,
                                   volume=float(action['volume']), type=close_side,
                                   price=float(tick.bid if side == 1 else tick.ask),
                                   deviation=20, magic=magic, comment='Aurum pattern partial')
                    info = m.symbol_info(self.symbol)
                    request['type_filling'] = select_filling(m, info, allow_return=True)
                    result = send_exit(request)
                    if result is None or result.retcode not in (m.TRADE_RETCODE_DONE, m.TRADE_RETCODE_DONE_PARTIAL, m.TRADE_RETCODE_PLACED):
                        raise RuntimeError(f'Partial close rejected: {result}')
                    results.append(dict(position=int(position.ticket), reason='partial', volume=action['volume']))
        live_keys = {str(int(p.ticket)) for p in owned}
        for key in list(stored):
            if key not in live_keys:
                stored.pop(key, None)
                changed = True
        if changed:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix('.tmp')
            temporary.write_text(json.dumps(stored), encoding='utf-8')
            temporary.replace(path)
        return results

class ScalpQuoteWait(RuntimeError):
    """The executable quote changed before submission."""


def validate_scalp_tick(tick,plan,direction,worst=None):
    now=time.time()
    stamp=(getattr(tick,'time_msc',0) or tick.time*1000)/1000 if tick else 0
    if not tick or not -2<=now-stamp<=10 or not plan['time']+60<=stamp<plan['time']+120 or not plan['time']+60<=now<plan['time']+120:
        raise ScalpQuoteWait('Waiting for a current M1 entry tick.')
    price=tick.ask if direction==1 else tick.bid
    risk=direction*(price-plan['stop'])
    if (not 0<tick.bid<=tick.ask or not plan['zone'][0]<=price<=plan['zone'][1]
        or risk<=0 or tick.ask-tick.bid>.10*risk or direction*(plan['target']-price)<=0
        or (worst is not None and direction*(price-worst)>0)):
        raise ScalpQuoteWait('Scalp quote outside the original signal limits.')
