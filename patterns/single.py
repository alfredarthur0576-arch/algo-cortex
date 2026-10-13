"""
Patterns - Single Candle
========================

Every single-candle formation, bullish and bearish, split into
three groups by what the candle is telling you:

    REVERSAL  the market may be about to change direction
    CONTINUATION  the current move is being confirmed
    INDIFFERENCE  indecision, no edge either way

The classification matters. A doji is not a signal on its own; it is
a warning that the next candle's direction carries more information
than usual. Labelling it a reversal would be wrong.
"""

from patterns.anatomy import (
    anatomy, is_bullish, is_bearish, quality_of,
    trend_at, swing_context, build_confidence,
)


# ============================================================
# HELPER
# ============================================================

def _emit(
    name, bias, category, quality, trend, position,
    description, volume=None, strength_hint=None
):
    """Build a consistent pattern record."""

    return {
        "name": name,
        "bias": bias,          # BULLISH, BEARISH, NEUTRAL
        "category": category,  # REVERSAL, CONTINUATION, INDIFFERENCE
        "shape_quality": round(quality, 1),
        "trend": trend,
        "position": position,
        "confidence": build_confidence(
            quality, trend, position, volume, bias, category
        ),
        "description": description,
        "volume": volume,
        "strength_hint": strength_hint or "MODERATE",
    }


# ============================================================
# DOJI FAMILY
# ============================================================

def detect_doji_family(candles, index=-1):
    """
    Four distinct dojis, which are not interchangeable:

      DOJI              body tiny, wicks similar. Indecision.
      DRAGONFLY DOJI    open near high, tiny body at top,
                        long lower wick. Strong bullish reversal.
      GRAVESTONE DOJI   open near low, tiny body at bottom,
                        long upper wick. Strong bearish reversal.
      LONG-LEGGED DOJI  very long wicks both sides. Extreme
                        volatility, no direction.

    Collapsing these into one "DOJI" label throws away most of the
    information, which is why the old engine treated every small
    body as identical noise.
    """
    results = []
    ana = anatomy(candles, index)

    if ana["range"] <= 0:
        return results

    body = ana["body"]
    candle_range = ana["range"]

    trend = trend_at(candles, index)
    position = swing_context(candles, index)

    # Generic doji: body under 10% of range.
    if body <= candle_range * 0.10:
        upper_share = ana["upper_wick_pct"]
        lower_share = ana["lower_wick_pct"]

        # Dragonfly: body sits high, long lower wick.
        if lower_share > 0.60 and upper_share < 0.20:
            results.append(_emit(
                "DRAGONFLY DOJI", "BULLISH", "REVERSAL",
                78, trend, position,
                "Rejected lower prices. Buyers defended the low and "
                "closed near the open. Bullish reversal signal, "
                "strongest at support.",
                strength_hint="STRONG",
            ))

        # Gravestone: body sits low, long upper wick.
        elif upper_share > 0.60 and lower_share < 0.20:
            results.append(_emit(
                "GRAVESTONE DOJI", "BEARISH", "REVERSAL",
                78, trend, position,
                "Rejected higher prices. Sellers defended the high "
                "and closed near the open. Bearish reversal signal, "
                "strongest at resistance.",
                strength_hint="STRONG",
            ))

        # Long-legged: both wicks long.
        elif upper_share > 0.35 and lower_share > 0.35:
            results.append(_emit(
                "LONG-LEGGED DOJI", "NEUTRAL", "INDIFFERENCE",
                60, trend, position,
                "Intense two-way fight. Extreme volatility with no "
                "resolved direction. Wait for the next candle.",
                strength_hint="WEAK SIGNAL",
            ))

        else:
            results.append(_emit(
                "DOJI", "NEUTRAL", "INDIFFERENCE",
                55, trend, position,
                "Open and close nearly equal. The market has not "
                "decided. Expect a move once it does.",
                strength_hint="WEAK SIGNAL",
            ))

    return results


# ============================================================
# HAMMER FAMILY
# ============================================================

def detect_hammer_family(candles, index=-1):
    """
    The four candles that look almost identical and mean opposite
    things. Context is the entire ball game here.

      HAMMER         long lower wick, small body at the top.
                     Bullish, but ONLY at support / in a downtrend.
      SHOOTING STAR  long upper wick, small body at the bottom.
                     Bearish at resistance / in an uptrend.
      HANGING MAN    identical geometry to a hammer.
                     Bearish, but ONLY after an uptrend.
      INVERTED HAMMER long upper wick, small body at the bottom.
                     Bullish, but ONLY in a downtrend.

    A hammer in the middle of a range is not a hammer. The old code
    fired on geometry alone and produced noise accordingly.
    """
    results = []
    ana = anatomy(candles, index)

    body = ana["body"]
    candle_range = ana["range"]

    if body <= 0 or candle_range <= 0:
        return results

    trend = trend_at(candles, index)
    position = swing_context(candles, index)

    lower_dominant = (
        ana["lower_wick"] >= body * 2
        and ana["upper_wick"] <= body
    )

    upper_dominant = (
        ana["upper_wick"] >= body * 2
        and ana["lower_wick"] <= body
    )

    # Which flavour is this?
    flavour = None

    # Location gate. The four flavours are the same geometry read
    # through context, so a shape in the wrong place is not a weak
    # version of the right pattern, it is not that pattern at all.
    #
    # A hammer at a swing high in a falling market is a long lower
    # wick under a local top, which is noise. Labelling it HAMMER
    # and merely discounting the score is how a scanner ends up
    # reporting textbook signals in places where they mean nothing.
    if lower_dominant:
        if trend in ("DOWNTREND", "WEAK DOWNTREND"):
            flavour = "HAMMER" if position != "SWING HIGH" else None
        elif trend == "UPTREND":
            flavour = (
                "HANGING MAN" if position == "SWING HIGH" else None
            )
        else:
            # No usable trend. A hammer shape at a swing low still
            # counts, otherwise it is just a long wick.
            flavour = "HAMMER" if position == "SWING LOW" else None

    elif upper_dominant:
        if trend in ("UPTREND", "WEAK UPTREND"):
            flavour = (
                "SHOOTING STAR" if position != "SWING LOW" else None
            )
        elif trend == "DOWNTREND":
            flavour = (
                "INVERTED HAMMER" if position != "SWING HIGH" else None
            )
        else:
            flavour = (
                "SHOOTING STAR"
                if position == "SWING HIGH"
                else None
            )

    if flavour is None:
        return results

    quality = quality_of(ana, candles=candles, index=index)

    # Position penalty. These are the same shape at a bad location.
    if flavour in ("HAMMER", "DRAGONFLY DOJI") and position == "MIDDLE":
        quality *= 0.7

    if flavour in ("SHOOTING STAR", "GRAVESTONE DOJI") and position == "MIDDLE":
        quality *= 0.7

    descriptions = {
        "HAMMER": (
            "Long lower wick shows sellers pushed price down then got "
            "bought back. Bullish reversal, valid after a downtrend "
            "and best at support."
        ),
        "HANGING MAN": (
            "Same shape as a hammer, but it appeared after an uptrend. "
            "Bearish warning. Long lower wick means buyers tried and "
            "failed to sustain the drop."
        ),
        "SHOOTING STAR": (
            "Long upper wick shows buyers pushed higher then sold off. "
            "Bearish reversal, valid after an uptrend and best at "
            "resistance."
        ),
        "INVERTED HAMMER": (
            "Long upper wick with the body at the bottom. Bullish "
            "when it appears in a downtrend, though weaker than a "
            "regular hammer."
        ),
    }

    bias_map = {
        "HAMMER": "BULLISH",
        "INVERTED HAMMER": "BULLISH",
        "HANGING MAN": "BEARISH",
        "SHOOTING STAR": "BEARISH",
    }

    results.append(_emit(
        flavour, bias_map[flavour], "REVERSAL",
        quality, trend, position,
        descriptions[flavour],
        strength_hint="STRONG" if quality >= 70 else "MODERATE",
    ))

    return results


# ============================================================
# MARUBOZU
# ============================================================

def detect_marubozu(candles, index=-1):
    """
    A candle with almost no wicks, meaning one side dominated
    completely. Continuation rather than reversal.
    """
    results = []
    ana = anatomy(candles, index)

    if ana["range"] <= 0:
        return results

    trend = trend_at(candles, index)
    position = swing_context(candles, index)

    wickless = (
        ana["upper_wick_pct"] <= 0.10
        and ana["lower_wick_pct"] <= 0.10
    )

    if not wickless:
        return results

    quality = quality_of(ana, candles=candles, index=index)

    if ana["bullish"]:
        results.append(_emit(
            "BULLISH MARUBOZU", "BULLISH", "CONTINUATION",
            quality, trend, position,
            "Full-bodied green candle with virtually no wicks. "
            "Buyers controlled the entire session. Confirms an "
            "uptrend and often starts one.",
            strength_hint="STRONG" if quality >= 70 else "MODERATE",
        ))
    else:
        results.append(_emit(
            "BEARISH MARUBOZU", "BEARISH", "CONTINUATION",
            quality, trend, position,
            "Full-bodied red candle with virtually no wicks. "
            "Sellers controlled the entire session. Confirms a "
            "downtrend and often starts one.",
            strength_hint="STRONG" if quality >= 70 else "MODERATE",
        ))

    return results


# ============================================================
# SPINNING TOP
# ============================================================

def detect_spinning_top(candles, index=-1):
    """
    Small body, wicks both sides longer than the body. Classic
    indecision, and a warning that a breakout is coming.
    """
    results = []
    ana = anatomy(candles, index)

    if ana["range"] <= 0:
        return results

    body = ana["body"]
    candle_range = ana["range"]

    if not (
        body <= candle_range * 0.35
        and ana["upper_wick"] > body
        and ana["lower_wick"] > body
    ):
        return results

    trend = trend_at(candles, index)

    results.append(_emit(
        "SPINNING TOP", "NEUTRAL", "INDIFFERENCE",
        60, trend, swing_context(candles, index),
        "Small body with wicks on both sides. Neither side won. "
        "Direction is unresolved and the next candle usually "
        "decides it.",
        strength_hint="WEAK SIGNAL",
    ))

    return results


# ============================================================
# PIN BAR
# ============================================================

def detect_pin_bar(candles, index=-1):
    """
    The umbrella term. A pin bar has one wick at least two thirds
    of the whole range and a small body. Hammer and shooting star
    are specific pin bars; this catches the ones that are not quite
    textbook but still show rejection.
    """
    results = []
    ana = anatomy(candles, index)

    if ana["range"] <= 0:
        return results

    trend = trend_at(candles, index)
    position = swing_context(candles, index)

    body_share = ana["body_pct"]
    lower_share = ana["lower_wick_pct"]
    upper_share = ana["upper_wick_pct"]

    # Reject the textbook cases. They are already reported and
    # double-counting them inflates the score.
    is_hammer_shape = (
        ana["lower_wick"] >= ana["body"] * 2
        and ana["upper_wick"] <= ana["body"]
    )
    is_star_shape = (
        ana["upper_wick"] >= ana["body"] * 2
        and ana["lower_wick"] <= ana["body"]
    )

    if is_hammer_shape or is_star_shape:
        return results

    if body_share <= 0.35 and lower_share >= 0.66:
        results.append(_emit(
            "BULLISH PIN BAR", "BULLISH", "REVERSAL",
            quality_of(ana, candles=candles, index=index),
            trend, position,
            "Lower wick is at least two thirds of the range. Price "
            "was rejected from the lows.",
        ))

    elif body_share <= 0.35 and upper_share >= 0.66:
        results.append(_emit(
            "BEARISH PIN BAR", "BEARISH", "REVERSAL",
            quality_of(ana, candles=candles, index=index),
            trend, position,
            "Upper wick is at least two thirds of the range. Price "
            "was rejected from the highs.",
        ))

    return results


# ============================================================
# TAKER BARS
# ============================================================

def detect_taker_bars(candles, index=-1):
    """
    A taker bar has a small body near one extreme and a long wick
    on the other. Distinct from a hammer because the body sits at
    the extreme, showing the trend pushed hard then got rejected.
    """
    results = []
    ana = anatomy(candles, index)

    if ana["range"] <= 0 or ana["body"] <= 0:
        return results

    trend = trend_at(candles, index)
    position = swing_context(candles, index)

    body_share = ana["body_pct"]

    if body_share > 0.40:
        return results

    # Body in the bottom third, long upper wick.
    if ana["body_pct"] < 0.35 and ana["upper_wick_pct"] > 0.45:
        results.append(_emit(
            "TAKER BEARISH", "BEARISH", "REVERSAL",
            quality_of(ana, candles=candles, index=index),
            trend, position,
            "Buyers pushed the price to the extreme high and were "
            "aggressively sold. A rejection candle.",
        ))

    # Body in the top third, long lower wick.
    elif ana["body_pct"] > 0.65 and ana["lower_wick_pct"] > 0.45:
        results.append(_emit(
            "TAKER BULLISH", "BULLISH", "REVERSAL",
            quality_of(ana, candles=candles, index=index),
            trend, position,
            "Sellers pushed the price to the extreme low and were "
            "aggressively bought. A rejection candle.",
        ))

    return results


# ============================================================
# DISPATCHER
# ============================================================

def detect_all_single(candles, index=-1):
    """
    Run every single-candle detector and return everything found,
    de-duplicated by name and sorted by confidence.
    """

    results = []

    detectors = [
        detect_doji_family,
        detect_hammer_family,
        detect_marubozu,
        detect_spinning_top,
        detect_pin_bar,
        detect_taker_bars,
    ]

    for detector in detectors:
        try:
            results.extend(detector(candles, index))
        except Exception:
            # A broken detector must not take down the scan.
            continue

    # De-duplicate by name, keeping the highest confidence.
    best = {}

    for pattern in results:
        name = pattern["name"]
        if name not in best or pattern["confidence"] > best[name]["confidence"]:
            best[name] = pattern

    return sorted(
        best.values(),
        key=lambda p: p["confidence"],
        reverse=True,
    )
