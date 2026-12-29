"""Personal bid-chart rules. Host holds its broker lock for all mutations.

Watches and approvals deliberately do not survive a host restart. The browser
saves drawings only. No MT5 calls or persistent order queue in this module.
"""
from contextlib import closing
from math import isfinite
import json
import sqlite3
from uuid import uuid4

from instant_demo import CONTRACTS, MAX_POSITION_LOTS, identity
from trade_review import archive_path


def history(pair, symbol, after, *, deep=False):
    if symbol not in CONTRACTS or after < 0 or after > 10**11:
        raise ValueError('Invalid chart request.')
    path = archive_path()
    if not path.exists():
        return []
    market = json.dumps([pair[1], pair[0], symbol])
    with closing(sqlite3.connect(path, timeout=.1)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='chart_open'").fetchone():
            return []
        return list(db.execute(
            'SELECT t,o,h,l,c FROM candles JOIN chart_open USING(market,t) '
            'WHERE market=? AND t>? ORDER BY t DESC LIMIT ?', (market, after, 36000 if deep else 2400)))[::-1]


def number(x):
    return type(x) in (float, int) and 0 < x < 1e9 and isfinite(x)


def validate(body, now):
    shape, event, side = (body.get(k) for k in ('shape', 'event', 'side'))
    points = body.get('points')
    position = shape == 'position'
    if (shape not in ('level', 'zone', 'line', 'position') or event not in ('touch', 'rejection', 'breakout')
            or side not in ('Buy', 'Sell') or (not position and not number(body.get('distance')))
            or not isinstance(points, list) or len(points) != (1 if shape in ('level','position') else 2)):
        raise ValueError('Choose a drawing, direction, rule and positive stop distance.')
    for p in points:
        if (not isinstance(p, list) or len(p) != 2 or type(p[0]) is not int
                or not 0 < p[0] <= now + 86400 or not number(p[1])):
            raise ValueError('Invalid time or price.')
    if position:
        entry = points[0][1]
        stop, target, lots = (body.get(k) for k in ('stop', 'target', 'lots'))
        confirm_move = body.get('confirm_move', False)
        if (not all(number(v) for v in (stop, target, lots)) or lots > MAX_POSITION_LOTS
                or type(confirm_move) is not bool
                or not (stop < entry < target if side == 'Buy' else target < entry < stop)):
            raise ValueError('Check the lot size, side, entry, stop and target.')
        return dict(shape=shape, points=points, event=event, side=side, distance=abs(entry-stop),
                    stop=stop, target=target, lots=lots, confirm_move=confirm_move)
    if shape == 'line' and points[0][0] == points[1][0]:
        raise ValueError('Choose two different times for a trendline.')
    if shape == 'zone' and points[0][1] == points[1][1]:
        raise ValueError('Draw a wider zone.')
    return dict(shape=shape, points=points, event=event, side=side, distance=body['distance'])


def bounds(rule, stamp):
    points = rule['points']
    t, price = points[0]
    if rule['shape'] == 'zone':
        return sorted((price, points[1][1]))
    if rule['shape'] == 'line':
        end, value = points[1]
        price += (stamp - t) * (value - price) / (end - t)
    return price, price


def region(rule, stamp, bid):
    lo, hi = bounds(rule, stamp)
    return -1 if bid < lo else 1 if bid > hi else 0


def plan_price(rule, bid, ask):
    # A long position enters at ask. Ordinary drawing rules retain bid-chart semantics.
    return ask if rule['shape'] == 'position' and rule['side'] == 'Buy' else bid


def plan_valid(rule, bid, ask):
    if rule['shape'] != 'position':
        return True
    entry = rule['points'][0][1]
    price = plan_price(rule, bid, ask)
    return (abs(price-entry) <= .10*rule['distance'] + 1e-10
            and ask-bid <= .20*rule['distance'] + 1e-10
            and min(rule['stop'],rule['target']) < bid <= ask < max(rule['stop'],rule['target']))


def matches(rule, stamp, bid, ask):
    direction = 1 if rule['side'] == 'Buy' else -1
    if not plan_valid(rule, bid, ask):
        return False
    area = region(rule, stamp, plan_price(rule, bid, ask))
    if rule['event'] == 'touch' and not rule.get('confirm_move'):
        return area == 0 or (rule['shape'] != 'zone' and area == -direction)
    return area == direction


def fresh(report, symbol, now):
    q = report.get('quotes', {}).get(symbol, {})
    if (report.get('error') or report.get('stale') or not report.get('reader_running')
            or not -1 <= now - report.get('sampled_at', 0) <= 3 or q.get('error')
            or not number(q.get('bid')) or not number(q.get('ask')) or q['ask'] < q['bid']
            or not -1 <= now - q.get('time_msc', 0)/1000 <= 3):
        return None
    return q


class Desk:
    def __init__(self):
        self.clear()

    def clear(self):
        self.owner = None
        self.items = {}

    def view(self, pair):
        # Immutable snapshots can be copied by live-feed handlers without
        # waiting on MT5. Only publish the current paired account.
        items = self.items
        return {s: r for s, r in list(items.items()) if r['account'] == identity(pair)}

    def command(self, pair, body, now):
        key = identity(pair)
        symbol = body.get('symbol')
        action = body.get('action')
        if body.get('account') != key or symbol not in CONTRACTS:
            raise ValueError('Reconnect to the matching MT5 account.')
        if self.owner != pair:
            self.clear()
            self.owner = pair
        r = self.items.get(symbol)
        if action == 'watch':
            if r and r['phase'] != 'done':
                raise ValueError('Stop the current watch before replacing it.')
            self.items[symbol] = dict(validate(body, now), id=uuid4().hex, account=key, symbol=symbol,
                                      armed=now, phase='watch', message='Waiting for a fresh starting bid.')
            return
        if not r or body.get('id') != r['id']:
            raise ValueError('That watch has changed. Refresh the chart.')
        if action == 'cancel':
            del self.items[symbol]
            return
        if (action != 'approve' or body.get('confirm') != 'DEMO' or r['phase'] != 'alert'
                or body.get('alert') != r.get('alert') or not now < r['expires']):
            raise ValueError('Review a current demo alert. Expired approvals cannot be reused.')
        self.items[symbol] = dict(r, phase='queued', deadline=min(now + 3, r['expires']),
                                  message='Approved once. Checking MT5 and account limits.')

    @staticmethod
    def observe(r, q, now):
        if not q:
            return dict(r, last=None, visited=False, samples=[], pending=None, message='Quotes delayed. Waiting for a fresh starting bid.')
        stamp, bid = q['time_msc']/1000, q['bid']
        if stamp <= r['armed'] or (r.get('last') and stamp <= r['last']):
            return r
        lo, hi = bounds(r, stamp)
        if not number(lo) or not number(hi):
            return dict(r, phase='done', message='Trendline left the price range.')
        side = 1 if r['side'] == 'Buy' else -1
        executable = plan_price(r, bid, q['ask'])
        current = region(r, stamp, executable) * side
        event = r['event']
        prev = r.get('previous') if r.get('last') and stamp - r['last'] <= 3 else None
        approach = prev == 1 and current <= 0
        crossed = prev == -1 and current >= 0
        visited = prev is not None and r.get('visited', False)
        if r['shape'] == 'zone' and current < 0:
            visited = approach = False  # A skipped zone is not a sampled touch.
        if event == 'breakout':
            visited = crossed or (visited and current >= 0)
            hit = visited and current == 1
        elif event == 'rejection':
            visited = visited or approach
            hit = visited and current == 1
        else:
            hit = approach
        result = dict(r, last=stamp, previous=current, visited=visited,
                      message='Watching for ' + event + (' · area reached' if visited else ''))
        if r.get('confirm_move'):
            # A short rolling swing of real bids, with no history replay across gaps.
            samples = r.get('samples', []) if prev is not None else []
            result['samples'] = (samples + [side*bid])[-3:]
            pending = r.get('pending') if prev is not None else None
            if hit and not pending:
                pending = stamp
            result['pending'] = pending
            if not pending:
                return result
            if stamp - pending > 12:
                return dict(result, phase='done', message='No confirmed reaction within 12s. Watch again.')
            checks = [(len(samples) >= 2 and side*bid > samples[-1] > samples[-2], 'two directional moves'),
                      (len(samples) == 3 and side*bid > max(samples), 'a break of the prior three bids'),
                      (current > 0, 'a move to the planned side of entry'),
                      (q['ask']-bid <= .20*r['distance'], 'a tighter spread')]
            missing = [name for passed,name in checks if not passed]
            if missing:
                return dict(result, message='Entry reached. Waiting for '+', '.join(missing)+'.')
            hit = True
        if hit:
            if not plan_valid(r, bid, q['ask']):
                return dict(result, phase='done', message='Price outside the plan, spread too wide or entry moved more than 10% of risk.')
            price = q['ask'] if side == 1 else bid
            area = f"{lo:.10g}" if lo == hi else f"{lo:.10g}–{hi:.10g}"
            source = 'ask' if r['shape']=='position' and side==1 else 'bid'
            reason = f"{r['side']} · {r['shape']} {event} · {source} {executable:.10g} · level {area}"
            if r.get('confirm_move'):
                reason += ' · Momentum, three-bid break and spread confirmed.'
            result.update(phase='alert', alert=uuid4().hex, expires=now+30, price=price,
                          trigger=bid, reason=reason, message='Review this setup within 30 seconds.')
        return result

    def cycle(self, pair, report, now, submit):
        if self.owner != pair or (report.get('account') and (report['account'], report.get('server')) != pair):
            self.clear()
            return
        for symbol, r in list(self.items.items()):
            if r['phase'] == 'done':
                continue
            q = fresh(report, symbol, now)
            if not report.get('account'):
                q = None
            if r['phase'] == 'watch':
                self.items[symbol] = self.observe(r, q, now)
                continue
            message = 'Alert expired. No new order requested.'
            if now < r.get('deadline', r['expires']):
                direction = 1 if r['side'] == 'Buy' else -1
                if (not q or q['time_msc']/1000 < r['last']
                        or not matches(r, q['time_msc']/1000, q['bid'], q['ask'])
                        or abs(q['bid'] - r['trigger']) > .10*r['distance']
                        or abs((q['ask'] if direction == 1 else q['bid']) - r['price']) > .10*r['distance']):
                    message = 'Quote delayed or setup moved. Draw or watch again.'
                elif r['phase'] == 'alert':
                    continue
                else:
                    # Consume before touching the terminal, even on uncertain broker outcomes.
                    self.items[symbol] = dict(r, phase='done', message='Checking broker outcome. Verify MT5.')
                    candidate = dict(symbol=symbol, account=r['account'], direction=direction,
                                     stamp=q['time_msc']/1000, price=r['price'], distance=r['distance'],
                                     studio_reason=r['reason'], studio_rule=r)
                    try:
                        message = submit(r, candidate)
                    except Exception as exc:
                        message = 'Check MT5 before trying again. ' + str(exc)[:180]
            self.items[symbol] = dict(r, phase='done', message=message)
