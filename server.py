"""Local MT5 worker and mobile admin dashboard. Run on the same Windows PC as MT5."""
from __future__ import annotations
import argparse
import hmac
import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from core import inspect,trade_candidate
from broker import MT5Broker,SUPPORTED_SYMBOLS
from strategies import StrategyBook
from analyzer import Candle, analyze

VERSION='0.5.0'
ROOT=Path(__file__).resolve().parent
DATA=ROOT/'private'
DATA.mkdir(exist_ok=True)
STATE_FILE=DATA/'state.json'
LOG_FILE=DATA/'events.jsonl'
DEFAULT={'armed':False,'live':False,'risk_percent':0.25,'daily_limit':1.0,
         'max_lots':1.0,'magic':526041,'last_bar':None,'last_account':None}
lock=threading.RLock()
state=DEFAULT.copy()
strategy_book=None
snapshot={'version':VERSION,'connection':'starting','last_error':None,'model':{},'reading':None,'last_action':None}
broker=None
market_reports={}
TOKEN=os.environ.get('AURUM_ADMIN_TOKEN','')
if not TOKEN and (DATA/'admin_token.txt').exists():
    TOKEN=(DATA/'admin_token.txt').read_text().strip()

def write_state():
    temp=STATE_FILE.with_suffix('.tmp')
    temp.write_text(json.dumps(state,indent=2))
    os.replace(temp,STATE_FILE)

def log(kind,detail):
    record={'time':int(time.time()),'kind':kind,'detail':detail}
    with LOG_FILE.open('a',encoding='utf8') as f:f.write(json.dumps(record,default=str)+'\n')
    snapshot['last_action']=record

def refresh_market_reports(mt5):
    terminal = mt5.terminal_info()
    max_bars = int(getattr(terminal, 'maxbars', 5000))

    def load_candles(symbol, frame, requested, point):
        count = min(requested, max(1, max_bars-1))
        rates = mt5.copy_rates_from_pos(symbol, frame, 1, count)
        if rates is None and count > 5000:
            rates = mt5.copy_rates_from_pos(symbol, frame, 1, 5000)
        if rates is None:
            raise RuntimeError(f'MT5 history is unavailable for {symbol}.')
        return [Candle(int(r['time']), float(r['open']), float(r['high']),
                       float(r['low']), float(r['close']), float(r['spread'])*point)
                for r in sorted(rates, key=lambda row: row['time'])]

    for symbol in SUPPORTED_SYMBOLS:
        try:
            info = mt5.symbol_info(symbol)
            if not info or not info.point or not mt5.symbol_select(symbol, True):
                raise RuntimeError(f'{symbol} is unavailable on this account.')
            recent = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M15, 1, 1)
            if recent is None or not len(recent):
                raise RuntimeError(f'Waiting for {symbol} M15 history from MT5.')
            last = int(recent[0]['time'])
            previous = market_reports.get(symbol, {})
            if previous.get('last') == last and time.time()-previous['built_at'] < 900:
                report = previous.copy()
            else:
                candles = load_candles(symbol, mt5.TIMEFRAME_M15, 175392, info.point)
                hourly = load_candles(symbol, mt5.TIMEFRAME_H1, 43848, info.point)
                four_hourly = load_candles(symbol, mt5.TIMEFRAME_H4, 11040, info.point)
                report = analyze(candles, hourly, four_hourly)
                report['built_at'] = time.time()
            tick = mt5.symbol_info_tick(symbol)
            report['quote'] = dict(time=int(tick.time), bid=float(tick.bid), ask=float(tick.ask)) if tick else None
        except Exception as exc:
            report = {'error': str(exc)}
        with lock:
            market_reports[symbol] = report

def worker(symbol):
    global broker
    while True:
        try:
            if broker is None:broker=MT5Broker(symbol)
            status=broker.status()
            if not status['connected']:
                raise RuntimeError('MT5 terminal is disconnected.')
            bars=broker.bars()
            readings,model=inspect(bars)
            latest=readings[-1] if readings else None
            with lock:
                strategy=strategy_book.active()
                allowed,reason=trade_candidate(latest,bars,strategy['rules'])
                current=latest if latest and bars and latest.time==bars[-1].time else None
                decision=dict(symbol=symbol,bar=bars[-1].time if bars else None,
                              strategy_id=strategy['id'],strategy_name=strategy['name'],
                              reason=reason,allowed=allowed,setup=vars(current) if current else None,
                              threshold=strategy['rules']['min_confidence'])
                snapshot.update(connection='connected',last_error=None,account=status,
                                bars=len(bars),last_close=bars[-1].close if bars else None,
                                last_bar=bars[-1].time if bars else None,model=model,
                                reading=vars(current) if current else None,decision=decision)
                if state['live'] and not status['trade_allowed']:
                    state['armed']=False
                    state['live']=False
                    write_state()
                    log('blocked','MT5 live trading permission was removed. Bot disarmed.')
                account_id=f"{status['server']}:{status['account']}:{status['symbol']}"
                if state['last_account']!=account_id:
                    state['armed']=False
                    state['live']=False
                    state['last_account']=account_id
                    state['last_bar']=bars[-1].time if bars else None
                    write_state()
                    log('account','Account detected or changed. Bot disarmed.')
                elif bars and state['last_bar']!=bars[-1].time:
                    # Commit the evaluated bar before any broker action to avoid duplicate orders after a crash.
                    state['last_bar']=bars[-1].time
                    write_state()
                    if state['armed'] and allowed:
                        try:
                            result=broker.execute(latest.direction,latest.atr,state['risk_percent'],
                               state['daily_limit'],state['max_lots'],state['magic'],dry_run=not state['live'],
                               rules=strategy['rules'])
                            log('order',{**decision,**result})
                        except Exception as exc:
                            log('blocked',{**decision,'broker_reason':str(exc)})
                    else:
                        log('decision',{**decision,'armed':state['armed']})
            refresh_market_reports(broker.mt5)
        except Exception as exc:
            with lock:
                if state['armed'] or state['live']:
                    state['armed']=False
                    state['live']=False
                    write_state()
                snapshot.update(connection='error',last_error=str(exc),account=None,decision=None,reading=None)
                market_reports.clear()
            if broker is not None:
                try:broker.close()
                except Exception:pass
                broker=None
        time.sleep(15)

class Handler(BaseHTTPRequestHandler):
    def reply(self,status,payload):
        body=json.dumps(payload,default=str).encode()
        self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(body)))
        self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(body)
    def authorized(self):
        return TOKEN and hmac.compare_digest(self.headers.get('X-Admin-Token',''),TOKEN)
    def json_body(self):
        length=int(self.headers.get('Content-Length','0'))
        if length>16384:raise ValueError('Request too large.')
        return json.loads(self.rfile.read(length))
    def do_GET(self):
        path=urlparse(self.path).path
        if path=='/dashboard.js':
            body=(ROOT/'dashboard.js').read_bytes()
            self.send_response(200);self.send_header('Content-Type','text/javascript; charset=utf-8')
            self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(body)))
            self.end_headers();self.wfile.write(body);return
        if path=='/':
            body=(ROOT/'dashboard.html').read_bytes()
            self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8')
            self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(body)))
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'")
            self.end_headers();self.wfile.write(body);return
        if not self.authorized():self.reply(401,{'error':'Enter the admin token.'});return
        with lock:
            if path=='/api/status':self.reply(200,{'runtime':snapshot,'settings':state});return
            if path=='/api/analyzer':self.reply(200,market_reports);return
            if path=='/api/strategies':
                self.reply(200,strategy_book.snapshot());return
            if path=='/api/events':
                if LOG_FILE.exists():
                    lines=LOG_FILE.read_text(encoding='utf8').splitlines()[-100:]
                    self.reply(200,[json.loads(line) for line in reversed(lines)])
                else:self.reply(200,[])
                return
            if path=='/api/updates':
                try:
                    remote=subprocess.run(['git','remote','get-url','origin'],cwd=ROOT,capture_output=True,text=True,timeout=5)
                    self.reply(200,{'version':VERSION,'configured':remote.returncode==0})
                except (FileNotFoundError,subprocess.TimeoutExpired):
                    self.reply(200,{'version':VERSION,'configured':False})
                return
        self.reply(404,{'error':'Unknown route.'})
    def do_POST(self):
        if not self.authorized():self.reply(401,{'error':'Enter the admin token.'});return
        try:
            body=self.json_body()
            if self.path=='/api/settings':
                if set(body)-{'armed','live','risk_percent','daily_limit','max_lots'}:raise ValueError('Unknown setting.')
                with lock:
                    changes={}
                    for key in ('risk_percent','daily_limit','max_lots'):
                        if key in body:
                            value=float(body[key])
                            limit=1 if key!='max_lots' else 100
                            if not 0<value<=limit:raise ValueError(key+' must be greater than zero and at most '+str(limit)+'.')
                            changes[key]=value
                    for key in ('armed','live'):
                        if key in body:
                            if not isinstance(body[key],bool):raise ValueError('Expected true or false.')
                            if body[key] and key in ('armed','live'):
                                account=snapshot.get('account') or {}
                                if snapshot['connection']!='connected' or not account.get('connected') or not snapshot.get('bars'):
                                    raise ValueError('Connect an MT5 account and load gold history before starting paper mode.')
                                if (key=='live' or changes.get('live',state['live'])) and not account.get('trade_allowed'):
                                    raise ValueError('Enable Algo Trading in MT5 and use a trade-enabled account before allowing live orders.')
                            changes[key]=body[key]
                    state.update(changes)
                    write_state();log('settings',{k:state[k] for k in body})
                    self.reply(200,{'settings':state})
                return
            if self.path=='/api/strategies':
                with lock:
                    state['armed']=False
                    state['live']=False
                    write_state()
                    revision=strategy_book.create(body.get('name'),body.get('rules'))
                    log('strategy',{'action':'created and activated','id':revision['id'],'name':revision['name']})
                    self.reply(200,strategy_book.snapshot())
                return
            if self.path=='/api/strategies/rollback':
                with lock:
                    state['armed']=False
                    state['live']=False
                    write_state()
                    revision=strategy_book.rollback()
                    log('strategy',{'action':'rolled back','id':revision['id'],'name':revision['name']})
                    self.reply(200,strategy_book.snapshot())
                return
            if self.path=='/api/strategies/activate':
                with lock:
                    state['armed']=False
                    state['live']=False
                    write_state()
                    revision=strategy_book.activate(body.get('id'))
                    log('strategy',{'action':'activated','id':revision['id'],'name':revision['name']})
                    self.reply(200,strategy_book.snapshot())
                return
            if self.path=='/api/updates':
                with lock:
                    if state['armed']:raise ValueError('Disarm before updating.')
                remote=subprocess.run(['git','remote','get-url','origin'],cwd=ROOT,capture_output=True,text=True,timeout=5)
                if remote.returncode:raise ValueError('Add a Git origin to this source directory first.')
                subprocess.run(['git','fetch','origin'],cwd=ROOT,check=True,timeout=90)
                old=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
                branch=subprocess.check_output(['git','branch','--show-current'],cwd=ROOT,text=True).strip()
                if not branch:raise ValueError('Check out a branch before updating.')
                target=subprocess.check_output(['git','rev-parse','origin/'+branch],cwd=ROOT,text=True).strip()
                if old==target:self.reply(200,{'message':'Already current.','version':VERSION});return
                # Only a clean fast-forward is accepted. Private state lives outside tracked source.
                dirty=subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=ROOT,text=True).strip()
                if dirty:raise ValueError('Source has local edits. Review them before updating.')
                subprocess.run(['git','merge','--ff-only',target],cwd=ROOT,check=True,timeout=30)
                log('update',{'from':old,'to':target})
                self.reply(200,{'message':'Update downloaded. Restart the bot to load the new code.','from':old,'to':target})
                return
            self.reply(404,{'error':'Unknown route.'})
        except Exception as exc:self.reply(400,{'error':str(exc)})
    def log_message(self,*args):pass

def load_market(symbol):
    global STATE_FILE,LOG_FILE,strategy_book,state
    market_dir=DATA if symbol=='XAUUSDm' else DATA/symbol
    market_dir.mkdir(exist_ok=True)
    STATE_FILE=market_dir/'state.json'
    LOG_FILE=market_dir/'events.jsonl'
    state=DEFAULT|json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else DEFAULT.copy()
    state.update(armed=False,live=False)
    strategy_book=StrategyBook(market_dir/'strategies.json',name=f'{symbol} structure')
    snapshot['symbol']=symbol

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--host',default='127.0.0.1',help='Bind to your private network address for phone access.')
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--symbol',default='XAUUSDm',choices=SUPPORTED_SYMBOLS,help='Exness market to run.')
    args=parser.parse_args()
    if len(TOKEN)<24:raise SystemExit('Set AURUM_ADMIN_TOKEN to a unique value of at least 24 characters.')
    with ThreadingHTTPServer((args.host,args.port),Handler) as http:
        load_market(args.symbol)
        threading.Thread(target=worker,args=(args.symbol,),daemon=True).start()
        print(f'Aurum {VERSION} dashboard for {args.symbol} listening on http://{args.host}:{args.port}')
        http.serve_forever()
if __name__=='__main__':main()
