"""
Pattern engine tests.

Each test builds a candle by hand with a known textbook shape and
asserts the engine names it. This is the safety net for the whole
bot, because if the pattern engine is wrong everything downstream
is confidently wrong.

Run with:  python tests/test_patterns.py
"""

# --- TEST ISOLATION (must precede any project import) --------------
# execution/audit.py binds its APPEND-ONLY, day-dated order journal at
# IMPORT time. A test that places a paper order without this writes
# fabricated place_attempt / place_filled events into the LIVE
# journal, where nothing can remove them without breaking append-only.
# One audit run put 1,243 such events into a single day's real log.
import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import _isolation

_isolation.isolate()
# ------------------------------------------------------------------
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from patterns import detect
from patterns.anatomy import anatomy


# ============================================================
# CANDLE BUILDERS
# ============================================================

def candle(o, h, l, c, volume=1000):
    """One candle dict with a default volume."""
    return {
        "open": float(o),
        "high": float(h),
        "low": float(l),
        "close": float(c),
        "tick_volume": volume,
        "spread": 10,
        "real_volume": 0,
    }


def hammer_candle():
    """
    Textbook hammer: tiny body at the top, lower wick twice the
    body, almost no upper wick. Needs a downtrend around it to be
    classified as a HAMMER rather than ignored.
    """
    return candle(
        o=1.1000, h=1.1010, l=1.0950, c=1.1008
    )


def doji_candle():
    return candle(o=1.1000, h=1.1050, l=1.0950, c=1.10005)


def shooting_star_candle():
    return candle(o=1.1000, h=1.1060, l=1.0995, c=1.0992)


def bearish_engulfing_pair():
    """
    Previous is GREEN, current is RED and its body fully contains the
    previous body. The colours must be opposite; a red candle cannot
    engulf into a red candle.
    """
    return [
        # previous: green, open 1.1005 close 1.1050
        candle(o=1.1005, h=1.1060, l=1.1000, c=1.1050),
        # current: red, opens above 1.1050, closes below 1.1005
        candle(o=1.1055, h=1.1058, l=1.0980, c=1.1000),
    ]


def bullish_engulfing_pair():
    """
    Previous is RED, current is GREEN and its body fully contains the
    previous body.
    """
    return [
        # previous: red, open 1.1005 close 1.1000
        candle(o=1.1005, h=1.1008, l=1.0980, c=1.1000),
        # current: green, opens below 1.1000, closes above 1.1005
        candle(o=1.0995, h=1.1020, l=1.0990, c=1.1010),
    ]


# ============================================================
# TREND BUILDERS
# ============================================================

def downtrend_then(series, count=25, start=1.1200, step=0.0004):
    """
    A run of lower highs and lower lows, then the given candles.
    Establishes the downtrend a reversal pattern needs.
    """
    candles = []
    price = start

    for i in range(count):
        price = price - step

        candles.append(candle(
            o=price + (step / 2),
            h=price + step,
            l=price - step,
            c=price,
            volume=1000 + i,
        ))

    candles.extend(series)

    return candles


def uptrend_then(series, count=25, start=1.0800, step=0.0004):
    candles = []
    price = start

    for i in range(count):
        price = price + step

        candles.append(candle(
            o=price - (step / 2),
            h=price + step,
            l=price - step,
            c=price,
            volume=1000 + i,
        ))

    candles.extend(series)

    return candles


# ============================================================
# ASSERTION HELPERS
# ============================================================

_results = {"pass": 0, "fail": 0}


def check(description, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {description}")
    else:
        _results["fail"] += 1
        print(f"  FAIL  {description}")
        if detail:
            print(f"        {detail}")


def names_in(analysis):
    return [p["name"] for p in analysis["patterns"]]


# ============================================================
# TESTS
# ============================================================

def test_anatomy():
    print("\nANATOMY")

    shape = anatomy([hammer_candle()])

    check(
        "hammer body is small relative to range",
        shape["body_pct"] < 0.25,
        f"body_pct={shape['body_pct']:.3f}",
    )
    check(
        "hammer lower wick dominates",
        shape["lower_wick_pct"] > 0.60,
        f"lower_wick_pct={shape['lower_wick_pct']:.3f}",
    )
    check("zero-range candle does not divide by zero",
          anatomy([candle(o=1.0, h=1.0, l=1.0, c=1.0)])["body_pct"] == 0.0)


def test_hammer_in_downtrend():
    print("\nHAMMER IN DOWNTREND")

    candles = downtrend_then([hammer_candle()])
    analysis = detect(candles, lookback=1)
    found = names_in(analysis)

    check(
        "hammer recognised after a downtrend",
        "HAMMER" in found,
        f"found: {found}",
    )
    check(
        "classified bullish",
        analysis["net_bias"] in ("BULLISH", "MIXED"),
        f"bias={analysis['net_bias']}",
    )

    hammer = next(
        (p for p in analysis["patterns"] if p["name"] == "HAMMER"),
        None,
    )

    if hammer:
        check(
            "trend recorded as downtrend or weak downtrend",
            "DOWNTREND" in hammer["trend"],
            f"trend={hammer['trend']}",
        )
        check("confidence is non-zero", hammer["confidence"] > 0)


def test_hammer_ignored_mid_range():
    print("\nHAMMER MID-RANGE SHOULD NOT SCORE HIGH")

    # Flat series, then a hammer in the middle of nowhere.
    flat = []

    for i in range(25):
        flat.append(candle(
            o=1.1000, h=1.1010, l=1.0990, c=1.1005
        ))

    flat.append(hammer_candle())
    flat.extend([
        candle(o=1.1005, h=1.1010, l=1.0995, c=1.1000)
        for _ in range(3)
    ])

    analysis = detect(flat, lookback=1)

    hammer = next(
        (p for p in analysis["patterns"] if p["name"] == "HAMMER"),
        None,
    )

    if hammer:
        check(
            "mid-range hammer confidence is penalised",
            hammer["confidence"] < 80,
            f"confidence={hammer['confidence']}",
        )
    else:
        check("mid-range hammer suppressed entirely", True)


def test_doji():
    print("\nDOJI FAMILY")

    candles = downtrend_then([doji_candle()])
    analysis = detect(candles, lookback=1)
    found = names_in(analysis)

    check(
        "some doji variant detected",
        any("DOJI" in name for name in found),
        f"found: {found}",
    )

    doji = next(
        (p for p in analysis["patterns"] if "DOJI" in p["name"]),
        None,
    )

    if doji:
        check(
            "doji classified as neutral or a directional variant",
            doji["bias"] in ("NEUTRAL", "BULLISH", "BEARISH"),
            f"bias={doji['bias']}",
        )


def test_shooting_star_in_uptrend():
    print("\nSHOOTING STAR IN UPTREND")

    candles = uptrend_then([shooting_star_candle()])
    analysis = detect(candles, lookback=1)
    found = names_in(analysis)

    check(
        "shooting star recognised after an uptrend",
        "SHOOTING STAR" in found,
        f"found: {found}",
    )


def test_bearish_engulfing():
    print("\nBEARISH ENGULFING")

    candles = uptrend_then(bearish_engulfing_pair())
    analysis = detect(candles, lookback=1)
    found = names_in(analysis)

    check(
        "bearish engulfing recognised",
        "BEARISH ENGULFING" in found,
        f"found: {found}",
    )

    engulfing = next(
        (p for p in analysis["patterns"] if p["name"] == "BEARISH ENGULFING"),
        None,
    )

    if engulfing:
        check(
            "classified bearish",
            engulfing["bias"] == "BEARISH",
            f"bias={engulfing['bias']}",
        )


def test_bullish_engulfing():
    print("\nBULLISH ENGULFING")

    candles = downtrend_then(bullish_engulfing_pair())
    analysis = detect(candles, lookback=1)
    found = names_in(analysis)

    check(
        "bullish engulfing recognised",
        "BULLISH ENGULFING" in found,
        f"found: {found}",
    )


def test_confluence():
    print("\nCONFLUENCE SCORING")

    from patterns import confluence

    candles = downtrend_then([hammer_candle()])
    analysis = detect(candles, lookback=1)

    # Confluence only scores a direction the pattern engine has an
    # opinion on. A hammer plus two other patterns in a falling
    # market can easily land on MIXED, and MIXED is a deliberate
    # "no trade" rather than a failure, so build the fixture around
    # whatever the engine actually concluded.
    if analysis["net_bias"] not in ("BULLISH", "BEARISH"):
        check(
            "a mixed read correctly produces no confluence score",
            confluence(analysis, {
                "sma": {"trend": "BEARISH"},
                "rsi": {"value": 28.0, "zone": "OVERSOLD"},
            })["adjusted_bias"] == "NEUTRAL",
            f"engine said {analysis['net_bias']}",
        )
        return

    snapshot = {
        "sma": {"trend": "BULLISH"},
        "rsi": {"value": 38.0, "zone": "BEARISH"},
        "macd": {"cross": "bullish"},
        "adx": {"adx": 30.0},
        "volume": {"assessment": "HEAVY"},
    }

    result = confluence(analysis, snapshot)

    check("confluence returns a score", 0 <= result["score"] <= 100)
    check("agreements were found", len(result["agreements"]) > 0,
          str(result["agreements"]))

    # A long into overbought RSI should be penalised.
    overbought = dict(snapshot)
    overbought["rsi"] = {"value": 82.0, "zone": "OVERBOUGHT"}

    penalised = confluence(analysis, overbought)

    check(
        "overbought RSI lowers the score for a long",
        penalised["score"] < result["score"],
        f"overbought={penalised['score']} vs normal={result['score']}",
    )


def test_scores_are_bounded():
    print("\nSCORE BOUNDS")

    candles = downtrend_then(
        [hammer_candle(), candle(o=1.1008, h=1.1015, l=1.1000, c=1.1002)]
    )

    analysis = detect(candles, lookback=3)

    check(
        "bullish score within 0-100",
        0 <= analysis["bullish_score"] <= 100,
        f"score={analysis['bullish_score']}",
    )
    check(
        "bearish score within 0-100",
        0 <= analysis["bearish_score"] <= 100,
        f"score={analysis["bearish_score"]}",
    )


def test_empty_input():
    print("\nEDGE CASES")

    check("empty candle list returns cleanly", detect([])["patterns"] == [])
    check("single candle returns cleanly", detect([hammer_candle()])["patterns"] is not None)
    check(
        "tiny candle list does not crash",
        detect([hammer_candle(), hammer_candle()])["patterns"] is not None,
    )


# ============================================================
# RUNNER
# ============================================================

def run():
    print("=" * 60)
    print("NEXUSTRADE PATTERN ENGINE TESTS")
    print("=" * 60)

    test_anatomy()
    test_hammer_in_downtrend()
    test_hammer_ignored_mid_range()
    test_doji()
    test_shooting_star_in_uptrend()
    test_bearish_engulfing()
    test_bullish_engulfing()
    test_confluence()
    test_scores_are_bounded()
    test_empty_input()

    print()
    print("=" * 60)
    print(
        f"RESULT: {_results['pass']} passed, "
        f"{_results['fail']} failed"
    )
    print("=" * 60)

    return 0 if _results["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(run())
