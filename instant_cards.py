"""Read-only view of current Instant positions. A quote or an order intent is never a fill."""
from math import isfinite
import instant_zones as zones
from instant_demo import group_symbol, CONTRACTS, ADAPTIVE_EXIT, ADAPTIVE_LIMIT, EXIT_GATES


def describe(groups, positions, as_of):
    # Use stable MT5 identifiers where present. Ticket matching is for older snapshots only.
    index={}
    for g in groups:
        symbol=group_symbol(g)
        for r in g.get('receipts',()):
            if not r.get('confirmed') or r.get('closed'):continue
            for field in ('position_id','ticket'):
                value=r.get(field)
                if value:
                    k=(symbol,field,value)
                    index[k]=None if k in index else g
    found={}
    ambiguous=set()
    for p in positions:
        symbol=p.get('symbol')
        if symbol not in CONTRACTS or p.get('source')!='Aurum Instant Scalp':continue
        field='position_id' if p.get('position_id') else 'ticket'
        group=index.get((symbol,field,p.get(field)))
        opened=p.get('opened')
        side=p.get('side') or (group or {}).get('entry_side')
        if (not group or not isinstance(opened,(int,float)) or not 0<opened<=as_of+2
                or side not in ('Buy','Sell') or group.get('entry_side',side)!=side):
            ambiguous.add(symbol)
            continue
        first,items=found.setdefault(symbol,(group,[]))
        if group is not first or (items and items[0][0]!=side):ambiguous.add(symbol)
        items.append((side,opened))
    result={}
    for symbol,(g,items) in found.items():
        if symbol in ambiguous:continue
        side=items[0][0]
        triangle=bool(g.get('triangle_close'))
        profile=g.get('profile','standard')
        if g.get('studio_reason'):
            reason=g['studio_reason']
        elif g.get('zone_entry'):
            reason=('Discount buy' if side=='Buy' else 'Premium sell')+f" · {g.get('zone_minutes') or 5}m zone after a two-minute pullback and swing break."
        elif triangle:
            reason=('Price bounced from M2 support' if side=='Buy' else 'Price reversed at M2 resistance')
            reason+=' with aligned live momentum and spread checks.'
        else:
            reason='All six entry checks passed, including trend, impulse and spread.'
        if profile=='superficial':
            trends=g.get('entry_trends')
            if (isinstance(trends,list) and len(trends)==2 and
                    all(isinstance(x,(float,int)) and isfinite(x) for x in trends)):
                reason+=f' Superficial confirmed 2m {trends[0]:+.3f} and 3m {trends[1]:+.3f}.'
            else:reason+=' Superficial confirmed the 2m and 3m trends.'
        limit=g.get('hold_seconds')
        if type(limit) is not int or limit not in (90,120,180):limit=None
        target=g.get('target_r') if g.get('exit_policy')==ADAPTIVE_EXIT else None
        gates=[]
        extended=zones.verified_limit(g)
        if extended:
            limit=extended
            gates=[dict(seconds=t,gain=gain,lock=lock) for t,gain,lock in EXIT_GATES+zones.structure_gates(limit)]
            reason+=f" {g['structure_minutes']}m structure · {g['target_r']:g}R · initial SL {g['planned_stop']} · TP {g['planned_target']}."
        if g.get('exit_policy') in (zones.QUICK,zones.PREVIOUS_FAST,zones.FIXED_FAST,zones.FAST):
            reason+=f" Quick zone plan · {g.get('target_r')}R · initial SL {g.get('planned_stop')} · TP {g.get('planned_target')}."
        if g.get('exit_policy')==zones.POLICY and g.get('hold_seconds')==zones.LIMIT and g.get('target_r') in zones.TARGETS:
            limit=zones.LIMIT
            gates=[dict(seconds=t,gain=gain,lock=lock) for t,gain,lock in EXIT_GATES+zones.LATE_GATES]
            reason+=f" Adaptive zones · {g['target_r']:g}R · initial SL {g.get('planned_stop')} · TP {g.get('planned_target')}."
        if target in (1.5,2.) and g.get('hold_seconds')==ADAPTIVE_LIMIT:
            limit=ADAPTIVE_LIMIT
            gates=[dict(seconds=t,gain=gain,lock=lock) for t,gain,lock in EXIT_GATES]
            reason+=f' Adaptive TP · {target:g}R planned. Holds beyond 90s require protected progress.'
        oldest=min(t for _,t in items)
        newest=max(t for _,t in items)
        levels=g.get('triangle_levels')
        if not triangle or not isinstance(levels,dict) or levels.get('closed')!=g.get('triangle_close'):
            levels=None
        result[symbol]=dict(profile=profile,limit=limit,gates=gates,elapsed=max(0,int(as_of-newest)),
            oldest=max(0,int(as_of-oldest)),opened=oldest,as_of=as_of,count=len(items),
            strategy='studio' if g.get('studio_reason') else 'triangle' if triangle else 'zone' if g.get('zone_entry') else 'normal',side=side,reason=reason,levels=levels)
    return result
