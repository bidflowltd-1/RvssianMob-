"""Bounded, account-bound history retrieval and Main readiness regression tests."""
from types import SimpleNamespace as Row
import unittest
from unittest.mock import patch

from training import main_history_rates,main_history_has_older
from outcome_model import training_readiness
from execution import choose_pattern

PAIR=(42,'Demo')


class Terminal:
    TIMEFRAME_M15=15
    TIMEFRAME_H1=60
    TIMEFRAME_H4=240
    def __init__(self,count=13,maxbars=100):
        self.rows=[dict(time=1000+i*60) for i in range(count+1)]
        self.maxbars=maxbars
        self.a=Row(login=PAIR[0],server=PAIR[1])
        self.pos_calls=0
        self.date_calls=0
        self.short_first=False
        self.short_date=False
        self.roll=False
        self.date_unavailable=False
    def terminal_info(self):return Row(maxbars=self.maxbars)
    def account_info(self):return self.a
    def last_error(self):return (-4,'No history')
    def copy_rates_from_pos(self,symbol,frame,offset,count):
        self.pos_calls+=1
        rows=self.rows[:-1][::-1][offset-1:offset-1+count][::-1]
        if self.short_first and self.pos_calls==1:rows=rows[-2:]
        if self.roll and self.pos_calls==1:self.rows.append(dict(time=self.rows[-1]['time']+60))
        return rows
    def copy_rates_from(self,symbol,frame,end,count):
        self.date_calls+=1
        if self.date_unavailable:return None
        rows=[r for r in self.rows if r['time']<=end][-count:]
        if self.short_date and self.date_calls==1:rows=rows[-1:]
        return rows


class MainHistoryTests(unittest.TestCase):
    def load(self,mt5,requested=12,checkpoint=None):
        with patch('training.MAIN_PAGE',5):
            return main_history_rates(mt5,'BTCUSDm',15,requested,checkpoint,PAIR)

    def test_large_btc_request_retries_smaller_closed_pages(self):
        terminal=Terminal(count=1250,maxbars=5001)
        fetch=terminal.copy_rates_from_pos
        terminal.copy_rates_from_pos=lambda s,f,i,n: None if n>1000 else fetch(s,f,i,n)
        rows,info=main_history_rates(terminal,'BTCUSDm',15,1250,expected=PAIR)
        self.assertEqual(rows,terminal.rows[:-1])
        self.assertEqual(info['loaded'],1250)
        self.assertEqual(info['last'],terminal.rows[-2]['time'])

    def test_short_initial_page_is_retried_and_older_pages_are_not_skipped(self):
        mt5=Terminal();mt5.short_first=True;mt5.short_date=True
        rows,coverage=self.load(mt5)
        self.assertEqual(rows,mt5.rows[-13:-1])
        self.assertEqual(coverage['loaded'],12)
        self.assertEqual(coverage['stop'],'requested_complete')
        self.assertGreaterEqual(mt5.date_calls,3)

    def test_new_candle_during_download_cannot_shift_timestamp_pages(self):
        mt5=Terminal();old_closed=mt5.rows[-2]['time'];mt5.roll=True
        rows,coverage=self.load(mt5)
        self.assertEqual(rows[-1]['time'],old_closed)
        self.assertEqual(len({r['time'] for r in rows}),12)
        self.assertEqual(coverage['last'],old_closed)

    def test_terminal_cap_is_explicit_and_current_bar_excluded(self):
        mt5=Terminal(maxbars=6)
        rows,coverage=self.load(mt5)
        self.assertEqual(rows,mt5.rows[-6:-1])
        self.assertEqual(coverage['stop'],'terminal_cap')
        self.assertEqual(coverage['limit'],5)

    def test_unavailable_older_history_returns_partial_and_probe_can_recover(self):
        mt5=Terminal(count=6)
        rows,coverage=self.load(mt5)
        self.assertEqual(len(rows),6)
        self.assertEqual(coverage['stop'],'older_unavailable')
        frames={'M15':coverage}
        self.assertFalse(main_history_has_older(mt5,'BTCUSDm',frames,PAIR))
        mt5.rows.insert(0,dict(time=940))
        self.assertTrue(main_history_has_older(mt5,'BTCUSDm',frames,PAIR))
        recovered,_=self.load(mt5)
        self.assertEqual(len(recovered),7)

    def test_timestamp_api_failure_can_use_verified_stable_position_pages(self):
        mt5=Terminal();mt5.date_unavailable=True
        rows,coverage=self.load(mt5)
        self.assertEqual(rows,mt5.rows[-13:-1])
        self.assertEqual(coverage['stop'],'requested_complete')

    def test_changed_account_stops_download(self):
        mt5=Terminal()
        def changed():
            if mt5.pos_calls:mt5.a=Row(login=999,server='Other')
        with self.assertRaisesRegex(RuntimeError,'account changed'):
            self.load(mt5,checkpoint=changed)

    def test_date_page_with_newer_candle_is_rejected(self):
        mt5=Terminal()
        mt5.copy_rates_from=lambda *args:[mt5.rows[-1]]
        rows,info=self.load(mt5)
        self.assertEqual(rows,mt5.rows[-13:-1])
        self.assertNotIn(mt5.rows[-1],rows)
        self.assertGreater(info['position_pages'],0)

    def test_btc_date_overlap_uses_independent_verified_position_page(self):
        mt5=Terminal()
        original=mt5.copy_rates_from
        def overlap(symbol,frame,end,count):
            page=original(symbol,frame,end,count)
            return page+[next(r for r in mt5.rows if r['time']>end)]
        mt5.copy_rates_from=overlap
        rows,info=self.load(mt5)
        self.assertEqual(rows,mt5.rows[-13:-1])
        self.assertEqual(info['position_pages'],2)
        self.assertEqual(info['rejected_pages'],6)

    def test_bad_date_pages_retried_then_clean_page(self):
        mt5=Terminal()
        original=mt5.copy_rates_from
        errors=iter([[{'time':1},{'time':1}],[{'time':0}]])
        def retry(*args):
            bad=next(errors,None)
            return bad if bad else original(*args)
        mt5.copy_rates_from=retry
        rows,info=self.load(mt5)
        self.assertEqual(rows,mt5.rows[-13:-1])
        self.assertEqual(info['rejected_pages'],2)
        self.assertEqual(info['position_pages'],0)

    def test_duplicate_initial_page_is_reloaded(self):
        mt5=Terminal()
        original=mt5.copy_rates_from_pos
        with patch.object(mt5,'copy_rates_from_pos',side_effect=[
                [mt5.rows[-2]]*2,original('BTCUSDm',15,1,5)]):
            rows,info=self.load(mt5)
        self.assertEqual(rows,mt5.rows[-13:-1])
        self.assertEqual(info['rejected_pages'],1)

    def test_unverified_position_boundary_blocks_signal(self):
        mt5=Terminal()
        mt5.copy_rates_from=lambda *args:[mt5.rows[-1]]
        original=mt5.copy_rates_from_pos
        def shifted(s,f,offset,n):
            return original(s,f,offset+(offset>1),n)
        mt5.copy_rates_from_pos=shifted
        with self.assertRaisesRegex(RuntimeError,'boundary'):
            self.load(mt5)

    def test_unrecoverable_newer_candle_still_fails_closed(self):
        mt5=Terminal()
        mt5.copy_rates_from=lambda *args:[mt5.rows[-1]]
        original=mt5.copy_rates_from_pos
        mt5.copy_rates_from_pos=lambda s,f,i,n: original(s,f,i,n) if i==1 else None
        with self.assertRaisesRegex(RuntimeError,'newer candles'):
            self.load(mt5)

    def test_overlap_at_oldest_verified_boundary_returns_partial_coverage(self):
        mt5=Terminal(count=5)
        mt5.copy_rates_from=lambda *args:[mt5.rows[0]]
        rows,info=self.load(mt5)
        self.assertEqual(rows,mt5.rows[:-1])
        self.assertEqual(info['stop'],'older_unavailable')
        self.assertEqual(info['rejected_pages'],3)

    def test_candle_roll_before_fallback_fails_closed(self):
        mt5=Terminal()
        mt5.roll=True
        mt5.date_unavailable=True
        with self.assertRaisesRegex(RuntimeError,'latest closed candle changed'):
            self.load(mt5)


class MainReadinessTests(unittest.TestCase):
    def test_undertrained_and_rejected_models_are_distinguished(self):
        weak=dict(outcome_model=dict(resolved=20,recent=dict(scored=0,brier=None,baseline_brier=None,expectancy_r=None)),
                  holdout=dict(trades=0),raw_holdout=dict(trades=2))
        evidence=training_readiness(weak)
        self.assertEqual((evidence['resolved'],evidence['required_resolved']),(20,40))
        self.assertEqual((evidence['scored'],evidence['required_scored']),(0,40))
        self.assertFalse(evidence['checks']['history'])
        self.assertFalse(evidence['model_ready'])
        rejected=dict(outcome_model=dict(resolved=626,recent=dict(scored=200,brier=.216,baseline_brier=.214,expectancy_r=.011)),
                      holdout=dict(trades=0),raw_holdout=dict(trades=93),diagnostics={'independent_failures':{'patterns':163}})
        evidence=training_readiness(rejected)
        self.assertTrue(evidence['checks']['history'])
        self.assertFalse(evidence['checks']['model_quality'])
        self.assertTrue(evidence['checks']['costs'])
        self.assertTrue(evidence['model_ready'])
        self.assertEqual(evidence['rejected']['patterns'],163)

    def test_readiness_does_not_override_candidate_specific_gate(self):
        report=dict(account=42,server='Demo',last=2700,timing={'ready':True},context={'H1':1,'H4':1},strategies=[
            dict(name='Range breakout',signal=dict(direction=1,side='BUY',atr=1,time=2700,why='Pattern gate failed',
                 assessment=dict(qualified=False,probability=.7,pattern={'qualified':False})),
                 outcome_model=dict(resolved=100,recent=dict(scored=40,brier=.1,baseline_brier=.2,expectancy_r=.1)))])
        self.assertTrue(training_readiness(report['strategies'][0])['model_ready'])
        self.assertIsNone(choose_pattern(report,PAIR,now=3650)[0])

    def test_worker_decision_only_from_matching_account_revision_candle_and_mode(self):
        import server
        report=dict(account=42,server='Demo',last=2700)
        active=dict(id=2,rules=dict(engine='patterns',symbols=['BTCUSDm']))
        decision=dict(symbol='BTCUSDm',account=42,server='Demo',bar=2700,strategy_id=2,armed=True,
                      execution_mode='broker',blocked=True,reason='Broker preflight rejected the order.')
        state=dict(armed=True,live=True,hub_demo='Demo:42')
        snap=dict(connection='connected',account=dict(account=42,server='Demo',connected=True),pattern_decisions=[decision])
        with patch.multiple(server,state=state,snapshot=snap):
            result=server.main_execution_status(report,'BTCUSDm',active)
            self.assertEqual(result['mode'],'MT5 Demo')
            self.assertTrue(result['blocked'])
            decision['strategy_id']=3
            self.assertIn('Waiting for the order worker',server.main_execution_status(report,'BTCUSDm',active)['reason'])
            state['armed']=False
            self.assertEqual(server.main_execution_status(report,'BTCUSDm',active)['mode'],'Disarmed')
