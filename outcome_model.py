"""Learn target-before-stop probabilities only after trade outcomes mature."""
from math import exp, log, sqrt
from patterns import MIN_MATCHES, PatternMemory,candle_shape,required_rate

MAX_HOLD = 24
EXTRA_COST_R = .02
# History is ready once Brier scoring can start: 40 resolved setups produce
# 40 scored forecasts. The previous 100-setup minimum was a cold-start lock;
# a six-month gold warmup never reached it.
MIN_RESOLVED = 40
MIN_SCORED_FORECASTS = 40
# Kept for callers that still display a numeric floor. Live entries now
# require the decision probability to beat the recent baseline, not 45%.
MIN_TARGET_PROBABILITY = 0.0
FEATURE_NAMES = ('Intercept', 'Directional candle body', 'Directional close location',
                 'Directional momentum', 'Spread relative to risk', 'Stop relative to range')
RETEST_FEATURES = ('Breakout distance in ATR', 'Time to retest', 'Touch relative to level in ATR',
                   'Reclaim distance in ATR', 'Pre-break directional efficiency')


def training_readiness(strategy):
    """Report the existing evidence gates even when no live candle is a setup.

    This is diagnostic only: historical selection does not authorize an entry,
    and the probability and similar-pattern gates remain candidate-specific.
    """
    model=strategy.get('outcome_model') or {}
    recent=model.get('recent') or {}
    resolved=model.get('resolved',0)
    scored=recent.get('scored',0)
    brier,baseline=recent.get('brier'),recent.get('baseline_brier')
    expectancy=recent.get('expectancy_r')
    checks=dict(history=resolved>=MIN_RESOLVED and scored>=MIN_SCORED_FORECASTS,
                model_quality=brier is not None and baseline is not None and brier<baseline,
                costs=expectancy is not None and expectancy>0)
    # Model quality is reported, but a model that has not beaten baseline no
    # longer blocks entries. The decision then uses the baseline probability.
    return dict(resolved=resolved,required_resolved=MIN_RESOLVED,scored=scored,
                required_scored=MIN_SCORED_FORECASTS,brier=brier,baseline_brier=baseline,
                expectancy_r=expectancy,checks=checks,
                model_ready=checks['history'] and checks['costs'],
                selected_trades=(strategy.get('holdout') or {}).get('trades'),
                raw_trades=(strategy.get('raw_holdout') or {}).get('trades'),
                rejected=(strategy.get('diagnostics') or {}).get('independent_failures',{}))


def trade_outcome(candles, index, setup, end, extra_cost_r=EXTRA_COST_R, *, period=900, max_hold=MAX_HOLD):
    if index+1 >= end or 'direction' not in setup:
        return None
    first = candles[index+1]
    if first.time-candles[index].time != period:
        return None
    side = setup['direction']
    entry = first.open+(first.spread if side > 0 else 0)
    risk = side*(entry-setup['stop'])
    if not setup['zone'][0] <= entry <= setup['zone'][1] or risk <= 0 or side*(setup['target']-entry) <= 0:
        return None
    deadline = index+max_hold
    for j in range(index+1, min(deadline+1, end)):
        bar = candles[j]
        offset = bar.spread if side < 0 else 0
        opened = bar.open+offset
        adverse = (bar.low if side > 0 else bar.high)+offset
        favorable = (bar.high if side > 0 else bar.low)+offset
        if side*(opened-setup['stop']) <= 0:
            exit_price, reason = opened, 'stop'
        elif side*(adverse-setup['stop']) <= 0:
            exit_price, reason = setup['stop'], 'stop'
        elif side*(favorable-setup['target']) >= 0:
            exit_price, reason = setup['target'], 'target'
        elif j == deadline:
            exit_price, reason = bar.close+offset, 'timeout'
        else:
            continue
        return dict(exit_index=j, target_first=int(reason=='target'), reason=reason,
                    net_r=side*(exit_price-entry)/risk-extra_cost_r)
    return None


def features(candles, index, setup):
    bar = candles[index]
    side = setup['direction']
    width = max(bar.high-bar.low, 1e-12)
    risk = abs(bar.close-setup['stop'])
    clip = lambda value: max(-3., min(3., value))
    return [1., clip(side*(bar.close-bar.open)/width),
            clip(side*(2*bar.close-bar.high-bar.low)/width),
            clip(side*(bar.close-candles[index-4].close)/max(risk, 1e-12)),
            clip(bar.spread/max(risk, 1e-12)), clip(risk/width)]


def score_rows(rows):
    if not rows:
        return dict(scored=0, brier=None, baseline_brier=None, expectancy_r=None)
    n = len(rows)
    return dict(scored=n, brier=sum((p-y)**2 for p,base,y,r in rows)/n,
                baseline_brier=sum((base-y)**2 for p,base,y,r in rows)/n,
                expectancy_r=sum(r for p,base,y,r in rows)/n)


def forecast_evidence(rows, probability):
    """Compare the latest estimate with previously scored forecasts in its 10-point band."""
    if probability is None:
        return None
    bucket = min(9, int(probability*10))
    peers = [(p,y) for p,_,y,_ in rows if min(9,int(p*10)) == bucket]
    return dict(lower=bucket/10, upper=(bucket+1)/10, count=len(peers),
                hits=sum(y for _,y in peers),
                mean_probability=sum(p for p,_ in peers)/len(peers) if peers else None)


def learn_setups(candles, setups, lookback, retest=False, symbol=None):
    names = FEATURE_NAMES + RETEST_FEATURES if retest else FEATURE_NAMES
    weights = [0.]*len(names)
    pending = {}
    resolved = wins = 0
    scored = []
    periods = [[] for _ in range(4)]
    forecasts = []
    memory = PatternMemory()
    for index in range(lookback, len(candles)):
        # Each outcome is available after this candle closes, before the new forecast.
        for x, probability, baseline, outcome, shape, origin in pending.pop(index, []):
            y = outcome['target_first']
            row = (probability, baseline, y, outcome['net_r'])
            if resolved >= 40:
                scored.append(row)
                periods[min(3, index*4//len(candles))].append(row)
            rate = .025/sqrt(1+resolved/200)
            for j in range(len(weights)):
                weights[j] += rate*((y-probability)*x[j]-.01*weights[j])
            resolved += 1
            wins += y
            memory.add(origin,shape,outcome,candles[origin].time)
        setup = setups[index-lookback]
        if 'direction' not in setup:
            forecasts.append(dict(qualified=False, reason=setup['why']))
            continue
        x = features(candles, index, setup)
        if retest:
            evidence = setup['retest']
            x.extend((min(3., evidence['impulse_atr']), evidence['age']/8, evidence['touch_atr'],
                      min(3., evidence['reclaim_atr']), evidence['efficiency']))
        shape = candle_shape(candles,index,setup['direction'])
        baseline = (wins+1)/(resolved+2)
        pattern = memory.search(shape,index,required_rate(symbol, baseline))
        contributions = [w*v for w,v in zip(weights,x)]
        odds = log(baseline/(1-baseline))+sum(contributions)
        probability = 1/(1+exp(-max(-20, min(20, odds))))
        stats = score_rows(scored[-200:])
        model_quality = (stats['brier'] is not None and stats['baseline_brier'] is not None
                         and stats['brier']<stats['baseline_brier'])
        # If the online model has not beaten the base rate, do not trade its
        # noisier probability. Fall back to the causal baseline instead.
        decision_probability = probability if model_quality else baseline
        probability_floor = baseline
        # A thin similar-pattern sample is incomplete evidence, not a veto.
        # Once 20 independent matches exist, the original rate and net-return
        # checks still decide. History, recent costs and baseline probability
        # remain hard gates either way.
        pattern_ready = bool(pattern['qualified'] or pattern.get('matches', 0) < MIN_MATCHES)
        checks = dict(history=resolved>=MIN_RESOLVED and stats['scored']>=MIN_SCORED_FORECASTS,
                      model_quality=model_quality,
                      costs=stats['expectancy_r'] is not None and stats['expectancy_r']>0,
                      probability=decision_probability>=probability_floor,patterns=pattern_ready)
        blocking = ('history','costs','probability','patterns')
        blocked_by=next((key for key in blocking if not checks[key]),None)
        reason = 'Target-before-stop model qualifies this setup.'
        if resolved < MIN_RESOLVED or stats['scored'] < MIN_SCORED_FORECASTS:
            reason = 'Target-before-stop training needs 40 resolved setups and 40 scored forecasts.'
        elif stats['expectancy_r'] is None or stats['expectancy_r'] <= 0:
            reason = 'Recent raw setups have non-positive average return after assumed costs.'
        elif decision_probability < probability_floor:
            reason = 'Target-before-stop probability is below the recent baseline.'
        elif not pattern_ready:
            reason = pattern['reason']
        elif not pattern['qualified']:
            reason = 'Similar-pattern evidence is still thin; history, costs and baseline probability qualify this setup.'
        elif not model_quality:
            reason = 'Target-before-stop baseline qualifies this setup; the online model has not beaten that baseline.'
        forecasts.append(dict(probability=probability, baseline=baseline, resolved=resolved,
                              decision_probability=decision_probability,
                              probability_floor=probability_floor,
                              qualified=blocked_by is None,
                              reason=reason, recent=stats,
                              pattern=pattern,
                              checks=checks,blocked_by=blocked_by,
                              factors=list(zip(names, contributions))))
        # This future outcome only enters training once its exit candle is closed.
        outcome = trade_outcome(candles, index, setup, len(candles))
        if outcome:
            pending.setdefault(outcome['exit_index'], []).append((x,probability,baseline,outcome,shape,index))
    latest_probability = forecasts[-1].get('probability') if forecasts else None
    return forecasts, dict(version='breakout-retest-v1' if retest else 'target-before-stop-pattern-v2',
                           resolved=resolved, target_hits=wins, **score_rows(scored),
                           recent=score_rows(scored[-200:]),
                           forecast_evidence=forecast_evidence(scored[-200:],latest_probability),
                           periods=[score_rows(rows) for rows in periods],
                           weights=weights, feature_names=names, extra_cost_r=EXTRA_COST_R,
                           target='Target before stop within 24 M15 candles; timeout counts as no target')
