"""Walk-forward evaluation of news blackout, exit variants and the regime brain.

All overlays are causal. Exit-variant selection uses the first training window
only. Regime gating is scored out of sample and stays in shadow unless it
beats the unfiltered gold breakout baseline without a material drawdown rise.
"""
from __future__ import annotations

from analyzer import LOOKBACK, M15
from breakout_exits import EXIT_VARIANTS, apply_bar, new_state, variant_config
from news_calendar import NewsCalendar
from outcome_model import MAX_HOLD
from regime_brain import MacroStore, NetReturnModel, allow_trade, feature_vector
from walk_forward import (DEFAULT_ACCOUNT, Book, adverse_slippage, close_timeout,
                          closed_typicals, live_plan, mark_price, strategy_plan,
                          summarize_trades, try_enter, update_position,
                          verdict_for, window_breakdown, window_for)

TRAIN_SELECT_END_FALLBACK = None
MATERIAL_DD_R = 2.0


def _calendar():
    return NewsCalendar()


def _entry_blocked(calendar, stamp, enabled):
    return bool(enabled and calendar and calendar.in_blackout(stamp))


def _open_with_exits(book, prepared, index, strategy, plan, window, costs, account, variant):
    position = try_enter(book, prepared, index, strategy, plan, window, costs, account)
    if not position:
        return None
    position['exit_state'] = new_state(position['entry'], position['stop'], position['target'],
                                       position['side'], position['atr'], position['volume'], variant)
    position['exit_variant'] = variant
    position['partial_cash'] = 0.0
    position['partial_r'] = 0.0
    return position


def _apply_partial(book, position, action, exit_time, exit_index, costs):
    symbol = position['symbol']
    volume = action['volume']
    fraction = volume / position['volume']
    side = position['side']
    fill = action['price']
    from walk_forward import cash_pnl, commission_cost, swap_cost
    net = cash_pnl(symbol, side, position['entry'], fill, volume, costs)
    commission = commission_cost(symbol, volume, costs) * 0.5  # exit side; entry charged at final close
    swap = swap_cost(symbol, side, volume, position['entry_time'], exit_time, costs)
    net -= commission + swap
    risk_cash = position['risk_cash'] or 1e-12
    position['partial_cash'] += net
    position['partial_r'] += net / risk_cash
    position['volume_remaining'] = position.get('volume_remaining', position['volume']) - volume
    position['reserved'] *= max(0.0, position['volume_remaining'] / position['volume'])
    book.balance += net
    book.day_realized += net
    book.equity = book.balance
    return dict(symbol=symbol, strategy=position['strategy'], side=side, volume=volume,
                entry=position['entry'], exit=fill, reason='partial',
                entry_time=position['entry_time'], exit_time=exit_time,
                entry_index=position['entry_index'], exit_index=exit_index,
                window=position['window'], net_cash=net, net_r=net / risk_cash,
                costs=commission + swap, risk_cash=risk_cash * fraction,
                gross_cash=net + commission + swap)


def update_managed_position(book, prepared, index, costs, variant, calendar=None, flatten=False):
    symbol = prepared['symbol']
    position = book.positions.get(symbol)
    if not position:
        return None
    candles = prepared['candles']
    bar = candles[index]
    if index < position['entry_index']:
        return None
    typical_atr, typical_spread = closed_typicals(candles, index)
    slip, _ = adverse_slippage(symbol, position['atr'], bar.spread, costs, typical_atr, typical_spread)
    if flatten and calendar and calendar.in_blackout(bar.time):
        price, reason = close_timeout(position, bar, slip)
        return _finalize(book, position, price, 'news_flatten', bar.time + M15, index, slip, costs)
    if variant == 'baseline' or not position.get('exit_state'):
        return update_position(book, prepared, index, costs)
    config = variant_config(variant)
    state, actions = apply_bar(position['exit_state'], bar, config, slip)
    position['exit_state'] = state
    position['stop'] = state['stop']
    closed = None
    for action in actions:
        if action['type'] == 'partial' and position.get('volume_remaining', position['volume']) > action['volume']:
            _apply_partial(book, position, action, bar.time + M15, index, costs)
            position['volume'] = position['volume_remaining']
        elif action['type'] == 'close':
            closed = _finalize(book, position, action['price'], action['reason'],
                               bar.time + M15, index, slip if action['reason'] == 'stop' else 0.0, costs)
    if closed:
        return closed
    held = index - position['entry_index'] + 1
    if held >= MAX_HOLD and symbol in book.positions:
        price, reason = close_timeout(position, bar, slip)
        position['spread_cost'] += (bar.spread / 2.0) * position['volume'] * costs['contract_size'][symbol]
        return _finalize(book, position, price, reason, bar.time + M15, index, slip, costs)
    return None


def _finalize(book, position, price, reason, exit_time, exit_index, slip, costs):
    remaining = position.get('volume_remaining', position['volume'])
    original = position.get('original_volume', position['volume'] + position.get('closed_partial', 0.0))
    position['original_volume'] = original
    position['volume'] = remaining
    trade = book.close_position(position['symbol'], price, reason, exit_time, exit_index, slip)
    trade['net_cash'] += position.get('partial_cash', 0.0)
    trade['net_r'] = trade['net_cash'] / (trade['risk_cash'] or 1e-12)
    trade['partial_cash'] = position.get('partial_cash', 0.0)
    trade['exit_variant'] = position.get('exit_variant', 'baseline')
    # close_position already added remaining-leg net to balance; partial cash was
    # booked earlier, so only the trade record needs the combined total.
    return trade


def _plan_for(prepared, index, qualified, account):
    if qualified:
        return live_plan(prepared, index, account.get('include_retests', False), account)
    row = prepared['strategies']['Range breakout'].get(index)
    if row and row['setup'].get('direction') in (-1, 1) and row.get('aligned'):
        plan = dict(row['setup'])
        plan['side'] = 'BUY' if plan['direction'] == 1 else 'SELL'
        plan['time'] = row['time']
        return 'Range breakout', plan
    return None, None


def run_gold_book(prepared, windows, costs, account, *, qualified=False, news=False,
                  flatten=False, exit_variant='baseline', regime='off',
                  score='test', model_holder=None):
    """Replay gold range breakout. score='train' uses the first train window."""
    calendar = _calendar() if news or flatten else None
    book = Book(account, costs, account_wide=False)
    candles = prepared['candles']
    hourly = prepared.get('H1')
    four = prepared.get('H4')
    macro = MacroStore()
    model = (model_holder or {}).get('model') or NetReturnModel()
    train_rows = (model_holder or {}).setdefault('rows', [])
    predictions = []
    train_end = windows[0]['train_end'] if windows else None
    fitted_until = None
    for index in range(LOOKBACK, len(candles) - 1):
        update_managed_position(book, prepared, index, costs, exit_variant, calendar, flatten)
        decision_time = candles[index].time + M15
        window = window_for(decision_time, windows)
        in_train = train_end is not None and decision_time < train_end
        name, plan = _plan_for(prepared, index, qualified, account)
        features = regime_label = prediction = None
        if plan:
            features, regime_label = feature_vector(candles, index, hourly, four, macro, plan['direction'])
            _refit(model, train_rows, decision_time)
            prediction = model.predict(features)
            predictions.append(dict(time=decision_time, prediction=prediction, regime=regime_label['label'],
                                    trained=model.trained))
            _remember_label(train_rows, prepared, index, plan, features, costs, account, exit_variant)
        if score == 'train' and not in_train:
            continue
        if score == 'test' and window is None:
            continue
        if 'XAUUSDm' in book.positions or not plan:
            continue
        if regime == 'gate' and not allow_trade(prediction, shadow=False):
            book.blocked['regime'] += 1
            continue
        if _entry_blocked(calendar, candles[index + 1].time, news):
            book.blocked['news'] += 1
            continue
        opened = _open_with_exits(book, prepared, index, name, plan, window or dict(label='train'),
                                  costs, account, exit_variant)
        if opened:
            opened['original_volume'] = opened['volume']
            opened['volume_remaining'] = opened['volume']
            opened['regime'] = regime_label['label']
            opened['model_prediction'] = prediction
    if candles and 'XAUUSDm' in book.positions:
        last = len(candles) - 1
        typical_atr, typical_spread = closed_typicals(candles, last)
        slip, _ = adverse_slippage('XAUUSDm', book.positions['XAUUSDm']['atr'], candles[last].spread,
                                   costs, typical_atr, typical_spread)
        price, reason = close_timeout(book.positions['XAUUSDm'], candles[last], slip)
        _finalize(book, book.positions['XAUUSDm'], price, 'end', candles[last].time + M15, last, slip, costs)
    trades = book.trades
    if score == 'test':
        trades = [trade for trade in trades if trade.get('window') and trade['window'] != 'train']
    summary = summarize_trades(trades, account['equity'])
    verdict, reason = verdict_for(summary)
    return dict(trades=trades, summary=summary, blocked=dict(book.blocked),
                windows=window_breakdown(trades, windows, account['equity']) if score == 'test' else [],
                verdict=verdict, verdict_reason=reason, predictions=predictions[-20:],
                model=model.snapshot(), regime=regime, exit_variant=exit_variant,
                news=news, qualified=qualified)


def _remember_label(rows, prepared, index, plan, features, costs, account, exit_variant):
    """Record a training label only after the baseline outcome candle has closed."""
    from outcome_model import trade_outcome
    outcome = trade_outcome(prepared['candles'], index, plan, len(prepared['candles']))
    if not outcome:
        return
    exit_time = prepared['candles'][outcome['exit_index']].time + M15
    rows.append(dict(exit_time=exit_time, features=features, net_r=outcome['net_r'],
                     decision=prepared['candles'][index].time + M15))


def _refit(model, rows, now):
    matured = [(row['features'], row['net_r']) for row in rows if row['exit_time'] <= now]
    model.fit(matured)


def select_exit_variant(prepared, windows, costs, account):
    """Choose among the pre-declared grid using the first training window only."""
    scores = []
    for name in EXIT_VARIANTS:
        result = run_gold_book(prepared, windows, costs, account, qualified=False,
                               exit_variant=name, score='train', regime='off')
        scores.append(dict(variant=name, trades=result['summary']['trades'],
                           net_r=result['summary']['net_r'],
                           expectancy_r=result['summary']['expectancy_r'],
                           max_drawdown_r=result['summary']['max_drawdown_r'],
                           profit_factor=result['summary']['profit_factor']))
    ranked = sorted(scores, key=lambda row: (
        -(row['net_r'] or -1e9),
        row['max_drawdown_r'] if row['max_drawdown_r'] is not None else 1e9,
        row['variant'],
    ))
    chosen = ranked[0]['variant'] if ranked and ranked[0]['trades'] else 'baseline'
    return chosen, scores


def _pack(result):
    return {k: v for k, v in result.items() if k != 'trades'} | {
        'trade_count': len(result['trades']),
        'trades': result['trades'],
    }


def compare_upgrades(prepared_markets, windows, costs, account):
    gold = prepared_markets['XAUUSDm']
    chosen, train_scores = select_exit_variant(gold, windows, costs, account)
    books = {}
    books['a_unfiltered'] = run_gold_book(gold, windows, costs, account, qualified=False)
    books['b_live_gates'] = run_gold_book(gold, windows, costs, account, qualified=True)
    books['c_news'] = run_gold_book(gold, windows, costs, account, qualified=False, news=True)
    books['c_live_news'] = run_gold_book(gold, windows, costs, account, qualified=True, news=True)
    books['d_best_exit'] = run_gold_book(gold, windows, costs, account, qualified=False,
                                         exit_variant=chosen)
    # Score every exit variant out of sample to expose overfitting.
    exit_oos = {}
    for name in EXIT_VARIANTS:
        exit_oos[name] = run_gold_book(gold, windows, costs, account, qualified=False,
                                       exit_variant=name)
    books['e_regime_gate'] = run_gold_book(gold, windows, costs, account, qualified=False,
                                           regime='gate')
    books['e_regime_shadow'] = run_gold_book(gold, windows, costs, account, qualified=False,
                                             regime='shadow')
    books['f_combined'] = run_gold_book(gold, windows, costs, account, qualified=False,
                                        news=True, exit_variant=chosen, regime='gate')
    baseline = books['a_unfiltered']['summary']
    regime = books['e_regime_gate']['summary']
    regime_beats = (
        (regime['expectancy_r'] or -1e9) > (baseline['expectancy_r'] or 0)
        and (regime['net_r'] or -1e9) > (baseline['net_r'] or 0)
        and (regime['max_drawdown_r'] or 1e9) <= (baseline['max_drawdown_r'] or 0) + MATERIAL_DD_R
        and (regime['trades'] or 0) >= 30
    )
    news_summary = books['c_news']['summary']
    news_on = (
        (news_summary['net_r'] or -1e9) > (baseline['net_r'] or 0)
        and (news_summary['max_drawdown_r'] or 1e9) <= (baseline['max_drawdown_r'] or 0) + MATERIAL_DD_R
    )
    exit_summary = books['d_best_exit']['summary']
    exit_on = (
        chosen != 'baseline'
        and (exit_summary['net_r'] or -1e9) > (baseline['net_r'] or 0)
        and (exit_summary['max_drawdown_r'] or 1e9) <= (baseline['max_drawdown_r'] or 0) + MATERIAL_DD_R
    )
    defaults = dict(
        news_blackout=bool(news_on),
        exit_variant=chosen if exit_on else 'baseline',
        regime_mode='gate' if regime_beats else 'shadow',
        news_reason='OOS net R improved without a material drawdown increase.' if news_on
        else 'News blackout did not improve OOS net R without a material drawdown increase.',
        exit_reason=('Train-selected variant also improved OOS net R without a material drawdown increase.'
                     if exit_on else
                     'Train-selected exits did not improve OOS results enough to enable by default.'),
        regime_reason=('Regime gate beat the unfiltered baseline OOS.' if regime_beats
                       else 'Regime brain stays in shadow mode because it did not beat the unfiltered baseline OOS.'),
    )
    return dict(
        chosen_exit=chosen,
        train_exit_scores=train_scores,
        exit_oos={name: _pack(item) for name, item in exit_oos.items()},
        books={name: _pack(item) for name, item in books.items()},
        defaults=defaults,
        material_dd_r=MATERIAL_DD_R,
    )


def render_upgrade_markdown(report):
    lines = ['## Upgrade comparison, gold range breakout', '',
             'All rows use the same Exness windows and costs. Unfiltered rows ignore the live model and pattern gates.',
             '',
             '| Book | Trades | Net R | Net USD | PF | Max DD R | Expectancy R | Bootstrap 95% | Cost share | Verdict |',
             '|---|---:|---:|---:|---:|---:|---:|---|---:|---|']
    labels = [
        ('a_unfiltered', '(a) Unfiltered baseline'),
        ('b_live_gates', '(b) Current live gates'),
        ('c_news', '(c) Unfiltered + news blackout'),
        ('c_live_news', '(c2) Live gates + news blackout'),
        ('d_best_exit', '(d) Unfiltered + train-selected exits'),
        ('e_regime_gate', '(e) Unfiltered + regime gate'),
        ('f_combined', '(f) News + exits + regime gate'),
    ]
    books = report['books']
    for key, label in labels:
        item = books[key]
        summary = item['summary']
        interval = summary['bootstrap_expectancy_r']
        lines.append('| {label} | {trades} | {net_r} | {net_cash} | {pf} | {dd} | {exp} | {low} to {high} | {cost} | {verdict} |'.format(
            label=label, trades=summary['trades'], net_r=_fmt(summary['net_r']),
            net_cash=_fmt(summary['net_cash']), pf=_fmt(summary['profit_factor']),
            dd=_fmt(summary['max_drawdown_r']), exp=_fmt(summary['expectancy_r']),
            low=_fmt(interval.get('low')), high=_fmt(interval.get('high')),
            cost=_fmt(summary['cost_share']), verdict=item['verdict']))
    lines += ['', '### Train-window exit selection', '',
              '| Variant | Trades | Net R | Expectancy R | PF | Max DD R |',
              '|---|---:|---:|---:|---:|---:|']
    for row in report['train_exit_scores']:
        lines.append(f"| {row['variant']} | {row['trades']} | {_fmt(row['net_r'])} | {_fmt(row['expectancy_r'])} | {_fmt(row['profit_factor'])} | {_fmt(row['max_drawdown_r'])} |")
    lines += ['', f"Train-selected variant: `{report['chosen_exit']}`", '',
              '### Out-of-sample exit variants', '',
              '| Variant | Trades | Net R | Net USD | PF | Max DD R | Expectancy R | Bootstrap low |',
              '|---|---:|---:|---:|---:|---:|---:|---:|']
    for name, item in report['exit_oos'].items():
        summary = item['summary']
        lines.append(f"| {name} | {summary['trades']} | {_fmt(summary['net_r'])} | {_fmt(summary['net_cash'])} | {_fmt(summary['profit_factor'])} | {_fmt(summary['max_drawdown_r'])} | {_fmt(summary['expectancy_r'])} | {_fmt(summary['bootstrap_expectancy_r'].get('low'))} |")
    lines += ['', '### Defaults chosen from OOS results', '']
    defaults = report['defaults']
    lines.append(f"- News blackout default: `{defaults['news_blackout']}` — {defaults['news_reason']}")
    lines.append(f"- Exit variant default: `{defaults['exit_variant']}` — {defaults['exit_reason']}")
    lines.append(f"- Regime brain default: `{defaults['regime_mode']}` — {defaults['regime_reason']}")
    lines.append('')
    lines.append('### Per-window net R')
    lines.append('')
    header = '| Window | ' + ' | '.join(label for _, label in labels) + ' |'
    lines.append(header)
    lines.append('|---|' + '---:|' * len(labels))
    windows = books['a_unfiltered']['windows']
    for i, row in enumerate(windows):
        cells = [row['window']]
        for key, _ in labels:
            cells.append(_fmt(books[key]['windows'][i]['net_r'] if i < len(books[key]['windows']) else None))
        lines.append('| ' + ' | '.join(cells) + ' |')
    lines.append('')
    return '\n'.join(lines)


def _fmt(value):
    if value is None:
        return '—'
    if isinstance(value, float):
        return f'{value:.4f}'
    return str(value)
