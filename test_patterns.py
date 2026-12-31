"""Candle geometry, independent historical matches and entry filter checks."""
import unittest
from analyzer import Candle, signal, SETUPS
from patterns import PatternMemory, candle_shape, wilson_interval


class PatternTests(unittest.TestCase):
    def setUp(self):
        self.bars=[Candle(i*900,100+i,102+i,99+i,101+i,.1) for i in range(8)]
        self.shape=candle_shape(self.bars,7,1)

    def test_shape_ignores_price_level_and_scale(self):
        shifted=[Candle(b.time,b.open*10+1000,b.high*10+1000,
                        b.low*10+1000,b.close*10+1000,b.spread*10) for b in self.bars]
        self.assertEqual(self.shape,candle_shape(shifted,7,1))

    def test_mirrored_short_has_same_directional_shape(self):
        mirrored=[Candle(b.time,300-b.open,300-b.low,300-b.high,300-b.close,b.spread)
                  for b in self.bars]
        self.assertEqual(self.shape,candle_shape(mirrored,7,-1))

    def memory(self,wins):
        memory=PatternMemory()
        for i in range(20):
            index=20+i*40
            outcome=dict(exit_index=index+24,target_first=int(i<wins),
                         net_r=1.98 if i<wins else -1.02,reason='target' if i<wins else 'stop')
            memory.add(index,self.shape,outcome,index*900)
        return memory

    def test_baseline_rate_is_a_historical_filter(self):
        report=self.memory(8).search(self.shape,2000,threshold=.40)
        self.assertEqual(report['matches'],20)
        self.assertEqual(report['target_rate'],.4)
        self.assertTrue(report['qualified'])
        self.assertFalse(self.memory(7).search(self.shape,2000,threshold=.40)['qualified'])
        self.assertTrue(self.memory(14).search(self.shape,2000)['qualified'])
        self.assertFalse(self.memory(13).search(self.shape,2000)['qualified'])

    def test_legacy_market_cutoffs_remain_available_without_a_baseline(self):
        from patterns import required_rate
        self.assertEqual(required_rate('XAUUSDm'), .70)
        self.assertEqual(required_rate('BTCUSDm'), .55)
        self.assertEqual(required_rate('XAUUSDm', .25), .25)
        for wins,btc,gold in [(10,False,False),(11,True,False),(13,True,False),(14,True,True)]:
            for symbol,expected in [('BTCUSDm',btc),('XAUUSDm',gold)]:
                self.assertEqual(self.memory(wins).search(self.shape,2000,required_rate(symbol))['qualified'],expected)

    def test_recent_and_overlapping_examples_are_excluded(self):
        memory=PatternMemory()
        for index in range(20,40):
            memory.add(index,self.shape,dict(exit_index=index+24,target_first=1,net_r=1.98,reason='target'),index*900)
        report=memory.search(self.shape,100)
        self.assertEqual(report['matches'],1)
        self.assertFalse(report['qualified'])
        self.assertEqual(memory.search(self.shape,30)['matches'],0)

    def test_different_shapes_are_not_forced_to_match(self):
        report=self.memory(14).search(tuple(v+20 for v in self.shape),2000)
        self.assertEqual(report['matches'],0)

    def test_memory_bound_and_index_cleanup(self):
        memory=PatternMemory()
        for index in range(4100):
            memory.add(index,self.shape,dict(exit_index=index+1,target_first=1,net_r=1.98,reason='target'),index*900)
        self.assertEqual(len(memory.rows),4096)
        self.assertEqual(sum(len(bucket) for bucket in memory.buckets.values()),4096)
        self.assertNotIn(0,memory.rows)

    def test_weak_break_and_weak_reclaim_are_rejected(self):
        history=[Candle(i*900,100,101,99,100,.1) for i in range(20)]
        shallow=Candle(20*900,100,101.2,99.8,101.05,.1)
        strong=Candle(20*900,100,104.2,99.8,104,.1)
        weak_sweep=Candle(20*900,99.5,101,98,99.1,.1)
        self.assertEqual(signal(history,shallow,SETUPS[0])['side'],'WAIT')
        self.assertEqual(signal(history,strong,SETUPS[0])['side'],'BUY')
        self.assertEqual(signal(history,weak_sweep,SETUPS[1])['side'],'WAIT')

    def test_empty_accuracy_interval(self):
        self.assertIsNone(wilson_interval(0,0))


if __name__=='__main__':
    unittest.main()
