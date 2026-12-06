import json
import tempfile
import unittest
from pathlib import Path
from strategy_comparison import build_comparison
from strategies import StrategyBook, DEFAULT_RULES


class ComparisonTests(unittest.TestCase):
    def test_activation_mapping_and_zero_trade_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            book=StrategyBook(root/'versions.json')
            book.create('BTC',dict(DEFAULT_RULES,engine='patterns',symbols=['BTCUSDm']))
            report={'BTCUSDm':dict(split=100,last=1000,strategies=[
                dict(name='Range breakout',holdout={'trades':0}),
                dict(name='Breakout retest',holdout={'trades':0})])}
            data=build_comparison(book,report,root)
            self.assertEqual(data['active']['name'],'BTC')
            self.assertEqual(data['rows'][0]['revision_ids'],[2])
            self.assertEqual(data['rows'][1]['revision_ids'],[])
            self.assertEqual(data['rows'][0]['evidence'],'No selected trades')

    def test_corrupt_research_does_not_hide_current_strategy(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'research').mkdir()
            (root/'research/entry-comparison.json').write_text('{}')
            result=build_comparison(None,{},root)
            self.assertTrue(result['error'])

    def test_offline_candidates_have_no_activation_ids(self):
        result=build_comparison(None,{},Path(__file__).parent)
        self.assertEqual(len(result['rows']),3)
        self.assertTrue(all(not row['revision_ids'] for row in result['rows']))
        deeper=result['rows'][1]
        self.assertEqual(deeper['stats']['trades'],59)
        self.assertAlmostEqual(deeper['stats']['net_r'],5.260750177)

if __name__=='__main__':unittest.main()
