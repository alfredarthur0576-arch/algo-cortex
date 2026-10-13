"""
Learning layer tests.

The learning layer is the one part of the bot that changes its own
behaviour, which makes it the part most worth being suspicious of.
A bug here does not produce a crash. It produces confident,
self-reinforcing nonsense: the bot down-weights a pattern that was
never given a fair test, and never trades it again.

So these tests focus on the failure modes rather than the happy
path. Specifically: thin evidence must produce no adjustment, a
single lucky trade must not move anything, and a genuinely bad
pattern must be caught.
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from learning import patterns as lp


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
# SHRINKAGE
# ============================================================

def test_shrinkage():
    print("\nBAYESIAN SHRINKAGE")

    # _shrink(observed_trades, wins, ...). Zero evidence must produce
    # the prior exactly, whichever way it is called.
    check("no trades gives the prior",
          lp._shrink(0, 0) == 0.5)

    check("zero trades via keyword also gives the prior",
          lp._shrink(observed=0, wins=0) == 0.5)

    # _shrink takes the trade count and the win count, not a rate.
    # Three wins should barely move the needle.
    thin_good = lp._shrink(3, 3)
    check("3 wins out of 3 barely moves off the prior",
          abs(thin_good - 0.5) < 0.12,
          f"got {thin_good:.3f}")

    # Thirty wins out of thirty should move meaningfully, though the
    # prior is deliberately strong so nothing reaches certainty
    # quickly.
    thick_good = lp._shrink(30, 30)
    check("30 wins out of 30 moves toward the observation",
          thick_good > 0.70, f"got {thick_good:.3f}")

    check("a perfect record needs real evidence",
          thick_good > thin_good,
          f"thin={thin_good:.3f} thick={thick_good:.3f}")

    # Symmetry: 30 losses should be symmetric to 30 wins.
    thick_bad = lp._shrink(30, 0)
    check("30 losses is the mirror of 30 wins",
          abs((thick_good - 0.5) + (thick_bad - 0.5)) < 0.01,
          f"good={thick_good:.3f} bad={thick_bad:.3f}")

    # A perfect record on thin evidence must never reach 1.0.
    check("no amount of thin evidence reaches certainty",
          lp._shrink(2, 2) < 0.60)

    # A large sample of near-perfect results should approach the
    # observation.
    # With a prior of 40, a genuinely large sample is needed to
# approach the observation. 2000 trades is about how much history
# a well-traded pattern accumulates over a year of demo running.
    huge_good = lp._shrink(2000, 1900)
    check("a large strong sample approaches the observation",
          huge_good > 0.93, f"got {huge_good:.3f}")


# ============================================================
# WEIGHTING
# ============================================================

def test_weights_thin_evidence():
    print("\nWEIGHTS: THIN EVIDENCE")

    # A realistic small sample: two wins at a plausible 1R.
    #
    # The avg_r here is deliberately not 2.0. An average of 2R over
    # a real sample means essentially every trade hit the full
    # target, which does not happen. Testing with it would prove
    # nothing about realistic thin evidence.
    thin = {"pattern": "X", "trades": 2, "wins": 2, "win_rate": 1.0,
            "avg_r": 1.0, "net_profit": 200.0}

    weight = lp.compute_weight(thin)

    check("2 perfect trades produce no real boost",
          abs(weight - 1.0) < 0.08, f"got {weight}")

    check("2 perfect trades cannot reach the maximum",
          weight < lp.WEIGHT_MAX * 0.6, f"got {weight}")

    check("the weight stays inside its clamp",
          lp.WEIGHT_MIN <= weight <= lp.WEIGHT_MAX)

    check("missing statistics produce a neutral weight",
          lp.compute_weight(None) == 1.0)


def test_weights_real_evidence():
    print("\nWEIGHTS: REAL EVIDENCE")

    good = {"pattern": "GOOD", "trades": 40, "wins": 28,
            "win_rate": 0.70, "avg_r": 0.85, "net_profit": 900.0}

    bad = {"pattern": "BAD", "trades": 40, "wins": 10,
           "win_rate": 0.25, "avg_r": -0.75, "net_profit": -900.0}

    good_weight = lp.compute_weight(good)
    bad_weight = lp.compute_weight(bad)

    check("a genuinely good pattern is promoted",
          good_weight > 1.15, f"got {good_weight}")

    check("a genuinely bad pattern is demoted",
          bad_weight < 0.75, f"got {bad_weight}")

    check("good beats bad", good_weight > bad_weight)

    check("neither exceeds the clamp",
          good_weight <= lp.WEIGHT_MAX)
    check("neither falls below the clamp",
          bad_weight >= lp.WEIGHT_MIN)

    check("a losing pattern can be suspended",
          bad_weight < lp.SUSPEND_BELOW,
          f"got {bad_weight}, suspend below {lp.SUSPEND_BELOW}")


def test_weights_catch_giveback():
    print("\nWEIGHTS: WIN RATE THAT HIDES LOSSES")

    # Wins often but gives back everything. Win rate alone would
    # call this excellent.
    giveback = {"pattern": "GIVEBACK", "trades": 30, "wins": 24,
                "win_rate": 0.80, "avg_r": -0.20, "net_profit": -60.0}

    weight = lp.compute_weight(giveback)

    check("a high win rate with negative R is not promoted",
          weight < 1.0, f"got {weight}")

    # The mirror: low win rate, big winners.
    low_wr_big_r = {"pattern": "SNIPER", "trades": 30, "wins": 12,
                    "win_rate": 0.40, "avg_r": 0.60,
                    "net_profit": 700.0}

    weight2 = lp.compute_weight(low_wr_big_r)

    check("a low win rate with strong R is still promoted",
          weight2 > 1.0, f"got {weight2}")


# ============================================================
# SIGNAL SCORING
# ============================================================

def make_analysis(patterns_list, score=70.0, bias="BULLISH"):
    """
    Patterns carry descending confidence so the driver ordering has
    something to sort on. Without it the engine falls back to list
    order, and a test asserting which patterns drove the score would
    be asserting the fixture rather than the behaviour.
    """
    total = len(patterns_list) or 1

    return {
        "canonical": "XAUUSD",
        "overall": {"bias": bias, "score": score},
        "timeframes": {
            "M15": {
                "patterns": [
                    {
                        "name": name,
                        "confidence": 90 - (i * (60 / total)),
                        "adjusted_confidence": 90 - (i * (60 / total)),
                    }
                    for i, name in enumerate(patterns_list)
                ]
            }
        },
    }


def test_signal_scoring():
    print("\nSIGNAL SCORING")

    weights = {
        "weights": {"HAMMER": 1.4, "ENGULFING": 0.6},
        "by_context": {"XAUUSD::HAMMER": 1.5},
        "suspended": [],
        "statistics": {"HAMMER": {"trades": 40}},
        "min_trades": 8,
        "built_from": 80,
    }

    up = lp.score_signal(
        make_analysis(["HAMMER", "ENGULFING"]), weights
    )
    down = lp.score_signal(
        make_analysis(["BAD", "WORSE"]),
        {**weights, "weights": {"BAD": 0.6, "WORSE": 0.6}},
    )
    strong = lp.score_signal(
        make_analysis(["HAMMER", "MORNING STAR"]),
        {**weights, "weights": {"HAMMER": 1.5, "MORNING STAR": 1.5}},
    )

    # Two strong patterns together must raise the score. A mixed
    # pair like HAMMER x1.5 with ENGULFING x0.6 nets out slightly
    # below neutral, which is correct, so it is asserted separately.
    check("two strong patterns raise the score",
          strong["learned_score"] > strong["base_score"],
          f"{strong['base_score']} -> {strong['learned_score']}")

    check("weak patterns lower the score",
          down["learned_score"] < down["base_score"],
          f"{down['base_score']} -> {down['learned_score']}")

    check("the applied weights are reported",
          len(up["applied"]) == 2, str(up["applied"]))

    check("only the driving patterns are weighted",
          len(up["applied"]) <= 3)

    check("per-instrument context overrides the global weight",
          up["applied"][0]["weight"] == 1.5,
          str(up["applied"]))

    check("drivers are ordered by confidence, not list order",
          up["applied"][0]["pattern"] == "HAMMER",
          str(up["applied"]))

    check("a mixed pair nets out near neutral",
          0.85 < up["combined_weight"] < 1.05,
          str(up["combined_weight"]))

    # No patterns means no adjustment, ever.
    none_result = lp.score_signal(
        make_analysis([]),
        {"weights": {"HAMMER": 1.5}, "by_context": {},
         "suspended": [], "statistics": {}, "min_trades": 8,
         "built_from": 0},
    )
    check("a chart with no patterns is not adjusted",
          none_result["learned_score"] == none_result["base_score"])

    # A suspended driver must be flagged.
    suspended = lp.score_signal(
        make_analysis(["BAD"]),
        {"weights": {"BAD": 0.4}, "by_context": {},
         "suspended": ["BAD"], "statistics": {"BAD": {"trades": 40}},
         "min_trades": 8, "built_from": 40},
    )
    check("a suspended pattern is flagged",
          suspended["suspended_hit"] is True)

    # Scores must stay in range even with absurd weights.
    extreme = lp.score_signal(
        make_analysis(["A", "B", "C"]),
        {"weights": {"A": 0.01, "B": 0.01, "C": 0.01},
         "by_context": {}, "suspended": [], "statistics": {},
         "min_trades": 8, "built_from": 0},
    )
    check("absurd weights cannot push the score below zero",
          0 <= extreme["learned_score"] <= 100,
          str(extreme["learned_score"]))


# ============================================================
# REGIME
# ============================================================

def test_regime():
    print("\nREGIME DETECTION")

    from learning import regime

    def candle(o, h, l, c, t):
        return {"time": t, "open": o, "high": h, "low": l, "close": c,
                "volume": 1000, "spread": 1, "real_volume": 0}

    # A strong trend: sustained direction, wide range conversion.
    trending = []
    price = 100.0
    for i in range(100):
        price += 1.0
        trending.append(candle(price - 1, price + 0.5, price - 1.5,
                               price, 1700000000 + i * 3600))

    info = regime.detect_regime(trending)
    check("a sustained advance reads as trending",
          "TRENDING" in info["regime"], info["regime"])
    check("an uptrend reports UP direction",
          info["direction"] == "UP", info["direction"])

    # A range: oscillating with no net progress.
    #
    # Amplitude has to be large relative to per-bar noise, or the
    # efficiency ratio reads high and the classifier calls it
    # transitional. Real ranges look like this: the swings are big,
    # the net displacement is zero.
    import math

    ranging = []
    for i in range(100):
        # A full cycle every 40 bars, so the last 20 bars cover
        # exactly half a cycle and barely move net.
        mid = 100 + math.sin((i / 40) * 2 * math.pi) * 5
        ranging.append(candle(mid - 0.6, mid + 0.8, mid - 0.8,
                              mid + 0.2, 1700000000 + i * 3600))

    info2 = regime.detect_regime(ranging)
    check("an oscillation reads as ranging",
          info2["regime"] == "RANGING",
          f"{info2['regime']} (ADX {info2['adx']}, "
          f"efficiency {info2['efficiency']})")

    check("too little history reports UNKNOWN",
          regime.detect_regime([])["regime"] == "UNKNOWN")
    check("too little history reports UNKNOWN",
          regime.detect_regime([candle(1, 1, 1, 1, 1)])["regime"]
          == "UNKNOWN")

    # Ranging must reduce conviction, trending must not.
    check("ranging reduces conviction",
          regime.regime_bias({"regime": "RANGING"}) < 1.0)
    check("trending increases conviction",
          regime.regime_bias({"regime": "TRENDING_UP"}) >= 1.0)
    check("transitional barely changes conviction",
          abs(regime.regime_bias({"regime": "TRANSITIONAL"}) - 1.0) < 0.15)
    check("unknown regime is neutral",
          regime.regime_bias({"regime": "UNKNOWN"}) == 1.0)


# ============================================================
# REPORTING
# ============================================================

def test_report():
    print("\nREPORTING")

    report = lp.report()

    check("a report is produced", isinstance(report, dict))
    check("it states the evidence threshold",
          report["min_trades"] == lp.MIN_TRADES_FOR_WEIGHT)
    check("it explains the shrinkage",
          "shrunk toward neutral" in report["note"].lower())
    check("it states the evidence quality",
          report["evidence"] in ("none yet", "thin", "moderate", "plenty"))
    check("it reports the prior strength",
          report["prior_strength"] == lp.PRIOR_STRENGTH)
    check("pattern count is an integer",
          isinstance(report["pattern_count"], int))


# ============================================================
# RUNNER
# ============================================================

def run():
    print("=" * 66)
    print("ALgO-CORTEX LEARNING LAYER TESTS")
    print("=" * 66)

    test_shrinkage()
    test_weights_thin_evidence()
    test_weights_real_evidence()
    test_weights_catch_giveback()
    test_signal_scoring()
    test_regime()
    test_report()

    print()
    print("=" * 66)
    print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
    print("=" * 66)

    return 0 if _results["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(run())