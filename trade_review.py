"""Read-only position review. No terminal calls or order controls."""
from collections import Counter, defaultdict
from contextlib import closing
from math import isfinite, fsum
from pathlib import Path
from statistics import median
import json
import os
import sqlite3

WINDOW=60
LIMIT=100


def regime(rows, minute):
    """Use only the 60 M1 bars ending immediately before this minute."""
    if len(rows)!=WINDOW or any(t!=minute-(WINDOW-i)*60 or not (0<lo<=c<=hi<1e100)
            for i,(t,hi,lo,c) in enumerate(rows)):
        return None
    closes=[r[3] for r in rows]
    ranges=[max(hi,prev)-min(lo,prev) for (_,hi,lo,_),prev in zip(rows[1:],closes)]
    normal=median(ranges[:-12])
    if normal<=0:
        return None
    ratio=fsum(ranges[-12:])/(12*normal)
    move=closes[-1]-closes[-13]
    path=fsum(abs(a-b) for a,b in zip(closes[-13:],closes[-12:]))
    efficiency=abs(move)/path if path else 0.
    trend=('Uptrend' if move>0 else 'Downtrend') if efficiency>=.55 and abs(move)>=2*normal else 'Ranging'
    pace='Volatile' if ratio>=1.8 else 'Quiet' if ratio<=.6 else 'Normal'
    return dict(trend=trend,pace=pace,ratio=round(ratio,2),efficiency=round(efficiency,2),as_of=minute)


def archive_path():
    folder=Path(os.environ.get('AURUM_DATA_DIR') or Path(__file__).resolve().parent/'private')
    return folder/'market-review.sqlite'


def archive(account,symbol,bars):
    path=archive_path()
    path.parent.mkdir(exist_ok=True,parents=True)
    market=json.dumps([*account,symbol])
    with closing(sqlite3.connect(path,timeout=.05)) as db,db:
        db.execute('CREATE TABLE IF NOT EXISTS candles (market TEXT,t INTEGER,h REAL,l REAL,c REAL,PRIMARY KEY(market,t)) WITHOUT ROWID')
        last=db.execute('SELECT MAX(t) FROM candles WHERE market=?',(market,)).fetchone()[0]
        # A deep MT5 load can also precede the oldest row of an existing short archive.
        first=db.execute('SELECT MIN(t) FROM candles WHERE market=?',(market,)).fetchone()[0] if len(bars)>400 else None
        rows=[(market,b.time,b.high,b.low,b.close) for b in bars
              if not last or b.time>last or (first is not None and b.time<first)]
        db.executemany('INSERT OR IGNORE INTO candles VALUES(?,?,?,?,?)',rows)
        db.execute('DELETE FROM candles WHERE market=? AND t<?',(market,bars[-1].time-91*86400))
        # Keep actual opens alongside legacy HLC data without changing its schema.
        db.execute('CREATE TABLE IF NOT EXISTS chart_open (market TEXT,t INTEGER,o REAL,PRIMARY KEY(market,t)) WITHOUT ROWID')
        # Reuse the existing deep load. Fill missing opens on upgrade, then append deltas.
        if len(bars)>400:
            batch=bars[-36000:]
        else:
            previous=db.execute('SELECT MAX(t) FROM chart_open WHERE market=?',(market,)).fetchone()[0]
            batch=[b for b in bars if not previous or b.time>previous]
        db.executemany('INSERT OR IGNORE INTO chart_open VALUES(?,?,?)',
                       ((market,b.time,b.open) for b in batch))
        db.execute('DELETE FROM chart_open WHERE market=? AND t<?',(market,bars[-1].time-45*86400))


def contextualize(snapshot):
    """Called outside the trading lock. Missing history never implies a market state."""
    report=snapshot.get('review')
    if not report or not report.get('positions'):
        return snapshot
    cache={}
    items=[]
    try:
        with closing(sqlite3.connect(archive_path().as_uri()+'?mode=ro',uri=True,timeout=.03)) as db:
            for p in report['positions']:
                symbol=p['symbol']
                minute=p['opened']//60*60
                key=(symbol,minute)
                if key not in cache:
                    market=json.dumps([snapshot['server'],snapshot['account'],symbol])
                    rows=db.execute('SELECT t,h,l,c FROM candles WHERE market=? AND t>=? AND t<? ORDER BY t',
                                    (market,minute-WINDOW*60,minute)).fetchall()
                    cache[key]=regime(rows,minute)
                items.append(dict(p,regime=cache[key]))
    except (OSError,sqlite3.Error,ValueError,TypeError):
        return snapshot
    return dict(snapshot,review=dict(report,positions=items))


def reason(mt5,deal):
    for name,label in [('SL','Stop loss'),('TP','Take profit'),('SO','Stop out'),
                       ('CLIENT','Desktop'),('MOBILE','Mobile'),('WEB','Web'),('EXPERT','Automated')]:
        if getattr(deal,'reason',None)==getattr(mt5,'DEAL_REASON_'+name,object()):
            return label
    return 'Unknown'


def summarize(mt5,executions,positions,origin,*,full=False):
    """Validate once for every report. Full rows stay inside the account worker."""
    active={(p.symbol,getattr(p,'identifier',None) or p.ticket) for p in positions}
    groups=defaultdict(list)
    for d in executions:
        groups[d.symbol,d.position_id].append(d)
    tickets=Counter(d.ticket for rows in groups.values() for d in rows)
    items=[]
    excluded=0
    rejected=Counter()
    for (symbol,pid),group in groups.items():
        if (symbol,pid) in active:
            continue
        rows=sorted(group,key=lambda d:(d.time_msc,d.ticket))
        ins=[d for d in rows if d.entry==0]
        outs=[d for d in rows if d.entry in (1,3)]
        def reject():
            if any(origin(d)=='Aurum Instant Scalp' for d in ins):
                rejected[symbol]+=1
        if (not pid or pid<0 or not ins or not outs or len(ins)+len(outs)!=len(rows)
                or any(not d.ticket or d.ticket<0 or tickets[d.ticket]!=1 or d.type not in (0,1)
                       or not isfinite(d.time_msc) or not isfinite(d.time)
                       or d.time_msc//1000!=d.time for d in rows)
                or len({(d.type,origin(d)) for d in ins})!=1
                or any(d.type==ins[0].type for d in outs)
                or any(d.volume<=0 or d.price<=0 or not all(map(isfinite,
                    (d.volume,d.price,d.profit,d.commission,d.swap,d.fee))) for d in rows)):
            reject()
            excluded+=1
            continue
        balance=0.
        for d in rows:
            balance+=d.volume if d.entry==0 else -d.volume
            if balance<=1e-8:
                break
        if d is not rows[-1] or abs(balance)>1e-8:
            reject()
            excluded+=1
            continue
        volume=fsum(d.volume for d in ins)
        costs=fsum(d.commission+d.swap+d.fee for d in rows)
        gross=fsum(d.profit for d in rows)
        def avg(fills):
            return fsum(d.volume*d.price for d in fills)/fsum(d.volume for d in fills)
        items.append(dict(position=str(pid),symbol=symbol,source=origin(ins[0]),
            side='Buy' if ins[0].type==0 else 'Sell',volume=volume,
            opened=int(ins[0].time),closed=int(outs[-1].time),
            seconds=round((outs[-1].time_msc-ins[0].time_msc)/1000,3),
            entry=avg(ins),exit=avg(outs),gross=gross,costs=costs,net=round(gross+costs,8),
            exits=len(outs),reason=reason(mt5,outs[-1]),exit_source=origin(outs[-1])))
        if full:
            items[-1].update(_closed_msc=outs[-1].time_msc,
                             _entry_deal=ins[0].ticket if len(ins)==1 else None)
    items.sort(key=lambda p:p.get('_closed_msc',p['closed']),reverse=True)
    if full:
        return dict(positions=items,excluded=excluded,total=len(items),rejected=rejected)
    return dict(positions=items[:LIMIT],excluded=excluded,total=len(items))

