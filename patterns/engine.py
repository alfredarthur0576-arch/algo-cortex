"""
Patterns - Engine
=================

The single entry point for pattern detection. Combines the single,
double, and triple detectors, then re-ranks everything using
confluence.

Why confluence matters
----------------------
A hammer alone is weak. A hammer that agrees with a downtrend, sits
at a swing low, and shows heavy volume is a genuinely strong signal.
Weighting by how many independent things agree is what separates a
tradeable setup from a shape that merely looks familiar.

The old engine summed pattern scores with equal weight, so a candle
matching six weak patterns scored higher than one matching a single
strong pattern. That is backwards.
"""

import config

from patterns.anatomy import (
    trend_at, swing_context, recent_high, recent_low,
    proximity_to_support, proximity_to_resistance,
)
from patterns.single import detect_all_single
from patterns.double import detect_all_double
from patterns.triple import detect_all_triple


# ============================================================
# CATEGORY WEIGHTS
# ============================================================

# Reversal and continuation patterns carry more information than
# indecision ones. A doji tells you the market has not decided; a
# morning star tells you it has.
CATEGORY_WEIGHT = {
    "REVERSAL": 1.0,
    "CONTINUATION": 0.9,
    "INDIFFERENCE": 0.45,
}


# ============================================================
# MAIN ENTRY POINT
# ============================================================

def detect(candles, lookback=5, include_patterns=True):
    """
    Detect patterns across the most recent `lookback` candles.

    Scanning several bars back matters because a pattern that formed
    three candles ago and has not yet played out is still a valid
    setup. Only ever looking at the newest candle means the bot
    notices patterns only after the move has already started, which
    is the worst possible timing.

    Returns a dict with the patterns found, the net bias, and the
    support/resistance context.
    """
    if not candles or len(candles) < 4:
        return {
            "patterns": [],
            "bullish_score": 0,
            "bearish_score": 0,
            "net_bias": "NEUTRAL",
            "current": None,
            "support": None,
            "resistance": None,
        }

    found = []

    # Walk back through recent candles. offset 0 is the newest
    # candle, offset N is `lookback` bars ago.
    window = min(lookback, len(candles) - 3)

    for offset in range(window, -1, -1):
        index = -(offset + 1)

        try:
            if include_patterns:
                batch = []
                batch.extend(detect_all_single(candles, index))
                batch.extend(detect_all_double(candles, index))
                batch.extend(detect_all_triple(candles, index))

                # Stamp every pattern with how many candles ago it
                # fired. The detectors deliberately do not know about
                # this, so the engine owns it.
                for pattern in batch:
                    pattern["age"] = offset
                    found.append(pattern)

        except Exception:
            continue

    # De-duplicate by name, keeping the most recent and strongest.
    deduped = {}

    for pattern in found:
        name = pattern["name"]

        if name not in deduped:
            deduped[name] = pattern
            continue

        existing = deduped[name]

        # Prefer the newer occurrence.
        if pattern["age"] < existing["age"]:
            if pattern["confidence"] >= existing["confidence"] - 10:
                deduped[name] = pattern

    patterns = list(deduped.values())

    # Recency decay. A pattern from six candles ago is much less
    # relevant than one from the last candle.
    for pattern in patterns:
        decay = max(0.35, 1.0 - (pattern["age"] * 0.12))
        pattern["adjusted_confidence"] = round(
            pattern["confidence"] * decay, 1
        )

    patterns.sort(
        key=lambda p: p["adjusted_confidence"],
        reverse=True,
    )

    bullish_score, bearish_score = _score(patterns)

    # The newest single pattern, which is what the dashboard leads with.
    current = None

    if patterns:
        freshest = [p for p in patterns if p["age"] <= 1]
        current = (freshest or patterns)[0]

    return {
        "patterns": patterns,
        "bullish_score": round(bullish_score, 1),
        "bearish_score": round(bearish_score, 1),
        "net_bias": _bias_name(bullish_score, bearish_score),
        "current": current,
        "support": recent_low(candles, 50),
        "resistance": recent_high(candles, 50),
        "support_proximity": round(proximity_to_support(candles), 3),
        "resistance_proximity": round(proximity_to_resistance(candles), 3),
        "bullish_patterns": [
            p["name"] for p in patterns if p["bias"] == "BULLISH"
        ],
        "bearish_patterns": [
            p["name"] for p in patterns if p["bias"] == "BEARISH"
        ],
        "neutral_patterns": [
            p["name"] for p in patterns if p["bias"] == "NEUTRAL"
        ],
    }


# ============================================================
# SCORING
# ============================================================

def _score(patterns):
    """
    Sum pattern confidence by direction, applying the category
    weight and capping the contribution of any single pattern so
    one very confident signal cannot outvote everything else.
    """
    bullish = 0.0
    bearish = 0.0

    for pattern in patterns:
        contribution = pattern.get("adjusted_confidence", 0)
        weight = CATEGORY_WEIGHT.get(pattern["category"], 0.5)

        # Diminishing returns per pattern. The tenth matching
        # pattern adds far less than the first.
        contribution = min(contribution, 90.0) * weight
        contribution = min(contribution, 100.0)

        if pattern["bias"] == "BULLISH":
            bullish += contribution
        elif pattern["bias"] == "BEARISH":
            bearish += contribution

    return _normalise(bullish), _normalise(bearish)


def _normalise(score):
    """
    Squash a raw sum into 0-100. Without this, six patterns push
    the number past 600 and every threshold in config becomes
    meaningless.
    """
    # Diminishing curve. 100 raw points is about 50 scaled, 300
    # raw is about 75, 600 raw is about 93.
    return (1 - (1 / (1 + score / 150.0))) * 100


def _bias_name(bullish, bearish):
    difference = bullish - bearish
    total = bullish + bearish

    if total < 15:
        return "NEUTRAL"

    # Require a real margin, not a hair, before calling a direction.
    margin = abs(difference) / total

    if margin < 0.25:
        return "MIXED"

    if difference > 0:
        return "BULLISH"

    return "BEARISH"


# ============================================================
# CONFLUENCE
# ============================================================

def confluence(analysis, indicator_snapshot):
    """
    Cross-check patterns against indicators.

    Returns a score 0-100 and the list of agreements and
    disagreements, so the dashboard can show exactly why a signal
    was boosted or held back.

    Disagreement is as important as agreement. A beautiful morning
    star into a 78 RSI is a much worse long than the same pattern
    into a 35 RSI, and pretending otherwise is how the old engine
    ended up with 340 WAITs and no explanation for any of them.
    """
    if not analysis or not indicator_snapshot:
        return {
            "score": 0,
            "agreements": [],
            "disagreements": [],
            "adjusted_bias": analysis.get("net_bias", "NEUTRAL") if analysis else "NEUTRAL",
        }

    agreements = []
    disagreements = []
    adjustment = 0.0

    bias = analysis.get("net_bias", "NEUTRAL")

    if bias in ("NEUTRAL", "MIXED"):
        return {
            "score": 50,
            "agreements": agreements,
            "disagreements": disagreements,
            "adjusted_bias": "NEUTRAL",
        }

    bullish_setup = bias == "BULLISH"

    # 1. Trend agreement.
    ma_trend = indicator_snapshot.get("sma", {}).get("trend")

    if ma_trend in ("BULLISH", "BEARISH"):
        agrees = (ma_trend == "BULLISH") == bullish_setup

        if agrees:
            agreements.append(f"Moving averages agree ({ma_trend}).")
            adjustment += 12
        else:
            disagreements.append(
                f"Moving averages disagree ({ma_trend} against a "
                f"{bias.lower()} pattern)."
            )
            adjustment -= 15

    # 2. RSI. Overbought is a warning against a long, not a sell.
    rsi_data = indicator_snapshot.get("rsi", {})
    rsi_value = rsi_data.get("value")
    rsi_zone = rsi_data.get("zone")

    if rsi_value is not None:
        if bullish_setup and rsi_value >= 70:
            disagreements.append(
                f"RSI {rsi_value:.0f} is overbought. Late to buy."
            )
            adjustment -= 12
        elif not bullish_setup and rsi_value <= 30:
            disagreements.append(
                f"RSI {rsi_value:.0f} is oversold. Late to sell."
            )
            adjustment -= 12
        elif bullish_setup and 45 <= rsi_value < 70:
            agreements.append(f"RSI {rsi_value:.0f} supports buying.")
            adjustment += 8
        elif not bullish_setup and 30 < rsi_value <= 55:
            agreements.append(f"RSI {rsi_value:.0f} supports selling.")
            adjustment += 8

    # 3. MACD.
    macd_cross = indicator_snapshot.get("macd", {}).get("cross")

    if macd_cross:
        agrees = (macd_cross == "bullish") == bullish_setup

        if agrees:
            agreements.append(f"MACD {macd_cross} cross confirms.")
            adjustment += 10
        else:
            disagreements.append(
                f"MACD {macd_cross} cross contradicts the pattern."
            )
            adjustment -= 12

    # 4. ADX. A strong trend supports continuation, and a weak one
    #    means a reversal pattern is less likely to hold.
    #
    #    Weighted to zero by config.ADX_SCORE_WEIGHT, because on gold
    #    this term stopped measuring anything. Measured across M1 to D1
    #    on live Exness data, ADX read 58-85 while trend efficiency was
    #    2-13%: every timeframe was simultaneously ranging and, by ADX,
    #    exceptionally trending.
    #
    #    The shape of the test is what makes that fatal rather than
    #    merely wrong. ADX >= 25 awards +8, below 25 subtracts 5. Gold
    #    reads 58-85, so the +8 fired on every pass and the -5 never
    #    did. The term had stopped discriminating and become a flat
    #    eight-point bonus on every gold score.
    #
    #    The message is kept so the reading stays visible - it is
    #    diagnostic even at weight zero - but it no longer moves the
    #    score. Set ADX_SCORE_WEIGHT back to 1.0 to reinstate exactly.
    adx_data = indicator_snapshot.get("adx", {})
    adx_value = adx_data.get("adx")
    adx_weight = float(getattr(config, "ADX_SCORE_WEIGHT", 1.0))

    if adx_value is not None:
        if adx_value >= 25:
            agreements.append(
                f"ADX {adx_value:.0f}, trend has real strength."
            )
            adjustment += 8 * adx_weight

        else:
            agreements.append(
                f"ADX {adx_value:.0f}, ranging. Move the size down."
            )
            adjustment -= 5 * adx_weight

    # 5. Volume.
    volume = indicator_snapshot.get("volume", {})

    if volume.get("assessment") == "HEAVY":
        agreements.append("Volume confirms the move.")
        adjustment += 8
    elif volume.get("assessment") == "LIGHT":
        disagreements.append("Volume is light, the move lacks conviction.")
        adjustment -= 8

    # 6. Location. A long at support is a better long.
    if bullish_setup:
        proximity = analysis.get("support_proximity", 0)

        if proximity > 0.6:
            agreements.append("Price is at support.")
            adjustment += 10
    else:
        proximity = analysis.get("resistance_proximity", 0)

        if proximity > 0.6:
            agreements.append("Price is at resistance.")
            adjustment += 10

    base = min(max(analysis.get("bullish_score" if bullish_setup else "bearish_score", 0), 0), 100)

    score = max(0, min(100, base + adjustment))

    return {
        "score": round(score, 1),
        "agreements": agreements,
        "disagreements": disagreements,
        "adjusted_bias": bias,
        "adjustment": round(adjustment, 1),
    }


# ============================================================
# CATALOGUE
# ============================================================

def catalogue():
    """
    Every pattern the bot knows, for display in the Admin panel.
    """

    return {
        "single": [
            {"name": "DOJI", "bias": "NEUTRAL", "category": "INDIFFERENCE"},
            {"name": "DRAGONFLY DOJI", "bias": "BULLISH", "category": "REVERSAL"},
            {"name": "GRAVESTONE DOJI", "bias": "BEARISH", "category": "REVERSAL"},
            {"name": "LONG-LEGGED DOJI", "bias": "NEUTRAL", "category": "INDIFFERENCE"},
            {"name": "HAMMER", "bias": "BULLISH", "category": "REVERSAL"},
            {"name": "HANGING MAN", "bias": "BEARISH", "category": "REVERSAL"},
            {"name": "SHOOTING STAR", "bias": "BEARISH", "category": "REVERSAL"},
            {"name": "INVERTED HAMMER", "bias": "BULLISH", "category": "REVERSAL"},
            {"name": "BULLISH MARUBOZU", "bias": "BULLISH", "category": "CONTINUATION"},
            {"name": "BEARISH MARUBOZU", "bias": "BEARISH", "category": "CONTINUATION"},
            {"name": "SPINNING TOP", "bias": "NEUTRAL", "category": "INDIFFERENCE"},
            {"name": "BULLISH PIN BAR", "bias": "BULLISH", "category": "REVERSAL"},
            {"name": "BEARISH PIN BAR", "bias": "BEARISH", "category": "REVERSAL"},
            {"name": "TAKER BULLISH", "bias": "BULLISH", "category": "REVERSAL"},
            {"name": "TAKER BEARISH", "bias": "BEARISH", "category": "REVERSAL"},
        ],
        "double": [
            {"name": "BULLISH ENGULFING", "bias": "BULLISH", "category": "REVERSAL"},
            {"name": "BEARISH ENGULFING", "bias": "BEARISH", "category": "REVERSAL"},
            {"name": "BULLISH HARAMI", "bias": "BULLISH", "category": "REVERSAL"},
            {"name": "BEARISH HARAMI", "bias": "BEARISH", "category": "REVERSAL"},
            {"name": "TWEEZER BOTTOM", "bias": "BULLISH", "category": "REVERSAL"},
            {"name": "TWEEZER TOP", "bias": "BEARISH", "category": "REVERSAL"},
            {"name": "PIERCING LINE", "bias": "BULLISH", "category": "REVERSAL"},
            {"name": "DARK CLOUD COVER", "bias": "BEARISH", "category": "REVERSAL"},
            {"name": "BULLISH KICKER", "bias": "BULLISH", "category": "CONTINUATION"},
            {"name": "BEARISH KICKER", "bias": "BEARISH", "category": "CONTINUATION"},
            {"name": "BULLISH BELT", "bias": "BULLISH", "category": "CONTINUATION"},
            {"name": "BEARISH BELT", "bias": "BEARISH", "category": "CONTINUATION"},
        ],
        "triple": [
            {"name": "THREE WHITE SOLDIERS", "bias": "BULLISH", "category": "REVERSAL"},
            {"name": "THREE BLACK CROWS", "bias": "BEARISH", "category": "REVERSAL"},
            {"name": "MORNING STAR", "bias": "BULLISH", "category": "REVERSAL"},
            {"name": "EVENING STAR", "bias": "BEARISH", "category": "REVERSAL"},
            {"name": "RISING THREE METHODS", "bias": "BULLISH", "category": "CONTINUATION"},
            {"name": "FALLING THREE METHODS", "bias": "BEARISH", "category": "CONTINUATION"},
            {"name": "BULLISH STICK SANDWICH", "bias": "BULLISH", "category": "REVERSAL"},
            {"name": "BEARISH STICK SANDWICH", "bias": "BEARISH", "category": "REVERSAL"},
            {"name": "THREE-STAR BULLISH", "bias": "BULLISH", "category": "REVERSAL"},
            {"name": "THREE-STAR BEARISH", "bias": "BEARISH", "category": "REVERSAL"},
        ],
    }
