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
    ctx.update(break_buy=1999.95,break_sell=2000.06)
    if side<0:ctx.update(low=1996.,high=2002.)
    f=dict(vector=[side*.5,-side*.75,side*.25,side*.3,side*.2,.01],
           distance=1.,changes=40,efficiency=side*.4,spread_shock=1.)
    return dict(account=KEY,stamp=NOW,ask=2000.01,bid=2000.,features=f,model=None),ctx


class ZoneTests(unittest.TestCase):
    @patch('time.time',return_value=NOW)
    def test_quick_breakout_target_uses_adverse_fill_for_both_sides(self,clock):
        for side in (1,-1):
            q,ctx=sample(side)
            entry=q['ask'] if side==1 else q['bid']
            ctx['high' if side==1 else 'low']=entry
            a=Adapter()
            state={}
            c=dict(symbol=SYMBOL,account=KEY,stamp=NOW,direction=side,
                   price=entry,distance=1.,zone_context=ctx)
            demo.run(a,ACCOUNT,c,NOW-1,1,state,Mock(),Mock(),zone_plan=True)
            group=demo.ledger(state,ACCOUNT)['groups'][0]
            self.assertEqual((group['target_r'],group['exit_policy'],group['hold_seconds']),(1.,zones.FAST,90))
            p=a.mt5.positions[0]
            worst=entry+side*(10*a.mt5.info.point+.10*group['initial_distance'])
            self.assertAlmostEqual(side*(p.tp-worst),side*(worst-p.sl),delta=.0101)
            self.assertEqual(zones.plan(ctx,side,entry,.01,1.,.01,True)[1],2.)

    def test_resumed_two_minute_move_requires_hourly_break_and_pressure(self):
        for side in (1,-1):
            q,ctx=sample(side)
            q['features']['vector'][1:3]=[.4*side,-.4*side]
            ctx.update(pressure=.22*side,efficiency=.30*side,changes=9)
            self.assertIsNone(scalp.zone_signal(SYMBOL,q,ctx))
            ctx['levels']={'60':dict(side=side,low=ctx['low'],high=ctx['high'])}
            self.assertEqual(scalp.zone_signal(SYMBOL,q,ctx)['zone_minutes'],60)
            for bad in (dict(pressure=.19*side),dict(efficiency=.24*side),dict(changes=7)):
                self.assertIsNone(scalp.zone_signal(SYMBOL,q,dict(ctx,**bad)))
            self.assertIsNone(scalp.zone_signal(SYMBOL,dict(q,model=[-5.]+[0.]*6),ctx))

    def test_cost_buffer_requires_more_than_one_spread(self):
        ctx=dict(support=100.,resistance=101.)
        self.assertFalse(zones.covers_cost(ctx,1,100.15,100.25,1.,.04))
        self.assertTrue(zones.covers_cost(ctx,1,100.17,100.27,1.,.04))
        self.assertFalse(zones.covers_cost(ctx,-1,100.75,100.85,1.,.04))
        self.assertTrue(zones.covers_cost(ctx,-1,100.73,100.83,1.,.04))

    @patch('time.time',return_value=NOW)
    def test_live_spread_can_invalidate_directional_drive(self,clock):
        for side in (1,-1):
            q,ctx=sample(side)
            ctx.update(support=1999.90,resistance=2000.11)
            a=Adapter()
            c=dict(symbol=SYMBOL,account=KEY,stamp=NOW,direction=side,
                   price=q['ask'] if side==1 else q['bid'],distance=1.,zone_context=ctx)
            self.assertTrue(zones.covers_cost(ctx,side,2000.,2000.01,1.,scalp.EXTRA_COST_R))
            if side==1:a.mt5.tick.bid=1999.94
            else:a.mt5.tick.ask=2000.07
            with self.assertRaisesRegex(demo.EntryWait,'directional move'):
                demo.run(a,ACCOUNT,c,NOW-1,1,{},Mock(),Mock(),zone_plan=True)
            with self.assertRaisesRegex(demo.EntryWait,'directional move'):
                demo.entry_tick(a,dict(c,zone_reference=c['price']),NOW)
            self.assertFalse(a.mt5.sent)

    def test_tighter_stop_can_size_up_within_same_group_risk(self):
        def sized(loss):
            return demo.size_result(dict(risk=10.,remaining=30.,loss_per_lot=loss,
                maximum=1.,minimum=.01,step=.01),count=2,max_lot=.5,group_lots=.5)
        wide,tight=sized(100.),sized(50.)
        self.assertEqual((wide['volume'],tight['volume']),(.05,.1))
        for result in (wide,tight):
            self.assertLessEqual(result['estimated_stop_loss'],10.)
            self.assertLessEqual(result['total'],.5)

    def test_spread_gap_and_profit_floor(self):
        for gain,spread in ((.17,.1),(.3,-.01),(.3,float('nan'))):
            self.assertIsNone(zones.fast_trail_gap(gain,spread))
        for gain,spread,gap in ((.18,.3,.10),(.3,.2,.12),(.5,.2,.10),(.8,1,.25),(.4,.01,.05)):
            self.assertAlmostEqual(zones.fast_trail_gap(gain,spread),gap)

    @patch('time.time',return_value=NOW)
    def test_quick_spread_trail_never_loosens_after_restart(self,clock):
        for side in (1,-1):
            for policy in (zones.FAST,zones.FIXED_FAST):
                q,ctx=sample(side)
                c=dict(symbol=SYMBOL,account=KEY,stamp=NOW,direction=side,
                       price=q['ask'] if side==1 else q['bid'],distance=1.,
                       zone_context=dict(ctx,low=1999.6,high=2000.4))
                a=Adapter()
                state={}
                demo.run(a,ACCOUNT,c,NOW-1,1,state,Mock(),Mock(),zone_plan=True)
                group=demo.ledger(state,ACCOUNT)['groups'][0]
                group['exit_policy']=policy
                state=json.loads(json.dumps(state))
                p=a.mt5.positions[0]
                tick=a.mt5.tick
                distance=group['initial_distance']
                for age,spread in enumerate((.22,.35,.08),1):
                    tick.time=NOW+age
                    tick.bid=p.price_open+side*.4*distance-(spread*distance if side<0 else 0)
                    tick.ask=tick.bid+spread*distance
                    before=p.sl
                    demo.manage(a,ACCOUNT,state,Mock(),Mock(),NOW+age)
                    expected=.10 if policy==zones.FIXED_FAST else .132 if age<3 else .05
                    self.assertAlmostEqual(side*(p.sl-p.price_open),(.4-expected)*distance,delta=.0101)
                    self.assertGreaterEqual(side*(p.sl-before),0)
                    if age==2:self.assertEqual(p.sl,before)

    @patch('time.time',return_value=NOW)
    def test_quick_loss_review_after_restart(self,clock):
        self.assertIsNone(zones.fast_exit(60,-.5))
        self.assertIsNone(zones.fast_exit(90,-.6))
        for side in (1,-1):
            for policy in (zones.FAST,zones.FIXED_FAST,zones.PREVIOUS_FAST):
                q,ctx=sample(side)
                c=dict(symbol=SYMBOL,account=KEY,stamp=NOW,direction=side,
                       price=q['ask'] if side==1 else q['bid'],distance=1.,
                       zone_context=dict(ctx,low=1999.6,high=2000.4))
                a=Adapter()
                state={}
                demo.run(a,ACCOUNT,c,NOW-1,1,state,Mock(),Mock(),zone_plan=True)
                state=json.loads(json.dumps(state))
                group=demo.ledger(state,ACCOUNT)['groups'][0]
                self.assertEqual(group['exit_policy'],zones.FAST)
                group['exit_policy']=policy
                p=a.mt5.positions[0]
                tick=a.mt5.tick
                tick.bid=p.price_open-side*.6*group['initial_distance']-(.01 if side<0 else 0.)
                tick.ask=tick.bid+.01
                for age in (59,60):
                    tick.time=NOW+age
                    demo.manage(a,ACCOUNT,state,Mock(),Mock(),NOW+age)
                    if age==60 and policy!=zones.PREVIOUS_FAST:
                        self.assertEqual(group['timed_exits'][0]['reason'],zones.fast_exit(age,-.6))
                    else:self.assertFalse(group.get('timed_exits'))

    def test_only_completed_minutes_without_gaps_count(self):
        for side in (1,-1):
            tracker=zones.MinuteRange()
            tracker.observe(59,100,100)
            for i in range(1,16):
                price=100+side*([0,4,2][(i-1)//5])
                tracker.observe(i*60,price-1,price-1)
                tracker.observe(i*60+59,price+1,price+1)
            self.assertEqual(tracker.levels(),{})
            tracker.observe(960,900,900)
            area=tracker.levels()['15']
            self.assertEqual(area['side'],side)
            self.assertLess(abs(area['high']-100),6)
            tracker.observe(1080,100,100)
            self.assertEqual(tracker.levels(),{})

    def test_retest_must_hold_and_executable_quote_break_out(self):
        def history(final):
            return [(NOW-29+i,p,p+.01) for i,p in enumerate([100]*10+[99]*10+final)]
        ctx=zones.context(history([99.3]*10))
        self.assertTrue(zones.confirmed(ctx,1,99.3,99.31))
        self.assertFalse(zones.confirmed(ctx,1,99.,99.01))
        broken=zones.context(history([98.99]+[99.3]*9))
        self.assertFalse(zones.confirmed(broken,1,99.3,99.31))

    def test_larger_discounts_require_aligned_structure_and_model(self):
        for side in (1,-1):
            q,ctx=sample(side)
            q['features']['vector'][2]=-side
            ctx['levels']={'60':dict(side=side,low=1998 if side==1 else 1980,high=2020 if side==1 else 2002)}
            self.assertEqual(scalp.zone_signal(SYMBOL,q,ctx)['zone_minutes'],60)
            self.assertIsNone(scalp.zone_signal(SYMBOL,dict(q,model=[-5.]+[0.]*6),ctx))
            ctx['levels']['60']['side']=-side
            self.assertIsNone(scalp.zone_signal(SYMBOL,q,ctx))

    @patch('time.time',return_value=NOW)
    def test_minutes_and_hours_stay_protected_across_restart(self,clock):
        for side in (1,-1):
            for limit,(minutes,reward) in zones.HORIZONS.items():
                q,ctx=sample(side)
                ctx['levels']={str(minutes):dict(side=side,low=1998 if side==1 else 1980,high=2020 if side==1 else 2002)}
                c=dict(scalp.zone_signal(SYMBOL,q,ctx),zone_context=ctx)
                state={}
                a=Adapter()
                demo.run(a,ACCOUNT,c,NOW-1,1,state,Mock(),Mock(),zone_plan=True)
                state=json.loads(json.dumps(state))
                group=demo.ledger(state,ACCOUNT)['groups'][0]
                self.assertEqual(zones.verified_limit(group),limit)
                self.assertIsNone(zones.verified_limit(dict(group,structure_minutes=0)))
                self.assertEqual(group['target_r'],reward)
                p=a.mt5.positions[0]
                risk=side*(p.price_open-p.sl)
                card=instant_cards.describe([group],[dict(symbol=SYMBOL,ticket=p.ticket,
                    source='Aurum Instant Scalp',side=group['entry_side'],opened=NOW)],NOW+1)[SYMBOL]
                self.assertEqual(card['limit'],limit)
                self.assertEqual(card['gates'][-1]['seconds'],900 if minutes==15 else 7200)
                for gate in card['gates']:
                    age=gate['seconds']
                    self.assertIn('stop',demo.adaptive_exit(age,gate['gain'],gate['lock']-.01,
                        .01,zone_plan=True,structure_limit=limit))
                for age,gain in [(50,.6),(90,.7),(140,1.2),(150,1.25),(200,1.45),(210,1.5),
                                 (270,1.7),(300,1.8),(370,1.95),(390,2.),(470,2.1),(480,2.2),
                                 (800,2.35),(900,2.4),(1799,2.85),(1800,2.9),(3500,3.35),(3600,3.4),
                                 (7100,3.9),(7200,4.),(10799,4.1),(10800,4.1)]:
                    tick=a.mt5.tick
                    tick.time=NOW+age
                    tick.bid=p.price_open+side*gain*risk-(.01 if side<0 else 0.)
                    tick.ask=tick.bid+.01
                    before=p.sl
                    demo.manage(a,ACCOUNT,state,Mock(),Mock(),NOW+age)
                    self.assertGreaterEqual(side*(p.sl-before),0)
                    self.assertEqual(len(a.mt5.positions),int(age<limit),(limit,age))
                    if age==limit:break
                self.assertEqual(group['timed_exits'][0]['reason'],f'{limit}s time limit')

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
        self.assertEqual(zones.plan(dict(ctx,support=1998.,high=2001.),1,2000,.01,1.,.01,False),(1.,1.25))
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
        self.assertAlmostEqual(zones.trail_gap(1.2,5),.8)
        self.assertAlmostEqual(zones.trail_gap(1.2,5,legacy=True),.49)
        self.assertAlmostEqual(zones.trail_gap(.40,5),.28)
        self.assertAlmostEqual(zones.trail_gap(4.5,5),.30)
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
