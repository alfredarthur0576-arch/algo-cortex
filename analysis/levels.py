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
            "last_touch_time": swing.get("time"),
        })

    for swing in swings["lows"]:
        levels.append({
            "price": swing["price"],
            "type": "SUPPORT",
            "touches": 1,
            "last_touch_index": swing["index"],
            "last_touch_time": swing.get("time"),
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
            _times = [t for t in (
                cluster.get("last_touch_time"),
                level.get("last_touch_time")) if t is not None]
            if _times:
                cluster["last_touch_time"] = max(_times)

            # Track whether it has acted as both, which is a
            # significance flip level.
            if level["type"] != cluster["type"]:
                cluster["type"] = "FLIP"
        else:
            clusters.append(dict(level))

    for cluster in clusters:
        cluster["strength"] = min(cluster["touches"] * 25, 100)

    return clusters


def score_clusters(clusters, reference_time=None):
    """
    Touch x recency score (Item D preregistration):
    score = touches * (1 / (1 + age_days/30)), where age is from
    the cluster's last touch time to `reference_time`. Clusters
    without a touch time (round-number levels) score recency 1.0.
    """
    scored = []
    for cluster in clusters:
        item = dict(cluster)
        touches = int(cluster.get("touches") or 0)
        last_touch = cluster.get("last_touch_time")
        if last_touch is not None and reference_time is not None:
            age_days = max(
                (float(reference_time) - float(last_touch)) / 86400.0, 0.0)
            recency = 1.0 / (1.0 + age_days / 30.0)
        else:
            recency = 1.0
        item["score"] = round(touches * recency, 3)
        item["recency"] = round(recency, 3)
        scored.append(item)
    return scored


# ============================================================
# PERIOD HIGHS/LOWS + ROUND NUMBERS (Item D)
# ============================================================

ROUND_STEPS = {
    # canonical: (minor step, major step) in price units
    "XAUUSD": (50.0, 100.0),
    "BTCUSD": (1000.0, 5000.0),
}


def _utc_date(epoch):
    from datetime import datetime, timezone

    return datetime.fromtimestamp(
        float(epoch), tz=timezone.utc).date()


def prev_period_levels(daily_bars):
    """
    Previous day/week/month high and low from daily bars.

    Day buckets are UTC dates of the bar timestamps (broker D1
    bars stamp midnight UTC; Yahoo daily stamps the exchange-day
    boundary - either way each bar is one trading day). Levels
    carry touches=1 (the period extreme itself is the touch).
    """
    if not daily_bars:
        return []

    bars = sorted(daily_bars, key=lambda b: b["time"])
    current_day = _utc_date(bars[-1]["time"])

    def _level(price, kind, source, bar):
        return {
            "price": float(price),
            "type": "RESISTANCE" if kind == "high" else "SUPPORT",
            "touches": 1,
            "last_touch_index": bars.index(bar),
            "last_touch_time": bar["time"],
            "source": source,
        }

    levels = []

    prev_days = [b for b in bars if _utc_date(b["time"]) < current_day]
    if prev_days:
        last_day = _utc_date(prev_days[-1]["time"])
        day_bars = [b for b in prev_days if _utc_date(b["time"]) == last_day]
        levels.append(_level(
            max(float(b["high"]) for b in day_bars), "high",
            "prev_day_high", day_bars[-1]))
        levels.append(_level(
            min(float(b["low"]) for b in day_bars), "low",
            "prev_day_low", day_bars[-1]))

    monday = current_day.fromordinal(
        current_day.toordinal() - current_day.weekday())
    prev_week = [
        b for b in bars
        if monday.fromordinal(monday.toordinal() - 7)
        <= _utc_date(b["time"]) < monday
    ]
    if prev_week:
        levels.append(_level(
            max(float(b["high"]) for b in prev_week), "high",
            "prev_week_high", prev_week[-1]))
        levels.append(_level(
            min(float(b["low"]) for b in prev_week), "low",
            "prev_week_low", prev_week[-1]))

    # Bars in calendar months before the current one.
    prev_month_bars = [
        b for b in bars
        if (_utc_date(b["time"]).year,
            _utc_date(b["time"]).month)
        < (current_day.year, current_day.month)
    ]
    if prev_month_bars:
        last_month = (_utc_date(prev_month_bars[-1]["time"]).year,
                      _utc_date(prev_month_bars[-1]["time"]).month)
        month_bars = [
            b for b in prev_month_bars
            if (_utc_date(b["time"]).year, _utc_date(b["time"]).month)
            == last_month
        ]
        levels.append(_level(
            max(float(b["high"]) for b in month_bars), "high",
            "prev_month_high", month_bars[-1]))
        levels.append(_level(
            min(float(b["low"]) for b in month_bars), "low",
            "prev_month_low", month_bars[-1]))

    return levels


def round_levels(canonical, price, atr_value=None):
    """
    Round-number levels near price (gold 50/100, BTC 1000/5000).

    Generated within 3xATR of price (two steps each side when no
    ATR is available). Majors (multiples of the major step) carry
    source "round_major", minors "round_minor".
    """
    steps = ROUND_STEPS.get(str(canonical or "").upper())
    if not steps or not price:
        return []

    minor, major = steps
    window = (3.0 * float(atr_value)) if atr_value else 2 * minor

    levels = []
    start = int((float(price) - window) // minor)
    end = int((float(price) + window) // minor) + 1

    for k in range(start, end + 1):
        level_price = round(k * minor, 10)
        if level_price <= 0:
            continue
        is_major = int(round(level_price / major)) * major == level_price \
            if abs(level_price / major - round(level_price / major)) < 1e-9 \
            else False
        levels.append({
            "price": float(level_price),
            "type": "RESISTANCE" if level_price > price else "SUPPORT",
            "touches": 1,
            "last_touch_index": 0,
            "last_touch_time": None,
            "source": "round_major" if is_major else "round_minor",
        })

    return levels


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
                   pip_size=0.0001, reference_price=None,
                   canonical=None, atr_value=None):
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

    # Period highs/lows + round numbers join the same clustering,
    # so scoring/proximity treats every level kind uniformly.
    daily = candles_by_timeframe.get("D1") or []
    if daily:
        for level in prev_period_levels(daily):
            combined.append({
                "price": level["price"], "type": level["type"],
                "touches": level["touches"],
                "last_touch_index": level["last_touch_index"],
                "last_touch_time": level.get("last_touch_time"),
                "weight": 0.5, "source_timeframe": "D1",
                "source": level.get("source"),
            })

    for level in round_levels(canonical, price, atr_value):
        combined.append({
            "price": level["price"], "type": level["type"],
            "touches": level["touches"],
            "last_touch_index": 0,
            "last_touch_time": None,
            "weight": 0.35, "source_timeframe": "round",
            "source": level.get("source"),
        })

    # ATR-width clustering when an ATR is supplied (Item D);
    # otherwise the historical fixed 10-pip tolerance.
    if atr_value and pip_size:
        tolerance_pips = (0.25 * float(atr_value)) / float(pip_size)
    else:
        tolerance_pips = 10

    clusters = cluster_levels(combined, tolerance_pips, pip_size)

    reference_time = setup[-1].get("time") if setup else None
    clusters = score_clusters(clusters, reference_time=reference_time)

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
