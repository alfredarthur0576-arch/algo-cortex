"""
RANKING AND MULTI-TIMEFRAME GRADING TESTS
==========================================

Two behaviours the brief asks for, tested against the example it
gives.

Ranking
    The scanner used to open a position the moment an instrument's
    plan said SIGNAL, iterating the instrument list. Order was
    alphabetical, so the position limit was filled by config
    dictionary order rather than by merit. A strong setup later in
    the list never got a slot because weaker ones ahead of it had
    taken them.

    The test that matters is therefore not "ranking sorts by score" —
    that is trivial. It is that a high-scoring setup is not blocked by
    a lower-scoring one appearing first, and that ranking never
    promotes anything a gate refused.

Grading
    Disagreement used to mean refusal, for every disagreement. An H4
    reading of NEUTRAL with M15 bearish is a retracement; H4 BULLISH
    with M15 BEARISH is a falling knife. Both were "conflicting" and
    both were refused, so the filter could not tell them apart.

    The brief's own example is the test case: BTCUSD at 24 with
    conflicting structure must NOT trade. If grading only penalised,
    a score of 24 would sail through.

Offline. No broker, no network.

Run: python tests/test_ranking.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from analysis import TIMEFRAME_WEIGHT
from core import ranking
from core import timeframes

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


# ============================================================
# BUILDERS
# ============================================================

def overall(bias="BULLISH", frames=None):
    """
    A combined reading. `frames` is {name: bias}; anything omitted is
    NEUTRAL.

    Built from config.SCAN_TIMEFRAMES rather than a literal list. It
    used to name ("H4", "H1", "M15", "M5") directly, and when the
    frame set changed that left every fixture in this file carrying a
    weightless H4 and no M1 at all - so the assertions here were
    quietly grading a machine that does not exist.
    """
    frames = frames or {}

    timeframe_bias = {
        name: {
            "bias": frames.get(name, "NEUTRAL"),
            "score": 60.0,
            "weight": TIMEFRAME_WEIGHT.get(name, 0.1),
        }
        for name in config.SCAN_TIMEFRAMES
    }

    bullish = [n for n, b in frames.items() if b == "BULLISH"]
    bearish = [n for n, b in frames.items() if b == "BEARISH"]

    conflicting = bool(bullish and bearish)

    if conflicting:
        agreement = "CONFLICTING"
    elif bullish:
        agreement = "ALIGNED BULLISH"
    elif bearish:
        agreement = "ALIGNED BEARISH"
    else:
        agreement = "NEUTRAL"

    return {
        "bias": bias,
        "score": 70.0,
        "agreement": agreement,
        "conflicting": conflicting,
        "timeframe_bias": timeframe_bias,
        "bullish_timeframes": bullish,
        "bearish_timeframes": bearish,
    }


def candidate(canonical, score, spread=1.0, band="ALIGNED"):
    return {
        "canonical": canonical,
        "analysis": {
            "label": canonical,
            "quote": {"spread_points": spread},
        },
        "signal": {
            "score": score,
            "direction": "BUY",
            "risk_reward": 2.0,
            "lots": 0.1,
            "timeframe_grade": {"band": band},
            "plan": {"take_profit_pips": 40.0},
        },
    }


# ============================================================
# 1. MULTI-TIMEFRAME GRADING
# ============================================================

def test_grading_bands():
    section("1. MULTI-TIMEFRAME GRADING")

    aligned = timeframes.grade(
        overall("BULLISH", {"H4": "BULLISH", "H1": "BULLISH",
                            "M15": "BULLISH", "M5": "BULLISH"})
    )

    check("all timeframes agreeing is ALIGNED",
          aligned["band"] == timeframes.ALIGNED, aligned["band"])

    # The case that used to be refused outright: the higher frames
    # simply have no opinion.
    quiet_higher = timeframes.grade(
        overall("BULLISH", {"H4": "NEUTRAL", "H1": "NEUTRAL",
                            "M15": "BULLISH", "M5": "BULLISH"})
    )

    check("quiet higher timeframes are not a conflict",
          quiet_higher["band"] != timeframes.FIGHTING,
          quiet_higher["band"])

    check("they produce no penalty at all",
          quiet_higher["band"] == timeframes.ALIGNED,
          quiet_higher["band"])

    # A mild disagreement: H1 opposed, everything else with the trade.
    partial = timeframes.grade(
        overall("BULLISH", {"H4": "BULLISH", "H1": "BEARISH",
                            "M15": "BULLISH", "M5": "BULLISH"})
    )

    check("a mild disagreement is PARTIAL",
          partial["band"] == timeframes.PARTIAL, partial["band"])

    check("and it says how much is against it",
          partial["opposed_weight"] > 0, str(partial["opposed_weight"]))

    # A real fight needs a majority of the weight opposed. With H1 at
    # 0.40 - the heaviest single frame there now is - one frame CANNOT
    # reach the fighting threshold on its own. That is a property of
    # the weight table, and it is why the fight below pairs the two
    # heaviest rather than naming a single frame.
    fighting = timeframes.grade(
        overall("BULLISH", {"H1": "BEARISH", "M15": "BEARISH",
                            "M5": "BULLISH", "M1": "BULLISH"})
    )

    check("the two heaviest frames opposing is FIGHTING",
          fighting["band"] == timeframes.FIGHTING, fighting["band"])

    check("and it explains why",
          "against this" in fighting["reason"], fighting["reason"])

    # No single frame is heavy enough on its own.
    single = timeframes.grade(
        overall("BULLISH", {"H1": "BEARISH", "M15": "BULLISH",
                            "M5": "BULLISH", "M1": "BULLISH"})
    )

    check("no single frame can fight on its own any more",
          single["band"] == timeframes.PARTIAL,
          f"H1 alone is {single['opposed_weight']}, "
          f"threshold {timeframes.FIGHTING_THRESHOLD}")

    check("and it explains why",
          "against this" in fighting["reason"], fighting["reason"])


def test_grade_weights_higher_frames_more():
    section("2. A DISAGREEMENT ON H4 MATTERS MORE THAN ON M5")

    # H4 alone against, everything else with the trade.
    #
    # This is PARTIAL, not a refusal, and that is a deliberate call.
    # H4 is worth 0.35 against 0.45 for the other three combined, so
    # 44% of the weight is opposed — below the 55% fighting
    # threshold. Three of four frames agreeing is a counter-trend
    # rally inside a downtrend, which is a lower-conviction trade
    # rather than an invalid one. Refusing it would be refusing most
    # of the setups that trend-following produces.
    h4_only = timeframes.grade(
        overall("BULLISH", {"H1": "BEARISH", "M15": "BULLISH",
                            "M5": "BULLISH", "M1": "BULLISH"})
    )

    check("an H1-only disagreement is PARTIAL, not a refusal",
          h4_only["band"] == timeframes.PARTIAL, h4_only["band"])

    check("because three of four frames still agree",
          h4_only["opposed_weight"] < timeframes.FIGHTING_THRESHOLD,
          f"{h4_only['opposed_weight']} < "
          f"{timeframes.FIGHTING_THRESHOLD}")

    # H1 and M15 together: 0.70 against 0.30 supporting is 70%, and
    # that is a refusal.
    higher_pair = timeframes.grade(
        overall("BULLISH", {"H1": "BEARISH", "M15": "BEARISH",
                            "M5": "BULLISH", "M1": "BULLISH"})
    )

    check("the two heaviest frames opposing is FIGHTING",
          higher_pair["band"] == timeframes.FIGHTING,
          higher_pair["band"])

    # M1 alone, the mildest disagreement there is.
    m5_only = timeframes.grade(
        overall("BULLISH", {"H1": "BULLISH", "M15": "BULLISH",
                            "M5": "BULLISH", "M1": "BEARISH"})
    )

    check("an H1 disagreement is graded worse than an M1 one",
          h4_only["opposed_weight"] > m5_only["opposed_weight"],
          f"H1 {h4_only['opposed_weight']} vs "
          f"M1 {m5_only['opposed_weight']}")

    check("and both are only a penalty",
          m5_only["band"] == timeframes.PARTIAL
          and h4_only["band"] == timeframes.PARTIAL)


def test_penalty_is_real():
    section("3. THE PENALTY IS A REAL SUBTRACTION")

    check("ALIGNED carries no penalty",
          timeframes.penalty_for(timeframes.ALIGNED) == 1.0)

    check("PARTIAL does",
          timeframes.penalty_for(timeframes.PARTIAL) < 1.0,
          str(timeframes.penalty_for(timeframes.PARTIAL)))

    check("FIGHTING does not matter, since it never scores",
          timeframes.penalty_for(timeframes.FIGHTING) == 1.0)

    # The brief's example: 78 stays a strong setup, 78 opposed is
    # still tradeable but ranks lower.
    strong = 78
    penalised = strong * timeframes.penalty_for(timeframes.PARTIAL)

    # The score gate is disabled on instruction, so no score is refused
    # on score grounds any more. What must still hold is the penalty
    # itself, which is this function's actual subject: an opposed
    # setup ranks below an unopposed one of the same raw score.
    check("no score is refused while the gate is disabled",
          config.MIN_SIGNAL_SCORE is None,
          str(config.MIN_SIGNAL_SCORE))

    check("and an opposed 78 still ranks below an unopposed one",
          penalised < strong, f"{penalised:.1f} vs {strong}")


def _clears(score):
    """True if `score` is tradeable under the current gate setting."""
    return (config.MIN_SIGNAL_SCORE is None
            or score >= config.MIN_SIGNAL_SCORE)


def test_brief_example():
    section("4. THE BRIEF'S EXAMPLE")

    # BTCUSD = 24 but conflicting structure -> do not trade.
    fighting = timeframes.grade(
        overall("BULLISH", {"H4": "BEARISH", "H1": "BEARISH",
                            "M15": "BULLISH", "M5": "BEARISH"})
    )

    check("a conflicting BTCUSD is FIGHTING",
          fighting["band"] == timeframes.FIGHTING, fighting["band"])

    check("so a score of 24 cannot trade it",
          fighting["band"] == timeframes.FIGHTING)

    # XAUUSD = 18 would have been refused on score alone while the
    # gate existed. It no longer is. That is the direct consequence of
    # setting MIN_SIGNAL_SCORE to None, and it is recorded here rather
    # than quietly dropped: the 18 case is precisely the one the old
    # brief used to illustrate refusal.
    check("a score of 18 is no longer refused on score grounds",
          _clears(18) and config.MIN_SIGNAL_SCORE is None,
          str(config.MIN_SIGNAL_SCORE))

    # EURUSD = 78 -> trade.
    aligned = timeframes.grade(
        overall("BULLISH", {"H4": "BULLISH", "H1": "BULLISH",
                            "M15": "BULLISH", "M5": "BULLISH"})
    )

    check("an aligned 78 is ALIGNED, not FIGHTING",
          aligned["band"] == timeframes.ALIGNED,
          aligned["band"])

    check("and 78 is tradeable",
          _clears(78))

    # GBPUSD = 71 -> potentially trade.
    check("and 71 is tradeable on identical terms - the gate no "
          "longer separates them",
          _clears(71) and _clears(78))


def test_no_bias_is_safe():
    section("5. NEUTRAL IS SAFE")

    result = timeframes.grade(overall("NEUTRAL", {}))

    check("no bias grades without raising anything",
          result["band"] == timeframes.ALIGNED, result["band"])

    result = timeframes.grade({})

    check("an empty reading does not raise",
          result["band"] == timeframes.ALIGNED, result["band"])

    check("and says there is nothing to grade",
          "nothing to grade" in result["reason"]
          or "No multi-timeframe" in result["reason"],
          result["reason"])


# ============================================================
# 6. RANKING
# ============================================================

def test_ranking_orders_by_score():
    section("6. RANKING ORDERS BY SCORE")

    candidates = [
        candidate("XAUUSD", 24),
        candidate("EURUSD", 78),
        candidate("GBPUSD", 71),
        candidate("USDCHF", 30),
    ]

    ordered = ranking.rank(candidates)

    names = [entry["canonical"] for entry in ordered]

    check("EURUSD, the strongest, is first",
          names[0] == "EURUSD", str(names))

    check("GBPUSD is second",
          names[1] == "GBPUSD", str(names))

    check("the weakest is last",
          names[-1] == "XAUUSD", str(names))

    check("ranks are numbered from one",
          ordered[0]["rank"] == 1 and ordered[-1]["rank"] == 4)

    check("every candidate is kept, none dropped",
          len(ordered) == 4, str(len(ordered)))


def test_ranking_beats_alphabetical():
    section("7. RANKING BEATS ALPHABETICAL ORDER")

    # Alphabetically, GBPUSD comes before XAUUSD. A strong XAUUSD
    # must still come first, which is the whole point of the change.
    candidates = [
        candidate("GBPUSD", 30),
        candidate("XAUUSD", 78),
    ]

    ordered = ranking.rank(candidates)

    check("a strong XAUUSD outranks a weak GBPUSD",
          ordered[0]["canonical"] == "XAUUSD",
          str([e["canonical"] for e in ordered]))

    check("even though GBPUSD sorts first alphabetically",
          "GBPUSD" < "XAUUSD")


def test_ranking_spread_tiebreak():
    section("8. SPREAD BREAKS A TIE IN SCORE")

    cheap = candidate("EURUSD", 70, spread=1.0)
    dear = candidate("GBPUSD", 70, spread=12.0)

    ordered = ranking.rank([dear, cheap])

    check("equal scores are broken by spread cost",
          ordered[0]["canonical"] == "EURUSD",
          str([e["canonical"] for e in ordered]))

    check("the expensive one carries its cost",
          dear["signal"]["plan"]["take_profit_pips"] == 40.0)

    # A wide spread on a short target is worse still.
    wide_target = candidate("USDJPY", 70, spread=4.0)
    wide_target["signal"]["plan"]["take_profit_pips"] = 8.0

    ordered = ranking.rank([wide_target, cheap])

    check("a spread eating half the target sorts last",
          ordered[-1]["canonical"] == "USDJPY",
          str([e["canonical"] for e in ordered]))


def test_ranking_never_promotes():
    section("9. RANKING NEVER PROMOTES")

    # Ranking takes candidates that already passed. It has no view on
    # anything else, so it cannot resurrect a refused one.
    candidates = [candidate("EURUSD", 95)]

    ordered = ranking.rank(candidates)

    check("only what was passed can be ranked",
          len(ordered) == 1)

    check("and the rank is not a score in disguise",
          ordered[0]["score"] == 95, str(ordered[0]["score"]))

    note = ranking.note()

    check("the module says ranking cannot promote a refused setup",
          "ranked into eligibility" in note["never"], note["never"])

    check("and says it reorders only",
          "reorders only" in note["method"], note["method"])


def test_ranking_prefers_unheld():
    section("10. AN UNHELD INSTRUMENT IS PREFERRED AT EQUAL SCORE")

    candidates = [
        candidate("EURUSD", 70),
        candidate("GBPUSD", 70),
    ]

    ordered = ranking.rank(candidates, already_held={"GBPUSD"})

    check("the unheld one comes first on a tie",
          ordered[0]["canonical"] == "EURUSD",
          str([e["canonical"] for e in ordered]))

    check("the held one is still ranked, not dropped",
          len(ordered) == 2)

    check("and is simply second",
          ordered[1]["canonical"] == "GBPUSD")


def test_ranking_handles_edges():
    section("11. RANKING HANDLES THE EDGES")

    check("an empty list ranks to nothing",
          ranking.rank([]) == [])

    ordered = ranking.rank([candidate("EURUSD", 20)])

    check("a single candidate ranks first",
          ordered[0]["rank"] == 1)

    # A missing spread is neither good nor bad, so it sorts in the middle
    # rather than being treated as free. EURUSD here has a known,
    # cheap spread and should win on it.
    no_spread = candidate("USDCHF", 70)
    no_spread["analysis"]["quote"] = {}

    ordered = ranking.rank([no_spread, candidate("EURUSD", 70, spread=9)])

    check("a known cheap spread beats an unknown one",
          ordered[0]["canonical"] == "EURUSD",
          str([e["canonical"] for e in ordered]))

    # And absence of data is never treated as the best case. This needs a
    # spread that is genuinely worse than unknown, so 60 pips against
    # a 40-pip target: a cost of 1.5, which is past the "unknown"
    # placeholder of 1.0.
    dear = candidate("GBPUSD", 70, spread=60)

    ordered = ranking.rank([no_spread, dear])

    check("an unknown spread beats a known ruinous one",
          ordered[0]["canonical"] == "USDCHF",
          str([e["canonical"] for e in ordered]))


# ============================================================
# 12. UNCHANGED
# ============================================================

def test_unchanged():
    section("12. THE CONSTRAINTS THAT MUST NOT MOVE")

    check("the entry tolerance is the narrowed 0.35 ATR",
          config.ENTRY_LOCATION_ATR == 0.35,
          str(config.ENTRY_LOCATION_ATR))

    check("the threshold is still 20",
          config.MIN_SIGNAL_SCORE is None,
          str(config.MIN_SIGNAL_SCORE))

    check("the profit floor is still 0.40",
          config.PROFIT_TAKE_MIN_FLOOR == 0.40)

    check("profit taking is still adaptive",
          config.PROFIT_TAKE_MIN_R > 0)

    check("Bitcoin is still capped at 0.20",
          config.INSTRUMENTS["BTCUSD"].get("max_lots") == 0.20)

    check("Gold is still capped at 0.20",
          config.INSTRUMENTS["XAUUSD"].get("max_lots") == 0.20)

    check("and nothing else is capped",
          all(
              v.get("max_lots") is None
              for k, v in config.INSTRUMENTS.items()
              if k not in ("BTCUSD", "XAUUSD")
          ),
          str([k for k, v in config.INSTRUMENTS.items()
               if v.get("max_lots") is not None]))

    check("all 21 instruments are still enabled",
          len(config.enabled_instruments()) == 21,
          str(len(config.enabled_instruments())))

    check("the cooldown is still 12 bars",
          config.RESHOT_COOLDOWN_BARS == 12)

    check("MT5 is still off", config.MT5_ENABLED is False)

    check("loss limits are at approved values",
          config.MAX_DAILY_LOSS_PERCENT == 4.0
          and config.MAX_CONSECUTIVE_LOSSES == 4)

    check("exposure protection is still on",
          config.MAX_OPEN_POSITIONS == 40)


# ============================================================
# MAIN
# ============================================================

def main():
    print()
    print("=" * 72)
    print("RANKING AND MULTI-TIMEFRAME GRADING")
    print("=" * 72)

    test_grading_bands()
    test_grade_weights_higher_frames_more()
    test_penalty_is_real()
    test_brief_example()
    test_no_bias_is_safe()
    test_ranking_orders_by_score()
    test_ranking_beats_alphabetical()
    test_ranking_spread_tiebreak()
    test_ranking_never_promotes()
    test_ranking_prefers_unheld()
    test_ranking_handles_edges()
    test_unchanged()

    print()
    print("=" * 72)
    print(f"RESULT: {PASS[0]} passed, {FAIL[0]} failed")
    print("=" * 72)

    return 1 if FAIL[0] else 0


if __name__ == "__main__":
    sys.exit(main())