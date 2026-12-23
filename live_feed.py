"""Independent read-only MT5 process so training cannot block live quotes."""
import multiprocessing
import queue
import threading
import time
from account_trades import SYMBOLS
from scalp_feed import ScalpFeed


def sample_market(mt5):
    account=mt5.account_info()
    terminal=mt5.terminal_info()
    if not account or not terminal or not terminal.connected:
        raise RuntimeError('MT5 is disconnected.')
    quotes={}
    for symbol in SYMBOLS:
        info=mt5.symbol_info(symbol)
        if not info or not mt5.symbol_select(symbol,True):
            quotes[symbol]={'error':'Symbol unavailable on this account.'}
            continue
        tick=mt5.symbol_info_tick(symbol)
        if not tick or tick.bid<=0 or tick.ask<tick.bid:
            quotes[symbol]={'error':'Waiting for a valid MT5 quote.'}
            continue
        quotes[symbol]=dict(bid=float(tick.bid),ask=float(tick.ask),digits=int(info.digits),
                            time_msc=int(tick.time_msc) or int(tick.time)*1000)
    positions=mt5.positions_get()
    after=mt5.account_info()
    if not after or (account.login,account.server)!=(after.login,after.server):
        raise RuntimeError('Account changed. Waiting for a fresh market snapshot.')
    return dict(sampled_at=time.time(),account=int(after.login),server=after.server,
                currency=after.currency,equity=float(after.equity),quotes=quotes,
                positions=None if positions is None else [
                    dict(ticket=int(p.ticket),symbol=p.symbol,side='Buy' if p.type==0 else 'Sell',
                         volume=float(p.volume),opened=int(p.time),entry=float(p.price_open),
                         current=float(p.price_current),stop=float(p.sl),target=float(p.tp),
                         profit=float(p.profit),swap=float(p.swap),magic=int(p.magic))
                    for p in positions if p.symbol in SYMBOLS
                ])


def feed_worker(channel,stop):
    import MetaTrader5 as mt5
    connected=False
    scalp=ScalpFeed()
    try:
        while not stop.is_set():
            try:
                if not connected:
                    from terminal_guard import attach
                    connected=attach(mt5)
                    if not connected:
                        raise RuntimeError('Live reader could not connect to MT5.')
                report=sample_market(mt5)
                try:
                    report['scalp']=scalp.update(mt5,report)
                    after=mt5.account_info()
                    if not after or (int(after.login),after.server)!=(report['account'],report['server']):
                        raise RuntimeError('MT5 account changed during signal analysis.')
                except Exception as exc:
                    report['scalp']={'status':str(exc),'signals':{}}
            except Exception as exc:
                report={'error':str(exc),'sampled_at':time.time()}
                if connected:
                    mt5.shutdown()
                    connected=False
            # Keep one most recent sample; a slow phone never builds a backlog.
            try:
                channel.put_nowait(report)
            except queue.Full:
                try:channel.get_nowait()
                except queue.Empty:pass
                try:channel.put_nowait(report)
                except queue.Full:pass
            stop.wait(.5 if connected else 2)
    finally:
        if connected:mt5.shutdown()


class LiveFeed:
    def __init__(self):
        context=multiprocessing.get_context('spawn')
        self.channel=context.Queue(maxsize=1)
        self.stop=context.Event()
        self.process=context.Process(target=feed_worker,args=(self.channel,self.stop),daemon=True)
        self.lock=threading.Lock()
        self.report={'error':'Waiting for live MT5 quotes.'}

    def start(self):
        self.process.start()

    def read(self):
        with self.lock:
            try:
                while True:self.report=self.channel.get_nowait()
            except queue.Empty:
                pass
            now=time.time()
            report=self.report
            if getattr(self.process,'exitcode',None) is not None and not self.stop.is_set():
                report={'error':'Live reader stopped. Restart Aurum and check the Windows command window.'}
            return {**report,'server_time':now,
                    'stale':now-self.report.get('sampled_at',0)>3,
                    'reader_running':self.process.is_alive()}

    def close(self):
        self.stop.set()
        self.process.join(timeout=3)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(timeout=2)
        self.channel.close()
