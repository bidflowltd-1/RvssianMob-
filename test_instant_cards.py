"""Position cards use persisted entry facts and verified inventory only."""
import json
import unittest
from unittest.mock import Mock,patch
from copy import deepcopy
from instant_cards import describe
from instant_triangle import detect, choose
from instant_demo import ledger, run
from test_instant_demo import ACCOUNT,Adapter,NOW
from test_instant_upgrade import make_bars,context,CLOSE,KEY
import server

GOLD='XAUUSDm'
BTC='BTCUSDm'


def group(symbol=GOLD,first=1):
    return dict(symbol=symbol,entry_side='Buy',profile='superficial',entry_trends=[.2,.4],
        hold_seconds=120,count=2,sent=2,status='complete',time=NOW-20,
        receipts=[dict(confirmed=True,position_id=i,ticket=i+100) for i in (first,first+1)])


def pos(symbol=GOLD,pid=1):
    return dict(symbol=symbol,position_id=pid,ticket=pid+100,side='Buy',
                source='Aurum Instant Scalp',opened=NOW-20)


class PositionCardTests(unittest.TestCase):
    def test_real_demo_route_freezes_both_boundaries_before_restart(self):
        for direction in (-1,1):
            r,a,q=context(direction)
            c,_=choose(r,a,KEY,'standard',CLOSE-1,NOW,[])
            mt=Adapter()
            mt.mt5.tick.bid=q['bid']
            mt.mt5.tick.ask=q['ask']
            state={}
            with patch('time.time',return_value=NOW):
                run(mt,ACCOUNT,c,CLOSE-1,1,state,Mock(),Mock())
            self.assertEqual(len(mt.mt5.sent),1)
            groups=ledger(json.loads(json.dumps(state)),ACCOUNT)['groups']
            g=groups[0]
            plan=a['scalp']['markets'][GOLD]['triangle']
            expected=dict(closed=CLOSE,lower=plan['lower'],upper=plan['upper'])
            plan['lower']=5
            p=pos(pid=g['receipts'][0]['position_id'])
            p.update(side='Buy' if direction==1 else 'Sell',opened=NOW)
            result=describe(groups,[p],NOW+3)[GOLD]
            self.assertEqual(result['levels'],expected)
            self.assertEqual(result['strategy'],'triangle')
            self.assertIn('support' if direction==1 else 'resistance',result['reason'])
            self.assertEqual(result['limit'],90)

    def test_same_detection_and_levels_without_signal(self):
        for direction in (-1,1):
            bars=make_bars(direction)
            levels={}
            self.assertEqual(detect(bars,CLOSE),detect(bars,CLOSE,levels=levels))
            self.assertLess(levels['lower'],levels['upper'])
            for i in (-1,-2):
                b=bars[i]
                bars[i]=type(b)(b.time,2000,2001,1999,2000,.01)
            levels={}
            self.assertIsNone(detect(bars,CLOSE,levels=levels))
            self.assertTrue(levels['lower']<2000<levels['upper'])
            stale={}
            self.assertIsNone(detect(bars,CLOSE+120,levels=stale))
            self.assertFalse(stale)

    def test_staggered_positions_stable_id_and_old_triangle_missing_levels(self):
        groups=[group(),dict(group(BTC,3),triangle_close=CLOSE,profile='standard',hold_seconds=90)]
        positions=[pos(),dict(pos(pid=2),ticket=12345,opened=NOW-17),pos(BTC,3)]
        original=deepcopy((groups,positions))
        view=describe(groups,positions,NOW)
        self.assertEqual(view[GOLD]['strategy'],'normal')
        self.assertIn('2m +0.200',view[GOLD]['reason'])
        self.assertEqual((view[GOLD]['elapsed'],view[GOLD]['oldest'],view[GOLD]['count']),(17,20,2))
        self.assertEqual(view[BTC]['strategy'],'triangle')
        self.assertIsNone(view[BTC]['levels'])
        self.assertEqual(original,(groups,positions))
        self.assertEqual(describe(groups,positions[1:],NOW)[GOLD]['opened'],NOW-17)

    def test_ambiguous_manual_unknown_or_unconfirmed_never_claimed(self):
        g=group()
        for changes in [dict(position_id=99),dict(side='Sell'),dict(source='Manual'),dict(opened=NOW+8),
                        dict(symbol=BTC),dict(source='Aurum Main')]:
            self.assertEqual(describe([g],[dict(pos(),**changes)],NOW),{})
        self.assertEqual(describe([g,g],[pos()],NOW),{})
        self.assertEqual(describe([g],[pos(),pos(pid=999)],NOW),{})
        self.assertEqual(describe([g],[],NOW),{})
        g['receipts'][0].update(confirmed=False)
        self.assertEqual(describe([g],[pos()],NOW),{})

    def test_http_payload_follows_account_inventory_and_stale_expiry(self):
        snapshot=dict(connection='connected',account=dict(server=ACCOUNT[1],account=ACCOUNT[0],connected=True))
        state=dict(server.DEFAULT,instant_demo_ledger={KEY:{'groups':[group()]}})
        trades=dict(account=ACCOUNT[0],server=ACCOUNT[1],positions=[pos()],orders=[],updated_at=NOW)
        with patch.multiple(server,state=state,snapshot=snapshot,account_trades=trades,instant_demo_arm={}),patch('time.time',return_value=NOW):
            self.assertEqual(server.instant_modes({})['holds'][GOLD]['count'],1)
            for change in (dict(positions=[]),dict(account=99),dict(updated_at=NOW-21),dict(positions_updated_at=NOW-21),dict(error='offline')):
                with patch.dict(trades,change):self.assertFalse(server.instant_modes({})['holds'])
