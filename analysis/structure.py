"""
Analysis - Market Structure
===========================

Reads higher highs, higher lows, and the break of structure events
that tell you a trend has actually changed rather than merely
paused.

Terms, defined once
-------------------
HIGHER HIGH   a swing high above the previous swing high
HIGHER LOW    a swing low above the previous swing low
              Together: uptrend.
LOWER HIGH    a swing high below the previous swing high
LOWER LOW     a swing low below the previous swing low
              Together: downtrend.

BOS   Break of Structure. Price closes beyond the last swing point
      in the direction of the trend. A continuation signal, and
      often a retest opportunity.

CHoCH Change of Character. Price breaks the most recent swing point
      AGAINST the prevailing trend. The first warning that the
      trend may be ending. This is the single most useful early
      reversal signal, and the old engine had nothing like it.
"""

import config


# ============================================================
# SWING DETECTION
# ============================================================

def find_swings(candles, left=3, right=3):
    """
    Fractal swing points.

    A swing high needs `right` bars after it that do not exceed it,
    which is why the newest few bars can never be confirmed swings.
    That is correct behaviour, not a bug: you cannot know a high is
    a high until price has moved away from it.
    """
    highs = []
    lows = []

    for i in range(left, len(candles) - right):
        window = candles[i - left: i + right + 1]

        candle = candles[i]

        if candle["high"] >= max(c["high"] for c in window):
            highs.append({
                "index": i,
                "price": candle["high"],
                "time": candle["time"],
            })

        if candle["low"] <= min(c["low"] for c in window):
            lows.append({
                "index": i,
                "price": candle["low"],
                "time": candle["time"],
            })

    return {"highs": highs, "lows": lows}


# ============================================================
# TREND CLASSIFICATION
# ============================================================

def _direction(swings, greater_is_up=True, lookback=4):
    """
    Compare the most recent swing against the one before it, walking
    further back while they tie.

    Returns True for the "up" direction (higher highs / higher lows),
    False for "down", and None when the swings are flat and there is
    nothing to conclude.

    Real markets produce equal consecutive swings constantly. A flat
    pair is genuinely uninformative and is reported as None so the
    caller can treat it as ranging rather than guessing.
    """
    if len(swings) < 2:
        return None

    last = swings[-1]["price"]
    previous = swings[-2]["price"]

    if last != previous:
        rising = last > previous
        return rising if greater_is_up else not rising

    # Tied. Look further back for a real signal.
    for i in range(3, min(lookback + 1, len(swings)) + 1):
        candidate = swings[-i]["price"]
        reference = swings[-i - 1]["price"] if len(swings) > i else None

        if reference is None or candidate == reference:
            continue

        rising = candidate > reference
        return rising if greater_is_up else not rising

    return None


def _recent_directions(swings, count=4):
    """
    Direction of the last `count` swing-to-swing steps, each -1, 0,
    or 1. Ties count as 0 so they neither confirm nor contradict.
    """
    steps = []

    for i in range(1, min(count, len(swings) - 1) + 1):
        current = swings[-i]["price"]
        previous = swings[-i - 1]["price"]

        if current > previous:
            steps.append(1)
        elif current < previous:
            steps.append(-1)
        else:
            steps.append(0)

    return steps


def classify_trend(swings):
    """
    Uptrend, downtrend, or ranging, from the last two confirmed
    swings of each type.

    Ties are treated as continuation, not reversal. Two consecutive
    bars making the same high is extremely common in a rising market
    and says nothing bearish about it. Reading a strict `>` here
    makes a clean uptrend classify as a downtrend, which is exactly
    the kind of sign error that inverts every downstream decision.

    The comparison also steps back further when the last two swings
    tie, so a run of equal highs does not mask the broader
    direction.
    """
    highs = swings["highs"]
    lows = swings["lows"]

    if len(highs) < 2 or len(lows) < 2:
        return {
            "trend": "UNDEFINED",
            "description": "Not enough confirmed swings yet.",
            "higher_highs": False,
            "higher_lows": False,
        }

    higher_highs = _direction(highs, greater_is_up=True)
    higher_lows = _direction(lows, greater_is_up=True)

    # A single pair of swings says very little. In a choppy market
    # two bars of decline produce a "lower high and lower low" and
    # the whole thing gets labelled a downtrend, which is why
    # classify_trend used to read DOWNTREND on a market whose ADX was
    # 15. Averaging the last few swing pairs damps that noise.
    high_votes = _recent_directions(highs)
    low_votes = _recent_directions(lows)

    if high_votes:
        net_highs = sum(high_votes)
        higher_highs = (
            True if net_highs > 0 else False if net_highs < 0 else higher_highs
        )

    if low_votes:
        net_lows = sum(low_votes)
        higher_lows = (
            True if net_lows > 0 else False if net_lows < 0 else higher_lows
        )

    last_high = highs[-1]
    previous_high = highs[-2]
    last_low = lows[-1]
    previous_low = lows[-2]

    # None means the swings were flat, which is genuinely
    # uninformative. Treat a flat reading as ranging rather than
    # letting a None fall through a truthiness check and land in
    # the "downtrend" branch.
    if higher_highs is None and higher_lows is None:
        trend = "RANGE"
        description = (
            "Swings are flat. No directional structure to trade yet."
        )
    elif higher_highs and higher_lows:
        trend = "UPTREND"
        description = "Making higher highs and higher lows."
    elif higher_highs is False and higher_lows is False:
        trend = "DOWNTREND"
        description = "Making lower highs and lower lows."
    elif higher_highs and not higher_lows:
        trend = "BROADENING"
        description = (
            "Higher highs but lower lows. Expanding range, "
            "direction undecided."
        )
    else:
        trend = "NARROWING"
        description = (
            "Lower highs but higher lows. Contracting range, "
            "often precedes a breakout."
        )

    return {
        "trend": trend,
        "description": description,
        "higher_highs": higher_highs,
        "higher_lows": higher_lows,
        "last_high": last_high,
        "previous_high": previous_high,
        "last_low": last_low,
        "previous_low": previous_low,
    }


# ============================================================
# STRUCTURE BREAKS
# ============================================================

def detect_breaks(candles, swings, structure):
    """
    Find the most recent break of structure and the most recent
    change of character.
    """
    if not candles:
        return {"bos": None, "choch": None}

    last_close = candles[-1]["close"]

    bos = None
    choch = None

    trend = structure.get("trend", "UNDEFINED")

    last_high = structure.get("last_high")
    last_low = structure.get("last_low")

    # Break above the last swing high.
    if last_high and last_close > last_high["price"]:
        event = {
            "type": "BOS",
            "direction": "BULLISH",
            "level": last_high["price"],
            "description": (
                f"Price closed above the last swing high at "
                f"{last_high['price']:.5f}. The trend has continuation."
            ),
        }

        if trend in ("UPTREND", "UNDEFINED"):
            bos = event
        else:
            choch = {**event, "type": "CHoCH"}

    # Break below the last swing low.
    if last_low and last_close < last_low["price"]:
        event = {
            "type": "BOS",
            "direction": "BEARISH",
            "level": last_low["price"],
            "description": (
                f"Price closed below the last swing low at "
                f"{last_low['price']:.5f}. The trend has continuation."
            ),
        }

        if trend == "DOWNTREND":
            bos = event
        else:
            choch = {**event, "type": "CHoCH"}

    return {"bos": bos, "choch": choch}


# ============================================================
# FULL READ
# ============================================================

def read_structure(candles, left=3, right=3):
    """
    Everything structural in one call.
    """
    if not candles or len(candles) < ((left + right) * 2) + 1:
        return {
            "available": False,
            "trend": "UNDEFINED",
            "description": "Not enough candles to read structure.",
            "swings": {"highs": [], "lows": []},
            "bos": None,
            "choch": None,
        }

    swings = find_swings(candles, left, right)
    structure = classify_trend(swings)
    breaks = detect_breaks(candles, swings, structure)

    return {
        "available": True,
        "trend": structure["trend"],
        "description": structure["description"],
        "higher_highs": structure.get("higher_highs"),
        "higher_lows": structure.get("higher_lows"),
        "last_high": structure.get("last_high"),
        "last_low": structure.get("last_low"),
        "swings": {
            "highs": swings["highs"][-5:],
            "lows": swings["lows"][-5:],
        },
        "bos": breaks["bos"],
        "choch": breaks["choch"],
        "candle_count": len(candles),
    }
