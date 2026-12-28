"""Read-only scalp signal updates for the independent MT5 quote process."""
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from market_sessions import session
from scalp import Candle, DAILY_LIMIT, DAY, all_plans, daily_review, replay
from training import closed_rates


def reserve_signal(path, account, minute, found):
    """Count one setup per minute, shared by all variants, across restarts."""
    day = minute//DAY*DAY
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS scalp_signals (
            server TEXT, login INTEGER, minute INTEGER, PRIMARY KEY(server,login,minute))""")
        db.execute("BEGIN IMMEDIATE")
        count = db.execute("""SELECT COUNT(*) FROM scalp_signals
            WHERE server=? AND login=? AND minute>=? AND minute<?""", (*account,day,day+DAY)).fetchone()[0]
        known = db.execute("SELECT 1 FROM scalp_signals WHERE server=? AND login=? AND minute=?",
                           (*account,minute)).fetchone()
        if found and not known and count<DAILY_LIMIT:
            db.execute("INSERT INTO scalp_signals VALUES(?,?,?)",(*account,minute))
            count += 1
            known = True
        return bool(known),count


class MarketFeed:
    def __init__(self):
        self.account = None
        self.minute = None
        self.review = None
        self.latest = {}
        self.trace = {}
        self.regime = None
        self.trendline = None
        self.triangle=None
        self.triangle_levels={}
        self.review_day = None


    def update(self, mt5, sample, symbol):
        account = sample['server'], sample['account']
        minute = int(sample['sampled_at'])//60*60
        if self.account != account:
            self.__init__()
            self.account = account
        quotes = sample['quotes'].get(symbol, {})
        quote_time = quotes.get('time_msc',0)/1000
        quote_age = sample['sampled_at']-quote_time
        if not -2 <= quote_age <= 10:
            return dict(status=f'Waiting for a fresh {symbol} quote.', signals={}, review=self.review,
                        trendline=self.trendline,trendline_current=False)
        if minute != self.minute:
            day = minute//DAY*DAY
            info = mt5.symbol_info(symbol)
            rows = closed_rates(mt5,symbol,mt5.TIMEFRAME_M1,36000 if self.review_day!=day else 400)
            bars = [Candle(int(r['time']),float(r['open']),float(r['high']),float(r['low']),
                           float(r['close']),float(r['spread'])*info.point) for r in rows]
            if not bars or bars[-1].time!=minute-60:
                return dict(status='Waiting for the latest completed M1 candle.',signals={},review=self.review,
                            trendline=self.trendline,trendline_current=False)
            if self.review_day!=day:
                opportunities=defaultdict(list)
                ledger=replay([bar for bar in bars if bar.time<day],opportunities=opportunities)
                self.review = daily_review(ledger,day,opportunities)
                self.review['history_days']=(day-bars[0].time)/DAY
                self.review_day = day
            self.trace={'closed':minute,'wait':'Collecting at least 21 completed M1 candles.'}
            self.latest = {key:plan for _,key,plan in all_plans(bars[-400:],latest_only=True,trace=self.trace)}
            # Read-only study. A failure must never remove a regular Scalp signal.
            try:
                from trendline import snapshot
                self.trendline = snapshot(bars)
                try:
                    from intelligence import update
                    self.trendline['intelligence']=update(account,symbol,bars,self.trendline)
                except Exception:
                    self.trendline['intelligence']={'decision':'Local research storage or analysis unavailable'}
            except Exception as exc:
                self.trendline = dict(status=f'Trendline unavailable: {exc}')
            self.regime=None
            try:
                from trade_review import WINDOW,archive,regime
                current=mt5.account_info()
                if current and (current.server,current.login)==account:
                    self.regime=regime([(b.time,b.high,b.low,b.close) for b in bars[-WINDOW:]],minute)
                    archive(account,symbol,bars)
            except Exception:
                pass  # Research data is optional and never gates signals.
            # Optional Instant context, built here, never inside the fast quote reader.
            try:
                from instant_triangle import detect
                levels={}
                self.triangle=detect(bars,minute//120*120,levels=levels)
                self.triangle_levels=levels
            except Exception:
                self.triangle=None
                self.triangle_levels={}
            self.minute = minute
        signals, risky, blocked = {}, {}, {}
        spread = quotes['ask']-quotes['bid']
        current_session = session(minute)
        for key, plan in self.latest.items():
            entry = quotes['ask'] if plan['direction']==1 else quotes['bid']
            risk = plan['direction']*(entry-plan['stop'])
            if not plan['zone'][0]<=entry<=plan['zone'][1]:
                blocked[key]='Price is outside the entry zone.'
                continue
            if risk<=0 or spread>.2*risk:
                blocked[key]='Spread or stop distance failed.'
                continue
            evidence=(self.review or {}).get('variants',{}).get(key,{}).get('sessions',{}).get(current_session,{})
            reasons=[]
            if spread>.10*risk:
                reasons.append('Spread exceeds 10% of stop distance.')
            if evidence.get('trades',0)>=8 and evidence['net_r']<0:
                reasons.append('This session has negative recent results for the selected strategy.')
            if reasons:
                risky[key]=dict(plan, entry=entry, reasons=reasons)
                blocked[key]=' '.join(reasons)
            else:
                signals[key] = dict(plan, entry=entry, symbol=symbol)
        return dict(signals=signals,risky=risky,review=self.review,session=current_session,
                    trace=self.trace,blocked=blocked,setups=self.latest,
                    trendline=self.trendline,trendline_current=True,regime=self.regime,triangle=self.triangle,
                    triangle_levels=self.triangle_levels)


class ScalpFeed:
    """Separate market histories and one persistent account-wide signal budget."""
    def __init__(self):
        self.markets = {s: MarketFeed() for s in ('XAUUSDm','BTCUSDm')}
        self.quota = None

    def update(self, mt5, sample):
        account = sample['server'], sample['account']
        minute = int(sample['sampled_at'])//60*60
        reports = {}
        for symbol, market in self.markets.items():
            try:
                reports[symbol] = market.update(mt5,sample,symbol)
            except Exception as exc:
                reports[symbol] = dict(status=f'{symbol} analysis unavailable: {exc}',signals={})
        found = any(r['signals'] for r in reports.values())
        if not self.quota or self.quota[:2] != (account,minute) or (
                found and not self.quota[2] and self.quota[3] < DAILY_LIMIT):
            import os
            folder=Path(os.environ.get('AURUM_DATA_DIR') or Path(__file__).resolve().parent/'private')
            folder.mkdir(exist_ok=True)
            admitted,count=reserve_signal(folder/'scalp-signals.sqlite',account,minute,found)
            self.quota=(account,minute,admitted,count)
        _,_,admitted,count=self.quota
        for report in reports.values():
            if not admitted:
                for variant in report['signals']:
                    report.setdefault('blocked',{})[variant]='Shared daily signal limit reached.'
                report['signals']={}
            report.setdefault('status','Confirmed paper setup.' if report['signals'] else
                'Daily paper-signal cap reached.' if count>=DAILY_LIMIT else
                'Waiting for alignment, pullback and a valid entry quote.')
            report.update(daily_count=count,daily_limit=DAILY_LIMIT)
        return dict(markets=reports,daily_count=count,daily_limit=DAILY_LIMIT)

