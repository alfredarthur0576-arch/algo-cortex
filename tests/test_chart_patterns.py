"""
Chart pattern detection tests.

Two jobs:

  1. Synthetic formations of known shape are detected and named. The
     price series is constructed to be the pattern and nothing else,
     so a miss is a detector bug rather than an argument about what
     the pattern really means.

  2. Price series that are NOT the pattern are not detected. This is
     the half that matters. A reversal detector will find a head and
     shoulders in almost any data if it is willing to stretch, and the
     only defence is a suite of series designed to tempt it: trends,
     ranges, near-misses, and formations that are almost but not quite
     right.

Rejection is a first-class outcome and is asserted as such. A detected
formation must also carry a quality score at or above the reject
floor, and every rejection must say which component was weakest, so a
refusal is never a bare "no".

Offline. No broker, no network, no terminal.

Run: python tests/test_chart_patterns.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from charts import detect, find_pivots, REJECT_BELOW, CONFIRM_AT

PASS = [0]
FAIL = [0]


def check(description, condition, detail=""):
    if condition:
        PASS[0] += 1
        print(f"  PASS  {description}")

    else:
        FAIL[0] += 1
        print(f"  FAIL  {description}")

        if detail:
            print(f"        {detail}")


def section(title):
    print()
    print(title)
    print("-" * len(title))


ROOT = Path(__file__).resolve().parent.parent


# ============================================================
# CANDLE BUILDERS
# ============================================================

def bar(o, h, l, c, volume=1000, time=0):
    # `time` is present because real candles carry it and
    # analysis.structure.find_swings reads it unconditionally. Omitting
    # it here would make this fixture unlike the data the detector
    # actually sees, and a fixture that differs from production input
    # is worse than no fixture.
    return {
        "open": float(o),
        "high": float(h),
        "low": float(l),
        "close": float(c),
        "tick_volume": volume,
        "volume": volume,
        "time": time,
    }


def series(points, base_volume=1000):
    """
    Build candles from compact tuples.

    Accepting (high, low) or (o, h, l, c) keeps the fixtures
    readable. That matters more here than elsewhere: a formation is a
    shape, and a shape is hard to verify inside a wall of four-number
    dicts.
    """
    candles = []

    for index, point in enumerate(points):
        if len(point) == 2:
            h, l = point
            o = c = (h + l) / 2.0

        elif len(point) == 3:
            o, h, l = point
            c = (h + l) / 2.0

        else:
            o, h, l, c = point

        candles.append(bar(
            o, h, l, c,
            volume=base_volume + (index * 7),
            time=1700000000 + (index * 900),
        ))

    return candles


def ramp(start, end, steps):
    """
    A straight walk from start to end, both ends included.

    Each candle gets a small wick either side of the path price. A
    candle whose high equals its low has no range at all, and a series
    of them produces an ATR of zero, which collapses every
    volatility-relative tolerance. The fixture would then be testing
    the tolerance arithmetic rather than the detector.
    """
    if steps <= 1:
        return [(end + 0.0004, end - 0.0004)]

    step = (end - start) / (steps - 1.0)
    points = []

    for i in range(steps):
        price = start + (step * i)
        points.append((price + 0.0004, price - 0.0004))

    return points


# ============================================================
# SYNTHETIC FORMATIONS
# ============================================================

def double_top_series(depth=0.030, peak=1.10000):
    """
    Climb into the first peak, fall to a trough, retest a level peak,
    then break down. The peaks being level is what separates this from
    a downtrend's two lower highs.
    """
    low = peak - depth

    points = []
    points += ramp(peak - (depth * 2.2), peak, 9)
    points += ramp(peak, low, 6)
    points += ramp(low, peak, 6)
    points += ramp(peak, peak - (depth * 1.8), 7)

    return series(points)


def double_bottom_series(depth=0.030, floor=0.90000):
    """Mirror of the above: two level troughs under a peak."""
    high = floor + depth

    points = []
    points += ramp(floor + (depth * 2.2), floor, 9)
    points += ramp(floor, high, 6)
    points += ramp(high, floor, 6)
    points += ramp(floor, floor + (depth * 1.8), 7)

    return series(points)


def head_shoulders_series(depth=0.030, head_extra=0.012):
    """
    Left shoulder, a pullback, a head clearly above both, a drop to
    the neckline, a right shoulder level with the left, then a break.

    The pullback after the left shoulder is not decoration. Without a
    dip between the left shoulder and the head, the left shoulder is
    just a pause on a straight rally — it has no prominence, because
    prominence is measured from the shallower of the two valleys
    flanking a pivot and here there is no valley in front of it. Real
    formations have that dip; the first version of this fixture did
    not, and the detector was right to refuse it.

    The head's excess also matters: without it, the same geometry is a
    triple top.
    """
    shoulder = 1.10000
    head = shoulder + head_extra
    neck = shoulder - depth
    dip = shoulder - (depth * 0.35)

    points = []
    points += ramp(shoulder - (depth * 2.4), shoulder, 8)   # into L
    points += ramp(shoulder, dip, 3)                       # pull back
    points += ramp(dip, head, 5)                            # up to head
    points += ramp(head, neck, 5)                           # down to neck
    points += ramp(neck, shoulder, 5)                       # up to R
    points += ramp(shoulder, neck - (depth * 0.4), 6)       # breakdown

    return series(points)


def inverse_head_shoulders_series(depth=0.030, head_extra=0.012):
    """Mirror of the above, for the bullish formation."""
    shoulder = 0.90000
    head = shoulder - head_extra
    neck = shoulder + depth
    bounce = shoulder + (depth * 0.35)

    points = []
    points += ramp(shoulder + (depth * 2.4), shoulder, 8)
    points += ramp(shoulder, bounce, 3)
    points += ramp(bounce, head, 5)
    points += ramp(head, neck, 5)
    points += ramp(neck, shoulder, 5)
    points += ramp(shoulder, neck + (depth * 0.4), 6)

    return series(points)


# ============================================================
# SERIES THAT MUST NOT BE DETECTED
# ============================================================

def uptrend_series():
    return series(ramp(1.0000, 1.2000, 45))


def downtrend_series():
    return series(ramp(1.2000, 1.0000, 45))


def flat_range_series():
    """A sawtooth that never leaves its band."""
    points = []

    for _ in range(6):
        points += ramp(1.1000, 1.1040, 5)
        points += ramp(1.1040, 1.1000, 5)

    return series(points)


def noisy_range_series(seed=7):
    """Deterministic pseudo-noise, to check for trigger-happiness."""
    points = []
    state = seed

    for _ in range(90):
        state = (state * 1103515245 + 12345) % 2147483648
        wobble = ((state / 2147483648.0) - 0.5) * 0.004
        base = 1.1000 + wobble
        points.append((base + 0.0015, base - 0.0015))

    return series(points)


def almost_double_top_series():
    """
    Two peaks 4% apart. That is a downtrend wearing a double top's
    shape, and the level-peak requirement must refuse it.
    """
    peak = 1.10000
    second = peak * 0.96
    low = second - 0.020

    points = []
    points += ramp(0.9800, peak, 10)
    points += ramp(peak, low, 6)
    points += ramp(low, second, 6)
    points += ramp(second, second - 0.015, 6)

    return series(points)


def triple_top_series():
    """
    Three peaks where the middle barely clears the outer two. A
    triple top, not a head and shoulders.
    """
    peak = 1.10000
    low = peak - 0.025

    points = []
    points += ramp(0.9750, peak, 9)
    points += ramp(peak, low, 5)
    points += ramp(low, peak * 1.005, 5)
    points += ramp(peak * 1.005, low, 5)
    points += ramp(low, peak, 5)
    points += ramp(peak, peak - 0.020, 6)

    return series(points)


def shallow_double_top_series():
    """A textbook double top, two pips tall. Noise."""
    peak = 1.10000
    low = peak - 0.00002

    points = []
    points += ramp(1.0900, peak, 9)
    points += ramp(peak, low, 5)
    points += ramp(low, peak, 5)
    points += ramp(peak, peak - 0.00003, 6)

    return series(points)


# ============================================================
# 1. THE FORMATIONS ARE FOUND
# ============================================================

def test_double_top():
    section("1. DOUBLE TOP")

    result = detect(double_top_series())
    names = [f["name"] for f in result["formations"]]

    check("something was detected",
          bool(result["formations"]),
          f"rejected: {result['rejected'][:2]}")

    check("a double top is among them",
          "DOUBLE TOP" in names, str(names))

    if "DOUBLE TOP" not in names:
        return

    found = next(
        f for f in result["formations"] if f["name"] == "DOUBLE TOP"
    )

    check("it is bearish", found["direction"] == "BEARISH")
    check("it has a neckline",
          isinstance(found["neckline"], float), str(found["neckline"]))
    check("the neckline sits below both peaks",
          found["neckline"] < min(p["price"] for p in found["peaks"]),
          f"neckline {found['neckline']}")
    check("it names a trough between the peaks", "trough" in found)
    check("it has a measured-move target",
          isinstance(found["projected_target"], float))
    check("a bearish target sits below the neckline",
          found["projected_target"] < found["neckline"],
          f"target {found['projected_target']} vs "
          f"neckline {found['neckline']}")
    check("the formation is tall enough to measure",
          found["height_atr"] >= config.CHART_MIN_HEIGHT_ATR,
          str(found["height_atr"]))
    check("it reports its quality", found["quality"]["score"] > 0)
    check("and cleared the reject floor",
          found["quality"]["score"] >= REJECT_BELOW,
          str(found["quality"]["score"]))
    check("breakout status is reported", "broken" in found["breakout"])
    check("it is flagged as non-trading", found["trading"] is False)


def test_double_bottom():
    section("2. DOUBLE BOTTOM")

    result = detect(double_bottom_series())
    names = [f["name"] for f in result["formations"]]

    check("a double bottom is detected",
          "DOUBLE BOTTOM" in names, str(names))

    if "DOUBLE BOTTOM" not in names:
        return

    found = next(
        f for f in result["formations"]
        if f["name"] == "DOUBLE BOTTOM"
    )

    check("it is bullish", found["direction"] == "BULLISH")
    check("the neckline sits above both troughs",
          found["neckline"] > max(p["price"] for p in found["peaks"]),
          str(found["neckline"]))
    check("a bullish target sits above the neckline",
          found["projected_target"] > found["neckline"],
          f"target {found['projected_target']}")
    check("it is flagged as non-trading", found["trading"] is False)


def test_head_and_shoulders():
    section("3. HEAD AND SHOULDERS")

    result = detect(head_shoulders_series())
    names = [f["name"] for f in result["formations"]]

    check("a head and shoulders is detected",
          "HEAD AND SHOULDERS" in names, str(names))

    if "HEAD AND SHOULDERS" not in names:
        return

    found = next(
        f for f in result["formations"]
        if f["name"] == "HEAD AND SHOULDERS"
    )

    check("it is bearish", found["direction"] == "BEARISH")
    check("it names a head", "head" in found)
    check("and two shoulders", len(found["shoulders"]) == 2)

    head = found["head"]["price"]
    shoulders = [s["price"] for s in found["shoulders"]]

    check("the head is above both shoulders",
          head > max(shoulders), f"head {head} vs {shoulders}")
    check("the head clears them by the required margin",
          found["head_excess"] >= config.CHART_HEAD_MIN_EXCESS,
          str(found["head_excess"]))
    check("the shoulders are within tolerance of each other",
          abs(shoulders[0] - shoulders[1]) / max(shoulders)
          <= config.CHART_SHOULDER_SYMMETRY,
          str(shoulders))
    check("there are two neckline points",
          len(found["neckline_points"]) == 2)
    check("it is flagged as non-trading", found["trading"] is False)


def test_inverse_head_and_shoulders():
    section("4. INVERSE HEAD AND SHOULDERS")

    result = detect(inverse_head_shoulders_series())
    names = [f["name"] for f in result["formations"]]

    check("an inverse head and shoulders is detected",
          "INVERSE HEAD AND SHOULDERS" in names, str(names))

    if "INVERSE HEAD AND SHOULDERS" not in names:
        return

    found = next(
        f for f in result["formations"]
        if f["name"] == "INVERSE HEAD AND SHOULDERS"
    )

    check("it is bullish", found["direction"] == "BULLISH")

    head = found["head"]["price"]
    shoulders = [s["price"] for s in found["shoulders"]]

    check("the head is below both shoulders",
          head < min(shoulders), f"head {head} vs {shoulders}")
    check("the target sits above the neckline",
          found["projected_target"] > found["neckline"])


# ============================================================
# 5. SERIES THAT MUST NOT BE DETECTED
# ============================================================

def test_rejects_non_patterns():
    section("5. SERIES THAT ARE NOT THE PATTERN")

    cases = [
        ("a clean uptrend", uptrend_series()),
        ("a clean downtrend", downtrend_series()),
        ("a flat range", flat_range_series()),
        ("deterministic noise", noisy_range_series()),
        ("peaks 4% apart", almost_double_top_series()),
        ("a shallow double top", shallow_double_top_series()),
        ("a triple top", triple_top_series()),
    ]

    for label, candles in cases:
        names = [
            f["name"] for f in detect(candles)["formations"]
        ]

        check(f"{label} produces no formation",
              not names, str(names))


def test_triple_top_is_not_head_and_shoulders():
    section("6. A TRIPLE TOP IS NOT A HEAD AND SHOULDERS")

    result = detect(triple_top_series())
    names = [f["name"] for f in result["formations"]]

    check("no head and shoulders is claimed",
          "HEAD AND SHOULDERS" not in names, str(names))

    if result["rejected"]:
        check("and a rejection mentions the head",
              any("head" in r.lower() for r in result["rejected"]),
              str(result["rejected"][:2]))


# ============================================================
# 7. PIVOTS
# ============================================================

def test_pivots():
    section("7. PIVOTS")

    candles = double_top_series()
    pivots = find_pivots(
        candles, prominence_atr=config.PIVOT_PROMINENCE_ATR
    )

    check("pivots were found", pivots["highs"] or pivots["lows"])
    check("ATR was computed",
          pivots["atr"] and pivots["atr"] > 0, str(pivots["atr"]))
    check("every pivot carries a prominence",
          all("prominence" in p for p in pivots["highs"]))

    # A high cannot be known to be a high until price has moved away
    # from it, so every pivot's confirmation bar is strictly after
    # the pivot and within the series (the ATR-zigzag engine's own
    # no-look-ahead guarantee, replacing the old fixed right-window
    # tail rule).
    check("no pivot sits in the unconfirmed tail",
          all(
              p["index"] < p["confirmed_index"] <= len(candles) - 1
              for p in pivots["highs"]
          ))

    from analysis import structure

    noise = noisy_range_series()

    raw = structure.find_swings(noise, 3, 3)
    raw_count = len(raw["highs"]) + len(raw["lows"])

    filtered = find_pivots(
        noise, prominence_atr=config.PIVOT_PROMINENCE_ATR
    )
    kept = len(filtered["highs"]) + len(filtered["lows"])

    check("the prominence filter cuts noise pivots",
          kept < raw_count,
          f"kept {kept} of {raw_count} from {len(noise)} candles")


# ============================================================
# 8. IT DOES NOT TOUCH TRADING
# ============================================================

def test_not_wired_into_trading():
    section("8. THE DETECTOR IS NOT WIRED INTO TRADING")

    signals = (ROOT / "core" / "signals.py").read_text(encoding="utf-8")

    check("core/signals.py does not import charts",
          "from charts" not in signals and "import charts" not in signals)

    check("core/signals.py never names a chart pattern",
          "DOUBLE TOP" not in signals
          and "HEAD AND SHOULDERS" not in signals)

    scanner = (ROOT / "scanner.py").read_text(encoding="utf-8")

    check("scanner.py does not import charts",
          "from charts" not in scanner and "import charts" not in scanner)

    check("the signal threshold is unchanged",
          config.MIN_SIGNAL_SCORE is None,
          str(config.MIN_SIGNAL_SCORE))

    check("MT5 routing is still off", config.MT5_ENABLED is False)


def test_candlesticks_untouched():
    section("9. THE CANDLESTICK ENGINE IS UNTOUCHED")

    from patterns import detect as candle_detect, catalogue

    families = catalogue()
    total = sum(len(entries) for entries in families.values())

    check("the catalogue still holds 37 patterns",
          total == 37, str(total))

    check("all three families are intact",
          set(families.keys()) == {"single", "double", "triple"},
          str(sorted(families.keys())))

    found = candle_detect(double_top_series())

    check("candlestick detection still runs on the same data",
          isinstance(found, dict) and "patterns" in found,
          str(sorted(found.keys())))


# ============================================================
# 10. DEGENERATE INPUT
# ============================================================

def test_degenerate():
    section("10. DEGENERATE INPUT")

    result = detect([])

    check("empty candles are handled", result["available"] is False)
    check("and it says why", bool(result["rejected"]))

    result = detect([bar(1, 1, 1, 1) for _ in range(40)])

    check("a series with no range is handled",
          result["formations"] == [], str(result["formations"]))

    result = detect([bar(1, 2, 0, 1) for _ in range(40)])

    check("inconsistent bars do not raise", isinstance(result, dict))

    result = detect(double_top_series()[:12])

    check("too few candles is refused",
          result["formations"] == [])


# ============================================================
# MAIN
# ============================================================

def main():
    print()
    print("=" * 72)
    print("CHART PATTERN DETECTION")
    print("=" * 72)

    test_double_top()
    test_double_bottom()
    test_head_and_shoulders()
    test_inverse_head_and_shoulders()
    test_rejects_non_patterns()
    test_triple_top_is_not_head_and_shoulders()
    test_pivots()
    test_not_wired_into_trading()
    test_candlesticks_untouched()
    test_degenerate()

    print()
    print("=" * 72)
    print(f"RESULT: {PASS[0]} passed, {FAIL[0]} failed")
    print("=" * 72)

    return 1 if FAIL[0] else 0


if __name__ == "__main__":
    sys.exit(main())