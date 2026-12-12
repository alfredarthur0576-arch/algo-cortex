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

def _find_swings_fractal(candles, left=3, right=3):
    """Legacy fractal pivots (charts/pivots input; see find_swings)."""
    highs = []
    lows = []

    for i in range(left, len(candles) - right):
        window = candles[i - left: i + right + 1]
        candle = candles[i]

        if candle["high"] >= max(c["high"] for c in window):
            highs.append({
                "index": i, "price": candle["high"],
                "time": candle["time"],
                "confirmed_index": i + right, "kind": "HIGH",
            })

        if candle["low"] <= min(c["low"] for c in window):
            lows.append({
                "index": i, "price": candle["low"],
                "time": candle["time"],
                "confirmed_index": i + right, "kind": "LOW",
            })

    for seq, first, higher, lower in (
            (highs, "FIRST_HIGH", "HIGHER_HIGH", "LOWER_HIGH"),
            (lows, "FIRST_LOW", "HIGHER_LOW", "LOWER_LOW")):
        previous = None
        for pivot in seq:
            if previous is None:
                pivot["label"] = first
            elif pivot["price"] > previous["price"]:
                pivot["label"] = higher
            elif pivot["price"] < previous["price"]:
                pivot["label"] = lower
            else:
                pivot["label"] = "EQUAL_" + pivot["kind"]
            previous = pivot

    return {"highs": highs, "lows": lows}


def find_swings(candles, left=3, right=3, atr_multiple=None,
                atr_period=14):
    """
    Swing points - the ONE swing engine, two explicit modes.

    atr_multiple=None (legacy callers, charts/pivots): fractal
    windows of `left`/`right` bars, exactly as this function behaved
    before the Track B reconciliation. Chart-pattern detection was
    tuned and tested on these pivots; changing its input under it
    broke formations (verified: test_chart_patterns went 58/58 to
    38/58 when charts were pointed at the zigzag).

    atr_multiple=<float> (structure reads): ATR-threshold zigzag.
    A running extreme becomes a confirmed swing only when a later
    bar CLOSES at least atr_multiple x ATR(14) away from it in the
    opposite direction. Preregistered multiple: 1.0 (see
    docs/TRIAL_LOG.md). No look-ahead by construction: a pivot at
    index i is only emitted once its confirmation bar
    (confirmed_index > i) has printed, and truncating the series
    at any point yields exactly the pivots confirmed by then.

    Each pivot: {"index", "price", "time", "confirmed_index",
    "kind", "label"} where label is HH/LH for highs and HL/LL for
    lows against the previous pivot of the same kind (fractal mode
    sets confirmed_index = index + right).
    """
    if atr_multiple is None:
        return _find_swings_fractal(candles, left, right)

    from indicators import atr as _atr_series

    if not candles or len(candles) < atr_period + 2:
        return {"highs": [], "lows": []}

    atrs = _atr_series(candles, atr_period)
    pivots = []

    ext_high_idx, ext_high_price = 0, float(candles[0]["high"])
    ext_low_idx, ext_low_price = 0, float(candles[0]["low"])
    seeking = None  # None | "HIGH" | "LOW" (extreme being tracked)

    for i, bar in enumerate(candles):
        high_v = float(bar["high"])
        low_v = float(bar["low"])
        close_v = float(bar["close"])
        a = atrs[i] if i < len(atrs) else None

        if seeking is None:
            if high_v > ext_high_price:
                ext_high_idx, ext_high_price = i, high_v
            if low_v < ext_low_price:
                ext_low_idx, ext_low_price = i, low_v
            if a is None:
                continue
            threshold = atr_multiple * float(a)
            if close_v <= ext_high_price - threshold:
                pivots.append({
                    "index": ext_high_idx, "price": ext_high_price,
                    "time": candles[ext_high_idx]["time"],
                    "confirmed_index": i, "kind": "HIGH",
                })
                seeking = "LOW"
                ext_low_idx, ext_low_price = i, low_v
            elif close_v >= ext_low_price + threshold:
                pivots.append({
                    "index": ext_low_idx, "price": ext_low_price,
                    "time": candles[ext_low_idx]["time"],
                    "confirmed_index": i, "kind": "LOW",
                })
                seeking = "HIGH"
                ext_high_idx, ext_high_price = i, high_v

        elif seeking == "HIGH":
            if high_v > ext_high_price:
                ext_high_idx, ext_high_price = i, high_v
            if a is not None and \
                    close_v <= ext_high_price - atr_multiple * float(a):
                pivots.append({
                    "index": ext_high_idx, "price": ext_high_price,
                    "time": candles[ext_high_idx]["time"],
                    "confirmed_index": i, "kind": "HIGH",
                })
                seeking = "LOW"
                ext_low_idx, ext_low_price = i, low_v

        else:  # seeking LOW
            if low_v < ext_low_price:
                ext_low_idx, ext_low_price = i, low_v
            if a is not None and \
                    close_v >= ext_low_price + atr_multiple * float(a):
                pivots.append({
                    "index": ext_low_idx, "price": ext_low_price,
                    "time": candles[ext_low_idx]["time"],
                    "confirmed_index": i, "kind": "LOW",
                })
                seeking = "HIGH"
                ext_high_idx, ext_high_price = i, high_v

    highs = [p for p in pivots if p["kind"] == "HIGH"]
    lows = [p for p in pivots if p["kind"] == "LOW"]

    for seq, first, higher, lower in (
            (highs, "FIRST_HIGH", "HIGHER_HIGH", "LOWER_HIGH"),
            (lows, "FIRST_LOW", "HIGHER_LOW", "LOWER_LOW")):
        previous = None
        for pivot in seq:
            if previous is None:
                pivot["label"] = first
            elif pivot["price"] > previous["price"]:
                pivot["label"] = higher
            elif pivot["price"] < previous["price"]:
                pivot["label"] = lower
            else:
                pivot["label"] = "EQUAL_" + pivot["kind"]
            previous = pivot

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


def scan_breaks(candles, atr_multiple=1.0):
    """
    Every BOS/CHoCH break in a series, in bar order (display use).

    A break fires on the first bar whose CLOSE is beyond the last
    confirmed swing in the trend direction (BOS) or against it
    (CHoCH); consecutive bars beyond the same swing are one event.
    Swings are only used from their confirmation bar onward, so a
    truncated series yields exactly the breaks confirmed by then.
    Returns [{index, kind, direction, level, time}].
    """
    if not candles or len(candles) < 16:
        return []

    swings = find_swings(candles, atr_multiple=atr_multiple)
    all_pivots = sorted(
        swings["highs"] + swings["lows"],
        key=lambda p: p["confirmed_index"])

    events = []
    confirmed_highs = []
    confirmed_lows = []
    ptr = 0
    beyond_high = False
    beyond_low = False

    for i, bar in enumerate(candles):
        while ptr < len(all_pivots) \
                and all_pivots[ptr]["confirmed_index"] <= i:
            pivot = all_pivots[ptr]
            if pivot["kind"] == "HIGH":
                confirmed_highs.append(pivot)
            else:
                confirmed_lows.append(pivot)
            ptr += 1

        if len(confirmed_highs) < 2 or len(confirmed_lows) < 2:
            continue

        reading = classify_trend({
            "highs": confirmed_highs, "lows": confirmed_lows})
        trend = reading.get("trend")
        close = float(bar["close"])
        last_high = confirmed_highs[-1]["price"]
        last_low = confirmed_lows[-1]["price"]

        if close > last_high:
            if not beyond_high:
                kind = "BOS" if trend in ("UPTREND", "UNDEFINED") \
                    else "CHoCH"
                events.append({
                    "index": i, "kind": kind, "direction": "BULLISH",
                    "level": last_high, "time": bar["time"],
                })
            beyond_high = True
        else:
            beyond_high = False

        if close < last_low:
            if not beyond_low:
                kind = "BOS" if trend == "DOWNTREND" else "CHoCH"
                events.append({
                    "index": i, "kind": kind, "direction": "BEARISH",
                    "level": last_low, "time": bar["time"],
                })
            beyond_low = True
        else:
            beyond_low = False

    return events


# ============================================================
# FULL READ
# ============================================================

def read_structure(candles, atr_multiple=1.0):
    """
    Everything structural in one call, from the ATR zigzag engine.

    Output keys are the historical ones (trend, swings, bos, choch)
    plus the labelled pivots themselves under "pivots".
    """
    if not candles or len(candles) < 16:
        return {
            "available": False,
            "trend": "UNDEFINED",
            "description": "Not enough candles to read structure.",
            "swings": {"highs": [], "lows": []},
            "pivots": [],
            "bos": None,
            "choch": None,
        }

    swings = find_swings(candles, atr_multiple=atr_multiple)
    structure = classify_trend(swings)
    breaks = detect_breaks(candles, swings, structure)

    pivots = sorted(
        swings["highs"] + swings["lows"], key=lambda p: p["index"])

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
        "pivots": pivots[-10:],
        "bos": breaks["bos"],
        "choch": breaks["choch"],
        "candle_count": len(candles),
        "atr_multiple": atr_multiple,
    }


_TREND_SIGN = {"UPTREND": 1.0, "DOWNTREND": -1.0}


def read_structure_multi(candles_by_timeframe, timeframes=("D1", "H4", "H1"),
                         atr_multiple=1.0):
    """
    Per-timeframe structure reads plus the alignment score.

    Alignment = (2*D1 + 2*H4 + 1*H1 signed trends) / 5, each +1 for
    UPTREND, -1 for DOWNTREND, 0 otherwise (preregistered weights).
    """
    out = {}
    weighted = {"D1": 2.0, "H4": 2.0, "H1": 1.0}
    total = 0.0
    weight_sum = 0.0

    for tf in timeframes:
        series = (candles_by_timeframe or {}).get(tf) or []
        if not series:
            continue
        reading = read_structure(series, atr_multiple=atr_multiple)
        out[tf] = reading
        weight = weighted.get(tf, 1.0)
        total += weight * _TREND_SIGN.get(reading.get("trend"), 0.0)
        weight_sum += weight

    out["_alignment"] = round(total / weight_sum, 3) if weight_sum else 0.0
    return out
