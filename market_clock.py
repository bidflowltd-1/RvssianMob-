"""Diagnose quote, terminal-history and analysis timestamps independently."""
import time
from math import isfinite


def assess_candles(analyzed_open,current_open,closed_open,tick_at,now=None):
    now=time.time() if now is None else now
    if not all(isfinite(value) for value in (now,tick_at,current_open,closed_open,analyzed_open)):
        return dict(ready=False,code='invalid_time',reason='MT5 returned an invalid timestamp.')
    info=dict(checked_at=now,tick_at=tick_at,current_open=current_open,
              closed_open=closed_open,analyzed_open=analyzed_open,
              quote_clock_difference=now-tick_at,candle_age=now-closed_open)
    ready=False
    if now-tick_at < -2 or now-tick_at > 10:
        code='clock_or_quote'
        reason=('MT5 quote is ahead of the Windows clock.' if tick_at>now else 'MT5 quote is over 10 seconds old. Check the feed, session and Windows clock.')
    elif current_open+900<=now<current_open+910:
        code='rollover'
        reason='Waiting for MT5 to publish the new M15 candle.'
    elif tick_at<current_open-2 or tick_at>=current_open+900:
        code='history_lag'
        reason='Live quote time and the terminal M15 history disagree. Waiting for MT5 candle history to synchronize.'
    elif closed_open+900!=current_open:
        code='candle_gap'
        reason='The terminal has no consecutive completed M15 candle before the current candle. Waiting for history synchronization or a new completed candle.'
    elif analyzed_open!=closed_open:
        code='analysis_lag'
        reason='Live quotes are available. Analysis is catching up to the latest completed M15 candle.'
    elif not 900<=now-analyzed_open<1800:
        code='candle_clock'
        reason='The analyzed M15 candle timestamp disagrees with Windows time. Check the candle and Windows timestamps.'
    else:
        code,reason,ready='ready','Quotes, closed M15 history and analysis are synchronized.',True
    return {**info,'ready':ready,'code':code,'reason':reason}


def read_candle_clock(mt5,symbol,analyzed_open=None):
    result=_read_clock(mt5,symbol,analyzed_open)
    if result.get('code') in ('clock_or_quote','history_lag','rollover'):
        time.sleep(.15)
        result=_read_clock(mt5,symbol,analyzed_open)
    return result


def _read_clock(mt5,symbol,analyzed_open):
    rows=mt5.copy_rates_from_pos(symbol,mt5.TIMEFRAME_M15,0,2)
    tick=mt5.symbol_info_tick(symbol)
    if rows is None or len(rows)<2:
        raise RuntimeError(f'{symbol}: live prices may be available, but MT5 has not supplied two M15 candles.')
    if tick is None:
        raise RuntimeError(f'{symbol}: MT5 has no quote timestamp to verify candle synchronization.')
    ordered=sorted({int(row['time']) for row in rows})
    if len(ordered)!=2:
        raise RuntimeError(f'{symbol}: MT5 returned duplicate M15 candle times.')
    closed_open,current_open=ordered
    tick_at=(getattr(tick,'time_msc',0) or tick.time*1000)/1000
    return assess_candles(closed_open if analyzed_open is None else analyzed_open,
                          current_open,closed_open,tick_at)
