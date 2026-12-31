"""Frozen prospective research scorecard; no order or strategy authority."""
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from math import isfinite
from movement_research import stats

PROTOCOL="forward-validation-v1"
PRIORITY=("Range breakout","Liquidity sweep","Breakout retest")
FEES=(0,2,5,10)
# Reserve full six-hour paper lifetime plus maximum entry delay and gap tolerance.
RESERVE=6*3600+120+30
MIN_RESOLVED=50
MIN_DAYS=30
FROZEN_FILTER={"XAUUSDm":(1.25,.35),"BTCUSDm":(1.,.20)}
SCHEMA="""
CREATE TABLE IF NOT EXISTS forward_validation(
 account INTEGER, server TEXT, symbol TEXT, bar INTEGER, protocol TEXT,
 registered REAL, setup TEXT, state TEXT, filtered INTEGER,
 PRIMARY KEY(account,server,symbol,bar,protocol));
CREATE TABLE IF NOT EXISTS forward_protocol(
 protocol TEXT PRIMARY KEY, started REAL NOT NULL);
"""

def init(db,now):
    db.executescript(SCHEMA)
    db.execute("INSERT OR IGNORE INTO forward_protocol VALUES(?,?)",(PROTOCOL,now))
    db.commit()

def register(db,message,now):
    """Called only for a newly observed candle, before any subsequent outcomes."""
    account,server,symbol,bar=(message[k] for k in ("account","server","symbol","bar"))
    key=(account,server,symbol)
    started=db.execute("SELECT started FROM forward_protocol WHERE protocol=?",(PROTOCOL,)).fetchone()[0]
    if bar+900<started:return
    # No alternate setup selection based on fill or outcome.
    items={x["setup"]:x for x in message["setups"]}
    if not all(p in items for p in PRIORITY):
        db.execute("INSERT OR IGNORE INTO forward_validation VALUES(?,?,?,?,?,?,?,?,?)",
                   (*key,bar,PROTOCOL,now,None,"incomplete setup list",0))
        return
    chosen=next((p for p in PRIORITY if items[p].get("aligned") and
                 (items[p].get("plan") or {}).get("direction") in (-1,1)),None)
    state="no aligned setup"
    filtered=0
    if chosen:
        last=db.execute("""SELECT MAX(registered) FROM forward_validation
               WHERE account=? AND server=? AND symbol=? AND protocol=? AND state='scheduled'""",(*key,PROTOCOL)).fetchone()[0]
        if last is not None and now<last+RESERVE:state="overlap skipped"
        else:
            row=db.execute("""SELECT status,side,entry,stop,risk,payload FROM observations WHERE account=? AND server=? AND symbol=? AND bar=? AND setup=?""",
                           (*key,bar,chosen)).fetchone()
            state="scheduled" if row is not None else "missing observation"
            if row is not None and row["status"]=="open" and row["risk"]>0:
                data=json.loads(row["payload"])
                width=row["side"]*(data["close"]-row["stop"])/data["plan"]["atr"]
                proxy=(data["quote_ask"]-data["quote_bid"])/row["risk"]+.02
                minimum,cap=FROZEN_FILTER[symbol]
                filtered=int(minimum<=width<=4. and proxy<=cap)
    db.execute("INSERT OR IGNORE INTO forward_validation VALUES(?,?,?,?,?,?,?,?,?)",
               (*key,bar,PROTOCOL,now,chosen,state,filtered))

def net(row,fee):
    if row["outcome"]=="rejected":return 0.
    if row["outcome"]!="resolved":return None
    r,entry,risk=row["r"],row["entry"],row["risk"]
    if any(x is None or not isfinite(x) for x in (r,entry,risk)) or risk<=0:return None
    return r-fee/10000*entry/risk

def describe(values,opportunities):
    result=stats(values)
    result.update(known_opportunities=len(values),scheduled=opportunities,
                  mean_per_known_opportunity=mean(values) if values else None)
    # stats() counts zeros as trades; here its trade count is not used.
    result.pop("trades",None)
    result.pop("win_rate",None)
    return result

def score(db,account,server,symbol,now):
    started=db.execute("SELECT started FROM forward_protocol WHERE protocol=?",(PROTOCOL,)).fetchone()[0]
    rows=db.execute("""SELECT v.*,o.status AS outcome,o.r,o.entry,o.risk
        FROM forward_validation v LEFT JOIN observations o ON
        (v.account,v.server,v.symbol,v.bar,v.setup)=(o.account,o.server,o.symbol,o.bar,o.setup)
        WHERE v.account=? AND v.server=? AND v.symbol=? AND v.protocol=? ORDER BY v.registered,v.bar""",
        (account,server,symbol,PROTOCOL)).fetchall()
    states=Counter(r["state"] for r in rows)
    scheduled=[r for r in rows if r["state"]=="scheduled"]
    outcomes=Counter(r["outcome"] or "missing" for r in scheduled)
    filtered=Counter(r["outcome"] or "missing" for r in scheduled if r["filtered"])
    # Common known pairs: never silently replace a censored baseline with zero.
    known=[r for r in scheduled if net(r,0) is not None]
    scenarios={}
    for fee in FEES:
        a=[net(r,fee) for r in known]
        b=[v if r["filtered"] else 0. for r,v in zip(known,a)]
        filtered_values=[v for r,v in zip(known,a) if r["filtered"] and r["outcome"]=="resolved"]
        scenarios[str(fee)]=dict(baseline=describe(a,len(scheduled)),
                                  filtered=describe(b,len(scheduled)),
                                  paired_difference=describe([y-x for x,y in zip(a,b)],len(scheduled)),
                                  filtered_resolved_mean=mean(filtered_values) if filtered_values else None)
    weeks=defaultdict(list)
    for r in scheduled:
        dt=datetime.fromtimestamp(r["registered"],timezone.utc).isocalendar()
        weeks[f"{dt.year}-W{dt.week:02d}"].append(r)
    weekly=[]
    for week,group in sorted(weeks.items()):
        usable=[r for r in group if net(r,0) is not None]
        weekly.append(dict(week=week,scheduled=len(group),known=len(usable),
            filtered_resolved=sum(r["filtered"] and r["outcome"]=="resolved" for r in group),
            baseline_net=sum(net(r,0) for r in usable),
            filtered_net=sum(net(r,0) for r in usable if r["filtered"])))
    first=rows[0]["registered"] if rows else None
    days=max(0.,(now-first)/86400) if first is not None else 0.
    terminal=outcomes["resolved"]+outcomes["censored"]+outcomes["rejected"]+outcomes["missing"]
    unknown=outcomes["censored"]+outcomes["missing"]
    censor_fraction=unknown/terminal if terminal else None
    milestones=dict(days=days,min_days=MIN_DAYS,filtered_resolved=filtered["resolved"],
                    min_filtered_resolved=MIN_RESOLVED,censored_fraction=censor_fraction,
                    max_censored_fraction=.10)
    ready=days>=MIN_DAYS and filtered["resolved"]>=MIN_RESOLVED and censor_fraction is not None and censor_fraction<=.10
    return dict(protocol=PROTOCOL,started=started,first_observed=first,states=dict(states),outcomes=dict(outcomes),
                filtered_outcomes=dict(filtered),known_pairs=len(known),scenarios=scenarios,weekly=weekly,
                milestones=milestones,review_ready=ready,
                notes="Only new observed candles after protocol registration; fixed setup priority, full six-hour reservation even on no-fill. Baseline H1/H4 aligned; candidate adds frozen cost/risk filter (Gold 1.25 ATR / 0.35R; BTC 1 ATR / 0.20R; maximum 4 ATR). Paired known outcomes only; censored/open unknown, no-fill zero. Spread already included; additional bps scenarios exclude actual commissions and swap. No statistical proof, no automatic promotion.")


PROMOTION_PROTOCOL = "walk-forward-promotion-v1"
DEFAULT_PROMOTION_THRESHOLDS = {
    "min_oos_trades": 30,
    "min_expectancy_r": 0.0,
    "min_profit_factor": 1.05,
    "max_drawdown_r": 25.0,
    "require_bootstrap_ci_low_above": 0.0,
    "max_cost_share": 0.60,
    "min_positive_window_fraction": 0.50,
}


def _threshold_map(thresholds):
    merged = dict(DEFAULT_PROMOTION_THRESHOLDS)
    if thresholds:
        merged.update(thresholds)
    return merged


def _combined_summary(report):
    combined = report.get("combined") or {}
    return combined.get("summary") or combined


def evaluate_promotion(report, thresholds=None, strategy=None, symbol=None):
    """Decide whether a frozen walk-forward report may promote a strategy change.

    Live activation stays unchanged unless the operator runs this gate. A
    passing result is necessary but still not a guarantee of future profit.
    """
    limits = _threshold_map(thresholds)
    if strategy and symbol:
        block = (report.get("isolated") or {}).get(f"{strategy}|{symbol}") or {}
        summary = block.get("summary") or {}
        windows = block.get("windows") or []
        scope = f"{strategy}|{symbol}"
    elif strategy:
        block = (report.get("per_strategy") or {}).get(strategy) or {}
        summary = block.get("summary") or {}
        windows = block.get("windows") or []
        scope = strategy
    else:
        summary = _combined_summary(report)
        windows = (report.get("combined") or {}).get("windows") or []
        scope = "combined"
    trades = summary.get("trades") or 0
    expectancy = summary.get("expectancy_r")
    profit_factor = summary.get("profit_factor")
    drawdown = summary.get("max_drawdown_r")
    cost_share = summary.get("cost_share")
    interval = summary.get("bootstrap_expectancy_r") or {}
    scored_windows = [row for row in windows if row.get("trades")]
    positive = sum(1 for row in scored_windows if (row.get("net_r") or 0) > 0)
    window_fraction = (positive / len(scored_windows)) if scored_windows else None
    checks = {
        "protocol": report.get("protocol") == "aurum-walk-forward-v1",
        "trades": trades >= limits["min_oos_trades"],
        "expectancy": expectancy is not None and expectancy > limits["min_expectancy_r"],
        "profit_factor": profit_factor is not None and profit_factor >= limits["min_profit_factor"],
        "drawdown": drawdown is not None and drawdown <= limits["max_drawdown_r"],
        "bootstrap": interval.get("low") is not None and interval["low"] > limits["require_bootstrap_ci_low_above"],
        "costs": cost_share is None or cost_share <= limits["max_cost_share"],
        "windows": window_fraction is not None and window_fraction >= limits["min_positive_window_fraction"],
    }
    failed = [name for name, passed in checks.items() if not passed]
    return dict(protocol=PROMOTION_PROTOCOL, scope=scope, passed=not failed, checks=checks,
                failed=failed, thresholds=limits, trades=trades, expectancy_r=expectancy,
                profit_factor=profit_factor, max_drawdown_r=drawdown, cost_share=cost_share,
                bootstrap_low=interval.get("low"), positive_window_fraction=window_fraction,
                notes="Opt-in gate over frozen walk-forward results. Default live strategy activation is unchanged.")


def load_promotion_thresholds(path):
    if path is None:
        return dict(DEFAULT_PROMOTION_THRESHOLDS)
    payload = json.loads(Path(path).read_text(encoding="utf8"))
    return _threshold_map(payload.get("thresholds") or payload)
