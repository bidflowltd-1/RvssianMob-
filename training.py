"""Training on closed broker candles, with saved model snapshots and coverage."""
import json
import os
import time
from core import Bar, inspect

H1_HISTORY = 43848
MAIN_PAGE = 5000
MAIN_HISTORY_RETRIES = 3


def closed_rates(mt5, symbol, timeframe, requested, checkpoint=None):
    terminal = mt5.terminal_info()
    limit = min(requested, max(0, int(getattr(terminal, 'maxbars', 5000))-1))
    rows = []
    # Small batches allow MT5 to return the history it actually has.
    for offset in range(1, limit+1, 5000):
        count = min(5000, limit-offset+1)
        batch = mt5.copy_rates_from_pos(symbol, timeframe, offset, count)
        if batch is None:
            if not rows:
                raise RuntimeError(f'Cannot load {symbol} history from MT5. {mt5.last_error()}')
            break
        rows.extend(batch)
        if checkpoint:checkpoint()
        if len(batch) < count:
            break
    return sorted({int(row['time']): row for row in rows}.values(), key=lambda row: row['time'])


def main_history_rates(mt5, symbol, timeframe, requested, checkpoint=None, expected=None):
    """Fetch closed broker candles using a fixed UTC anchor, including older short pages.

    A partial MT5 response is not proof that the broker has no older history.
    Retry short requests, move by actual timestamp, and bound native requests.
    No other market, external exchange, invented candle or live bar is substituted.
    """
    maxbars=int(getattr(mt5.terminal_info(),'maxbars',5000))
    limit=min(requested,max(0,maxbars-1))
    if limit<1:raise RuntimeError('MT5 Max bars in chart leaves no closed history.')
    def cooperate():
        if checkpoint:checkpoint()
        if expected is not None:
            a=mt5.account_info()
            if not a or (a.login,a.server)!=expected:
                raise RuntimeError('MT5 account changed while loading Main history.')
    class InvalidPage(RuntimeError):
        pass

    def ordered(batch,end=None):
        if batch is None:return []
        try:
            result=sorted(batch,key=lambda r:int(r['time']))
            times=[int(r['time']) for r in result]
            if any(t<=0 or t!=row['time'] for t,row in zip(times,result)):
                raise InvalidPage('MT5 returned an invalid candle timestamp.')
        except (KeyError,IndexError,TypeError,ValueError,OverflowError) as exc:
            raise InvalidPage('MT5 returned an unreadable candle timestamp.') from exc
        if len(times)!=len(set(times)):
            raise InvalidPage('MT5 returned duplicate candle timestamps.')
        if end is not None and times and times[-1]>end:
            raise InvalidPage(f'MT5 returned newer candles than requested ({times[-1]} > {end}).')
        return result

    rejected=0
    initial_error=None
    cooperate()
    first=[]
    requests=0
    count=min(MAIN_PAGE,limit)
    # Some terminals return nothing for a large initial request during sync.
    # Keep the same closed-bar anchor and account checks on every attempt.
    for attempt in range(MAIN_HISTORY_RETRIES):
        count=min(limit,max(min(200,MAIN_PAGE),MAIN_PAGE//(5**attempt)))
        batch=mt5.copy_rates_from_pos(symbol,timeframe,1,count)
        requests+=1
        cooperate()
        try:
            first=ordered(batch)
        except InvalidPage as exc:
            initial_error=exc
            rejected+=1
            continue
        if first:break
    if not first and initial_error:raise initial_error
    if not first:raise RuntimeError(f'Cannot load closed {symbol} history from MT5. {mt5.last_error()}')
    anchor=int(first[-1]['time'])
    cursor=anchor
    rows=[]
    short_pages=0
    reason='page_budget'
    page_size=count
    position_pages=0
    for page in range(min(64,(limit+page_size-1)//page_size+8)):
        count=min(page_size,limit-len(rows))
        best=first if page==0 else []
        page_error=None
        if len(best)<count:
            for _ in range(MAIN_HISTORY_RETRIES):
                # An integer epoch is an unambiguous UTC candle-open timestamp.
                batch=mt5.copy_rates_from(symbol,timeframe,cursor,count)
                requests+=1
                cooperate()
                try:
                    candidate=ordered(batch,cursor)
                except InvalidPage as exc:
                    # Never trim a suspect page into a seemingly valid history.
                    # Retry the same cursor, then re-read independently by position.
                    page_error=exc
                    rejected+=1
                    continue
                if page==0 and candidate and int(candidate[-1]['time'])!=anchor:
                    # Never replace the latest confirmed closed bar with older data.
                    candidate=[]
                if len(candidate)>len(best):best=candidate
                if len(best)>=count:break
        if page and not best:
            # Some terminals return a short date-based history even when the same
            # bars can be read by position. Use that path only with a stable anchor.
            latest=ordered(mt5.copy_rates_from_pos(symbol,timeframe,1,1))
            requests+=1
            cooperate()
            if not latest or int(latest[-1]['time'])!=anchor:
                raise RuntimeError('The latest closed candle changed during Main history download.')
            # Re-read one known boundary candle to prove the offset did not
            # shift while older history was loading. Discard only that anchor.
            boundary=cursor+1
            batch=mt5.copy_rates_from_pos(symbol,timeframe,len(rows),count+1)
            requests+=1
            cooperate()
            fallback=ordered(batch,boundary)
            if fallback and int(fallback[-1]['time'])!=boundary:
                raise RuntimeError('MT5 position read did not match the previous candle boundary.')
            best=fallback[:-1]
            if best:position_pages+=1
            elif fallback:
                # A verified boundary alone means there are no older rows
                # available at this time. The existing history probe retries later.
                page_error=None
            latest=ordered(mt5.copy_rates_from_pos(symbol,timeframe,1,1))
            requests+=1
            cooperate()
            if not latest or int(latest[-1]['time'])!=anchor:
                raise RuntimeError('The latest closed candle changed during Main history download.')
        if not best and page_error:raise page_error
        if not best:
            reason='older_unavailable'
            break
        if len(best)<count:short_pages+=1
        best=best[-count:]
        rows.extend(best)
        cursor=int(best[0]['time'])-1
        if len(rows)>=limit:
            reason='terminal_cap' if limit<requested else 'requested_complete'
            break
    result=sorted(rows,key=lambda r:int(r['time']))
    coverage=dict(requested=requested,limit=limit,loaded=len(result),
                  first=int(result[0]['time']),last=int(result[-1]['time']),
                  requests=requests,short_pages=short_pages,stop=reason,
                  rejected_pages=rejected,position_pages=position_pages)
    return result,coverage


def main_history_has_older(mt5,symbol,frames,expected,checkpoint=None):
    """Probe only incomplete frames; expensive retraining needs new history."""
    for name,frame in (('M15',mt5.TIMEFRAME_M15),('H1',mt5.TIMEFRAME_H1),('H4',mt5.TIMEFRAME_H4)):
        item=frames.get(name) or {}
        if item.get('stop') not in ('older_unavailable','page_budget') or not item.get('first'):continue
        if checkpoint:checkpoint()
        a=mt5.account_info()
        if not a or (a.login,a.server)!=expected:raise RuntimeError('MT5 account changed during history probe.')
        end=item['first']-1
        batch=mt5.copy_rates_from(symbol,frame,end,1)
        a=mt5.account_info()
        if not a or (a.login,a.server)!=expected:raise RuntimeError('MT5 account changed during history probe.')
        if batch is not None and any(0<int(row['time'])<=end for row in batch):return True
    return False


def train_hourly(mt5, symbol, folder, checkpoint=None):
    if not mt5.symbol_select(symbol, True):
        raise RuntimeError(f'{symbol} is unavailable in this MT5 account.')
    a=mt5.account_info()
    if not a:raise RuntimeError('MT5 account is unavailable for Main training.')
    rows,coverage = main_history_rates(mt5,symbol,mt5.TIMEFRAME_H1,H1_HISTORY,checkpoint=checkpoint,expected=(a.login,a.server))
    bars = [Bar(int(r['time']), float(r['open']), float(r['high']), float(r['low']), float(r['close']))
            for r in rows]
    if len(bars) < 200:
        raise RuntimeError(f'Only {len(bars)} H1 candles available for {symbol}; at least 200 are required.')
    _, model = inspect(bars)
    after=mt5.account_info()
    if not after or (after.login,after.server)!=(a.login,a.server):raise RuntimeError('MT5 account changed during Main training.')
    report = dict(symbol=symbol, timeframe='H1', candles=len(bars), requested=H1_HISTORY,
                  first=bars[0].time, last=bars[-1].time, trained_at=time.time(), model=model,history_coverage=coverage)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder/(symbol+'.json')
    if path.exists():
        previous = json.loads(path.read_text(encoding='utf8'))
        report['previous'] = {key: previous.get(key) for key in ('candles','first','last','trained_at','model')}
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(report, indent=2), encoding='utf8')
    os.replace(temporary, path)
    return report
