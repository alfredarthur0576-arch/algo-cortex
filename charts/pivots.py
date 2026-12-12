"""
Chart Patterns - Pivot Detection
================================

Swing and pivot points, which every chart pattern in this package is
built from.

Why this is separate from the candlestick engine
------------------------------------------------

patterns/ detects shapes inside one to three candles: a hammer, an
engulfing pair. Those are measured by wick-to-body ratios and need
nothing but the candle in front of them.

A chart pattern is a different object. A double top spans fifty
candles and is defined by where price went, not how any single bar
was drawn. It needs pivots first. This module produces them.

Reuse rather than reinvent
--------------------------

analysis/structure.py already implements fractal swing detection and
does it well, including the detail that the newest few bars can never
be confirmed pivots because you cannot know a high is a high until
price has moved away from it. Rather than write a second, subtly
different swing finder that would disagree with the trend classifier
already running in production, this imports that one.

The additions are the ones chart patterns need and structure does not
provide:

  - prominence, so a 2-tick wobble inside a downtrend does not become
    a "shoulder"
  - merged pivots, since a real market often prints nearly-equal highs
    across several bars and three bars at 1.1000 are one peak

Prominence is the important one. Without it, any noisy series produces
dozens of candidate shoulders and the detector finds head-and-shoulders
formations in random data. With it, only swings that actually stand out
from their surroundings qualify.

Prominence, defined properly
----------------------------

For a pivot, prominence is the drop from that pivot to the extreme
reached before price makes another pivot at least as extreme. Scanned
each way, falling back to the series boundary when there is no more
extreme pivot. That is the ZigZag definition.

Two subtler variants both produce wrong answers and both were written
and measured before this one replaced them:

  min(left_drop, right_drop) with a missing side counting as zero.
  The first and last pivots have no neighbour on one side, so they
  score zero and get filtered out. A double top sitting near either
  end of the window — which is most of them — becomes undetectable.

  Drop measured only across the adjacent pivot's span. Two bars
  stalling at the same high give each a one-bar span, so the drop is
  a single wick and prominence comes out at noise level however large
  the pattern behind it is.

Prominence is expressed in multiples of ATR throughout. A fixed
number of ticks means something different on a quiet FX pair and on
Bitcoin; a multiple of volatility means the same thing everywhere.
"""

import config

from analysis import structure as _structure


# ============================================================
# BASE SWINGS
# ============================================================

def find_pivots(candles, left=None, right=None, prominence_atr=None,
                atr=None):
    """
    Confirmed swing highs and lows, from the ONE swing engine.

    analysis/structure.find_swings is the one swing engine with
    two explicit modes: fractal windows (this module's input,
    unchanged - chart formations were tuned and tested on them)
    and the preregistered ATR zigzag the structure reads use.
    Chart pivots take fractal candidates here, then this module's
    prominence scoring and merging on top - the same division of
    labour as before, in the single engine module.

    Returns {"highs": [...], "lows": [...], "atr": float|None} where
    each pivot is {"index", "price", "time", "prominence",
    "confirmed_index", "label"}.
    """
    if left is None:
        left = config.PIVOT_LEFT_BARS

    if right is None:
        right = config.PIVOT_RIGHT_BARS

    if not candles or len(candles) < ((left + right) * 2) + 1:
        return {"highs": [], "lows": [], "atr": None}

    raw = _structure.find_swings(candles, left, right)

    if atr is None:
        atr = average_true_range(candles)

    minimum = (
        prominence_atr * atr
        if prominence_atr is not None and atr
        else 0.0
    )

    highs = _score_prominence(candles, raw["highs"], minimum, True)
    lows = _score_prominence(candles, raw["lows"], minimum, False)

    return {
        "highs": _merge_nearby(highs, config.PIVOT_MERGE_ATR, atr, True),
        "lows": _merge_nearby(lows, config.PIVOT_MERGE_ATR, atr, False),
        "atr": atr,
    }


def average_true_range(candles, period=None):
    """
    Average true range, used to express prominence and merge
    tolerances in volatility units rather than in ticks.
    """
    if period is None:
        period = config.PIVOT_ATR_PERIOD

    if not candles or len(candles) < period + 1:
        return None

    ranges = []

    for i in range(len(candles) - period, len(candles)):
        candle = candles[i]
        previous_close = candles[i - 1]["close"]

        ranges.append(max(
            candle["high"] - candle["low"],
            abs(candle["high"] - previous_close),
            abs(candle["low"] - previous_close),
        ))

    return sum(ranges) / len(ranges) if ranges else None


# ============================================================
# PROMINENCE
# ============================================================

def _score_prominence(candles, pivots, minimum, is_high):
    """
    Attach a prominence figure to each pivot and drop the insignificant.

    See the module docstring for why this is scanned to the next
    equally-extreme pivot rather than to the adjacent one, and why
    the first and last pivots are the ones that break otherwise.
    """
    scored = []
    length = len(candles)

    for pivot in pivots:
        index = pivot["index"]
        price = pivot["price"]

        left_edge = 0

        for i in range(index - 1, -1, -1):
            bar = candles[i]["high"] if is_high else candles[i]["low"]

            # Strictly more extreme, not equal-or-better.
            #
            # A double top's two peaks are level by definition, so with
            # ">=" the next peak sits one bar away and the span
            # between them is a single bar. Prominence then measures
            # one wick rather than the whole drop to the neckline, and
            # the most textbook formation there is comes out with
            # noise-level prominence and gets filtered out as though it
            # were a bump on the way up.
            if (bar > price) if is_high else (bar < price):
                left_edge = i
                break

        right_edge = length - 1

        for i in range(index + 1, length):
            bar = candles[i]["high"] if is_high else candles[i]["low"]

            if (bar > price) if is_high else (bar < price):
                right_edge = i
                break

        left_segment = candles[left_edge:index + 1] or [candles[index]]
        right_segment = (
            candles[index:right_edge + 1] or [candles[index]]
        )

        if is_high:
            # Measured from the HIGHER of the two flanking valleys,
            # not the lower.
            #
            # A peak is only as prominent as its shallower side. One
            # with a deep valley on the left and a shallow dip on the
            # right sits barely above that shallow dip, and treating it
            # as a major top is how a minor pause gets read as a
            # reversal. This is the ZigZag definition; taking min() of
            # the two instead inflates precisely the pivots a
            # chart-pattern detector most needs to distrust.
            left_valley = min(c["low"] for c in left_segment)
            right_valley = min(c["low"] for c in right_segment)

            drop = price - max(left_valley, right_valley)
        else:
            # The mirror image: measured from the LOWER of the two
            # flanking peaks.
            #
            # This was min(high) at first, which read as a one-character
            # slip and silently zeroed every swing low in the system:
            # the lowest wick inside a trough's own segment sits just
            # above the trough, so nothing survived the filter and the
            # detector kept finding double tops with no trough between
            # them.
            left_peak = max(c["high"] for c in left_segment)
            right_peak = max(c["high"] for c in right_segment)

            drop = min(left_peak, right_peak) - price

        drop = max(0.0, drop)

        if drop < minimum:
            continue

        scored.append({
            "index": index,
            "price": price,
            "time": pivot.get("time"),
            "prominence": drop,
            "confirmed_index": pivot.get("confirmed_index", index),
            "label": pivot.get("label"),
        })

    return scored


def _merge_nearby(pivots, merge_atr, atr, is_high):
    """
    Collapse pivots that are the same peak seen from different bars.

    A market that stalls prints nearly-equal highs across several bars.
    Left alone those become two "shoulders" a few candles apart, and a
    head-and-shoulders detector will happily build a formation out of
    one wide top.

    Two conditions, both required. Price alone is not enough: the two
    peaks of a double top are level *by definition*, so a price-only
    test merges the left peak with the right one and destroys the
    pattern outright. They are twelve bars apart and two genuinely
    distinct formations-in-waiting, not one peak seen twice. The gap
    in bars is what distinguishes them, so it is part of the test.

    The survivor keeps the larger prominence of the pair, so merging
    does not lose the evidence that made either one significant.
    """
    if not pivots or not merge_atr or not atr:
        return pivots

    tolerance = merge_atr * atr
    max_gap = config.PIVOT_MERGE_MAX_BARS

    merged = []

    for pivot in pivots:
        if not merged:
            merged.append(dict(pivot))
            continue

        previous = merged[-1]

        too_far = (
            pivot["index"] - previous["index"]
        ) > max_gap

        if too_far or abs(pivot["price"] - previous["price"]) > tolerance:
            merged.append(dict(pivot))
            continue

        # Same peak. Keep whichever is more extreme.
        keep = (
            pivot if (
                pivot["price"] > previous["price"]
                if is_high else pivot["price"] < previous["price"]
            ) else previous
        )

        keep = dict(keep)
        keep["prominence"] = max(
            keep["prominence"], previous["prominence"], pivot["prominence"]
        )
        keep["merged"] = (
            previous.get("merged", 1) + pivot.get("merged", 1)
        )
        merged[-1] = keep

    return merged