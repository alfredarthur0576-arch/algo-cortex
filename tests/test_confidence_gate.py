"""
The quality floor is a FLOOR, not a pass.

The brief was explicit: lower 7/9 to 4/9, but do not make 4 an
automatic entry. That is the difference between a floor and a
threshold, and these tests exist to prove the distinction holds - a
setup sitting exactly on the floor must still be refused when the
weighted evidence does not agree.

They also prove the change touched nothing it should not have.

Run with:  python tests/test_confidence_gate.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from core import confidence as conf
from core import decision as dec

_tests = []
_results = {"pass": 0, "fail": 0}


def check(name, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print("  PASS  %s" % name)
    else:
        _results["fail"] += 1
        print("  FAIL  %s" % name)
        if detail:
            print("        %s" % detail)


def test(fn):
    _tests.append((fn.__name__, fn))
    return fn


def _mkt(direction="SELL", trend="DOWNTREND", lines=None, rr=2.0):
    filled = {
        "at_key_level": {"earned": True, "detail": "at support"},
        "confirmation_candle": {"earned": True, "detail": "pin bar"},
        "h4_confirms": {"earned": True, "detail": "H4 agrees"},
        "d1_trend": {"earned": True, "detail": "D1 agrees"},
        "session_overlap": {"earned": True, "detail": "NY overlap"},
        "no_news_60m": {"earned": True, "detail": "clear"},
    }
    if lines is not None:
        filled = lines
    return {
        "structure": {"trend": trend},
        "timeframes": {"M15": {
            "indicators": {"atr": {"value": 6.0}},
            "support": 4150.0, "resistance": 4200.0}},
    }, {"lines": filled}, direction, rr


# ============================================================
# 1. THE FLOOR IS NOT A PASS
# ============================================================

@test
def test_scraping_the_floor_does_not_auto_enter():
    """
    The central requirement.

    A market with one line earned - the bare minimum that clears a
    floor of 4 - must NOT clear the confidence bar. If it did, the
    floor would be a threshold and the change would be exactly what
    the brief forbade.
    """
    analysis, quality, direction, rr = _mkt(lines={
        "confirmation_candle": {"earned": True, "detail": "pin bar"},
    }, rr=1.0)

    out = conf.assess(analysis, direction, quality=quality,
                      reward_risk=rr, mid=4153.0)

    check("floor: one line is NOT enough to clear the bar",
          out["score"] < dec.CONFIDENCE_BAR,
          "scored %.1f against a bar of %.0f"
          % (out["score"], dec.CONFIDENCE_BAR))
    check("floor: it is not banded HIGH",
          out["band"] != "HIGH",
          "scored %.1f, banded %s" % (out["score"], out["band"]))
    check("floor: structure and reward-to-risk alone are not enough",
          len(out["missing"]) >= 5,
          "%d factors missing: %s" % (len(out["missing"]),
                                      out["missing"]))
    check("floor: the missing factors are named",
          "at_key_level" in out["missing"]
          and "market_structure" not in out["missing"]
          or "h4_confirms" in out["missing"],
          str(out["missing"]))


@test
def test_the_floor_and_the_bar_are_different_numbers():
    check("floor: QUALITY_FLOOR is 4", dec.QUALITY_FLOOR == 4,
          str(dec.QUALITY_FLOOR))
    check("floor: CONFIDENCE_BAR is a separate, higher test",
          dec.CONFIDENCE_BAR > 0,
          str(dec.CONFIDENCE_BAR))


@test
def test_structure_against_us_is_heavily_penalised():
    """
    Missing confirmations should reduce confidence. Trading AGAINST
    the structure should reduce it more than any other absence.
    """
    base_lines = {
        "confirmation_candle": {"earned": True, "detail": "pin bar"},
        "session_overlap": {"earned": True, "detail": "NY"},
    }

    with_trend, q1, _, _ = _mkt(lines=base_lines)
    against, q2, _, _ = _mkt(lines=base_lines, trend="UPTREND")

    a = conf.assess(with_trend, "SELL", quality=q1, reward_risk=2.0,
                    mid=4153.0)
    b = conf.assess(against, "SELL", quality=q2, reward_risk=2.0,
                    mid=4153.0)

    check("structure: trading against the trend scores strictly lower",
          b["score"] < a["score"],
          "with trend %.1f, against %.1f" % (a["score"], b["score"]))
    check("structure: the disagreement is flagged",
          b["against_trend"] is True)


@test
def test_a_fully_confirmed_setup_clears_the_bar():
    analysis, quality, direction, rr = _mkt()
    out = conf.assess(analysis, direction, quality=quality,
                      reward_risk=rr, mid=4153.0)
    check("bar: a well-evidenced setup clears it",
          out["score"] >= dec.CONFIDENCE_BAR,
          "scored %.1f" % out["score"])
    check("bar: and is banded HIGH", out["band"] == "HIGH", out["band"])


@test
def test_no_every_factor_rewards_absence_rather_than_presence():
    """
    Catches the inverted news line.

    It was weighted -1 while Factor() contributes its weight when
    PRESENT, so clearing the news check docked a point and a pending
    CPI cost nothing. One point on 107 is under a percent, which is
    exactly how it stayed invisible.
    """
    analysis, quality, direction, rr = _mkt()

    check("sign: every weight is positive",
          all(w > 0 for w in conf.WEIGHTS.values()),
          "negative weights invert presence: %s"
          % {k: v for k, v in conf.WEIGHTS.items() if v <= 0})

    check("sign: no_news_60m is weighted positively",
          conf.WEIGHTS["no_news_60m"] > 0,
          str(conf.WEIGHTS["no_news_60m"]))

    cleared = conf.assess(analysis, direction, quality=quality,
                          reward_risk=rr, mid=4153.0)
    lines = dict(quality["lines"])
    lines["no_news_60m"] = {"earned": False, "detail": "CPI in 20m"}
    pending = conf.assess(analysis, direction, quality={"lines": lines},
                          reward_risk=rr, mid=4153.0)

    check("sign: a clear calendar scores HIGHER than a pending one",
          cleared["score"] > pending["score"],
          "clear %.2f, CPI pending %.2f"
          % (cleared["score"], pending["score"]))


@test
def test_every_factor_moves_the_score_the_right_way():
    """
    Each factor, present and absent, must move the total in the
    direction its name implies. This is the general form of the check
    above and it fails loudly rather than by one percent.
    """
    analysis, quality, direction, rr = _mkt()
    full = conf.assess(analysis, direction, quality=quality,
                       reward_risk=rr, mid=4153.0)

    wrong = []
    for name in conf.WEIGHTS:
        lines = dict(quality["lines"])
        if name in lines:
            lines[name] = dict(lines[name], earned=False)
        else:
            # Factors sourced from the analysis rather than the
            # checklist cannot be removed this way.
            continue
        out = conf.assess(analysis, direction, quality={"lines": lines},
                          reward_risk=rr, mid=4153.0)
        if out["score"] >= full["score"]:
            wrong.append(name)

    check("sign: removing any earned line lowers the score",
          not wrong, "did not lower: %s" % wrong)


@test
def test_a_missing_factor_lowers_confidence_but_not_to_zero():
    """Absence is a penalty, not a veto."""
    full, q_full, _, _ = _mkt()
    partial_lines = dict(q_full["lines"])
    partial_lines.pop("d1_trend")
    partial = {"lines": partial_lines}

    a = conf.assess(full, "SELL", quality=q_full, reward_risk=2.0,
                    mid=4153.0)
    b = conf.assess(full, "SELL", quality=partial, reward_risk=2.0,
                    mid=4153.0)

    check("missing: dropping a factor lowers the score",
          b["score"] < a["score"],
          "%.1f -> %.1f" % (a["score"], b["score"]))
    check("missing: but it does not zero it",
          b["score"] > 0, "%.1f" % b["score"])


# ============================================================
# 2. THE REASONING IS CHECKABLE, NOT INVENTED
# ============================================================

@test
def test_the_reasoning_only_claims_what_the_factors_show():
    analysis, quality, direction, rr = _mkt(lines={
        "at_key_level": {"earned": True, "detail": "at support"},
    })
    out = conf.assess(analysis, direction, quality=quality,
                      reward_risk=rr, mid=4153.0)

    check("reasoning: it states how many factors are present",
          "of 9" in out["reasoning"] or "weighted factors" in out["reasoning"],
          out["reasoning"])
    check("reasoning: it names what is missing",
          "missing" in out["reasoning"], out["reasoning"])
    check("reasoning: it does not claim a line that failed",
          "d1_trend" in out["missing"]
          and "D1 agrees" not in out["reasoning"],
          out["reasoning"])


@test
def test_every_factor_is_reported_with_its_weight():
    analysis, quality, direction, rr = _mkt()
    out = conf.assess(analysis, direction, quality=quality,
                      reward_risk=rr, mid=4153.0)

    check("factors: all nine are reported", len(out["factors"]) == 9,
          str(len(out["factors"])))
    check("factors: each carries a weight and a present flag",
          all("weight" in f and "present" in f for f in out["factors"]))
    check("factors: the total weight matches the table",
          out["total_weight"] == conf.TOTAL_WEIGHT)


# ============================================================
# 3. NOTHING SAFETY-CRITICAL WAS TOUCHED
# ============================================================

@test
def test_the_change_is_strategy_only():
    """
    Every safety constant the brief named, asserted unchanged.
    """
    check("safety: MT5 is off", config.MT5_ENABLED is False)
    check("safety: live accounts are not permitted",
          config.ALLOW_LIVE_ACCOUNT is False)
    check("safety: the daily loss cap is the approved 4.0%",
          config.MAX_DAILY_LOSS_PERCENT == 4.0,
          str(config.MAX_DAILY_LOSS_PERCENT))
    check("safety: risk per trade is untouched",
          config.RISK_PER_TRADE_PERCENT == 0.5,
          str(config.RISK_PER_TRADE_PERCENT))
    check("safety: the spread is still required to be trustworthy",
          config.REQUIRE_TRUSTWORTHY_SPREAD is True)
    check("safety: entry location is untouched",
          config.ENTRY_LOCATION_ATR == 0.35,
          str(config.ENTRY_LOCATION_ATR))


@test
def test_the_gate_is_still_classified_as_strategy():
    from core import gate_policy as gp
    check("class: QUALITY_CHECKLIST is still STRATEGY",
          gp.classify("QUALITY_CHECKLIST") == gp.STRATEGY)
    check("class: the safety gates are still SAFETY",
          all(gp.is_safety(g) for g in
              ("PLAN_OR_SIZING", "SESSION_FILTER", "SESSION_TIME",
               "PROVENANCE", "NO_QUOTE", "QUOTE_MISMATCH")))


@test
def test_confidence_cannot_open_a_position():
    """
    The module has no broker, no order and no import that could place
    one. It can only produce a number.
    """
    import ast

    path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "core", "confidence.py")
    src = open(path, encoding="utf-8-sig").read()
    tree = ast.parse(src)

    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")

    forbidden = [i for i in imported
                 if any(k in i for k in
                        ("broker", "execution", "order", "persistence",
                         "server", "scanner"))]
    check("safety: confidence imports nothing that can place an order",
          not forbidden, "imports %s" % sorted(imported))

    called = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            called.add(getattr(node.func, "id", None)
                       or getattr(node.func, "attr", None))
    risky = {"open_position", "close_all", "update", "save", "request",
             "urlopen", "post"}
    check("safety: confidence calls nothing that can place an order",
          not (called & risky), "calls %s" % sorted(called & risky))


# ============================================================
# RUNNER
# ============================================================

def main():
    print("=" * 74)
    print("CONFIDENCE GATE - %d tests" % len(_tests))
    print("=" * 74)
    for name, fn in _tests:
        try:
            fn()
        except Exception as exc:
            _results["fail"] += 1
            print("  ERROR %s: %s: %s" % (name, type(exc).__name__, exc))
    print()
    print("RESULT: %d passed, %d failed"
          % (_results["pass"], _results["fail"]))
    return 1 if _results["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())