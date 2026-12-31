"""Causal economic-news blackout for gold and USD high-impact releases.

Uses scheduled release times only. Live mode prefers a free calendar feed,
then a local cache, then the committed historical CSV, then a fail-safe
window around the usual 08:30 and 14:00 America/New_York slots.
"""
from __future__ import annotations

import csv
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')
ROOT = Path(__file__).resolve().parent
DEFAULT_CALENDAR = ROOT / 'data' / 'usd_gold_events.csv'
DEFAULT_PRE_MINUTES = 30
DEFAULT_POST_MINUTES = 15
CACHE_MAX_AGE = 6 * 3600
FF_URL = 'https://nfs.faireconomy.media/ff_calendar_thisweek.json'
TV_URL = 'https://economic-calendar.tradingview.com/events'
FAILSAFE_NOTE = (
    'Calendar unavailable. Blocking new gold entries during weekday '
    '08:00-09:15 and 13:30-15:00 America/New_York, the usual CPI/NFP/PCE/GDP '
    'and FOMC windows.'
)

FAMILY_KEYWORDS = (
    ('nfp', ('non farm payroll', 'nonfarm payroll', 'employment situation', 'nfp')),
    ('cpi', ('cpi', 'inflation rate', 'consumer price')),
    ('ppi', ('ppi', 'producer price')),
    ('pce', ('pce', 'personal income', 'personal spending', 'core pce')),
    ('gdp', ('gdp',)),
    ('fomc_minutes', ('fomc minutes', 'fomc meeting minutes')),
    ('fomc_press', ('fomc press', 'powell press', 'fed chair press')),
    ('fomc', ('fomc', 'interest rate decision', 'fed interest rate', 'federal funds')),
    ('fed_chair', ('powell', 'fed chair', 'fomc chair', 'chairman warsh', 'chair powell')),
)


def utc_datetime(stamp):
    return datetime.fromtimestamp(int(stamp), timezone.utc)


def parse_stamp(value):
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    if text.isdigit():
        return int(text)
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    return int(datetime.fromisoformat(text).timestamp())


def classify_family(title):
    text = (title or '').strip().lower()
    for family, keys in FAMILY_KEYWORDS:
        if any(key in text for key in keys):
            return family
    return None


def load_csv(path=None):
    path = Path(path or DEFAULT_CALENDAR)
    events = []
    if not path.exists():
        return events
    with path.open(newline='', encoding='utf-8') as handle:
        for row in csv.DictReader(handle):
            stamp = parse_stamp(row.get('unix') or row.get('time_utc'))
            events.append(dict(
                time=stamp, name=row.get('name') or row.get('family'),
                family=row.get('family') or classify_family(row.get('name')),
                impact=row.get('impact') or 'high', currency=row.get('currency') or 'USD',
                source=row.get('source') or str(path),
            ))
    events.sort(key=lambda item: item['time'])
    return events


def _http_json(url, headers=None, timeout=12):
    request = Request(url, headers=headers or {'User-Agent': 'Aurum news calendar'})
    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode('utf-8'))


def fetch_forex_factory():
    payload = _http_json(FF_URL)
    events = []
    for row in payload if isinstance(payload, list) else []:
        if str(row.get('country') or '').upper() != 'USD':
            continue
        if str(row.get('impact') or '').lower() != 'high':
            continue
        family = classify_family(row.get('title'))
        if not family:
            continue
        events.append(dict(
            time=parse_stamp(row.get('date')), name=row.get('title'), family=family,
            impact='high', currency='USD', source='Forex Factory this-week JSON',
        ))
    return events


def fetch_tradingview(now=None, days=10):
    now = datetime.now(timezone.utc) if now is None else utc_datetime(now) if not isinstance(now, datetime) else now
    start = (now - timedelta(days=1)).strftime('%Y-%m-%dT00:00:00.000Z')
    end = (now + timedelta(days=days)).strftime('%Y-%m-%dT23:59:59.000Z')
    url = f'{TV_URL}?from={start}&to={end}&countries=US'
    payload = _http_json(url, headers={
        'User-Agent': 'Mozilla/5.0',
        'Origin': 'https://www.tradingview.com',
        'Referer': 'https://www.tradingview.com/',
    })
    events = []
    for row in payload.get('result') or []:
        family = classify_family(row.get('title'))
        if not family:
            continue
        if row.get('importance') not in (1, '1', 'high') and family not in ('fed_chair', 'fomc', 'fomc_minutes'):
            continue
        events.append(dict(
            time=parse_stamp(row.get('date')), name=row.get('title'), family=family,
            impact='high', currency='USD', source='TradingView economic calendar',
        ))
    return events


def merge_events(*groups):
    merged = {}
    for group in groups:
        for event in group or []:
            key = (int(event['time']), event.get('family'), event.get('name'))
            merged[key] = event
    return sorted(merged.values(), key=lambda item: item['time'])


def failsafe_windows(stamp):
    """Usual high-impact windows when no calendar is available."""
    local = utc_datetime(stamp).astimezone(ET)
    if local.weekday() >= 5:
        return False
    minutes = local.hour * 60 + local.minute
    morning = 8 * 60 <= minutes <= 9 * 60 + 15
    afternoon = 13 * 60 + 30 <= minutes <= 15 * 60
    return morning or afternoon


class NewsCalendar:
    def __init__(self, events=None, cache_path=None, csv_path=None,
                 pre_minutes=DEFAULT_PRE_MINUTES, post_minutes=DEFAULT_POST_MINUTES,
                 flatten=False, tighten=False):
        self.csv_path = Path(csv_path or DEFAULT_CALENDAR)
        self.cache_path = Path(cache_path) if cache_path else None
        self.pre_minutes = int(pre_minutes)
        self.post_minutes = int(post_minutes)
        self.flatten = bool(flatten)
        self.tighten = bool(tighten)
        self.events = list(events) if events is not None else load_csv(self.csv_path)
        self.source = 'committed-csv' if events is None else 'provided'
        self.available = bool(self.events)
        self.warning = None
        self.fetched_at = None

    def _write_cache(self):
        if not self.cache_path:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(fetched_at=self.fetched_at, source=self.source, events=self.events)
        temporary = self.cache_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(payload), encoding='utf-8')
        temporary.replace(self.cache_path)

    def _read_cache(self):
        if not self.cache_path or not self.cache_path.exists():
            return None
        try:
            payload = json.loads(self.cache_path.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            return None
        return payload

    def refresh_live(self, now=None, force=False):
        now = time.time() if now is None else now
        cached = self._read_cache()
        if (not force and cached and cached.get('events')
                and now - float(cached.get('fetched_at') or 0) < CACHE_MAX_AGE):
            self.events = merge_events(load_csv(self.csv_path), cached['events'])
            self.source = 'cache:' + str(cached.get('source') or 'live')
            self.available = True
            self.warning = None
            self.fetched_at = cached.get('fetched_at')
            return self.status(now)
        live = []
        errors = []
        for name, fetcher in (('forex-factory', fetch_forex_factory),
                              ('tradingview', lambda: fetch_tradingview(now))):
            try:
                live.extend(fetcher())
            except Exception as exc:
                errors.append(f'{name}: {exc}')
        historical = load_csv(self.csv_path)
        if live:
            self.events = merge_events(historical, live)
            self.source = 'live+' + ('+'.join(sorted({e['source'] for e in live})))
            self.available = True
            self.warning = None
            self.fetched_at = now
            self._write_cache()
            return self.status(now)
        if cached and cached.get('events'):
            self.events = merge_events(historical, cached['events'])
            self.source = 'stale-cache'
            self.available = True
            self.warning = 'Live calendar fetch failed; using cached events. ' + '; '.join(errors)
            self.fetched_at = cached.get('fetched_at')
            return self.status(now)
        if historical:
            self.events = historical
            self.source = 'committed-csv'
            self.available = True
            horizon = max(event['time'] for event in historical)
            if now > horizon + 7 * 86400:
                self.available = False
                self.warning = FAILSAFE_NOTE
            else:
                self.warning = 'Live calendar fetch failed; using the committed historical calendar. ' + '; '.join(errors)
            return self.status(now)
        self.events = []
        self.source = 'failsafe'
        self.available = False
        self.warning = FAILSAFE_NOTE + (' ' + '; '.join(errors) if errors else '')
        return self.status(now)

    def covering(self, stamp):
        pre = self.pre_minutes * 60
        post = self.post_minutes * 60
        hits = [event for event in self.events if event['time'] - pre <= stamp <= event['time'] + post]
        return hits

    def in_blackout(self, stamp):
        if not self.available:
            return failsafe_windows(stamp)
        return bool(self.covering(stamp))

    def status(self, stamp=None):
        stamp = time.time() if stamp is None else stamp
        hits = self.covering(stamp) if self.available else []
        active = self.in_blackout(stamp)
        nxt = next((event for event in self.events if event['time'] >= stamp), None)
        return dict(
            active=active,
            available=self.available,
            source=self.source,
            warning=self.warning,
            failsafe=not self.available,
            flatten=self.flatten,
            tighten=self.tighten,
            pre_minutes=self.pre_minutes,
            post_minutes=self.post_minutes,
            events=[dict(name=event['name'], family=event['family'],
                         time=event['time'],
                         time_utc=utc_datetime(event['time']).strftime('%Y-%m-%dT%H:%M:%SZ'))
                    for event in hits],
            next_event=(dict(name=nxt['name'], family=nxt['family'], time=nxt['time'],
                             time_utc=utc_datetime(nxt['time']).strftime('%Y-%m-%dT%H:%M:%SZ'))
                        if nxt else None),
            message=(
                ('News blackout: ' + ', '.join(event['name'] for event in hits)) if hits
                else ('News blackout fail-safe window' if active and not self.available
                      else (self.warning or 'No high-impact USD blackout right now.'))
            ),
        )


_LIVE = None


def live_calendar(cache_path=None, **kwargs):
    global _LIVE
    if _LIVE is None:
        _LIVE = NewsCalendar(cache_path=cache_path, **kwargs)
    return _LIVE
