"""Independent read-only MT5 process so training cannot block live quotes."""
import multiprocessing
from math import isfinite
import queue
import sys
import threading
import time
from account_trades import SYMBOLS


def sample_market(mt5):
    from terminal_guard import verify_process,verify_current
    verify_process()
    account=mt5.account_info()
    terminal=mt5.terminal_info()
    if not account or not terminal or not terminal.connected:
        raise RuntimeError('MT5 is disconnected.')
    verify_current(account,terminal)
    # Gather the slower inventory/contract metadata before reading prices. A
    # fresh tick must not sit behind the inventory read before publication.
    positions=mt5.positions_get()
    quotes={}
    contracts={}
    for symbol in SYMBOLS:
        info=mt5.symbol_info(symbol)
        if not info or not mt5.symbol_select(symbol,True):
            quotes[symbol]={'error':'Symbol unavailable on this account.'}
            continue
        contracts[symbol]=info
    for symbol,info in contracts.items():
        tick=mt5.symbol_info_tick(symbol)
        captured_at=time.time()
        if not tick or not all(isfinite(v) for v in (tick.bid,tick.ask)) or tick.bid<=0 or tick.ask<tick.bid:
            quotes[symbol]={'error':'Waiting for a valid MT5 quote.'}
            continue
        quotes[symbol]=dict(bid=float(tick.bid),ask=float(tick.ask),digits=int(info.digits),
                            time_msc=int(tick.time_msc) or int(tick.time)*1000,captured_at=captured_at)
        # Reuse read-only contract metadata from this same account and sample.
        for field in ('trade_tick_size','trade_tick_value_profit','trade_tick_value_loss','volume_step','volume_min','volume_max'):
            value=getattr(info,field,None)
            if isinstance(value,(float,int)) and isfinite(value) and value>0:
                quotes[symbol][field]=value
    after=mt5.account_info()
    if not after or (account.login,account.server)!=(after.login,after.server):
        raise RuntimeError('Account changed. Waiting for a fresh market snapshot.')
    verify_current(after,terminal)
    return dict(sampled_at=time.time(),account=int(after.login),server=after.server,
                currency=after.currency,equity=float(after.equity),quotes=quotes,
                positions=None if positions is None else [
                    dict(ticket=int(p.ticket),symbol=p.symbol,side='Buy' if p.type==0 else 'Sell',
                         volume=float(p.volume),opened=int(p.time),entry=float(p.price_open),
                         current=float(p.price_current),stop=float(p.sl),target=float(p.tp),
                         profit=float(p.profit),swap=float(p.swap),magic=int(p.magic))
                    for p in positions if p.symbol in SYMBOLS
                ])



def publish(channel, report):
    # Bounded latest-value channel; no growing queue during a slow consumer.
    try:
        channel.put_nowait(report)
    except queue.Full:
        try: channel.get_nowait()
        except queue.Empty: pass
        try: channel.put_nowait(report)
        except queue.Full: pass


def _worker(channel,stop,analysis=False):
    kind='Scalp analysis' if analysis else 'MT5 quote'
    print(f'{kind} worker starting (PID {__import__("os").getpid()}).',file=sys.stderr,flush=True)
    publish(channel,{'error':f'{kind} reader loading MT5 libraries.','sampled_at':time.time()})
    import MetaTrader5 as mt5
    from terminal_guard import attach
    connected=False
    if analysis:
        from scalp_feed import ScalpFeed
        scalp=ScalpFeed()
    try:
        while not stop.is_set():
            try:
                if not connected:
                    publish(channel,{'error':f'{kind} reader attaching to selected terminal.','sampled_at':time.time()})
                    connected=attach(mt5)
                    if not connected:
                        raise RuntimeError('Live reader could not connect to MT5.')
                report=sample_market(mt5)
                if analysis:
                    try:
                        report['scalp']=scalp.update(mt5,report)
                        after=mt5.account_info()
                        if not after or (int(after.login),after.server)!=(report['account'],report['server']):
                            raise RuntimeError('MT5 account changed during signal analysis.')
                    except Exception as exc:
                        report['scalp']={'status':str(exc),'signals':{}}
                publish(channel,report)
            except Exception as exc:
                publish(channel,{'error':str(exc),'sampled_at':time.time()})
                if connected:
                    mt5.shutdown()
                    connected=False
            stop.wait((.5 if analysis else .25) if connected else 2)
    finally:
        if connected:mt5.shutdown()


def feed_worker(channel,stop):
    _worker(channel,stop)


def scalp_worker(channel,stop):
    _worker(channel,stop,analysis=True)


class _Reader:
    """Own one worker and its IPC. Never reuse a queue after terminating a process."""
    def __init__(self, context, target, timeout, name):
        self.context=context
        self.target=target
        self.timeout=timeout
        self.name=name
        self.process=self.channel=self.stop=None
        self.report={'error':f'Waiting for {name}.'}
        self.last_heartbeat=0
        self.next_restart=0
        self.restarts=0
        self.lock=threading.Lock()

    def _start(self, now):
        # MT5 native imports can hang in a Windows multiprocessing child launched
        # under the desktop's redirected control pipes. Use a standalone process
        # with DEVNULL stdin and atomic local snapshots for actual MT5 workers.
        if self.target.__module__==__name__ and self.target.__name__ in ('feed_worker','scalp_worker'):
            from native_worker import NativeWorker
            self.process=NativeWorker('scalp' if self.target.__name__=='scalp_worker' else 'quote')
            self.channel=self.process.channel
            self.stop=self.process.stop
            self.last_heartbeat=now
            return
        self.channel=self.context.Queue(maxsize=1)
        self.stop=self.context.Event()
        self.process=self.context.Process(target=self.target,args=(self.channel,self.stop),daemon=True)
        try:
            self.process.start()
        except Exception:
            self.channel.close()
            self.channel=None
            self.process=None
            raise
        self.last_heartbeat=now

    def start(self):
        with self.lock:
            self._start(time.monotonic())

    def _drain(self,now):
        if self.channel is not None:
            try:
                while True:
                    self.report=self.channel.get_nowait()
                    self.last_heartbeat=now
            except (queue.Empty,OSError,EOFError,ValueError):
                pass

    def _dispose(self):
        if self.process is not None:
            self.stop.set()
            self.process.join(timeout=.5)
            if self.process.is_alive():
                self.process.terminate()
                self.process.join(timeout=2)
            if self.process.is_alive():
                # Do not launch a second instance while the first still exists.
                return False
            self.process.close()
            self.process=None
        if self.channel is not None:
            self.channel.close()
            self.channel=None
        return True

    def maintain(self):
        now=time.monotonic()
        with self.lock:
            self._drain(now)
            alive=self.process is not None and self.process.is_alive()
            if alive and now-self.last_heartbeat<=self.timeout:
                return
            if now<self.next_restart:
                return
            previous=self.report.get('error','Last market sample stopped arriving.')
            print(f'{self.name} recovering (alive={alive}, restarts={self.restarts}, last state={previous[:200]})',file=sys.stderr,flush=True)
            self.report={'error':f'{self.name} stopped responding; recovering automatically.'}
            self.next_restart=now+min(60,10*2**min(3,self.restarts))
            self.restarts+=1
            try:
                if self._dispose():
                    self._start(now)
            except Exception as exc:
                self.report={'error':f'{self.name} recovery failed: {exc}'}

    def read(self):
        # A stalled worker being torn down must not block HTTP or the broker.
        # A concurrent dashboard poll can be copying the analysis file. Give that
        # short read a bounded grace period, never wait for worker teardown.
        grace=.015 if self.target is scalp_worker else 0
        if not self.lock.acquire(timeout=grace):
            return {'error':f'{self.name} busy. Waiting for a fresh sample.','reader_running':False,'busy':True,
                    'stale':True,'reader_restarts':self.restarts}
        try:
            self._drain(time.monotonic())
            alive=self.process is not None and self.process.is_alive()
            report=dict(self.report)
            if not alive:
                report={'error':f'{self.name} stopped; waiting for automatic recovery.'}
            return {**report,'reader_running':alive,
                    'stale':not alive or not -2<=time.time()-report.get('sampled_at',0)<=3,
                    'reader_restarts':self.restarts}
        finally:
            self.lock.release()

    def close(self):
        with self.lock:
            self._dispose()


def combine(quote,analysis):
    # Never attach a stale or different-account signal to fresh quotes.
    result=dict(quote)
    valid=(not analysis.get('stale') and not analysis.get('error') and
           not quote.get('stale') and not quote.get('error') and
           (analysis.get('account'),analysis.get('server'))==(quote.get('account'),quote.get('server')) and
           bool(quote.get('account')) and
           abs(analysis.get('sampled_at',0)-quote.get('sampled_at',0))<=3)
    result['scalp']=analysis.get('scalp',{}) if valid else {
        'status':analysis.get('error') or 'Waiting for fresh matching scalp analysis.', 'signals':{}}
    result['scalp_reader_state']=('busy' if analysis.get('busy') else
        'offline' if not analysis.get('reader_running') else
        'delayed' if not valid or not result['scalp'].get('markets') else 'current')
    result['scalp_reader_restarts']=analysis.get('reader_restarts',0)
    result['scalp_reader_running']=bool(analysis.get('reader_running'))
    result['scalp_sampled_at']=analysis.get('sampled_at',0)
    return result


def fresh_prices(report,now):
    return (not report.get('error') and not report.get('stale') and
            report.get('reader_running') and bool(report.get('account')) and
            -2<=now-report.get('sampled_at',0)<=3 and
            any(isfinite(q.get('bid',0)) and isfinite(q.get('ask',0)) and q.get('bid',0)>0 and q.get('ask',0)>=q.get('bid',0) and
                -2<=now-q.get('time_msc',0)/1000<=10
                for q in report.get('quotes',{}).values()))


class LiveFeed:
    def __init__(self):
        context=multiprocessing.get_context('spawn')
        self.quotes=_Reader(context,feed_worker,20,'MT5 quote reader')
        self.analysis=_Reader(context,scalp_worker,180,'Scalp analysis reader')
        self.stop=threading.Event()
        self.fallback_lock=threading.Lock()
        self.fallback={}
        self.last_fallback_attempt=0
        self.supervisor=threading.Thread(target=self._supervise,daemon=True)

    def start(self):
        self.quotes.start()
        try:
            self.analysis.start()
            self.supervisor.start()
        except Exception:
            self.quotes.close()
            self.analysis.close()
            raise

    def _supervise(self):
        while not self.stop.wait(1):
            self.quotes.maintain()
            self.analysis.maintain()

    def capture_from_broker(self,mt5,expected):
        """Only invoked by the existing MT5 owner thread, never from HTTP or a new connection."""
        now=time.time()
        if fresh_prices(self.quotes.read(),now):
            return
        with self.fallback_lock:
            if self.fallback and (self.fallback.get('account'),self.fallback.get('server'))!=expected:
                self.fallback={}
            if time.monotonic()-self.last_fallback_attempt<.5:return
            self.last_fallback_attempt=time.monotonic()
        try:
            report=sample_market(mt5)
            if (report.get('account'),report.get('server'))!=expected:
                raise RuntimeError('Broker fallback account changed.')
            with self.fallback_lock:
                self.fallback={**report,'reader_running':True,'stale':False,'quote_source':'existing_mt5_connection'}
        except Exception:
            self.clear_fallback()

    def clear_fallback(self):
        with self.fallback_lock:
            self.fallback={}

    def read_quotes(self):
        quote=self.quotes.read()
        now=time.time()
        quote['quote_source']='independent_reader'
        if not fresh_prices(quote,now):
            with self.fallback_lock:
                fallback=dict(self.fallback)
            if fresh_prices(fallback,now):
                quote={**fallback,'reader_restarts':quote.get('reader_restarts',0),
                       'independent_reader_error':quote.get('error') or 'Independent reader delayed.'}
        return quote

    def read(self):
        return {**combine(self.read_quotes(),self.analysis.read()),'server_time':time.time()}

    def close(self):
        self.stop.set()
        if self.supervisor.is_alive():
            self.supervisor.join()
        self.quotes.close()
        self.analysis.close()

