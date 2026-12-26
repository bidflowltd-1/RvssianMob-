import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import Mock
import flow_intelligence as flow

NOW=2000000000
def iso(t):
    return datetime.fromtimestamp(t,timezone.utc).isoformat()

def fixtures(maker='sell',at=NOW):
    book=dict(time=iso(at),sequence=100,bids=[['100.00','8',1]],asks=[['100.02','2',1]])
    trades=[dict(time=iso(at-40+i),trade_id=100+i,price='100.01',size='1',side=maker) for i in range(41)]
    return book,trades

class FlowTests(unittest.TestCase):
    def test_maker_side_reversed_and_duplicate_ids_count_once(self):
        b,t=fixtures()
        result=flow.analyse(b,t+[t[-1]],NOW)
        self.assertEqual(result['side'],1)
        self.assertEqual(result['trade_count'],30)
        self.assertEqual(result['buy_volume'],30)
        b,t=fixtures('buy')
        b['bids'],b['asks']=[['100.00','2',1]],[['100.02','8',1]]
        self.assertEqual(flow.analyse(b,t,NOW)['side'],-1)

    def test_incomplete_trade_history_or_gap_never_qualifies(self):
        b,t=fixtures()
        for trades in (t[-10:],t[:20]+t[21:]):
            r=flow.analyse(b,trades,NOW)
            self.assertIsNone(r['delta'])
            self.assertEqual(r['side'],0)

    def test_stale_crossed_auction_invalid(self):
        for changes in (dict(time=iso(NOW-40)),dict(asks=[['99','2',1]]),
                        dict(auction_mode=True),dict(bids=[['100','nan',1]])):
            b,t=fixtures()
            b.update(changes)
            with self.assertRaises(ValueError):flow.analyse(b,t,NOW)

    def test_forward_labels_after_spread_and_nonoverlap(self):
        b,t=fixtures()
        r=flow.analyse(b,t,NOW)
        with closing(sqlite3.connect(':memory:')) as db:
            study=flow.Study(db)
            study.advance(r)
            study.advance(dict(r,at=NOW+5,sequence=101))
            self.assertEqual(study.summary()['samples'],0)
            study.advance(dict(r,at=NOW+90,sequence=102,bid=101,ask=101.02))
            self.assertEqual(study.summary()['samples'],1)
            self.assertEqual(study.summary()['positive'],1)
            self.assertAlmostEqual(study.summary()['mean_bps'],.98/100.02*10000)
            study.reset()
            # Gaps / restarts never invent outcomes.
            study.advance(dict(r,at=NOW+250,sequence=103))
            study.advance(dict(r,at=NOW+400,sequence=104))
            self.assertEqual(study.summary()['samples'],1)

    def test_off_by_default_and_no_external_access_before_enable(self):
        with tempfile.TemporaryDirectory() as tmp:
            fetch=Mock()
            observer=flow.Observer(Path(tmp)/'flow.sqlite',fetch=fetch,clock=lambda:NOW)
            self.assertFalse(observer.read()['enabled'])
            self.assertIsNone(observer.read()['bitcoin'])
            self.assertIn('No verified Gold',observer.read()['gold']['status'])
            observer.start()
            observer.close()
            fetch.assert_not_called()
            self.assertFalse((Path(tmp)/'flow.sqlite').exists())

    def test_unrecognized_endpoint_never_requested(self):
        with self.assertRaises(ValueError):flow.get('/accounts')
