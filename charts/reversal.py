"""
Chart Patterns - Reversal Formations
====================================

Double top, double bottom, head and shoulders, inverse head and
shoulders.

Specification
-------------

Taken from the GoodCrypto chart-patterns reference the user supplied,
which is the same source the existing knowledge library draws on.

DOUBLE TOP  (page 4, "overbought conditions and tests the resistance
            zone twice. After the second rejection, a double top
            trading pattern is formed. The price breaks support and
            gives way to a sell signal. Your short target price will
            be the difference from the support to the resistance.")

DOUBLE BOTTOM (page 5, "price following a downtrend and finding
            support. The price tests this support 2 more times,
            forming the double bottom chart pattern... A significant
            bounce allows the price to break out of the resistance
            and reverse the trend. The first take profit target should
            be of the same height as the distance between the
            support and resistance zones.")

That target rule is the standard measured move: subtract the neckline
from the extreme for a double top, add it for a double bottom. It is
implemented here as `projected_target` and is reported, not acted on.

What "reject rather than report" means here
------------------------------------------

Every one of these formations can be found in almost any price series
if you look hard enough. Two peaks within 0.5% of each other, with a
trough between them, exist constantly in a ranging market and mean
nothing.

So each formation is tested against the tolerances in config before
it is scored, and the score itself can still reject it. The detector
is built to say "nothing here" far more often than it says something.
A detector that always finds a double top has not been tested, it has
been tuned until it agreed with its author.

Nothing here places a trade
---------------------------

This module is not imported by core/signals.py and never will be
without a deliberate decision. Detected formations are reported on
the analysis payload and shown on the dashboard. They carry no weight
in the score, and the signal threshold stays where it is.
"""

import config

from charts import pivots as _pivots
from charts import quality as _quality


# ============================================================
# GEOMETRY HELPERS
# ============================================================

def _spread(sequence):
    """Total price range covered by a list of pivots."""
    prices = [p["price"] for p in sequence]

    if len(prices) < 2:
        return 0.0

    return max(prices) - min(prices)


def _separation_atr(first, second, atr):
    """
    Price distance between two pivots, in ATRs.

    Deliberately the PRICE gap and not the bar gap. The bar gap was
    what this function originally returned, divided by an ATR, which
    divided a count by a price: ten bars on an instrument with an ATR
    of 0.0013 came out as 7,600 "ATRs of separation". Nothing rejected
    that, because the resulting score still landed above the floor —
    a wrong number in a component nobody sanity-checks is worse than
    no component.
    """
    if not atr or atr <= 0:
        return 0.0

    return abs(second["price"] - first["price"]) / atr


def _bars_apart_ok(first, second):
    """
    Are two pivots separated by a plausible distance?

    Both a floor and a ceiling. The floor is what stops a three-bar
    wiggle being read as a formation: without it a sawtooth range
    yields a "double top" on every other bar, which is arithmetically
    correct and completely useless. The ceiling stops a detector
    calling a quarter of the chart one structure.

    The floor is in bars rather than ATRs deliberately. Volatility
    scaling is right for price distances and wrong for time: a
    formation needs a number of candles to exist at all, whatever the
    instrument's volatility.
    """
    separation = abs(second["index"] - first["index"])

    return (
        config.CHART_MIN_SEPARATION_BARS
        <= separation
        <= config.CHART_MAX_PIVOT_SEPARATION_BARS
    )


def _neckline_between(pivot_a, pivot_b, candles, is_high):
    """
    The line through the troughs separating the peaks.

    For a double top the neckline is the low between the two highs;
    for a double bottom, the high between the two lows. A single
    intermediate pivot is the textbook case and the one implemented
    here. With no trough between the peaks there is no line to break
    and therefore no formation, which is checked by the callers.

    `slope_atr` is the tilt across the formation in ATRs, which the
    quality scorer needs and which a two-point line cannot express on
    its own.
    """
    start = min(pivot_a["index"], pivot_b["index"])
    end = max(pivot_a["index"], pivot_b["index"])

    segment = candles[start:end + 1]

    if not segment:
        return None

    if is_high:
        level = min(c["low"] for c in segment)
    else:
        level = max(c["high"] for c in segment)

    bar_span = max(1, end - start)

    # Fit the line through the extreme pivots that bound the trough.
    extremes = [c for c in segment if (
        c["low"] == level if is_high else c["high"] == level
    )]

    slope_atr = 0.0

    if len(extremes) >= 2 and _pivots.average_true_range(candles):
        atr = _pivots.average_true_range(candles)
        delta = abs(extremes[-1]["close"] - extremes[0]["close"])
        slope_atr = delta / atr / bar_span

    return {
        "level": level,
        "slope_atr": slope_atr,
        "start_index": start,
        "end_index": end,
    }


def _breakout_status(candles, neckline, direction, formation_end):
    """
    Has price broken the neckline since the formation completed?

    A break is confirmed on a CLOSE beyond the line, not an intrabar
    wick. A wick through a level that closes back inside it is the
    single most common way a formation gets "confirmed" and then
    immediately invalidated, and treating it as a signal produces a
    run of losing reversals.
    """
    if not candles or neckline is None:
        return {
            "broken": False,
            "confirmed": False,
            "bars_since": None,
            "note": "No candles after the formation to check.",
        }

    level = neckline["level"]

    since = candles[formation_end + 1:] or []

    for offset, candle in enumerate(since):
        if direction == "BEARISH" and candle["close"] < level:
            return {
                "broken": True,
                "confirmed": True,
                "bars_since": offset,
                "index": formation_end + 1 + offset,
                "close": candle["close"],
                "note": "Closed below the neckline.",
            }

        if direction == "BULLISH" and candle["close"] > level:
            return {
                "broken": True,
                "confirmed": True,
                "bars_since": offset,
                "index": formation_end + 1 + offset,
                "close": candle["close"],
                "note": "Closed above the neckline.",
            }

    return {
        "broken": False,
        "confirmed": False,
        "bars_since": len(since),
        "note": (
            "Price has not closed beyond the neckline since the "
            "formation completed."
        ),
    }


def _prior_touches(candidates, pivot, atr):
    """
    How many earlier pivots sat at this same level, recently.

    A double top is the first rejection at a level. Counting the
    earlier touches separates that from a range price has been
    bouncing between all week, which is geometrically identical and
    commercially the opposite: the sixth touch of a level is not news.

    This is what stops a sawtooth from reporting a fresh reversal on
    every cycle. The last cycle of such a range genuinely is an
    unconfirmed double top by every geometric rule, and without this
    check it scores in the eighties.
    """
    if not atr or atr <= 0:
        return 0

    tolerance = config.CHART_SHOULDER_SYMMETRY * abs(pivot["price"]) * 0.25
    window_start = pivot["index"] - config.CHART_TOUCH_LOOKBACK_BARS

    return sum(
        1 for other in candidates
        if other["index"] < pivot["index"]
        and other["index"] >= window_start
        and abs(other["price"] - pivot["price"]) <= tolerance
    )


def _projected_target(direction, neckline, extreme):
    """
    Measured move: the neckline plus or minus the formation's height.

    The height is the distance from the extreme to the neckline, and
    the target continues in the direction the formation points. A
    bearish formation measures DOWN from the neckline, a bullish one
    measures UP.

    Adding in both cases produced a double top whose "target" sat above
    its own peaks, which is a target that says price is going
    somewhere it already went.
    """
    level = neckline["level"]

    height = abs(level - extreme)

    if direction == "BEARISH":
        return level - height

    return level + height


# ============================================================
# DOUBLE TOP / DOUBLE BOTTOM
# ============================================================

def _double(candles, pivot_set, direction, keep_best=True):
    """
    Shared logic. `direction` BEARISH finds a double top using two
    highs and the trough between them; BULLISH finds a double bottom.
    """
    key = "highs" if direction == "BEARISH" else "lows"
    opposite = "lows" if direction == "BEARISH" else "highs"

    candidates = pivot_set.get(key) or []
    troughs = pivot_set.get(opposite) or []

    name = "DOUBLE TOP" if direction == "BEARISH" else "DOUBLE BOTTOM"

    rejections = []
    best = None
    found = []

    # Walk consecutive same-side pivots. Consecutive rather than all
    # combinations, because the two peaks of a double top are
    # neighbours: allowing arbitrary pairs finds "double tops" whose
    # peaks are 40 bars apart with four other peaks in between.
    for i in range(len(candidates) - 1):
        peak_a = candidates[i]
        peak_b = candidates[i + 1]

        if not _bars_apart_ok(peak_a, peak_b):
            rejections.append(
                f"{name}: peaks at bars {peak_a['index']} and "
                f"{peak_b['index']} are not separated by a usable "
                f"distance."
            )
            continue

        # Peaks must be level — measured against the formation's own
        # height, not against the absolute price.
        #
        # Comparing them to the price was the single largest hole in
        # this detector. Two peaks at 110.00 and 105.50 differ by 4%,
        # which sailed through a 20%-of-price tolerance, and they are
        # not a double top at all: they are a downtrend's two lower
        # highs, which is the exact thing a double top is not.
        #
        # Relative to the formation's height the same pair is 69% of
        # the way from neckline to peak, and is refused. The
        # comparison also becomes scale-free, so the same tolerance
        # means the same thing on EUR/USD and on Bitcoin.
        difference = abs(peak_a["price"] - peak_b["price"])

        rough_height = abs(
            max(peak_a["price"], peak_b["price"])
            - min(peak_a["price"], peak_b["price"])
        )

        provisional_low = (
            min(
                t["price"] for t in troughs
                if peak_a["index"] < t["index"] < peak_b["index"]
            )
            if any(
                peak_a["index"] < t["index"] < peak_b["index"]
                for t in troughs
            ) else None
        )

        if provisional_low is not None:
            rough_height = abs(
                max(peak_a["price"], peak_b["price"]) - provisional_low
            )

        if rough_height > 0:
            level_ratio = difference / rough_height
        else:
            level_ratio = float("inf")

        if level_ratio > config.CHART_SHOULDER_SYMMETRY:
            rejections.append(
                f"{name}: the peaks sit {level_ratio:.0%} of the "
                f"formation's height apart, above the "
                f"{config.CHART_SHOULDER_SYMMETRY:.0%} tolerance. "
                f"That is a trend, not a double top."
            )
            continue

        # The trough between them.
        trough = next(
            (
                t for t in troughs
                if peak_a["index"] < t["index"] < peak_b["index"]
            ),
            None,
        )

        if trough is None:
            rejections.append(
                f"{name}: no trough between the two peaks at bars "
                f"{peak_a['index']} and {peak_b['index']}."
            )
            continue

        neckline = _neckline_between(
            peak_a, peak_b, candles, is_high=(direction == "BEARISH")
        )

        if neckline is None:
            continue

        formation = [peak_a, trough, peak_b]

        extreme = (
            max(peak_a["price"], peak_b["price"])
            if direction == "BEARISH"
            else min(peak_a["price"], peak_b["price"])
        )

        height = abs(extreme - neckline["level"])
        atr = pivot_set.get("atr")

        height_atr = (height / atr) if atr else 0.0

        if height_atr < config.CHART_MIN_HEIGHT_ATR:
            rejections.append(
                f"{name}: formation is {height_atr:.1f} ATR tall, under "
                f"the {config.CHART_MIN_HEIGHT_ATR} minimum."
            )
            continue

        formation_end = peak_b["index"]

        touches = max(
            _prior_touches(candidates, peak_a, pivot_set.get("atr")),
            _prior_touches(candidates, peak_b, pivot_set.get("atr")),
        )

        if touches > config.CHART_MAX_PRIOR_TOUCHES:
            rejections.append(
                f"{name}: this level has already been tested "
                f"{touches} times in the last "
                f"{config.CHART_TOUCH_LOOKBACK_BARS} bars. A "
                f"formation needs a level being rejected for the first "
                f"time; the nth touch of a range is not a reversal."
            )
            continue

        breakout = _breakout_status(
            candles, neckline, direction, formation_end
        )

        # A formation price walked away from is history. Refusing it
        # outright is what stops a sawtooth range from reporting a
        # "double top" on every other cycle: the shape is genuinely
        # there, but it is not a setup and never was going to be one.
        if (
            not breakout.get("confirmed")
            and (breakout.get("bars_since") or 0)
            > config.CHART_MAX_BARS_SINCE_FORMATION
        ):
            rejections.append(
                f"{name}: formed at bar {formation_end} and price has "
                f"not broken the neckline in "
                f"{breakout.get('bars_since')} bars. That is a shape in "
                f"history, not a formation in progress."
            )
            continue

        formation_bars = formation_end - peak_a["index"]

        components = {
            "geometry": _quality.geometry_score(
                height_atr, formation_bars
            ),
            "symmetry": _quality.symmetry_score(
                peak_a["price"], peak_b["price"]
            ),
            "neckline": _quality.neckline_score(
                neckline, peak_a, peak_b, atr or 0
            ),
            "breakout": _quality.breakout_score(breakout),
            "volume": _quality.volume_score(
                candles, formation, direction
            ),
            "context": _quality.context_score(
                _trend_hint(pivot_set, direction, formation_end),
                direction,
                formation_bars,
                atr,
            ),
        }

        verdict = _quality.assemble(components)

        if verdict["rejected"]:
            rejections.append(
                f"{name}: quality {verdict['score']} below the "
                f"{_quality.REJECT_BELOW} floor "
                f"(weakest: {verdict['weakest_component']})."
            )
            continue

        result = {
            "name": name,
            "direction": direction,
            "pivots": [
                {k: p[k] for k in ("index", "price", "time")}
                for p in formation
            ],
            "peaks": [
                {k: p[k] for k in ("index", "price", "time")}
                for p in (peak_a, peak_b)
            ],
            "trough": {k: trough[k] for k in ("index", "price", "time")},
            "neckline": round(neckline["level"], 8),
            "neckline_slope_atr": round(neckline["slope_atr"], 3),
            "extreme": extreme,
            "height": round(height, 8),
            "height_atr": round(height_atr, 2),
            "quality": verdict,
            "breakout": breakout,
            "projected_target": round(
                _projected_target(direction, neckline, extreme), 8
            ),
            "target_basis": (
                "Measured move: the neckline plus the formation's "
                "height, per the reference deck."
            ),
            "formation_bars": formation_bars,
            "trading": False,
            "note": (
                "Detection only. This is not wired into signal "
                "generation and places no trade."
            ),
        }

        found.append(result)

        if keep_best and (
            best is None
            or result["quality"]["score"] > best["quality"]["score"]
        ):
            best = result

    if best is None and found:
        best = found[0]

    if keep_best:
        if best is None and rejections:
            best = {
                "name": name,
                "rejected_formations": rejections[:4],
            }

        return best

    # Every qualifying formation, not just the strongest. detect()
    # deliberately returns one per type, because a dashboard wants to
    # know what is happening now; a backtest needs the whole history
    # and gets one formation out of fifty thousand bars otherwise.
    return {"name": name, "found": found, "rejections": rejections}


# ============================================================
# HEAD AND SHOULDERS
# ============================================================

def _head_and_shoulders(candles, pivot_set, direction,
                        keep_best=True):
    """
    Five pivots: left shoulder, head, right shoulder, and the two
    troughs that form the neckline.

    The distinguishing constraint against a triple top is the head:
    it must stand clear of both shoulders. Without that check this
    function is a triple-top detector wearing a different name, since
    three similar peaks with two troughs between them is the same
    geometry.
    """
    key = "highs" if direction == "BEARISH" else "lows"
    opposite = "lows" if direction == "BEARISH" else "highs"

    peaks = pivot_set.get(key) or []
    troughs = pivot_set.get(opposite) or []

    name = (
        "HEAD AND SHOULDERS"
        if direction == "BEARISH" else "INVERSE HEAD AND SHOULDERS"
    )

    rejections = []
    best = None
    found = []

    for i in range(len(peaks) - 2):
        shoulder_a, head, shoulder_b = peaks[i], peaks[i + 1], peaks[i + 2]

        if not (
            shoulder_a["index"] < head["index"] < shoulder_b["index"]
        ):
            continue

        # The head must dominate, or this is a triple top.
        #
        # Measured against the distance from the shoulders down to the
        # neckline, not against the absolute price. A head that clears
        # the shoulders by 2% of 1,100 is 22 pips of structure, which
        # on a formation 60 pips tall is over a third of it and a
        # perfectly good head; the same 2% on a 4,000 formation is 80
        # pips and nothing at all. Scaling by price silently made the
        # test stricter on cheap instruments.
        excess = config.CHART_HEAD_MIN_EXCESS

        neck_a = next(
            (
                t for t in troughs
                if shoulder_a["index"] < t["index"] < head["index"]
            ),
            None,
        )
        neck_b = next(
            (
                t for t in troughs
                if head["index"] < t["index"] < shoulder_b["index"]
            ),
            None,
        )

        if neck_a is None or neck_b is None:
            rejections.append(
                f"{name}: needs a trough on each side of the head at "
                f"bar {head['index']} to form a neckline."
            )
            continue

        neckline_level = (neck_a["price"] + neck_b["price"]) / 2.0

        if direction == "BEARISH":
            shoulder_level = max(
                shoulder_a["price"], shoulder_b["price"]
            )
            stand = abs(shoulder_level - neckline_level)
            clear = head["price"] - shoulder_level
        else:
            shoulder_level = min(
                shoulder_a["price"], shoulder_b["price"]
            )
            stand = abs(neckline_level - shoulder_level)
            clear = shoulder_level - head["price"]

        head_excess = (clear / stand) if stand > 0 else 0.0

        if head_excess < excess:
            rejections.append(
                f"{name}: head at bar {head['index']} stands only "
                f"{head_excess:.1%} clear of the shoulders, under the "
                f"{excess:.0%} needed to distinguish it from a "
                f"triple top."
            )
            continue

        if not _bars_apart_ok(shoulder_a, head):
            continue

        if not _bars_apart_ok(head, shoulder_b):
            continue

        # neck_a, neck_b and neckline_level were found above, before the
        # head test, because the head test needs the neckline to know
        # how tall the formation is.
        neckline = {
            "level": neckline_level,
            "slope_atr": 0.0,
            "start_index": neck_a["index"],
            "end_index": neck_b["index"],
        }

        formation = [
            shoulder_a, neck_a, head, neck_b, shoulder_b
        ]

        extreme = head["price"]

        height = abs(extreme - neckline_level)
        atr = pivot_set.get("atr")
        height_atr = (height / atr) if atr else 0.0

        if height_atr < config.CHART_MIN_HEIGHT_ATR:
            rejections.append(
                f"{name}: formation is {height_atr:.1f} ATR tall, under "
                f"the {config.CHART_MIN_HEIGHT_ATR} minimum."
            )
            continue

        formation_end = shoulder_b["index"]

        breakout = _breakout_status(
            candles, neckline, direction, formation_end
        )

        if (
            not breakout.get("confirmed")
            and (breakout.get("bars_since") or 0)
            > config.CHART_MAX_BARS_SINCE_FORMATION
        ):
            rejections.append(
                f"{name}: formed at bar {formation_end} and price has "
                f"not broken the neckline in "
                f"{breakout.get('bars_since')} bars. That is a shape in "
                f"history, not a formation in progress."
            )
            continue

        formation_bars = formation_end - shoulder_a["index"]

        components = {
            "geometry": _quality.geometry_score(
                height_atr, formation_bars
            ),
            "symmetry": _quality.symmetry_score(
                shoulder_a["price"], shoulder_b["price"]
            ),
            "neckline": _quality.neckline_score(
                neckline, neck_a, neck_b, atr or 0
            ),
            "breakout": _quality.breakout_score(breakout),
            "volume": _quality.volume_score(
                candles, formation, direction
            ),
            "context": _quality.context_score(
                _trend_hint(pivot_set, direction, formation_end),
                direction,
                formation_bars,
                atr,
            ),
        }

        verdict = _quality.assemble(components)

        if verdict["rejected"]:
            rejections.append(
                f"{name}: quality {verdict['score']} below the "
                f"{_quality.REJECT_BELOW} floor "
                f"(weakest: {verdict['weakest_component']})."
            )
            continue

        breakout = _breakout_status(
            candles, neckline, direction, formation_end
        )

        result = {
            "name": name,
            "direction": direction,
            "pivots": [
                {k: p[k] for k in ("index", "price", "time")}
                for p in formation
            ],
            "shoulders": [
                {k: shoulder_a[k] for k in ("index", "price", "time")},
                {k: shoulder_b[k] for k in ("index", "price", "time")},
            ],
            "head": {k: head[k] for k in ("index", "price", "time")},
            "neckline_points": [
                {k: neck_a[k] for k in ("index", "price", "time")},
                {k: neck_b[k] for k in ("index", "price", "time")},
            ],
            "neckline": round(neckline_level, 8),
            "neckline_slope_atr": 0.0,
            "head_excess": round(head_excess, 4),
            "extreme": extreme,
            "height": round(height, 8),
            "height_atr": round(height_atr, 2),
            "quality": verdict,
            "breakout": breakout,
            "projected_target": round(
                _projected_target(direction, neckline, extreme), 8
            ),
            "target_basis": (
                "Measured move from the neckline, per the reference "
                "deck's cup-and-handle and double-pattern rule."
            ),
            "formation_bars": formation_end - shoulder_a["index"],
            "trading": False,
            "note": (
                "Detection only. This is not wired into signal "
                "generation and places no trade."
            ),
        }

        found.append(result)

        if keep_best and (
            best is None
            or result["quality"]["score"] > best["quality"]["score"]
        ):
            best = result

    if best is None and found:
        best = found[0]

    if keep_best:
        if best is None and rejections:
            best = {
                "name": name,
                "rejected_formations": rejections[:4],
            }

        return best

    # Every qualifying formation, not just the strongest. detect()
    # deliberately returns one per type, because a dashboard wants to
    # know what is happening now; a backtest needs the whole history
    # and gets one formation out of fifty thousand bars otherwise.
    return {"name": name, "found": found, "rejections": rejections}


# ============================================================
# CONTEXT
# ============================================================

def _trend_hint(pivot_set, pattern_direction, cutoff=None):
    """
    Trend from the pivots, read loosely.

    Reuses analysis.structure for the answer rather than adding a
    second trend definition, so the context score cannot disagree with
    the trend the rest of the analysis reports.

    `cutoff` truncates the pivot set to bars at or before the given
    index. This is not an optimisation: without it, a formation's
    context is scored against the trend as it stands at the END of the
    series, which is hindsight. In a backtest that is a lookahead bias
    and it inflates the result, because the detector gets to know how
    the market developed before deciding what the context was when the
    pattern appeared. It was found by the backtester being written,
    not by the backtester reporting it.
    """
    highs = pivot_set.get("highs") or []
    lows = pivot_set.get("lows") or []

    if cutoff is not None:
        highs = [p for p in highs if p["index"] <= cutoff]
        lows = [p for p in lows if p["index"] <= cutoff]

    try:
        from analysis import structure as _s

        verdict = _s.classify_trend({"highs": highs, "lows": lows})

        return verdict.get("trend")

    except Exception:
        return None


# ============================================================
# ENTRY POINTS
# ============================================================

def detect(candles, prominence_atr=None):
    """
    All four reversal formations, best first.

    Returns a dict with a `formations` list (possibly empty) and a
    `rejected` list explaining what was considered and refused. The
    rejections are kept deliberately: a detector that reports nothing
    and gives no reason is indistinguishable from one that is not
    running.
    """
    empty = {
        "available": False,
        "formations": [],
        "rejected": [],
        "pivot_count": 0,
        "note": (
            "Detection only. Nothing here affects a trade decision."
        ),
    }

    if not candles or len(candles) < 25:
        return empty | {
            "rejected": [
                "Not enough candles. A reversal formation spans tens "
                "of bars, so 25 is the shortest window that can "
                "contain one."
            ],
        }

    pivot_set = _pivots.find_pivots(
        candles,
        left=config.PIVOT_LEFT_BARS,
        right=config.PIVOT_RIGHT_BARS,
        prominence_atr=(
            prominence_atr
            if prominence_atr is not None
            else config.PIVOT_PROMINENCE_ATR
        ),
    )

    found = []
    rejected = []

    for direction in ("BEARISH", "BULLISH"):
        double = _double(candles, pivot_set, direction)

        if double:
            if double.get("rejected_formations"):
                rejected.extend(double["rejected_formations"])
            else:
                found.append(double)

        shoulders = _head_and_shoulders(
            candles, pivot_set, direction
        )

        if shoulders:
            if shoulders.get("rejected_formations"):
                rejected.extend(shoulders["rejected_formations"])
            else:
                found.append(shoulders)

    found.sort(
        key=lambda f: -(f["quality"]["score"] or 0),
    )

    return {
        "available": True,
        "formations": found,
        "rejected": rejected[:8],
        "pivot_count": (
            len(pivot_set["highs"]) + len(pivot_set["lows"])
        ),
        "atr": round(pivot_set["atr"], 8) if pivot_set["atr"] else None,
        "note": (
            "Detection only. Nothing here affects a trade decision, "
            "and the signal threshold is unchanged."
        ),
    }


def detect_all(candles, prominence_atr=None):
    """
    Every qualifying formation in the history, not just the best.

    detect() is built for a dashboard: it answers "what is happening
    now", so it keeps the single strongest double top and the single
    strongest head and shoulders and discards the rest.

    That is wrong for measurement. Run against fifty thousand bars of
    M15 gold it returned three formations in total, because it was
    reporting the best of each kind rather than each one that occurred.
    Any expectancy computed from that would describe three selected
    outliers instead of the pattern's actual record.

    Same filters, same scoring, same parameters. The only difference
    is that nothing is discarded for being outranked.
    """
    if not candles or len(candles) < 25:
        return {
            "available": False,
            "formations": [],
            "rejected": [],
            "atr": None,
        }

    pivot_set = _pivots.find_pivots(
        candles,
        left=config.PIVOT_LEFT_BARS,
        right=config.PIVOT_RIGHT_BARS,
        prominence_atr=(
            prominence_atr
            if prominence_atr is not None
            else config.PIVOT_PROMINENCE_ATR
        ),
    )

    found = []
    rejected = []

    for direction in ("BEARISH", "BULLISH"):
        for engine in (_double, _head_and_shoulders):
            outcome = engine(
                candles, pivot_set, direction, keep_best=False
            )

            found.extend(outcome.get("found") or [])
            rejected.extend(outcome.get("rejections") or [])

    found.sort(key=lambda f: (f["breakout"].get("index") or 0))

    return {
        "available": True,
        "formations": found,
        "rejected": rejected,
        "pivot_count": (
            len(pivot_set["highs"]) + len(pivot_set["lows"])
        ),
        "atr": pivot_set["atr"],
    }