"""Select fully qualified pattern plans and persist an intent before submission."""
import time
from math import isfinite
from analyzer import RETEST
from trade_feedback import entry_feedback
from outcome_model import MIN_TARGET_PROBABILITY


def choose_pattern(report,account,now=None,include_retests=False,feedback=None,revision=None,symbol=None,guard=None):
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
        signal=strategy['signal']
        if guard and signal.get('side') == guard['side']:
            motif = (report.get('chart_study') or {}).get('current')
            if motif is None or motif == guard['motif']:
                reasons.append(strategy['name'] + ': approved chart filter blocked entry (' + (motif or 'missing chart context') + ').')
                continue
        assessment=signal.get('assessment') or {}
        pattern=assessment.get('pattern') or {}
        if (signal.get('direction') not in (-1,1) or not assessment.get('qualified')
                or not pattern.get('qualified') or signal.get('side') not in ('BUY','SELL')):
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
        floor=MIN_TARGET_PROBABILITY+evidence.get('penalty',0.)
        if assessment['probability'] < floor:
            reasons.append(f"{strategy['name']}: target probability is below the required {floor:.1%} after closed-trade feedback.")
            continue
        priorities[strategy['name']]=assessment['probability']+evidence.get('preference',0.)
        candidates.append(strategy)
    if not candidates:
        return None,' '.join(reasons) or 'No qualified pattern setup.'
    if len({s['signal']['direction'] for s in candidates})>1:
        return None,'Qualified setups disagree on direction. Waiting for agreement.'
    chosen=min(candidates,key=lambda s:(-priorities[s['name']],s['name']))
    return chosen,chosen['signal']['why']


def run_pattern(adapter,report,account,rules,settings,save_state,record,now=None,feedback=None,revision=None):
    symbol=adapter.symbol
    chosen,reason=choose_pattern(report,account,now,rules.get('include_retests',False),feedback,revision,symbol,rules.get("motif_guards",{}).get(symbol))
    detail=dict(symbol=symbol,engine='patterns',bar=(report or {}).get('last'),
                reason=reason,strategy_name=chosen['name'] if chosen else 'Pattern execution',
                timeframe='M15',armed=settings['armed'],account=account[0],server=account[1],
                execution_mode='broker' if settings['live'] else 'paper')
    if not chosen or not settings['armed']:
        return detail
    signal=chosen['signal']
    evidence=entry_feedback(feedback,account,revision,symbol,chosen['name'],int(signal['direction']==-1))
    detail.update(required_probability=MIN_TARGET_PROBABILITY+evidence.get('penalty',0.),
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
        result=adapter.execute(signal['direction'],signal['atr'],settings['risk_percent'],
            settings['daily_limit'],settings['max_lots'],settings['magic'],dry_run=not settings['live'],
            rules=rules,plan=signal,expected_account=account,before_submit=reserve)
        detail.update(result)
        record('order',detail)
    except Exception as exc:
        detail['reason']=str(exc)
        detail['blocked']=True
    return detail
