import json
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
from dataclasses import replace

import intelligence as ai
from trendline import inspect_line
from test_trendline import rising


def examples(n,offset=0):
    return [dict(t=(i+offset)*1800,features=['Bounce',1,0,True],eligible=True,
                 r=[-.25,1,.25,.4],live=False) for i in range(n)]


class IntelligenceTests(unittest.TestCase):
    def test_overlaps_and_filtered_excluded(self):
        rows=examples(4)
        rows[1]['t']=60
        rows[2]['eligible']=False
        self.assertEqual(list(ai.independent(rows)),[rows[0],rows[-1]])

    def test_walk_forward_uses_only_past(self):
        rows=examples(144)
        with patch.object(ai,'fit',wraps=ai.fit) as fit:
            self.assertTrue(ai.validate(rows)['passed'])
        self.assertEqual([len(c.args[0]) for c in fit.call_args_list],[72,96,120])
        self.assertFalse(ai.validate(rows[:119])['passed'])
        self.assertFalse(ai.evidence([(0,-1)]*120,25)['passed'])
        self.assertFalse(ai.evidence([(-.1,-1)]*120,25)['passed'])

    def test_history_cannot_promote_then_live_rollback(self):
        day=ai.DAY*4
        state={}
        rows=examples(144)
        ai.review(state,rows,day)
        self.assertEqual(state['candidate']['since'],day)
        future=examples(145,4*48)
        ai.review(state,rows+future,day+4*ai.DAY)
        self.assertFalse(state.get('active'))
        self.assertEqual(state['forward']['cases'],0)
        new=examples(145,8*48)
        for r in new:r.update(live=True,version=day)
        ai.review(state,rows+future+new,12*ai.DAY)
        self.assertTrue(state['active'])
        bad=examples(30,12*48)
        for r in bad:r.update(live=True,r=[1,-1,-1,-1])
        ai.review(state,rows+future+new+bad,13*ai.DAY)
        self.assertIsNone(state['active'])

    def test_settlement_requires_full_continuous_window(self):
        bars=rising()
        row=ai.opportunity(inspect_line(bars),bars[-1])
        future=[replace(bars[-1],time=row['t']+i*60,open=109,high=115,low=101) for i in range(12)]
        self.assertEqual(ai.settle(row,future)['r'],[-1.03]*4)
        self.assertIsNone(ai.settle(row,future[:-1]))
        future[-1]=future[-2]
        self.assertIsNone(ai.settle(row,future))

    def test_local_observations_survive_restart_and_are_partitioned(self):
        bars=rising()
        signal=inspect_line(bars)
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            account=('Demo',42)
            for _ in range(2):ai.update(account,'BTCUSDm',bars,signal,folder)
            future=[replace(bars[-1],time=4800+i*60,open=109,high=115,low=101) for i in range(12)]
            report=ai.update(account,'BTCUSDm',bars+future,{},folder)
            self.assertEqual(report['resolved'],1)
            for a,s in [(account,'XAUUSDm'),(('Demo',43),'BTCUSDm')]:
                self.assertEqual(ai.update(a,s,bars,{},folder)['resolved'],0)
            db,key=ai.connect(folder,account,'BTCUSDm')
            with closing(db):
                data=db.execute('SELECT data FROM studies WHERE market=? AND done=1',(key,)).fetchall()
            self.assertEqual(len(data),1)
            self.assertTrue(json.loads(data[0][0])['live'])

    def test_filtered_setup_saved_without_entry(self):
        bars=rising()
        bars[-1]=replace(bars[-1],spread=1)
        row=ai.opportunity(inspect_line(bars),bars[-1])
        self.assertFalse(row['eligible'])
        self.assertIn('spread',row['reason'])
