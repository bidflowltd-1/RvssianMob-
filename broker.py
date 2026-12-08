"""MetaTrader 5 terminal adapter. Import occurs only on a Windows installation with MT5."""
from __future__ import annotations
from datetime import datetime, timezone
from core import Bar
from training import closed_rates,H1_HISTORY
from math import isfinite
import time

SUPPORTED_SYMBOLS = {'XAUUSDm': 'XAU', 'BTCUSDm': 'BTC'}
ACCOUNT_MODES = {0: 'demo', 2: 'live'}

class MT5Broker:
    def __init__(self,symbol='XAUUSDm'):
        if symbol not in SUPPORTED_SYMBOLS:
            raise ValueError('Choose XAUUSDm or BTCUSDm.')
        import MetaTrader5 as mt5
        self.mt5=mt5
        if not mt5.initialize():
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
        adapter.symbol=symbol
        return adapter
    def bars(self,count=H1_HISTORY):
        rates=closed_rates(self.mt5,self.symbol,self.mt5.TIMEFRAME_H1,count)
        return [Bar(int(r['time']),float(r['open']),float(r['high']),float(r['low']),float(r['close']))
                for r in sorted(rates,key=lambda r:r['time'])]
    def status(self):
        m=self.mt5
        account=m.account_info();terminal=m.terminal_info();symbol=m.symbol_info(self.symbol)
        if not account or not terminal or not symbol:raise RuntimeError('MT5 account, terminal or symbol info unavailable.')
        can_trade=bool(account.trade_allowed and getattr(account,'trade_expert',True))
        terminal_trade=bool(terminal.trade_allowed and not getattr(terminal,'tradeapi_disabled',False))
        return dict(account=int(account.login),server=account.server,currency=account.currency,
                    order_mode=ACCOUNT_MODES.get(getattr(account,'trade_mode',None)),
                    equity=float(account.equity),balance=float(account.balance),
                    connected=bool(terminal.connected),trade_allowed=bool(terminal_trade and can_trade),
                    terminal_trade_allowed=terminal_trade,account_trade_allowed=can_trade,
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
        if positions is None or orders is None:raise RuntimeError(f'Cannot read {self.symbol} exposure.')
        return bool(positions or orders)
    def execute(self,direction,atr,risk_percent,daily_limit,max_lots,magic,dry_run=True,rules=None,
                plan=None,expected_account=None,before_submit=None,order_mode=None):
        from strategies import DEFAULT_RULES
        rules = rules or DEFAULT_RULES
        m=self.mt5;status=self.status();symbol=m.symbol_info(self.symbol);tick=m.symbol_info_tick(self.symbol)
        if direction not in (-1,1) or not isfinite(atr) or atr<=0:
            raise RuntimeError('Invalid direction or volatility measurement.')
        if not all(isfinite(value) and value>0 for value in (risk_percent,daily_limit,max_lots,
                                                            status['equity'],status['balance'])):
            raise RuntimeError('Broker risk limits or account balances are invalid.')
        if expected_account and (status['account'],status['server'])!=expected_account:
            raise RuntimeError('MT5 account changed before order preparation.')
        if order_mode is not None and status['order_mode']!=order_mode:
            raise RuntimeError('The connected MT5 account type does not match Scalp order mode.')
        if not tick or not status['connected'] or (not dry_run and not status['trade_allowed']):
            raise RuntimeError(f'Terminal, account or {self.symbol} quote is not ready for trading.')
        if not all(isfinite(v) and v>0 for v in (tick.bid,tick.ask)) or tick.ask<tick.bid or not -2<=time.time()-tick.time<=10:
            raise RuntimeError('A fresh valid broker quote is required.')
        if self.occupied():raise RuntimeError(f'{self.symbol} already has an open position or pending order.')
        if tick.ask-tick.bid>atr*rules['max_spread_atr']:raise RuntimeError('Current spread exceeds the active strategy limit.')
        net=self.day_net();start_balance=status['balance']-net
        remaining=start_balance*daily_limit/100+net
        cash=min(status['equity']*risk_percent/100,remaining)
        if not isfinite(net) or not isfinite(cash) or cash<=0:
            raise RuntimeError('Daily loss budget is exhausted or unavailable.')
        buy=direction==1;entry=float(tick.ask if buy else tick.bid)
        if plan:
            if not all(isfinite(v) for v in (*plan['zone'],plan['stop'],plan['target'])):
                raise RuntimeError('Setup contains invalid price levels.')
            if not plan['zone'][0]<=entry<=plan['zone'][1]:
                raise RuntimeError('Current executable price is outside the qualified entry zone.')
        side=m.ORDER_TYPE_BUY if buy else m.ORDER_TYPE_SELL
        step_price=symbol.trade_tick_size
        if not all(isfinite(value) and value>0 for value in (step_price,symbol.volume_step,symbol.point,
                                                              symbol.volume_min,symbol.volume_max)):
            raise RuntimeError('Broker contract increments are unavailable.')
        from math import floor,ceil
        round_price=lambda value,up:round((ceil if up else floor)(value/step_price)*step_price,symbol.digits)
        stop=round_price(plan['stop'] if plan else entry-direction*rules['stop_atr']*atr,not buy)
        target=round_price(plan['target'] if plan else entry+direction*rules['target_r']*abs(entry-stop),buy)
        if direction*(entry-stop)<=0 or direction*(target-entry)<=0:
            raise RuntimeError('Stop and target do not bracket the executable entry.')
        if order_mode is not None:
            self.check_scalp_quote(direction,entry,stop,target,tick)
        market_exit=float(tick.bid if buy else tick.ask)
        if direction*(market_exit-stop)<symbol.trade_stops_level*symbol.point or direction*(target-market_exit)<symbol.trade_stops_level*symbol.point:
            raise RuntimeError('Stop or target violates broker minimum distance.')
        minvol=float(symbol.volume_min)
        worst_entry=entry+direction*10*symbol.point
        per_min=m.order_calc_profit(side,self.symbol,minvol,worst_entry,stop)
        if per_min is None or not isfinite(per_min) or per_min>=0:
            raise RuntimeError('Broker cannot calculate loss to the stop.')
        raw=min(float(max_lots),float(symbol.volume_max),cash*minvol/-per_min)
        if raw<minvol:raise RuntimeError('Minimum lot exceeds remaining risk budget.')
        volume=round(minvol+floor((raw-minvol)/symbol.volume_step+1e-9)*symbol.volume_step,8)
        request=dict(action=m.TRADE_ACTION_DEAL,symbol=self.symbol,volume=volume,type=side,
                     price=entry,sl=stop,tp=target,deviation=10,magic=magic,
                     comment='Aurum scalp' if order_mode else 'Aurum pattern' if plan else 'Aurum structure')
        if symbol.filling_mode & m.SYMBOL_FILLING_FOK:request['type_filling']=m.ORDER_FILLING_FOK
        elif symbol.filling_mode & m.SYMBOL_FILLING_IOC:request['type_filling']=m.ORDER_FILLING_IOC
        elif symbol.trade_exemode!=m.SYMBOL_TRADE_EXECUTION_MARKET:request['type_filling']=m.ORDER_FILLING_RETURN
        else:raise RuntimeError('No supported broker order fill policy.')
        if dry_run:
            if before_submit:before_submit(request)
            return dict(mode='paper',request=request,risk_budget=cash)
        check=m.order_check(request)
        if check is None or check.retcode not in (0,m.TRADE_RETCODE_DONE):
            raise RuntimeError(f'Broker order check failed: {check}')
        def verify_quote():
            final_tick=m.symbol_info_tick(self.symbol)
            if (not final_tick or not -2<=time.time()-final_tick.time<=10
                    or not all(isfinite(value) and value>0 for value in (final_tick.bid,final_tick.ask))
                    or not 0<=final_tick.ask-final_tick.bid<=atr*rules['max_spread_atr']):
                raise RuntimeError('A fresh quote within the spread limit is required after broker checking.')
            final_price=final_tick.ask if buy else final_tick.bid
            if plan and not plan['zone'][0]<=final_price<=plan['zone'][1]:
                raise RuntimeError('Price left the entry zone during order checking.')
            if direction*(final_price-stop)<=0 or direction*(target-final_price)<=0:
                raise RuntimeError('Stop and target no longer bracket the current quote.')
            if direction*(final_price-worst_entry)>0:
                raise RuntimeError('Price moved beyond the sized risk allowance.')
            if order_mode is not None:
                self.check_scalp_quote(direction,final_price,stop,target,final_tick)

        def verify_account():
            final=self.status()
            if (not final['connected'] or not final['trade_allowed']
                    or (final['account'],final['server'])!=(status['account'],status['server'])):
                raise RuntimeError('MT5 account or order permissions changed during order checking.')
            if final['order_mode']!=status['order_mode']:
                raise RuntimeError('MT5 account type changed during order checking.')

        verify_quote()
        if self.occupied():raise RuntimeError('A position or pending order appeared during order checking.')
        verify_account()
        if before_submit:
            before_submit(request)
            verify_quote()
            if self.occupied():raise RuntimeError('Exposure changed after the order intent was recorded.')
            verify_account()
        result=m.order_send(request)
        if result is None or result.retcode not in (m.TRADE_RETCODE_DONE,m.TRADE_RETCODE_DONE_PARTIAL,m.TRADE_RETCODE_PLACED):
            raise RuntimeError(f'Broker rejected order: {result}')
        return dict(mode=order_mode or 'live',order=int(result.order),deal=int(result.deal),retcode=int(result.retcode),
                    broker_comment=result.comment,fill_price=float(result.price) if result.deal else None,
                    request=request,risk_budget=cash)

    @staticmethod
    def check_scalp_quote(direction,entry,stop,target,tick):
        risk=direction*(entry-stop)
        spread=tick.ask-tick.bid
        if not all(isfinite(value) for value in (tick.ask,tick.bid)) or tick.bid<=0:
            raise RuntimeError('Scalp quote is invalid.')
        if risk<=0 or not 0<=spread<=.10*risk or direction*(target-entry)<1.5*risk:
            raise RuntimeError('Scalp requires spread within 10% of stop distance and at least 1.5R to target.')

    def close_expired_patterns(self,magic,expected_account):
        """Close owned pattern positions after 24 completed M15 candles."""
        return self.close_timed(magic,expected_account,'Aurum pattern',900,24)

    def close_timed(self,magic,expected_account,comment,period,count,order_mode=None):
        m=self.mt5
        status=self.status()
        if (status['account'],status['server'])!=expected_account or not status['trade_allowed']:
            raise RuntimeError('Account or trading permissions changed before timed exits.')
        if order_mode is not None and status['order_mode']!=order_mode:
            raise RuntimeError('Account type changed before timed exits.')
        positions=m.positions_get(symbol=self.symbol)
        orders=m.orders_get(symbol=self.symbol)
        if positions is None or orders is None:
            raise RuntimeError('Cannot verify open positions and pending exits.')
        owned=[p for p in positions if p.magic==magic and p.comment.startswith(comment)]
        if not owned:return []
        timeframe=m.TIMEFRAME_M15 if period==900 else m.TIMEFRAME_M1
        bars=m.copy_rates_from_pos(self.symbol,timeframe,1,count)
        if bars is None:raise RuntimeError('M15 history is unavailable for timed exits.')
        results=[]
        for position in owned:
            if sum(int(bar['time'])>=position.time//period*period for bar in bars)<count:
                continue
            if any(getattr(order,'position_id',0)==position.ticket for order in orders):
                continue
            tick=m.symbol_info_tick(self.symbol)
            if (not tick or not -2<=time.time()-tick.time<=10
                    or not all(isfinite(value) and value>0 for value in (tick.bid,tick.ask))
                    or tick.ask<tick.bid):
                raise RuntimeError('Timed exit is waiting for a fresh quote.')
            position_side=position.type
            side=m.ORDER_TYPE_SELL if position_side==m.ORDER_TYPE_BUY else m.ORDER_TYPE_BUY
            request=dict(action=m.TRADE_ACTION_DEAL,position=int(position.ticket),symbol=self.symbol,
                         volume=float(position.volume),type=side,price=float(tick.bid if side==m.ORDER_TYPE_SELL else tick.ask),
                         deviation=10,magic=magic,comment=comment+' timeout')
            info=m.symbol_info(self.symbol)
            if info.filling_mode & m.SYMBOL_FILLING_FOK:request['type_filling']=m.ORDER_FILLING_FOK
            elif info.filling_mode & m.SYMBOL_FILLING_IOC:request['type_filling']=m.ORDER_FILLING_IOC
            elif info.trade_exemode!=m.SYMBOL_TRADE_EXECUTION_MARKET:request['type_filling']=m.ORDER_FILLING_RETURN
            else:raise RuntimeError('No supported fill policy for timed exit.')
            check=m.order_check(request)
            if check is None or check.retcode not in (0,m.TRADE_RETCODE_DONE):
                raise RuntimeError(f'Timed exit check failed: {check}')
            latest_positions=m.positions_get(symbol=self.symbol)
            latest_orders=m.orders_get(symbol=self.symbol)
            if latest_positions is None or latest_orders is None:
                raise RuntimeError('Cannot verify position and pending orders after the timed exit check.')
            matching=any(p.ticket==request['position'] and p.magic==magic and p.comment.startswith(comment)
                         and p.volume==request['volume'] and p.type==position_side for p in latest_positions)
            if not matching or any(getattr(order,'position_id',0)==request['position'] for order in latest_orders):
                continue
            current=self.status()
            if ((current['account'],current['server'])!=expected_account
                    or not current['connected'] or not current['trade_allowed']):
                raise RuntimeError('Account changed before timed exit submission.')
            if order_mode is not None and current['order_mode']!=order_mode:
                raise RuntimeError('Account type changed before timed exit submission.')
            result=m.order_send(request)
            if result is None or result.retcode not in (m.TRADE_RETCODE_DONE,m.TRADE_RETCODE_DONE_PARTIAL,m.TRADE_RETCODE_PLACED):
                raise RuntimeError(f'Timed exit rejected: {result}')
            results.append(dict(position=int(position.ticket),order=int(result.order),deal=int(result.deal),
                                retcode=int(result.retcode),request=request,
                                reason=f'{count} completed M{period//60} candles elapsed.'))
        return results
