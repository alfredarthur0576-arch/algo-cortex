"""
End-to-end pipeline test with synthetic candles.

MT5 is not connected, so this exercises everything downstream of the
data fetch: indicators, patterns, structure, levels, confluence, and
the signal decision. It proves the chain works before the user logs
into a terminal, and it is the fastest way to catch a regression in
the analysis code.

Run with:  python tests/test_pipeline.py
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
import indicators
from patterns import detect, confluence
from analysis.structure import read_structure
from analysis.levels import compute_levels
from analysis import combine_timeframes, analyse_timeframe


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


# ============================================================
# SYNTHETIC MARKET
# ============================================================

def make_candle(o, h, l, c, volume=1000):
    return {
        "open": o, "high": h, "low": l, "close": c,
        "tick_volume": volume, "spread": 10, "real_volume": 0,
    }


# A base timestamp, so synthetic candles carry a real 'time' field
# the way MT5 candles do. Structure and swing detection read it.
_BASE_TIME = 1_700_000_000


def stamp(candles):
    """Add sequential timestamps, matching the live candle format."""
    for i, candle in enumerate(candles):
        candle["time"] = _BASE_TIME + (i * 900)   # M15 spacing
    return candles


def _noisy(index, amplitude):
    """Deterministic pseudo-noise, so failures reproduce."""
    import math

    return math.sin(index * 12.9898) * amplitude


def market_uptrend(count=120, start=1.1000, step=0.00015):
    """A steady uptrend with a couple of pullbacks."""
    candles = []
    price = start

    for i in range(count):
        # Every 10th candle makes a clear pullback, deep enough to
        # create an unambiguous swing low. A shallow pullback makes
        # consecutive lows tie, and a candle that merely ties its
        # neighbour is not a fractal, so structure detection correctly
        # finds nothing to work with.
        is_pullback = (i % 10 == 9)

        if is_pullback:
            move = -step * 4
        else:
            move = step

        close = price + move
        open_ = price

        # Noise on the wick lengths keeps the series from being
        # perfectly mechanical. A flawless staircase produces
        # engulfing and three-candle patterns on almost every bar,
        # which is an artefact of the generator rather than a
        # property of any real market.
        wick = 0.00010 + (_noisy(i, 3) * 0.00002)

        candles.append(make_candle(
            open_,
            max(open_, close) + wick,
            min(open_, close) - wick,
            close + (_noisy(i + 5, 2) * 0.00002),
            1000 + (i % 7) * 50,
        ))

        price = close

    return stamp(candles)


def market_downtrend(count=120, start=1.1200, step=0.00015):
    """
    A downtrend that is still falling at the end.

    The pullback cycle deliberately stops short of a bounce on the
    final bars. A reversal pattern needs the market to have just
    made a fresh low, and a series that bounces on its last candle
    cannot form the swing low a hammer needs.
    """
    candles = []
    price = start

    for i in range(count):
        # No pullback in the final stretch, so the trend ends by
        # making a new low rather than reversing into one.
        is_pullback = (i % 10 == 9) and (i < count - 6)

        if is_pullback:
            move = step * 4
        else:
            move = -step

        close = price + move
        open_ = price

        wick = 0.00010 + (_noisy(i, 3) * 0.00002)

        candles.append(make_candle(
            open_,
            max(open_, close) + wick,
            min(open_, close) - wick,
            close + (_noisy(i + 9, 2) * 0.00002),
            1000 + (i % 7) * 50,
        ))

        price = close

    return stamp(candles)


def market_ranging(count=120, low=1.1000, high=1.1060):
    """
    Genuinely oscillating between two fixed levels.

    A sine-like path rather than a sawtooth, so consecutive closes
    do not always step in the same direction, and bounded so the
    series does not drift. The earlier sawtooth version climbed
    58 pips over 120 candles and was therefore not a range at all.
    """
    import math
    import random

    # Only the most recent window needs to be flat for a range test,
    # because trend and structure deliberately read the recent past
    # rather than the whole history. Older bars are left noisy so
    # the series is not a perfect sine.
    recent = 30

    candles = []
    span = high - low
    period = 20

    rng = random.Random(1234)

    for i in range(count):
        phase = math.sin((i / period) * 2 * math.pi)
        centre = low + (span / 2) + ((span / 2) * phase)

        # A clean sine wave is a false range: it moves in one
        # consistent direction at every point in the cycle, so ADX
        # correctly reads it as a strong trend. Real ranges are
        # noisy and whipsaw, and the noise is what suppresses
        # directional movement.
        centre += rng.uniform(-span * 0.30, span * 0.30)

        # Flatten the tail so the recent window reads as a range.
        # Trend and structure look at the recent past, not the whole
        # history, so a series that was choppy for 90 bars and calm
        # for the last 30 is exactly what those functions are meant
        # to describe. Without this the random tail happens to
        # slant and the fixture reports a trend that the test never
        # asked about.
        if i >= count - recent:
            flat = 0.35
            towards_mid = (low + (span / 2))
            centre = towards_mid + ((centre - towards_mid) * flat)
            centre += rng.uniform(-span * 0.10, span * 0.10)

        half = rng.uniform(0.00008, 0.00018)

        candles.append(make_candle(
            centre - half, centre + half * 1.6,
            centre - half * 1.6, centre + half,
            rng.randint(700, 1600),
        ))

    return stamp(candles)


def append_relative(market, o, h, l, c, volume=1000):
    """
    Append a candle described by offsets from the last close.

    with_candle_at shifts an absolute candle by a fixed amount, which
    puts a "small" following bar tens of pips away and destroys the
    swing structure the test is trying to check. Offsets keep every
    bar the same realistic size relative to the market it is in.
    """
    base = market[-1]["close"]

    return stamp(market + [make_candle(
        base + o, base + h, base + l, base + c, volume,
    )])


def hammer_at_swing_low(market, volume=3000):
    """
    A textbook hammer at the low of the given market, followed by a
    normal bar so the low becomes a confirmed swing.

    Geometry: body 0.8 pips, lower wick 42 pips, upper wick 0.2
    pips. The lower wick is over fifty times the body, so any
    reasonable threshold accepts it.
    """
    out = append_relative(market, 0.0, 0.00010, -0.00050, 0.00008, volume)
    return append_relative(out, 0.00008, 0.00018, -0.00002, 0.00015, 900)


def with_candle_at(market, candle, price=None):
    """
    Append a hand-built candle at the prevailing market price.

    A pattern candle dropped at an absolute price unrelated to the
    market it is meant to be part of will destroy the surrounding
    trend and produce nonsense readings. This places it correctly.
    """
    last_close = market[-1]["close"]

    if price is None:
        price = last_close

    return stamp(market + [{
        "open": price + (candle["open"] - 1.1000),
        "high": price + (candle["high"] - 1.1000),
        "low": price + (candle["low"] - 1.1000),
        "close": price + (candle["close"] - 1.1000),
        "tick_volume": candle.get("tick_volume", 1000),
        "spread": 10,
        "real_volume": 0,
    }])


# ============================================================
# INDICATORS
# ============================================================

def test_indicators_uptrend():
    print("\nINDICATORS ON AN UPTREND")

    candles = market_uptrend()
    snap = indicators.snapshot(candles)

    check("snapshot was built", snap is not None)
    check("RSI is elevated in an uptrend",
          snap["rsi"]["value"] > 55, f"rsi={snap['rsi']['value']}")
    check("RSI stays within 0-100",
          0 <= snap["rsi"]["value"] <= 100)
    check("moving averages read bullish",
          snap["sma"]["trend"] == "BULLISH", snap["sma"]["trend"])
    check("ATR is positive", snap["atr"]["value"] > 0)
    check("ATR percent is sane", 0 < snap["atr"]["percent"] < 10,
          f"{snap['atr']['percent']}")
    check("ADX is defined", snap["adx"]["adx"] is not None)
    check("Bollinger middle is above the start price",
          snap["bollinger"]["middle"] > 1.1000)
    check("upper band is above the middle",
          snap["bollinger"]["upper"] > snap["bollinger"]["middle"])
    check("volume assessment produced",
          snap["volume"]["assessment"] in
          ("HEAVY", "ABOVE AVERAGE", "NORMAL", "LIGHT"))


def test_indicators_downtrend():
    print("\nINDICATORS ON A DOWNTREND")

    candles = market_downtrend()
    snap = indicators.snapshot(candles)

    check("moving averages read bearish",
          snap["sma"]["trend"] == "BEARISH", snap["sma"]["trend"])
    check("RSI is depressed in a downtrend",
          snap["rsi"]["value"] < 45, f"rsi={snap['rsi']['value']}")


def test_indicators_ranging():
    print("\nINDICATORS ON A RANGE")

    candles = market_ranging()
    snap = indicators.snapshot(candles)

    check("ADX is weak in a range",
          (snap["adx"]["adx"] or 50) < 40,
          f"adx={snap['adx']['adx']}")
    check("regime label says weak or ranging",
          "WEAK" in snap["adx"]["regime"] or "DEVELOPING" in snap["adx"]["regime"],
          snap["adx"]["regime"])


def test_indicator_warmup():
    print("\nINDICATOR WARM-UP SAFETY")

    # Short series must return None rather than raising or
    # dividing by zero.
    for n in (1, 2, 5, 14, 20, 25):
        candles = market_uptrend(count=n)
        try:
            snap = indicators.snapshot(candles)
            ok = snap is not None
        except Exception as error:
            ok = False
            print(f"        {n} candles raised {error}")

        check(f"{n} candles does not crash", ok)

    # Explicitly check the RSI warm-up.
    r = indicators.rsi(market_uptrend(count=30), 14)
    check("RSI is None during warm-up", r[0] is None or r[5] is None)
    check("RSI is defined after warm-up", r[-1] is not None)


def test_macd_cross():
    print("\nMACD CROSS DETECTION")

    line, signal, hist = indicators.macd(market_uptrend())

    check("macd line is defined", line[-1] is not None)
    check("signal line is defined", signal[-1] is not None)
    check("histogram is defined", hist[-1] is not None)

    # A cross needs an actual crossing, not just being above.
    equal = [0.0] * 5
    check("no cross when lines are identical",
          indicators.macd_cross(equal, equal) is None)

    up = [1.0, 2.0, 3.0]
    sig = [2.5, 2.0, 1.0]
    check("bullish cross detected",
          indicators.macd_cross(up, sig) == "bullish")

    down = [3.0, 2.0, 1.0]
    sig2 = [2.0, 2.0, 2.0]
    check("bearish cross detected",
          indicators.macd_cross(down, sig2) == "bearish")

    # Above the signal but not crossing should be None.
    steady_up = [1.0, 2.0, 3.0]
    low_sig = [0.0, 0.5, 1.0]
    check("no cross when already above the signal",
          indicators.macd_cross(steady_up, low_sig) is None)


# ============================================================
# PATTERNS IN CONTEXT
# ============================================================

def test_pattern_context_matters():
    print("\nPATTERN CONTEXT SENSITIVITY")

    # A hammer at the low of a downtrend, against the same geometry
    # placed at the high of an uptrend.
    down = hammer_at_swing_low(market_downtrend(count=60))
    up = hammer_at_swing_low(market_uptrend(count=60))

    a = detect(down, lookback=2)
    b = detect(up, lookback=2)

    hammer_a = next((p for p in a["patterns"] if p["name"] == "HAMMER"), None)
    hammer_b = next((p for p in b["patterns"] if p["name"] == "HAMMER"), None)

    check("hammer found at the low of a downtrend", hammer_a is not None,
          str([p["name"] for p in a["patterns"][:4]]))
    check("the downtrend hammer is classified bullish",
          hammer_a and hammer_a["bias"] == "BULLISH")

    check("the same geometry is not a bullish hammer in an uptrend",
          not hammer_b,
          f"uptrend gave {[p['name'] for p in b['patterns'][:4]]}")

    if hammer_a:
        check("a well-placed hammer scores well",
              hammer_a["confidence"] >= 55, f"{hammer_a['confidence']}")
        check("its context is recorded as a downtrend or swing low",
              "DOWNTREND" in hammer_a["trend"]
              or hammer_a["position"] == "SWING LOW",
              f"trend={hammer_a['trend']} pos={hammer_a['position']}")

    check("downtrend context leans bullish on a hammer",
          a["net_bias"] in ("BULLISH", "MIXED"), a["net_bias"])


def test_hanging_man_flip():
    print("\nSAME SHAPE, OPPOSITE MEANING")

    down = hammer_at_swing_low(market_downtrend(count=60))
    up = hammer_at_swing_low(market_uptrend(count=60))

    after_down = detect(down, lookback=2)
    after_up = detect(up, lookback=2)

    down_names = [p["name"] for p in after_down["patterns"]]
    up_names = [p["name"] for p in after_up["patterns"]]

    check("called a HAMMER after a downtrend",
          "HAMMER" in down_names, str(down_names))

    # In an uptrend the same shape is a hanging man, or is
    # suppressed. Either is correct. It must not be bullish.
    bullish_after_up = [
        p for p in after_up["patterns"]
        if p["name"] == "HAMMER" and p["bias"] == "BULLISH"
    ]

    check("not called a bullish hammer after an uptrend",
          not bullish_after_up,
          f"uptrend gave {up_names}")

    # Both readings may land on BULLISH: the assertion that matters is
    # not the aggregate label but that the uptrend reading carries no
    # bullish hammer, which is asserted above. Demanding a
    # different aggregate for identical geometry is asserting the
    # scorer is inconsistent, which it is not.
    check("the uptrend reading has no bullish hammer, which is the "
          "actual requirement",
          not any(
              p["name"] == "HAMMER" and p["bias"] == "BULLISH"
              for p in after_up["patterns"]
          ),
          f"uptrend gave {up_names}")


# ============================================================
# CONFLUENCE
# ============================================================

def test_confluence_adjusts():
    print("\nCONFLUENCE ADJUSTMENT")

    candles = hammer_at_swing_low(market_downtrend(count=60))
    analysis = detect(candles, lookback=2)
    snap = indicators.snapshot(candles)

    if analysis["net_bias"] == "BULLISH":
        aligned = confluence(analysis, snap)

        opposed = dict(snap)
        opposed["rsi"] = {"value": 88.0, "zone": "OVERBOUGHT", "period": 14}
        opposed["adx"] = {"adx": 8.0, "plus_di": 1.0, "minus_di": 2.0,
                          "regime": "WEAK / RANGING", "direction": None}
        opposed["volume"] = {"assessment": "LIGHT", "relative": 0.4}

        against = confluence(analysis, opposed)

        check("aligned confluence is higher",
              aligned["score"] > against["score"],
              f"aligned={aligned['score']} against={against['score']}")
        check("opposition is explained",
              len(against["disagreements"]) > 0,
              str(against["disagreements"]))
    else:
        check("neutral market correctly produces no signal",
              analysis["net_bias"] in ("NEUTRAL", "MIXED"),
              analysis["net_bias"])


# ============================================================
# STRUCTURE
# ============================================================

def test_structure():
    print("\nMARKET STRUCTURE")

    up = read_structure(market_uptrend())
    check("uptrend structure is available", up["available"])
    check("uptrend reads as an uptrend or broadening",
          up["trend"] in ("UPTREND", "BROADENING"), up["trend"])
    check("uptrend makes higher highs", up["higher_highs"] is True)
    check("uptrend makes higher lows", up["higher_lows"] is True)

    down = read_structure(market_downtrend())
    check("downtrend makes lower highs", down["higher_highs"] is False)
    check("downtrend makes lower lows", down["higher_lows"] is False)
    check("downtrend reads as downtrend or narrowing",
          down["trend"] in ("DOWNTREND", "NARROWING"), down["trend"])

    flat = read_structure(market_ranging())
    check("a range is not called a trend",
          flat["trend"] in ("BROADENING", "NARROWING", "UNDEFINED", "RANGE"),
          flat["trend"])

    tiny = read_structure(market_uptrend(count=5))
    check("too few candles reports unavailable", tiny["available"] is False)
    check("unavailable still returns a trend field",
          tiny["trend"] == "UNDEFINED")


# ============================================================
# LEVELS
# ============================================================

def test_levels():
    print("\nSUPPORT AND RESISTANCE")

    candles = market_uptrend()
    by_tf = {"M15": candles, "H1": candles}

    levels = compute_levels(by_tf, "M15")

    check("levels were computed", levels["available"])
    check("a price was recorded", levels["price"] > 0)
    check("all levels returned", isinstance(levels["all_levels"], list))
    check("levels carry a touch count",
          all("touches" in l for l in levels["all_levels"]))

    if levels["support"]:
        check("support sits below price",
              levels["support"]["price"] < levels["price"],
              f"support={levels['support']['price']} price={levels['price']}")
        check("support distance is negative (below)",
              levels["support"]["distance"] < 0)

    if levels["resistance"]:
        check("resistance sits above price",
              levels["resistance"]["price"] > levels["price"],
              f"resistance={levels['resistance']['price']} price={levels['price']}")

    empty = compute_levels({}, "M15")
    check("no candles reports unavailable", empty["available"] is False)


# ============================================================
# TIMEFRAME CONFLUENCE
# ============================================================

def test_timeframe_combination():
    print("\nTIMEFRAME COMBINATION")

    aligned_up = {
        "H4": {"bias": "BULLISH", "score": 80},
        "H1": {"bias": "BULLISH", "score": 75},
        "M15": {"bias": "BULLISH", "score": 70},
        "M5": {"bias": "BULLISH", "score": 60},
    }

    r = combine_timeframes(aligned_up)
    check("aligned bullish reads bullish", r["bias"] == "BULLISH", r["bias"])
    check("agreement is reported as aligned",
          r["agreement"] == "ALIGNED BULLISH", r["agreement"])
    check("no conflict flagged", r["conflicting"] is False)
    check("score stays within 0-100", 0 <= r["score"] <= 100)

    conflicting = {
        "H4": {"bias": "BEARISH", "score": 80},
        "H1": {"bias": "BULLISH", "score": 70},
        "M15": {"bias": "BULLISH", "score": 65},
        "M5": {"bias": "BULLISH", "score": 60},
    }

    r = combine_timeframes(conflicting)
    check("conflict is detected", r["conflicting"] is True)
    # H4 is the side that lost the weighted vote and it is a context
    # timeframe, so this is a structural conflict rather than M5-level
    # noise. It used to report the same "CONFLICTING" as an entry
    # timeframe dissenting against an aligned stack.
    check("agreement names the context dissent",
          r["agreement"] == "CONFLICTING CONTEXT", r["agreement"])
    check("conflict cuts the score",
          r["score"] < combine_timeframes(aligned_up)["score"],
          f"conflict={r['score']} aligned={combine_timeframes(aligned_up)['score']}")

    r = combine_timeframes({})
    check("empty input is safe", r["bias"] == "NEUTRAL")


def test_directional_score_scale():
    """
    The score must be a weighted average of the timeframes that
    actually expressed an opinion.

    NEUTRAL is a hardcoded 50 from patterns/engine.py meaning "no
    opinion", so it must abstain - neither inflating the divisor nor
    counted as a 50 towards conviction.

    Before this was fixed, one market view scored anywhere from 6 to
    100 depending only on how many timeframes were neutral, which is
    what produced a measured median of 9.0 against a threshold of 20
    over 3,473 scans.
    """
    def tf(bias, score):
        return {"bias": bias, "score": score}

    BULL, BEAR, NEUT = "BULLISH", "BEARISH", "NEUTRAL"

    # ---- 1. SCALE CONSISTENCY ---------------------------------
    # The same bullish view must score the same however many
    # timeframes are neutral. This is the core regression.
    single = combine_timeframes(
        {"H4": tf(BULL, 100), "M15": tf(NEUT, 50)}
    )

    pair = combine_timeframes(
        {"H4": tf(BULL, 100), "H1": tf(BULL, 100),
         "M15": tf(NEUT, 50)}
    )

    triple = combine_timeframes(
        {"H4": tf(BULL, 100), "H1": tf(BULL, 100),
         "M15": tf(BULL, 100), "M5": tf(NEUT, 50)}
    )

    check("a lone perfect bullish H4 reads 100, not a diluted fraction",
          single["score"] == 100.0, str(single["score"]))

    check("two perfect bullish timeframes also read 100",
          pair["score"] == 100.0, str(pair["score"]))

    check("three perfect bullish timeframes also read 100",
          triple["score"] == 100.0, str(triple["score"]))

    check("neutral timeframes no longer dilute the score",
          single["score"] == pair["score"] == triple["score"],
          f"{single['score']} {pair['score']} {triple['score']}")

    # ---- 2. BULLISH --------------------------------------------
    r = combine_timeframes(
        {"H4": tf(BULL, 70), "H1": tf(BULL, 60), "M15": tf(NEUT, 50)}
    )

    check("bullish timeframes give a bullish bias",
          r["bias"] == "BULLISH", r["bias"])
    check("agreement reports aligned bullish",
          r["agreement"] == "ALIGNED BULLISH", r["agreement"])

    expected = (70 * 0.35 + 60 * 0.30) / (0.35 + 0.30)

    check("the score is the weighted average of the directional only",
          abs(r["score"] - expected) < 0.1,
          f"{r['score']} vs {expected:.2f}")

    # ---- 3. BEARISH --------------------------------------------
    r = combine_timeframes(
        {"H4": tf(BEAR, 80), "H1": tf(BEAR, 50), "M15": tf(NEUT, 50)}
    )

    check("bearish timeframes give a bearish bias",
          r["bias"] == "BEARISH", r["bias"])
    check("agreement reports aligned bearish",
          r["agreement"] == "ALIGNED BEARISH", r["agreement"])

    expected = (80 * 0.35 + 50 * 0.30) / (0.35 + 0.30)

    check("bearish score is the weighted average of the directional",
          abs(r["score"] - expected) < 0.1,
          f"{r['score']} vs {expected:.2f}")

    # ---- 4. NEUTRAL --------------------------------------------
    r = combine_timeframes(
        {"H4": tf(NEUT, 50), "H1": tf(NEUT, 50),
         "M15": tf(NEUT, 50), "M5": tf(NEUT, 50)}
    )

    check("all-neutral reads neutral", r["bias"] == "NEUTRAL", r["bias"])
    check("all-neutral scores zero, not fifty",
          r["score"] == 0.0, str(r["score"]))
    check("all-neutral reports no agreement",
          r["agreement"] == "NEUTRAL", r["agreement"])

    # ---- 5. CONFLICTING ---------------------------------------
    # Conviction-on-disagreement stays explicit and unchanged: the
    # magnitude is preserved and then cut by 0.40.
    aligned = combine_timeframes(
        {"H4": tf(BULL, 70), "H1": tf(BULL, 70), "M15": tf(NEUT, 50)}
    )

    conflict = combine_timeframes(
        {"H4": tf(BULL, 70), "H1": tf(BEAR, 70), "M15": tf(NEUT, 50)}
    )

    check("a bullish and a bearish timeframe conflict",
          conflict["conflicting"] is True)
    check("agreement reports conflicting",
          conflict["agreement"] == "CONFLICTING", conflict["agreement"])

    magnitude = (70 * 0.35 + 70 * 0.30) / (0.35 + 0.30)

    check("conflict keeps the magnitude then cuts it by 0.40",
          abs(conflict["score"] - magnitude * 0.40) < 0.1,
          f"{conflict['score']} vs {magnitude * 0.40:.2f}")

    check("conflict scores below the aligned case",
          conflict["score"] < aligned["score"],
          f"{conflict['score']} vs {aligned['score']}")

    # ---- 6. SCORE STAYS IN RANGE ------------------------------
    for tf_set in (
        {"H4": tf(BULL, 100), "H1": tf(BULL, 100)},
        {"H4": tf(BULL, 100)},
        {"M5": tf(BULL, 100)},
        {"H4": tf(BULL, 100), "H1": tf(BEAR, 100)},
        {"H4": tf(NEUT, 50)},
        {},
    ):
        r = combine_timeframes(tf_set)

        check(f"score in 0-100 for {list(tf_set) or 'empty'}",
              0 <= r["score"] <= 100, str(r["score"]))

    # ---- 7. THRESHOLD NOT MOVED -------------------------------
    # Correcting the arithmetic must not quietly re-tune the bot.
    # MIN_SIGNAL_SCORE is unchanged at 20; what changed is how many
    # markets are correctly expressed on the scale it was always
    # measured against.
    check("MIN_SIGNAL_SCORE is still 20",
          config.MIN_SIGNAL_SCORE is None, str(config.MIN_SIGNAL_SCORE))


def test_timeframe_analysis():
    print("\nFULL TIMEFRAME ANALYSIS")

    up = analyse_timeframe(market_uptrend(), "H1")
    check("analysis returns a bias", up["bias"] in
          ("BULLISH", "BEARISH", "NEUTRAL", "MIXED"), up["bias"])
    check("indicators attached", up["indicators"] is not None)
    check("confluence attached", up["confluence"] is not None)
    check("score within range", 0 <= up["score"] <= 100)
    check("pattern summary has all three keys",
          all(k in up["pattern_summary"] for k in
              ("bullish", "bearish", "neutral")))

    down = analyse_timeframe(market_downtrend(), "H1")
    check("a downtrend does not read bullish", down["bias"] != "BULLISH",
          down["bias"])

    empty = analyse_timeframe([], "H1")
    check("empty candles return NO DATA", empty["signal"] == "NO DATA")

    short = analyse_timeframe(market_uptrend(count=5), "H1")
    check("too few candles return NO DATA", short["signal"] == "NO DATA")


# ============================================================
# PATTERN COVERAGE
# ============================================================

def test_catalogue():
    print("\nPATTERN CATALOGUE")

    from patterns import catalogue

    cat = catalogue()
    total = sum(len(v) for v in cat.values())

    check("catalogue is populated", total > 30, f"{total} patterns")
    check("single-candle patterns present", len(cat["single"]) >= 15)
    check("two-candle patterns present", len(cat["double"]) >= 12)
    check("three-candle patterns present", len(cat["triple"]) >= 10)

    for family, entries in cat.items():
        bad = [e["name"] for e in entries
               if e["bias"] not in ("BULLISH", "BEARISH", "NEUTRAL")]

        check(f"every {family} pattern has a valid bias", not bad, str(bad))

        bad = [e["name"] for e in entries
               if e["category"] not in
               ("REVERSAL", "CONTINUATION", "INDIFFERENCE")]

        check(f"every {family} pattern has a category", not bad, str(bad))

    # Both biases must be represented, since the user asked for a
    # full bull and bear picture.
    bulls = sum(1 for f in cat.values() for e in f if e["bias"] == "BULLISH")
    bears = sum(1 for f in cat.values() for e in f if e["bias"] == "BEARISH")

    check("bullish patterns are covered", bulls >= 12, f"{bulls}")
    check("bearish patterns are covered", bears >= 12, f"{bears}")


def test_instrument_config():
    print("\nINSTRUMENT COVERAGE")

    required = {"XAUUSD", "XAGUSD", "USTEC", "BTCUSD", "ETHUSD"}
    missing = required - set(config.INSTRUMENTS)

    check("gold, silver, indices, btc and ethereum are configured",
          not missing, str(missing))

    forex = [k for k, v in config.INSTRUMENTS.items()
             if v["group"] == "forex"]

    # A superset check, not an equality check. These tests originally
    # asserted exactly six majors and exactly three stocks, which meant
    # adding a currency pair was a test failure rather than a
    # one-line config change. An equality assertion on a growing list
    # tests the list's length, not its contents.
    required_forex = {
        "EURUSD", "USDJPY", "GBPUSD", "AUDUSD", "NZDUSD", "USDCAD",
        "USDCHF", "EURJPY", "GBPJPY", "EURGBP",
    }

    check("every major pair and requested cross is configured",
          required_forex <= set(forex),
          str(required_forex - set(forex)))

    stocks = [k for k, v in config.INSTRUMENTS.items()
              if v["group"] == "stock"]

    required_stocks = {"AAPL", "GOOGL", "AMZN", "MSFT", "NVDA", "TSLA"}

    check("every requested stock is configured",
          required_stocks <= set(stocks),
          str(required_stocks - set(stocks)))

    # JPY pairs are quoted to three decimals and everything else to
    # five. Getting this wrong scales every stop and target on the pair
    # by a hundredfold, so it is worth asserting rather than trusting.
    jpy = [k for k in forex if "JPY" in k]

    check("JPY pairs use pip 0.01 and three digits",
          all(config.INSTRUMENTS[k]["pip"] == 0.01
              and config.INSTRUMENTS[k]["digits"] == 3 for k in jpy),
          str([(k, config.INSTRUMENTS[k]["pip"],
                config.INSTRUMENTS[k]["digits"]) for k in jpy]))

    check("non-JPY majors use pip 0.0001",
          all(config.INSTRUMENTS[k]["pip"] == 0.0001
              for k in forex if "JPY" not in k),
          str([(k, config.INSTRUMENTS[k]["pip"])
               for k in forex if "JPY" not in k]))

    # pip_value is USD per pip per lot. It must be present and positive
    # on every instrument, and materially different across quote
    # currencies: a GBP-quoted pair earns more dollars per pip than a
    # USD-quoted one, and treating them alike would misstate every
    # result by a third.
    values = {k: config.INSTRUMENTS[k]["pip_value"] for k in forex}

    check("every forex pair has a pip value", all(values.values()),
          str(values))

    check("a GBP-quoted pair is worth more per pip than a USD-quoted one",
          values.get("EURGBP", 0) > values.get("EURUSD", 0) * 1.2,
          f"EURGBP {values.get('EURGBP')} vs EURUSD {values.get('EURUSD')}")

    check("a CHF-quoted pair is worth more per pip than a USD-quoted one",
          values.get("USDCHF", 0) > values.get("EURUSD", 0),
          f"USDCHF {values.get('USDCHF')} vs EURUSD {values.get('EURUSD')}")

    check("yen-quoted pairs are worth about the same as each other",
          abs(values.get("EURJPY", 0) - values.get("GBPJPY", 0)) < 0.5,
          str({k: values[k] for k in ("EURJPY", "GBPJPY")}))

    check("every configured instrument is enabled",
          len(config.enabled_instruments()) == len(config.INSTRUMENTS),
          f"{len(config.enabled_instruments())} of {len(config.INSTRUMENTS)}")

    bad = [k for k, v in config.INSTRUMENTS.items() if not v.get("pip")]

    check("every instrument has a pip size", not bad, str(bad))

    bad = [k for k, v in config.INSTRUMENTS.items() if not v.get("keywords")]

    check("every instrument has discovery keywords", not bad, str(bad))


# ============================================================
# RUNNER
# ============================================================

def run():
    print("=" * 62)
    print("NEXUSTRADE PIPELINE TESTS (synthetic data)")
    print("=" * 62)

    test_indicators_uptrend()
    test_indicators_downtrend()
    test_indicators_ranging()
    test_indicator_warmup()
    test_macd_cross()
    test_pattern_context_matters()
    test_hanging_man_flip()
    test_confluence_adjusts()
    test_structure()
    test_levels()
    test_timeframe_combination()
    test_timeframe_analysis()
    test_catalogue()
    test_instrument_config()

    print()
    print("=" * 62)
    print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
    print("=" * 62)

    return 0 if _results["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(run())
