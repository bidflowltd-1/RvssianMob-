"""Exit state machine, conservative stop-first handling and persistence."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from breakout_exits import (EXIT_VARIANTS, apply_bar, apply_quote, new_state,
                            persistable, variant_config)


def bar(open_, high, low, close, spread=0.0):
    return SimpleNamespace(open=open_, high=high, low=low, close=close, spread=spread)


class VariantGridTests(unittest.TestCase):
    def test_predeclared_grid_has_at_most_six_variants(self):
        self.assertLessEqual(len(EXIT_VARIANTS), 6)
        self.assertIn('baseline', EXIT_VARIANTS)
        self.assertEqual(variant_config('be_1r')['be_r'], 1.0)


class ExitStateMachineTests(unittest.TestCase):
    def test_stop_is_checked_before_a_partial(self):
        state = new_state(2000.0, 1990.0, 2020.0, 1, 4.0, 0.10, 'partial_1r')
        # Bar tags both the stop and +1R; conservative rule takes the stop.
        _, actions = apply_bar(state, bar(2000.0, 2012.0, 1989.0, 1995.0), variant_config('partial_1r'))
        self.assertEqual(actions[0]['reason'], 'stop')
        self.assertEqual(actions[0]['type'], 'close')

    def test_partial_then_remainder_can_reach_target(self):
        config = variant_config('partial_1r')
        state = new_state(2000.0, 1990.0, 2020.0, 1, 4.0, 0.10, 'partial_1r')
        state, actions = apply_bar(state, bar(2000.0, 2011.0, 1999.0, 2010.0), config)
        self.assertEqual(actions[0]['type'], 'partial')
        self.assertAlmostEqual(state['remaining'], 0.05)
        state, actions = apply_bar(state, bar(2010.0, 2021.0, 2009.0, 2020.0), config)
        self.assertEqual(actions[0]['reason'], 'target')
        self.assertEqual(state['remaining'], 0.0)

    def test_break_even_only_tightens_the_stop(self):
        config = variant_config('be_1r')
        state = new_state(2000.0, 1990.0, 2020.0, 1, 4.0, 0.10, 'be_1r')
        state, _ = apply_bar(state, bar(2000.0, 2011.0, 1999.5, 2010.0), config)
        self.assertTrue(state['be_done'])
        self.assertGreaterEqual(state['stop'], 2000.0)
        previous = state['stop']
        state, _ = apply_bar(state, bar(2010.0, 2010.5, 2004.0, 2006.0), config)
        self.assertGreaterEqual(state['stop'], previous)

    def test_atr_trail_ratchets_and_never_loosens(self):
        config = variant_config('trail_1_5atr')
        state = new_state(2000.0, 1990.0, 2040.0, 1, 4.0, 0.10, 'trail_1_5atr')
        state, _ = apply_bar(state, bar(2000.0, 2012.0, 1999.0, 2011.0), config)
        first = state['stop']
        self.assertGreater(first, 1990.0)
        state, _ = apply_bar(state, bar(2011.0, 2011.5, 2005.0, 2006.0), config)
        self.assertGreaterEqual(state['stop'], first)

    def test_short_break_even_moves_stop_down_to_entry(self):
        config = variant_config('be_1r')
        state = new_state(2000.0, 2010.0, 1980.0, -1, 4.0, 0.10, 'be_1r')
        state, _ = apply_bar(state, bar(2000.0, 2001.0, 1989.0, 1990.0, spread=0.2), config)
        self.assertTrue(state['be_done'])
        self.assertLessEqual(state['stop'], 2000.0)

    def test_quote_path_emits_stop_modification(self):
        config = variant_config('be_1r')
        state = new_state(2000.0, 1990.0, 2020.0, 1, 4.0, 0.10, 'be_1r')
        state, actions = apply_quote(state, 2011.0, 2011.2, config)
        kinds = [action['type'] for action in actions]
        self.assertIn('modify_stop', kinds)
        self.assertGreaterEqual(state['stop'], 2000.0)


class PersistenceTests(unittest.TestCase):
    def test_persistable_state_round_trips(self):
        state = new_state(2000.0, 1990.0, 2020.0, 1, 4.0, 0.10, 'partial_be_trail')
        state['partial_done'] = True
        state['remaining'] = 0.05
        payload = persistable(state)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'exits.json'
            path.write_text(json.dumps({'ticket-1': payload}), encoding='utf-8')
            loaded = json.loads(path.read_text())['ticket-1']
        self.assertEqual(loaded['variant'], 'partial_be_trail')
        self.assertTrue(loaded['partial_done'])
        self.assertAlmostEqual(loaded['remaining'], 0.05)
        self.assertEqual(set(loaded), set(payload))


if __name__ == '__main__':
    unittest.main()
