"""Select fully qualified pattern plans and persist an intent before submission."""
import time
from math import isfinite
from analyzer import RETEST
from trade_feedback import entry_feedback
from strategies import enabled_setups_for


def choose_pattern(report,account,now=None,include_retests=False,feedback=None,revision=None,symbol=None,guard=None,enabled_setups=None):
    now=time.time() if now is None else now
    if not report or report.get('error'):
        return None,(report or {}).get('error','Waiting for market analysis.')
    if (report.get('account'),report.get('server'))!=account:
        return None,'Waiting for analysis of the connected MT5 account.'
    if report.get('timing') and not report['timing']['ready']:
        return None,report['timing']['reason']
    bar=report.get('last',0)
    if not 900<=now-bar<1800:
        return None,'Waiting for a current completed M15 candle.'
    candidates=[]
    reasons=[]
    priorities={}
    for strategy in report.get('strategies',[]):
        if strategy['name'] == RETEST and not include_retests:
            continue
        if enabled_setups is not None and strategy['name'] not in enabled_setups:
            reasons.append(strategy['name'] + ': this setup is disabled for the active strategy.')
            continue
        signal=strategy['signal']
        if guard and signal.get('side') == guard['side']:
            motif = (report.get('chart_study') or {}).get('current')
            if motif is None or motif == guard['motif']:
                reasons.append(strategy['name'] + ': approved chart filter blocked entry (' + (motif or 'missing chart context') + ').')
                continue
        assessment=signal.get('assessment') or {}
        # assessment.qualified already includes the adaptive pattern gate.
        # A thin match sample can qualify even when pattern.qualified is false.
        if (signal.get('direction') not in (-1,1) or not assessment.get('qualified')
                or signal.get('side') not in ('BUY','SELL')):
            reasons.append(strategy['name']+': '+signal.get('why','Setup does not qualify.'))
            continue
        if signal.get('time')!=bar or not isfinite(signal.get('atr',0)) or signal.get('atr',0)<=0:
            reasons.append(strategy['name']+': invalid setup timestamp or ATR.')
            continue
        if (signal['side']!=('BUY' if signal['direction']==1 else 'SELL')
                or not isfinite(assessment.get('probability',float('nan')))):
            reasons.append(strategy['name']+': inconsistent direction or forecast.')
            continue
        if any(report.get('context',{}).get(frame)!=signal['direction'] for frame in ('H1','H4')):
            reasons.append(strategy['name']+': H1/H4 confirmation no longer agrees.')
            continue
        evidence=entry_feedback(feedback,account,revision,symbol,strategy['name'],int(signal['direction']==-1))
        decision=assessment.get('decision_probability', assessment.get('probability'))
        floor=assessment.get('probability_floor', assessment.get('baseline', 0.))+evidence.get('penalty',0.)
        if decision < floor:
            reasons.append(f"{strategy['name']}: target probability is below the required {floor:.1%} after closed-trade feedback.")
            continue
        priorities[strategy['name']]=decision+evidence.get('preference',0.)
        candidates.append(strategy)
    if not candidates:
        return None,' '.join(reasons) or 'No qualified pattern setup.'
    if len({s['signal']['direction'] for s in candidates})>1:
        return None,'Qualified setups disagree on direction. Waiting for agreement.'
    chosen=min(candidates,key=lambda s:(-priorities[s['name']],s['name']))
    return chosen,chosen['signal']['why']


def run_pattern(adapter,report,account,rules,settings,save_state,record,now=None,feedback=None,revision=None,brain=None):
    symbol=adapter.symbol
    chosen,reason=choose_pattern(report,account,now,rules.get('include_retests',False),feedback,revision,symbol,rules.get("motif_guards",{}).get(symbol),enabled_setups_for(rules,symbol))
    detail=dict(symbol=symbol,engine='patterns',bar=(report or {}).get('last'),
                reason=reason,strategy_name=chosen['name'] if chosen else 'Pattern execution',
                timeframe='M15',armed=settings['armed'],account=account[0],server=account[1],
                execution_mode='broker' if settings['live'] else 'paper')
    if brain:
        detail['brain']=dict(regime=(brain.get('regime') or {}).get('label'),
                             news=(brain.get('news') or {}).get('message'),
                             prediction=(brain.get('model') or {}).get('prediction_net_r'),
                             regime_mode=(brain.get('model') or {}).get('mode'))
        blocked=None
        try:
            from live_brain import entry_block_reason
            blocked=entry_block_reason(brain,symbol)
        except Exception:
            blocked='Gold entry checks unavailable.' if settings['live'] and symbol=='XAUUSDm' else None
        if blocked:
            detail['reason']=blocked
            detail['blocked']=True
            return detail
    if not chosen or not settings['armed']:
        return detail
    signal=chosen['signal']
    evidence=entry_feedback(feedback,account,revision,symbol,chosen['name'],int(signal['direction']==-1))
    assessment=signal.get('assessment') or {}
    detail.update(required_probability=assessment.get('probability_floor', assessment.get('baseline', 0.))+evidence.get('penalty',0.),
                  priority_adjustment=evidence.get('preference',0.),feedback_count=evidence.get('count',0))
    detail.update(signal=signal,context=report['context'],model_version=chosen.get('outcome_model',{}).get('version'))
    key=f'{account[1]}:{account[0]}:{symbol}'
    if settings.setdefault('pattern_attempts',{}).get(key)==signal['time']:
        detail['reason']='An order attempt for this M15 candle was already recorded.'
        return detail

    def reserve(request):
        if not 900<=time.time()-signal['time']<1800:
            raise RuntimeError('M15 setup expired before order submission.')
        settings['pattern_attempts'][key]=signal['time']
        save_state()
        record('order_intent',{**detail,'request':request,'mode':'live' if settings['live'] else 'paper'})

    try:
        from broker import DEFAULT_EQUITY_DRAWDOWN_LIMIT, paper_reserved_risk
        extra=0.0
        if not settings['live']:
            extra=paper_reserved_risk(adapter.mt5,settings.get('paper_positions'),account)
        result=adapter.execute(signal['direction'],signal['atr'],settings['risk_percent'],
            settings['daily_limit'],settings['max_lots'],settings['magic'],dry_run=not settings['live'],
            rules=rules,plan=signal,expected_account=account,before_submit=reserve,
            equity_drawdown_limit=settings.get('equity_drawdown_limit',DEFAULT_EQUITY_DRAWDOWN_LIMIT),
            equity_drawdown_disarm=bool(settings.get('equity_drawdown_disarm',False)),
            extra_reserved_risk=extra,
            sizing_mode=settings.get('sizing_mode','fixed'),
            fixed_lot=settings.get('fixed_lot',0.01),
            enforce_percent_risk=bool(settings.get('enforce_percent_risk',False)),
            enforce_account_open_risk_cap=bool(settings.get('enforce_account_open_risk_cap',False)),
            enforce_equity_drawdown_breaker=bool(settings.get('enforce_equity_drawdown_breaker',False)),
            max_loss_per_day_usd=settings.get('max_loss_per_day_usd'),
            max_loss_per_batch_usd=settings.get('max_loss_per_batch_usd'),
            day_loss_usd=float(settings.get('day_loss_usd') or 0.0),
            batch_loss_usd=float(settings.get('batch_loss_usd') or 0.0))
        detail.update(result)
        if result.get('mode')=='paper':
            request=result['request']
            paper=dict(
                symbol=symbol,direction=signal['direction'],volume=request['volume'],
                entry=request['price'],sl=request['sl'],tp=request['tp'],
                time=int(signal['time']),magic=settings['magic'],comment=request.get('comment','Aurum pattern'),
                account=account[0],server=account[1],risk_budget=result.get('risk_budget'))
            try:
                from upgrade_defaults import EXIT_MANAGEMENT_ENABLED, EXIT_VARIANT
                if EXIT_MANAGEMENT_ENABLED and symbol=='XAUUSDm':
                    from breakout_exits import new_state, persistable
                    paper['exit_state']=persistable(new_state(
                        request['price'], request['sl'], request['tp'], signal['direction'],
                        signal.get('atr') or abs(request['price']-request['sl']),
                        request['volume'], EXIT_VARIANT))
                    paper['initial_sl']=request['sl']
            except Exception:
                pass
            settings.setdefault('paper_positions',[]).append(paper)
            save_state()
        record('order',detail)
    except Exception as exc:
        detail['reason']=str(exc)
        detail['blocked']=True
        if getattr(exc,'disarm',False):
            detail['disarm']=True
    return detail


def risk_kwargs(adapter,settings,account):
    from broker import DEFAULT_EQUITY_DRAWDOWN_LIMIT, paper_reserved_risk
    extra=0.0
    if not settings.get('live'):
        extra=paper_reserved_risk(adapter.mt5,settings.get('paper_positions'),account)
    return dict(equity_drawdown_limit=settings.get('equity_drawdown_limit',DEFAULT_EQUITY_DRAWDOWN_LIMIT),
                equity_drawdown_disarm=bool(settings.get('equity_drawdown_disarm',False)),
                extra_reserved_risk=extra,
                sizing_mode=settings.get('sizing_mode','fixed'),
                fixed_lot=settings.get('fixed_lot',0.01),
                enforce_percent_risk=bool(settings.get('enforce_percent_risk',False)),
                enforce_account_open_risk_cap=bool(settings.get('enforce_account_open_risk_cap',False)),
                enforce_equity_drawdown_breaker=bool(settings.get('enforce_equity_drawdown_breaker',False)),
                max_loss_per_day_usd=settings.get('max_loss_per_day_usd'),
                max_loss_per_batch_usd=settings.get('max_loss_per_batch_usd'),
                day_loss_usd=float(settings.get('day_loss_usd') or 0.0),
                batch_loss_usd=float(settings.get('batch_loss_usd') or 0.0))


def record_paper_fill(settings,account,symbol,direction,result,opened):
    request=result['request']
    settings.setdefault('paper_positions',[]).append(dict(
        symbol=symbol,direction=direction,volume=request['volume'],
        entry=request['price'],sl=request['sl'],tp=request['tp'],
        time=int(opened),magic=settings['magic'],comment=request.get('comment','Aurum structure'),
        account=account[0],server=account[1],risk_budget=result.get('risk_budget')))


def manage_paper_positions(broker,settings,account,save_state,record,now=None):
    """Close persisted paper positions on stop, target, or the pattern time limit."""
    from broker import _fresh_quote
    now=time.time() if now is None else now
    remaining=[]
    closed=[]
    changed=False
    for position in list(settings.get('paper_positions') or []):
        if (position.get('account'),position.get('server'))!=tuple(account):
            remaining.append(position)
            continue
        symbol=position.get('symbol')
        direction=position.get('direction')
        try:
            adapter=broker.for_symbol(symbol)
            tick=adapter.mt5.symbol_info_tick(symbol)
            if not _fresh_quote(tick) or direction not in (-1,1):
                remaining.append(position)
                continue
            exit_price=tick.bid if direction==1 else tick.ask
            reason=None
            try:
                from upgrade_defaults import EXIT_MANAGEMENT_ENABLED, NEWS_BLACKOUT_ENABLED, NEWS_FLATTEN
                if NEWS_BLACKOUT_ENABLED and NEWS_FLATTEN and str(position.get('comment','')).startswith('Aurum pattern'):
                    from live_brain import calendar as live_calendar
                    news=live_calendar(None)
                    if news.in_blackout(now):
                        reason='Paper news flatten.'
                if (not reason and EXIT_MANAGEMENT_ENABLED and position.get('exit_state')
                        and str(position.get('comment','')).startswith('Aurum pattern')):
                    from breakout_exits import apply_quote, persistable, variant_config
                    state, actions = apply_quote(position['exit_state'], tick.bid, tick.ask,
                                                 variant_config(position['exit_state'].get('variant')))
                    position['exit_state']=persistable(state)
                    position['sl']=state['stop']
                    changed=True
                    for action in actions:
                        if action['type']=='partial' and position['volume']>action['volume']:
                            closed.append(dict(position,volume=action['volume'],exit=action['price'],
                                               reason='Paper partial take-profit.',mode='paper'))
                            record('exit',dict(symbol=symbol,engine='patterns',mode='paper',
                                               reason='Paper partial take-profit.',paper=position,price=action['price']))
                            position['volume']=round(position['volume']-action['volume'],8)
                        elif action['type']=='close':
                            reason={'stop':'Paper stop-loss.','target':'Paper take-profit.'}.get(action['reason'],'Paper exit.')
                            exit_price=action['price']
            except Exception:
                pass
            if direction*(exit_price-position['sl'])<=0:
                reason=reason or 'Paper stop-loss.'
            elif direction*(position['tp']-exit_price)<=0:
                reason=reason or 'Paper take-profit.'
            elif str(position.get('comment','')).startswith('Aurum pattern'):
                bars=adapter.mt5.copy_rates_from_pos(symbol,adapter.mt5.TIMEFRAME_M15,1,24)
                opened=int(position.get('time') or 0)
                if bars is not None and sum(int(bar['time'])>=opened//900*900 for bar in bars)>=24:
                    reason='24 completed M15 candles elapsed.'
            if not reason:
                remaining.append(position)
                continue
            changed=True
            closed.append(dict(position,exit=exit_price,reason=reason,mode='paper'))
            record('exit',dict(symbol=symbol,engine='patterns' if 'pattern' in str(position.get('comment','')) else 'h1',
                               mode='paper',reason=reason,paper=position,price=exit_price))
        except Exception:
            remaining.append(position)
    if changed:
        settings['paper_positions']=remaining
        save_state()
    return closed
