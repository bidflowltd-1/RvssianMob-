"""Forward-only setup research. No trading API or order objects."""
from collections import deque
from statistics import median
from math import isfinite
import sqlite3

NAMES = ('Momentum', 'Pullback', 'Breakout retest', 'Liquidity sweep',
         'Range reaction', 'Trendline reaction', 'Volatility expansion')


def detect(prices, spread):
    """Five-second midpoint samples. Signed coordinates mirror buys and sells."""
    if len(prices) < 37:
        return {}
    hits = {}
    for side in (1, -1):
        p = [side*v for v in prices[-37:]]
        old, recent, now = p[:-5], p[-5:-1], p[-1]
        high, low = max(old), min(old)
        width = high-low
        noise = median(abs(a-b) for a,b in zip(old,old[1:]))
        unit = max(noise, spread*.5, width*.02, 1e-9)
        if width < 5*unit or now-recent[-1] < .4*unit:
            continue
        trend = old[-1]-old[0]
        impulse = now-recent[0]
        travel = sum(abs(a-b) for a,b in zip(recent,recent[1:]+[now]))
        def add(index, floor):
            risk = now-floor+unit+spread
            if risk >= 3*spread and risk <= width*1.5 and risk > 0:
                hits[NAMES[index]] = (side, risk)
        if trend > .35*width and impulse >= 2*unit and impulse >= .65*travel:
            add(0, min(recent))
        if trend > .4*width and min(recent) < old[-1]-1.5*unit and now > min(recent)+unit and now < high:
            add(1, min(recent))
        if max(recent[:2]) > high+unit and abs(recent[-1]-high) <= unit and now > high+unit:
            add(2, min(recent[-2:]))
        if min(recent) < low-unit and now > low+unit:
            add(3, min(recent))
        if abs(trend) < .3*width and low-unit <= min(recent) <= low+unit and low+unit < now < low+.4*width:
            add(4, min(recent))
        # Project two confirmed, separated swing lows to the last sample.
        pivots = [i for i in range(2,len(old)-2)
                  if old[i] == min(old[i-2:i+3]) and old[i] < old[i-1]]
        if pivots:
            b = pivots[-1]
            a = next((i for i in reversed(pivots) if i <= b-6),None)
            if a is not None and old[b] > old[a]:
                slope = (old[b]-old[a])/(b-a)
                line = lambda i: old[b]+slope*(i-b)
                if (all(p[i] >= line(i)-unit for i in range(a,36))
                        and abs(p[35]-line(35)) <= unit and now > line(36)+unit):
                    add(5, min(p[35],line(36)))
        box = old[-10:]
        if max(box)-min(box) < .35*width and max(recent) <= max(box)+unit and now > max(box)+unit:
            add(6, min(recent))
    return hits


class Scanner:
    def __init__(self, path):
        self.db = sqlite3.connect(path,timeout=.025)
        self.db.execute("""CREATE TABLE IF NOT EXISTS forward_v2(
            account TEXT, setup TEXT, stamp REAL, side INTEGER, risk REAL,
            status TEXT, result REAL, favorable REAL, adverse REAL, selected INTEGER,
            PRIMARY KEY(account,setup,stamp))""")
        self.account = None
        self.active = {}
        self.samples = deque(maxlen=37)
        self.last = self.last_sample = None
        self.seconds = self.events = self.selected = 0
        self.summary = {}
        self.latest = []
        self.picks = {}
        self.next_review = 0

    def review(self, t):
        self.summary = {}
        for name,n,total,wins,days,stress,peak in self.db.execute(
                """SELECT setup,count(*),sum(result),sum(result>0),count(distinct cast(stamp/86400 as integer)),
                   sum(result-.05),max(result) FROM forward_v2
                   WHERE account=? AND stamp>=? AND stamp<? AND result IS NOT NULL GROUP BY setup""",
                (self.account,t-30*86400,t-100)):
            self.summary[name] = dict(count=n,net=round(total,3),wins=wins,days=days,
                eligible=n>=60 and days>=5 and stress>0 and total-peak>0)
        n,total,wins = self.db.execute("""SELECT count(*),sum(result),sum(result>0)
            FROM forward_v2 WHERE account=? AND stamp>=? AND stamp<? AND result IS NOT NULL
            AND selected=1""",(self.account,t-30*86400,t-100)).fetchone()
        self.picks = dict(count=n,net=round(total or 0.,3),wins=wins or 0)
        self.next_review = t+60

    def finish(self, name, status, result=None):
        a = self.active.pop(name)
        self.db.execute("""UPDATE forward_v2 SET status=?,result=?,favorable=?,adverse=?
            WHERE account=? AND setup=? AND stamp=?""",
            (status,result,a['best'],a['worst'],self.account,name,a['t']))

    def interrupt(self):
        with self.db:
            for name in list(self.active):
                self.finish(name,'incomplete')
        self.samples.clear()
        self.last = self.last_sample = None
        self.latest = []

    def step(self, account, quote):
        t,bid,ask = quote
        if not account or not all(map(isfinite,quote)) or not 0 < bid <= ask:
            return
        if account != self.account:
            self.interrupt()
            self.account = account
            self.seconds = self.events = self.selected = self.next_review = 0
            self.summary = {}
            self.picks = {}
        if self.last is not None and t <= self.last:
            return
        if self.last is not None and t-self.last > 10:
            self.interrupt()
        if self.last is not None and len(self.samples)==37:
            self.seconds += t-self.last
        self.last = t
        if t >= self.next_review:
            self.review(t)
        with self.db:
            for name, a in list(self.active.items()):
                side = a['side']
                if 'entry' not in a:
                    if t-a['t'] > 3 or ask-bid > a['risk']/3:
                        self.finish(name,'expired')
                        continue
                    a['entry'] = ask if side==1 else bid
                    a['opened'] = t
                move = side*((bid if side==1 else ask)-a['entry'])/a['risk']
                a['best'] = max(a['best'],move)
                a['worst'] = min(a['worst'],move)
                if move <= -1 or move >= 1.4 or t-a['opened'] >= 90:
                    self.finish(name,'stop' if move<=-1 else 'target' if move>=1.4 else 'timeout',
                                min(move,1.4)-.04)
            if self.last_sample is not None and int(t//5)==int(self.last_sample//5):
                return
            self.last_sample = t
            self.samples.append((bid+ask)/2)
            hits = detect(list(self.samples),ask-bid)
            self.latest = list(hits)
            new = [(name,side,risk) for name,(side,risk) in hits.items() if name not in self.active]
            if not new:
                return
            # Simultaneous detections are one opportunity. Each detector learns separately.
            self.events += 1
            eligible = [name for name,_,_ in new if self.summary.get(name,{}).get('eligible')]
            pick = None
            if eligible and not any(a['selected'] for a in self.active.values()):
                pick = max(eligible,key=lambda k:self.summary[k]['net']/self.summary[k]['count'])
                self.selected += 1
            for name,side,risk in new:
                self.active[name] = dict(t=t,side=side,risk=risk,best=0.,worst=0.,selected=name==pick)
                self.db.execute("INSERT INTO forward_v2 VALUES(?,?,?,?,?,'pending',NULL,NULL,NULL,?)",
                                (account,name,t,side,risk,int(name==pick)))

    def snapshot(self):
        return dict(account=self.account,stamp=self.last,warm=len(self.samples)==37,
                    seconds=round(self.seconds),events=self.events,selected=self.selected,
                    per_hour=round(self.events*3600/self.seconds,2) if self.seconds>=1800 else None,
                    latest=self.latest,summary=self.summary,names=NAMES,picks=self.picks)

    def close(self):
        try:
            self.interrupt()
        finally:
            self.db.close()
