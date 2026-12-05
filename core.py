"""Causal gold structure, online training, and decision policy. Standard library only."""
from __future__ import annotations
from dataclasses import dataclass
from math import exp, isfinite, log, sqrt
from typing import Sequence
from strategies import DEFAULT_RULES

@dataclass(frozen=True)
class Bar:
    time: int
    open: float
    high: float
    low: float
    close: float

@dataclass(frozen=True)
class Reading:
    time: int
    event: str
    direction: int
    probability: float | None
    sample_count: int
    brier: float | None
    baseline_brier: float | None
    atr: float
    stop_level: float | None
    explanation: str
    factors: tuple = ()

FEATURES = ('Intercept', 'Candle body', 'Close within candle range',
            'Four-candle momentum', 'Twelve-candle momentum',
            'Structure direction', 'Recent structure event')

def validated(bars: Sequence[Bar]) -> None:
    last = -1
    for b in bars:
        if b.time <= last or not all(isfinite(x) for x in (b.open,b.high,b.low,b.close)):
            raise ValueError('Bars must have increasing times and finite prices.')
        if b.low <= 0 or b.low > min(b.open,b.close) or b.high < max(b.open,b.close):
            raise ValueError('Invalid OHLC bar.')
        last = b.time

def inspect(bars: Sequence[Bar]) -> tuple[list[Reading], dict]:
    """Score predictions only after eight future closed bars exist, then update weights."""
    validated(bars)
    if len(bars) < 32:
        return [], {'resolved':0,'scored':0,'brier':None,'baseline_brier':None,'weights':[0.0]*7}
    weights=[0.0]*7
    challenger=[0.0]*7
    recent_scores=[]
    highs: list[tuple[float,int]]=[]
    lows: list[tuple[float,int]]=[]
    active_high=None
    active_low=None
    bias=0
    recent=0.0
    atr=0.0
    ranges=[]
    readings=[]
    pending={}
    resolved=up=scored=0
    loss=base_loss=0.0
    for i,b in enumerate(bars):
        prev=bars[i-1].close if i else b.open
        tr=max(b.high-b.low,abs(b.high-prev),abs(b.low-prev))
        ranges.append(tr)
        atr=sum(ranges[max(0,i-13):i+1])/min(i+1,14)
        old=pending.pop(i-8,None)
        if old:
            x,p,base,candidate,eligible=old
            y=float(b.close>bars[i-8].close)
            if eligible:
                loss+=(p-y)**2
                base_loss+=(base-y)**2
                scored+=1
                if i-8 >= len(bars)*3//4:
                    recent_scores.append(((p-y)**2,(base-y)**2,(candidate-y)**2))
            rate=0.06/sqrt(1+resolved/150)
            for j in range(len(weights)):
                weights[j]+=rate*((y-p)*x[j]-0.004*weights[j])
                challenger[j]+=0.25*rate*((y-candidate)*x[j]-0.05*challenger[j])
            resolved+=1
            up+=int(y)
        event=''
        direction=0
        stop=None
        # Confirmation of a radius-two pivot occurs only at this bar's close.
        if active_high and b.close>active_high[0] and not active_high[2]:
            direction=1
            event='CHoCH' if bias==-1 else 'BOS'
            stop=active_low[0] if active_low else None
            active_high=(active_high[0],active_high[1],True)
            bias=1
        elif active_low and b.close<active_low[0] and not active_low[2]:
            direction=-1
            event='CHoCH' if bias==1 else 'BOS'
            stop=active_high[0] if active_high else None
            active_low=(active_low[0],active_low[1],True)
            bias=-1
        elif active_high and b.high>active_high[0]>b.close and not active_high[2]:
            direction=-1
            event='Sweep'
            active_high=(active_high[0],active_high[1],True)
        elif active_low and b.low<active_low[0]<b.close and not active_low[2]:
            direction=1
            event='Sweep'
            active_low=(active_low[0],active_low[1],True)
        recent=recent*.75
        if event:recent=float(direction)
        if i>=14 and atr>0:
            clip=lambda n:max(-3.0,min(3.0,n))
            x=[1.0,clip((b.close-b.open)/atr),clip((2*b.close-b.high-b.low)/atr),
               clip((b.close-bars[i-4].close)/atr),clip((b.close-bars[i-12].close)/(2*atr)),
               float(bias),recent]
            factors=tuple(a*v for a,v in zip(weights,x))
            p=1/(1+exp(-max(-20,min(20,sum(factors)))))
            base=(up+1)/(resolved+2)
            baseline_logit=log(base/(1-base))
            adjusted=baseline_logit+sum(a*v for a,v in zip(challenger,x))
            candidate=1/(1+exp(-max(-20,min(20,adjusted))))
            pending[i]=(x,p,base,candidate,resolved>=40)
            if event:
                readings.append(Reading(b.time,event,direction,p if resolved>=80 else None,
                   resolved,loss/scored if scored else None,base_loss/scored if scored else None,
                   atr,stop,f'{event} {"above" if direction>0 else "below"} confirmed structure; '
                   f'{resolved} matured training labels at this close.',
                   tuple(zip(FEATURES,factors))))
        if i>=4:
            center=i-2
            high=bars[center].high
            low=bars[center].low
            if all(high>bars[j].high for j in range(center-2,i+1) if j!=center):
                active_high=(high,center,False);highs.append((high,center))
            if all(low<bars[j].low for j in range(center-2,i+1) if j!=center):
                active_low=(low,center,False);lows.append((low,center))
    final={'resolved':resolved,'scored':scored,'brier':loss/scored if scored else None,
           'baseline_brier':base_loss/scored if scored else None,'weights':weights,
           'bias':bias,'high':active_high[0] if active_high else None,'low':active_low[0] if active_low else None}
    if recent_scores:
        final['research'] = dict(scored=len(recent_scores), **{
            key: sum(values)/len(recent_scores)
            for key, values in zip(('active','baseline','candidate'), zip(*recent_scores))
        })
    return readings,final

def trade_candidate(reading: Reading | None, bars: Sequence[Bar], rules=None) -> tuple[bool,str]:
    rules = rules or DEFAULT_RULES
    if reading is None or not bars or reading.time!=bars[-1].time:
        return False,'No new closed-bar structure event.'
    allowed = ('BOS',) if rules['event_mode'] == 'BOS only' else ('BOS', 'CHoCH')
    if reading.event not in allowed:
        return False,'Waiting for an event allowed by the active strategy.'
    if reading.sample_count<150 or reading.probability is None:
        return False,'Training history is too short.'
    if reading.brier is None or reading.baseline_brier is None or reading.brier>=reading.baseline_brier:
        return False,'Model has not beaten the rolling baseline.'
    if reading.direction==1 and reading.probability<rules['min_confidence']:
        return False,'Bullish probability is below the strategy threshold.'
    if reading.direction==-1 and reading.probability>1-rules['min_confidence']:
        return False,'Bearish probability is below the strategy threshold.'
    return True,'Confirmed structure and trained model agree.'
