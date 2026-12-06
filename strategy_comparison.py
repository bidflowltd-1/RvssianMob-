"""Admin comparison of current broker replays and separately sourced research."""
import json


def build_comparison(book, reports, root):
    saved = book.snapshot() if book else dict(active_id=None, revisions=[], can_rollback=False)
    active = next((r for r in saved['revisions'] if r['id']==saved['active_id']), None)
    rows = []
    for symbol, report in reports.items():
        for setup in report.get('strategies', []):
            stats = setup.get('holdout') or {}
            n = stats.get('trades', 0)
            rows.append(dict(name=setup['name'], market=symbol, source='Connected Exness MT5 history',
                             first=report.get('split'), end=report.get('last',0)+900,
                             stats=stats, evidence='No selected trades' if not n else
                             ('Small sample' if n<100 else 'Historical sample'),
                             note='Historical replay with modeled costs. Check the active revision and current entry gates.',
                             revision_ids=[r['id'] for r in saved['revisions']
                                           if r['rules'].get('engine')=='patterns'
                                           and symbol in r['rules'].get('symbols',['BTCUSDm','XAUUSDm'])
                                           and (setup['name']!='Breakout retest' or r['rules'].get('include_retests'))]))
    path = root/'research'/'entry-comparison.json'
    error = None
    if path.exists():
        try:
            study = json.loads(path.read_text(encoding='utf8'))
            for policy, title in [('immediate','Fib immediate'), ('deeper_close','Fib one-hour deeper close'),
                                  ('selector','Automatic strategy selector')]:
                stats = study['selector']['holdout'] if policy=='selector' else study['baseline']['holdout']['strategies'][policy]
                earlier = study['selector']['earlier'] if policy=='selector' else study['baseline']['earlier']['strategies'][policy]
                rows.append(dict(name=title,market='BTC-USD',source='Coinbase spot · five-year study',
                                 first=study['split'],end=study['end_exclusive'],stats=stats,
                                 earlier=earlier,evidence='Offline research',
                                 note='Exness BTCUSDm execution validation required. Automatic selection lost money in this test.'
                                      if policy=='selector' else 'Final 25% of the five-year sample. Full-period profitability is unproven.',
                                 revision_ids=[]))
        except (ValueError,KeyError,TypeError,OSError) as exc:
            error='Saved five-year comparison could not be loaded.'
    return dict(active=active, saved=saved, rows=rows, error=error)
