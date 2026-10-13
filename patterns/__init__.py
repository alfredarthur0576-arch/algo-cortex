"""
Patterns package.

Exports the unified engine plus the anatomy helpers, so callers do
not need to know which module a pattern lives in.

    from patterns import detect
    analysis = detect(candles)
"""

from patterns.engine import detect, confluence, catalogue
from patterns.anatomy import (
    anatomy,
    trend_at,
    swing_context,
    recent_high,
    recent_low,
    proximity_to_support,
    proximity_to_resistance,
)

__all__ = [
    "detect",
    "confluence",
    "catalogue",
    "anatomy",
    "trend_at",
    "swing_context",
    "recent_high",
    "recent_low",
    "proximity_to_support",
    "proximity_to_resistance",
]
