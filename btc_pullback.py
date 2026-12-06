"""BTC-only shadow model. Predict a 2R target after a trend-aligned M15 pullback."""
from math import cos, exp, pi, sin, sqrt

from outcome_model import trade_outcome
from personal_strategy import summary


def evaluate(bars, test_start):
    weights = [0.] * 6
    pending = {}
    trained = wins = 0
    score = baseline_score = 0.
    scored = 0
    returns, raw = [], []
    grouped = {}
    raw_sessions = {}
    busy = raw_busy = -1
    latest = {}
    ema = bars[0].close
    # Only update higher-timeframe history after a complete, contiguous block.
    closes = {4: [], 16: []}
    for i, bar in enumerate(bars):
        for x, p, y in pending.pop(i, []):
            step = .035 / sqrt(1 + trained/200)
            weights = [w + step*((y-p)*v-.01*w) for w,v in zip(weights,x)]
            trained += 1
            wins += y
        prev_ema = ema
        ema += 2/21*(bar.close-ema)
        end = bar.time+900
        latest = dict(side='WAIT',reason='Waiting for an aligned M15 pullback.')
        for size, history in closes.items():
            if end % (size*900) == 0 and i >= size-1 and end-bars[i-size+1].time == size*900:
                history.append((end,bar.close))
        if i<32 or bar.time-bars[i-32].time!=32*900:
            continue
        window = bars[i-20:i]
        atr = sum(b.high-b.low for b in window)/20
        if atr<=0:
            continue
        moves = []
        for size, history in closes.items():
            if len(history)>=4 and end-history[-1][0]<size*900 and history[-1][0]-history[-4][0]==3*size*900:
                moves.append((history[-1][1]-history[-4][1])/atr)
        side = 1 if bar.close>ema and bars[i-1].close<=prev_ema else -1 if bar.close<ema and bars[i-1].close>=prev_ema else 0
        if not side or len(moves)!=2 or min(side*m for m in moves)<=0:
            continue
        hour = (end%86400)/3600
        x = [1., min(3.,side*moves[0]), min(3.,side*moves[1]), min(3.,abs(bar.close-bar.open)/atr),
             sin(hour*pi/12),cos(hour*pi/12)]
        p = 1/(1+exp(-max(-20,min(20,sum(a*b for a,b in zip(weights,x))))))
        base = (wins+1)/(trained+2)
        risk = 1.5*atr
        setup = dict(direction=side,stop=bar.close-side*risk,target=bar.close+side*2*risk,
                     zone=[bar.close-.15*atr,bar.close+.15*atr])
        qualified = trained>=100 and p>=.45
        latest = dict(side=('BUY' if side==1 else 'SELL') if qualified else 'WAIT',
                      reason='Trend-aligned pullback',probability=p,trained=trained,**setup)
        out = trade_outcome(bars,i,setup,len(bars))
        if not out:
            continue
        y = out['target_first']
        pending.setdefault(out['exit_index'],[]).append((x,p,y))
        if end<test_start or i+24>=len(bars):
            continue
        scored+=1
        score+=(p-y)**2
        baseline_score+=(base-y)**2
        if i>raw_busy:
            raw.append(out['net_r'])
            raw_busy=out['exit_index']
            raw_sessions.setdefault(str(int(hour//8)*8),[]).append(out['net_r'])
        if qualified and i>busy:
            busy=out['exit_index']
            returns.append(out['net_r'])
            grouped.setdefault(str(int(hour//8)*8),[]).append(out['net_r'])
    return dict(first_test=test_start,last=bars[-1].time+900,resolved=trained,latest=latest,
                scored=scored,brier=score/scored if scored else None,baseline=baseline_score/scored if scored else None,
                selected=summary(returns),all_aligned=summary(raw),
                aligned_by_utc={k:summary(v) for k,v in raw_sessions.items()},utc_sessions={k:summary(v) for k,v in grouped.items()})
