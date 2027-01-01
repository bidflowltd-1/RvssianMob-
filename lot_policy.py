"""Fixed-lot sizing and owner-set dollar loss limits.

Default live sizing is a fixed 0.01 lot on Main, Scalp and Instant. Percent-risk
sizing and the older balance-based gates stay available when the owner turns
them back on. Dollar limits default to unset, which means unlimited.
"""
from __future__ import annotations

from math import floor, isfinite

DEFAULT_FIXED_LOT = 0.01
DEFAULT_BATCH_SIZE = 4
SIZING_MODES = ('fixed', 'percent')


def unset_limit(value):
    return value is None or value == '' or value is False


def parse_optional_usd(value, name):
    if unset_limit(value):
        return None
    if type(value) not in (int, float) or isinstance(value, bool) or not isfinite(value) or value <= 0:
        raise ValueError(f'{name} must be a positive dollar amount, or left empty for unlimited.')
    return float(value)


def fixed_volume(fixed_lot, volume_min, volume_step, volume_max, max_lots=None):
    lot = float(fixed_lot if fixed_lot is not None else DEFAULT_FIXED_LOT)
    minimum = float(volume_min)
    step = float(volume_step)
    ceiling = float(volume_max)
    if max_lots is not None:
        ceiling = min(ceiling, float(max_lots))
    if not all(isfinite(v) and v > 0 for v in (lot, minimum, step, ceiling)):
        raise RuntimeError('Invalid fixed lot or broker volume limits.')
    if lot + 1e-12 < minimum:
        lot = minimum
    stepped = minimum + floor((lot - minimum) / step + 1e-9) * step
    volume = round(min(stepped, ceiling), 8)
    if volume + 1e-12 < minimum:
        raise RuntimeError('Fixed lot is below the broker minimum after rounding.')
    return volume


def dollar_block(day_loss, batch_loss, max_loss_per_day_usd=None, max_loss_per_batch_usd=None,
                 next_trade_loss=0.0):
    """Return a skip reason when an owner-set dollar limit would be exceeded."""
    day_limit = None if unset_limit(max_loss_per_day_usd) else float(max_loss_per_day_usd)
    batch_limit = None if unset_limit(max_loss_per_batch_usd) else float(max_loss_per_batch_usd)
    projected_day = float(day_loss) + max(0.0, float(next_trade_loss))
    projected_batch = float(batch_loss) + max(0.0, float(next_trade_loss))
    if day_limit is not None and projected_day > day_limit + 1e-12:
        return (f'Owner daily loss limit ${day_limit:.2f} would be exceeded '
                f'(projected ${projected_day:.2f}).')
    if batch_limit is not None and projected_batch > batch_limit + 1e-12:
        return (f'Owner batch loss limit ${batch_limit:.2f} would be exceeded '
                f'(projected ${projected_batch:.2f}).')
    return None


def batch_index(trade_count, batch_size=DEFAULT_BATCH_SIZE):
    size = int(batch_size or DEFAULT_BATCH_SIZE)
    if size < 1:
        size = DEFAULT_BATCH_SIZE
    return int(trade_count) // size + 1, int(trade_count) % size + 1, size
