import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Row

from execution import choose_pattern
from trade_feedback import entry_feedback, sync_feedback


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.journal = Path(directory.name)/'events.jsonl'
        self.account = Row(login=123,server='Demo',currency='GBP')
        self.orders, self.deals, self.positions = {}, {}, []
        self.mt5 = Row(account_info=lambda:self.account, positions_get=lambda:self.positions,
                       history_orders_get=lambda ticket:[self.orders[ticket]],
                       history_deals_get=lambda position:self.deals[position])

    def trade(self, order=1, profit=10, mode='live', account=123):
        pos = order+100
        event = dict(kind='order',detail=dict(mode=mode,engine='patterns',order=order,
            strategy_id=2,symbol='BTCUSDm',server='Demo',account=account,strategy_name='Range breakout',
            risk_budget=10,request=dict(type=0,magic=12345)))
        with self.journal.open('a') as stream:
            stream.write(json.dumps(event)+'\n')
        self.orders[order] = Row(ticket=order,position_id=pos,magic=12345,state=4,
                                 type=0,symbol='BTCUSDm',volume_initial=.2,volume_current=0.)
        self.deals[pos] = [Row(order=order,position_id=pos,ticket=order*10,entry=0,magic=12345,
            symbol='BTCUSDm',type=0,volume=.2,profit=0.,swap=0.,commission=-.5,fee=0.,time=900),
            Row(order=order+300,position_id=pos,ticket=order*10+1,entry=1,magic=0,symbol='BTCUSDm',
                type=1,volume=.2,profit=profit,swap=-.5,commission=-.5,fee=-.25,time=1000+order)]

    def sync(self, now=2000):
        return sync_feedback(self.mt5,self.journal,123,'Demo','GBP',now)

    def test_partial_close_then_full_close_is_learned_once_across_restarts(self):
        self.trade(profit=1)
        close = self.deals[101][-1]
        close.volume=.1
        self.positions.append(Row(identifier=101,ticket=554))
        self.assertEqual(self.sync()['counts'],{'pending':1})
        self.positions.clear()
        self.assertEqual(self.sync()['counts'],{'pending':1})
        final=Row(**vars(close))
        final.ticket+=1
        final.profit=0
        self.deals[101].extend([final,final])
        result=self.sync()
        self.assertEqual(result['counts'],{'closed':1})
        self.assertAlmostEqual(result['latest'][0]['net'],-2)
        self.assertEqual(result['groups'][0]['losses'],1)
        self.assertEqual(self.sync(),result)

    def test_learning_filters_only_the_matching_setup_after_enough_closes(self):
        for i in range(1,8):
            self.trade(i,profit=-10)
        self.assertEqual(self.sync()['groups'][0]['penalty'],0)
        self.trade(8,profit=-10)
        result=self.sync()
        group=result['groups'][0]
        self.assertAlmostEqual(group['penalty'], .08*8/12)
        signal=dict(time=900,direction=1,side='BUY',atr=1,why='Qualified',
                    assessment=dict(qualified=True,probability=.49,baseline=.45,
                                    decision_probability=.49,probability_floor=.45,
                                    pattern=dict(qualified=True)))
        report=dict(last=900,account=123,server='Demo',context={'H1':1,'H4':1},
                    strategies=[dict(name='Range breakout',signal=signal)])
        args=dict(now=2000,feedback=result,revision=2,symbol='BTCUSDm')
        self.assertIn('closed-trade',choose_pattern(report,(123,'Demo'),**args)[1])
        self.assertIsNotNone(choose_pattern(report,(123,'Demo'),**dict(args,revision=3))[0])
        self.assertFalse(entry_feedback(result,(123,'Real'),2,'BTCUSDm','Range breakout',0))
        self.trade(9,profit=20)
        self.assertLess(self.sync()['groups'][0]['penalty'],group['penalty'])
        self.assertFalse(self.sync(2000+91*86400)['groups'])
        signal['assessment']['qualified']=False
        self.assertIsNone(choose_pattern(report,(123,'Demo'),**args)[0])

    def test_other_account_paper_and_mixed_entries_do_not_train(self):
        self.trade(1,mode='paper')
        self.trade(2,account=456)
        self.trade(3)
        self.deals[103][0].magic=0
        self.trade(4)
        self.deals[104][-1].entry=2
        result=self.sync()
        self.assertEqual(result['counts'],{'mixed':2})
        self.assertEqual(result['groups'],[])

    def test_profitable_history_can_prefer_an_already_qualified_setup(self):
        for i in range(1,9):
            self.trade(i,profit=20)
        evidence=self.sync()
        signal=dict(time=900,direction=1,side='BUY',atr=1,why='Qualified',
                    assessment=dict(qualified=True,probability=.60,pattern=dict(qualified=True)))
        alternate=dict(signal,assessment=dict(signal['assessment'],probability=.61))
        report=dict(last=900,account=123,server='Demo',context={'H1':1,'H4':1},
                    strategies=[dict(name='Range breakout',signal=signal),dict(name='Liquidity sweep',signal=alternate)])
        args=dict(now=2000,revision=2,symbol='BTCUSDm')
        self.assertEqual(choose_pattern(report,(123,'Demo'),**args)[0]['name'],'Liquidity sweep')
        self.assertEqual(choose_pattern(report,(123,'Demo'),feedback=evidence,**args)[0]['name'],'Range breakout')
        signal['assessment']['qualified']=False
        self.assertEqual(choose_pattern(report,(123,'Demo'),feedback=evidence,**args)[0]['name'],'Liquidity sweep')

    def test_account_switch_rolls_back_import_and_outcomes(self):
        self.trade()
        calls=iter([self.account,Row(login=456,server='Demo',currency='GBP')])
        self.mt5.account_info=lambda:next(calls)
        with self.assertRaisesRegex(RuntimeError,'Account changed'):
            self.sync()
        self.mt5.account_info=lambda:self.account
        self.deals[101]=[]
        self.assertEqual(self.sync()['counts'],{'pending':1})

    def test_incomplete_journal_line_is_retried(self):
        self.trade()
        line=self.journal.read_bytes()
        self.journal.write_bytes(line[:-5])
        self.assertFalse(self.sync()['counts'])
        with self.journal.open('ab') as stream:
            stream.write(line[-5:])
        self.assertEqual(self.sync()['counts'],{'closed':1})
