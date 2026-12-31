"""Local MT5 worker and mobile admin dashboard. Run on the same Windows PC as MT5."""
from __future__ import annotations
from copy import copy
from broker import check_scalper
import argparse
import gzip
from functools import lru_cache
import mobile_controls
from performance_lab import brake_reason
from math import ceil, isfinite
import sqlite3
import socket
import hmac
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse,parse_qs
from uuid import uuid4
from core import inspect,trade_candidate
from broker import MT5Broker,SUPPORTED_SYMBOLS,TerminalOffline,DrawdownLimit,check_drawdown,fixed_usd,validate_fixed_usd,expected_trade_costs,usd_remaining,DEFAULT_EQUITY_DRAWDOWN_LIMIT,reserved_open_risk,paper_reserved_risk
from strategies import StrategyBook
from strategy_comparison import build_comparison
from analyzer import Candle, analyze
from gold_trial import observe
from compression_trial import compressed, observe_compression
from code_updates import update_code
from training import train_hourly,closed_rates,main_history_rates,main_history_has_older
from account_trades import trade_snapshot, label_live_positions
from live_feed import LiveFeed
from execution import choose_pattern,run_pattern,manage_paper_positions,record_paper_fill,risk_kwargs
from live_brain import candles_from_mt5, snapshot as brain_snapshot
from upgrade_defaults import NEWS_BLACKOUT_ENABLED, NEWS_FLATTEN
from market_clock import read_candle_clock
from trade_feedback import entry_feedback,sync_feedback
from outcome_model import MIN_TARGET_PROBABILITY,training_readiness

import demo_execution as demo
import instant_demo
import chart_studio
studio=chart_studio.Desk()
from instant_intelligence import SignalJournal, PriorityCycle
from instant_scalp import choose_candidate, PROFILES, Observer as InstantObserver
signal_journal=SignalJournal()
host_started_at=time.time()
adaptive_scalp=None
instant_demo_arm={}
instant_demo_status={'armed':False,'message':'Entries off.','open':0,'stop_reason':None,'stopped_at':None,'last_entry_wait':None,'last_entry_wait_at':None}
demo_arm={}
legacy_recovery={}
VERSION='0.32.10-account-preview'

def real_scalpers_match(a):
    if a.get('account_type')!='real' or state.get('hub_demo'):return False
    identity=real_identity(a)
    return all(not arm or (arm.get('real')==identity==scalper_sessions.get(engine)
                           and arm.get('account')==(a.get('account'),a.get('server')))
               for engine,arm in (('Scalp',demo_arm),('Instant',instant_demo_arm)))


def instant_conflict():
    if state.get('live') and not state.get('hub_demo') and not real_scalpers_match(snapshot.get('account') or {}):
        return 'Aurum Main broker orders require matching real approvals or Main Demo in Engine Hub.'
    if demo_arm and not demo_arm.get('account'):
        return 'Regular Aurum Scalp MT5 demo account is unverified.'
    return None

def receipt_keys(key):
    # Solo Main can trade both markets independently. When a scalper joins,
    # every outstanding receipt must be accounted for before another entry.
    return (key,*(f'{key}:Main:{s}' for s in SUPPORTED_SYMBOLS))


def hub_pending(key):
    receipts=state.get('hub_receipts',{})
    return next((receipts[k] for k in receipt_keys(key) if k in receipts),None)


def hub_wait(adapter,account,*,real_main=False,solo_symbol=None):
    """Only the serial broker worker reads MT5. No delayed signal is queued."""
    key=instant_demo.identity(account)
    def verify():
        if not real_main:
            check_scalper(adapter,account)
            return
        status=adapter.status()
        if (status['account'],status['server'])!=account or not real_authority(status):
            raise RuntimeError('Main real account or permissions changed during reconciliation.')
    verify()
    groups=state.get('instant_demo_ledger',{}).get(key,{}).get('groups',[])
    if any(g.get('outstanding') or g.get('status')!='complete' for g in groups):
        return 'Waiting for Instant positions or order confirmation.'
    receipts=state.get('hub_receipts',{})
    pending_keys=[k for k in receipt_keys(key) if k in receipts and
                  (not solo_symbol or k==key or receipts[k]['symbol']==solo_symbol or not receipts[k].get('order'))]
    protected=tuple(receipts[k].get('order') for k in pending_keys)
    def inventory():
        positions,orders=instant_demo.entry_portfolio(adapter,account,protected)
        if solo_symbol and key not in receipts:
            positions=[p for p in positions if p.symbol==solo_symbol]
            orders=[o for o in orders if o.symbol==solo_symbol]
        if positions and not real_main and not getattr(adapter,'live_engine',None) and instant_demo.demo_cap(state,account):
            positions=instant_demo.verified_demo_positions(adapter,positions,account)
        return positions,orders
    positions,orders=inventory()
    for receipt_key in pending_keys:
        pending=receipts[receipt_key]
        order=pending.get('order')
        if not order:return 'Uncertain broker submission. Inspect MT5 before further entries.'
        rows=adapter.mt5.history_deals_get(ticket=order)
        entries=[d for d in rows or () if d.order==order and d.entry==0 and d.magic==pending['magic'] and d.symbol==pending['symbol']]
        if not entries:return 'Waiting for the accepted broker order to appear in history.'
        if not positions and not orders:
            for pid in {d.position_id for d in entries}:
                deals=adapter.mt5.history_deals_get(position=pid)
                linked=[d for d in deals or () if d.position_id==pid and d.type in (0,1)]
                ins=[d for d in linked if d.entry==0]
                outs=[d for d in linked if d.entry in (1,3)]
                if (not pid or not outs or len(ins)+len(outs)!=len(linked)
                        or {d.ticket for d in ins}!={d.ticket for d in entries if d.position_id==pid}
                        or any(d.symbol!=pending['symbol'] or not 0<d.volume<float('inf') for d in linked)
                        or abs(sum(d.volume for d in ins)-sum(d.volume for d in outs))>1e-8):
                    return 'Waiting for full broker closure confirmation.'
            verify()
            positions,orders=inventory()
            if not positions and not orders:
                del receipts[receipt_key]
                try:write_state()
                except Exception:
                    receipts[receipt_key]=pending
                    raise
    if positions or orders:return instant_demo.exposure_message(positions,orders,state.get("magic",526041))
    return None

# Real execution approval is local to this running worker. Never restore it from disk.
real_session = {}
scalper_sessions = {}
SCALPER_LIMITS=('risk_percent','daily_limit','max_lots','equity_drawdown_limit','equity_drawdown_disarm')


def reviewed_limits(settings,a):
    policy=fixed_usd(settings,a)
    return [a.get('currency'),*(settings.get(k) for k in SCALPER_LIMITS)]+([policy] if policy else [])


def review_scalper(engine,body,a):
    if a.get('account_type')!='real':
        if not a.get('is_demo') or body.get('real_review') is not None:
            raise ValueError('Check the connected MT5 account type.')
        return None
    key=instant_demo.identity((a.get('account'),a.get('server')))
    if (not all(real_identity(a)) or a.get('is_demo') or body.get('account')!=key
            or snapshot.get('connection')!='connected' or not a.get('connected') or not a.get('trade_allowed')
            or not 0<=time.monotonic()-snapshot.get('main_checked_at',-100)<=15):
        raise ValueError('Refresh the trade-enabled real account before confirming.')
    if not real_scalpers_match(a) or (state.get('live') and state.get('armed') and not real_authority(a,True)):
        raise ValueError('Check active engine approvals for the current real account.')
    limits=[state.get(k) for k in SCALPER_LIMITS]
    if (any(type(x) not in (int,float) or not 0<x<=cap for x,cap in zip(limits,(1,1,100,5)))
            or type(limits[-1]) is not bool or body.get('confirm')!='REAL '+engine
            or body.get('real_review')!=reviewed_limits(state,a)):
        raise ValueError('Review current real-money limits and confirm '+engine+'.')
    return real_identity(a)


def scoped_broker(engine,account):
    # Keep the shared broker, Main and Chart Studio outside this grant.
    identity=scalper_sessions.get(engine)
    if not identity or (identity[1],identity[0])!=account:return broker
    arm=demo_arm if engine=='Scalp' else instant_demo_arm
    def allowed(status,entry=False):
        return bool(status.get('connected') and status.get('trade_allowed')
                    and scalper_sessions.get(engine)==identity==real_identity(status)
                    and (not entry or (arm.get('real')==identity and arm.get('account')==account
                                       and not state.get('hub_demo'))))
    adapter=copy(broker)
    adapter.live_engine=engine
    adapter.real_authority=allowed
    adapter.demo_cap=None
    return adapter


def verify_scalper_sessions(status):
    for engine,identity in list(scalper_sessions.items()):
        if status.get('trade_allowed') and status.get('connected') and identity==real_identity(status):continue
        del scalper_sessions[engine]
        if engine=='Instant' and instant_demo_arm.get('real'):
            stop_instant('Real account or permissions changed. Review Instant again.')
        if engine=='Scalp' and demo_arm.get('real'):
            demo_arm.clear()
            snapshot['demo_status']='Real account or permissions changed. Review Scalp again.'


def real_identity(a):
    return (a.get('server'),a.get('account'),a.get('account_type'),a.get('currency'))

def real_authority(a,entry=False):
    return bool(a.get('account_type')=='real' and a.get('connected') and a.get('trade_allowed')
                and real_session.get('identity')==real_identity(a)
                and (not entry or (state.get('armed') and state.get('live') and not state.get('hub_demo'))))

def validate_main_request(body,settings,a,age):
    enabling=body.get('live') is True
    arming=body.get('armed') is True
    keys=('risk_percent','daily_limit','max_lots','equity_drawdown_limit','equity_drawdown_disarm')
    if settings.get('armed') and settings.get('live') and a.get('account_type')=='real' and any(k in body for k in keys):
        raise ValueError('Stop Main entries before changing real-money limits.')
    if not (enabling or arming):
        return
    if enabling and (arming or settings.get('armed')):
        raise ValueError('Disarm Main, select MT5 order mode, then confirm arming separately.')
    if not enabling and not settings.get('live'):
        return
    if a.get('account_type') not in ('real','demo','contest'):
        raise ValueError('MT5 account type is unverified.')
    if a['account_type']!='real':
        return
    if not 0 <= age <= 15 or not a.get('connected') or not a.get('trade_allowed'):
        raise ValueError('Waiting for fresh MT5 account and trading permissions.')
    expected=[a.get('server'),a.get('account'),'real',settings['live']]
    if body.get('expected_main')!=expected or not all(expected[:2]):
        raise ValueError('Review the current real account in Main controls.')
    if arming:
        for key,limit in zip(keys,(1,1,100,5)):
            value=settings.get(key)
            if type(value) not in (int,float) or not 0<value<=limit:
                raise ValueError('Review saved Main risk limits before arming.')
        if type(settings.get('equity_drawdown_disarm')) is not bool or not a.get('currency'):
            raise ValueError('Verify currency and drawdown settings before arming.')
        if (settings.get('armed') or set(body)!={'armed','expected_main','real_review'}
                or body.get('real_review')!=reviewed_limits(settings,a)):
            raise ValueError('Review the current account and saved risk settings before arming.')

def check_entry_news(adapter,stage):
    if stage in ('limit','check') and adapter.symbol=='XAUUSDm' and NEWS_BLACKOUT_ENABLED and (real_session.get('identity') or scalper_sessions):
        status=adapter.status()
        if status.get('account_type')=='real':
            from live_brain import calendar
            news=calendar(DATA/'news_calendar_cache.json')
            now=time.time()
            if stage=='limit':
                news.refresh_live(now)
            from news_calendar import CACHE_MAX_AGE
            now=time.time()
            if (not news.available or not news.source.startswith(('live+', 'cache:'))
                    or not news.fetched_at or not 0<=now-float(news.fetched_at)<CACHE_MAX_AGE):
                raise RuntimeError('Gold entry blocked. A current news calendar is required.')
            if news.in_blackout(now):
                raise RuntimeError('Gold entry blocked by the news calendar.')

def hub_gate(adapter,account,magic,stage,result=None):
    if not account:raise RuntimeError('Missing execution account.')
    key=instant_demo.identity(account)
    try:check_entry_news(adapter,stage)
    except RuntimeError as exc:
        if magic!=demo.MAGIC:raise
        from broker import ScalpQuoteWait
        raise ScalpQuoteWait(str(exc)) from exc
    if stage=='limit':
        return min(result,instant_demo_arm.get('daily_risk_percent',instant_demo.DEFAULT_DAILY_RISK_PERCENT)) if instant_demo_arm else result
    if stage in ('received','unsent'):
        solo_key=f'{key}:Main:{adapter.symbol}'
        if magic!=demo.MAGIC and solo_key in state.get('hub_receipts',{}):key=solo_key
        pending=state.get('hub_receipts',{}).get(key)
        if (not pending or 'order' in pending or pending.get('magic')!=magic
                or pending.get('symbol')!=adapter.symbol):
            return
        # MT5 may return an explicit zero-fill rejection. Missing fields,
        # timeouts, partial fills and transport errors stay locked for review.
        rejected=(stage=='received' and getattr(result,'retcode',None) in
                  (10004,10006,10015,10016,10020,10021)
                  and all(getattr(result,k,None)==0 for k in ('order','deal','volume'))
                  and getattr(result,'retcode_external',0)==0)
        if rejected or (stage=='unsent' and pending is result):
            del state['hub_receipts'][key]
            try:write_state()
            except Exception:
                state['hub_receipts'][key]=pending
                raise
        elif stage=='received' and getattr(result,'order',0):
            pending['order']=int(result.order)
            write_state()
        return
    # Journal real Main even when it starts alone. A scalper may arm while
    # the broker is still reporting the first Main fill.
    real_main=magic!=demo.MAGIC and not state.get('hub_demo') and bool(real_session.get('identity'))
    if real_main:
        status=adapter.status()
        if (magic!=state['magic'] or (status['account'],status['server'])!=account
                or not real_authority(status,True) or not real_scalpers_match(status)):
            raise RuntimeError('Main needs matching real account approvals.')
    elif magic!=demo.MAGIC and not state.get('hub_demo'):
        groups=state.get('instant_demo_ledger',{}).get(key,{}).get('groups',[])
        if any(g.get('outstanding') or g.get('status')!='complete' for g in groups):
            raise RuntimeError('Previous Instant exposure is unresolved.')
        if state.get('hub_receipts',{}).get(key):raise RuntimeError('Previous demo order is still unresolved.')
        if instant_demo_arm or demo_arm:raise RuntimeError('Use Main Demo in Engine Hub.')
        return
    elif magic!=demo.MAGIC and state.get('hub_demo')!=key:raise RuntimeError('Main Demo account changed.')
    solo=adapter.symbol if real_main and not (demo_arm or instant_demo_arm) else None
    reason=hub_wait(adapter,account,real_main=real_main,solo_symbol=solo)
    if reason:raise RuntimeError(reason)
    if stage=='reserve':
        if real_main:
            if not real_authority(adapter.status(),True):raise RuntimeError('Main approval changed.')
        else:check_scalper(adapter,account)
        pending=dict(magic=magic,symbol=adapter.symbol,time=time.time())
        if solo:key=f'{key}:Main:{solo}'
        state.setdefault('hub_receipts',{})[key]=pending
        write_state()
        return pending

def stop_instant(reason, blocked=True):
    was_armed=bool(instant_demo_arm)
    signal_journal.disarm(reason)
    instant_demo_arm.clear()
    if state.pop('instant_demo_resume',None) is not None:
        write_state()
    previous=instant_demo_status.get('message')
    instant_demo_status.update(message=reason,stop_reason=reason if blocked else None,
                               stopped_at=time.time() if blocked else None)
    if was_armed or (blocked and previous!=reason):
        log('instant_demo_blocked' if blocked else 'instant_demo_disarmed',reason)

def instant_timing(book, groups, now, count, day_limit=instant_demo.MAX_DAY):
    """Only known timer constraints. A zero does not imply an impending order."""
    minute,day=instant_demo.budget({'groups':groups},now)
    remaining=minute
    wait=0
    if remaining+count>instant_demo.MAX_MINUTE:
        for group in sorted((g for g in groups if g['time']>now-60),key=lambda g:g['time']):
            remaining-=group['count']
            if remaining+count<=instant_demo.MAX_MINUTE:
                wait=max(0,ceil(group['time']+60-now))
                break
    daily_wait=max(0,ceil((int(now//86400)+1)*86400-now)) if day+count>day_limit else 0
    return dict(cooldown_seconds=max(0,ceil(book.get('last_flat',0)+instant_demo.COOLDOWN-now)),
                minute_wait_seconds=wait,daily_wait_seconds=daily_wait,
                outstanding=any(g.get('outstanding') or g.get('status')!='complete' for g in groups))

size_cache={}
size_interest={}

def update_size_cache(account):
    # Called only by the serial MT5 worker. The HTTP handler never calls MT5.
    key=instant_demo.identity(account)
    now=time.time()
    if size_interest.get(key,0)<now or now-size_cache.get(key,{}).get('at',0)<2:return
    items={}
    try:
        def preview_account():
            if (snapshot.get('account') or {}).get('account_type')!='real':
                return instant_demo.guard(broker,account)
            # Read only. Never issue an execution grant for a size preview.
            a=broker.mt5.account_info()
            if (not a or (a.login,a.server)!=account or a.trade_mode!=broker.mt5.ACCOUNT_TRADE_MODE_REAL
                    or a.margin_mode!=broker.mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING):
                raise RuntimeError('A matching MT5 hedging account is required.')
            return a
        a=preview_account()
        policy=fixed_usd(state,snapshot.get("account") or {})
        markets=instant_observer.read().get('markets',{})
        realized=None
        positions,_=instant_demo.portfolio(broker)
        _,manual_risk=instant_demo.manual_reservations(broker,positions)
        for symbol,base in instant_demo.CONTRACTS.items():
            sample=(markets.get(symbol) or {}).get('size_sample') or {}
            if sample.get('account')!=key or not -1<=now-sample.get('stamp',0)<=3:continue
            distance=sample.get('distance',0)
            if not 0<distance<float('inf'):continue
            try:
                ad=broker.for_symbol(symbol)
                m=ad.mt5
                info=m.symbol_info(symbol)
                if not info or info.currency_base!=base or info.currency_profit!='USD':continue
                tick=instant_demo.quote(ad,now)
                if realized is None:realized,totals,split=instant_demo.risk_totals(broker,state,account)
                estimates=[]
                for direction in ([sample['direction']] if sample.get('direction') in (1,-1) else [1,-1]):
                    buy=direction==1
                    entry=float(tick.ask if buy else tick.bid)
                    stop=instant_demo.price_round(entry-direction*distance,info,not buy)
                    worst=entry+direction*(10*float(info.point)+.10*distance)
                    estimates.append(instant_demo.size_inputs(ad,a,state,info,m.ORDER_TYPE_BUY if buy else m.ORDER_TYPE_SELL,worst,stop,realized))
                    if (snapshot.get('account') or {}).get('account_type')=='real':
                        estimates[-1]['maximum']=min(estimates[-1]['maximum'],state['max_lots'])
                    if policy:estimates[-1]['loss_per_lot']+=expected_trade_costs(m,symbol,info,buy,1.)
                inputs=max(estimates,key=lambda x:x['loss_per_lot'])
                groups=state.get('instant_demo_ledger',{}).get(key,{}).get('groups',[])
                reserved,own=sum(manual_risk.values()),manual_risk[symbol]
                for group in groups:
                    if group.get('outstanding'):
                        risk=group['sized']['estimated_stop_loss']
                        if not 0<risk<float('inf'):raise ValueError('Unknown reserved risk.')
                        reserved+=risk
                        if instant_demo.group_symbol(group)==symbol:own+=risk
                if split:
                    inputs.update(split,bot_reserved=reserved-sum(manual_risk.values()))
                    own-=manual_risk[symbol]
                if policy:reserved=max(reserved,reserved_open_risk(m))
                inputs.update(market_totals=totals,reserved_risk=reserved,own_reserved=own)
                items[symbol]=dict(inputs=inputs,stamp=sample['stamp'])
            except Exception:continue
        preview_account()
    except Exception:items={}
    size_cache.clear()
    size_cache[key]=dict(at=now,items=items)

def market_count(settings,symbol):
    # Legacy accounts stored only one count. Keep count as the Gold field.
    count=settings.get('count',3)
    return settings.get('btc_count',count) if symbol=='BTCUSDm' else count

def instant_sizing(body,preferences):
    count=body.get('count')
    if 'btc_count' not in body and market_count(preferences,'BTCUSDm')!=market_count(preferences,'XAUUSDm'):
        raise ValueError('Refresh Instant Scalp to confirm both group sizes.')
    btc=body.get('btc_count',count)
    args=(body.get('max_lot'),body.get('group_lots',instant_demo.DEFAULT_GROUP_LOTS),
          body.get('sizing','auto'),body.get('auto_group',False))
    gold=instant_demo.sizing_options(count,*args)
    bitcoin=instant_demo.sizing_options(btc,*args)
    return dict(gold,btc_count=btc,group_lots=max(gold['group_lots'],bitcoin['group_lots']))

def size_preview(account,options):
    key=instant_demo.identity(account)
    now=time.time()
    size_interest.clear()
    size_interest[key]=now+8
    result={}
    for symbol in instant_demo.CONTRACTS:
        item=size_cache.get(key,{}).get('items',{}).get(symbol,{})
        inputs=item.get('inputs') if -1<=now-item.get('stamp',0)<=4 else None
        market=dict(options,count=market_count(options,symbol))
        for name in ('btc_count','gold_pause','btc_pause'):market.pop(name,None)
        result[symbol]=instant_demo.size_result(inputs,symbol=symbol,policy=fixed_usd(state,snapshot.get("account") or {}),**market,account_daily_limit=state.get('daily_limit',100),
                                                enforce_percent_risk=bool(state.get('enforce_percent_risk')),
                                                fixed_lot=state.get('fixed_lot',0.01))
    return result

def instant_risk_settings(body,preferences=None):
    prefs=preferences or {}
    if body and any(prefs.get(k) not in (None,instant_demo.COOLDOWN) for k in ('gold_pause','btc_pause')) and not {'gold_pause','btc_pause'}<=body.keys():
        raise ValueError('Refresh Instant Scalp and confirm both cooldowns.')
    if body and prefs.get('demo_budget') and 'demo_budget' not in body:
        raise ValueError('Refresh Instant Scalp and confirm your daily budget.')
    policy=instant_demo.allocation_options(body.get('gold_share',prefs.get('gold_share')),
                                           body.get('auto_reduce',prefs.get('auto_reduce',False)))
    if body and (prefs.get('auto_reduce') or prefs.get('gold_share') is not None) and not {'auto_reduce','gold_share'}<=body.keys():
        raise ValueError('Refresh Instant Scalp to confirm allocation and downsizing.')
    policy.update(instant_demo.demo_policy(
        body.get('demo_budget',prefs.get('demo_budget')),
        body.get('gold_pause',prefs.get('gold_pause',instant_demo.COOLDOWN)),
        body.get('btc_pause',prefs.get('btc_pause',instant_demo.COOLDOWN))))
    return dict(policy,**instant_demo.risk_options(
        body.get('group_risk_percent',prefs.get('group_risk_percent',instant_demo.DEFAULT_GROUP_RISK_PERCENT)),
        body.get('daily_risk_percent',prefs.get('daily_risk_percent',instant_demo.DEFAULT_DAILY_RISK_PERCENT))))

def instant_settings(body, account):
    preferences=state.get('instant_demo_preferences',{}).get(instant_demo.identity(account),{})
    options=instant_sizing(body,preferences)
    options.update(instant_risk_settings(body,preferences))
    if options['demo_budget'] and body.get('confirm_budget')!=f"DEMO-{options['demo_budget']}":
        raise ValueError('Confirm the elevated Instant Demo daily budget.')
    profile=body.get('profile',preferences.get('profile','standard'))
    if profile not in PROFILES:raise ValueError('Choose Standard or Superficial Mode.')
    options['profile']=profile
    triangle=body.get('triangle',preferences.get('triangle',False))
    if type(triangle) is not bool:raise ValueError('Choose whether to use M2 triangle entries.')
    options['triangle']=triangle
    # Keep the serialized options of pre-pause approvals byte-for-byte compatible.
    if 'loss_brake' in body or 'loss_brake' in preferences:
        brake=body.get('loss_brake',preferences.get('loss_brake'))
        if type(brake) is not bool:raise ValueError('Choose whether to pause after losing batches.')
        options['loss_brake']=brake
    options['day_limit']=instant_demo.validate_day_limit(
        body.get('day_limit',instant_demo.configured_day_limit(state,account)))
    return options

def save_instant_settings(account,options):
    # Save preferences separately from trading authorization and never clear the attempt ledger.
    previous=state.get('instant_demo_preferences')
    state['instant_demo_preferences']={**(previous or {}),instant_demo.identity(account):dict(options)}
    try:write_state()
    except Exception:
        if previous is None:state.pop('instant_demo_preferences',None)
        else:state['instant_demo_preferences']=previous
        raise

def batch_count(value):
    if type(value) is not int or value not in (1,5,10):
        raise ValueError('Choose 1, 5 or 10 batches per market.')
    return value

def market_permissions(counts,at):
    if not isinstance(counts,dict) or set(counts)!=set(instant_demo.CONTRACTS):
        raise ValueError('Refresh Instant Scalp and confirm both market allowances.')
    return {symbol:dict(remaining=batch_count(count),at=at,token=uuid4().hex) for symbol,count in counts.items()}


def checkpoint_batches():
    """Update the same atomic state image as the order receipts, never a second file."""
    arm=instant_demo_arm
    if not arm.get('persistent'):return
    lanes=arm['permissions']
    if not any(lane['remaining'] for lane in lanes.values()):
        state.pop('instant_demo_resume',None)
        return
    account=instant_demo.identity(arm['account'])
    options=state['instant_demo_preferences'][account]
    if any(arm.get(k)!=v for k,v in options.items()):
        raise RuntimeError('Instant settings changed during the approved session.')
    state['instant_demo_resume']=dict(version=1,account=list(arm['account']),options=dict(options),
        adaptive=arm['adaptive'],zones=arm['zones'],
        markets={s:{k:lane[k] for k in ('remaining','stamp','paused') if k in lane}
                 for s,lane in lanes.items()})


def save_batches():
    try:
        checkpoint_batches()
        write_state()
    except Exception:
        stop_instant('Could not save Instant approvals. Check storage before rearming.')
        raise


def load_batches():
    """Stage saved approvals only. The broker worker must verify the account first."""
    saved=state.get('instant_demo_resume')
    if saved is None:return
    try:
        if not isinstance(saved,dict) or saved['version']!=1:raise ValueError
        login,server=saved['account']
        if type(login) is not int or login<=0 or not isinstance(server,str) or not server:raise ValueError
        account=(login,server)
        key=instant_demo.identity(account)
        prefs=state['instant_demo_preferences'][key]
        if not isinstance(prefs,dict) or saved['options']!=prefs:raise ValueError
        options=instant_settings(dict(prefs,confirm_budget=f"DEMO-{prefs.get('demo_budget')}"),account)
        if options!=prefs:raise ValueError
        adaptive,zones=saved['adaptive'],saved['zones']
        if type(adaptive) is not bool or type(zones) is not bool or ((zones or adaptive) and
                (zones and adaptive or options['profile']!='standard')):raise ValueError
        markets=saved['markets']
        if not isinstance(markets,dict) or set(markets)!=set(instant_demo.CONTRACTS):raise ValueError
        lanes={}
        for symbol,lane in markets.items():
            remaining=lane['remaining']
            if type(remaining) is not int or not 0<=remaining<=10:raise ValueError
            if 'paused' in lane and (lane['paused'] is not True or remaining):raise ValueError
            if 'stamp' in lane and (type(lane['stamp']) not in (int,float) or not 0<lane['stamp']<float('inf')):raise ValueError
            lanes[symbol]=dict(remaining=remaining,token=uuid4().hex,at=time.time())
            if 'stamp' in lane:lanes[symbol]['stamp']=lane['stamp']
            if not remaining:lanes[symbol].update(paused=True,id=uuid4().hex)
        if not any(lane['remaining'] for lane in lanes.values()):raise ValueError
        groups=state.get('instant_demo_ledger',{}).get(key,{}).get('groups',[])
        if any(g.get('pending_send') for g in groups):raise ValueError
        # A crash may follow a closed out-of-limit fill before the normal stop
        # clears the grant. Only consider receipts belonging to this approval.
        for symbol,lane in lanes.items():
            if 'stamp' not in lane:continue
            group=next((g for g in reversed(groups) if instant_demo.group_symbol(g)==symbol
                        and g.get('stamp')==lane['stamp'] and g.get('sent')),None)
            if not group or instant_demo.price_stop(group):raise ValueError
    except (KeyError,ValueError,TypeError,AttributeError,OverflowError):
        stop_instant('Saved Instant approvals or order receipts could not be verified. Review MT5 before rearming.')
        return
    instant_demo_arm.update(account=account,at=time.time(),permissions=lanes,persistent=True,
                            resume_pending=True,adaptive=adaptive,zones=zones,**options)
    instant_demo_status.update(message='Saved batches paused. Verifying the original MT5 demo account.')

def batch_markets(account,groups):
    if instant_demo_arm.get('account')!=account:return {}
    result={}
    for symbol,lane in instant_demo_arm.get('permissions',{}).items():
        group=next((g for g in reversed(groups) if instant_demo.group_symbol(g)==symbol
                    and g.get('stamp')==lane.get('stamp') and g.get('sent')),None)
        busy=any(instant_demo.group_symbol(g)==symbol and (g.get('status')!='complete'
                 or g.get('outstanding') or g.get('pending_send')) for g in groups)
        phase='managing' if busy else 'ready' if lane['remaining'] else 'awaiting_approval'
        result[symbol]=dict(symbol=symbol,remaining=lane['remaining'],phase=phase,
            token=lane.get('token'),id=lane.get('id') if group or lane.get('paused') else None,sent=group['sent'] if group else 0,
            count=group['count'] if group else 0)
    return result

def approve_instant_batch(account,approval,batches=1):
    batches=batch_count(batches)
    key=instant_demo.identity(account)
    groups=state.get('instant_demo_ledger',{}).get(key,{}).get('groups',[])
    review=next((r for r in batch_markets(account,groups).values() if r['id'] and r['id']==approval),None)
    if (not review or review['phase']!='awaiting_approval'
            or any(g.get('status')!='complete' or g.get('pending_send') for g in groups)):
        raise ValueError('No matching completed batch is awaiting approval.')
    a=snapshot.get('account') or {}
    if ((a.get('account'),a.get('server'))!=account or snapshot.get('connection')!='connected'
            or not a.get('connected') or not (a.get('is_demo') or instant_demo_arm.get('real')==real_identity(a)) or not a.get('trade_allowed')
            or not premium(account) or instant_conflict() or restart_required or update_lock.locked()
            or training_status['status'] in ('queued','running')):
        raise ValueError('Matching trade-enabled Premium demo account and idle host required.')
    symbol=review['symbol']
    instant_demo_arm['permissions'][symbol]=dict(remaining=batches,at=time.time(),token=uuid4().hex)
    save_batches()
    instant_demo_status.update(message=f'{symbol} · {batches} approved. Waiting for a new signal.',last_entry_wait=None,last_entry_wait_at=None)
    log('instant_demo_next_batch',dict(account=key,symbol=symbol,batches=batches,approval=approval))

def instant_receipts(groups):
    """Latest accepted batch per symbol, independent of the slower trades snapshot."""
    latest={}
    for group in reversed(groups):
        symbol=instant_demo.group_symbol(group)
        if symbol not in instant_demo.CONTRACTS:continue
        card=latest.setdefault(symbol,{})
        if group.get('pending_send') and 'uncertain' not in card:
            card['uncertain']=dict(child=group['pending_send'].get('child'),time=group.get('time'))
        receipts=group.get('receipts') or []
        if receipts and 'orders' not in card:
            card.update(side=group.get('entry_side'),count=group.get('count'),time=group['time'],
                        outstanding=bool(group.get('outstanding')),declined=group.get('declined'),
                        orders=[{k:r.get(k) for k in ('order','deal','ticket','volume','confirmed','accepted_at')}
                                for r in receipts])
    return latest

def demo_risk_report(pair,trades):
    cap=instant_demo.demo_cap(state,pair)
    report=dict(cap=cap,standard=state['daily_limit'])
    row=trades.get('daily_realized') if trades else None
    now=time.time()
    if (not row or not row.get('owners') or not 0<=now-row['captured_at']<=20
            or now//86400!=row['captured_at']//86400):
        return report
    opening=row['balance']-row['net']
    if opening<=0:return report
    report.update(opening=opening,net=row['net'],owners=row['owners'])
    return report


def set_demo_cap(body):
    context=demo_history_context(account_trades)
    pair=account_trades.get('account'),account_trades.get('server')
    cap=body.get('cap')
    if (not context or body.get('account')!=context['account'] or
            'cap' not in body or 'previous' not in body or
            body['previous']!=instant_demo.demo_cap(state,pair) or
            (cap is not None and (type(cap) is not int or cap not in (1,3,5))) or
            body.get('confirm')!=f'DEMO-{cap or 0}'):
        raise ValueError('Refresh Engine Hub and confirm the demo account and safety limit.')
    if cap and not account_trades.get('hedging_demo'):
        raise ValueError('Separate budgets require an MT5 hedging demo account.')
    if (state.get('armed') or state.get('live') or instant_demo_arm or demo_arm or
            state.get('instant_demo_resume') or hub_pending(context['account']) or
            account_trades.get('total_positions')!=0 or account_trades.get('total_orders')!=0):
        raise ValueError('Disarm all engines and wait for a flat account and confirmed orders.')
    if 'opening' not in demo_risk_report(pair,account_trades):
        raise ValueError('Wait for verified daily demo history.')
    old=state.get('demo_account_caps')
    updated=dict(old or {})
    if cap is None:updated.pop(context['account'],None)
    else:updated[context['account']]=cap
    state['demo_account_caps']=updated
    try:write_state()
    except Exception:
        if old is None:state.pop('demo_account_caps',None)
        else:state['demo_account_caps']=old
        raise
    size_cache.pop(context['account'],None)
    return dict(ok=True)


def instant_daily_guard(account,options):
    """Advisory preflight only. The execution worker checks MT5 again at entry."""
    trades=account_trades
    row=trades.get('daily_realized')
    if not row or trades.get('error') or (trades.get('account'),trades.get('server'))!=account:
        return None
    now=time.time()
    stamp=row['captured_at']
    if not 0<=now-stamp<=20 or stamp//86400!=now//86400:
        return None
    percent=options.get('demo_budget') or min(options['daily_risk_percent'],float(state.get('daily_limit',100)))
    a=snapshot.get('account') or {}
    policy=fixed_usd(state,a)
    allowance=policy['daily'] if policy else (row['balance']-row['net'])*percent/100
    if not isfinite(allowance) or allowance<=0:
        return None
    remaining=max(0.,allowance+row['net'])
    currency=trades.get('currency','')
    reason=(f"Daily loss limit reached. Account net {row['net']:.2f} {currency} against a "
            f"{allowance:.2f} {currency} limit ({percent:g}%). Manual trades count. Resets at 00:00 UTC.")
    if policy:
        remaining=max(0.,usd_remaining(policy,a,row['net']))
        reason='' if remaining else 'Daily USD loss limit reached. Includes floating losses.'
        return dict(blocked=not remaining,reason=reason,currency='USD',allowance=allowance,remaining=remaining,
                    percent=None,**{k:row[k] for k in ('captured_at','net','manual','instant','other')})
    cap=instant_demo.demo_cap(state,account)
    if cap:
        if not row.get('owners'):
            return dict(blocked=True,reason='Waiting for verified demo position owners.',unverified=True)
        own=row['owners'][2]
        account_allowance=(row['balance']-row['net'])*cap/100
        safety=max(0.,account_allowance+row['net'])
        bot_left=max(0.,allowance+own)
        reason=('Account safety limit reached. Includes manual trades.' if not safety else
                'Instant daily loss limit reached.' if not bot_left else '')
        return dict(blocked=bool(reason),reason=reason,currency=currency,percent=percent,
                    allowance=allowance,remaining=bot_left,account_remaining=safety,
                    account_cap=cap,net=row['net'],instant=own,manual=row['owners'][3],
                    other=row['net']-own-row['owners'][3],captured_at=stamp)
    return dict(blocked=remaining<=0,reason=reason if remaining<=0 else '',currency=currency,
                allowance=allowance,remaining=remaining,percent=percent,
                **{k:row[k] for k in ('captured_at','net','manual','instant','other')})


def instant_status():
    a=snapshot.get('account') or {}
    account=(a.get('account'),a.get('server'))
    report=dict(instant_demo_status,fixed_usd=fixed_usd(state,a),real_account=a.get('account_type')=='real',
                real_exits=scalper_sessions.get('Instant')==real_identity(a),live_group_limit=state.get('risk_percent'),
                host_started_at=host_started_at,armed=bool(instant_demo_arm),count=instant_demo_arm.get('count',3),
                budget=None,recent=[],open=None,performance=None,timing=None,exposure=None,hub_receipt=False,conflict=instant_conflict(),max_lot=instant_demo_arm.get("max_lot"))
    if all(account):
        prefs=state.get('instant_demo_preferences',{}).get(instant_demo.identity(account),{})
        selected=instant_demo_arm if instant_demo_arm.get('account')==account else prefs
        report.update(btc_count=market_count(selected,'BTCUSDm'),adaptive=selected.get('adaptive',False),count=selected.get('count',3),max_lot=selected.get('max_lot'),
                      profile=selected.get('profile','standard'),triangle=selected.get('triangle',False),
                      zones=selected.get('zones',False),loss_brake=selected.get('loss_brake',False),
                      triangle_status=selected.get('triangle_status') if report['armed'] else None)
        day_limit=instant_demo.configured_day_limit(state,account)
        report.update(group_lots=selected.get('group_lots',instant_demo.DEFAULT_GROUP_LOTS),
                      sizing=selected.get('sizing','fixed'),auto_group=selected.get('auto_group',False),account=instant_demo.identity(account))
        report.update(instant_risk_settings({},selected),demo_presets=[3,5],max_risk_percent=instant_demo.MAX_DEMO_RISK_PERCENT,
                      account_daily_limit=state.get('daily_limit',100))
        report.update(day_limit=day_limit,max_day_limit=instant_demo.MAX_DAILY_ATTEMPTS,
                      max_position_lots=instant_demo.MAX_POSITION_LOTS,max_group_lots=instant_demo.DEMO_GROUP_LIMIT)
        report['daily_guard']=instant_daily_guard(account,report)
        trades=account_trades
        if ((trades.get('account'),trades.get('server'))==account and not trades.get('error')
                and 0<=time.time()-trades.get('updated_at',0)<=20 and isinstance(trades.get('positions'),list)):
            if (snapshot.get('connection')=='connected' and a.get('connected')
                    and isinstance(trades.get('orders'),list)):
                report['exposure']=dict(checked_at=trades['updated_at'],
                    positions=len(trades['positions']),orders=len(trades['orders']),
                    blocking_orders=sum(o.get('blocks_aurum') is not False for o in trades['orders']),
                    pending=[{k:o.get(k) for k in ('ticket','symbol','source','side','blocks_aurum')} for o in trades['orders'][:10]])
            report['open']=sum(p.get('source')=='Aurum Instant Scalp' for p in trades['positions'])
            report['open_by_symbol']={symbol:sum(p.get('source')=='Aurum Instant Scalp' and p.get('symbol')==symbol for p in trades['positions']) for symbol in instant_demo.CONTRACTS}
            if isinstance(trades.get('instant_performance'),dict):
                report['performance']=dict(markets=trades['instant_performance'],currency=trades.get('currency'),
                                           updated_at=trades['updated_at'],history_from=trades.get('history_from'))
        report['hub_receipt']=bool(hub_pending(instant_demo.identity(account)))
        book=state.get('instant_demo_ledger',{}).get(instant_demo.identity(account),{'groups':[]})
        report['legacy_pending']=sum('receipts' not in g and g.get('status')!='complete' for g in book.get('groups',[]))
        report['legacy_recovery']=legacy_recovery.get(instant_demo.identity(account)) if report['legacy_pending'] else None
        report['closing_markets']=[instant_demo.group_symbol(g) for g in book['groups'] if g.get('status')=='verifying_close']
        report['receipts_by_symbol']=instant_receipts(book.get('groups',[]))
        blocked=next((g for g in book.get('groups',[]) if 'receipts' in g and
                      (g.get('pending_send') or g.get('status')!='complete')),None)
        report['receipt_blocked']=blocked is not None
        if blocked is not None:
            symbol=instant_demo.group_symbol(blocked)
            if blocked.get('pending_send'):
                reason='Order submission uncertain. Inspect MT5 orders, positions and deal history before retrying.'
            elif blocked.get('status')=='verifying_close':
                reason='Waiting for MT5 to verify closure.'
            else:
                reason=next((r.get('waiting_for') for r in blocked['receipts'] if not r.get('confirmed') and r.get('waiting_for')),None) or 'Waiting for MT5 receipt verification.'
            report['receipt_reason']=symbol+' · '+reason
        receipts=[r for g in book.get('groups',[]) if g.get('status')!='complete' for r in g.get('receipts',[]) if not r.get('confirmed')]
        report['receipt_wait']=dict(count=len(receipts),seconds=max(0,int(time.time()-min(r.get('accepted_at',r.get('time',time.time())) for r in receipts))),limit=instant_demo.RECEIPT_WAIT_LIMIT,reason=receipts[0].get('waiting_for','Broker position or deal history')) if receipts else None
        # A stable read of already persisted/reserved attempts; no native broker calls in HTTP.
        groups=[dict(g) for g in book.get('groups',[])]
        markets=report['batch_markets']=batch_markets(account,groups)
        report['batch_confirmation']=next((r for r in markets.values() if r['id'] and r['sent']),None)
        now=time.time()
        minute,day=instant_demo.budget({'groups':groups},now)
        report['market_timing']={symbol:instant_timing(book,groups,now,market_count(report,symbol),day_limit)
                                 for symbol in instant_demo.CONTRACTS}
        for symbol,timing in report['market_timing'].items():
            pause=report['gold_pause' if symbol==instant_demo.SYMBOL else 'btc_pause']
            timing['cooldown_seconds']=max(0,ceil(instant_demo.flat_time(book,symbol)+pause-now))
        report['timing']=report['market_timing']['XAUUSDm']
        report['budget']=dict(positions_minute=minute,minute_limit=instant_demo.MAX_MINUTE,
                              positions_today=day,day_limit=day_limit)
        report['recent']=[dict({k:g.get(k) for k in ('time','count','sent','status','entry_wait','max_lot','sized','group_lots','sizing','runner','profile','hold_seconds','target_r','triangle_close','studio_reason','timed_exits','zone_entry','planned_stop','planned_target','stop_adjustment')},symbol=instant_demo.group_symbol(g)) for g in reversed(groups[-10:])]
    return report

def instant_modes(research):
    with lock:
        demo=instant_status()
        history=dict(history_status) if history_status.get('account')==demo.get('account') else {}
        history.pop('pair',None)
        adaptive_review={}
        if history.get('kind')=='adaptive_exit':
            adaptive_review,history=history,{}
        history['busy']=adaptive_review['busy']=training_status['status'] in ('queued','running')
        key=demo.get('account')
        groups=state.get('instant_demo_ledger',{}).get(key,{}).get('groups',[])
        groups=list(groups)
        closed=(account_trades.get('review') or {}).get('positions',[]) if demo.get('performance') else []
        holds={}
        from instant_cards import describe
        captured=account_trades.get('positions_updated_at',account_trades.get('updated_at',0)) if demo.get('open') is not None else 0
        positions=account_trades.get('positions') if captured else None
        # This is the same in-memory feed used by the dashboard, never an HTTP-thread MT5 call.
        if key and groups and live_feed is not None and hasattr(live_feed,'read_quotes'):
            feed=live_feed.read_quotes()
            if (isinstance(feed,dict) and not feed.get('error') and not feed.get('stale')
                    and (feed.get('account'),feed.get('server'))==((snapshot.get('account') or {}).get('account'),
                                                                (snapshot.get('account') or {}).get('server'))
                    and isinstance(feed.get('positions'),list) and isinstance(feed.get('sampled_at'),(float,int))
                    and captured<feed['sampled_at']<=time.time() and time.time()-feed['sampled_at']<=3):
                captured=feed['sampled_at']
                positions=label_live_positions(feed,state.get('magic',526041))['positions']
        if isinstance(positions,list) and 0<=time.time()-captured<=20:
            holds=describe(groups,positions,captured)
            demo['display_positions_at']=captured
            demo['open_by_symbol']={s:sum(p.get('source')=='Aurum Instant Scalp' and p.get('symbol')==s
                                           for p in positions) for s in instant_demo.CONTRACTS}
            demo['open']=sum(demo['open_by_symbol'].values())
    if closed:
        from instant_triangle import performance
        demo['performance']['by_setup']=performance(groups,closed)
    decisions=signal_journal.read(key,groups,time.time())
    archive=signal_journal.archive
    if archive and key:
        if not history.get('status'):history.update(archive.review(key))
        if not adaptive_review.get('status'):adaptive_review.update(archive.review(key,'adaptive_exit'))
        # Closed markets can show the previous review without reactivating a signal.
        if isinstance(instant_observer,InstantObserver):
            for symbol,worker in instant_observer.markets.items():
                item=research.get('markets',{}).get(symbol,{})
                study=item.get('superficial') or {}
                try:
                    from predictive import shadow
                    signal=study.get('shadow_input') if study.get('account')==key else None
                    item['predictive']=shadow(worker.path,key,symbol,signal)
                except Exception:
                    item['predictive']=dict(status='Predictive review unavailable')
                if study.get('account')==key:continue
                try:
                    from contextlib import closing
                    with closing(sqlite3.connect(worker.path,timeout=.05)) as db:
                        row=db.execute("""SELECT summary FROM superficial_reviews_v1
                            WHERE account=? AND symbol=? ORDER BY day DESC LIMIT 1""",(key,symbol)).fetchone()
                        if row:item['superficial']=dict(json.loads(row[0]),historical=True,candidate=None)
                except (sqlite3.Error,ValueError,TypeError):pass
    return dict(research,demo=demo,history_training=history,adaptive_exit_review=adaptive_review,decisions=decisions,holds=holds,
                history_warning=archive.problem if archive else None,
                live={'available':demo.get('real_account',False)})

def instant_fill_events():
    # Read a bounded local tail; no account records leave the host.
    try:
        with LOG_FILE.open('rb') as f:
            f.seek(0,2)
            size=f.tell()
            f.seek(max(0,size-1048576))
            data=f.read().splitlines()
        rows=[]
        for line in data:
            try:row=json.loads(line)
            except (ValueError,UnicodeError):continue
            if isinstance(row,dict) and row.get('kind') in ('instant_demo_fill','instant_demo_blocked'):rows.append(row)
        return rows
    except OSError:return []

def process_instant(account):
    # Called exclusively by the MT5 worker under lock. Disarm on account changes.
    active=scoped_broker('Instant',account)
    candidate=None
    if instant_demo_arm and instant_demo_arm['account']!=account:
        stop_instant('Account changed; Instant disarmed.')
        instant_demo_status['open']=0
    if instant_demo_arm and not instant_demo_arm.get('resume_pending') and not premium(account):
        stop_instant('Premium unavailable. New entries off. Managing existing positions.')
    if active is broker and (snapshot.get('account') or {}).get('account_type')=='real' and not instant_demo_arm:
        return
    if not instant_demo_arm and instant_demo.identity(account) not in state.get('instant_demo_ledger',{}):
        return
    try:
        groups=state.get('instant_demo_ledger',{}).get(instant_demo.identity(account),{}).get('groups',[])
        key=instant_demo.identity(account)
        had_legacy=any('receipts' not in g and g.get('status')!='complete' for g in groups)
        had_receipt_wait=any(g.get('status')=='awaiting_confirmation' for g in groups)
        if had_legacy:
            if instant_demo_arm:
                stop_instant('Legacy Instant history must be reconciled before new entries.')
            info=legacy_recovery.get(key,{})
            now=time.time()
            if instant_conflict() or training_status['status'] in ('queued','running') or restart_required or update_lock.locked():
                legacy_recovery[key]=dict(status='waiting',message='Waiting for other broker controls, training or restart to finish.',retry_at=0)
            elif info.get('retry_at',0)<=now:
                try:
                    n=instant_demo.reconcile_legacy_history(broker,account,state,write_state,log,now=now)
                    legacy_recovery[key]=dict(status='complete',message=f'{n} legacy group(s) reconciled from verified closed MT5 history. Arm Demo to resume.')
                except Exception as exc:
                    message=str(exc)[:180]
                    if info.get('message')!=message:log('instant_demo_legacy_recovery_wait',message)
                    legacy_recovery[key]=dict(status='waiting',message=message,retry_at=now+15)
        active_symbols={instant_demo.group_symbol(g) for g in groups if g.get('outstanding') or g.get('status')!='complete'}
        legacy=instant_fill_events() if any('receipts' not in g and g.get('status')!='complete' for g in groups) else None
        managed=0
        stale=[]
        deferred=[]
        for symbol in sorted(active_symbols):
            try:
                managed+=instant_demo.manage(active.for_symbol(symbol),account,state,write_state,log,legacy_events=legacy)
            except instant_demo.QuoteUnavailable:
                stale.append(symbol)
            except instant_demo.TrailDeferred as exc:
                deferred.append(str(exc))
        if stale:
            raise instant_demo.QuoteUnavailable(', '.join(stale))
        if deferred:
            message=' '.join(deferred)
            instant_demo_status.update(message=message,last_entry_wait=message,last_entry_wait_at=time.time())
            signal_journal.receipt(key,message)
            return
        instant_demo_status['open']=managed
        if had_legacy and not any('receipts' not in g and g.get('status')!='complete' for g in groups):
            msg='Legacy Instant history reconciled from verified closed MT5 records. Arm Demo to resume.'
            legacy_recovery[key]=dict(status='complete',message=msg)
            instant_demo_status.update(message=msg,stop_reason=None,stopped_at=None)
        if not instant_demo_arm:
            # A past timeout remains in the audit log, but no longer describes an active blocker.
            if had_receipt_wait and not any(g.get('status')!='complete' for g in groups):
                instant_demo_status['message']='Previous Instant order receipt verified. Entries remain off. Review controls to resume.'
            return
        closing=[instant_demo.group_symbol(g) for g in groups if g.get('status')=='verifying_close']
        if closing:
            message='Instant armed · verifying MT5 closure for '+', '.join(closing)+'. Both markets retain approvals. Entries held until verified.'
            instant_demo_status['message']=message
            signal_journal.receipt(key,message)
            return
        if any(g.get('status')=='awaiting_confirmation' for g in groups):
            instant_demo_status['message']='Broker accepted an Instant order. Armed, waiting for verified receipt; new entries temporarily held.'
            signal_journal.receipt(key,instant_demo_status['message'])
            return
        if instant_demo_arm.get('resume_pending'):
            if not instant_observer or not premium(account):
                instant_demo_status['message']='Saved batches paused. Waiting for Instant and matching Premium access.'
                return
            instant_demo.guard(active,account)
            resumed=time.time()
            instant_demo_arm.update(at=resumed)
            for lane in instant_demo_arm['permissions'].values():lane['at']=resumed
            signal_journal.arm(key,instant_demo_arm['profile'],resumed,zones=instant_demo_arm['zones'])
            instant_demo_arm.pop('resume_pending')
            log('instant_batches_resumed',{s:l['remaining'] for s,l in instant_demo_arm['permissions'].items()})
        conflict=instant_conflict()
        if conflict:raise RuntimeError(conflict)
        if restart_required:
            raise RuntimeError('Restart active; Instant disarmed.')
        if training_blocks_entries():
            instant_demo_status['message']=TRAINING_WAIT.replace('open positions','open Instant positions')
            signal_journal.receipt(key,instant_demo_status['message'])
            return
        if update_lock.locked():
            message='Instant armed · entries paused during update check. Waiting for a fresh signal.'
            instant_demo_status['message']=message
            signal_journal.receipt(key,message)
            for lane in instant_demo_arm['permissions'].values():
                lane['at']=max(lane['at'],time.time())
            return
        instant_demo.guard(active,account)
        signal_journal.receipt(key)
        if hub_pending(key):
            wait=hub_wait(active,account)
            if wait:
                instant_demo_status['message']=wait
                return
        profile=instant_demo_arm.get('profile','standard')
        if set(instant_demo_arm.get('permissions',{}))!=set(instant_demo.CONTRACTS):
            raise RuntimeError('Missing market allowances. Confirm batches before trading.')
        last_symbol=instant_demo.group_symbol(groups[-1]) if groups else None
        messages=[]
        # One serial worker. Re-read the second market after the first broker call.
        for symbol in sorted(instant_demo.CONTRACTS,key=lambda s:s==last_symbol):
            lane=instant_demo_arm['permissions'][symbol]
            phase=batch_markets(account,groups)[symbol]['phase']
            if phase!='ready':
                note='Managing batch.' if phase=='managing' else 'Waiting for batch approval.'
                signal_journal.market_hold(key,symbol,note)
                messages.append(symbol+' · '+note)
                continue
            if instant_demo_arm.get('loss_brake') is True:
                now=time.time()
                book=state.get('instant_demo_ledger',{}).get(key,{})
                note=brake_reason(account,symbol,instant_demo.flat_time(book,symbol),account_trades,now)
                if note:
                    lane['at']=max(lane['at'],now)
                    signal_journal.market_hold(key,symbol,note)
                    messages.append(symbol+' · '+note)
                    continue
            research=(instant_observer.read_execution() if isinstance(instant_observer,InstantObserver)
                      else instant_observer.read() if instant_observer else {})
            if research.get('enabled') or research.get('batch'):
                raise RuntimeError('Paper batch active; Instant disarmed.')
            scoped={name:{symbol:research[name][symbol]} if symbol in research.get(name,{}) else {}
                    for name in ('candidates','markets')}
            selected_at=time.time()
            armed=max(instant_demo_arm['at'],lane['at'])
            candidate=choose_candidate(scoped,account,armed,selected_at,last_symbol,profile)
            signal_journal.select(key,scoped,profile,candidate,selected_at)
            if not candidate and scoped['markets'] and instant_demo_arm.get('triangle') is True:
                try:
                    from instant_triangle import choose
                    candidate,note=choose(scoped,live_feed.analysis.report,key,profile,armed,selected_at,groups)
                except Exception:
                    candidate,note=None,'Triangle analysis unavailable. Normal signals remain active.'
                instant_demo_arm['triangle_status']=note
            zones=instant_demo_arm.get('zones') is True and profile=='standard'
            if zones:
                market=scoped['markets'].get(symbol,{})
                if not candidate and market.get('zone_signal') and not market.get('candidate'):
                    candidate=choose_candidate({'candidates':{symbol:market['zone_signal']}},
                                               account,armed,selected_at,last_symbol,profile)
                if candidate:
                    candidate=dict(candidate,zone_context=market.get('zone_context'))
            if not candidate:
                messages.append(symbol+' · Waiting for a fresh qualifying signal.')
                continue
            previous_count=len(groups)
            charged=False
            def save_attempt():
                nonlocal charged
                current=state.get('instant_demo_ledger',{}).get(key,{}).get('groups',[])
                if not charged and len(current)>previous_count:
                    new=current[-1]
                    if new.get('sent') and instant_demo.group_symbol(new)==symbol and new['stamp']==candidate['stamp']:
                        # The first accepted child spends exactly one batch, even
                        # if the process exits before confirmation or later children.
                        lane.update(remaining=lane['remaining']-1,id=uuid4().hex,stamp=new['stamp'],at=max(time.time(),new['stamp']))
                        charged=True
                        checkpoint_batches()
                write_state()
            try:
                market=active.for_symbol(symbol)
                if instant_demo_arm.get('real'):
                    try:check_entry_news(market,'limit')
                    except RuntimeError as exc:raise instant_demo.EntryWait(str(exc)) from exc
                message=instant_demo.run(market,account,candidate,
                    armed,market_count(instant_demo_arm,symbol),state,save_attempt,log,profile=profile,
                    independent=True,adaptive=instant_demo_arm.get('adaptive',False),zone_plan=zones,entry_allowed=lambda:premium(account),
                    max_lot=instant_demo_arm.get('max_lot') or (state.get('fixed_lot',0.01) if instant_demo_arm.get('sizing','fixed')=='fixed' else None),
                    group_lots=instant_demo_arm.get('group_lots',instant_demo.DEFAULT_GROUP_LOTS),sizing=instant_demo_arm.get('sizing','fixed'),
                    auto_group=instant_demo_arm.get('auto_group',False),**instant_risk_settings({},instant_demo_arm))
            except instant_demo.EntryWait as exc:
                message='Waiting for a new signal: '+str(exc)[:180]
                if instant_demo_status.get('last_entry_wait')!=message:log('instant_demo_entry_wait',message)
                instant_demo_status.update(last_entry_wait=message,last_entry_wait_at=time.time())
            groups=state.get('instant_demo_ledger',{}).get(key,{}).get('groups',[])
            group=next((g for g in reversed(groups) if instant_demo.group_symbol(g)==symbol),None)
            if charged:
                instant_demo_status['open']+=group['sent'] if group.get('outstanding') else 0
            messages.append(symbol+' · '+message)
            if candidate.get('triangle_close'):instant_demo_arm['triangle_status']='M2 triangle · '+message
            else:signal_journal.finish(key,candidate,message)
            candidate=None
            if group and group['status']!='complete':
                signal_journal.receipt(key,message)
                break
        instant_demo_status['message']=' '.join(messages)
    except instant_demo.QuoteUnavailable as exc:
        # A momentary quote gap during exit management is not a reason to disarm.
        # Broker SL/TP stay in place; retry verified management before any entry.
        instant_demo_status['message']='Instant armed; waiting for fresh quotes to manage positions. '+str(exc)
        signal_journal.receipt(instant_demo.identity(account),instant_demo_status['message'])
    except instant_demo.EntryWait as exc:
        message='Waiting for a new signal: '+str(exc)[:180]
        if instant_demo_status.get('last_entry_wait')!=message:
            log('instant_demo_entry_wait',message)
        instant_demo_status.update(message=message,last_entry_wait=message,last_entry_wait_at=time.time())
    except Exception as exc:
        info=legacy_recovery.get(instant_demo.identity(account),{})
        if str(exc).startswith('Legacy Instant group') and info.get('status')=='waiting':
            stop_instant(('Legacy history reconciliation: '+info['message'])[:200])
        else:
            stop_instant(str(exc)[:200])
    finally:
        if candidate:
            if candidate.get('triangle_close'):
                if instant_demo_arm:instant_demo_arm['triangle_status']='M2 triangle · '+instant_demo_status['message']
            else:signal_journal.finish(key,candidate,instant_demo_status.get('message','Order check ended.'))

def process_demo(account):
    active=scoped_broker('Scalp',account)
    a=broker.mt5.account_info()
    mode=broker.mt5.ACCOUNT_TRADE_MODE_REAL if active is not broker else broker.mt5.ACCOUNT_TRADE_MODE_DEMO
    if not a or a.trade_mode!=mode or (a.login,a.server)!=account or bool(demo_arm.get('real')) and active is broker:
        demo_arm.clear()
        return
    if demo_arm and (demo_arm['account']!=account or not scalp_access().get('enabled')):
        demo_arm.clear()
    if not a.trade_allowed or not broker.mt5.terminal_info().trade_allowed:
        demo_arm.clear()
        return
    for symbol in demo.SYMBOLS:
        # Avoid selecting a closed or unavailable market when it has no owned trades.
        positions=broker.mt5.positions_get(symbol=symbol)
        if positions is None:raise RuntimeError(f'Cannot verify {symbol} exposure.')
        if any(p.magic==demo.MAGIC for p in positions):
            for result in active.for_symbol(symbol).close_expired_patterns(demo.MAGIC,account,scalp_demo=True):
                log('scalp_demo_exit',result)
    if demo_arm:
        if training_blocks_entries():
            snapshot['demo_status']=TRAINING_WAIT.replace('open positions','open Scalp positions')
            return
        wait=hub_wait(active,account)
        if wait:
            snapshot['demo_status']=wait
            return
        snapshot['demo_status']=demo.route(active,account,live_feed.read(),demo_arm['variant'],
                                         demo_arm['at'],state,write_state,log)
    elif training_blocks_entries():
        snapshot['demo_status']=TRAINING_WAIT

ROOT=Path(__file__).resolve().parent
DATA=Path(os.environ.get('AURUM_DATA_DIR') or ROOT/'private')
DATA.mkdir(exist_ok=True)
STATE_FILE=DATA/'state.json'
LOG_FILE=DATA/'events.jsonl'
DEFAULT={'armed':False,'live':False,'risk_percent':0.25,'daily_limit':1.0,
         'max_lots':1.0,'magic':526041,'last_bar':None,'last_account':None,
         'equity_drawdown_limit':DEFAULT_EQUITY_DRAWDOWN_LIMIT,'equity_drawdown_disarm':False,
         'sizing_mode':'fixed','fixed_lot':0.01,'batch_size':4,
         'max_loss_per_day_usd':None,'max_loss_per_batch_usd':None,
         'enforce_percent_risk':False,'enforce_account_open_risk_cap':False,
         'enforce_equity_drawdown_breaker':False}
lock=threading.RLock()
state=DEFAULT.copy()
strategy_book=None
snapshot={'version':VERSION,'connection':'starting','last_error':None,'model':{},'reading':None,'last_action':None,
          'background':os.environ.get('AURUM_BACKGROUND')=='1'}
broker=None
member_lease={}


def premium(account=None):
    from premium_access import active
    current=snapshot.get('account') or {}
    pair=current.get('account'),current.get('server')
    return bool(snapshot.get('connection')=='connected' and current.get('connected') and all(pair)
                and (account is None or pair==account) and active(DATA,f'{pair[1]}:{pair[0]}'))


def member_feed(data):
    # Quote-reader health is not membership status. Report the broker's
    # independently verified pairing even when the quote worker is recovering.
    current=snapshot.get('account') or {}
    pair=(current.get('account'),current.get('server'))
    verified=bool(snapshot.get('connection')=='connected' and current.get('connected') and all(pair))
    entitled=verified and premium(pair)
    allowed=bool(entitled and (data.get('account'),data.get('server'))==pair)
    access=dict(state='granted' if entitled else 'denied' if verified else 'unavailable',
                account=pair[0],server=pair[1])
    result=dict(data,premium_tools=allowed,premium_access=access)
    if allowed:
        result['studio']=studio.view(pair)
        result['studio_demo']=bool(current.get('is_demo'))
        if (result['studio_demo'] and data.get('positions') and isinstance(data.get('sampled_at'),(float,int))
                and not data.get('stale') and not data.get('error')):
            from instant_cards import describe
            groups=state.get('instant_demo_ledger',{}).get(instant_demo.identity(pair),{}).get('groups',[])
            cards=describe(groups,data['positions'],data.get('sampled_at'))
            result['studio_holds']={s:c for s,c in cards.items() if c['strategy']=='studio'}
    if not allowed and data.get('scalp'):
        scalp=data['scalp']
        result['scalp']=dict(scalp,markets={symbol:{k:v for k,v in item.items() if k not in ('trendline','triangle','triangle_levels')}
                             for symbol,item in scalp.get('markets',{}).items()})
    return result


def paired_controls(account):
    if (account and member_lease.get('account')==f"{account['server']}:{account['account']}"
            and member_lease.get('expires',0)>time.monotonic()):
        return member_lease
    return {}
live_feed=None
prospective_observer=None
instant_observer=None
flow_observer=None
prospective_sent={}
prospective_coverage_sent={}
uno_process=None
market_reports={}
account_trades={'error':'Waiting for MT5 account trades.'}
update_lock=threading.Lock()
restart_required=False
history_status={}
training_status={'status':'queued','message':'Expanded training will start when MT5 connects.','results':{}}
pattern_logs={}
TRAINING_WAIT='Training in progress. Managing open positions. New entries wait until training finishes.'

def training_waiting_for_mt5():
    return (training_status.get('status')=='queued'
            and 'when MT5 connects' in (training_status.get('message') or ''))

def training_blocks_entries():
    status=training_status.get('status')
    if status=='running':
        return True
    return status=='queued' and not training_waiting_for_mt5()

def overview_risk_report():
    account=snapshot.get('account') or {}
    delayed=True
    error=None
    remaining=reserved=daily_net=None
    currency=account.get('currency')
    try:
        if snapshot.get('connection')!='connected' or not account.get('connected'):
            raise RuntimeError(snapshot.get('last_error') or 'Waiting for a connected MT5 account.')
        daily=(account_trades or {}).get('daily_realized') or {}
        if daily.get('net') is None or daily.get('balance') is None:
            raise RuntimeError((account_trades or {}).get('error') or 'Daily realized result is delayed.')
        captured=daily.get('captured_at') or 0
        delayed=time.time()-captured>120
        daily_net=float(daily['net'])
        start=float(daily['balance'])-daily_net
        if snapshot.get('overview_reserved') is None:
            raise RuntimeError('Open stop risk is delayed.')
        reserved=float(snapshot['overview_reserved'])
        policy=fixed_usd(state,account)
        remaining=(usd_remaining(policy,account,daily_net,reserved) if policy else
                   start*float(state['daily_limit'])/100+daily_net-reserved)
        if not all(map(isfinite,(start,daily_net,reserved,remaining))) or start<=0:
            raise RuntimeError('Daily loss budget is unavailable.')
    except Exception as exc:
        error=str(exc)
        delayed=True
    return dict(remaining=remaining,reserved=reserved,daily_net=daily_net,currency=currency,
                daily_limit=state.get('daily_limit'),delayed=delayed,error=error,
                updated_at=snapshot.get('overview_risk_at'))

def refresh_overview_risk():
    reserved=None
    try:
        if broker is None or snapshot.get('connection')!='connected':
            raise RuntimeError('Waiting for a connected MT5 account.')
        account=snapshot.get('account') or {}
        reserved=reserved_open_risk(broker.mt5)
        paper=state.get('paper_positions') or []
        if paper:
            reserved+=paper_reserved_risk(broker.mt5,paper,(account.get('account'),account.get('server')))
    except Exception:
        reserved=None
    with lock:
        snapshot['overview_reserved']=reserved
        snapshot['overview_risk_at']=time.time()
        snapshot['overview_risk']=overview_risk_report()

def learning_scores():
    result=dict(main=None,scalp=None,walk_forward=None)
    walk_path=ROOT/'research'/'walk-forward.json'
    if walk_path.exists():
        report=json.loads(walk_path.read_text(encoding='utf8'))
        combined=report.get('combined') or {}
        result['walk_forward']=dict(built_at=report.get('built_at'),verdict=combined.get('verdict'),
            verdict_reason=combined.get('verdict_reason'),summary=combined.get('summary'),
            account=report.get('account'),costs=(report.get('costs') or {}).get('account_type'),
            data=report.get('data'))
        result['main']=report.get('pattern_samples')
    scalp_path=ROOT/'research'/'scalp-gold.json'
    if scalp_path.exists():
        scalp=json.loads(scalp_path.read_text(encoding='utf8'))
        base=scalp.get('base') or {}
        fib_keys=('fib-balanced','fib-deep')
        fib_rows=[base[key] for key in fib_keys if key in base]
        result['scalp']=dict(first=scalp.get('first'),last=scalp.get('last'),candles=scalp.get('candles'),
            archives=scalp.get('archives'),
            fibonacci=dict(trades=sum(row.get('trades',0) for row in fib_rows),
                           net_r=sum(row.get('net_r',0) for row in fib_rows),
                           variants={key:base.get(key) for key in fib_keys}),
            compression=base.get('compression-retest'),
            daily_selector=scalp.get('daily_selector'),
            variants={key:base.get(key) for key in (*fib_keys,'compression-retest')})
    return result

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


def write_state():
    temp=STATE_FILE.with_suffix('.tmp')
    temp.write_text(json.dumps(state,indent=2))
    os.replace(temp,STATE_FILE)

def log(kind,detail):
    record={'time':int(time.time()),'kind':kind,'detail':detail}
    with LOG_FILE.open('a',encoding='utf8') as f:f.write(json.dumps(record,default=str)+'\n')
    snapshot['last_action']=record
    if kind=='order' and prospective_observer is not None:
        try:prospective_observer.submit('fill',dict(detail))
        except Exception:pass

def run_update(pull=False):
    if os.environ.get('AURUM_DESKTOP_INSTALL')=='1':
        return {'message':'Close Aurum and run the new desktop installer to upgrade. Your data stays in place.'}
    global restart_required
    if not update_lock.acquire(blocking=False):
        raise ValueError('A GitHub check or pull is already in progress.')
    try:
        with lock:
            if restart_required:
                return {'message':'Code was updated. Restart Aurum to load it.'}
            if pull and (state['armed'] or demo_arm or instant_demo_arm or instant_demo_status.get('open')):
                raise ValueError('Disarm the bot before pulling code.')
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

def refresh_market_reports(mt5, force=False, checkpoint=None, compute=None):
    def convert_candles(rates,point):
        return [Candle(int(r['time']), float(r['open']), float(r['high']),
                       float(r['low']), float(r['close']), float(r['spread'])*point)
                for r in sorted(rates, key=lambda row: row['time'])]
    def load_candles(symbol, frame, requested, point):
        return convert_candles(closed_rates(mt5,symbol,frame,requested,checkpoint=checkpoint),point)

    for symbol in SUPPORTED_SYMBOLS:
        if checkpoint:checkpoint()
        report_account=None
        stage='account check'
        try:
            report_account=mt5.account_info()
            if not report_account:
                raise RuntimeError('MT5 account is unavailable.')
            info = mt5.symbol_info(symbol)
            if not info or not info.point or not mt5.symbol_select(symbol, True):
                raise RuntimeError(f'{symbol} is unavailable on this account.')
            stage='M15 candle sync'
            clock=read_candle_clock(mt5,symbol)
            last=clock['closed_open']
            previous = market_reports.get(symbol, {})
            rebuilt=False
            pair=(report_account.login,report_account.server)
            same=(not force and previous.get('last') == last
                  and (previous.get('account'),previous.get('server'))==pair)
            probe_due=same and time.time()>=previous.get('history_probe_after',0)
            more=False
            if probe_due:
                frames=(previous.get('broker_history_coverage') or {}).get('frames',{})
                more=main_history_has_older(mt5,symbol,frames,pair,checkpoint)
            if same and not more:
                report = previous.copy()
                if probe_due:report['history_probe_after']=time.time()+300
            else:
                frames={}
                def deep_candles(name,frame,requested):
                    nonlocal stage
                    stage=name+' history'
                    rates,frames[name]=main_history_rates(mt5,symbol,frame,requested,checkpoint,pair)
                    return convert_candles(rates,info.point)
                candles = deep_candles('M15',mt5.TIMEFRAME_M15,175392)
                hourly = deep_candles('H1',mt5.TIMEFRAME_H1,43848)
                four_hourly = deep_candles('H4',mt5.TIMEFRAME_H4,11040)
                stage='M15, H1 and H4 analysis'
                report = (compute(analyze,candles,hourly,four_hourly,symbol=symbol) if compute
                          else analyze(candles,hourly,four_hourly,symbol=symbol))
                report['broker_history_coverage']={
                    'terminal_maxbars':getattr(mt5.terminal_info(),'maxbars',None),
                    'requested_m15':175392,'loaded_m15':len(candles),
                    'analyzed_m15':report['candles'],
                    'loaded_m15_first':candles[0].time if candles else None,
                    'loaded_h1':len(hourly),'loaded_h4':len(four_hourly),'frames':frames}
                report['history_probe_after']=time.time()+300
                report.update(account=int(report_account.login),server=report_account.server)
                report['built_at'] = time.time()
                rebuilt=True
            after=mt5.account_info()
            if not after or (after.login,after.server)!=(report_account.login,report_account.server):
                raise RuntimeError('MT5 account changed during candle analysis.')
            stage='candle verification'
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
                        status = 'MT5 is connected to a real account. This paper trial is unavailable on this account.'
                    elif mode == getattr(mt5,'ACCOUNT_TRADE_MODE_CONTEST',1):
                        status = 'MT5 is connected to a contest account. This paper trial is unavailable on this account.'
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
                stage='saving analysis'
                folder=DATA/'training'
                folder.mkdir(exist_ok=True)
                saved=folder/(symbol+'-outcomes.json')
                temporary=saved.with_suffix('.tmp')
                temporary.write_text(json.dumps(report,indent=2),encoding='utf8')
                os.replace(temporary,saved)
            if rebuilt:
                try:
                    from main_trendline import supply
                    supply(symbol,(int(after.login),after.server),candles,hourly)
                except Exception:
                    pass  # Research must never block an execution decision.
            tick = mt5.symbol_info_tick(symbol)
            report['quote'] = dict(time=int(tick.time), bid=float(tick.bid), ask=float(tick.ask)) if tick else None
        except Exception as exc:
            detail=str(exc)[:180] if isinstance(exc,(RuntimeError,ValueError)) else type(exc).__name__
            report={'error':f'{symbol} · {stage} · {detail}', 'failed_stage':stage}
            if report_account:
                report.update(account=int(report_account.login),server=report_account.server)
        with lock:
            market_reports[symbol] = report
        if checkpoint:checkpoint()

def history_ready(pair):
    account=snapshot.get('account') or {}
    if (not instant_observer or not broker or not account.get('is_demo') or not premium(pair)
            or (account.get('account'),account.get('server'))!=pair):
        raise ValueError('Keep Premium connected to the matching MT5 demo account.')
    if state.get('armed') or state.get('live') or demo_arm or instant_demo_arm:
        raise ValueError('Disarm all engines before training from MT5 history.')
    key=instant_demo.identity(pair)
    groups=state.get('instant_demo_ledger',{}).get(key,{}).get('groups',[])
    if (instant_demo_status.get('open') or hub_pending(key)
            or any(g.get('outstanding') or g.get('status')!='complete' for g in groups)):
        raise ValueError('Wait for existing positions and broker confirmations to finish.')
    if restart_required:raise ValueError('Restart Aurum before training.')


def finish_history(status,message):
    with lock:
        history_status.update(status=status,message=message,finished_at=time.time())
        if signal_journal.archive and status in ('completed','partial'):
            signal_journal.archive.save_review(history_status)
        training_status.update(status=status,message=message,finished_at=time.time())


def run_history(mt5,pair):
    from instant_history import train_market,verify_terminal
    adaptive=history_status.get('kind')=='adaptive_exit'
    if adaptive:
        from adaptive_exit import train_market
    def guard():
        with lock:history_ready(pair)
        verify_terminal(mt5,pair)
    def progress(message):
        with lock:
            history_status['message']=training_status['message']=message
    try:
        guard()
        day=int(time.time()//86400)
        reports={}
        for symbol,worker in instant_observer.markets.items():
            guard()
            reports[symbol]=train_market(mt5,pair,worker,day,guard,progress)
            with lock:history_status['results']=dict(reports)
        partial=any(not r['ticks'] or r['failed_hours'] for r in reports.values())
        finish_history('partial' if partial else 'completed',
            'History review finished with missing data. Check each market.' if partial
            else ('Adaptive exit benchmark complete. No execution settings changed.' if adaptive
                  else 'Superficial history review complete. See validation for each market.'))
    except Exception as exc:
        finish_history('failed','History review stopped. '+str(exc)[:180])


def run_training(mt5, checkpoint=None):
    with lock:
        if training_status['status']!='queued':
            return
        pair=history_status.get('pair') if history_status.get('status')=='queued' else None
        if pair:
            history_status['status']=training_status['status']='running'
        else:
            training_status.update(status='running',message='Loading Exness history.',results={})
    if pair:
        return run_history(mt5,pair)
    failures=[]
    for symbol in SUPPORTED_SYMBOLS:
        with lock:
            training_status['message']=f'Training {symbol} on available H1 history.'
        try:
            report=train_hourly(mt5,symbol,DATA/'training',checkpoint=checkpoint)
        except Exception as exc:
            report={'error':str(exc)}
            failures.append(symbol)
        with lock:
            training_status['results'][symbol]=report
    with lock:
        training_status['message']='Rebuilding M15 models with H1 and H4 context.'
    refresh_market_reports(mt5,force=True,checkpoint=checkpoint)
    with lock:
        unqualified=[]
        for symbol, report in market_reports.items():
            training_status['results'][symbol]['analyzer']={
                key:report.get(key) for key in ('error','candles','first','last','model','broker_history_coverage')
            }
            training_status['results'][symbol]['analyzer']['outcomes']=[
                {'name':s['name'], 'model':s['outcome_model'], 'holdout':s['holdout'],'readiness':training_readiness(s)}
                for s in report.get('strategies',[])
            ]
            if report.get('error') and symbol not in failures:
                failures.append(symbol)
            rules=strategy_book.active()['rules'] if strategy_book else {}
            if rules.get('engine')=='patterns' and symbol in rules.get('symbols',SUPPORTED_SYMBOLS):
                from strategies import enabled_setups_for
                allowed=set(enabled_setups_for(rules,symbol))
                eligible=[s for s in report.get('strategies',[]) if s['name'] in allowed]
                if eligible and not any(training_readiness(s)['model_ready'] and s.get('holdout',{}).get('trades',0)>0 for s in eligible):
                    unqualified.append(symbol)
        message=('Some training failed. Review each market below.' if failures else
                 'Training processed; no validated recent Main entries for '+', '.join(unqualified)+'. Review Signals.' if unqualified else
                 'Training completed using available Exness candles.')
        training_status.update(status='partial' if failures or unqualified else 'completed',finished_at=time.time(),message=message)

def submit_studio(pair,status,rule,candidate):
    # Only called by the serial broker owner, after urgent order management.
    key=instant_demo.identity(pair)
    if not (status.get('is_demo') and status.get('trade_allowed') and premium(pair)):
        raise ValueError('An enabled paired MT5 demo terminal and Premium are required.')
    controls=paired_controls(dict(server=pair[1],account=pair[0]))
    if (state.get('armed') or state.get('live') or state.get('hub_demo') or demo_arm or instant_demo_arm
            or controls.get('main') or controls.get('scalp')
            or hub_pending(key)):
        raise ValueError('Finish other broker activity and disarm the engines before approving.')
    if training_status['status'] in ('queued','running') or restart_required or update_lock.locked():
        raise ValueError('Wait until training, updates and restarts finish.')
    prefs=state.get('instant_demo_preferences',{}).get(key,{})
    policy=instant_risk_settings({},prefs)
    # Never opt the chart into an elevated daily allowance or larger lots.
    policy.update(demo_budget=None,auto_reduce=False)
    lots=rule.get('lots',.01)
    cap=min(prefs.get('max_lot') or instant_demo.DEFAULT_POSITION_LIMIT,
            prefs.get('group_lots') or instant_demo.DEFAULT_GROUP_LOTS,state.get('max_lots',.01))
    if lots>cap:
        raise ValueError(f'The requested {lots:g} lots exceed the current {cap:g} lot cap.')
    if rule['shape']!='position' and candidate['price']<=candidate['distance']:
        raise ValueError('Choose a smaller stop distance.')
    def allowed():
        if time.time()>=rule['deadline']:
            raise instant_demo.EntryWait('Chart approval timed out.')
        return premium(pair)
    return instant_demo.run(broker.for_symbol(candidate['symbol']),pair,candidate,rule['armed'],1,
        state,write_state,log,max_lot=lots,group_lots=lots,sizing='fixed',entry_allowed=allowed,**policy)


def pause_instant_link(exc):
    """Only a verified offline status can pause an existing in-memory grant."""
    if not isinstance(exc,TerminalOffline) or not instant_demo_arm:return False
    if not instant_demo_arm.get('link_paused'):
        instant_demo_arm['link_paused']=True
        remaining=', '.join(f"{s} {lane['remaining']}" for s,lane in instant_demo_arm['permissions'].items())
        message=f'MT5 offline. Batches remaining · {remaining}. Waiting for the same demo account and fresh signals.'
        instant_demo_status.update(message=message)
        signal_journal.receipt(instant_demo.identity(instant_demo_arm['account']),message)
        log('instant_link_paused',message)
    return True


def service_instant_cycle():
    """One broker owner for all engines, including urgent Instant entry/exit checks."""
    status=broker.status()
    if status['connected'] is False:raise TerminalOffline('MT5 terminal is disconnected.')
    if not status['connected']:raise RuntimeError('Cannot verify MT5 connection.')
    with lock:
        pair=(status['account'],status['server'])
        verify_scalper_sessions(status)
        if instant_demo_arm and not instant_demo_arm.get('real') and status.get('account_type')=='real':
            stop_instant('Demo approvals cannot transfer to real accounts.')
        if instant_demo_arm.get('link_paused') or instant_demo_arm.get('resume_pending'):
            if pair!=instant_demo_arm['account'] or not status.get('is_demo') or not status.get('trade_allowed'):
                stop_instant('Reconnect requires the same trade-enabled MT5 demo account.')
            else:
                # Refresh the verified pairing before process_instant checks Premium.
                # Keep counts and receipt IDs. No pre-disconnect candidate can fire.
                snapshot.update(connection='connected',account=status,last_error=None)
                restored_link=instant_demo_arm.pop('link_paused',False)
                instant_demo_arm['at']=max(instant_demo_arm['at'],time.time())
                for lane in instant_demo_arm['permissions'].values():
                    lane['at']=max(lane['at'],instant_demo_arm['at'])
                if restored_link:log('instant_link_restored','Rechecking permissions, exposure and receipts before new signals.')
        if hub_pending(instant_demo.identity(pair)) and status['trade_allowed']:
            receipt_broker=scoped_broker('Scalp',pair)
            if real_authority(status):hub_wait(broker,pair,real_main=True)
            elif status.get('is_demo') or receipt_broker is not broker:hub_wait(receipt_broker,pair)
        process_instant(pair)
        if studio.items:
            try:
                if not status.get('is_demo') or not live_feed:
                    studio.clear()
                else:
                    studio.cycle(pair,live_feed.read_quotes(),time.time(),
                                 lambda rule,candidate:submit_studio(pair,status,rule,candidate))
            except Exception:
                studio.clear()  # A broken drawing must never stop broker management.
    return status


def worker(symbol,stop=None):
    global broker
    cached_key=None
    bars=[]
    model={}
    readings=[]
    account_poll=0
    cpu=ThreadPoolExecutor(max_workers=1,thread_name_prefix='aurum-analysis')
    priority=PriorityCycle(signal_journal.wake,service_instant_cycle)
    def compute(fn,*args,**kwargs):return priority.compute(cpu,fn,*args,**kwargs)
    while stop is None or not stop.is_set():
        try:
            if broker is None:broker=MT5Broker(symbol)
            broker.usd_policy=lambda a:fixed_usd(state,a)
            broker.entry_gate=hub_gate
            broker.real_authority=real_authority
            broker.demo_cap=lambda pair:instant_demo.demo_cap(state,pair)
            # Always give the broker's urgent lane the first check, including
            # when a 90-day account history refresh is due.
            status=priority.checkpoint(force=True)
            if live_feed is not None:
                live_feed.capture_from_broker(broker.mt5,(status['account'],status['server']))
            priority.checkpoint()
            if time.monotonic()-account_poll>10:
                refresh_account_trades(broker.mt5,checkpoint=priority.checkpoint,compute=compute)
                refresh_overview_risk()
                account_poll=time.monotonic()
            priority.checkpoint()
            with lock:
                pair=(status['account'],status['server'])
                update_size_cache(pair)
            priority.checkpoint()
            run_training(broker.mt5,checkpoint=priority.checkpoint)
            refresh_overview_risk()
            status=broker.status()
            checked_at=time.monotonic()
            if not status['connected']:raise RuntimeError('MT5 disconnected during training.')
            recent=broker.mt5.copy_rates_from_pos(symbol,broker.mt5.TIMEFRAME_H1,1,1)
            key=(status['account'],status['server'],int(recent[0]['time']) if recent is not None and len(recent) else None)
            if key!=cached_key:
                bars=broker.bars(checkpoint=priority.checkpoint)
                readings,model=compute(inspect,bars)
                verified=broker.status()
                if not verified['connected'] or (verified['account'],verified['server'])!=key[:2]:
                    raise RuntimeError('MT5 account changed during H1 analysis.')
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
                snapshot.update(connection='connected',last_error=None,account=status,main_checked_at=checked_at,
                                bars=len(bars),last_close=bars[-1].close if bars else None,
                                last_bar=bars[-1].time if bars else None,model=model,
                                reading=vars(current) if current else None,decision=decision,
                                execution_engine=strategy['rules'].get('engine','h1'),
                                execution_symbols=(strategy['rules'].get('symbols',list(SUPPORTED_SYMBOLS))
                                    if strategy['rules'].get('engine')=='patterns' else [symbol]))
                if real_session.get('identity')!=real_identity(status) or not status.get('trade_allowed'):
                    real_session.clear()
                if state['live'] and (not status['trade_allowed'] or
                        (state['armed'] and status.get('account_type')=='real' and not real_authority(status,True))):
                    demo_arm.clear()
                    state['armed']=False
                    state['live']=False
                    write_state()
                    log('blocked','MT5 live trading permission was removed. Bot disarmed.')
                account_id=f"{status['server']}:{status['account']}:{status['symbol']}:{status.get('account_type')}"
                if state['last_account']!=account_id:
                    demo_arm.clear()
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
                               rules=strategy['rules'],expected_account=(status['account'],status['server']),
                               **risk_kwargs(broker,state,(status['account'],status['server'])))
                            if result.get('mode')=='paper':
                                record_paper_fill(state,(status['account'],status['server']),symbol,
                                                  latest.direction,result,bars[-1].time)
                                write_state()
                            log('order',{**decision,**result})
                        except Exception as exc:
                            log('blocked',{**decision,'broker_reason':str(exc)})
                    else:
                        log('decision',{**decision,'armed':state['armed']})
            priority.checkpoint()
            refresh_market_reports(broker.mt5,checkpoint=priority.checkpoint,compute=compute)
            if live_feed is not None:
                live_feed.capture_from_broker(broker.mt5,(status['account'],status['server']))
            priority.checkpoint()
            with lock:
                strategy=strategy_book.active()
                account=(status['account'],status['server'])
                # Disarming blocks new entries only. Timed management of positions
                # already open continues, including after a disarmed restart.
                try:
                    manage_paper_positions(broker,state,account,write_state,log)
                except Exception as exc:
                    if pattern_logs.get('paper-exit')!=str(exc):
                        log('blocked',{'reason':str(exc),'engine':'paper'})
                        pattern_logs['paper-exit']=str(exc)
                try:
                    check_drawdown(status,broker.day_net(),
                        state.get('equity_drawdown_limit',DEFAULT_EQUITY_DRAWDOWN_LIMIT),
                        state.get('equity_drawdown_disarm',False),fixed_usd(state,status))
                    snapshot.pop('drawdown_reason',None)
                except DrawdownLimit as exc:
                    snapshot['drawdown_reason']=str(exc)
                    if exc.disarm and (state['armed'] or state['live']):
                        state['armed']=False
                        state['live']=False
                        write_state()
                        log('blocked',str(exc)+' Bot disarmed.')
                    elif pattern_logs.get('drawdown')!=str(exc):
                        log('blocked',str(exc))
                        pattern_logs['drawdown']=str(exc)
                except Exception as exc:
                    snapshot['drawdown_reason']=str(exc)
                if status.get('trade_allowed') and (status.get('account_type')!='real' or real_authority(status)):
                    if state.get('hub_demo') and state.get('live'):
                        if state['hub_demo']!=instant_demo.identity(account):raise RuntimeError('Main Demo account changed.')
                        broker.check_demo(account)
                    for market in SUPPORTED_SYMBOLS:
                        try:
                            adapter=broker.for_symbol(market)
                            for result in adapter.close_expired_patterns(state['magic'],account):
                                log('exit',{'symbol':market,'engine':'patterns',**result})
                            news=None
                            try:
                                from live_brain import calendar as live_calendar
                                news=live_calendar(DATA/'news_calendar_cache.json')
                            except Exception:
                                news=None
                            for result in adapter.manage_pattern_exits(
                                    state['magic'],account,DATA/'pattern_exit_state.json',
                                    news_flatten=bool(NEWS_BLACKOUT_ENABLED and NEWS_FLATTEN),
                                    calendar=news):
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
                    state.setdefault('paper_positions',[])
                    for market in strategy['rules'].get('symbols',list(SUPPORTED_SYMBOLS)):
                        try:
                            adapter=broker.for_symbol(market)
                            execution_settings=state
                            if not state['armed'] and not state['live'] and paired_controls(current_status).get('main'):
                                state.setdefault('pattern_attempts',{})
                                execution_settings=dict(state,armed=True,live=False)
                            brain=None
                            try:
                                candles=hourly=four=None
                                if market=='XAUUSDm':
                                    candles=candles_from_mt5(adapter)
                                    hourly_raw=adapter.mt5.copy_rates_from_pos(market,adapter.mt5.TIMEFRAME_H1,1,80)
                                    four_raw=adapter.mt5.copy_rates_from_pos(market,adapter.mt5.TIMEFRAME_H4,1,40)
                                    from analyzer import Candle
                                    def _bars(raw, point):
                                        rows=[]
                                        for bar in (() if raw is None else raw):
                                            rows.append(Candle(int(bar['time']), float(bar['open']), float(bar['high']),
                                                               float(bar['low']), float(bar['close']),
                                                               float(bar['spread'])*point))
                                        return rows
                                    point=adapter.mt5.symbol_info(market).point
                                    hourly=_bars(hourly_raw, point)
                                    four=_bars(four_raw, point)
                                brain=brain_snapshot(DATA,candles,hourly,four)
                                snapshot['brain']=brain
                            except Exception as exc:
                                snapshot['brain']={'error':str(exc)}
                            if (market=='XAUUSDm' and current_status.get('account_type')=='real'
                                    and execution_settings['live'] and execution_settings['armed']
                                    and (not brain or 'blocks_entries' not in (brain.get('news') or {}))):
                                raise RuntimeError('Gold entry blocked. News and strategy checks are unavailable.')
                            result=run_pattern(adapter,market_reports.get(market),account,strategy['rules'],
                                               execution_settings,write_state,
                                               lambda kind,detail:log(kind,{'strategy_id':strategy['id'],**detail}),
                                               feedback=snapshot.get('feedback'),revision=strategy['id'],
                                               brain=brain)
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
                try:
                    process_demo(account)
                except Exception as exc:
                    snapshot['demo_status']=str(exc)
                    if demo_arm:
                        demo_arm.clear()
                        log('scalp_demo_stopped',str(exc))
            # The previous unconditional sleep could cost an entire second.
            # Fresh 6/6 publications now wake this same broker owner immediately.
            priority.idle(1.)
        except Exception as exc:
            if live_feed is not None:
                live_feed.clear_fallback()
            with lock:
                demo_arm.clear()
                studio.clear()
                real_session.clear()
                verify_scalper_sessions({})
                paused=pause_instant_link(exc)
                waiting_for_terminal=broker is None and instant_demo_arm.get('resume_pending')
                if not paused and not waiting_for_terminal and (instant_demo_arm or instant_demo_status.get('open')):
                    stop_instant('MT5 connection interrupted; demo entries disarmed. '+str(exc)[:140])
                if state['armed'] or state['live']:
                    state['armed']=False
                    state['live']=False
                    write_state()
                snapshot.update(connection='error',last_error=str(exc),account=None,decision=None,reading=None)
                snapshot.pop('feedback',None)
                if history_status.get('status') in ('queued','running'):
                    finish_history('failed','MT5 disconnected. Reconnect before retrying history training.')
                elif training_status['status']=='running':
                    training_status.update(status='failed',message=str(exc))
                market_reports.clear()
                cached_key=None
                account_trades.clear()
                account_trades['error']='MT5 is disconnected. Waiting for fresh account trades.'
            if broker is not None and not paused:
                try:broker.close()
                except Exception:pass
                broker=None
            time.sleep(1)
    cpu.shutdown(wait=True,cancel_futures=True)

def m15_selection(report,symbol,active,account,feedback,now=None):
    rules=active.get('rules',{})
    if rules.get('engine')!='patterns' or symbol not in rules.get('symbols',SUPPORTED_SYMBOLS):
        return dict(setup=None,reason='The active strategy does not use M15 entries for this market.')
    if not account or not account.get('connected'):
        return dict(setup=None,reason='Waiting for the connected MT5 account.')
    if not report.get('timing'):
        return dict(setup=None,reason='Waiting for verified M15 candle timestamps.')
    from strategies import enabled_setups_for
    chosen,reason=choose_pattern(report,(account['account'],account['server']),now,
                                 rules.get('include_retests',False),feedback,active['id'],symbol,rules.get('motif_guards',{}).get(symbol),
                                 enabled_setups_for(rules,symbol))
    return dict(setup=chosen['name'] if chosen else None,reason=reason)


def main_execution_status(report,symbol,active):
    """Join only the matching account, strategy revision and candle to Main's worker decision."""
    a=snapshot.get('account') or {}
    pair=(a.get('account'),a.get('server'))
    if not a.get('connected') or snapshot.get('connection')!='connected' or pair!=(report.get('account'),report.get('server')):
        return dict(mode='Unavailable',reason='Waiting for verified MT5 account and current analysis.')
    rules=active.get('rules',{})
    if rules.get('engine')!='patterns' or symbol not in rules.get('symbols',SUPPORTED_SYMBOLS):
        return dict(mode='Research only',reason='This market is not enabled in the active M15 strategy.')
    armed=bool(state.get('armed') or (not state.get('live') and paired_controls(a).get('main')))
    if not armed:return dict(mode='Disarmed',reason='Main is monitoring signals only. No broker entries are authorized.')
    mode=('MT5 Demo' if state.get('hub_demo')==instant_demo.identity(pair) else 'MT5 broker') if state.get('live') else 'Paper'
    decision=next((d for d in snapshot.get('pattern_decisions',[]) if d.get('symbol')==symbol
                   and d.get('bar')==report.get('last') and d.get('strategy_id')==active.get('id')
                   and (d.get('account'),d.get('server'))==pair and d.get('armed')==armed
                   and d.get('execution_mode')==('broker' if state.get('live') else 'paper')),None)
    if not decision:return dict(mode=mode,reason='Waiting for the order worker to evaluate this M15 candle.')
    reason=decision.get('reason','Waiting for an entry decision.')
    if decision.get('mode')=='paper':reason='Paper order evaluated. No MT5 order was submitted.'
    elif decision.get('mode')=='live':reason='MT5 accepted an order request. Check Trades for confirmed executions.'
    return dict(mode=mode,reason=reason,blocked=bool(decision.get('blocked')),bar=decision['bar'])


BOT_SOURCES=('Aurum Main','Aurum Scalp','Aurum Instant Scalp')


def demo_history_context(trades):
    a=snapshot.get('account') or {}
    pair=(a.get('account'),a.get('server'))
    if (not all(pair) or not a.get('is_demo') or not a.get('connected') or
            snapshot.get('connection')!='connected' or trades.get('error') or
            pair!=(trades.get('account'),trades.get('server'))):
        return None
    key=instant_demo.identity(pair)
    return dict(account=key,starts=state.get('demo_review_starts',{}).get(key,{}))


def update_demo_history(body):
    # Called under the host lock. Never touch the execution ledger or permissions.
    context=demo_history_context(account_trades)
    now=time.time()
    if (not context or body.get('account')!=context['account'] or
            not 0<=now-account_trades.get('updated_at',0)<=20 or
            body.get('starts')!=context['starts']):
        raise ValueError('Refresh Trades and confirm the current demo account and review dates.')
    source=body.get('source')
    if source not in (*BOT_SOURCES,'all') or body.get('action') not in ('reset','restore'):
        raise ValueError('Select a bot and a review action.')
    starts=dict(context['starts'])
    for name in BOT_SOURCES if source=='all' else (source,):
        if body['action']=='reset':
            starts[name]=int(now*1000)
        else:
            starts.pop(name,None)
    previous=state.get('demo_review_starts')
    state['demo_review_starts']={**(previous or {}),context['account']:starts}
    try:
        write_state()
    except Exception:
        if previous is None:
            state.pop('demo_review_starts',None)
        else:
            state['demo_review_starts']=previous
        raise
    return dict(ok=True)


def demo_history_summary(context,rows):
    if rows is None:
        return dict(context,results=None)
    results={}
    for source,symbol,closed,net in rows:
        if source not in BOT_SOURCES or closed<=context['starts'].get(source,0):
            continue
        totals=results.setdefault(source,{}).setdefault(symbol,dict(count=0,wins=0,losses=0,net=0.))
        totals['count']+=1
        totals['wins']+=int(net>0)
        totals['losses']+=int(net<0)
        totals['net']+=net
    return dict(context,results=results)


def refresh_account_trades(mt5,checkpoint=None,compute=None):
    global account_trades
    try:
        report=trade_snapshot(mt5,state['magic'],state.get('instant_demo_ledger'),compute=compute)
    except Exception as exc:
        report={'error':str(exc)}
    if checkpoint:checkpoint()
    if 'account' in report:
        try:
            feedback=sync_feedback(mt5,LOG_FILE,report['account'],report['server'],report['currency'],int(time.time()),checkpoint=checkpoint)
        except Exception as exc:
            previous=snapshot.get('feedback') or {}
            same=(previous.get('account'),previous.get('server'))==(report['account'],report['server'])
            feedback={**(previous if same else {}),'account':report['account'],'server':report['server'],
                      'groups':previous.get('groups',[]) if same else [],'error':str(exc)}
        with lock:
            snapshot['feedback']=feedback
    with lock:
        account_trades=report

def dashboard_feed(reader,view):
    """Keep full reports for legacy clients. Only project copies of worker data."""
    if not reader:return {'error':'Live reader is starting.'}
    if view=='quotes':
        data=dict(reader.read_quotes(),server_time=time.time())
    else:
        data=reader.read()
    result=member_feed(label_live_positions(data,state['magic']))
    fields={'instant':{'triangle_levels'},'accountTrades':{'regime'},
            'trendline':{'trendline','trendline_current'}}
    scalp=result.get('scalp')
    if (view in fields or view=='scalp') and scalp and 'markets' in scalp:
        def project(report):
            if view=='scalp':
                return {k:v for k,v in report.items() if k not in ('trendline','triangle','triangle_levels')}
            return {k:report[k] for k in fields[view] if k in report}
        result['scalp']=dict(scalp,markets={k:project(v) for k,v in scalp['markets'].items()})
    return result


def accepts_gzip(header):
    for part in header.lower().split(','):
        name,*params=part.strip().split(';')
        if name.strip()!='gzip':continue
        for param in params:
            key,_,value=param.partition('=')
            if key.strip()=='q':
                try:return 0<float(value)<=1
                except ValueError:return False
        return True
    return False


@lru_cache(maxsize=4)
def compressed_asset(path,mtime_ns,size):
    return gzip.compress(path.read_bytes(),compresslevel=5,mtime=0)


class Handler(BaseHTTPRequestHandler):
    def dashboard_asset(self,name,content_type):
        path=ROOT/name
        compressed=accepts_gzip(self.headers.get('Accept-Encoding',''))
        stat=path.stat()
        body=compressed_asset(path,stat.st_mtime_ns,stat.st_size) if compressed else path.read_bytes()
        self.send_response(200)
        self.send_header('Vary','Accept-Encoding')
        if compressed:self.send_header('Content-Encoding','gzip')
        self.send_header('Content-Type',content_type+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(body)))
        self.send_header('X-Content-Type-Options','nosniff')
        if name=='dashboard.html':
            self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'")
        self.end_headers()
        self.wfile.write(body)

    def reply(self,status,payload):
        body=json.dumps(payload,default=str,separators=(',',':')).encode()
        self.send_response(status)
        if getattr(self,'phone_cookie_header',None):self.send_header('Set-Cookie',self.phone_cookie_header)
        if getattr(self,'phone_access',False):self.send_header('X-Aurum-Controls','private')
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(body)))
        self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(body)
    def authorized(self):
        if 'X-Admin-Token' in self.headers:
            return bool(TOKEN and hmac.compare_digest(self.headers.get('X-Admin-Token',''),TOKEN))
        return (mobile_controls.single(self.headers,'X-Aurum-Session')=='phone'
                and mobile_controls.phone_session(self,TOKEN))
    def require_session(self):
        if self.authorized():return True
        # HTTP/1.0 closes after the reply. Windows resets the socket if POST
        # bytes are still unread, which hides the 401/503 from the client.
        if self.command=='POST':self.discard_request_body()
        if getattr(self,'owner_lookup_delayed',False):
            self.reply(503,{'error':'Waiting for private phone identity. Retry shortly.'})
        else:self.reply(401,{'error':'Enter the admin token.'})
        return False
    def discard_request_body(self):
        try:length=int(self.headers.get('Content-Length','0'))
        except ValueError:return
        remaining=min(max(length,0),65536)
        while remaining:
            chunk=self.rfile.read(remaining)
            if not chunk:break
            remaining-=len(chunk)
    def json_body(self):
        length=int(self.headers.get('Content-Length','0'))
        if length>16384:raise ValueError('Request too large.')
        return json.loads(self.rfile.read(length))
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
        if path=='/studio.js':return self.dashboard_asset('studio.js','text/javascript')
        if path=='/studio.css':return self.dashboard_asset('studio.css','text/css')
        if path=='/aurum-bot.js':return self.dashboard_asset('aurum-bot.js','text/javascript')
        if path=='/dashboard.js':return self.dashboard_asset('dashboard.js','text/javascript')
        if path=='/':return self.dashboard_asset('dashboard.html','text/html')
        if not self.require_session():return
        self.phone_access=mobile_controls.private_owner(self,write=False)
        if path=='/api/flow':
            self.reply(200,flow_observer.read() if flow_observer else dict(enabled=False,status='Flow research unavailable.'))
            return
        if path=='/api/scalp-research':
            report=ROOT/'research'/'scalp-gold.json'
            self.reply(200,json.loads(report.read_text(encoding='utf8')) if report.exists() else {})
            return
        if path=='/api/studio':
            args=parse_qs(urlparse(self.path).query)
            a=snapshot.get('account') or {}
            pair=a.get('account'),a.get('server')
            if not premium(pair):
                self.reply(403,{'error':'Check Premium and the paired terminal.'});return
            try:
                rows=chart_studio.history(pair,args['symbol'][0],int(args.get('after',['0'])[0]),
                                          deep=args.get('deep')==['1'])
                self.reply(200,dict(account=instant_demo.identity(pair),bars=rows,server_time=time.time()))
            except (ValueError,KeyError,sqlite3.Error):
                self.reply(400,{'error':'Chart history unavailable. Retrying.'})
            return
        if path=='/api/live':
            view=parse_qs(urlparse(self.path).query).get('view',[''])[0]
            self.reply(200,dashboard_feed(live_feed,view))
            return
        if path in ('/api/instant-scalp','/api/trendline-main') and not premium():
            self.reply(403,{'error':'Active Premium and a matching paired terminal are required.'})
            return
        if path=='/api/instant-decisions':
            try:
                args=parse_qs(urlparse(self.path).query)
                symbol=args['symbol'][0]
                before=float(args['before'][0])
                if symbol not in instant_demo.CONTRACTS or not 0<before<float('inf'):raise ValueError
            except (KeyError,ValueError,TypeError):
                self.reply(400,{'error':'Invalid history cursor.'});return
            with lock:
                a=snapshot.get('account') or {}
                pair=a.get('account'),a.get('server')
                if not all(pair) or not premium(pair):
                    self.reply(403,{'error':'Matching Premium account required.'});return
                key=instant_demo.identity(pair)
                groups=list(state.get('instant_demo_ledger',{}).get(key,{}).get('groups',[]))
            rows=signal_journal.read(key,groups,time.time(),symbol=symbol,before=before,limit=181)[symbol]
            self.reply(200,dict(account=key,symbol=symbol,rows=rows[:180],more=len(rows)>180))
            return
        if path=='/api/instant-scalp':
            research=instant_observer.read() if instant_observer else {'status':'Research unavailable.','enabled':False,'count':3}
            self.reply(200,instant_modes(research))
            return
        if path=='/api/updates':
            try:self.reply(200,run_update())
            except (ValueError,OSError) as exc:self.reply(400,{'error':str(exc)})
            return
        if path=='/api/trendline-main':
            from main_trendline import dashboard
            with lock:
                a=snapshot.get('account') or {}
                pair=(a.get('account'),a.get('server'))
                if not premium(pair):
                    self.reply(403,{'error':'Premium unavailable for this account.'})
                    return
                markets=dashboard(pair) if all(pair) else {}
                valid={s:r for s,r in markets.items() if
                       (market_reports.get(s,{}).get('account'),market_reports.get(s,{}).get('server'))==pair and
                       (r.get('error') or market_reports[s].get('last')==r.get('as_of',0)-900)}
            self.reply(200,dict(account=pair[0],server=pair[1],markets=valid))
            return
        if path=='/api/trades':
            with lock:
                trades=dict(account_trades)
                context=demo_history_context(trades)
            rows=trades.pop('_closed_rows',None)
            if context:
                trades['demo_review']=demo_history_summary(context,rows)
            try:
                from trade_review import contextualize
                trades=contextualize(trades)
            except Exception:
                pass  # A missing research cache does not block account history.
            self.reply(200,trades)
            return
        meters={}
        if path=='/api/engine-hub' and isinstance(instant_observer,InstantObserver):
            # Read only the two readiness meters without opening research archives.
            for symbol,item in instant_observer.read_execution()['markets'].items():
                ready=item.get('readiness') or {}
                meters[symbol]=dict(readiness={k:ready.get(k) for k in ('available','evaluated','passed','as_of')})
        with lock:
            if path=='/api/engine-hub':
                a=snapshot.get('account') or {}
                key=instant_demo.identity((a.get('account'),a.get('server')))
                pending=hub_pending(key)
                metrics=account_trades
                fresh=(snapshot.get('connection')=='connected' and a.get('connected') and not metrics.get('error')
                       and (metrics.get('account'),metrics.get('server'))==(a.get('account'),a.get('server'))
                       and 0<=time.time()-metrics.get('updated_at',0)<=20)
                entitled=premium()
                self.reply(200,dict(account=key,markets=meters if entitled else {},connected=bool(a.get('connected') and snapshot.get('connection')=='connected'),
                    demo_risk=demo_risk_report((a.get('account'),a.get('server')),metrics if fresh else None) if a.get('is_demo') else None,
                    account_type=a.get('account_type','unknown'),demo=bool(a.get('is_demo')),allowed=bool(a.get('trade_allowed')),currency=a.get('currency'),
                    fixed_usd=fixed_usd(state,a),main=bool(state['armed']),broker=bool(state['live']),main_demo=bool(state.get('hub_demo')==key and state['live']),
                    main_reason=(snapshot.get('decision') or {}).get('reason'),symbols=snapshot.get('execution_symbols'),
                    scalp=demo_arm.get('variant'),scalp_reason=snapshot.get('demo_status'),access=scalp_access(),
                    instant=instant_status() if entitled else dict(armed=bool(instant_demo_arm),locked=True,
                            link_paused=bool(instant_demo_arm.get('link_paused')),
                            conflict=instant_demo_status['message'] if instant_demo_arm.get('link_paused') else 'Premium required for Instant entries.'),pending=('Scalp' if pending.get('magic')==demo.MAGIC else 'Main') if pending else None,
                    training={'status':training_status.get('status'),'message':training_status.get('message'),
                              'blocks_entries':training_blocks_entries()},
                    positions=metrics.get('positions') if fresh else None,orders=metrics.get('orders') if fresh else None,
                    deals=metrics.get('deals',[]) if fresh else [],updated=metrics.get('updated_at') if fresh else None,
                    daily=min(state['daily_limit'],instant_demo_arm.get('daily_risk_percent',instant_demo.DEFAULT_DAILY_RISK_PERCENT)) if instant_demo_arm else state['daily_limit'],risk=state['risk_percent']))
                return
            if path=='/api/status':
                settings=state
                if parse_qs(urlparse(self.path).query).get('view')==['dashboard']:
                    # Keep the order ledger and unrelated account settings off the dashboard poll.
                    fields=('appearance','armed','daily_limit','hub_demo','live','max_lots','risk_percent',
                            'equity_drawdown_limit','equity_drawdown_disarm','sizing_mode','fixed_lot','batch_size',
                            'max_loss_per_day_usd','max_loss_per_batch_usd','enforce_percent_risk',
                            'enforce_account_open_risk_cap','enforce_equity_drawdown_breaker')
                    settings={k:state[k] for k in fields if k in state}
                    account=snapshot.get('account') or {}
                    key=instant_demo.identity((account.get('account'),account.get('server')))
                    settings['fixed_usd']=fixed_usd(state,account)
                    last=state.get('scalp_last_attempt',{}).get(key)
                    if last:settings['scalp_last_attempt']={key:last}
                self.reply(200,{'runtime':dict(snapshot,real_exits=real_authority(snapshot.get('account') or {}),
                              scalp_real_exits=scalper_sessions.get('Scalp')==real_identity(snapshot.get('account') or {}),
                              main_fresh=0<=time.monotonic()-snapshot.get('main_checked_at',-100)<=15,uno_paper=uno_paper_status(),scalp=scalp_access(),demo_variant=demo_arm.get('variant'),
                              member_paper_main=bool(paired_controls(snapshot.get('account')).get('main')),
                              training={'status':training_status.get('status'),'message':training_status.get('message')},
                              overview_risk=overview_risk_report(),
                              adaptive_scalp=adaptive_scalp.snapshot() if adaptive_scalp else None),'settings':settings})
                return
            if path=='/api/training':self.reply(200,training_status);return
            if path=='/api/learning-scores':
                self.reply(200,learning_scores());return

            if path=='/api/analyzer':
                reports={}
                active=strategy_book.active() if strategy_book else {}
                for symbol,report in market_reports.items():
                    if report.get('error'):
                        reports[symbol]=dict(report)
                        continue
                    try:
                        strategies=[]
                        for setup in report.get('strategies',[]):
                            side=int(setup['signal'].get('direction')==-1)
                            group=entry_feedback(snapshot.get('feedback'),(report.get('account'),report.get('server')),
                                                 active.get('id'),symbol,setup['name'],side)
                            strategies.append(dict(setup,entry_floor=MIN_TARGET_PROBABILITY+group.get('penalty',0.),
                                                   readiness=training_readiness(setup)))
                        selection=m15_selection(report,symbol,active,snapshot.get('account'),snapshot.get('feedback'))
                        reports[symbol]=dict(report,strategies=strategies,selection=selection,
                                             main_execution=main_execution_status(report,symbol,active))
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
                    except (ValueError,TypeError,KeyError,IndexError,AttributeError,ArithmeticError) as exc:
                        reports[symbol]=dict(account=report.get('account'),server=report.get('server'),
                            error=f'{symbol} · Unable to prepare signal report ({type(exc).__name__}).')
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
        if not self.require_session():return
        try:
            body=self.json_body()
            if self.path=='/api/phone-session':
                action=body.get('action')
                if (action not in ('start','end') or (action=='start' and 'X-Admin-Token' not in self.headers)
                        or not mobile_controls.phone_session(self,TOKEN,action)):
                    self.reply(403,{'error':'Use the private HTTPS link with the host owner’s Tailscale account.'})
                    return
                self.reply(200,{'remembered':action=='start'})
                return
            # Dashboard authorization is checked above. Verify the mobile identity again on every write.
            protected = self.path in ('/api/scalp-manage','/api/instant-manage','/api/demo-risk','/api/demo-review','/api/studio','/api/instant-pause-market','/api/flow','/api/instant-settings','/api/instant-history','/api/instant-next-batch')
            protected |= self.path in ('/api/instant-demo','/api/hub-main') and body.get('armed') is True
            protected |= self.path=='/api/settings' and ('fixed_usd' in body or body.get('armed') is True or body.get('live') is True)
            protected |= self.path=='/api/scalp-demo' and body.get('variant') is not None
            # The membership connector is machine-to-machine and never a browser feature.
            proxied=any(k.lower().startswith(('tailscale-','forwarded','x-forwarded-')) for k in self.headers)
            if proxied and self.path in ('/api/member-control','/api/member-permit'):
                self.reply(403,{'error':'Local connector required.'});return
            stop_only=(self.path in ('/api/instant-demo','/api/hub-main','/api/settings') and
                       set(body)=={'armed'} and body['armed'] is False) or (
                       self.path=='/api/scalp-demo' and body.get('variant') is None)
            if (protected or (proxied and not stop_only)) and not (
                    mobile_controls.desktop(self) or mobile_controls.private_owner(self,write=True)):
                self.reply(403,{'error':'Use the host dashboard or its private HTTPS link with the host owner’s Tailscale account.'});return
            if self.path=='/api/demo-risk':
                with lock:result=set_demo_cap(body)
                self.reply(200,result)
                return
            if self.path=='/api/demo-review':
                with lock:
                    result=update_demo_history(body)
                self.reply(200,result)
                return
            if self.path=='/api/studio':
                with lock:
                    a=snapshot.get('account') or {}
                    pair=a.get('account'),a.get('server')
                    if not premium(pair) or not a.get('is_demo'):
                        self.reply(403,{'error':'Connect a paired Premium demo account.'});return
                    studio.command(pair,body,time.time())
                    signal_journal.wake.set()
                self.reply(200,{'ok':True})
                return
            if self.path=='/api/instant-pause-market':
                with lock:
                    symbol=body.get('symbol')
                    account=instant_demo_arm.get('account')
                    lane=instant_demo_arm.get('permissions',{}).get(symbol) if isinstance(symbol,str) else None
                    if (not account or body.get('account')!=instant_demo.identity(account) or not lane
                            or not lane.get('token') or lane['token']!=body.get('token')):
                        raise ValueError('Refresh the current Instant market controls.')
                    lane.update(remaining=0,paused=True,id=uuid4().hex,token=uuid4().hex)
                    save_batches()
                    log('instant_market_paused',dict(symbol=symbol,account=body['account']))
                    self.reply(200,instant_status())
                return
            if self.path=='/api/flow':
                if not flow_observer:raise ValueError('Flow research unavailable.')
                if set(body)!={'enabled'}:raise ValueError('Expected only enabled.')
                self.reply(200,flow_observer.control(body['enabled']));return
            if self.path in ('/api/instant-size','/api/instant-scalp','/api/instant-settings','/api/instant-history') and not premium():
                self.reply(403,{'error':'Instant Scalp requires active Premium.'})
                return
            if self.path in ('/api/instant-manage','/api/scalp-manage'):
                with lock:
                    a=snapshot.get('account') or {}
                    engine='Instant' if self.path=='/api/instant-manage' else 'Scalp'
                    identity=review_scalper(engine,body,a)
                    eligible=(not instant_demo_arm and premium() if engine=='Instant'
                              else not demo_arm and scalp_access().get('enabled'))
                    if not identity or not eligible:
                        raise ValueError('Verify access and stop '+engine+' entries first.')
                    scalper_sessions[engine]=identity
                    self.reply(200,{'managed':True})
                return
            if self.path=='/api/instant-size':
                with lock:
                    a=snapshot.get('account') or {}
                    account=(a.get('account'),a.get('server'))
                    if (not all(account) or not (a.get('is_demo') or a.get('account_type')=='real') or not a.get('connected') or snapshot.get('connection')!='connected'
                            or body.get('account')!=instant_demo.identity(account)):
                        raise ValueError('Connect the matching MT5 account for sizing.')
                    prefs=state.get('instant_demo_preferences',{}).get(instant_demo.identity(account),{})
                    options=instant_sizing(body,prefs)
                    options.update(instant_risk_settings(body,prefs))
                    self.reply(200,size_preview(account,options))
                return
            if self.path=='/api/instant-scalp':
                if not instant_observer:raise ValueError('Research worker unavailable.')
                with lock:
                    if restart_required:raise ValueError('Aurum is restarting for an update.')
                    if body.get('enabled') is not False:raise ValueError('Use the Instant execution controls. Internal research runs automatically.')
                    self.reply(200,instant_modes(instant_observer.control(False,body.get('count'))))
                return
            if self.path in ('/api/instant-demo','/api/hub-main','/api/instant-settings','/api/instant-history','/api/instant-next-batch'):
                with lock:
                    if self.path=='/api/instant-next-batch':
                        a=snapshot.get('account') or {}
                        account=(a.get('account'),a.get('server'))
                        real=review_scalper('Instant',body,a)
                        if (not all(account) or body.get('account')!=instant_demo.identity(account)
                                or real!=instant_demo_arm.get('real') or (not real and body.get('confirm')!='DEMO') or not isinstance(body.get('approval'),str)):
                            raise ValueError('Confirm the matching demo account and completed batch.')
                        approve_instant_batch(account,body['approval'],body.get('batches',1))
                        self.reply(200,instant_status())
                        return
                    if self.path in ('/api/instant-settings','/api/instant-history'):
                        a=snapshot.get('account') or {}
                        account=(a.get('account'),a.get('server'))
                        if not all(account) or not (a.get('is_demo') or (self.path=='/api/instant-settings' and a.get('account_type')=='real')) or not a.get('connected') or snapshot.get('connection')!='connected' or body.get('account')!=instant_demo.identity(account):
                            raise ValueError('Connect the matching MT5 account first.')
                        if not premium(account):
                            self.reply(403,{'error':'Instant Scalp requires active Premium.'});return
                        if self.path=='/api/instant-history':
                            if set(body)=={'account'}:
                                kind='superficial'
                            elif set(body)=={'account','kind'} and body['kind']=='adaptive_exit':
                                kind='adaptive_exit'
                            else:raise ValueError('Expected a demo account and supported research type.')
                            if training_status['status'] in ('queued','running') or update_lock.locked():
                                raise ValueError('Wait for training or updates to finish.')
                            history_ready(account)
                            message=('Adaptive exit benchmark queued. No orders will be placed.' if kind=='adaptive_exit'
                                     else 'Superficial history review queued. Keep MT5 connected.')
                            history_status.clear()
                            history_status.update(pair=account,account=body['account'],kind=kind,status='queued',message=message,results={})
                            training_status.update(status='queued',message=message)
                            self.reply(202,dict(status='queued',message=message,busy=True,kind=kind))
                            return
                        if instant_demo_arm:raise ValueError('Disarm Instant before saving settings.')
                        if restart_required or update_lock.locked():raise ValueError('Wait for the update to complete.')
                        options=instant_settings(body,account)
                        if a.get('account_type')=='real' and options['demo_budget'] is not None:
                            raise ValueError('Elevated demo budgets are unavailable on real accounts.')
                        save_instant_settings(account,options)
                        log('instant_demo_settings',dict(account=instant_demo.identity(account),**options))
                        self.reply(200,instant_status())
                        return
                    if type(body.get('armed')) is not bool:raise ValueError('Expected an explicit demo arm or disarm.')
                    if self.path=='/api/hub-main':
                        a=snapshot.get('account') or {}
                        key=instant_demo.identity((a.get('account'),a.get('server')))
                        if body['armed']:
                            if (body.get('confirm')!='DEMO' or body.get('account')!=key or not a.get('is_demo')
                                    or not a.get('trade_allowed') or not a.get('connected') or not snapshot.get('bars')
                                    or snapshot.get('connection')!='connected' or not broker or state.get('live')
                                    or training_status['status'] in ('queued','running') or restart_required or update_lock.locked()):
                                raise ValueError('Use a connected, trade-enabled MT5 demo account with Main broker orders off.')
                            if member_lease:member_lease['main']=False
                            state.update(armed=True,live=True,hub_demo=key)
                        else:
                            state.update(armed=False,live=False,hub_demo=None)
                            if member_lease:member_lease['main']=False
                        try:write_state()
                        except Exception:
                            state.update(armed=False,live=False,hub_demo=None)
                            raise
                        log('hub_main',dict(armed=body['armed']))
                        self.reply(200,{'armed':state['armed']})
                        return
                    if not body['armed']:
                        stop_instant('Instant entries off. Existing owned positions retain broker protection.',blocked=False)
                    else:
                        if not premium():
                            self.reply(403,{'error':'Instant Scalp requires active Premium.'})
                            return
                        if instant_demo_arm:raise ValueError('Disarm Instant before changing settings or rearming.')
                        count=body.get('count')
                        a=snapshot.get('account') or {}
                        account=(a.get('account'),a.get('server'))
                        options=instant_settings(body,account)
                        real=review_scalper('Instant',body,a)
                        if real and (options['demo_budget'] is not None or
                                (not fixed_usd(state,a) and options['group_risk_percent']>state['risk_percent'])):
                            raise ValueError('Use standard daily limits and group risk at or below account risk.')
                        if (not real and body.get('confirm')!='DEMO') or type(count) is not int or not 1<=count<=instant_demo.MAX_GROUP:
                            raise ValueError('Confirm demo mode and select a valid group size.')
                        if (snapshot.get('connection')!='connected' or not a.get('connected') or not (real or a.get('is_demo'))
                                or body.get('account')!=instant_demo.identity(account) or not instant_observer or not broker):
                            raise ValueError('Connect the matching MT5 account first.')
                        if training_status['status'] in ('queued','running') or restart_required or update_lock.locked():
                            raise ValueError('Wait for training or restart.')
                        conflict=instant_conflict()
                        if conflict:raise ValueError(conflict)
                        old_groups=state.get('instant_demo_ledger',{}).get(instant_demo.identity(account),{}).get('groups',[])
                        if any('receipts' in g and (g.get('pending_send') or g.get('status')!='complete') for g in old_groups):
                            raise ValueError('Previous Instant order still unresolved. Verify MT5 orders and positions before arming.')
                        if any('receipts' not in g and g.get('status')!='complete' for g in old_groups):
                            info=legacy_recovery.get(instant_demo.identity(account),{})
                            raise ValueError('Legacy history reconciliation pending. '+info.get('message','Waiting for the broker history check.'))
                        research=instant_observer.read()
                        if research.get('enabled') or research.get('batch'):raise ValueError('Pause paper groups and wait for exit.')
                        # Actual native account validation occurs in the serial worker, not this HTTP thread.
                        # The UI can request arming only for the currently connected account; no order is sent here.
                        adaptive=body.get('adaptive',False)
                        if type(adaptive) is not bool:raise ValueError('Confirm the Instant exit mode.')
                        zones=body.get('zones',False)
                        if type(zones) is not bool or zones and (adaptive or options['profile']!='standard'):
                            raise ValueError('Adaptive zones require Standard Instant Scalp and a single exit plan.')
                        guard=instant_daily_guard(account,options)
                        if guard and guard['blocked']:
                            raise ValueError(guard['reason'])
                        permissions=market_permissions(body.get('batches'),time.time())
                        save_instant_settings(account,options)
                        instant_demo_arm.update(account=account,at=time.time(),permissions=permissions,adaptive=adaptive,zones=zones,persistent=not real,**options)
                        if real:
                            instant_demo_arm['real']=real
                            scalper_sessions['Instant']=real
                        save_batches()
                        signal_journal.arm(instant_demo.identity(account),options['profile'],instant_demo_arm['at'],zones=zones)
                        instant_demo_status.update(message='Checking matching hedging account and new signals.',stop_reason=None,stopped_at=None,last_entry_wait=None,last_entry_wait_at=None)
                    self.reply(200,instant_status())
                return
            if self.path in ('/api/member-control','/api/member-permit'):
                if self.client_address[0] not in ('127.0.0.1','::1'):
                    self.reply(403,{'error':'Local connector required.'});return
                if self.path=='/api/member-control' and state.get('member_permit')==body.get('account'):
                    from premium_access import refresh_remote
                    refresh_remote(DATA,body.get('account'))
                with lock:
                    account=snapshot.get('account') or {}
                    if (snapshot.get('connection')!='connected' or not account.get('connected')
                            or body.get('account')!=f"{account['server']}:{account['account']}"):
                        raise ValueError('MT5 account changed or disconnected.')
                    hub_owner=bool(state.get('hub_demo')==body['account'] and state['armed'] and state['live'] and account.get('is_demo'))
                    # Preserve the paired Scalp preference. The connector cannot arm real Main.
                    hub_owner=hub_owner or (state['live'] and account.get('account_type')=='real')
                    local_paper=state['armed'] and not state['live']
                    if (state['armed'] or state['live']) and not (hub_owner or local_paper):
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
                           main=not (hub_owner or local_paper) and body['premium'] and body['main'],scalp=body['premium'] and body['scalp'],
                           expires=time.monotonic()+45)
                    self.reply(200,{'main':member_lease['main'],'scalp':member_lease['scalp']})
                return
            if self.path=='/api/scalp-demo':
                # Arming checked above. Admin disarm remains available remotely.
                with lock:
                    variant=body.get('variant')
                    if variant is None:
                        demo_arm.clear()
                        snapshot['demo_status']='Entries off.'
                    else:
                        if state.get('live') and not state.get('hub_demo') and not real_scalpers_match(snapshot.get('account') or {}):
                            raise ValueError('Check Main and Scalp account approvals.')
                        access=scalp_access()
                        if not access.get('enabled') or access.get('account')!=body.get('account'):
                            raise ValueError('Enable Scalp for the connected account first.')
                        if variant not in demo.OPTIONS or training_status['status'] in ('queued','running') or restart_required:
                            raise ValueError('Select a strategy and wait for training or restart.')
                        a=snapshot['account']
                        account=(a['account'],a['server'])
                        real=review_scalper('Scalp',body,a)
                        if not real:
                            try:broker.check_demo(account)
                            except Exception as exc:raise ValueError(str(exc))
                        if update_lock.locked():raise ValueError('Update in progress.')
                        demo_arm.clear()
                        demo_arm.update(account=account,variant=variant,at=time.time())
                        if real:
                            demo_arm['real']=real
                            scalper_sessions['Scalp']=real
                        snapshot['demo_status']='Waiting for a new completed minute.'
                    self.reply(200,{'variant':demo_arm.get('variant')})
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
                    if not body['enabled']:demo_arm.clear()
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
                    state.update(armed=False,live=False,hub_demo=None)
                    write_state()
                    training_status.update(status='queued',message='Training queued. Main disarmed. Scalp and Instant keep managing open positions; new entries wait until training finishes.')
                    self.reply(202,training_status)
                return
            if self.path=='/api/settings':
                if set(body)-{'fixed_usd','usd_account','armed','live','expected_main','real_review','risk_percent','daily_limit','max_lots','appearance',
                              'equity_drawdown_limit','equity_drawdown_disarm'}:raise ValueError('Unknown setting.')
                with lock:
                    changes={}
                    current=snapshot.get('account') or {}
                    if (demo_arm.get('real') or instant_demo_arm.get('real')) and set(body).intersection(SCALPER_LIMITS):
                        raise ValueError('Stop live scalpers before changing account limits.')
                    validate_main_request(body,state,current,time.monotonic()-snapshot.get('main_checked_at',-100))
                    if 'expected_main' in body:
                        expected = [current.get('server'), current.get('account'), current.get('account_type'), state['live']]
                        if body['expected_main'] != expected:
                            raise ValueError('Account or order mode changed. Refresh and review Main again.')
                    if state.get('hub_demo') and state.get('live') and body.get('live') is True:
                        raise ValueError('Stop Main Demo in Engine Hub before switching execution mode.')
                    if (instant_demo_arm or demo_arm) and (body.get('live') is True or (body.get('armed') is True and body.get('live',state['live']) is True)):
                        if not real_scalpers_match(current):
                            raise ValueError('Active scalpers must be approved for this real account.')
                    if 'appearance' in body:
                        if body['appearance'] not in ('ambient','classic'):raise ValueError('Choose Ambient or Classic.')
                        changes['appearance']=body['appearance']
                    if body.get('armed') and training_status['status'] in ('queued','running'):
                        raise ValueError('Training is in progress. Review its results before starting the bot.')
                    if body.get('armed') and (update_lock.locked() or restart_required):
                        raise ValueError('Wait for the GitHub operation to finish. Restart Aurum if code was updated.')
                    for key in ('risk_percent','daily_limit','max_lots','equity_drawdown_limit'):
                        if key in body:
                            value=float(body[key])
                            limit=1 if key in ('risk_percent','daily_limit') else 5 if key=='equity_drawdown_limit' else 100
                            if not 0<value<=limit:raise ValueError(key+' must be greater than zero and at most '+str(limit)+'.')
                            changes[key]=value
                    if 'fixed_usd' in body:
                        key=instant_demo.identity((current.get('account'),current.get('server')))
                        if (set(body)-set(SCALPER_LIMITS)-{'fixed_usd','usd_account'} or
                                state.get('armed') or demo_arm or instant_demo_arm):
                            raise ValueError('Stop all entries before changing fixed lot mode.')
                        if (current.get('account_type')!='real' or current.get('currency')!='USD'
                                or not current.get('connected') or snapshot.get('connection')!='connected'
                                or not current.get('account') or not current.get('server') or body.get('usd_account')!=key
                                or not 0<=time.monotonic()-snapshot.get('main_checked_at',-100)<=15):
                            raise ValueError('Refresh the matching real USD account before saving limits.')
                        profiles=dict(state.get('fixed_usd_accounts',{}))
                        if body['fixed_usd'] is None:profiles.pop(key,None)
                        else:profiles[key]=validate_fixed_usd(body['fixed_usd'],changes.get('max_lots',state['max_lots']))
                        changes['fixed_usd_accounts']=profiles
                        size_cache.pop(key,None)
                    if 'max_lots' in changes and any(p['lots']>changes['max_lots'] for p in
                            changes.get('fixed_usd_accounts',state.get('fixed_usd_accounts',{})).values()):
                        raise ValueError('Maximum lots is below a saved fixed size. Reduce the fixed size first.')
                    if 'equity_drawdown_disarm' in body:
                        if not isinstance(body['equity_drawdown_disarm'],bool):
                            raise ValueError('Expected true or false.')
                        changes['equity_drawdown_disarm']=body['equity_drawdown_disarm']
                    for key in ('armed','live'):
                        if key in body:
                            if not isinstance(body[key],bool):raise ValueError('Expected true or false.')
                            if body[key] and key in ('armed','live'):
                                account=snapshot.get('account') or {}
                                if snapshot['connection']!='connected' or not account.get('connected') or not snapshot.get('bars'):
                                    raise ValueError('Connect an MT5 account and load market history before arming.')
                                if (key=='live' or changes.get('live',state['live'])) and not account.get('trade_allowed'):
                                    raise ValueError('Enable Algo Trading in MT5 and use a trade-enabled account before allowing live orders.')
                            changes[key]=body[key]
                    if changes.get('armed') is False:
                        if changes.get('live'):
                            raise ValueError('Disarm disables live orders. Enable live orders separately when ready.')
                        changes['live']=False
                    if changes.get('armed') is False or changes.get('live',state['live']):
                        if 'armed' in changes or 'live' in changes:
                            if current.get('account_type')=='real' and changes.get('live',state['live']):
                                if member_lease:member_lease['main']=False
                            else:
                                changes['member_permit']=None
                                member_lease.clear()
                    if 'live' in changes or 'armed' in changes:
                        if changes.get('live') is not None or changes.get('armed') is False:changes['hub_demo']=None
                    if changes.get('armed') is False:
                        studio.clear()
                        demo_arm.clear()
                    if changes.get('armed') is False and instant_demo_arm:
                        stop_instant('All broker entry controls were explicitly disarmed.',blocked=False)
                    previous={k:state[k] for k in changes if k in state}
                    state.update(changes)
                    try:
                        write_state()
                    except Exception:
                        if 'fixed_usd_accounts' in changes:
                            for k in changes:state.pop(k,None)
                            state.update(previous)
                        if changes.get('armed') or changes.get('live'):
                            state.update(armed=False,live=False,hub_demo=None)
                        raise
                    if changes.get('armed') and state['live'] and current.get('account_type')=='real':
                        real_session['identity']=real_identity(current)
                    log('settings',{k:v for k,v in changes.items() if k!='member_permit'})
                    self.reply(200,{'settings':state})
                return
            if self.path=='/api/strategies':
                with lock:
                    demo_arm.clear()
                    if instant_demo_arm:stop_instant('Strategy changed; Instant disarmed.')
                    state['armed']=False
                    state['live']=False
                    write_state()
                    revision=strategy_book.create(body.get('name'),body.get('rules'))
                    log('strategy',{'action':'created and activated','id':revision['id'],'name':revision['name']})
                    self.reply(200,strategy_book.snapshot())
                return
            if self.path=='/api/strategies/rollback':
                with lock:
                    demo_arm.clear()
                    if instant_demo_arm:stop_instant('Strategy changed; Instant disarmed.')
                    state['armed']=False
                    state['live']=False
                    write_state()
                    revision=strategy_book.rollback()
                    log('strategy',{'action':'rolled back','id':revision['id'],'name':revision['name']})
                    self.reply(200,strategy_book.snapshot())
                return
            if self.path=='/api/strategies/activate':
                with lock:
                    demo_arm.clear()
                    if instant_demo_arm:stop_instant('Strategy changed; Instant disarmed.')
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
    scalper_sessions.clear()
    real_session.clear()
    state.update(armed=False,live=False,hub_demo=None)
    state['paper_positions']=list(state.get('paper_positions') or [])
    load_batches()
    strategy_book=StrategyBook(market_dir/'strategies.json',name=f'{symbol} structure')
    if not state.get('pattern_execution_migrated'):
        if strategy_book.active()['rules'].get('engine')!='patterns':
            from strategies import DEFAULT_ENABLED_SETUPS
            rules={**strategy_book.active()['rules'],'engine':'patterns','symbols':['XAUUSDm'],
                   'enabled_setups':{key:list(value) for key,value in DEFAULT_ENABLED_SETUPS.items()}}
            strategy_book.create('M15 patterns · H1/H4 confirmation',rules)
        state['pattern_execution_migrated']=True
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
    global live_feed,uno_process,prospective_observer,instant_observer,flow_observer,signal_journal
    import multiprocessing
    multiprocessing.freeze_support()
    parser=argparse.ArgumentParser()
    parser.add_argument('--host',default='127.0.0.1',help='Bind to your private network address for phone access.')
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--symbol',default='XAUUSDm',choices=SUPPORTED_SYMBOLS,help='Exness market to run.')
    args=parser.parse_args()
    if len(TOKEN)<24:raise SystemExit('Set AURUM_ADMIN_TOKEN to a unique value of at least 24 characters.')
    with AurumHTTPServer((args.host,args.port),Handler) as http:
        from instant_archive import Archive
        signal_journal=SignalJournal(Archive(DATA/'instant-decisions.sqlite'))
        load_market(args.symbol)
        live_feed=LiveFeed()
        from native_worker import NativeWorker
        uno_process=None
        live_feed.start()
        global adaptive_scalp
        try:
            from scalp_live import AdaptiveScalpRuntime
            from live_brain import calendar as live_calendar
            adaptive_scalp=AdaptiveScalpRuntime(
                DATA, live_feed=live_feed, news_calendar=live_calendar(DATA/'news_calendar_cache.json'),
                authority=lambda status: scalper_sessions.get('Scalp')==real_identity(status),
                broker_factory=lambda symbol: broker.for_symbol(symbol) if broker else (_ for _ in ()).throw(RuntimeError('MT5 broker is not ready.')))
            adaptive_scalp.start()
        except Exception:
            adaptive_scalp=None
        try:
            from prospective import Observer
            prospective_observer=Observer(DATA/'prospective-v1.sqlite',live_feed)
            prospective_observer.start()
        except Exception:
            prospective_observer=None
        try:
            from instant_scalp import Observer as InstantObserver
            instant_observer=InstantObserver(DATA/'instant-scalp.sqlite',live_feed,signal_journal)
            instant_observer.start()
        except Exception:
            instant_observer=None
        try:
            from flow_intelligence import Observer as FlowObserver
            flow_observer=FlowObserver(DATA/'flow-intelligence.sqlite')
            flow_observer.start()
        except Exception:
            flow_observer=None
        try:
            uno_process=NativeWorker('uno')
            threading.Thread(target=worker,args=(args.symbol,),daemon=True).start()
            print(f'Aurum {VERSION} dashboard for {args.symbol} listening on http://{args.host}:{args.port}')
            http.serve_forever()
        finally:
            if uno_process is not None:
                uno_process.stop.set()
                uno_process.join(timeout=5)
                if uno_process.is_alive():
                    uno_process.terminate()
                    uno_process.join(timeout=2)
                if not uno_process.is_alive():uno_process.close()
            if flow_observer is not None:flow_observer.close()
            if instant_observer is not None:instant_observer.close()
            signal_journal.archive.close()
            if prospective_observer is not None:prospective_observer.close()
            if adaptive_scalp is not None:adaptive_scalp.close()
            live_feed.close()
if __name__=='__main__':main()
