"""MetaTrader 5 terminal adapter. Import occurs only on a Windows installation with MT5."""
from __future__ import annotations
from datetime import datetime, timezone
from core import Bar
from training import closed_rates,H1_HISTORY
from math import isfinite
import time

SUPPORTED_SYMBOLS = {'XAUUSDm': 'XAU', 'BTCUSDm': 'BTC'}

class TerminalOffline(RuntimeError):
    """An offline status read, never an order submission failure."""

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
        adapter.entry_gate=getattr(self,'entry_gate',None)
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
        return dict(account=int(account.login),server=account.server,currency=account.currency,
                    is_demo=getattr(account,'trade_mode',None)==getattr(m,'ACCOUNT_TRADE_MODE_DEMO',0),
                    equity=float(account.equity),balance=float(account.balance),
                    connected=bool(terminal.connected),trade_allowed=bool(terminal.trade_allowed and account.trade_allowed),
                    terminal_trade_allowed=bool(terminal.trade_allowed),account_trade_allowed=bool(account.trade_allowed),
                    symbol=self.symbol,digits=symbol.digits)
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
        return total,markets
    def occupied(self):
        m=self.mt5
        positions=m.positions_get(symbol=self.symbol);orders=m.orders_get(symbol=self.symbol)
        if positions is None or orders is None:raise RuntimeError(f'Cannot read {self.symbol} exposure.')
        return bool(positions or pending_blockers(m,orders))
    def execute(self,direction,atr,risk_percent,daily_limit,max_lots,magic,dry_run=True,rules=None,
                plan=None,expected_account=None,before_submit=None,scalp_demo=False):
        from strategies import DEFAULT_RULES
        rules = rules or DEFAULT_RULES
        m=self.mt5;status=self.status();symbol=m.symbol_info(self.symbol);tick=m.symbol_info_tick(self.symbol)
        if direction not in (-1,1) or not isfinite(atr) or atr<=0:
            raise RuntimeError('Invalid direction or volatility measurement.')
        if expected_account and (status['account'],status['server'])!=expected_account:
            raise RuntimeError('MT5 account changed before order preparation.')
        if not tick or not status['connected'] or (not dry_run and not status['trade_allowed']):
            raise RuntimeError(f'Terminal, account or {self.symbol} quote is not ready for trading.')
        if not all(isfinite(v) and v>0 for v in (tick.bid,tick.ask)) or tick.ask<tick.bid or not -2<=time.time()-tick.time<=10:
            raise RuntimeError('A fresh valid broker quote is required.')
        if self.occupied():raise RuntimeError(f'{self.symbol} already has an open position or pending order.')
        if scalp_demo:
            if not plan or self.symbol not in SUPPORTED_SYMBOLS or plan.get('symbol','XAUUSDm')!=self.symbol:
                raise RuntimeError('Scalp requires a matching market setup.')
            self.check_demo(expected_account)
            validate_scalp_tick(tick,plan,direction)
        elif tick.ask-tick.bid>atr*rules['max_spread_atr']:raise RuntimeError('Current spread exceeds the active strategy limit.')
        net=self.day_net();start_balance=status['balance']-net
        if not dry_run and getattr(self,'entry_gate',None):
            daily_limit=self.entry_gate(self,expected_account,magic,'limit',daily_limit)
        remaining=start_balance*daily_limit/100+net
        cash=min(status['equity']*risk_percent/100,remaining)
        if cash<=0:raise RuntimeError('Daily loss budget is exhausted.')
        buy=direction==1;entry=float(tick.ask if buy else tick.bid)
        if plan:
            if not all(isfinite(v) for v in (*plan['zone'],plan['stop'],plan['target'])):
                raise RuntimeError('Setup contains invalid price levels.')
            if not plan['zone'][0]<=entry<=plan['zone'][1]:
                raise RuntimeError('Current executable price is outside the qualified entry zone.')
        side=m.ORDER_TYPE_BUY if buy else m.ORDER_TYPE_SELL
        step_price=symbol.trade_tick_size
        if not step_price or not symbol.volume_step:raise RuntimeError('Broker contract increments are unavailable.')
        from math import floor,ceil
        round_price=lambda value,up:round((ceil if up else floor)(value/step_price)*step_price,symbol.digits)
        stop=round_price(plan['stop'] if plan else entry-direction*rules['stop_atr']*atr,not buy)
        target=round_price(plan['target'] if plan else entry+direction*rules['target_r']*abs(entry-stop),buy)
        if direction*(entry-stop)<=0 or direction*(target-entry)<=0:
            raise RuntimeError('Stop and target do not bracket the executable entry.')
        market_exit=float(tick.bid if buy else tick.ask)
        if direction*(market_exit-stop)<symbol.trade_stops_level*symbol.point or direction*(target-market_exit)<symbol.trade_stops_level*symbol.point:
            raise RuntimeError('Stop or target violates broker minimum distance.')
        minvol=float(symbol.volume_min)
        worst_entry=entry+direction*10*symbol.point
        per_min=m.order_calc_profit(side,self.symbol,minvol,worst_entry,stop)
        if per_min is None or per_min>=0:raise RuntimeError('Broker cannot calculate loss to the stop.')
        raw=min(float(max_lots),float(symbol.volume_max),cash*minvol/-per_min)
        if raw<minvol:raise RuntimeError('Minimum lot exceeds remaining risk budget.')
        volume=round(minvol+floor((raw-minvol)/symbol.volume_step+1e-9)*symbol.volume_step,8)
        request=dict(action=m.TRADE_ACTION_DEAL,symbol=self.symbol,volume=volume,type=side,
                     price=entry,sl=stop,tp=target,deviation=10,magic=magic,
                     comment='Aurum scalp demo' if scalp_demo else 'Aurum pattern' if plan else 'Aurum structure')
        request['type_filling']=select_filling(m,symbol,allow_return=True)
        if dry_run:
            if before_submit:before_submit(request)
            return dict(mode='paper',request=request,risk_budget=cash)
        check=m.order_check(request)
        if check is None or check.retcode not in (0,m.TRADE_RETCODE_DONE):
            raise RuntimeError(f'Broker order check failed: {check}')
        final_status=self.status()
        if (final_status['account'],final_status['server'])!=(status['account'],status['server']) or not final_status['trade_allowed']:
            raise RuntimeError('MT5 account or order permissions changed during order checking.')
        if plan:
            final_tick=m.symbol_info_tick(self.symbol)
            if not final_tick:raise RuntimeError('Quote unavailable after broker checking.')
            if scalp_demo:validate_scalp_tick(final_tick,plan,direction,worst_entry)
            final_price=final_tick.ask if buy else final_tick.bid
            if not -2<=time.time()-final_tick.time<=10 or not plan['zone'][0]<=final_price<=plan['zone'][1]:
                raise RuntimeError('Price left the entry zone during order checking.')
            if direction*(final_price-stop)<=0 or direction*(target-final_price)<=0:
                raise RuntimeError('Stop and target no longer bracket the current quote.')
            if direction*(final_price-worst_entry)>0:
                raise RuntimeError('Price moved beyond the sized risk allowance.')
        if self.occupied():raise RuntimeError('A position or pending order appeared during order checking.')
        gate=getattr(self,'entry_gate',None)
        if gate:gate(self,expected_account,magic,'check')
        if before_submit:before_submit(request)
        if scalp_demo:
            validate_scalp_tick(m.symbol_info_tick(self.symbol),plan,direction,worst_entry)
            self.check_demo(expected_account)
        if gate:gate(self,expected_account,magic,'reserve')
        result=m.order_send(request)
        if gate:gate(self,expected_account,magic,'received',result)
        if result is None or result.retcode not in (m.TRADE_RETCODE_DONE,m.TRADE_RETCODE_DONE_PARTIAL,m.TRADE_RETCODE_PLACED):
            raise RuntimeError(f'Broker rejected order: {result}')
        return dict(mode='live',order=int(result.order),deal=int(result.deal),retcode=int(result.retcode),
                    broker_comment=result.comment,fill_price=float(result.price) if result.deal else None,
                    request=request,risk_budget=cash)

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
        positions=m.positions_get(symbol=self.symbol)
        orders=m.orders_get(symbol=self.symbol)
        if positions is None or orders is None:
            raise RuntimeError('Cannot verify open positions and pending exits.')
        if scalp_demo:self.check_demo(expected_account)
        tag='Aurum scalp demo' if scalp_demo else 'Aurum pattern'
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
            if not tick or not -2<=time.time()-tick.time<=10:
                raise RuntimeError('Timed exit is waiting for a fresh quote.')
            side=m.ORDER_TYPE_SELL if position.type==m.ORDER_TYPE_BUY else m.ORDER_TYPE_BUY
            request=dict(action=m.TRADE_ACTION_DEAL,position=int(position.ticket),symbol=self.symbol,
                         volume=float(position.volume),type=side,price=float(tick.bid if side==m.ORDER_TYPE_SELL else tick.ask),
                         deviation=10,magic=magic,comment=tag+' timeout')
            info=m.symbol_info(self.symbol)
            request['type_filling']=select_filling(m,info,allow_return=True)
            check=m.order_check(request)
            if check is None or check.retcode not in (0,m.TRADE_RETCODE_DONE):
                raise RuntimeError(f'Timed exit check failed: {check}')
            current=self.status()
            if (current['account'],current['server'])!=expected_account or not current['trade_allowed']:
                raise RuntimeError('Account changed before timed exit submission.')
            if scalp_demo:self.check_demo(expected_account)
            result=m.order_send(request)
            if result is None or result.retcode not in (m.TRADE_RETCODE_DONE,m.TRADE_RETCODE_DONE_PARTIAL,m.TRADE_RETCODE_PLACED):
                raise RuntimeError(f'Timed exit rejected: {result}')
            results.append(dict(position=int(position.ticket),order=int(result.order),deal=int(result.deal),
                                retcode=int(result.retcode),request=request,reason=f'{count} completed M{period//60} candles elapsed.'))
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
