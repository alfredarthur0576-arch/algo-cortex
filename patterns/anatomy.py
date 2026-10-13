"""
Patterns - Anatomy
==================

Shared geometry and the context detection that makes patterns mean
something.

The context problem
-------------------
A hammer is a hammer whether it appears in a downtrend at support or
in the middle of a range. Only the first is a tradeable signal. The
old NexusTrade code checked geometry alone, which is why the scanner
produced so much noise.

Every pattern here therefore returns both:
  - what shape the candle is (the pattern)
  - where and when it appeared (the context)

and the engine in engine.py combines them into a confidence score.
"""

import config


# ============================================================
# GEOMETRY
# ============================================================

def _volume_of(candle):
    """
    Volume from a candle, whichever field the source filled in.

    MT5 provides tick_volume, the REST providers provide volume.
    Reading only one of them raises a KeyError on half the data
    sources, which is the coupling this layer exists to remove.
    """
    value = candle.get("volume")

    if value is None:
        value = candle.get("tick_volume")

    return value or 0


def anatomy(candles, index=-1):
    """
    Geometry for one candle. Defaults to the most recent.

    Uses the copy the fetcher already attached when available, and
    computes it otherwise so hand-built test candles work too.
    """
    candle = candles[index]

    if "anatomy" in candle:
        return candle["anatomy"]

    open_price = candle["open"]
    high_price = candle["high"]
    low_price = candle["low"]
    close_price = candle["close"]

    body = abs(close_price - open_price)
    candle_range = high_price - low_price

    upper_wick = high_price - max(open_price, close_price)
    lower_wick = min(open_price, close_price) - low_price

    def share(value):
        return (value / candle_range) if candle_range > 0 else 0.0

    return {
        "body": body,
        "range": candle_range,
        "upper_wick": upper_wick,
        "lower_wick": lower_wick,
        "body_pct": share(body),
        "upper_wick_pct": share(upper_wick),
        "lower_wick_pct": share(lower_wick),
        "bullish": close_price > open_price,
        "bearish": close_price < open_price,
        "doji_body": candle_range > 0 and body <= candle_range * 0.10,
        "midpoint": (open_price + close_price) / 2,
    }


def is_bullish(candles, index=-1):
    return candles[index]["close"] > candles[index]["open"]


def is_bearish(candles, index=-1):
    return candles[index]["close"] < candles[index]["open"]


def body_size(candles, index=-1):
    return anatomy(candles, index)["body"]


def range_size(candles, index=-1):
    return anatomy(candles, index)["range"]


# ============================================================
# TREND CONTEXT
# ============================================================

def trend_at(candles, index=-1, lookback=20, fast=5, slow=20):
    """
    Local trend from moving averages, evaluated at a point in
    history rather than only at the present.

    Needed because a pattern three candles ago had a different
    context than it does now, and we want to know which.

    One candle is excluded from the calculation: the bar being
    judged. A large reversal candle would otherwise dominate its own
    20-bar average and report the opposite of the trend that preceded
    it, which means a hammer at the low of a downtrend gets described
    as being in an uptrend and is then scored as a continuation
    rather than a reversal. Trend context has to be read from the
    market the pattern formed in, not from the pattern itself.
    """
    # Normalise any negative index into a real position first.
    # Testing `index != -1` instead of `index >= 0` leaves -2, -3
    # and friends as negative numbers, so the guard below reads
    # -22 for "how many bars of history do I have" and wrongly
    # concludes there is none. The pattern engine scans backwards
    # through recent candles, so this silently disabled trend and
    # swing context for every pattern except the newest one.
    end = index if index >= 0 else len(candles) + index

    if end - lookback < 0:
        return "UNKNOWN"

    # The market up to and including the bar before the pattern.
    window = candles[max(0, end - lookback): end]
    closes = [c["close"] for c in window]

    if len(closes) < slow:
        return "UNKNOWN"

    fast_ma = sum(closes[-fast:]) / fast
    slow_ma = sum(closes[-slow:]) / slow
    price = closes[-1]

    if fast_ma > slow_ma and price > fast_ma:
        return "UPTREND"

    if fast_ma < slow_ma and price < fast_ma:
        return "DOWNTREND"

    if fast_ma > slow_ma:
        return "WEAK UPTREND"

    if fast_ma < slow_ma:
        return "WEAK DOWNTREND"

    return "RANGE"


def swing_context(candles, index=-1, lookback=5):
    """
    Is this candle at a swing high or swing low?

    Confirms the fractal: the candle's high is the highest of the
    window around it. This is what separates a hammer at a real
    low from a hammer in the middle of nowhere.
    """
    # Any negative index means "count back from the end", not just -1.
    # See the note in trend_at.
    end = index if index >= 0 else len(candles) + index

    if end - lookback < 0:
        return "MIDDLE"

    candle = candles[end]

    # Prefer a symmetric window so a genuine fractal is confirmed
    # on both sides. Near the end of history there is no future
    # data, so fall back to comparing backwards only. Getting this
    # wrong means the newest candle, the one that matters most, is
    # always classified MIDDLE and never boosts a signal.
    if end + lookback < len(candles):
        window = candles[end - lookback: end + lookback + 1]
    else:
        window = candles[max(0, end - (lookback * 2)): end + 1]

    highs = [c["high"] for c in window]
    lows = [c["low"] for c in window]

    is_swing_high = candle["high"] >= max(highs)
    is_swing_low = candle["low"] <= min(lows)

    if is_swing_high and is_swing_low:
        # Both the highest and the lowest in the window. That is an
        # outside bar: price went both ways and the direction is not
        # decided. Reporting it as a swing low would credit a
        # bullish pattern with a swing it has not actually had.
        return "OUTSIDE BAR"

    if is_swing_high:
        return "SWING HIGH"

    if is_swing_low:
        return "SWING LOW"

    return "MIDDLE"


# ============================================================
# PATTERN QUALITY
# ============================================================

def quality_of(ana, lookback=20, candles=None, index=-1):
    """
    How good is this candle shape on its own merits, 0-100.

    Three factors, each of which the old code ignored:
      1. Proportion. A hammer with a lower wick four times its body
         is a stronger hammer than one that barely qualifies.
      2. Size. A textbook shape on a candle too small to matter is
         not a signal.
      3. Volume. Reversals on heavy volume carry more weight.
    """
    if not ana or ana["range"] <= 0:
        return 0.0

    score = 0.0

    # 1. Proportion, up to 55 points.
    dominant_wick = max(ana["upper_wick"], ana["lower_wick"])

    if ana["body"] > 0:
        ratio = dominant_wick / ana["body"]
    else:
        # A zero body is an extreme doji. Score it on wick share.
        ratio = dominant_wick / ana["range"] * 10

    if ratio >= 4:
        score += 55
    elif ratio >= 3:
        score += 45
    elif ratio >= 2:
        score += 35
    elif ratio >= 1.5:
        score += 20
    else:
        score += 8

    # 2. Size relative to recent candles, up to 30 points.
    if candles is not None:
        end = index if index >= 0 else len(candles) + index

        if end - lookback >= 0:
            recent = candles[max(0, end - lookback): end]
            average_range = (
                sum(c["high"] - c["low"] for c in recent) / len(recent)
                if recent else 0
            )

            if average_range > 0:
                relative = ana["range"] / average_range

                if relative >= 1.5:
                    score += 30
                elif relative >= 1.0:
                    score += 22
                elif relative >= 0.6:
                    score += 12
                else:
                    score += 4

    # 3. Volume, up to 15 points.
    if candles is not None:
        end = index if index >= 0 else len(candles) + index
        candle = candles[end]

        if end - lookback >= 0:
            recent = candles[max(0, end - lookback): end]
            average_volume = (
                sum(_volume_of(c) for c in recent) / len(recent)
                if recent else 0
            )

            if average_volume > 0:
                relative_volume = candle.get("tick_volume", 0) / average_volume

                if relative_volume >= 1.5:
                    score += 15
                elif relative_volume >= 1.1:
                    score += 10
                elif relative_volume >= 0.8:
                    score += 6

    return min(score, 100.0)


# ============================================================
# CONFIDENCE
# ============================================================

def build_confidence(shape_quality, trend, position, volume_assessment=None,
                     bias=None, category=None):
    """
    Combine shape with context into a single 0-100 confidence.

    The multipliers are the whole point of the rewrite. A perfect
    hammer in a downtrend at a swing low scores far higher than a
    perfect hammer in the middle of a range, and the old code could
    not tell them apart.

    bias and category matter because location is direction-aware. A
    hammer wants a swing LOW; a shooting star wants a swing HIGH.
    Scoring a hammer higher for appearing at a swing HIGH is exactly
    backwards, and doing so let a bullish reversal pattern outrank
    a genuine signal just by being well-placed for the opposite
    trade.
    """
    confidence = shape_quality

    # Trend alignment. Reversal patterns want a trend to reverse;
    # continuation patterns want the trend to continue.
    if category == "CONTINUATION":
        trend_adjustment = {
            "UPTREND": 1.15,
            "WEAK UPTREND": 1.05,
            "DOWNTREND": 1.15,
            "WEAK DOWNTREND": 1.05,
            "RANGE": 0.75,
            "UNKNOWN": 0.85,
        }
    else:
        trend_adjustment = {
            "DOWNTREND": 1.18,
            "UPTREND": 1.18,
            "WEAK DOWNTREND": 1.08,
            "WEAK UPTREND": 1.08,
            "RANGE": 0.70,
            "UNKNOWN": 0.85,
        }

    confidence *= trend_adjustment.get(trend, 1.0)

    # Location, matched to what the pattern actually wants.
    bullish = (bias == "BULLISH")
    wants_low = bullish

    if wants_low:
        position_adjustment = {
            "SWING LOW": 1.20,
            "SWING HIGH": 0.60,
            "MIDDLE": 0.75,
        }
    elif bias == "BEARISH":
        position_adjustment = {
            "SWING HIGH": 1.20,
            "SWING LOW": 0.60,
            "MIDDLE": 0.75,
        }
    else:
        # Neutral patterns do not care where they appear.
        position_adjustment = {
            "SWING LOW": 1.05,
            "SWING HIGH": 1.05,
            "MIDDLE": 0.90,
        }

    confidence *= position_adjustment.get(position, 0.85)

    # Volume confirmation.
    if volume_assessment:
        volume_adjustment = {
            "HEAVY": 1.10,
            "ABOVE AVERAGE": 1.05,
            "NORMAL": 1.0,
            "LIGHT": 0.88,
            "UNKNOWN": 1.0,
        }

        confidence *= volume_adjustment.get(volume_assessment, 1.0)

    return round(min(confidence, 100.0), 1)


# ============================================================
# PRICE CONTEXT
# ============================================================

def recent_high(candles, lookback=20):
    if len(candles) < lookback:
        lookback = len(candles)

    return max(c["high"] for c in candles[-lookback:]) if candles else None


def recent_low(candles, lookback=20):
    if len(candles) < lookback:
        lookback = len(candles)

    return min(c["low"] for c in candles[-lookback:]) if candles else None


def proximity_to_support(candles, tolerance=0.005, lookback=50):
    """
    How close is price to a recent low, as a 0-1 fraction.

    Used to require that reversal patterns actually appear at
    support rather than mid-range.
    """
    low = recent_low(candles, lookback)

    if not low or not candles:
        return 0.0

    price = candles[-1]["low"]

    if low <= 0:
        return 0.0

    distance = (price - low) / low

    if distance <= 0:
        return 1.0

    return max(0.0, 1.0 - (distance / tolerance))


def proximity_to_resistance(candles, tolerance=0.005, lookback=50):
    high = recent_high(candles, lookback)

    if not high or not candles:
        return 0.0

    price = candles[-1]["high"]

    if high <= 0:
        return 0.0

    distance = (high - price) / high

    if distance <= 0:
        return 1.0

    return max(0.0, 1.0 - (distance / tolerance))
