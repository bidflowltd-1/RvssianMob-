"""Account-local closed trade evidence. No MT5 calls or order permissions."""
from collections import Counter, defaultdict, deque
from math import ceil, fsum, isfinite
from instant_demo import ADAPTIVE_EXIT, CONTRACTS, group_symbol

INSTANT = 'Aurum Instant Scalp'
BRAKE_SECONDS = 30 * 60
LOSS_LIMIT = 3


def setup(group):
    if group.get('studio_reason') or group.get('studio_plan'):
        return 'Chart Studio'
    entry = ('M2 triangle' if group.get('triangle_close') else
             'Zone recovery' if group.get('zone_entry') else 'Normal')
    profile = 'Superficial' if group.get('profile') == 'superficial' else 'Standard'
    policy = group.get('exit_policy')
    if policy == ADAPTIVE_EXIT:
        profile += ' · adaptive exit'
    elif 'zone_entry' in group:
        profile += ' · zone exits'
    return entry + ' · ' + profile


def metrics(rows):
    """One row per closed batch for Instant, one per closed position elsewhere."""
    rows = sorted(rows, key=lambda r: r['_closed_msc'])
    nets = [r['net'] for r in rows]
    gains = [x for x in nets if x > 0]
    losses = [-x for x in nets if x < 0]
    win = fsum(gains)/len(gains) if gains else None
    loss = fsum(losses)/len(losses) if losses else None
    peak = drawdown = balance = 0.
    for value in nets:
        balance += value
        peak = max(peak, balance)
        drawdown = max(drawdown, peak-balance)
    net = fsum(nets)
    decisive = len(gains)+len(losses)
    return dict(count=len(nets), days=len({r['_closed_msc']//86400000 for r in rows}),
                wins=len(gains), losses=len(losses), net=net,
                costs=fsum(r['costs'] for r in rows), expectancy=net/len(nets),
                average_win=win, average_loss=-loss if loss else None,
                win_rate=len(gains)/decisive if decisive else None,
                break_even=loss/(win+loss) if win and loss else None,
                profit_factor=fsum(gains)/fsum(losses) if losses else None,
                drawdown=drawdown, last20=fsum(nets[-20:]),
                without_best=net-max(gains) if gains and len(nets)>1 else None)


def analyze(positions, groups):
    """Join verified positions to all accepted children, even beyond the UI's 100-row limit."""
    buckets = defaultdict(list)
    instant = {}
    for row in positions:
        symbol, source = row['symbol'], row['source']
        if source == INSTANT:
            instant[symbol, row['position']] = row
        elif source in ('Aurum Main', 'Aurum Scalp'):
            buckets[symbol, source, source].append(row)

    def key(group, receipt):
        return group_symbol(group), str(receipt.get('position_id'))

    owners = Counter(key(g, r) for g in groups for r in g.get('receipts', ()))
    matched = set()
    # Ledger order follows serial submission. A missing close must never be skipped
    # to manufacture a winning or losing streak from non-consecutive results.
    recent = {s: deque(maxlen=LOSS_LIMIT) for s in CONTRACTS}
    for group in groups:
        symbol = group_symbol(group)
        if symbol not in recent or not group.get('sent'):
            continue
        tail = recent[symbol]
        tail.append(None)
        receipts = group.get('receipts', ())
        if (group.get('status') != 'complete' or group.get('pending_send')
                or group.get('outstanding') or type(group['sent']) is not int or len(receipts) != group['sent']):
            continue
        batch = []
        for receipt in receipts:
            k = key(group, receipt)
            p = instant.get(k)
            volume = receipt.get('volume')
            if (type(volume) not in (int,float) or not isfinite(volume) or volume <= 0
                    or any(type(receipt.get(k)) is not int for k in ('position_id','side','deal'))
                    or receipt.get('confirmed') is not True or owners[k] != 1 or not p
                    or not p['_entry_deal'] or p['_entry_deal'] != receipt.get('deal')
                    or abs(p['volume']-volume) > 1e-8
                    or receipt.get('side') != (0 if p['side']=='Buy' else 1)):
                break
            batch.append(p)
        else:
            matched.update(key(group,r) for r in receipts)
            net = round(fsum(r['net'] for r in batch),8)
            tail[-1] = net
            buckets[symbol, INSTANT, setup(group)].append(dict(
                net=net, costs=fsum(r['costs'] for r in batch),
                _closed_msc=max(r['_closed_msc'] for r in batch)))

    return dict(rows=[dict(symbol=s,source=src,setup=label,**metrics(values))
                      for (s,src,label),values in sorted(buckets.items())],
                unmatched=dict(Counter(s for s,_ in instant.keys()-matched)),
                recent={s:list(tail) for s,tail in recent.items()})


def brake_reason(account, symbol, flat, report, now):
    """Optional Instant auto-entry hold. Time uses the persisted host flat clock."""
    if not flat or now >= flat + BRAKE_SECONDS:
        return ''
    wait = 'Loss pause · waiting for verified closed batches from MT5.'
    if (report.get('error') or (report.get('account'),report.get('server')) != account
            or not flat <= report.get('positions_updated_at',0) <= now
            or now-report.get('positions_updated_at',0) > 20):
        return wait
    tail = ((report.get('performance_lab') or {}).get('recent') or {}).get(symbol)
    if tail is None:
        return wait
    for net in reversed(tail):
        if net is None:
            return wait
        if net >= 0:
            return ''
    if len(tail) < LOSS_LIMIT:
        return ''
    seconds = ceil(flat+BRAKE_SECONDS-now)
    return f'Loss pause · 3 losing batches in a row. New auto entries held for {seconds//60}m {seconds%60:02d}s.'
