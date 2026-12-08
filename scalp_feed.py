"""Read-only scalp signal updates for the independent MT5 quote process."""
from scalp import Candle, DAY, daily_review, plans, replay
from training import closed_rates


class ScalpFeed:
    def __init__(self):
        self.account = None
        self.minute = None
        self.review = None
        self.latest = {}
        self.review_day = None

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
            rows = closed_rates(mt5,'XAUUSDm',mt5.TIMEFRAME_M1,36000 if self.review_day!=day else 400)
            bars = [Candle(int(r['time']),float(r['open']),float(r['high']),float(r['low']),
                           float(r['close']),float(r['spread'])*info.point) for r in rows]
            if not bars or bars[-1].time!=minute-60:
                return dict(status='Waiting for the latest completed M1 candle.',signals={},review=self.review)
            if self.review_day!=day:
                self.review = daily_review(replay([bar for bar in bars if bar.time<day]),day)
                self.review['history_days']=(day-bars[0].time)/DAY
                self.review_day = day
            self.latest = {key:plan for _,key,plan in plans(bars[-400:],latest_only=True)}
            self.minute = minute
        signals = {}
        for key, plan in self.latest.items():
            entry = quotes['ask'] if plan['direction']==1 else quotes['bid']
            risk = plan['direction']*(entry-plan['stop'])
            if plan['zone'][0]<=entry<=plan['zone'][1] and risk>0 and quotes['ask']-quotes['bid']<=.2*risk:
                signals[key] = dict(plan, entry=entry)
        status = 'Confirmed paper setup.' if signals else 'Waiting for alignment, pullback and a valid entry quote.'
        return dict(status=status,signals=signals,review=self.review)
