"""
Chart Patterns
==============

Multi-candle formations: double top, double bottom, head and
shoulders, inverse head and shoulders.

Separate from patterns/
-----------------------

patterns/ holds the 37 candlestick and bar patterns. Those are
shapes inside one to three candles: a hammer is one candle whose
lower wick is twice its body. They are untouched by this package.

A chart pattern is a different object entirely. A head and shoulders
spans tens of candles and is defined by where price travelled, not
how any bar was drawn. It needs pivots, geometry, a neckline and a
breakout. None of that machinery existed before, and none of it is
imported from patterns/.

    MARKET DATA
      -> charts.pivots      confirmed swings with prominence
      -> charts.reversal    formations built on those pivots
      -> charts.quality     confidence, and the reject decision
    CANDLESTICK PATTERNS -> patterns/  (unchanged, 37 patterns)
    ...

Nothing here trades
-------------------

charts.reversal is not imported by core/signals.py. Detected
formations appear on the analysis payload and on the dashboard, and
that is all they do. Every result carries `trading: False` so a
consumer reading one cannot mistake a formation for a setup.

That is a deliberate constraint, not an oversight. Four formations
scored by a heuristic are not yet evidence that they improve results,
and wiring them into a threshold the user set deliberately is how a
tested system becomes an untested one.
"""

from charts.pivots import find_pivots, average_true_range
from charts.reversal import detect, detect_all
from charts.quality import (
    assemble,
    geometry_score,
    symmetry_score,
    neckline_score,
    context_score,
    REJECT_BELOW,
    CONFIRM_AT,
)

__all__ = [
    "find_pivots",
    "average_true_range",
    "detect",
    "detect_all",
    "assemble",
    "geometry_score",
    "symmetry_score",
    "neckline_score",
    "context_score",
    "REJECT_BELOW",
    "CONFIRM_AT",
]


def _average_true_range(candles, period=None):
    """Backwards-compatible alias for average_true_range."""
    return average_true_range(candles, period)