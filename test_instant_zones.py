"""Pure quote checks and isolated MT5 demo fixtures."""
import json
import unittest
from unittest.mock import Mock,patch

import instant_demo as demo
import instant_cards
import instant_scalp as scalp
import instant_zones as zones
from instant_intelligence import SignalJournal
from test_instant_demo import ACCOUNT,Adapter,NOW

KEY=demo.identity(ACCOUNT)
SYMBOL='XAUUSDm'


def sample(side=1):
    ctx=dict(low=1998.,high=2004.,support=1999.6,resistance=2000.4,stamp=NOW)
    if side<0:ctx.update(low=1996.,high=2002.)
    f=dict(vector=[side*.5,-side*.75,side*.25,side*.3,side*.2,.01],
           distance=1.,changes=40,efficiency=side*.4,spread_shock=1.)
    return dict(account=KEY,stamp=NOW,ask=2000.01,bid=2000.,features=f,model=None),ctx


class ZoneTests(unittest.TestCase):
    def test_range_uses_only_trailing_quotes(self):
        h=[(NOW+t,b,b+.2) for t,b in [(-301,100),(-300,10),(-21,40),(-20,20),(0,30)]]
        ctx=zones.context(h)
        self.assertEqual([ctx[k] for k in ('stamp','low','high','support','resistance')],[NOW,10.1,40.1,20,30.2])
        self.assertFalse(zones.valid(ctx,NOW+1))
        self.assertFalse(zones.valid(dict(ctx,low=float('nan')),NOW))

    def test_discount_and_premium_only_on_recovery(self):
        for side in (1,-1):
            q,ctx=sample(side)
            self.assertFalse(all(scalp.entry_factors(q['features'])[1].values()))
            self.assertEqual(scalp.zone_signal(SYMBOL,q,ctx)['direction'],side)
            self.assertIsNone(scalp.zone_signal(SYMBOL,q,dict(ctx,low=1998.,high=2002.)))
            self.assertIsNone(scalp.zone_signal(SYMBOL,dict(q,model=[-4.]+[0.]*6),ctx))
            for i in (0,1,2,3,4,5):
                trial=q['features']['vector'].copy()
                trial[i]=.21 if i==5 else -trial[i]
                self.assertIsNone(scalp.zone_signal(SYMBOL,dict(q,features=dict(q['features'],vector=trial)),ctx))

    def test_short_recovery_requires_fresh_pressure_and_impulse(self):
        for side in (1,-1):
            q,ctx=sample(side)
            q['features']['efficiency']=0.
            self.assertIsNone(scalp.zone_signal(SYMBOL,q,ctx))
            ctx.update(efficiency=.45*side,pressure=.2*side,location=.3*side,changes=12)
            self.assertTrue(scalp.zone_signal(SYMBOL,q,ctx))
            self.assertIsNone(scalp.zone_signal(SYMBOL,q,dict(ctx,changes=7)))
            q['features']['vector'][0]=.1*side
            self.assertIsNone(scalp.zone_signal(SYMBOL,q,ctx))

    def test_signal_wakes_only_authorized_mode_without_faking_six_checks(self):
        q,ctx=sample()
        m=dict(symbol=SYMBOL,superficial=dict(account=KEY),zone_signal=scalp.zone_signal(SYMBOL,q,ctx),
               readiness=dict(available=True,evaluated_at=NOW,passed=3))
        for profile,enabled in [('standard',False),('superficial',True),('standard',True)]:
            journal=SignalJournal()
            journal.arm(KEY,profile,NOW-1,zones=enabled)
            journal.wake.clear()
            journal.publish(m)
            self.assertEqual(journal.wake.is_set(),enabled and profile=='standard')
            self.assertFalse(journal.history[SYMBOL])

    def test_swing_distance_and_room_change_with_quotes(self):
        q,ctx=sample()
        self.assertEqual(zones.plan(ctx,1,2000,.01,1.,.01,False),(.65,3.))
        self.assertEqual(zones.plan(dict(ctx,support=1998.,high=2001.),1,2000,.01,1.,.01,False),(1.,.39))
        self.assertEqual(zones.plan(dict(ctx,support=1998.,high=2001.),1,2000,.01,1.,.01,True),(1.,2.))
        self.assertAlmostEqual(zones.plan(ctx,-1,2000,.18,1.,.01,False)[0],.90)

    @patch('time.time',return_value=NOW)
    def test_no_reuse_after_price_leaves_zone_or_session_changes(self,clock):
        a=Adapter()
        q,ctx=sample()
        c=dict(scalp.zone_signal(SYMBOL,q,ctx),zone_context=ctx)
        for opts in ({},{'zone_plan':True,'adaptive':True},{'zone_plan':True,'profile':'superficial'}):
            demo.run(a,ACCOUNT,c,NOW-1,1,{},Mock(),Mock(),**opts)
        ctx.update(high=2002.08)
        a.mt5.tick.ask=2000.06
        with self.assertRaisesRegex(demo.EntryWait,'left'):
            demo.run(a,ACCOUNT,c,NOW-1,1,{},Mock(),Mock(),zone_plan=True)
        self.assertFalse(a.mt5.sent)

    @patch('time.time',return_value=NOW)
    def test_protected_long_and_short_survive_restart_then_timeout(self,clock):
        for side in (1,-1):
            q,ctx=sample(side)
            c=dict(scalp.zone_signal(SYMBOL,q,ctx),zone_context=ctx)
            a=Adapter()
            state={}
            demo.run(a,ACCOUNT,c,NOW-1,1,state,Mock(),Mock(),zone_plan=True)
            state=json.loads(json.dumps(state))
            group=demo.ledger(state,ACCOUNT)['groups'][0]
            p=a.mt5.positions[0]
            risk=side*(p.price_open-p.sl)
            self.assertTrue(0<risk<=1.)
            self.assertGreaterEqual(side*(p.tp-p.price_open),3*risk)
            card=instant_cards.describe([group],[dict(symbol=SYMBOL,ticket=p.ticket,
                source='Aurum Instant Scalp',side=group['entry_side'],opened=NOW)],NOW+1)[SYMBOL]
            self.assertEqual(card['limit'],480)
            self.assertEqual(card['strategy'],'zone')
            self.assertEqual([r['seconds'] for r in card['gates']],[90,150,210,300,390])
            for age,gain in [(50,.60),(90,.7),(145,.93),(150,.96),(200,1.2),(210,1.21),
                             (270,1.45),(301,1.51),(390,1.8),(479,2.),(480,2.)]:
                tick=a.mt5.tick
                tick.time=NOW+age
                tick.bid=p.price_open+side*gain*risk-(.01 if side<0 else 0.)
                tick.ask=tick.bid+.01
                before=p.sl
                demo.manage(a,ACCOUNT,state,Mock(),Mock(),NOW+age)
                self.assertGreaterEqual(side*(p.sl-before),0)
                self.assertEqual(len(a.mt5.positions),int(age<480))
            self.assertEqual(group['timed_exits'][0]['reason'],'480s time limit')

    def test_extension_requires_verified_progress(self):
        for age,gain,lock,reason in [(90,.6,0,'stop'),(300,1.24,.99,'gain'),(390,1.8,1.,'stop'),
                                     (330,1.4,1.35,'pullback'),(315,1.5,1.,'spread')]:
            self.assertIn(reason,demo.adaptive_exit(age,gain,lock,.25 if reason=='spread' else .01,zone_plan=True))
        self.assertIn('300s',demo.adaptive_exit(301,1.6,1.,.01))

    @patch('time.time',return_value=NOW)
    def test_halfway_through_batch_zone_loss_stops_remaining_children(self,clock):
        a=Adapter()
        q,ctx=sample()
        ctx['high']=2002.08
        c=dict(scalp.zone_signal(SYMBOL,q,ctx),zone_context=ctx)
        send=a.mt5.order_send
        def shift(req):
            result=send(req)
            a.mt5.tick.bid+=.04
            a.mt5.tick.ask+=.04
            return result
        a.mt5.order_send=shift
        state={}
        demo.run(a,ACCOUNT,c,NOW-1,2,state,Mock(),Mock(),zone_plan=True)
        self.assertEqual(len(a.mt5.sent),1)
        group=demo.ledger(state,ACCOUNT)['groups'][0]
        self.assertEqual(group['status'],'complete')
        self.assertIn('left',group['entry_wait'])
        self.assertTrue(group['receipts'][0]['confirmed'])
        from instant_triangle import performance
        trade=dict(position=group['receipts'][0]['position_id'],source='Aurum Instant Scalp',symbol=SYMBOL,net=1.)
        self.assertEqual(performance([group],[trade])[SYMBOL],dict(zone=dict(count=1,net=1.)))
