import os
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace as Row
from scalp import Candle
from trade_review import archive,contextualize,regime,summarize


def bars(direction=1,speed=1):
    out=[]
    for i in range(60):
        c=100+direction*(min(i,47)+max(0,i-47)*speed)
        width=1 if i<48 else speed
        out.append(Candle(i*60,c,c+width/2,c-width/2,c,.01))
    return out


def classify(data):
    return regime([(b.time,b.high,b.low,b.close) for b in data],3600)


def fill(n,entry,qty,profit=0,side=None):
    return Row(symbol='BTCUSDm',position_id=13,time=3604+n,time_msc=3604000+n*1000,
               type=entry if side is None else side,entry=entry,magic=11 if not entry else 0,
               ticket=n,price=100+n,volume=qty,profit=profit,commission=-.1,swap=0,fee=0,reason=4)


def inspect(rows,positions=()):
    return summarize(Row(DEAL_REASON_SL=4),rows,positions,lambda d:'Scalp' if d.magic else 'Manual')


class ReviewTests(unittest.TestCase):
    def test_trend_speed_gaps(self):
        self.assertEqual(classify(bars())['trend'],'Uptrend')
        self.assertEqual(classify(bars(-1))['trend'],'Downtrend')
        self.assertEqual(classify(bars(1,4))['pace'],'Volatile')
        self.assertEqual(classify(bars(1,.1))['pace'],'Quiet')
        self.assertEqual(classify(bars(0))['trend'],'Ranging')
        self.assertIsNone(classify(bars()[1:]))
        self.assertIsNone(classify(bars()[:-1]+bars()[-2:-1]))

    def test_partial_and_manual_stop(self):
        row=inspect([fill(3,1,.2,.1),fill(1,0,.3),fill(2,1,.1,.1)])['positions'][0]
        self.assertEqual((row['reason'],row['source'],row['exit_source']),('Stop loss','Scalp','Manual'))
        self.assertAlmostEqual(row['exit'],102+2/3)
        self.assertAlmostEqual(row['costs'],-.3)
        self.assertAlmostEqual(row['net'],-.1)
        self.assertEqual(row['seconds'],2)

    def test_excludes_ambiguous_open_and_reversals(self):
        a=fill(1,0,.1)
        b=fill(2,1,.1)
        self.assertFalse(inspect([a,b],[Row(ticket=2,identifier=13,symbol=a.symbol)])['positions'])
        for rows in ([a],[b],[a,fill(2,2,.1)],[a,fill(2,1,.1,side=0)],
                     [a,fill(2,1,.2)],[a,a,b,b],[a,b,fill(3,0,.1),fill(4,1,.1)]):
            self.assertEqual(inspect(rows)['excluded'],1)

    def test_only_prior_candles_and_matching_terminal(self):
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,AURUM_DATA_DIR=folder):
            report=dict(account=9,server='Demo',review=inspect([fill(1,0,.1),fill(2,1,.1)]))
            self.assertIs(contextualize(report),report)
            archive(('Demo',9),'BTCUSDm',bars()+[Candle(3600,1,1,1,1,0)])
            row=contextualize(report)['review']['positions'][0]
            self.assertEqual(row['regime']['trend'],'Uptrend')
            for changed in (dict(account=8),dict(server='Else')):
                self.assertIsNone(contextualize(dict(report,**changed))['review']['positions'][0]['regime'])
            self.assertNotIn('regime',report['review']['positions'][0])

    def test_group_before_limit(self):
        rows=[fill(1,0,.6)]+[fill(i,1,.001) for i in range(2,602)]
        self.assertEqual(inspect(rows)['positions'][0]['exits'],600)

    def test_review_error_keeps_broker_history(self):
        import test_account_trades as fixtures
        from account_trades import trade_snapshot
        with patch('trade_review.summarize',side_effect=RuntimeError()):
            result=trade_snapshot(fixtures.TradeTests().terminal(),526041)
        self.assertIsNone(result['review'])
        self.assertEqual(result['history_total'],3)

