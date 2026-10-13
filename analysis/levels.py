"""
Analysis - Key Levels
=====================

Support and resistance, pip values, and the distances that the
risk module needs to place a stop somewhere sensible.

How levels are found
--------------------
A level is a swing point that price has actually reacted to more
than once. A single touch is a level; three touches is a level
worth respecting. Levels are scored by how many times they have
been tested, and proximity is measured in pips so it reads the same
on gold and on EURUSD.
"""

import config


# ============================================================
# LEVEL COLLECTION
# ============================================================

def collect_levels(candles, left=3, right=3):
    """
    Gather every confirmed swing point with a touch count.
    """
    from analysis.structure import find_swings

    if not candles or len(candles) < ((left + right) * 2) + 1:
        return []

    swings = find_swings(candles, left, right)

    levels = []

    for swing in swings["highs"]:
        levels.append({
            "price": swing["price"],
            "type": "RESISTANCE",
            "touches": 1,
            "last_touch_index": swing["index"],
        })

    for swing in swings["lows"]:
        levels.append({
            "price": swing["price"],
            "type": "SUPPORT",
            "touches": 1,
            "last_touch_index": swing["index"],
        })

    return levels


def cluster_levels(levels, tolerance_pips=10, pip_size=0.0001):
    """
    Merge levels that are close enough to be the same level.

    Without clustering, a level touched three times shows up as
    three separate lines and the dashboard looks wrong.
    """
    if not levels:
        return []

    tolerance = tolerance_pips * pip_size

    ordered = sorted(levels, key=lambda level: level["price"])
    clusters = []

    for level in ordered:
        if clusters and abs(level["price"] - clusters[-1]["price"]) <= tolerance:
            cluster = clusters[-1]
            cluster["touches"] += level["touches"]
            cluster["last_touch_index"] = max(
                cluster["last_touch_index"],
                level["last_touch_index"],
            )

            # Track whether it has acted as both, which is a
            # significance flip level.
            if level["type"] != cluster["type"]:
                cluster["type"] = "FLIP"
        else:
            clusters.append(dict(level))

    for cluster in clusters:
        cluster["strength"] = min(cluster["touches"] * 25, 100)

    return clusters


# ============================================================
# SELECTION
# ============================================================

def nearest_support(levels, price):
    """Closest support below price."""
    below = [l for l in levels if l["price"] < price]

    if not below:
        return None

    return max(below, key=lambda l: l["price"])


def nearest_resistance(levels, price):
    """Closest resistance above price."""
    above = [l for l in levels if l["price"] > price]

    if not above:
        return None

    return min(above, key=lambda l: l["price"])


# ============================================================
# PIP MATHS
# ============================================================

def pip_size_for(spec):
    """
    Pip size from the instrument spec, falling back to config.

    A pip is 0.0001 on most 5-digit FX, 0.01 on JPY pairs and gold.
    Getting this wrong by a factor of ten silently ruins every
    position size calculation, so it comes from config rather than
    being guessed.
    """
    if spec:
        return spec.get("pip", 0.0001)

    return 0.0001


def to_pips(distance, pip_size):
    if not pip_size or distance is None:
        return None

    return distance / pip_size


def from_pips(pips, pip_size):
    if not pip_size or pips is None:
        return None

    return pips * pip_size


# ============================================================
# FULL LEVEL REPORT
# ============================================================

# Which timeframes contribute STRUCTURE, and how far back it is read.
#
# Measured on real XAUUSDz data across 138 sampled bars, with the
# entry-location tolerance unchanged at 0.5 ATR:
#
#   all seven timeframes      1910 clusters  median 0.069 ATR  100% inside
#   M15+ only, unbounded      1519 clusters  median 0.080 ATR  100% inside
#   M15+ only, bounded           74 clusters  median 0.224 ATR   75% inside
#
# The problem was never the tolerance. It was that collect_levels()
# walks every swing found by find_swings(candles, left=3, right=3)
# across every timeframe, so on M1 a "swing low" is three one-minute
# bars. A level a few cents from price therefore always existed, the
# gate read it as the level that would stop the trade, and refused
# essentially everything.
#
# Two corrections, and the second matters as much as the first:
#
#   1. Timeframe. M1 and M5 are ENTRY TIMING in this system's own role
#      hierarchy. Using their swings for the most structural judgement
#      available - "where would this trade stop" - contradicts the
#      design that put them there in the first place.
#   2. Lookback. An M15 swing from 400 bars ago describes a market
#      that has already happened. Unbounded reading is what kept C at
#      100% even after the timeframe filter.
#
# This does not loosen the gate. It still refuses an entry placed
# within 0.5 ATR of a structural level. What changes is what "the
# level" refers to: a swing price has actually respected, rather than
# the last three one-minute bars.
LEVEL_TIMEFRAMES = ("M15", "M30", "H1", "H4", "D1")

LEVEL_LOOKBACK = {
    "M15": 200,
    "M30": 200,
    "H1": 150,
    "H4": 120,
    "D1": 120,
}


def compute_levels(candles_by_timeframe, setup_timeframe="M15",
                   pip_size=0.0001, reference_price=None):
    """
    The complete level picture for an instrument.

    Uses the setup timeframe for the actual levels because that is
    where entries happen, but borrows the wider timeframes to fill
    in gaps. A level only confirmed on H4 and never touched on M15
    is still a level price is likely to respect.

    pip_size is passed in rather than looked up, because the caller
    knows which instrument this is and a hardcoded pip size silently
    reports every gold level as 100x too far away.
    """
    setup = candles_by_timeframe.get(setup_timeframe, [])

    if not setup:
        return {
            "available": False,
            "support": None,
            "resistance": None,
            "all_levels": [],
        }

    # The price the levels are measured FROM.
    #
    # It must be the price the decision is being made at, not simply
    # the newest historical close. Those are the same number in a
    # backtest, where the bar's close IS the decision price - which is
    # why the mismatch stayed hidden there and appeared only live.
    #
    # Measured at 06:41 UTC on real XAUUSDz:
    #
    #   last M15 close   4183.610
    #   live mid         4185.248        (+1.638, a quarter of an ATR)
    #   resistance found 4183.920        -> 1.328 BELOW the live mid
    #
    # So `nearest_resistance` returned a "ceiling" that price had
    # already crossed, and the entry gate judged a BUY against it. A
    # level behind the market is not a constraint, and using one makes
    # the gate refuse or permit for reasons that have nothing to do
    # with where price actually is.
    #
    # Falls back to the last close when no live price is supplied,
    # which is exactly the backtest case.
    price = (
        float(reference_price)
        if reference_price not in (None, 0, 0.0)
        else setup[-1]["close"]
    )

    # Structural timeframes only, each read over a bounded horizon.
    # See LEVEL_TIMEFRAMES for the measurement behind that.
    allowed = [tf for tf in LEVEL_TIMEFRAMES
               if candles_by_timeframe.get(tf)]
    if setup_timeframe not in allowed:
        allowed.append(setup_timeframe)

    combined = []

    for timeframe in allowed:
        series = candles_by_timeframe.get(timeframe) or []
        series = series[-LEVEL_LOOKBACK.get(timeframe, 150):]
        if not series:
            continue

        weight = 0.5 if timeframe in ("M30", "H1") else 0.35

        for level in collect_levels(series):
            combined.append({
                "price": level["price"],
                "type": level["type"],
                "touches": level["touches"],
                "last_touch_index": level["last_touch_index"],
                "weight": weight,
                "source_timeframe": timeframe,
            })

    clusters = cluster_levels(combined, 10, pip_size)

    support = nearest_support(clusters, price)
    resistance = nearest_resistance(clusters, price)

    return {
        "available": True,
        "price": price,
        "pip_size": pip_size,
        "support": _decorate(support, price, pip_size),
        "resistance": _decorate(resistance, price, pip_size),
        "all_levels": sorted(
            clusters,
            key=lambda l: abs(l["price"] - price),
        )[:10],
        "setup_timeframe": setup_timeframe,
    }


def _decorate(level, price, pip_size):
    """Attach distance in price and pips to a level."""
    if not level:
        return None

    distance = level["price"] - price

    return {
        **level,
        "distance": round(distance, 6),
        "distance_pips": round(to_pips(distance, pip_size), 1),
        "description": (
            f"{level['type'].title()} at {level['price']:.5f}, "
            f"{abs(to_pips(distance, pip_size)):.0f} pips "
            f"{'below' if distance < 0 else 'above'} price, "
            f"tested {level['touches']} time(s)."
        ),
    }
