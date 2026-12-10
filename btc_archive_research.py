"""Download public BTCUSDT spot archives and run isolated research.
No MT5 connection, orders, credentials, or broker training writes.
"""
import argparse
import csv
import hashlib
import io
import json
import os
import time
import zipfile
from datetime import datetime,timezone
from pathlib import Path
from urllib.request import urlopen,Request
from math import isfinite
from collections import defaultdict
from analyzer import Candle,LOOKBACK,SETUPS,signal,retest_signals,structure_context
from movement_research import evaluate
from entry_research import evaluate as evaluate_entries
from market_risk import evaluate as evaluate_risk
from session_lifecycle import evaluate as evaluate_lifecycle

ROOT=Path(__file__).resolve().parent
FOLDER=ROOT/"private"/"btc-research"
BASE="https://data.binance.vision/data/spot/monthly/klines/BTCUSDT/15m/"
MAX_BYTES=8*1024*1024

def download(url,limit):
    with urlopen(Request(url,headers={"User-Agent":"Aurum research"}),timeout=30) as response:
        data=response.read(limit+1)
    if len(data)>limit:
        raise ValueError("Archive exceeds size limit")
    return data

def months(count,now):
    current=now.year*12+now.month-1
    for n in range(current-count,current):
        y,m=divmod(n,12)
        yield f"{y:04d}-{m+1:02d}"

def parse(blob,month):
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names=z.infolist()
        if len(names)!=1 or names[0].file_size>MAX_BYTES:
            raise ValueError("Unexpected archive contents")
        with z.open(names[0]) as raw:
            for row in csv.reader(io.TextIOWrapper(raw,encoding="utf-8")):
                if row and row[0]=="open_time":
                    continue
                if len(row)<7:
                    raise ValueError("Invalid kline row")
                stamp=int(row[0])
                t=stamp//1000000 if stamp>=10**15 else stamp//1000
                o,h,l,c=map(float,row[1:5])
                if (t%900 or datetime.fromtimestamp(t,timezone.utc).strftime("%Y-%m")!=month
                        or not all(isfinite(x) and x>0 for x in (o,h,l,c))
                        or h<max(o,c,l) or l>min(o,c,h)):
                    raise ValueError("Invalid timestamp or OHLC")
                yield Candle(t,o,h,l,c,0.)

def load(month):
    name=f"BTCUSDT-15m-{month}.zip"
    cached=FOLDER/name
    check=FOLDER/(name+".CHECKSUM")
    if cached.exists() and check.exists():
        blob=cached.read_bytes()
        expected=check.read_text(encoding="ascii").split()[0].lower()
    else:
        checksum=download(BASE+name+".CHECKSUM",4096)
        expected=checksum.decode("ascii").split()[0].lower()
        blob=download(BASE+name,MAX_BYTES)
        if hashlib.sha256(blob).hexdigest()!=expected:
            raise ValueError("SHA256 mismatch: "+month)
        cached.write_bytes(blob)
        check.write_bytes(checksum)
    if hashlib.sha256(blob).hexdigest()!=expected:
        raise ValueError("Cached SHA256 mismatch: "+month)
    return list(parse(blob,month))

def aggregate(bars,period):
    groups=defaultdict(list)
    for b in bars:
        groups[b.time//period*period].append(b)
    return [Candle(t,g[0].open,max(b.high for b in g),min(b.low for b in g),g[-1].close,0.)
            for t,g in sorted(groups.items()) if len(g)==period//900 and
            all(b.time==t+j*900 for j,b in enumerate(g))]

def candidates(bars):
    decisions=[b.time+900 for b in bars[LOOKBACK:]]
    h1=structure_context(aggregate(bars,3600),3600,decisions)
    h4=structure_context(aggregate(bars,14400),14400,decisions)
    breakout=[signal(bars[i-LOOKBACK:i],bars[i],SETUPS[0]) for i in range(LOOKBACK,len(bars))]
    sweep=[signal(bars[i-LOOKBACK:i],bars[i],SETUPS[1]) for i in range(LOOKBACK,len(bars))]
    retest=list(retest_signals(bars,breakout))
    raw=defaultdict(list)
    aligned=defaultdict(list)
    for j,rows in enumerate(zip(breakout,sweep,retest)):
        i=j+LOOKBACK
        if bars[i].time-bars[i-LOOKBACK].time!=LOOKBACK*900:
            continue
        for name,setup in zip(SETUPS,rows):
            side=setup.get("direction")
            if side:
                raw[i].append((name,setup))
                if h1[j]==side and h4[j]==side:
                    aligned[i].append((name,setup))
    return raw,aligned

def confirmed(bars,source):
    """Wait one closed candle for directional follow-through; enter next open."""
    out=defaultdict(list)
    for i,items in source.items():
        if i+1>=len(bars) or bars[i+1].time-bars[i].time!=900:
            continue
        name,setup=items[0]
        b=bars[i+1]
        side=setup["direction"]
        if side*(b.close-bars[i].close)<=0 or side*(b.close-setup["stop"])<=0:
            continue
        plan=dict(setup,zone=[b.close-.15*setup["atr"],b.close+.15*setup["atr"]])
        out[i+1].append((name,plan))
    return out

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--months",type=int,default=60,choices=range(3,61),metavar="3-60")
    args=parser.parse_args()
    FOLDER.mkdir(parents=True,exist_ok=True)
    all_rows={}
    missing=[]
    loaded=[]
    for month in months(args.months,datetime.now(timezone.utc)):
        print("BTCUSDT",month,flush=True)
        try:
            bars=load(month)
            if not bars:
                raise ValueError("Empty month")
            month_rows={b.time:b for b in bars}
            if len(month_rows)!=len(bars) or all_rows.keys() & month_rows.keys():
                raise ValueError("Duplicate timestamp")
            all_rows.update(month_rows)
            loaded.append(month)
        except Exception as exc:
            missing.append(dict(month=month,error=str(exc)))
            print("Skipped:",exc,flush=True)
    bars=sorted(all_rows.values(),key=lambda b:b.time)
    if len(bars)<9000:
        raise RuntimeError("Too little verified history; see download errors. No new report written.")
    raw,aligned=candidates(bars)
    start=len(bars)*3//4
    report=dict(source="Binance BTCUSDT spot; NOT Exness BTCUSDm",built_at=time.time(),
                candles=len(bars),first=bars[0].time,last=bars[-1].time,holdout_first=bars[start].time,
                loaded_months=loaded,missing_months=missing,
                missing_intervals=sum((b.time-a.time)//900-1 for a,b in zip(bars,bars[1:])),
                raw_decisions=len(raw),aligned_decisions=len(aligned),
                studies={name:{str(fee):evaluate(bars,rows,start,fee_bps=fee,extra_r=.02)
                               for fee in (10.,20.)} for name,rows in (("raw",raw),("aligned",aligned),("aligned confirmation",confirmed(bars,aligned)))})
    report['entry_research']={str(fee):evaluate_entries(bars,aligned,start,fee) for fee in (10.,20.)}
    report['risk_research']={str(fee):evaluate_risk(bars,aligned,start,"btc",fee) for fee in (10.,20.)}
    report['lifecycle_research']={str(fee):evaluate_lifecycle(bars,aligned,"btc",fee) for fee in (10.,20.)}
    path=FOLDER/"report.json"
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(report,indent=2,allow_nan=False),encoding="utf-8")
    os.replace(tmp,path)
    print("Saved",path,"candles",len(bars),"aligned decisions",len(aligned),flush=True)
    print("COVERAGE",json.dumps(dict(months=len(loaded),missing=missing,gaps=report["missing_intervals"],raw=len(raw),aligned=len(aligned))),flush=True)
    for fee,study in report["entry_research"].items():
        print("ENTRY_RESEARCH",fee,json.dumps(dict(selected=study["selected_policy"],counts=study["counts"],
            median_cost_r=study["median_baseline_estimated_cost_r"],
            policies={p:r["holdout"] for p,r in study["policies"].items()})),flush=True)

    for fee,study in report["risk_research"].items():
        print("RISK_RESEARCH",fee,json.dumps(dict(selected=study["selected_policy"],counts=study["counts"],
            policies={p:dict(holdout=r["holdout"],reasons=r["reasons"]) for p,r in study["policies"].items()},
            forward=study["forward"])),flush=True)

    for fee,study in report["lifecycle_research"].items():
        print("LIFECYCLE_RESEARCH",fee,json.dumps(dict(counts=study["counts"],policies=study["policies"],
            adaptive=study["adaptive"],matched_baseline=study["matched_baseline"],folds=study["folds"])),flush=True)

if __name__=="__main__":
    main()
