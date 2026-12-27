"""Learn from attributable, fully closed MT5 positions in the local order journal."""
import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path


def ingest(db, journal):
    """Commit journal progress with the orders, retrying unfinished lines next poll."""
    offset = db.execute('SELECT offset FROM cursor').fetchone()
    offset = offset[0] if offset else 0
    if not journal.exists():
        return
    with journal.open('rb') as stream:
        stream.seek(offset if journal.stat().st_size >= offset else 0)
        while True:
            start = stream.tell()
            line = stream.readline()
            if not line.endswith(b'\n'):
                break
            # Most journal lines are decisions. Parse only possible order records.
            if b'"order"' not in line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            detail = event.get('detail')
            if event.get('kind') != 'order' or not isinstance(detail, dict) or detail.get('mode') != 'live':
                continue
            request = detail.get('request', {})
            setup = (detail.get('strategy_name') if detail.get('engine') == 'patterns'
                     else (detail.get('setup') or {}).get('event'))
            fields = [detail.get(k) for k in ('server','account','order','strategy_id','symbol')]
            if not all(fields) or not setup or request.get('type') not in (0,1) or not request.get('magic'):
                continue
            budget = detail.get('risk_budget', 0)
            if not math.isfinite(budget) or budget <= 0:
                continue
            db.execute('''INSERT OR IGNORE INTO trades
                (server,account,order_id,revision,symbol,setup,side,magic,budget)
                VALUES (?,?,?,?,?,?,?,?,?)''', (*fields,setup,request['type'],request['magic'],budget))
        db.execute('INSERT OR REPLACE INTO cursor VALUES (1,?)', (start,))


def outcome(mt5, trade, open_ids):
    orders = mt5.history_orders_get(ticket=trade['order_id'])
    if orders is None:
        raise RuntimeError('MT5 order history is unavailable.')
    order = next((o for o in orders if o.ticket == trade['order_id'] and o.symbol == trade['symbol']
                  and o.magic == trade['magic'] and o.type == trade['side']), None)
    if not order:
        return None
    if order.state not in (2,4,5,6):  # Wait for a final state, including outstanding partial fills.
        return None
    position = int(order.position_id)
    if not position and order.state in (2,5,6):  # Canceled, rejected, expired
        return {'status':'unfilled'}
    if not position or position in open_ids:
        return None
    deals = mt5.history_deals_get(position=position)
    if deals is None:
        raise RuntimeError('MT5 position history is unavailable.')
    deals = {d.ticket: d for d in deals if d.position_id == position}.values()
    fills = [d for d in deals if d.type in (0,1)]
    if any(d.entry == 2 or d.symbol != trade['symbol'] for d in fills):
        return {'status':'mixed'}
    entries = [d for d in fills if d.entry == 0]
    exits = [d for d in fills if d.entry in (1,3)]
    if any(d.order != order.ticket or d.magic != trade['magic'] or d.type != trade['side'] for d in entries):
        return {'status':'mixed'}
    if not entries or not exits or any(d.type == trade['side'] for d in exits):
        return None
    entered = sum(d.volume for d in entries)
    if not math.isclose(entered,sum(d.volume for d in exits),abs_tol=1e-8):
        return None
    if not math.isclose(entered,order.volume_initial-order.volume_current,abs_tol=1e-8):
        return None
    net = math.fsum(d.profit+d.swap+d.commission+d.fee for d in deals)
    if not math.isfinite(net):
        return None
    return dict(status='closed',position=position,net=net,closed=max(d.time for d in exits))


def summarize(db, account, server, currency, now):
    counts = dict(db.execute('SELECT status,COUNT(*) FROM trades WHERE account=? AND server=? GROUP BY status',
                             (account,server)))
    rows = db.execute('''SELECT revision,symbol,setup,side,net,budget,closed,position FROM trades
        WHERE account=? AND server=? AND status='closed' AND closed BETWEEN ? AND ?
        ORDER BY closed DESC,order_id DESC''',(account,server,now-90*86400,now))
    groups = {}
    latest = []
    for row in rows:
        revision,symbol,setup,side,net,budget,closed,position = row
        if len(latest)<10:
            latest.append(dict(revision=revision,symbol=symbol,setup=setup,side=side,net=net,
                               closed=closed,position=position))
        group = groups.setdefault((revision,symbol,setup,side),
                                  dict(revision=revision,symbol=symbol,setup=setup,side=side,
                                       count=0,wins=0,losses=0,net=0.,score=0.))
        if group['count'] < 30:
            group['count'] += 1
            group['wins'] += int(net>0)
            group['losses'] += int(net<0)
            group['net'] += net
            group['score'] += max(-1., min(1., net/budget))
    for group in groups.values():
        score = group.pop('score') / (4+group['count'])
        group['penalty'] = .08 * max(0.,-score) if group['count'] >= 8 else 0.
        group['preference'] = .04 * score if group['count'] >= 8 else 0.
    return dict(account=account,server=server,currency=currency,counts=counts,
                groups=list(groups.values()),latest=latest,updated_at=now)


def sync_feedback(mt5, journal, account, server, currency, now, checkpoint=None):
    journal = Path(journal)
    def check_account():
        active = mt5.account_info()
        if not active or (active.login,active.server,active.currency) != (account,server,currency):
            raise RuntimeError('Account changed while reconciling closed positions.')
        return active

    with closing(sqlite3.connect(journal.with_name('trade-feedback.sqlite3'))) as db, db:
        db.row_factory = sqlite3.Row
        db.execute('CREATE TABLE IF NOT EXISTS cursor (id INTEGER PRIMARY KEY, offset INTEGER NOT NULL)')
        db.execute('''CREATE TABLE IF NOT EXISTS trades (server TEXT,account INTEGER,order_id INTEGER,
            revision INTEGER,symbol TEXT,setup TEXT,side INTEGER,magic INTEGER,budget REAL,
            status TEXT DEFAULT 'pending',position INTEGER,net REAL,closed INTEGER,
            PRIMARY KEY(server,account,order_id))''')
        ingest(db,journal)
        active=check_account()
        pending = db.execute("SELECT * FROM trades WHERE server=? AND account=? AND status='pending'",
                             (server,account)).fetchall()
        if pending:
            positions = mt5.positions_get()
            if positions is None:
                raise RuntimeError('MT5 open positions are unavailable.')
            open_ids = {p.identifier for p in positions}
            for trade in pending:
                if checkpoint:checkpoint()
                result = outcome(mt5,trade,open_ids)
                if result:
                    if 'net' in result:
                        result['net']=round(result['net'],getattr(active,'currency_digits',2))
                    db.execute('UPDATE trades SET status=?,position=?,net=?,closed=? WHERE server=? AND account=? AND order_id=?',
                               (result['status'],result.get('position'),result.get('net'),result.get('closed'),
                                server,account,trade['order_id']))
        check_account()
        return summarize(db,account,server,currency,now)


def entry_feedback(feedback, account, revision, symbol, setup, side):
    if not feedback or (feedback.get('account'),feedback.get('server')) != account:
        return {}
    return next((g for g in feedback['groups']
                 if (g['revision'],g['symbol'],g['setup'],g['side']) == (revision,symbol,setup,side)),{})
