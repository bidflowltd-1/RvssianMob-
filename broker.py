"""MetaTrader 5 terminal adapter. Import occurs only on a Windows installation with MT5."""
from __future__ import annotations
from datetime import datetime, timezone
from core import Bar

class MT5Broker:
    def __init__(self,symbol='XAUUSD'):
        import MetaTrader5 as mt5
        self.mt5=mt5
        if not mt5.initialize():
            raise RuntimeError(f'MT5 terminal connection failed: {mt5.last_error()}')
        info=mt5.symbol_info(symbol)
        if info is None and symbol.upper()=='XAUUSD':
            symbols=mt5.symbols_get()
            if symbols is None:
                raise RuntimeError(f'Cannot list broker symbols: {mt5.last_error()}')
            matches=[item for item in symbols if item.currency_profit=='USD' and
                     (item.currency_base=='XAU' or 'XAUUSD' in item.name.upper() or
                      'GOLD' in item.name.upper())]
            if len(matches)==1:
                symbol=matches[0].name
                info=matches[0]
            elif matches:
                names=', '.join(item.name for item in matches[:12])
                raise RuntimeError(f'Multiple USD gold symbols found: {names}. Restart with --symbol and the exact MT5 Market Watch name.')
        if info is None:
            raise RuntimeError(f'Gold symbol {symbol} was not found. Check its exact name in MT5 Market Watch and restart with --symbol NAME.')
        if info.currency_profit!='USD' or ('XAU' not in symbol.upper() and 'GOLD' not in symbol.upper()):
            raise RuntimeError('Choose your broker’s USD-quoted gold instrument.')
        if not mt5.symbol_select(symbol,True):
            raise RuntimeError(f'Cannot select gold symbol {symbol} in MT5 Market Watch.')
        self.symbol=symbol
    def close(self):self.mt5.shutdown()
    def bars(self,count=5000):
        rates=self.mt5.copy_rates_from_pos(self.symbol,self.mt5.TIMEFRAME_H1,1,count)
        if rates is None:raise RuntimeError(f'MT5 history error: {self.mt5.last_error()}')
        return [Bar(int(r['time']),float(r['open']),float(r['high']),float(r['low']),float(r['close']))
                for r in sorted(rates,key=lambda r:r['time'])]
    def status(self):
        m=self.mt5
        account=m.account_info();terminal=m.terminal_info();symbol=m.symbol_info(self.symbol)
        if not account or not terminal or not symbol:raise RuntimeError('MT5 account, terminal or symbol info unavailable.')
        return dict(account=int(account.login),server=account.server,currency=account.currency,
                    equity=float(account.equity),balance=float(account.balance),
                    connected=bool(terminal.connected),trade_allowed=bool(terminal.trade_allowed and account.trade_allowed),
                    terminal_trade_allowed=bool(terminal.trade_allowed),account_trade_allowed=bool(account.trade_allowed),
                    symbol=self.symbol,digits=symbol.digits)
    def day_net(self):
        m=self.mt5
        now=datetime.now(timezone.utc);start=now.replace(hour=0,minute=0,second=0,microsecond=0)
        deals=m.history_deals_get(start,now)
        if deals is None:raise RuntimeError('Cannot read account deal history for the daily loss limit.')
        return sum(float(d.profit+d.swap+d.commission+d.fee) for d in deals
                   if d.type in (m.DEAL_TYPE_BUY,m.DEAL_TYPE_SELL))
    def occupied(self):
        m=self.mt5
        positions=m.positions_get(symbol=self.symbol);orders=m.orders_get(symbol=self.symbol)
        if positions is None or orders is None:raise RuntimeError('Cannot read current gold exposure.')
        return bool(positions or orders)
    def execute(self,direction,atr,risk_percent,daily_limit,max_lots,magic,dry_run=True,rules=None):
        from strategies import DEFAULT_RULES
        rules = rules or DEFAULT_RULES
        m=self.mt5;status=self.status();symbol=m.symbol_info(self.symbol);tick=m.symbol_info_tick(self.symbol)
        if not tick or not status['connected'] or (not dry_run and not status['trade_allowed']):
            raise RuntimeError('Terminal, account or gold quote is not ready for trading.')
        if self.occupied():raise RuntimeError('Gold already has an open position or pending order.')
        if tick.ask-tick.bid>atr*rules['max_spread_atr']:raise RuntimeError('Current spread exceeds 10% of ATR.')
        net=self.day_net();start_balance=status['balance']-net
        remaining=start_balance*daily_limit/100+net
        cash=min(status['equity']*risk_percent/100,remaining)
        if cash<=0:raise RuntimeError('Daily loss budget is exhausted.')
        buy=direction==1;entry=float(tick.ask if buy else tick.bid)
        side=m.ORDER_TYPE_BUY if buy else m.ORDER_TYPE_SELL
        step_price=symbol.trade_tick_size
        if not step_price or not symbol.volume_step:raise RuntimeError('Broker contract increments are unavailable.')
        from math import floor,ceil
        round_price=lambda value,up:round((ceil if up else floor)(value/step_price)*step_price,symbol.digits)
        stop=round_price(entry-direction*rules['stop_atr']*atr,not buy)
        target=round_price(entry+direction*rules['target_r']*abs(entry-stop),buy)
        market_exit=float(tick.bid if buy else tick.ask)
        if direction*(market_exit-stop)<symbol.trade_stops_level*symbol.point or direction*(target-market_exit)<symbol.trade_stops_level*symbol.point:
            raise RuntimeError('Stop or target violates broker minimum distance.')
        minvol=float(symbol.volume_min)
        per_min=m.order_calc_profit(side,self.symbol,minvol,entry,stop)
        if per_min is None or per_min>=0:raise RuntimeError('Broker cannot calculate loss to the stop.')
        raw=min(float(max_lots),float(symbol.volume_max),cash*minvol/-per_min)
        if raw<minvol:raise RuntimeError('Minimum lot exceeds remaining risk budget.')
        volume=round(minvol+floor((raw-minvol)/symbol.volume_step+1e-9)*symbol.volume_step,8)
        request=dict(action=m.TRADE_ACTION_DEAL,symbol=self.symbol,volume=volume,type=side,
                     price=entry,sl=stop,tp=target,deviation=10,magic=magic,comment='Aurum structure')
        if symbol.filling_mode & m.SYMBOL_FILLING_FOK:request['type_filling']=m.ORDER_FILLING_FOK
        elif symbol.filling_mode & m.SYMBOL_FILLING_IOC:request['type_filling']=m.ORDER_FILLING_IOC
        elif symbol.trade_exemode!=m.SYMBOL_TRADE_EXECUTION_MARKET:request['type_filling']=m.ORDER_FILLING_RETURN
        else:raise RuntimeError('No supported broker order fill policy.')
        if dry_run:return dict(mode='paper',request=request,risk_budget=cash)
        check=m.order_check(request)
        if check is None or check.retcode not in (0,m.TRADE_RETCODE_DONE):
            raise RuntimeError(f'Broker order check failed: {check}')
        result=m.order_send(request)
        if result is None or result.retcode not in (m.TRADE_RETCODE_DONE,m.TRADE_RETCODE_DONE_PARTIAL,m.TRADE_RETCODE_PLACED):
            raise RuntimeError(f'Broker rejected order: {result}')
        return dict(mode='live',order=int(result.order),deal=int(result.deal),retcode=int(result.retcode),
                    request=request,risk_budget=cash)
