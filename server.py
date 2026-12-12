"""Local MT5 worker and mobile admin dashboard. Run on the same Windows PC as MT5."""
from __future__ import annotations
import argparse
import sqlite3
import socket
import hmac
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from core import inspect,trade_candidate
from broker import MT5Broker,SUPPORTED_SYMBOLS
from strategies import StrategyBook
from strategy_comparison import build_comparison
from analyzer import Candle, analyze
from gold_trial import observe
from compression_trial import compressed, observe_compression
from code_updates import update_code
from training import train_hourly,closed_rates
from account_trades import trade_snapshot
from live_feed import LiveFeed
from execution import choose_pattern,run_pattern
from market_clock import read_candle_clock
from trade_feedback import entry_feedback,sync_feedback
from outcome_model import MIN_TARGET_PROBABILITY
from intraday_scalp import STRATEGIES as SCALP_STRATEGIES, SWEEP
from scalp import HOLD as SCALP_HOLD
from scalp_orders import MAGIC as SCALP_MAGIC, COMMENT as SCALP_COMMENT, run_order as run_scalp_order

VERSION='0.34.0'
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
snapshot={'version':VERSION,'connection':'starting','last_error':None,'model':{},'reading':None,'last_action':None,
          'background':os.environ.get('AURUM_BACKGROUND')=='1'}
broker=None
member_lease={}
scalp_control={}
scalp_order_status='Scalp broker orders are disarmed.'

def paired_controls(account):
    if (account and member_lease.get('account')==f"{account['server']}:{account['account']}"
            and member_lease.get('expires',0)>time.monotonic()):
        return member_lease
    return {}
live_feed=None
prospective_observer=None
prospective_sent={}
prospective_coverage_sent={}
uno_process=None
market_reports={}
account_trades={'error':'Waiting for MT5 account trades.'}
update_lock=threading.Lock()
restart_required=False
training_status={'status':'queued','message':'Expanded training will start when MT5 connects.','results':{}}
pattern_logs={}
TOKEN=os.environ.get('AURUM_ADMIN_TOKEN','')
if not TOKEN and (DATA/'admin_token.txt').exists():
    TOKEN=(DATA/'admin_token.txt').read_text().strip()

def scalp_access():
    account = snapshot.get('account') or {}
    if snapshot.get('connection') != 'connected' or not account.get('connected'):
        return dict(account=None, premium=False, enabled=False)
    key = f"{account['server']}:{account['account']}"
    paired=paired_controls(account)
    if paired:
        return dict(account=key,premium=paired['premium'],enabled=paired['scalp'],managed=True,
                    status=('Scalp enabled. Watching for paper signals.' if paired['scalp'] else
                            'Enable Aurum Scalp under My bots in the member portal and save.' if paired['premium'] else
                            'Connector online. The paired membership needs active Premium.'))
    try:
        members = json.loads((DATA/'premium-accounts.json').read_text(encoding='utf8'))
    except (OSError, ValueError):
        members = []
    premium = isinstance(members, list) and key in members
    try:
        selected = json.loads((DATA/'scalp-preferences.json').read_text(encoding='utf8'))
    except FileNotFoundError:
        selected = {}
    enabled = premium and selected.get(key) is True
    if premium:
        return dict(account=key, premium=True, enabled=enabled)
    try:
        connector = json.loads((DATA/'member-connector.json').read_text(encoding='utf8'))
    except FileNotFoundError:
        status = 'This Aurum installation has no paired member connector. Create a pairing code in the member portal.'
    except (OSError, ValueError):
        status = 'The member connector configuration could not be read. Check the connector window.'
    else:
        if not isinstance(connector,dict) or connector.get('terminal')!=key:
            status = 'The member connector is paired to a different MT5 account.'
        elif state.get('armed'):
            status = 'Local bot is armed. Click Disarm bot in Overview, then start the member connector.'
        elif state.get('live'):
            status = 'Live orders are still enabled. Click Disarm bot again or turn off Send orders to the connected MT5 account.'
        elif state.get('member_permit')!=key:
            status = 'Member control is paused. Run Start-Member-Connector.cmd on the paired Windows PC.'
        else:
            status = 'Paired, waiting for Premium sync. Keep the member portal and connector running and check the connector window.'
    return dict(account=key, premium=False, enabled=False, status=status)


def write_state(values=None):
    temp=STATE_FILE.with_suffix('.tmp')
    temp.write_text(json.dumps(state if values is None else values,indent=2))
    os.replace(temp,STATE_FILE)

def scalp_execution():
    account=snapshot.get('account') or {}
    connected=snapshot.get('connection')=='connected' and bool(account.get('connected'))
    blocked=None
    if not connected:
        blocked='Connect MT5 to enable Scalp orders.'
    elif not account.get('order_mode'):
        blocked='Sign into an MT5 demo or live account.'
    elif not account.get('trade_allowed'):
        blocked='Enable Algo Trading in MT5 and sign in with trading permission.'
    elif training_status['status'] in ('queued','running'):
        blocked='Wait for training to finish.'
    elif restart_required or update_lock.locked():
        blocked='Wait for the update to finish or restart Aurum after an update.'
    return dict(mode=scalp_control.get('mode'),strategy=scalp_control.get('strategy'),
                pause_weak=scalp_control.get('pause_weak'),
                account_mode=account.get('order_mode'),
                account=f"{account['server']}:{account['account']}" if connected else None,
                main_active=state['armed'] or state['live'], ready=blocked is None,
                status=blocked or scalp_order_status)


def disarm_scalp(message='Scalp broker orders are disarmed.'):
    global scalp_order_status
    scalp_control.clear()
    scalp_order_status=message


def process_scalp(adapter,status):
    global scalp_order_status
    account=status['account'],status['server']
    mode=status.get('order_mode')
    if scalp_control and (scalp_control['account']!=account or scalp_control['mode']!=mode
                          or not status['trade_allowed'] or restart_required
                          or training_status['status'] in ('queued','running')):
        disarm_scalp('Scalp disarmed after the account, permissions or bot status changed.')
    if mode in ('demo','live') and status['trade_allowed']:
        try:
            for result in adapter.close_timed(SCALP_MAGIC,account,SCALP_COMMENT,60,SCALP_HOLD,mode):
                log('exit',{'engine':'scalp','symbol':'XAUUSDm','mode':mode,**result})
            pattern_logs.pop('scalp-exit',None)
        except Exception as exc:
            scalp_order_status=f'Scalp order processing paused while checking timed exits: {exc}'
            if pattern_logs.get('scalp-exit')!=str(exc):
                log('blocked',{'engine':'scalp','symbol':'XAUUSDm','reason':str(exc)})
                pattern_logs['scalp-exit']=str(exc)
            return
    if not scalp_control:
        return
    result=run_scalp_order(adapter,status,scalp_control,live_feed.read() if live_feed else {},
                           state,DATA/'scalp-orders.sqlite',log)
    if result is not None:
        scalp_order_status=result


def log(kind,detail):
    record={'time':int(time.time()),'kind':kind,'detail':detail}
    with LOG_FILE.open('a',encoding='utf8') as f:f.write(json.dumps(record,default=str)+'\n')
    snapshot['last_action']=record
    if kind=='order' and prospective_observer is not None:
        try:prospective_observer.submit('fill',dict(detail))
        except Exception:pass

def run_update(pull=False):
    global restart_required
    if not update_lock.acquire(blocking=False):
        raise ValueError('A GitHub check or pull is already in progress.')
    try:
        with lock:
            if restart_required:
                return {'message':'Code was updated. Restart Aurum to load it.'}
            if pull and (state['armed'] or scalp_control):
                raise ValueError('Disarm Main and Scalp before pulling code.')
            if pull and training_status['status'] in ('queued','running'):
                raise ValueError('Wait for training to finish before pulling code.')
        result=update_code(ROOT,pull)
        if 'to' in result:
            with lock:
                restart_required=True
                log('update',{'from':result['from'],'to':result['to']})
        return result
    finally:
        update_lock.release()

def refresh_market_reports(mt5, force=False):
    def load_candles(symbol, frame, requested, point):
        rates = closed_rates(mt5,symbol,frame,requested)
        return [Candle(int(r['time']), float(r['open']), float(r['high']),
                       float(r['low']), float(r['close']), float(r['spread'])*point)
                for r in sorted(rates, key=lambda row: row['time'])]

    for symbol in SUPPORTED_SYMBOLS:
        try:
            report_account=mt5.account_info()
            if not report_account:
                raise RuntimeError('MT5 account is unavailable.')
            info = mt5.symbol_info(symbol)
            if not info or not info.point or not mt5.symbol_select(symbol, True):
                raise RuntimeError(f'{symbol} is unavailable on this account.')
            clock=read_candle_clock(mt5,symbol)
            last=clock['closed_open']
            previous = market_reports.get(symbol, {})
            rebuilt=False
            if (not force and previous.get('last') == last
                    and previous.get('account')==report_account.login and previous.get('server')==report_account.server):
                report = previous.copy()
            else:
                candles = load_candles(symbol, mt5.TIMEFRAME_M15, 175392, info.point)
                hourly = load_candles(symbol, mt5.TIMEFRAME_H1, 43848, info.point)
                four_hourly = load_candles(symbol, mt5.TIMEFRAME_H4, 11040, info.point)
                report = analyze(candles, hourly, four_hourly,symbol=symbol)
                report['broker_history_coverage']={
                    'terminal_maxbars':getattr(mt5.terminal_info(),'maxbars',None),
                    'requested_m15':175392,'loaded_m15':len(candles),
                    'analyzed_m15':report['candles'],
                    'loaded_m15_first':candles[0].time if candles else None,
                    'loaded_h1':len(hourly),'loaded_h4':len(four_hourly)}
                report.update(account=int(report_account.login),server=report_account.server)
                report['built_at'] = time.time()
                rebuilt=True
            after=mt5.account_info()
            if not after or (after.login,after.server)!=(report_account.login,report_account.server):
                raise RuntimeError('MT5 account changed during candle analysis.')
            report['timing']=read_candle_clock(mt5,symbol,report['last'])
            # Nonblocking handoff to an independent read-only observer.
            try:
                key=(int(after.login),after.server,report['last'])
                age=time.time()-(report['last']+900)
                if prospective_observer is not None and prospective_sent.get(symbol)!=key:
                    message=dict(account=key[0],server=key[1],bar=key[2],symbol=symbol)
                    if report['timing']['ready'] and 0<=age<=120 and report.get('prospective_candidates'):
                        if prospective_observer.submit('decision',dict(message,setups=report['prospective_candidates'])):
                            prospective_sent[symbol]=key
                    elif (120<age<900 and report['timing']['closed_open']==report['last']
                          and prospective_coverage_sent.get(symbol)!=key):
                        # A current candle was seen too late. Record coverage only; never reconstruct an entry.
                        message['status']='analysis or timing late: '+report['timing']['code']
                        if prospective_observer.submit('coverage',message):
                            prospective_coverage_sent[symbol]=key
            except Exception:pass
            if rebuilt and symbol=='XAUUSDm' and getattr(after,'trade_mode',None)==getattr(mt5,'ACCOUNT_TRADE_MODE_DEMO',0):
                try:
                    report['gold_trial']=observe(DATA/'gold-forward.sqlite',int(after.login),after.server,candles,
                        report.get('gold_opportunity'),report['timing']['ready'])
                except (OSError,sqlite3.Error) as exc:
                    report['gold_trial']={'error':str(exc)}
            if symbol=='XAUUSDm':
                mode = getattr(after,'trade_mode',None)
                ready = report['timing']['ready']
                recovered = ready and (not previous.get('timing',{}).get('ready')
                                       or previous.get('compression_trial',{}).get('retry'))
                if mode != getattr(mt5,'ACCOUNT_TRADE_MODE_DEMO',0):
                    if mode == getattr(mt5,'ACCOUNT_TRADE_MODE_REAL',2):
                        status = 'MT5 is connected to a real account. Switch to your Exness demo account to start the paper trial.'
                    elif mode == getattr(mt5,'ACCOUNT_TRADE_MODE_CONTEST',1):
                        status = 'MT5 is connected to a contest account. Switch to your Exness demo account to start the paper trial.'
                    else:
                        status = 'MT5 is connected. Aurum is waiting for MT5 to confirm the account type.'
                    report['compression_trial'] = {'status': status}
                elif rebuilt or recovered:
                    try:
                        trial_candles = candles if rebuilt else load_candles(symbol, mt5.TIMEFRAME_M15, 128, info.point)
                        if not trial_candles or trial_candles[-1].time != report['last']:
                            report['compression_trial'] = {'status': 'Demo connected. Synchronizing the latest gold candle.',
                                                           'retry': True}
                        else:
                            opportunity = report.get('gold_opportunity')
                            plan = opportunity['plan'] if opportunity and compressed(trial_candles[-21:-1]) else None
                            report['compression_trial'] = observe_compression(
                                DATA/'gold-compression.sqlite', int(after.login), after.server, trial_candles,
                                plan, ready, int(time.time()))
                    except (OSError,sqlite3.Error) as exc:
                        report['compression_trial'] = {'status': f'Demo connected. Paper trial storage error: {exc}'}
                trial = report.get('compression_trial')
                if not ready and (not trial or trial.get('status')=='Waiting for a fresh Exness demo gold candle.'):
                    report['compression_trial'] = {'status': 'Demo connected. '+report['timing']['reason']}
            if symbol=='XAUUSDm' and 'gold_trial' not in report:
                report['gold_trial_status']='Connect Windows MT5 to an Exness demo account to run this paper trial.'
            if rebuilt:
                folder=DATA/'training'
                folder.mkdir(exist_ok=True)
                saved=folder/(symbol+'-outcomes.json')
                temporary=saved.with_suffix('.tmp')
                temporary.write_text(json.dumps(report,indent=2),encoding='utf8')
                os.replace(temporary,saved)
            tick = mt5.symbol_info_tick(symbol)
            report['quote'] = dict(time=int(tick.time), bid=float(tick.bid), ask=float(tick.ask)) if tick else None
        except Exception as exc:
            report = {'error': str(exc)}
        with lock:
            market_reports[symbol] = report

def run_training(mt5):
    with lock:
        if training_status['status']!='queued':
            return
        training_status.update(status='running',message='Loading Exness history.',results={})
    failures=[]
    for symbol in SUPPORTED_SYMBOLS:
        with lock:
            training_status['message']=f'Training {symbol} on available H1 history.'
        try:
            report=train_hourly(mt5,symbol,DATA/'training')
        except Exception as exc:
            report={'error':str(exc)}
            failures.append(symbol)
        with lock:
            training_status['results'][symbol]=report
    with lock:
        training_status['message']='Rebuilding M15 models with H1 and H4 context.'
    refresh_market_reports(mt5,force=True)
    with lock:
        for symbol, report in market_reports.items():
            training_status['results'][symbol]['analyzer']={
                key:report.get(key) for key in ('error','candles','first','last','model')
            }
            training_status['results'][symbol]['analyzer']['outcomes']=[
                {'name':s['name'], 'model':s['outcome_model'], 'holdout':s['holdout']}
                for s in report.get('strategies',[])
            ]
            if report.get('error') and symbol not in failures:
                failures.append(symbol)
        training_status.update(status='partial' if failures else 'completed',finished_at=time.time(),
                               message='Some training failed. Review each market below.' if failures
                               else 'Training completed using available Exness candles.')

def worker(symbol):
    global broker
    cached_key=None
    bars=[]
    model={}
    readings=[]
    account_poll=0
    while True:
        try:
            if broker is None:broker=MT5Broker(symbol)
            status=broker.status()
            if not status['connected']:
                raise RuntimeError('MT5 terminal is disconnected.')
            with lock:
                try:
                    process_scalp(broker.for_symbol('XAUUSDm'),status)
                except Exception as exc:
                    if scalp_control:
                        disarm_scalp(f'Scalp disarmed: {exc}')
            if time.monotonic()-account_poll>10:
                refresh_account_trades(broker.mt5)
                account_poll=time.monotonic()
            run_training(broker.mt5)
            status=broker.status()
            if not status['connected']:raise RuntimeError('MT5 disconnected during training.')
            recent=broker.mt5.copy_rates_from_pos(symbol,broker.mt5.TIMEFRAME_H1,1,1)
            key=(status['account'],status['server'],int(recent[0]['time']) if recent is not None and len(recent) else None)
            if key!=cached_key:
                bars=broker.bars()
                readings,model=inspect(bars)
                cached_key=key
            latest=readings[-1] if readings else None
            with lock:
                strategy=strategy_book.active()
                allowed,reason=trade_candidate(latest,bars,strategy['rules'])
                confidence_floor=strategy['rules']['min_confidence']
                if allowed:
                    evidence=entry_feedback(snapshot.get('feedback'),(status['account'],status['server']),
                        strategy['id'],symbol,latest.event,int(latest.direction==-1))
                    confidence_floor+=evidence.get('penalty',0.)
                    confidence=latest.probability if latest.direction==1 else 1-latest.probability
                    if confidence+1e-12<confidence_floor:
                        allowed,reason=False,f'Closed-trade results raised the required directional confidence to {confidence_floor:.1%}.'
                current=latest if latest and bars and latest.time==bars[-1].time else None
                decision=dict(symbol=symbol,bar=bars[-1].time if bars else None,
                              strategy_id=strategy['id'],strategy_name=strategy['name'],
                              reason=reason,allowed=allowed,setup=vars(current) if current else None,
                              threshold=confidence_floor,account=status['account'],server=status['server'])
                snapshot.update(connection='connected',last_error=None,account=status,
                                bars=len(bars),last_close=bars[-1].close if bars else None,
                                last_bar=bars[-1].time if bars else None,model=model,
                                reading=vars(current) if current else None,decision=decision,
                                execution_engine=strategy['rules'].get('engine','h1'),
                                execution_symbols=(strategy['rules'].get('symbols',list(SUPPORTED_SYMBOLS))
                                    if strategy['rules'].get('engine')=='patterns' else [symbol]))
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
                elif strategy['rules'].get('engine','h1')=='h1' and bars and state['last_bar']!=bars[-1].time:
                    # Commit the evaluated bar before any broker action to avoid duplicate orders after a crash.
                    state['last_bar']=bars[-1].time
                    write_state()
                    if (state['armed'] or (not state['live'] and paired_controls(status).get('main'))) and allowed:
                        try:
                            result=broker.execute(latest.direction,latest.atr,state['risk_percent'],
                               state['daily_limit'],state['max_lots'],state['magic'],dry_run=not state['live'],
                               rules=strategy['rules'],expected_account=(status['account'],status['server']))
                            log('order',{**decision,**result})
                        except Exception as exc:
                            log('blocked',{**decision,'broker_reason':str(exc)})
                    else:
                        log('decision',{**decision,'armed':state['armed']})
            refresh_market_reports(broker.mt5)
            with lock:
                strategy=strategy_book.active()
                account=(status['account'],status['server'])
                if state['armed'] and state['live']:
                    for market in SUPPORTED_SYMBOLS:
                        try:
                            for result in broker.for_symbol(market).close_expired_patterns(state['magic'],account):
                                log('exit',{'symbol':market,'engine':'patterns',**result})
                        except Exception as exc:
                            if pattern_logs.get('exit-'+market)!=str(exc):
                                log('blocked',{'symbol':market,'reason':str(exc),'engine':'patterns'})
                                pattern_logs['exit-'+market]=str(exc)
                if strategy['rules'].get('engine','h1')=='patterns':
                    current_status=broker.status()
                    if (current_status['account'],current_status['server'])!=account or not current_status['connected']:
                        raise RuntimeError('MT5 account changed during signal analysis.')
                    decisions=[]
                    for market in strategy['rules'].get('symbols',list(SUPPORTED_SYMBOLS)):
                        try:
                            adapter=broker.for_symbol(market)
                            execution_settings=state
                            if not state['armed'] and not state['live'] and paired_controls(current_status).get('main'):
                                state.setdefault('pattern_attempts',{})
                                execution_settings=dict(state,armed=True,live=False)
                            result=run_pattern(adapter,market_reports.get(market),account,strategy['rules'],
                                               execution_settings,write_state,
                                               lambda kind,detail:log(kind,{'strategy_id':strategy['id'],**detail}),
                                               feedback=snapshot.get('feedback'),revision=strategy['id'])
                            result['strategy_id']=strategy['id']
                            decisions.append(result)
                        except Exception as exc:
                            decisions.append({'symbol':market,'reason':str(exc),'blocked':True})
                    snapshot['pattern_decisions']=decisions
                    snapshot['execution_bar']=max((d.get('bar') or 0 for d in decisions),default=0)
                    snapshot['decision']={'reason':' · '.join(d['symbol']+': '+d['reason'] for d in decisions)}
                    for decision in decisions:
                        signature=(decision.get('bar'),decision['reason'],state['armed'],strategy['id'])
                        if pattern_logs.get(decision['symbol'])!=signature:
                            log('pattern_decision',decision)
                            pattern_logs[decision['symbol']]=signature
        except Exception as exc:
            with lock:
                if scalp_control:
                    disarm_scalp('Scalp disarmed after the MT5 connection failed.')
                if state['armed'] or state['live']:
                    state['armed']=False
                    state['live']=False
                    write_state()
                snapshot.update(connection='error',last_error=str(exc),account=None,decision=None,reading=None)
                snapshot.pop('feedback',None)
                if training_status['status']=='running':
                    training_status.update(status='failed',message=str(exc))
                market_reports.clear()
                cached_key=None
                account_trades.clear()
                account_trades['error']='MT5 is disconnected. Waiting for fresh account trades.'
            if broker is not None:
                try:broker.close()
                except Exception:pass
                broker=None
        time.sleep(1)

def m15_selection(report,symbol,active,account,feedback,now=None):
    rules=active.get('rules',{})
    if rules.get('engine')!='patterns' or symbol not in rules.get('symbols',SUPPORTED_SYMBOLS):
        return dict(setup=None,reason='The active strategy does not use M15 entries for this market.')
    if not account or not account.get('connected'):
        return dict(setup=None,reason='Waiting for the connected MT5 account.')
    if not report.get('timing'):
        return dict(setup=None,reason='Waiting for verified M15 candle timestamps.')
    chosen,reason=choose_pattern(report,(account['account'],account['server']),now,
                                 rules.get('include_retests',False),feedback,active['id'],symbol,rules.get('motif_guards',{}).get(symbol))
    return dict(setup=chosen['name'] if chosen else None,reason=reason)


def refresh_account_trades(mt5):
    global account_trades
    try:
        report=trade_snapshot(mt5,state['magic'],SCALP_MAGIC)
    except Exception as exc:
        report={'error':str(exc)}
    if 'account' in report:
        try:
            feedback=sync_feedback(mt5,LOG_FILE,report['account'],report['server'],report['currency'],int(time.time()))
        except Exception as exc:
            previous=snapshot.get('feedback') or {}
            same=(previous.get('account'),previous.get('server'))==(report['account'],report['server'])
            feedback={**(previous if same else {}),'account':report['account'],'server':report['server'],
                      'groups':previous.get('groups',[]) if same else [],'error':str(exc)}
        with lock:
            snapshot['feedback']=feedback
    with lock:
        account_trades=report

class Handler(BaseHTTPRequestHandler):
    def reply(self,status,payload):
        body=json.dumps(payload,default=str).encode()
        self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(body)))
        self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(body)
    def authorized(self):
        token=self.headers.get('X-Admin-Token','')
        return bool(TOKEN) and hmac.compare_digest(token.encode('utf8'),TOKEN.encode('utf8'))
    def json_body(self):
        lengths=self.headers.get_all('Content-Length') or []
        if self.headers.get('Transfer-Encoding') is not None or len(lengths)!=1:
            raise ValueError('Send one Content-Length and a JSON request body.')
        length=int(lengths[0])
        if not 0<length<=16384 or self.headers.get_content_type()!='application/json':
            raise ValueError('Send a JSON request body of at most 16 KB.')
        self.connection.settimeout(5)
        raw=self.rfile.read(length)
        if len(raw)!=length:
            raise ValueError('Incomplete request body.')
        body=json.loads(raw)
        if not isinstance(body,dict):
            raise ValueError('Send a JSON object.')
        return body
    def do_GET(self):
        path=urlparse(self.path).path
        assets={'/manifest.webmanifest':'application/manifest+json',
                '/service-worker.js':'text/javascript; charset=utf-8',
                '/icon-192.png':'image/png','/icon-512.png':'image/png'}
        if path in assets:
            body=(ROOT/path.lstrip('/')).read_bytes()
            self.send_response(200)
            self.send_header('Content-Type',assets[path])
            self.send_header('Cache-Control','no-store')
            self.send_header('Content-Length',str(len(body)))
            self.send_header('X-Content-Type-Options','nosniff')
            self.end_headers();self.wfile.write(body);return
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
        if path=='/api/scalp-research':
            report=ROOT/'research'/'scalp-gold.json'
            self.reply(200,json.loads(report.read_text(encoding='utf8')) if report.exists() else {})
            return
        if path=='/api/live':
            self.reply(200,{**live_feed.read(),'bot_magic':state['magic'],'scalp_magic':SCALP_MAGIC}
                       if live_feed else {'error':'Live reader is starting.'})
            return
        if path=='/api/updates':
            try:self.reply(200,run_update())
            except (ValueError,OSError) as exc:self.reply(400,{'error':str(exc)})
            return
        with lock:
            if path=='/api/status':
                self.reply(200,{'runtime':dict(snapshot,uno_paper=uno_paper_status(),scalp=scalp_access(),
                              scalp_execution=scalp_execution(),
                              member_paper_main=bool(paired_controls(snapshot.get('account')).get('main'))),'settings':state})
                return
            if path=='/api/training':self.reply(200,training_status);return
            if path=='/api/trades':self.reply(200,account_trades);return
            if path=='/api/analyzer':
                reports={}
                active=strategy_book.active() if strategy_book else {}
                for symbol,report in market_reports.items():
                    strategies=[]
                    for setup in report.get('strategies',[]):
                        side=int(setup['signal'].get('direction')==-1)
                        group=entry_feedback(snapshot.get('feedback'),(report.get('account'),report.get('server')),
                                             active.get('id'),symbol,setup['name'],side)
                        strategies.append(dict(setup,entry_floor=MIN_TARGET_PROBABILITY+group.get('penalty',0.)))
                    selection=m15_selection(report,symbol,active,snapshot.get('account'),snapshot.get('feedback'))
                    reports[symbol]=dict(report,strategies=strategies,selection=selection)
                    if prospective_observer is not None:
                        try:reports[symbol]['prospective']=prospective_observer.read(report.get('account'),report.get('server'),symbol)
                        except Exception:pass
                    if ((account_trades.get('account'),account_trades.get('server'))==
                            (report.get('account'),report.get('server')) and report.get('account') is not None):
                        deals=[d for d in account_trades.get('deals',[]) if d['symbol']==symbol]
                        reports[symbol]['recorded_deal_costs']={
                            'currency':account_trades.get('currency'),
                            'deals':len(deals),'history_from':account_trades.get('history_from'),
                            'commission':sum(d['commission'] for d in deals),
                            'fee':sum(d['fee'] for d in deals),'swap':sum(d['swap'] for d in deals),
                            'scope':'Latest up to 500 account execution deals across markets; not a per-trade rate.'}
                    if symbol=='BTCUSDm':
                        archive=DATA/'btc-research'/'report.json'
                        try:
                            reports[symbol]['external_btc_research']=json.loads(archive.read_text(encoding='utf8'))
                        except (OSError,ValueError):
                            reports[symbol]['external_btc_research']={'error':'No archive report yet. Run Research-BTC.cmd.'}
                self.reply(200,reports);return
            if path=='/api/comparison':
                self.reply(200,build_comparison(strategy_book,market_reports,ROOT));return
            if path=='/api/strategies':
                self.reply(200,strategy_book.snapshot());return
            if path=='/api/events':
                if LOG_FILE.exists():
                    lines=LOG_FILE.read_text(encoding='utf8').splitlines()[-100:]
                    self.reply(200,[json.loads(line) for line in reversed(lines)])
                else:self.reply(200,[])
                return
        self.reply(404,{'error':'Unknown route.'})
    def do_POST(self):
        global scalp_order_status
        if not self.authorized():self.reply(401,{'error':'Enter the admin token.'});return
        try:
            body=self.json_body()
            if self.path in ('/api/member-control','/api/member-permit'):
                if self.client_address[0] not in ('127.0.0.1','::1'):
                    self.reply(403,{'error':'Local connector required.'});return
                with lock:
                    account=snapshot.get('account') or {}
                    if (snapshot.get('connection')!='connected' or not account.get('connected')
                            or body.get('account')!=f"{account['server']}:{account['account']}"):
                        raise ValueError('MT5 account changed or disconnected.')
                    if state['armed'] or state['live'] or scalp_control:
                        member_lease.clear()
                        raise ValueError('Local execution controls take priority. Disarm locally to use member paper controls.')
                    if self.path=='/api/member-permit':
                        state['member_permit']=body['account']
                        write_state()
                        self.reply(200,{'ok':True});return
                    if state.get('member_permit')!=body['account']:
                        raise ValueError('Local control is paused. Resume the connector from the paired Windows terminal.')
                    if any(type(body.get(k)) is not bool for k in ('main','scalp','premium')):
                        raise ValueError('Invalid bot selection.')
                    if restart_required or training_status['status'] in ('queued','running'):
                        member_lease.clear()
                        raise ValueError('Waiting for local training or restart.')
                    member_lease.update(account=body['account'],premium=body['premium'],
                           main=body['premium'] and body['main'],scalp=body['premium'] and body['scalp'],
                           expires=time.monotonic()+45)
                    self.reply(200,{'main':member_lease['main'],'scalp':member_lease['scalp']})
                return
            if self.path=='/api/scalp-orders':
                with lock:
                    if body=={'mode':'off'}:
                        disarm_scalp()
                    else:
                        required={'mode','account','strategy','confirm'}
                        flags={'switch_main','pause_weak'}
                        if set(body)-flags!=required or any(type(body.get(k,False)) is not bool for k in flags):
                            raise ValueError('Choose an account mode and Scalp strategy.')
                        mode,strategy=body['mode'],body['strategy']
                        execution=scalp_execution()
                        if (mode not in ('demo','live') or mode!=execution['account_mode']
                                or body['account']!=execution['account'] or body['confirm']!=mode.upper()):
                            raise ValueError('Confirm the order mode for the connected MT5 account.')
                        if not isinstance(strategy,str) or strategy not in SCALP_STRATEGIES:
                            raise ValueError('Choose an available Scalp strategy.')
                        if strategy==SWEEP and mode!='demo':
                            raise ValueError('The one-hour sweep is available on demo accounts only.')
                        if not execution['ready']:
                            raise ValueError(execution['status'])
                        if execution['main_active'] and not body.get('switch_main'):
                            raise ValueError('Main is on. Refresh and confirm switching to Scalp.')
                        account=snapshot['account']
                        armed_at=int(time.time())//60*60+60
                        changes=dict(armed=False,live=False,member_permit=None)
                        write_state({**state,**changes})
                        state.update(changes)
                        member_lease.clear()
                        scalp_control.update(mode=mode,strategy=strategy,armed_at=armed_at,evaluated=None,
                                             pause_weak=body.get('pause_weak',False),
                                             account=(account['account'],account['server']))
                        scalp_order_status=f'Scalp armed for MT5 {mode} orders. Waiting for a new setup.'
                    log('scalp_settings',scalp_execution())
                    self.reply(200,scalp_execution())
                return
            if self.path=='/api/scalp':
                with lock:
                    access=scalp_access()
                    if access.get('managed'):
                        self.reply(409,{'error':'Change your Scalp selection in the member dashboard.'});return
                    if not access['premium']:
                        self.reply(403,{'error':'Premium access required.'})
                        return
                    if body.get('account')!=access['account'] or type(body.get('enabled')) is not bool:
                        raise ValueError('Refresh the connected account and try again.')
                    path=DATA/'scalp-preferences.json'
                    selected=json.loads(path.read_text(encoding='utf8')) if path.exists() else {}
                    selected[access['account']]=body['enabled']
                    temp=path.with_suffix('.tmp')
                    temp.write_text(json.dumps(selected),encoding='utf8')
                    os.replace(temp,path)
                    self.reply(200,scalp_access())
                return
            if self.path=='/api/training':
                with lock:
                    if update_lock.locked() or restart_required:
                        raise ValueError('Finish the code update and restart Aurum before training.')
                    if training_status['status'] in ('queued','running'):
                        raise ValueError('Training is already queued or running.')
                    state.update(armed=False,live=False)
                    disarm_scalp()
                    write_state()
                    training_status.update(status='queued',message='Training queued. Bot disarmed.')
                    self.reply(202,training_status)
                return
            if self.path=='/api/settings':
                if set(body)-{'armed','live','risk_percent','daily_limit','max_lots','appearance','switch_scalp'}:raise ValueError('Unknown setting.')
                switch_scalp=body.get('switch_scalp',False)
                if type(switch_scalp) is not bool or (switch_scalp and body!={'armed':True,'live':False,'switch_scalp':True}):
                    raise ValueError('Switching from Scalp starts Main in paper mode.')
                with lock:
                    changes={}
                    if scalp_control and (body.get('armed') or body.get('live')) and not switch_scalp:
                        raise ValueError('Disarm Scalp before enabling Main execution.')
                    if 'appearance' in body:
                        if body['appearance'] not in ('ambient','classic'):raise ValueError('Choose Ambient or Classic.')
                        changes['appearance']=body['appearance']
                    if body.get('armed') and training_status['status'] in ('queued','running'):
                        raise ValueError('Training is in progress. Review its results before starting the bot.')
                    if body.get('armed') and (update_lock.locked() or restart_required):
                        raise ValueError('Wait for the GitHub operation to finish. Restart Aurum if code was updated.')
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
                                    raise ValueError('Connect an MT5 account and load market history before arming.')
                                if (key=='live' or body.get('live',state['live'])) and not account.get('trade_allowed'):
                                    raise ValueError('Enable Algo Trading in MT5 and use a trade-enabled account before allowing live orders.')
                            changes[key]=body[key]
                    if changes.get('armed') is False:
                        if changes.get('live'):
                            raise ValueError('Disarm disables live orders. Enable live orders separately when ready.')
                        changes['live']=False
                    if 'armed' in changes or 'live' in changes:
                        changes['member_permit']=None
                    write_state({**state,**changes})
                    state.update(changes)
                    if 'member_permit' in changes:
                        member_lease.clear()
                    if switch_scalp:
                        disarm_scalp('Scalp disarmed. Main paper mode is on.')
                    log('settings',{k:v for k,v in changes.items() if k!='member_permit'})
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
                self.reply(200,run_update(pull=True))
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
    previously_armed=state['armed'] or state['live']
    state.update(armed=False,live=False)
    disarm_scalp()
    strategy_book=StrategyBook(market_dir/'strategies.json',name=f'{symbol} structure')
    if not state.get('pattern_execution_migrated'):
        if strategy_book.active()['rules'].get('engine')!='patterns':
            rules={**strategy_book.active()['rules'],'engine':'patterns','symbols':list(SUPPORTED_SYMBOLS)}
            strategy_book.create('M15 patterns · H1/H4 confirmation',rules)
        state['pattern_execution_migrated']=True
        write_state()
    elif previously_armed:
        write_state()
    snapshot['symbol']=symbol

def uno_paper_status():
    if uno_process is not None and uno_process.exitcode is not None:
        return {'message':'Paper monitor stopped. Restart Aurum to reconnect.'}
    try:
        data=json.loads((DATA/'uno-deeper-forward.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'message':'Waiting for the BTC paper monitor.'}
    if time.time()-data.get('heartbeat',0)>30:
        return {'message':'Waiting for a fresh BTC paper update.'}
    if not data.get('feed_ready', data.get('status','').startswith('Quotes, closed M15')):
        return {'message':data.get('status') or 'Waiting for MT5.'}
    opened=data.get('open',{}).get('deeper_close')
    if opened:
        return {'message':'Paper position open','entry':opened['entry']}
    pending=data.get('pending')
    if pending and time.time()<=pending['due']:
        return {'message':'Waiting for a deeper M15 close','low':pending['low'],
                'high':pending['high'],'due':pending['due']}
    last=data['decisions'][-1] if data.get('decisions') else {}
    if last.get('decision')=='Wait' and last.get('h1')!=last.get('h4'):
        return {'message':'Waiting for H1 and H4 to agree.'}
    return {'message':last.get('decision') if last.get('decision') not in (None,'Wait')
            else 'Watching for a confirmed M15 setup.'}


def run_uno_paper(stop):
    import uno_forward
    try:
        uno_forward.main(stop)
    finally:
        uno_forward.mt5.shutdown()


class AurumHTTPServer(ThreadingHTTPServer):
    """Prevent two Windows dashboard servers from sharing the same port."""
    def server_bind(self):
        if os.name == 'nt':
            self.allow_reuse_address = False
            self.allow_reuse_port = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main():
    global live_feed,uno_process,prospective_observer
    import multiprocessing
    multiprocessing.freeze_support()
    parser=argparse.ArgumentParser()
    parser.add_argument('--host',default='127.0.0.1',help='Bind to your private network address for phone access.')
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--symbol',default='XAUUSDm',choices=SUPPORTED_SYMBOLS,help='Exness market to run.')
    args=parser.parse_args()
    if len(TOKEN)<24:raise SystemExit('Set AURUM_ADMIN_TOKEN to a unique value of at least 24 characters.')
    with AurumHTTPServer((args.host,args.port),Handler) as http:
        load_market(args.symbol)
        live_feed=LiveFeed()
        context=multiprocessing.get_context('spawn')
        uno_stop=context.Event()
        uno_process=context.Process(target=run_uno_paper,args=(uno_stop,),daemon=True)
        live_feed.start()
        try:
            from prospective import Observer
            prospective_observer=Observer(DATA/'prospective-v1.sqlite',live_feed)
            prospective_observer.start()
        except Exception:
            prospective_observer=None
        try:
            uno_process.start()
            threading.Thread(target=worker,args=(args.symbol,),daemon=True).start()
            print(f'Aurum {VERSION} dashboard for {args.symbol} listening on http://{args.host}:{args.port}')
            http.serve_forever()
        finally:
            uno_stop.set()
            if uno_process.pid is not None:
                uno_process.join(timeout=5)
                if uno_process.is_alive():
                    uno_process.terminate()
                    uno_process.join(timeout=2)
            if prospective_observer is not None:prospective_observer.close()
            live_feed.close()
if __name__=='__main__':main()
