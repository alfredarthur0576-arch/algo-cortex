"""
Patterns - Three Candle
=======================

The formations that need three candles to make sense. These tend to
be the most reliable in the whole catalogue and the ones a
confluence-weighted engine leans on hardest.

All of them are three-candle by definition except the stick
sandwich, which is a hybrid, and the three-star, which needs four.
Both are included because they are genuine formations and worth
knowing.
"""

from patterns.anatomy import (
    anatomy, is_bullish, is_bearish,
    trend_at, swing_context, build_confidence, quality_of,
)


# ============================================================
# HELPER
# ============================================================

def _emit(name, bias, category, quality, trend, position,
          description, strength_hint=None):
    return {
        "name": name,
        "bias": bias,
        "category": category,
        "shape_quality": round(quality, 1),
        "trend": trend,
        "position": position,
        "confidence": build_confidence(
            quality, trend, position, None, bias, category
        ),
        "description": description,
        "volume": None,
        "strength_hint": strength_hint or "MODERATE",
    }


# ============================================================
# THREE SOLDIERS / THREE CROWS
# ============================================================

def detect_soldiers_and_crows(candles, index=-1):
    """
      THREE WHITE SOLDIERS  three consecutive green candles with
                            rising closes. Momentum reversal up.
      THREE BLACK CROWS     three consecutive red candles with
                            falling closes. Momentum reversal down.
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

    rising_closes = (
        first["close"] < middle["close"] < current["close"]
    )
    falling_closes = (
        first["close"] > middle["close"] > current["close"]
    )

    all_green = all(
        c["close"] > c["open"] for c in (first, middle, current)
    )
    all_red = all(
        c["close"] < c["open"] for c in (first, middle, current)
    )

    # Three consecutive green candles appear constantly inside an
    # uptrend, where they are just the trend continuing. Treating
    # that as a reversal signal is how a scanner ends up with
    # dozens of "morning star" style calls in a healthy trend.
    # Require that this formation is not already fully priced in,
    # which is the whole distinction between a reversal and noise.
    already_extended = trend in ("UPTREND", "WEAK UPTREND")
    already_broken = trend in ("DOWNTREND", "WEAK DOWNTREND")

    if all_green and rising_closes and not already_extended:
        results.append(_emit(
            "THREE WHITE SOLDIERS", "BULLISH", "REVERSAL",
            82, trend, position,
            "Three consecutive green candles, each closing higher "
            "than the last. Strong buying pressure and a classic "
            "bottom reversal. Best in a downtrend at support.",
            "STRONG",
        ))

    if all_red and falling_closes and not already_broken:
        results.append(_emit(
            "THREE BLACK CROWS", "BEARISH", "REVERSAL",
            82, trend, position,
            "Three consecutive red candles, each closing lower "
            "than the last. Strong selling pressure and a classic "
            "top reversal. Best in an uptrend at resistance.",
            "STRONG",
        ))

    return results


# ============================================================
# MORNING / EVENING STAR
# ============================================================

def detect_stars(candles, index=-1):
    """
      MORNING STAR   a long bearish candle, a small-bodied candle
                     that gaps away from it, then a strong green
                     candle closing well into the first body.
      EVENING STAR   the exact mirror.
    """
    results = []
    end = index if index >= 0 else len(candles) + index

    if end < 2:
        return results

    first = candles[end - 2]
    middle = candles[end - 1]
    current = candles[end]

    first_ana = anatomy(candles, end - 2)
    middle_ana = anatomy(candles, end - 1)

    trend = trend_at(candles, index)
    position = swing_context(candles, index)

    first_bearish = first["close"] < first["open"]
    first_bullish = first["close"] > first["open"]
    current_bullish = current["close"] > current["open"]
    current_bearish = current["close"] < current["open"]

    small_middle = (
        first_ana["body"] > 0
        and middle_ana["body"] <= first_ana["body"] * 0.60
    )

    first_mid = (first["open"] + first["close"]) / 2

    # Morning star.
    if first_bearish and small_middle and current_bullish:
        if current["close"] > first_mid:
            strength = 85 if current["close"] > first["open"] else 78

            results.append(_emit(
                "MORNING STAR", "BULLISH", "REVERSAL",
                strength, trend, position,
                "A long red candle, indecision, then a strong green "
                "recovery into the first candle's body. A textbook "
                "bottom reversal. One of the most reliable patterns "
                "there is.",
                "STRONG",
            ))

    # Evening star.
    if first_bullish and small_middle and current_bearish:
        if current["close"] < first_mid:
            strength = 85 if current["close"] < first["open"] else 78

            results.append(_emit(
                "EVENING STAR", "BEARISH", "REVERSAL",
                strength, trend, position,
                "A long green candle, indecision, then a strong red "
                "reversal into the first candle's body. A textbook "
                "top reversal. One of the most reliable patterns "
                "there is.",
                "STRONG",
            ))

    return results


# ============================================================
# THREE METHODS
# ============================================================

def detect_three_methods(candles, index=-1):
    """
      RISING THREE METHODS  up, up, small red, up, up. A pullback
                            that does not break the trend.
      FALLING THREE METHODS  the mirror.
    """
    results = []
    end = index if index >= 0 else len(candles) + index

    if end < 3:
        return results

    sequence = [candles[end - offset] for offset in (3, 2, 1, 0)]

    trend = trend_at(candles, index)
    position = swing_context(candles, index)

    a, b, c, d = sequence

    a_green = a["close"] > a["open"]
    b_green = b["close"] > b["open"]
    c_red = c["close"] < c["open"]
    d_green = d["close"] > d["open"]

    c_ana = anatomy(candles, end - 1)
    b_ana = anatomy(candles, end - 2)

    rising = (
        a_green and b_green and c_red and d_green
        and c["close"] > b["close"]
        and d["close"] > b["close"]
        and c_ana["body"] < b_ana["body"]
        and c["open"] < b["close"]
    )

    falling = (
        a["close"] < a["open"]
        and b["close"] < b["open"]
        and c["close"] > c["open"]
        and d["close"] < d["open"]
        and c["close"] < b["close"]
        and d["close"] < b["close"]
        and c_ana["body"] < b_ana["body"]
        and c["open"] > b["close"]
    )

    if rising:
        results.append(_emit(
            "RISING THREE METHODS", "BULLISH", "CONTINUATION",
            76, trend, position,
            "Up, up, a small pullback, then up again. The pause did "
            "not break the trend. Continuation pattern.",
            "STRONG",
        ))

    if falling:
        results.append(_emit(
            "FALLING THREE METHODS", "BEARISH", "CONTINUATION",
            76, trend, position,
            "Down, down, a small bounce, then down again. The pause "
            "did not break the trend. Continuation pattern.",
            "STRONG",
        ))

    return results


# ============================================================
# STICK SANDWICH
# ============================================================

def detect_stick_sandwich(candles, index=-1):
    """
    Three candles where the first and third are the same colour and
    have matching bodies, with a doji between them. Bullish when
    the outer two are green.
    """
    results = []
    end = index if index >= 0 else len(candles) + index

    if end < 2:
        return results

    first = candles[end - 2]
    middle = candles[end - 1]
    current = candles[end]

    first_ana = anatomy(candles, end - 2)
    middle_ana = anatomy(candles, end - 1)
    current_ana = anatomy(candles, end)

    trend = trend_at(candles, index)
    position = swing_context(candles, index)

    if middle_ana["range"] <= 0:
        return results

    middle_is_doji = middle_ana["body"] <= middle_ana["range"] * 0.30

    bodies_match = (
        first_ana["body"] > 0
        and abs(first_ana["body"] - current_ana["body"]) / first_ana["body"] < 0.15
    )

    if (
        middle_is_doji
        and bodies_match
        and current["close"] > current["open"]
        and first["close"] > first["open"]
    ):
        results.append(_emit(
            "BULLISH STICK SANDWICH", "BULLISH", "REVERSAL",
            74, trend, position,
            "Green, doji, green with matching bodies. The doji "
            "pause was absorbed and buyers returned.",
            "MODERATE",
        ))

    if (
        middle_is_doji
        and bodies_match
        and current["close"] < current["open"]
        and first["close"] < first["open"]
    ):
        results.append(_emit(
            "BEARISH STICK SANDWICH", "BEARISH", "REVERSAL",
            74, trend, position,
            "Red, doji, red with matching bodies. The doji pause "
            "was absorbed and sellers returned.",
            "MODERATE",
        ))

    return results


# ============================================================
# THREE-STAR
# ============================================================

def detect_three_star(candles, index=-1):
    """
    Four candles: big candle, small-bodied indecision, another
    small candle, then a big candle closing beyond the first. Very
    rare, very strong when it appears.
    """
    results = []
    end = index if index >= 0 else len(candles) + index

    if end < 3:
        return results

    first = candles[end - 3]
    second = candles[end - 2]
    third = candles[end - 1]
    current = candles[end]

    first_ana = anatomy(candles, end - 3)
    second_ana = anatomy(candles, end - 2)
    third_ana = anatomy(candles, end - 1)

    trend = trend_at(candles, index)
    position = swing_context(candles, index)

    second_small = second_ana["body"] <= first_ana["body"] * 0.30
    third_small = third_ana["body"] <= first_ana["body"] * 0.30

    if second_small and third_small:
        if first["close"] < first["open"] and current["close"] > first["open"]:
            results.append(_emit(
                "THREE-STAR BULLISH", "BULLISH", "REVERSAL",
                88, trend, position,
                "A long red candle, two indecisive candles, then a "
                "strong green close beyond the first. Rare and "
                "very powerful.",
                "VERY STRONG",
            ))

        if first["close"] > first["open"] and current["close"] < first["open"]:
            results.append(_emit(
                "THREE-STAR BEARISH", "BEARISH", "REVERSAL",
                88, trend, position,
                "A long green candle, two indecisive candles, then "
                "a strong red close beyond the first. Rare and very "
                "powerful.",
                "VERY STRONG",
            ))

    return results


# ============================================================
# DISPATCHER
# ============================================================

def detect_all_triple(candles, index=-1):
    results = []

    detectors = [
        detect_soldiers_and_crows,
        detect_stars,
        detect_three_methods,
        detect_stick_sandwich,
        detect_three_star,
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
