import unittest
from core import Bar
from swing_structure import track_swings
from analyzer import structure_context


class SwingTests(unittest.TestCase):
    def bars(self):
        values=[100,101,103,101,100,101,104,102,101,102,105,103,102]
        return [Bar(i*3600,v,v+.1,v-.1,v) for i,v in enumerate(values)]

    def test_confirmed_higher_high_and_higher_low(self):
        readings=track_swings(self.bars())
        self.assertEqual(readings[8]['high']['label'],'HH')
        self.assertNotEqual(readings[9]['low']['label'],'HL')
        self.assertEqual(readings[10]['low']['label'],'HL')
        self.assertEqual(readings[10]['direction'],1)
        self.assertEqual(readings[10]['low']['time'],8*3600)
        self.assertEqual(readings[10]['low']['confirmed_at'],10*3600)

    def test_lower_high_lower_low(self):
        bars=[Bar(b.time,300-b.open,300-b.low,300-b.high,300-b.close) for b in self.bars()]
        reading=track_swings(bars)[10]
        self.assertEqual(reading['high']['label'],'LH')
        self.assertEqual(reading['low']['label'],'LL')
        self.assertEqual(reading['direction'],-1)

    def test_future_bars_cannot_rewrite_history(self):
        bars=self.bars()
        full=track_swings(bars)
        for end in range(1,len(bars)):
            self.assertEqual(track_swings(bars[:end]),full[:end])

    def test_close_invalidates_higher_low(self):
        bars=self.bars()[:11]+[Bar(11*3600,102,102,99,99)]
        last=track_swings(bars)[-1]
        self.assertEqual(last['direction'],0)
        self.assertIn('below',last['invalidation'])

    def test_context_waits_for_close_and_minimum_history(self):
        self.assertEqual(structure_context(self.bars(),3600,[10*3600]),[None])

if __name__=='__main__':unittest.main()
