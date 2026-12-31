"""Immutable strategy revisions and a persisted activation history."""
from __future__ import annotations
import json
import os
import time
from pathlib import Path

DEFAULT_RULES = {
    'event_mode': 'BOS and CHoCH',
    'min_confidence': 0.58,
    'stop_atr': 2.0,
    'target_r': 1.5,
    'max_spread_atr': 0.10,
}
PATTERN_SETUPS = ('Range breakout', 'Liquidity sweep', 'Breakout retest')
PATTERN_SYMBOLS = ('XAUUSDm', 'BTCUSDm')
# Default live book: gold range breakout only. Other setups stay in code and
# can be re-enabled per symbol in a saved strategy revision.
DEFAULT_ENABLED_SETUPS = {
    'XAUUSDm': ['Range breakout'],
    'BTCUSDm': [],
}


def enabled_setups_for(rules, symbol):
    """Return the setups this revision may trade on one symbol."""
    rules = rules or {}
    configured = rules.get('enabled_setups')
    table = configured if isinstance(configured, dict) else DEFAULT_ENABLED_SETUPS
    names = [name for name in table.get(symbol, []) if name in PATTERN_SETUPS]
    if not rules.get('include_retests'):
        names = [name for name in names if name != 'Breakout retest']
    symbols = rules.get('symbols')
    if isinstance(symbols, list) and symbol not in symbols:
        return []
    return names

class StrategyBook:
    def __init__(self, path: Path, name='Gold structure'):
        self.path = path
        if path.exists():
            data = json.loads(path.read_text(encoding='utf8'))
            self.revisions = data['revisions']
            self.history = data.get('history', [data['active_id']])
            self.active_id = data['active_id']
            ids = {revision['id'] for revision in self.revisions}
            if not ids or self.active_id not in ids or not self.history or self.history[-1] != self.active_id:
                raise ValueError('Saved strategy history is invalid.')
        else:
            self.revisions = [dict(id=1, name=name, created_at=int(time.time()), rules=DEFAULT_RULES.copy())]
            self.active_id = 1
            self.history = [1]
            self._write(self.revisions, self.history)

    def _write(self, revisions, history):
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps({'active_id': history[-1], 'history': history,
                                         'revisions': revisions}, indent=2), encoding='utf8')
        os.replace(temporary, self.path)

    def active(self):
        return next(r for r in self.revisions if r['id'] == self.active_id)

    def snapshot(self):
        return {'active_id': self.active_id, 'revisions': self.revisions,
                'can_rollback': len(self.history) > 1}

    def create(self, name, rules):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
            raise ValueError('Give the strategy a name of 1 to 60 characters.')
        if (not isinstance(rules, dict) or not set(DEFAULT_RULES)<=set(rules)
                or set(rules)-set(DEFAULT_RULES)-{'engine','symbols','include_retests','motif_guards','enabled_setups'}):
            raise ValueError('Supply every supported strategy rule.')
        enabled = rules.get('enabled_setups')
        if enabled is not None:
            if (not isinstance(enabled, dict) or rules.get('engine') != 'patterns'
                    or any(market not in PATTERN_SYMBOLS for market in enabled)):
                raise ValueError('Enabled setups require a pattern strategy and known markets.')
            for market, names in enabled.items():
                if (not isinstance(names, list) or len(set(names)) != len(names)
                        or any(name not in PATTERN_SETUPS for name in names)):
                    raise ValueError('Select supported setups for each market.')
                if 'Breakout retest' in names and not rules.get('include_retests'):
                    raise ValueError('Breakout retests must be enabled before they can be selected.')
        guards = rules.get('motif_guards', {})
        if not isinstance(guards, dict) or (guards and rules.get('engine') != 'patterns'):
            raise ValueError('Chart filters require pattern execution.')
        for market, guard in guards.items():
            if (market not in ('BTCUSDm', 'XAUUSDm') or not isinstance(guard, dict)
                    or guard.get('side') not in ('BUY', 'SELL')
                    or not isinstance(guard.get('motif'), str) or len(guard['motif']) != 3
                    or any(letter not in 'UND' for letter in guard['motif'])):
                raise ValueError('Invalid chart filter.')
        if 'include_retests' in rules and (type(rules['include_retests']) is not bool or
                                          rules.get('engine') != 'patterns'):
            raise ValueError('Retest entries require a pattern strategy and a boolean selection.')
        if rules.get('engine','h1') not in ('h1','patterns'):
            raise ValueError('Choose H1 or pattern execution.')
        if 'symbols' in rules and (not isinstance(rules['symbols'],list) or not rules['symbols']
                or any(s not in ('XAUUSDm','BTCUSDm') for s in rules['symbols'])
                or len(set(rules['symbols']))!=len(rules['symbols'])):
            raise ValueError('Select gold, Bitcoin, or both.')
        if rules['event_mode'] not in ('BOS and CHoCH', 'BOS only'):
            raise ValueError('Choose a supported structure event mode.')
        for key, minimum, maximum in (('min_confidence', .55, .8), ('stop_atr', 1, 4),
                                       ('target_r', .5, 5), ('max_spread_atr', .02, .3)):
            value = rules[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not minimum <= value <= maximum:
                raise ValueError(f'{key} must be between {minimum} and {maximum}.')
        revision = dict(id=max(r['id'] for r in self.revisions) + 1, name=name.strip(),
                        created_at=int(time.time()), rules=dict(rules))
        revisions = self.revisions + [revision]
        history = self.history + [revision['id']]
        self._write(revisions, history)
        self.revisions, self.history, self.active_id = revisions, history, revision['id']
        return revision

    def activate(self, revision_id):
        if isinstance(revision_id, bool) or not isinstance(revision_id, int):
            raise ValueError('Choose a saved strategy revision.')
        revision = next((r for r in self.revisions if r['id'] == revision_id), None)
        if revision is None:
            raise ValueError('Strategy revision was not found.')
        if revision_id != self.active_id:
            history = self.history + [revision_id]
            self._write(self.revisions, history)
            self.history, self.active_id = history, revision_id
        return revision

    def rollback(self):
        if len(self.history) < 2:
            raise ValueError('No previous strategy activation is available.')
        history = self.history[:-1]
        self._write(self.revisions, history)
        self.history, self.active_id = history, history[-1]
        return self.active()
