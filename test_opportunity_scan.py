import unittest
from unittest.mock import patch
from opportunity_scan import detect, NAMES, Scanner


class TestScan(unittest.TestCase):
    def test_mirrored_patterns(self):
        trend = [i*.5 for i in range(32)]
        flat = [0,1,2,3,4,5,6,7,8,9,10,9,8,7,6,5]*2
        line = [4+abs((i%10)-5)+i*.1 for i in range(32)]
        examples = [
            trend+[15,16,17,18,19],
            trend+[14,12,12,12.5,14],
            trend+[17,17,16,15.5,17],
            flat+[2,-2,-1,0,2],
            flat[:-1]+[1]+[2,0,1,1,2.5],
            line+[10,9,8,7.5,10],
            trend[:22]+[10,10.1]*5+[10,10,10,10,12],
        ]
        for name,path in zip(NAMES,examples):
            for side in (1,-1):
                with self.subTest(name=name,side=side):
                    hits=detect([100+side*x for x in path],.1)
                    self.assertIn(name,hits)
                    self.assertEqual(hits[name][0],side)
                    self.assertGreater(hits[name][1],0)

    def setUp(self):
        self.s=Scanner(':memory:')
        self.addCleanup(self.s.close)

    def test_warmup_and_gap(self):
        for i in range(37):
            self.s.step('A',(100+i*5,100,101))
        self.assertTrue(self.s.snapshot()['warm'])
        self.s.step('A',(300,100,101))
        self.assertFalse(self.s.snapshot()['warm'])
        self.assertIsNone(self.s.snapshot()['per_hour'])

    def test_overlap_next_quote_spread_cost_and_switch(self):
        s=self.s
        with patch('opportunity_scan.detect',return_value={'A':(1,10),'B':(1,10)}):
            s.step('first',(100,100,101))
            s.step('first',(101,101,102))
            s.step('first',(102,116,117))
        self.assertEqual(s.events,1)
        self.assertEqual(s.selected,0)
        rows=s.db.execute('SELECT result FROM forward_v2').fetchall()
        self.assertEqual(len(rows),2)
        self.assertAlmostEqual(rows[0][0],1.36)
        s.step('other',(103,100,101))
        self.assertEqual(s.events,0)
        self.assertFalse(s.summary)

    def test_expiry_and_gap_no_fabricated_outcome(self):
        with patch('opportunity_scan.detect',return_value={'A':(-1,10)}):
            self.s.step('A',(100,100,101))
            self.s.step('A',(104,101,102))
            self.s.step('A',(105,101,102))
        self.s.step('A',(120,90,91))
        self.assertEqual(self.s.db.execute('SELECT status,result FROM forward_v2 ORDER BY stamp').fetchall(),
                         [('expired',None),('incomplete',None)])

    def test_evidence_is_prior_only(self):
        s=self.s
        s.step('a',(1,100,101))
        for i in range(60):
            s.db.execute("INSERT INTO forward_v2 VALUES('a','Momentum',?,1,1,'target',1,1,0,0)",(i*8000,))
        s.review(59*8000+30)
        self.assertFalse(s.summary['Momentum']['eligible'])
        s.review(59*8000+101)
        self.assertTrue(s.summary['Momentum']['eligible'])

    def test_only_one_shadow_pick_across_overlapping_setups(self):
        s=self.s
        s.step('a',(100,100,101))
        s.summary={name:dict(eligible=True,net=i+1,count=100) for i,name in enumerate(NAMES)}
        with patch('opportunity_scan.detect',return_value={name:(1,10) for name in NAMES}):
            s.step('a',(105,100,101))
            s.step('a',(106,101,102))
            s.step('a',(110,101,102))
        self.assertEqual(s.selected,1)
        self.assertEqual(s.events,1)
        self.assertEqual(s.db.execute("SELECT setup FROM forward_v2 WHERE selected=1").fetchall(),
                         [(NAMES[-1],)])
        s.step('a',(111,89,90))
        s.review(250)
        self.assertEqual(s.picks,dict(count=1,wins=0,net=-1.34))

    def test_quote_replay_uses_only_fresh_forward_quotes(self):
        s=self.s
        for n,price in enumerate([100+i*.5 for i in range(32)]+[115,116,117,118,119]):
            s.step('test',(100+n*5,price,price+.1))
        self.assertIn('Momentum',s.active)
        self.assertNotIn('entry',s.active['Momentum'])
        s.step('test',(281,119,119.1))
        s.step('test',(282,130,130.1))
        self.assertNotIn('Momentum',s.active)
        self.assertEqual(s.db.execute("SELECT status FROM forward_v2 WHERE setup='Momentum'").fetchone(),
                         ('target',))
