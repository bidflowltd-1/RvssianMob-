"""Replay the frozen Aurum gold scalp variants with real archived Exness spreads."""
import argparse
import json
from pathlib import Path

from personal_strategy import summary
from research_retests import load_market
from scalp import DAY, COMPRESSION, STRATEGIES, allowed_variants, daily_review, replay


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archives',type=Path,nargs='+')
    args=parser.parse_args()
    ticks,excluded,(bars,)=load_market(args.archives,'XAUUSDm','1min',('1min',))
    ledger=replay(bars)
    stress=replay(bars,.05)
    day=bars[0].time//DAY*DAY
    end=bars[-1].time//DAY*DAY
    choices={d:allowed_variants(daily_review(ledger,d)) for d in range(day,end+DAY,DAY)}
    selected=[trade for key,rows in ledger.items() for trade in rows
              if trade['entry']//DAY*DAY>=day+20*DAY and key in choices[trade['entry']//DAY*DAY]]
    selected.sort(key=lambda row:row['entry'])
    trades=[]
    for trade in selected:
        if not trades or trade['entry']>=trades[-1]['closed']:
            trades.append(trade)
    result=dict(source='Exness XAUUSDm tick archives',archives=[p.name for p in args.archives],
                first=bars[0].time,last=bars[-1].time,ticks=ticks,excluded=excluded,candles=len(bars),
                base={k:summary([r['net_r'] for r in ledger[k]]) for k in (*STRATEGIES,COMPRESSION)},
                stress={k:summary([r['net_r'] for r in stress[k]]) for k in (*STRATEGIES,COMPRESSION)},
                daily_selector=summary([r['net_r'] for r in trades]),daily_review=daily_review(ledger,end+DAY))
    print(json.dumps(result,indent=2))
