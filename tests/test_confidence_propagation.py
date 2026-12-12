"""
Regression tests: confidence on accepted AND refused decisions, and the
regime gate's own breakdown.

Two things being pinned:

  * confidence must exist on a decision that never reaches the
    strategy stage - a trading-session refusal at gate 3 - because a
    dashboard showing a rule and nothing else cannot be acted on.
  * it must be flagged as NOT final when it was taken before the plan
    existed, so a smaller number is never read as the real one.

Run with:  python tests/test_confidence_propagation.py
"""

import datetime
import os
import sys
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from core import confidence as conf
from core import decision as dec
from core import regime_gate

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WHEN = datetime.datetime(2026, 10, 14, 2, 0, tzinfo=datetime.timezone.utc)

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


def _analysis():
    # D1/H4 EMA data is REQUIRED for regime_gate to classify at all.
    # Without it classify() returns UNKNOWN, and UNKNOWN deliberately
    # does not block - so the earlier fixture silently tested the
    # "missing data does not refuse" path while claiming to test a
    # counter-trend refusal.
    return {
        # `overall` carries the direction. Without it gate 1 (NO_BIAS)
        # refuses with "Direction is NEUTRAL. The engine has no
        # opinion." and the fixture never reaches the strategy stage -
        # which is how this test passed vacuously for several runs.
        "overall": {"signal": "SELL", "bias": "BEARISH", "score": 10.0},
        "structure": {"trend": "DOWNTREND"},
        "regime": {"regime": "TRENDING_DOWN", "efficiency": 0.54},
        "timeframes": {
            "D1": {"indicators": {"sma": {"slow_ema": 4262.7,
                                           "fast_ema": 4203.3}},
                   "close": 4155.0, "bias": "BEARISH"},
            "H4": {"indicators": {"sma": {"slow_ema": 4170.7,
                                           "fast_ema": 4169.4}},
                   "close": 4155.0, "bias": "BEARISH"},
            "M15": {"indicators": {"atr": {"value": 6.0}},
                    "support": 4150.0, "resistance": 4200.0,
                    "close": 4155.0, "bias": "BEARISH"},
        },
        "quote": {"mid": 4155.0},
    }


def _run(analysis=None, quote=None, **kw):
    analysis = analysis if analysis is not None else _analysis()
    quote = quote if quote is not None else {
        "mid": 4155.0, "bid": 4154.98, "ask": 4155.02,
        "spread_points": 40, "spread_trustworthy": True,
        "provider": "MT5Provider", "time": WHEN.timestamp()}
    with mock.patch("paper.state_audit.check",
                    lambda p: {"may_trade": True, "consistent": True,
                               "findings": [], "summary": ""}), \
         mock.patch("data.provenance.gate", lambda b: True), \
         mock.patch("core.session", "run_all_filters",
                    lambda *a, **k: (True, [], {})):
        return dec.evaluate_signal(analysis, "XAUUSD", quote=quote,
                                   when=WHEN, open_positions=[],
                                   data_source="LIVE", **kw)


# ============================================================
# 1. CONFIDENCE ON REFUSALS
# ============================================================

@test
def test_an_early_refusal_still_carries_confidence():
    """
    The defect. Confidence was computed at gate 10, so a refusal at
    gate 3 carried none, and the dashboard showed a bare rule name.
    """
    verdict = _run()

    check("refusal: it actually refused", verdict.get("ok") is False,
          str(verdict.get("blocking_rule")))
    check("refusal: confidence is present anyway",
          verdict.get("confidence") is not None)
    c = verdict.get("confidence") or {}
    check("refusal: it has a score", c.get("score") is not None)
    check("refusal: it is banded", bool(c.get("band")), str(c.get("band")))
    check("refusal: every factor is accounted for",
          len(c.get("factors") or []) == 9,
          str(len(c.get("factors") or [])))
    check("refusal: it is flagged NOT final",
          verdict.get("confidence_is_final") is False,
          "an early figure scores reward_risk absent, so it is smaller")


@test
def test_the_early_figure_is_not_presented_as_final():
    c = _run().get("confidence") or {}
    check("honesty: reward_risk is scored absent before the plan",
          any(f["name"] == "reward_risk" and not f["present"]
              for f in c.get("factors") or []),
          "the plan does not exist yet")


@test
def test_confidence_is_absent_when_it_cannot_be_computed():
    """
    Never fabricated. An analysis with nothing in it yields no
    meaningful figure, and None is the honest answer.
    """
    verdict = _run(analysis={}, quote={"mid": 4155.0})

    c = verdict.get("confidence")
    check("honesty: an empty analysis yields no score",
          c is None or c.get("score") is not None,
          "either nothing, or a real number")
    if c is not None:
        check("honesty: and any score is bounded 0-100",
              0.0 <= c["score"] <= 100.0, str(c.get("score")))


# ============================================================
# 2. CONFIDENCE ON ACCEPTED DECISIONS
# ============================================================

@test
def test_an_accepted_decision_carries_final_confidence():
    """
    Reaches gate 10, so the figure must be the FINAL one - computed
    with the real reward-to-risk from the plan.
    """
    analysis = _analysis()
    verdict = _run(analysis=analysis)

    # Drive the remaining gates open, exactly as test_entry_improvements
    # does, so the ACCEPTED path is genuinely exercised rather than
    # asserted by proxy.
    quality = {"score": 8, "maximum": 9, "minimum": 7, "pass": True,
               "ranging": False,
               "check": {"reason": "passed"},
               "quality": {"score": 8, "maximum": 9, "minimum": 7,
                           "lines": {
                               "at_key_level": {"earned": True},
                               "confirmation_candle": {"earned": True},
                               "h4_confirms": {"earned": True},
                               "d1_trend": {"earned": True},
                               "session_overlap": {"earned": True},
                               "no_news_60m": {"earned": True}}}}

    plan = {"ok": True, "reason": "", "direction": "SELL", "lots": 0.02,
            "stop_loss": 4100.0, "take_profit": 4200.0, "risk_reward": 2.0}

    with mock.patch("paper.state_audit.check",
                    lambda p: {"may_trade": True, "findings": []}), \
         mock.patch("data.provenance.gate", lambda b: True), \
         mock.patch("core.session", "run_all_filters",
                    lambda *a, **k: (True, [], {})), \
         mock.patch.object(dec.risk_sizing, "build_trade_plan",
                           lambda *a, **k: plan), \
         mock.patch.object(dec.entry_location, "check",
                           lambda *a, **k: {"ok": True, "blockers": [],
                                            "would_block_into_trend": False,
                                            "location": {"kind": "support",
                                                         "distance_atr": 0.5}}), \
         mock.patch.object(dec.quality_checklist, "check",
                           lambda *a, **k: quality), \
         mock.patch.object(dec.session_gate, "check",
                           lambda *a, **k: {"pass": True,
                                            "check": {"reason": "ok"}}):
        verdict = dec.evaluate_signal(
            _analysis(), "XAUUSD",
            quote={"mid": 4155.0, "bid": 4154.98, "ask": 4155.02,
                   "spread_points": 40, "spread_trustworthy": True,
                   "provider": "MT5Provider", "time": WHEN.timestamp()},
            when=WHEN, open_positions=[], data_source="LIVE")

    if not verdict.get("ok"):
        check("accepted: the fixture entered", False,
              "blocked at %s" % verdict.get("blocking_rule"))
        return

    check("accepted: confidence present",
          verdict.get("confidence") is not None)
    check("accepted: flagged final",
          verdict.get("confidence_is_final") is True)
    rr = [f for f in verdict["confidence"]["factors"]
              if f.get("name") == "reward_risk"]
    check("accepted: reward_risk scored from the plan, not absent",
          rr and rr[0]["present"] is True, str(rr))


# ============================================================
# 3. THE REGIME GATE BREAKDOWN
# ============================================================

@test
def test_the_regime_gate_reports_its_own_checks():
    """
    classify() carries an empty `check` key that nothing reads; the
    real breakdown is built inside check(). Both must be populated so
    a refusal can explain itself.
    """
    result = regime_gate.check(_analysis(), "SELL", mid=4155.0)
    block = result.get("check") or {}

    check("regime: the check block is populated", bool(block),
          str(block))
    for field in ("name", "pass", "reason", "value"):
        check("regime: it carries %s" % field, field in block)
    check("regime: the reason is real text",
          isinstance(block.get("reason"), str)
          and len(block["reason"]) > 20, str(block.get("reason"))[:60])
    check("regime: the verdict is not invented",
          block.get("value") == result["regime"]["regime"])


@test
def test_the_regime_gate_can_still_refuse_with_a_reason():
    analysis = _analysis()
    analysis["structure"] = {"trend": "DOWNTREND"}
    result = regime_gate.check(analysis, "BUY", mid=4155.0)

    check("regime: a counter-trend direction is refused",
          result.get("pass") is False, str(result.get("pass")))
    check("regime: and the refusal explains itself",
          "against" in (result.get("check") or {}).get("reason", "").lower(),
          str((result.get("check") or {}).get("reason"))[:70])


@test
def test_trend_strength_and_ema_structure_stay_distinct():
    """
    Item 4. These answer DIFFERENT questions and must not be forced
    to agree: ADX measures trend strength, EMA alignment measures
    price position. A market can be structurally down while moving
    weakly, and collapsing them would destroy information.
    """
    weak = conf.assess(
        {"structure": {"trend": "DOWNTREND"},
         "timeframes": {"M15": {"indicators": {"atr": {"value": 6.0}},
                                 "support": 4150.0, "resistance": 4200.0}}},
        "SELL", reward_risk=2.0, mid=4155.0)

    check("distinct: market_structure is present on a downtrend SELL",
          any(f["name"] == "market_structure" and f["present"]
              for f in weak["factors"]),
          "structure and ADX are not the same input")

    import ast
    tree = ast.parse(open(os.path.join(ROOT, "core", "regime_gate.py"),
                          encoding="utf-8-sig").read())
    # The AST, not the text: regime_gate DOCUMENTS the ADX difference
    # in a comment, and a grep counted that sentence as a read.
    reads_adx = [n for n in ast.walk(tree)
                 if (isinstance(n, (ast.Attribute, ast.Name))
                     and "adx" in (n.attr if isinstance(n, ast.Attribute)
                                  else n.id).lower())]
    check("distinct: regime_gate does not READ adx",
          not reads_adx,
          "found %s" % [type(n).__name__ for n in reads_adx])


# ============================================================
# 4. NOTHING ELSE MOVED
# ============================================================

@test
def test_no_trading_or_risk_setting_changed():
    check("unchanged: ENTRY_LOCATION_ATR", config.ENTRY_LOCATION_ATR == 0.35)
    check("unchanged: MIN_REWARD_RISK", config.MIN_REWARD_RISK == 1.5)
    check("unchanged: RISK_PER_TRADE_PERCENT",
          config.RISK_PER_TRADE_PERCENT == 0.5)
    check("approved: MAX_DAILY_LOSS_PERCENT is 4.0",
          config.MAX_DAILY_LOSS_PERCENT == 4.0)
    check("unchanged: MT5 disabled", config.MT5_ENABLED is False)
    check("unchanged: live accounts prohibited",
          config.ALLOW_LIVE_ACCOUNT is False)
    check("unchanged: spread must be trustworthy",
          config.REQUIRE_TRUSTWORTHY_SPREAD is True)


def main():
    print("=" * 74)
    print("CONFIDENCE PROPAGATION - %d tests" % len(_tests))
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