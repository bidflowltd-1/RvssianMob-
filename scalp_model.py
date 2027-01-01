"""Explainable online scalp model: setups, regimes, and net-edge prediction."""
from __future__ import annotations

from math import tanh

SETUPS = ('micro_breakout', 'vwap_reversion', 'momentum_burst')
REGIMES = ('trend', 'range', 'high_vol')
FEATURE_KEYS = (
    'spread_percentile', 'tick_velocity', 'realized_vol', 'imbalance',
    'slope', 'vwap_distance', 'high_distance', 'low_distance', 'hour_frac',
)


def _clip(value, limit=3.0):
    return max(-limit, min(limit, float(value)))


def feature_vector(features, side):
    hour = features['hour_utc'] / 23.0
    signed = float(side)
    return [
        1.0,
        _clip(features['spread_percentile']),
        _clip(features['tick_velocity'] / 20.0),
        _clip(features['realized_vol'] * 1000.0),
        _clip(features['imbalance'] * signed),
        _clip(features['slope'] * signed * 100.0),
        _clip(features['vwap_distance'] * signed * 100.0),
        _clip(features['high_distance'] * 100.0),
        _clip(features['low_distance'] * 100.0),
        hour,
    ]


def classify_regime(features):
    vol = features['realized_vol']
    slope = abs(features['slope'])
    intensity = features['tick_intensity']
    if vol > 0 and intensity >= 12 and vol * 1000.0 >= 0.35:
        return 'high_vol'
    path = features['high_distance'] + features['low_distance']
    efficiency = abs(features['vwap_distance']) / path if path > 0 else 0.0
    if slope > 0 and efficiency >= 0.35 and abs(features['imbalance']) >= 0.15:
        return 'trend'
    return 'range'


def detect_setups(features, mode):
    """Pre-declared causal setups. Each item is (name, side, reason)."""
    found = []
    spread = max(features['spread'], 1e-12)
    mid = features['mid']
    near_high = features['high_distance'] * mid <= spread * 1.5
    near_low = features['low_distance'] * mid <= spread * 1.5
    if near_high and features['imbalance'] > 0.12 and features['slope'] > 0:
        found.append(('micro_breakout', 1, 'Mid is at the recent high with upward tick imbalance.'))
    if near_low and features['imbalance'] < -0.12 and features['slope'] < 0:
        found.append(('micro_breakout', -1, 'Mid is at the recent low with downward tick imbalance.'))
    vwap_gap = features['vwap_distance'] * mid
    if vwap_gap > max(spread * 2.0, mid * 1e-5) and features['imbalance'] < 0:
        found.append(('vwap_reversion', -1, 'Price is stretched above session VWAP and ticks are fading.'))
    if vwap_gap < -max(spread * 2.0, mid * 1e-5) and features['imbalance'] > 0:
        found.append(('vwap_reversion', 1, 'Price is stretched below session VWAP and ticks are recovering.'))
    burst = 8.0 if mode == 'instant_scalp' else 5.0
    if features['tick_velocity'] >= burst and features['imbalance'] > 0.20 and features['slope'] > 0:
        found.append(('momentum_burst', 1, 'Tick velocity and imbalance show an upward momentum burst.'))
    if features['tick_velocity'] >= burst and features['imbalance'] < -0.20 and features['slope'] < 0:
        found.append(('momentum_burst', -1, 'Tick velocity and imbalance show a downward momentum burst.'))
    return found


REGIME_WEIGHTS = {
    'trend': {'micro_breakout': 1.15, 'vwap_reversion': 0.70, 'momentum_burst': 1.20},
    'range': {'micro_breakout': 0.75, 'vwap_reversion': 1.20, 'momentum_burst': 0.80},
    'high_vol': {'micro_breakout': 0.90, 'vwap_reversion': 0.85, 'momentum_burst': 1.05},
}


class OnlineEdgeModel:
    """Regularised online linear model of expected net price move after costs."""

    def __init__(self, lr=0.05, l2=0.01, decay=0.995):
        self.lr = float(lr)
        self.l2 = float(l2)
        self.decay = float(decay)
        self.weights = {setup: {regime: [0.0] * 10 for regime in REGIMES} for setup in SETUPS}
        self.updates = 0

    def predict(self, setup, regime, vector):
        weights = self.weights[setup][regime]
        raw = sum(w * x for w, x in zip(weights, vector))
        return tanh(raw)

    def update(self, setup, regime, vector, net_move):
        weights = self.weights[setup][regime]
        pred = self.predict(setup, regime, vector)
        target = tanh(float(net_move))
        error = target - pred
        for i, value in enumerate(vector):
            weights[i] = self.decay * weights[i] + self.lr * error * value - self.l2 * weights[i]
        self.updates += 1
        return pred

    def snapshot(self):
        return dict(updates=self.updates, weights=self.weights)


def choose_setup(features, mode, model, cost_price, margin):
    """Pick the setup with the highest predicted net edge after costs."""
    found = detect_setups(features, mode)
    regime = classify_regime(features)
    if not found:
        return None, dict(regime=regime, reason='No pre-declared scalp setup is active.')
    candidates = []
    for setup, side, reason in found:
        vector = feature_vector(features, side)
        raw = model.predict(setup, regime, vector)
        # Convert the bounded score into a price-move estimate using recent range.
        scale = max(features['spread'] * 6.0, features['realized_vol'] * features['mid'] * 8.0, features['spread'])
        model_move = raw * scale * REGIME_WEIGHTS[regime][setup]
        # Frozen prior: a confirmed setup is allowed to cover cost until the online
        # model has closed-trade evidence. The prior is not retuned on OOS windows.
        prior_move = cost_price + features['spread']
        blend = 1.0 / (1.0 + model.updates / 20.0)
        predicted_move = blend * prior_move + (1.0 - blend) * model_move
        predicted_net = predicted_move - cost_price
        candidates.append(dict(
            setup=setup, side=side, reason=reason, regime=regime, vector=vector,
            predicted_move=predicted_move, predicted_net=predicted_net, cost=cost_price,
        ))
    if not candidates:
        return None, dict(regime=regime, reason='No pre-declared scalp setup is active.')
    best = max(candidates, key=lambda row: row['predicted_net'])
    if best['predicted_net'] + 1e-15 < margin:
        return None, dict(
            regime=regime,
            reason=(f"Predicted net {best['predicted_net']:.6f} is below cost margin {margin:.6f} "
                    f"for {best['setup']}."),
            best=best,
        )
    best['reason'] = (
        f"{best['reason']} Regime {regime}. Predicted net {best['predicted_net']:.6f} "
        f"covers cost {cost_price:.6f} with margin {margin:.6f}."
    )
    return best, dict(regime=regime, reason=best['reason'], best=best)
