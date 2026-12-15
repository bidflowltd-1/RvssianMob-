"""Optional, session-only demo execution of existing admitted M1 signals."""
import time
from scalp import STRATEGIES, COMPRESSION, DAILY_LIMIT

MAGIC=526042
OPTIONS=(*STRATEGIES,COMPRESSION,'daily')

def run(adapter,account,feed,variant,armed_at,state,save,log):
    adapter.check_demo(account)
    if (feed.get('account'),feed.get('server'))!=account or feed.get('stale') or not -2<=time.time()-feed.get('sampled_at',0)<=3:
        return 'Waiting for a fresh feed from the selected account.'
    report=feed.get('scalp') or {}
    key=(report.get('review') or {}).get('preferred') if variant=='daily' else variant
    if not key:return 'Daily review has no qualified strategy.'
    plan=report.get('signals',{}).get(key)
    if not plan or key not in OPTIONS[:-1] or not 1<=report.get('daily_count',0)<=DAILY_LIMIT:
        return 'Waiting for a confirmed signal for the selected strategy.'
    if plan['time']+60<=armed_at:return 'Waiting for a new M1 close after arming.'
    identifier=f'{account[1]}:{account[0]}'
    seen=state.setdefault('demo_minutes',{})
    if seen.get(identifier,-1)>=plan['time']:return 'Already attempted this minute.'
    if adapter.occupied():return 'Waiting for existing gold exposure to clear.'
    def reserve(request):
        seen[identifier]=plan['time']
        save()
        log('scalp_demo_intent',dict(strategy=key,bar=plan['time'],request=request))
    result=adapter.execute(plan['direction'],abs(plan['entry']-plan['stop']),
        state['risk_percent'],state['daily_limit'],state['max_lots'],MAGIC,
        dry_run=False,plan=plan,expected_account=account,before_submit=reserve,scalp_demo=True)
    log('scalp_demo_result',dict(strategy=key,**result))
    return 'Demo order submitted.'
