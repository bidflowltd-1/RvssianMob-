"""News blackout windows, fail-safe behaviour and causal timestamps."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from news_calendar import (DEFAULT_CALENDAR, ET, NewsCalendar, classify_family,
                           failsafe_windows, load_csv, parse_stamp)


def ts(text):
    return int(datetime.strptime(text, '%Y-%m-%d %H:%M').replace(tzinfo=timezone.utc).timestamp())


class CalendarFileTests(unittest.TestCase):
    def test_committed_calendar_covers_the_walk_forward_range(self):
        events = load_csv(DEFAULT_CALENDAR)
        self.assertGreaterEqual(len(events), 150)
        families = {event['family'] for event in events}
        for needed in ('cpi', 'nfp', 'fomc', 'fomc_minutes', 'pce', 'gdp', 'fed_chair'):
            self.assertIn(needed, families)
        self.assertGreaterEqual(events[0]['time'], ts('2024-12-01 00:00'))
        self.assertLess(events[-1]['time'], ts('2026-12-01 00:00'))

    def test_cpi_uses_the_scheduled_release_minute(self):
        events = [event for event in load_csv() if event['family'] == 'cpi']
        december = next(event for event in events if event['time'] == ts('2024-12-11 13:30'))
        self.assertEqual(december['name'], 'CPI')
        # US daylight time: 8:30 AM Eastern is 12:30 UTC.
        self.assertTrue(any(event['time'] == ts('2025-06-11 12:30') for event in events))

    def test_calendar_has_no_printed_actuals(self):
        text = Path(DEFAULT_CALENDAR).read_text(encoding='utf-8').lower()
        self.assertNotIn('actual', text)
        self.assertNotIn('forecast', text)


class BlackoutWindowTests(unittest.TestCase):
    def setUp(self):
        self.events = [dict(time=ts('2025-01-15 13:30'), name='CPI', family='cpi',
                            impact='high', currency='USD', source='test')]
        self.calendar = NewsCalendar(events=self.events, pre_minutes=30, post_minutes=15)

    def test_blocks_inside_the_configured_window(self):
        self.assertTrue(self.calendar.in_blackout(ts('2025-01-15 13:00')))
        self.assertTrue(self.calendar.in_blackout(ts('2025-01-15 13:30')))
        self.assertTrue(self.calendar.in_blackout(ts('2025-01-15 13:45')))
        self.assertFalse(self.calendar.in_blackout(ts('2025-01-15 12:59')))
        self.assertFalse(self.calendar.in_blackout(ts('2025-01-15 13:46')))

    def test_status_names_the_active_event(self):
        status = self.calendar.status(ts('2025-01-15 13:20'))
        self.assertTrue(status['active'])
        self.assertEqual(status['events'][0]['name'], 'CPI')
        self.assertIn('CPI', status['message'])

    def test_future_event_does_not_block_an_earlier_decision(self):
        self.assertFalse(self.calendar.in_blackout(ts('2025-01-15 10:00')))
        later = NewsCalendar(events=self.events + [dict(
            time=ts('2025-01-29 19:00'), name='FOMC rate decision', family='fomc',
            impact='high', currency='USD', source='test')])
        self.assertFalse(later.in_blackout(ts('2025-01-15 13:50')))


class EasternTimezoneTests(unittest.TestCase):
    def test_news_calendar_loads_america_new_york(self):
        self.assertEqual(str(ET), 'America/New_York')
        winter = datetime(2025, 1, 15, 13, 30, tzinfo=timezone.utc).astimezone(ET)
        summer = datetime(2025, 6, 11, 12, 30, tzinfo=timezone.utc).astimezone(ET)
        self.assertEqual((winter.hour, winter.minute, winter.utcoffset().total_seconds()), (8, 30, -5 * 3600))
        self.assertEqual((summer.hour, summer.minute, summer.utcoffset().total_seconds()), (8, 30, -4 * 3600))

    def test_eastern_zone_loads_from_tzdata_when_system_database_is_absent(self):
        try:
            import tzdata  # noqa: F401
        except ImportError:
            self.skipTest('tzdata is not installed')
        env = os.environ.copy()
        env['PYTHONTZPATH'] = ''
        subprocess.check_call(
            [sys.executable, '-c',
             'from news_calendar import ET; from datetime import datetime, timezone; '
             'assert str(ET)=="America/New_York"; '
             'local=datetime(2025,1,15,13,30,tzinfo=timezone.utc).astimezone(ET); '
             'assert (local.hour, local.minute)==(8, 30)'],
            cwd=Path(__file__).resolve().parent, env=env)


class FailSafeTests(unittest.TestCase):
    def test_unavailable_calendar_blocks_usual_weekday_release_windows(self):
        # 08:30 America/New_York on a winter Wednesday is 13:30 UTC.
        self.assertTrue(failsafe_windows(ts('2025-01-15 13:30')))
        self.assertTrue(failsafe_windows(ts('2025-01-15 19:00')))
        self.assertFalse(failsafe_windows(ts('2025-01-15 16:00')))
        self.assertFalse(failsafe_windows(ts('2025-01-18 13:30')))  # Saturday

    def test_missing_live_feed_falls_back_to_failsafe_when_history_is_stale(self):
        calendar = NewsCalendar(events=[], csv_path=Path('/tmp/does-not-exist-aurum.csv'))
        calendar.available = False
        calendar.source = 'failsafe'
        self.assertTrue(calendar.in_blackout(ts('2025-06-11 12:30')))
        status = calendar.status(ts('2025-06-11 12:30'))
        self.assertTrue(status['failsafe'])
        self.assertTrue(status['active'])

    def test_cache_round_trip(self):
        events = [dict(time=ts('2026-12-30 19:00'), name='FOMC minutes', family='fomc_minutes',
                       impact='high', currency='USD', source='cache-test')]
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / 'news.json'
            calendar = NewsCalendar(events=events, cache_path=cache)
            calendar.fetched_at = 1_800_000_000
            calendar.source = 'live-test'
            calendar._write_cache()
            loaded = json.loads(cache.read_text())
            self.assertEqual(loaded['events'][0]['name'], 'FOMC minutes')


class FamilyClassifierTests(unittest.TestCase):
    def test_gold_relevant_titles_map_to_families(self):
        self.assertEqual(classify_family('Non Farm Payrolls'), 'nfp')
        self.assertEqual(classify_family('Inflation Rate YoY'), 'cpi')
        self.assertEqual(classify_family('FOMC Meeting Minutes'), 'fomc_minutes')
        self.assertEqual(classify_family('Core PCE Price Index MoM'), 'pce')
        self.assertIsNone(classify_family('MBA Mortgage Applications'))

    def test_parse_stamp_accepts_iso_and_unix(self):
        self.assertEqual(parse_stamp('2024-12-11T13:30:00Z'), ts('2024-12-11 13:30'))
        self.assertEqual(parse_stamp(1733923800), 1733923800)


if __name__ == '__main__':
    unittest.main()
