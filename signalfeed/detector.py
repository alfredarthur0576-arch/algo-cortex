"""
Signal feed - pattern detector
==============================

The feed reuses the project's established pattern engine, so a hammer
means the same thing on the feed as it does in the scanner. Detection is
restricted to the last CLOSED candle: `detect(..., lookback=0)` walks
only index -1, which is the bar the caller has already confirmed closed.

The one pattern the engine does not own is the inside-bar breakout. It
lives here rather than in `patterns/` on purpose: adding it to the
trading engine's dispatcher would change the scanner's pattern scoring,
and this build is explicitly alert-only with no route changes.

TA-Lib is optional. It is imported behind a guard and is never a hard
dependency; when it is absent the event simply records that no second
opinion was available.
"""

from patterns import detect as detect_repo_patterns
from patterns import swing_context, trend_at

try:                                                    # pragma: no cover
    import numpy as _np
    import talib as _talib
except Exception:                                       # pragma: no cover
    _np = None
    _talib = None


PATTERNS = (
    "engulfing",
    "hammer",
    "shooting_star",
    "morning_star",
    "evening_star",
    "inside_breakout",
    "doji",
)

# The engine names the shape and reads its direction from context.
# A hanging man is the hammer's geometry after an uptrend; an inverted
# hammer is the shooting star's geometry after a downtrend. The family
# keeps the shape name and the direction keeps the engine's verdict.
_NAME_MAP = {
    "BULLISH ENGULFING": ("engulfing", 1),
    "BEARISH ENGULFING": ("engulfing", -1),
    "HAMMER": ("hammer", 1),
    "HANGING MAN": ("hammer", -1),
    "SHOOTING STAR": ("shooting_star", -1),
    "INVERTED HAMMER": ("shooting_star", 1),
    "MORNING STAR": ("morning_star", 1),
    "EVENING STAR": ("evening_star", -1),
    "DOJI": ("doji", 0),
    "DRAGONFLY DOJI": ("doji", 0),
    "GRAVESTONE DOJI": ("doji", 0),
    "LONG-LEGGED DOJI": ("doji", 0),
}

_TALIB_FUNCTIONS = {
    "engulfing": "CDLENGULFING",
    "hammer": "CDLHAMMER",
    "shooting_star": "CDLSHOOTINGSTAR",
    "morning_star": "CDLMORNINGSTAR",
    "evening_star": "CDLEVENINGSTAR",
    "doji": "CDLDOJI",
}


def _mapped(name, bias, quality, category, trend, position, description,
            source):
    mapping = _NAME_MAP.get(name)

    if mapping is None:
        return None

    family, direction = mapping

    return {
        "pattern": family,
        "raw_name": name,
        "direction": direction,
        "bias": bias,
        "category": category,
        "shape_quality": quality,
        "trend": trend,
        "position": position,
        "description": description,
        "source": source,
    }


def map_pattern(record):
    """Map one engine record to a feed family, or None if it is not one."""
    return _mapped(
        record.get("name"),
        record.get("bias"),
        record.get("shape_quality"),
        record.get("category"),
        record.get("trend"),
        record.get("position"),
        record.get("description"),
        "patterns",
    )


def _inside_breakout(bars):
    """
    Mother, inside, breakout.

    Bar -3 is the mother, bar -2 must sit strictly inside its high/low,
    and bar -1 must close beyond the inside bar's range. A bar that is
    still inside is not a breakout, it is a coil, and is not emitted.
    """
    if len(bars) < 3:
        return None

    mother, inside, current = bars[-3], bars[-2], bars[-1]

    if not (
        float(inside["high"]) < float(mother["high"])
        and float(inside["low"]) > float(mother["low"])
    ):
        return None

    close = float(current["close"])

    if close > float(inside["high"]):
        direction = 1
        edge = float(inside["high"])
    elif close < float(inside["low"]):
        direction = -1
        edge = float(inside["low"])
    else:
        return None

    width = max(float(inside["high"]) - float(inside["low"]), 1e-9)
    strength = abs(close - edge) / width
    quality = min(90.0, 55.0 + 25.0 * strength)

    return {
        "pattern": "inside_breakout",
        "raw_name": "INSIDE BAR BREAKOUT",
        "direction": direction,
        "bias": "BULLISH" if direction > 0 else "BEARISH",
        "category": "CONTINUATION",
        "shape_quality": round(quality, 1),
        "trend": trend_at(bars, -1),
        "position": swing_context(bars, -1),
        "description": (
            "A bar inside the previous bar's range, then a close beyond "
            "the inside bar. The coil resolved."
        ),
        "source": "signalfeed",
    }


def talib_vote(family, direction, bars):
    """
    Optional second opinion from TA-Lib.

    Returns a dict rather than a bool because "no library" and "the
    library looked and had no opinion" are different facts. Neither is
    allowed to stop the feed.
    """
    if _talib is None or _np is None:
        return {"available": False, "value": None, "agrees": None}

    function_name = _TALIB_FUNCTIONS.get(family)

    if function_name is None:
        return {"available": True, "value": None, "agrees": None}

    if len(bars) < 10:
        return {"available": True, "value": None, "agrees": None}

    try:
        opens = _np.array([float(b["open"]) for b in bars], dtype=float)
        highs = _np.array([float(b["high"]) for b in bars], dtype=float)
        lows = _np.array([float(b["low"]) for b in bars], dtype=float)
        closes = _np.array([float(b["close"]) for b in bars], dtype=float)

        function = getattr(_talib, function_name)
        value = int(function(opens, highs, lows, closes)[-1])

    except Exception as error:
        return {
            "available": True,
            "value": None,
            "agrees": None,
            "error": "%s: %s" % (type(error).__name__, error),
        }

    if value == 0 or direction == 0:
        agrees = None
    else:
        agrees = (value > 0) == (direction > 0)

    return {"available": True, "value": value, "agrees": agrees}


def detect_closed_bar(bars):
    """
    Every feed pattern that completed on the last bar in `bars`.

    The engine may return several shapes for the same bar. They are kept
    as separate events because a bar can genuinely be an engulfing and a
    morning star at once. Two records mapping to the same family and
    direction are collapsed, keeping the higher shape quality.
    """
    if not bars or len(bars) < 4:
        return []

    try:
        found = detect_repo_patterns(bars, lookback=0)
    except Exception:
        found = {"patterns": []}

    out = []

    for record in found.get("patterns") or []:
        mapped = map_pattern(record)

        if mapped is not None:
            out.append(mapped)

    inside = _inside_breakout(bars)

    if inside is not None:
        out.append(inside)

    best = {}

    for pattern in out:
        key = (pattern["pattern"], pattern["direction"])
        quality = pattern.get("shape_quality") or 0.0

        if key not in best or quality > (best[key].get("shape_quality") or 0.0):
            best[key] = pattern

    return list(best.values())
