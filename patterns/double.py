"""
Patterns - Two Candle
=====================

Engulfing, harami, tweezers, piercing line, dark cloud cover,
kicker, and the belts. All read as a relationship between the
previous candle and the current one.

A note on strength
------------------
Engulfing and the piercing family are graded. A engulfing that
engulfs one previous candle is common and weak. One that engulfs
three, on high volume, in a downtrend at support is a genuinely
strong reversal. The old code treated all engulfing patterns
equally, which is why it produced so many marginal signals.
"""

from patterns.anatomy import (
    anatomy, is_bullish, is_bearish,
    trend_at, swing_context, build_confidence, quality_of,
)


# ============================================================
# HELPER
# ============================================================

def _emit(name, bias, category, quality, trend, position,
          description, volume=None, strength_hint=None):
    return {
        "name": name,
        "bias": bias,
        "category": category,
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


def _volume_ratio(candles, index=-1, lookback=20):
    """
    Current volume against the recent average. Lets us grade
    engulfing and friends by participation.
    """
    end = index if index >= 0 else len(candles) + index

    if end - lookback < 0:
        return None, None

    recent = candles[max(0, end - lookback): end]

    def volume_of(candle):
        # MT5 uses tick_volume, the REST providers use volume.
        value = candle.get("volume")

        if value is None:
            value = candle.get("tick_volume")

        return value or 0

    average = sum(volume_of(c) for c in recent) / len(recent)

    if average <= 0:
        # Yahoo returns zero volume for FX and futures. Saying
        # "light" would be a fabricated reading, so return unknown.
        return None, None

    current = volume_of(candles[end])
    ratio = current / average

    if ratio >= 1.5:
        return ratio, "HEAVY"
    if ratio >= 1.1:
        return ratio, "ABOVE AVERAGE"
    if ratio <= 0.7:
        return ratio, "LIGHT"

    return ratio, "NORMAL"


# ============================================================
# ENGULFING
# ============================================================

def detect_engulfing(candles, index=-1):
    """
    Current candle's body fully contains the previous body.

    Bullish engulfing requires the previous candle to be bearish
    and the current to be bullish and larger.
    """
    results = []
    end = index if index >= 0 else len(candles) + index

    if end < 1:
        return results

    previous = candles[end - 1]
    current = candles[end]

    previous_ana = anatomy(candles, end - 1)
    current_ana = anatomy(candles, end)

    previous_bearish = previous["close"] < previous["open"]
    previous_bullish = previous["close"] > previous["open"]
    current_bullish = current["close"] > current["open"]
    current_bearish = current["close"] < current["open"]

    body_engulfs_up = (
        current["open"] <= previous["close"]
        and current["close"] >= previous["open"]
    )
    body_engulfs_down = (
        current["open"] >= previous["close"]
        and current["close"] <= previous["open"]
    )

    if not (
        previous_bearish and current_bullish and body_engulfs_up
    ) and not (
        previous_bullish and current_bearish and body_engulfs_down
    ):
        return results

    trend = trend_at(candles, index)
    position = swing_context(candles, index)
    volume_ratio, volume_assessment = _volume_ratio(candles, index)

    bullish = previous_bearish and current_bullish

    # Size grading. A bigger engulfing is a stronger one.
    body_ratio = (
        current_ana["body"] / previous_ana["body"]
        if previous_ana["body"] > 0
        else 99
    )

    base = quality_of(current_ana, candles=candles, index=index)

    if body_ratio >= 3:
        base = min(base + 15, 100)
    elif body_ratio >= 2:
        base = min(base + 8, 100)

    if volume_assessment == "HEAVY":
        base = min(base + 10, 100)
    elif volume_assessment == "LIGHT":
        base *= 0.85

    if bullish:
        results.append(_emit(
            "BULLISH ENGULFING", "BULLISH", "REVERSAL",
            base, trend, position,
            "A green candle whose body completely covers the "
            "previous red candle. Buyers overwhelmed the sellers. "
            "Reversal signal, strongest in a downtrend.",
            volume_assessment,
            "STRONG" if body_ratio >= 2 and volume_assessment == "HEAVY"
            else "MODERATE",
        ))
    else:
        results.append(_emit(
            "BEARISH ENGULFING", "BEARISH", "REVERSAL",
            base, trend, position,
            "A red candle whose body completely covers the "
            "previous green candle. Sellers overwhelmed the buyers. "
            "Reversal signal, strongest in an uptrend.",
            volume_assessment,
            "STRONG" if body_ratio >= 2 and volume_assessment == "HEAVY"
            else "MODERATE",
        ))

    return results


# ============================================================
# HARAMI
# ============================================================

def detect_harami(candles, index=-1):
    """
    The mirror of engulfing. Current body sits inside the previous
    body. Momentum is fading rather than reversing outright.
    """
    results = []
    end = index if index >= 0 else len(candles) + index

    if end < 1:
        return results

    previous = candles[end - 1]
    current = candles[end]

    previous_ana = anatomy(candles, end - 1)
    current_ana = anatomy(candles, end)

    previous_bearish = previous["close"] < previous["open"]
    previous_bullish = previous["close"] > previous["open"]
    current_bullish = current["close"] > current["open"]
    current_bearish = current["close"] < current["open"]

    if not (
        previous_bearish and current_bullish
        and current["open"] >= previous["close"]
        and current["close"] <= previous["open"]
    ) and not (
        previous_bullish and current_bearish
        and current["open"] <= previous["close"]
        and current["close"] >= previous["open"]
    ):
        return results

    trend = trend_at(candles, index)
    position = swing_context(candles, index)
    volume_ratio, volume_assessment = _volume_ratio(candles, index)

    if previous_ana["body"] <= 0:
        return results

    shrink = current_ana["body"] / previous_ana["body"]

    # A much smaller body is a clearer harami.
    base = 50 + (20 if shrink < 0.4 else 10 if shrink < 0.7 else 0)

    if previous_bearish:
        results.append(_emit(
            "BULLISH HARAMI", "BULLISH", "REVERSAL",
            base, trend, position,
            "A small green candle inside the previous large red "
            "body. Selling pressure is fading. A possible bottom, "
            "but wait for confirmation.",
            volume_assessment,
            "WEAK SIGNAL",
        ))
    else:
        results.append(_emit(
            "BEARISH HARAMI", "BEARISH", "REVERSAL",
            base, trend, position,
            "A small red candle inside the previous large green "
            "body. Buying pressure is fading. A possible top, but "
            "wait for confirmation.",
            volume_assessment,
            "WEAK SIGNAL",
        ))

    return results


# ============================================================
# TWEEZER
# ============================================================

def detect_tweezers(candles, index=-1, tolerance=0.0005):
    """
    Two candles with matching highs (tweezer top, bearish) or
    matching lows (tweezer bottom, bullish).

    tolerance is a relative price distance, since an absolute pip
    tolerance would be meaningless across gold and EURUSD.
    """
    results = []
    end = index if index >= 0 else len(candles) + index

    if end < 1:
        return results

    previous = candles[end - 1]
    current = candles[end]

    trend = trend_at(candles, index)
    position = swing_context(candles, index)

    # Tweezer bottom: equal lows.
    reference = min(previous["low"], current["low"])

    if reference > 0:
        lows_match = (
            abs(previous["low"] - current["low"]) / reference
            <= tolerance
        )

        if lows_match and current_bullish(current):
            results.append(_emit(
                "TWEEZER BOTTOM", "BULLISH", "REVERSAL",
                70, trend, position,
                "Two candles with identical lows. The market failed "
                "to make a new low on the second attempt, and that "
                "one closed green. Bullish reversal.",
                strength_hint="STRONG",
            ))

    reference = max(previous["high"], current["high"])

    if reference > 0:
        highs_match = (
            abs(previous["high"] - current["high"]) / reference
            <= tolerance
        )

        if highs_match and current_bearish(current):
            results.append(_emit(
                "TWEEZER TOP", "BEARISH", "REVERSAL",
                70, trend, position,
                "Two candles with identical highs. The market failed "
                "to make a new high on the second attempt, and that "
                "one closed red. Bearish reversal.",
                strength_hint="STRONG",
            ))

    return results


# ============================================================
# PIERCING LINE AND DARK CLOUD
# ============================================================

def detect_piercing_and_cloud(candles, index=-1):
    """
    Two-candle reversals that are not engulfing.

      PIERCING LINE   green candle closes above the midpoint of the
                      previous red body but below its open. Partial
                      recovery.
      DARK CLOUD      red candle closes below the midpoint of the
                      previous green body but above its open. The
                      bearish mirror.

    The midpoint is the previous candle's body, which is the part
    that matters. The old code computed a midpoint once at the top
    of the function and reused it for both patterns without
    clarifying which candle it belonged to, which is easy to get
    wrong and was.
    """
    results = []
    end = index if index >= 0 else len(candles) + index

    if end < 1:
        return results

    previous = candles[end - 1]
    current = candles[end]

    previous_bearish = previous["close"] < previous["open"]
    previous_bullish = previous["close"] > previous["open"]

    # The midpoint of the PREVIOUS candle's body, computed fresh
    # per pattern so neither can be contaminated by the other.
    previous_body_mid = (
        (previous["open"] + previous["close"]) / 2
    )

    trend = trend_at(candles, index)
    position = swing_context(candles, index)
    volume_ratio, volume_assessment = _volume_ratio(candles, index)

    # Piercing line.
    if (
        previous_bearish
        and current["close"] > current["open"]
        and current["close"] > previous_body_mid
        and current["close"] < previous["open"]
    ):
        results.append(_emit(
            "PIERCING LINE", "BULLISH", "REVERSAL",
            68, trend, position,
            "Green candle closed above the midpoint of the previous "
            "red body but below its open. Buyers pushed back hard "
            "midway through the prior decline. Bullish reversal, "
            "best in a downtrend.",
            volume_assessment,
            "MODERATE",
        ))

    # Dark cloud cover.
    if (
        previous_bullish
        and current["close"] < current["open"]
        and current["close"] < previous_body_mid
        and current["close"] > previous["open"]
    ):
        results.append(_emit(
            "DARK CLOUD COVER", "BEARISH", "REVERSAL",
            68, trend, position,
            "Red candle closed below the midpoint of the previous "
            "green body but above its open. Sellers pushed back "
            "midway through the prior advance. Bearish reversal, "
            "best in an uptrend.",
            volume_assessment,
            "MODERATE",
        ))

    return results


# ============================================================
# KICKERS
# ============================================================

def detect_kicker(candles, index=-1):
    """
    Two candles of opposite colour where the second gaps entirely
    beyond the first. Often a gap-and-go.
    """
    results = []
    end = index if index >= 0 else len(candles) + index

    if end < 1:
        return results

    previous = candles[end - 1]
    current = candles[end]

    previous_bullish = previous["close"] > previous["open"]
    previous_bearish = previous["close"] < previous["open"]
    current_bullish = current["close"] > current["open"]
    current_bearish = current["close"] < current["open"]

    trend = trend_at(candles, index)
    position = swing_context(candles, index)

    bullish_kicker = (
        previous_bearish
        and current_bullish
        and current["open"] > previous["high"]
        and current["close"] > previous["high"]
    )

    bearish_kicker = (
        previous_bullish
        and current_bearish
        and current["open"] < previous["low"]
        and current["close"] < previous["low"]
    )

    if bullish_kicker:
        results.append(_emit(
            "BULLISH KICKER", "BULLISH", "CONTINUATION",
            75, trend, position,
            "A green candle that opened above the previous high and "
            "closed there too. Strong gap continuation. Momentum "
            "is behind the move.",
            strength_hint="STRONG",
        ))

    if bearish_kicker:
        results.append(_emit(
            "BEARISH KICKER", "BEARISH", "CONTINUATION",
            75, trend, position,
            "A red candle that opened below the previous low and "
            "closed there too. Strong gap continuation. Momentum "
            "is behind the move.",
            strength_hint="STRONG",
        ))

    return results


# ============================================================
# BELTS
# ============================================================

def detect_belts(candles, index=-1):
    """
    Three-candle continuations, detected here because they begin
    with a two-candle relationship.

      BULLISH BELT  three green candles, the middle one bullish,
                    with a higher open and a lower close.
      BEARISH BELT  three red candles, the middle one bearish, with
                    a lower open and a higher close.

    Shaped like a three-bar flag, a pause mid-trend.
    """
    results = []
    end = index if index >= 0 else len(candles) + index

    if end < 2:
        return results

    first = candles[end - 2]
    middle = candles[end - 1]
    current = candles[end]

    trend = trend_at(candles, index)
    position = swing_context(candles, index)

    all_bullish = all(
        c["close"] > c["open"] for c in (first, middle, current)
    )
    all_bearish = all(
        c["close"] < c["open"] for c in (first, middle, current)
    )

    if (
        all_bullish
        and middle["close"] > middle["open"]
        and middle["open"] > first["open"]
        and middle["close"] < current["open"]
    ):
        results.append(_emit(
            "BULLISH BELT", "BULLISH", "CONTINUATION",
            72, trend, position,
            "Three green candles forming a flag shape. A brief "
            "pause in an uptrend, typically resolving higher.",
            strength_hint="STRONG",
        ))

    if (
        all_bearish
        and middle["close"] < middle["open"]
        and middle["open"] < first["open"]
        and middle["close"] > current["open"]
    ):
        results.append(_emit(
            "BEARISH BELT", "BEARISH", "CONTINUATION",
            72, trend, position,
            "Three red candles forming a flag shape. A brief pause "
            "in a downtrend, typically resolving lower.",
            strength_hint="STRONG",
        ))

    return results


# ============================================================
# DISPATCHER
# ============================================================

def detect_all_double(candles, index=-1):
    results = []

    detectors = [
        detect_engulfing,
        detect_harami,
        detect_tweezers,
        detect_piercing_and_cloud,
        detect_kicker,
        detect_belts,
    ]

    for detector in detectors:
        try:
            results.extend(detector(candles, index))
        except Exception:
            continue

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
