"""Read-only scalp signal updates for the independent MT5 quote process."""
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from market_sessions import session
from scalp import Candle, DAILY_LIMIT, DAY, all_plans, daily_review, replay
from training import closed_rates
from intraday_scalp import STRATEGIES as ORDER_STRATEGIES, latest_plan
from scalp_review import order_review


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


class ScalpFeed:
    def __init__(self):
        self.account = None
        self.minute = None
        self.review = None
        self.latest = {}
        self.review_day = None
        self.quota = None
        self.order_plans = {}

    def update(self, mt5, sample):
        account = sample['server'], sample['account']
        minute = int(sample['sampled_at'])//60*60
        if self.account != account:
            self.__init__()
            self.account = account
        quotes = sample['quotes'].get('XAUUSDm', {})
        quote_time = quotes.get('time_msc',0)/1000
        quote_age = sample['sampled_at']-quote_time
        if not -2 <= quote_age <= 10:
            return dict(status='Waiting for a fresh gold quote.', signals={}, review=self.review)
        if minute != self.minute:
            day = minute//DAY*DAY
            info = mt5.symbol_info('XAUUSDm')
            count = 31*1440 if self.review_day!=day else max(400,(minute-day)//60)
            rows = closed_rates(mt5,'XAUUSDm',mt5.TIMEFRAME_M1,count)
            bars = [Candle(int(r['time']),float(r['open']),float(r['high']),float(r['low']),
                           float(r['close']),float(r['spread'])*info.point) for r in rows
                    if int(r['time']) >= day-30*DAY]
            if not bars or bars[-1].time!=minute-60:
                return dict(status='Waiting for the latest completed M1 candle.',signals={},review=self.review)
            if self.review_day!=day:
                opportunities=defaultdict(list)
                ledger=replay([bar for bar in bars if bar.time<day],opportunities=opportunities)
                self.review = daily_review(ledger,day,opportunities)
                self.review['orders'] = order_review(bars,day)
                self.review['history_days']=(day-bars[0].time)/DAY
                self.review_day = day
            self.latest = {key:plan for _,key,plan in all_plans(bars[-400:],latest_only=True)}
            today = [bar for bar in bars if bar.time>=day]
            self.order_plans = ({key:latest_plan(today,key) for key in ORDER_STRATEGIES}
                                if today and today[-1].time==minute-60 else {})
            self.minute = minute
        signals, risky = {}, {}
        spread = quotes['ask']-quotes['bid']
        current_session = session(minute)
        for key, plan in self.latest.items():
            entry = quotes['ask'] if plan['direction']==1 else quotes['bid']
            risk = plan['direction']*(entry-plan['stop'])
            if not (plan['zone'][0]<=entry<=plan['zone'][1] and risk>0 and spread<=.2*risk):
                continue
            evidence=(self.review or {}).get('variants',{}).get(key,{}).get('sessions',{}).get(current_session,{})
            reasons=[]
            if spread>.10*risk:
                reasons.append('Spread exceeds 10% of stop distance.')
            if evidence.get('trades',0)>=8 and evidence['net_r']<0:
                reasons.append('This session has negative recent results for the selected strategy.')
            if reasons:
                risky[key]=dict(plan, entry=entry, reasons=reasons)
            else:
                signals[key] = dict(plan, entry=entry)
        if self.quota is None or self.quota[0]!=minute or (signals and not self.quota[1] and self.quota[2]<DAILY_LIMIT):
            folder=Path(__file__).resolve().parent/'private'
            folder.mkdir(exist_ok=True)
            admitted,count=reserve_signal(folder/'scalp-signals.sqlite',account,minute,bool(signals))
            self.quota=(minute,admitted,count)
        _,admitted,count=self.quota
        if not admitted:
            signals={}
        status = ('Confirmed paper setup.' if signals else
                  'Daily paper-signal cap reached.' if count>=DAILY_LIMIT else
                  'Waiting for alignment, pullback and a valid entry quote.')
        return dict(status=status,signals=signals,risky=risky,review=self.review,
                    daily_count=count,daily_limit=DAILY_LIMIT,session=current_session,order_plans=self.order_plans)
