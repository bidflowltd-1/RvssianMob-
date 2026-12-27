"""Read-only, host-session diagnostics. No broker calls or order queue."""
from collections import deque
from concurrent.futures import wait
from threading import Event, Lock
import time

from instant_scalp import HORIZON, RUNNER_HOLD, RUNNER_THRESHOLD, SYMBOLS


class PriorityCycle:
    """Wake the existing serial broker owner; never send orders from an observer.

    Checkpoints also service position management if no signals arrive. Native MT5
    calls remain non-preemptible, and there is deliberately no delayed order queue.
    """
    def __init__(self, wake, service, clock=time.monotonic, interval=1.):
        self.wake, self.service, self.clock = wake, service, clock
        self.interval, self.due = interval, 0.

    def checkpoint(self, force=False):
        if not force and not self.wake.is_set() and self.clock()<self.due:
            return None
        # Clear BEFORE reading the observer snapshot. A publication during a
        # broker call must leave another wake pending, not be lost.
        self.wake.clear()
        result=self.service()
        self.due=self.clock()+self.interval
        return result

    def idle(self, seconds):
        deadline=self.clock()+seconds
        while self.clock()<deadline:
            if self.wake.wait(max(0.,deadline-self.clock())):
                self.checkpoint()

    def compute(self, executor, fn, *args, **kwargs):
        """Only pure CPU analysis runs off-owner. The owner remains responsive."""
        self.checkpoint()
        future=executor.submit(fn,*args,**kwargs)
        try:
            while not wait((future,),timeout=.1).done:
                self.checkpoint()
            self.checkpoint()
            return future.result()
        except BaseException:
            future.cancel()
            raise


class SignalJournal:
    """Join each observed 6/6 quote to its own worker outcome, even between UI polls."""
    def __init__(self):
        self.lock=Lock()
        self.history={s:deque(maxlen=180) for s in SYMBOLS}
        self.last={}
        self.armed=None
        self.receipt_wait=None
        self.wake=Event()

    def arm(self,key,profile,at):
        with self.lock:
            self.armed=(key,profile,at)
            self.receipt_wait=None
            self.wake.set()

    def disarm(self,reason):
        with self.lock:
            self.armed=None
            self.receipt_wait=None
            for rows in self.history.values():
                if rows and rows[0]['state']=='ready':
                    rows[0].update(state='blocked',reason=reason)

    def receipt(self,key,reason=None):
        with self.lock:
            self.receipt_wait=(key,reason) if reason else None
            if reason:
                for rows in self.history.values():
                    if rows and rows[0]['account']==key and rows[0]['state']=='ready':
                        rows[0].update(state='blocked',reason=reason)

    def publish(self,market):
        """Called under the observer's publication lock, before the quote becomes selectable."""
        symbol=market['symbol']
        study=market['superficial']
        key=study['account']
        ready=market['readiness']
        t=ready.get('evaluated_at')
        with self.lock:
            rows=self.history[symbol]
            if rows and rows[0]['state']=='ready' and (not ready['available'] or
                    (key,t)!=(rows[0]['account'],rows[0]['stamp'])):
                reason=('Quote feed became unavailable before the order worker checked this signal.'
                        if not ready['available'] else 'A newer quote replaced this signal before the order worker checked it.')
                rows[0].update(state='skipped',reason=reason)
            if not key or not t or not ready['available'] or self.last.get(symbol)==(key,t):return
            self.last[symbol]=(key,t)
            if ready['passed']!=6:return
            armed=self.armed
            profile=armed[1] if armed and armed[0]==key else 'off'
            candidate=study['candidate'] if profile=='superficial' else market['candidate']
            side=market['size_sample']['direction']
            hold=None
            status='blocked'
            if profile=='off':
                status='off'
                reason='Instant Demo was disarmed for this account.'
            elif t<=armed[2]:
                reason='Quote predates arming. A new signal is required.'
            elif ready['model_veto']:
                reason=f"Standard entry score {market['probability']:.4f} fell below {RUNNER_THRESHOLD:.2f}."
            elif not candidate:
                reason=study['reason'] if profile=='superficial' else market['status']
            else:
                hold=candidate.get('hold_seconds',RUNNER_HOLD if candidate.get('runner') else HORIZON)
                if self.receipt_wait and self.receipt_wait[0]==key:
                    reason=self.receipt_wait[1]
                else:
                    status,reason='ready','Six checks passed. Waiting for the order worker.'
            published=time.time()
            captured=market.get('quote_captured_at')
            received=market.get('quote_read_at')
            # Distinguish an already-old broker quote from reader/analysis delay.
            # Never queue or retimestamp a stale candidate.
            if status=='ready' and captured is not None and published-t>3:
                status='skipped'
                reason=f'Signal expired before publication at {published-t:.2f}s old. Maximum age is 3s.'
            rows.appendleft(dict(account=key,symbol=symbol,stamp=t,side='Buy' if side==1 else 'Sell',
                                 profile=profile,hold=hold,state=status,reason=reason,published_at=published,
                                 captured_at=captured,received_at=received))
            if status=='ready':self.wake.set()

    def select(self,key,research,profile,chosen,now):
        """Match only the snapshot actually read by the worker, never a newer quote."""
        with self.lock:
            for symbol,market in research.get('markets',{}).items():
                if symbol not in self.history:continue
                item=(market.get('superficial') or {}) if profile=='superficial' else market
                c=item.get('candidate')
                if not c or c.get('account')!=key:continue
                row=next((r for r in self.history[symbol] if r['account']==key and
                          r['stamp']==c.get('stamp') and r['profile']==profile),None)
                if not row or row['state'] not in ('ready','skipped','blocked'):continue
                # If the same quote is seen on a later cycle retain the original blocker
                # unless the worker actually selects it for another check.
                if row['state']=='blocked' and (not chosen or chosen.get('symbol')!=symbol):continue
                if chosen and (symbol,row['stamp'])==(chosen.get('symbol'),chosen.get('stamp')):
                    if row['state']=='blocked':row['previous']=row['reason']
                    row.setdefault('worker_at',now)
                    row.update(state='checking',reason='Order worker checking broker safeguards.')
                elif row['state']=='skipped':
                    continue
                elif now-c['stamp']>3:
                    row.update(state='skipped',reason=f"Signal expired at {now-c['stamp']:.2f}s old. Maximum age is 3s.",worker_at=now)
                elif now-c['stamp']< -1:
                    row.update(state='skipped',reason='Quote timestamp was more than 1s ahead of the host.')
                elif chosen:
                    row.update(state='skipped',reason=f"Both markets qualified. {chosen['symbol']} took this order cycle.")

    def finish(self,key,candidate,reason):
        if not candidate:return
        with self.lock:
            for row in self.history.get(candidate.get('symbol'),()):
                if row['account']==key and row['stamp']==candidate.get('stamp'):
                    if row['state']=='checking':
                        previous=row.pop('previous',None)
                        if previous and reason=='Candidate already attempted.':reason=previous
                        row.setdefault('finished_at',time.time())
                        row.update(state='blocked',reason=reason)
                    return

    def read(self,key,groups,now):
        if not key:return {}
        with self.lock:
            result={s:[dict(r) for r in rows if r['account']==key] for s,rows in self.history.items()}
        # The durable receipt ledger outranks transient worker messages, including late confirmations.
        indexed={(g.get('symbol'),g.get('stamp'),g.get('profile','standard')):g for g in groups}
        for symbol,rows in result.items():
            for r in rows:
                g=indexed.get((symbol,r['stamp'],r['profile']))
                if g and (g.get('sent') or g.get('pending_send')):
                    receipts=g.get('receipts',[])
                    first=receipts[0] if receipts else g.get('pending_send',{})
                    if first.get('time') is not None:r['intent_at']=first['time']
                    if first.get('accepted_at') is not None:r['accepted_at']=first['accepted_at']
                    confirmed=sum(bool(x.get('confirmed')) for x in g.get('receipts',()))
                    summary=f"{confirmed}/{g['count']} positions confirmed by MT5."
                    if g.get('pending_send'):
                        r.update(state='uncertain',reason=summary+' Submission outcome unresolved. Check MT5. '+r['reason'])
                    elif confirmed<g['sent']:
                        waiting=next((x.get('waiting_for') for x in g.get('receipts',[]) if not x.get('confirmed')),None)
                        r.update(state='pending',reason=summary+' Waiting for '+(waiting or 'broker confirmation')+'.')
                    elif confirmed<g['count']:
                        r.update(state='partial',reason=summary+' '+(g.get('entry_wait') or r['reason']))
                    else:
                        r.update(state='executed',reason=summary)
                    r['hold']=g.get('hold_seconds',r['hold'])
                elif r['state']=='ready' and now-r['stamp']>3:
                    r.update(state='skipped',reason='The 3s entry window elapsed before an order check.')
        return result
