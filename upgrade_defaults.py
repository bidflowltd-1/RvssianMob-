"""Live defaults for the news, exit and regime upgrades.

These flags are set from the frozen walk-forward comparison. Pieces that do
not improve out-of-sample net R without a material drawdown increase stay
off or in shadow mode.
"""

# Frozen from the Dec 2024–Nov 2026 walk-forward comparison. News blackout
# improved unfiltered gold OOS net R and lowered max drawdown. Exits and the
# regime gate did not beat the unfiltered baseline, so they stay off/shadow.
NEWS_BLACKOUT_ENABLED = True
NEWS_PRE_MINUTES = 30
NEWS_POST_MINUTES = 15
NEWS_FLATTEN = False
NEWS_TIGHTEN = False

EXIT_VARIANT = 'baseline'
EXIT_MANAGEMENT_ENABLED = False

REGIME_MODE = 'shadow'  # 'shadow' logs predictions; 'gate' can skip entries
REGIME_GATE_THRESHOLD = 0.0
