"""
MIN_LOT_RISK - the MICRO_20 ceiling on one plan's stop-loss risk.

WHAT IS UNDER TEST
------------------
    arithmetic      risk = stop_pips x pip_value x lots, against 25% of
                    equity; the boundary passes, anything above refuses
    fails closed    unmeasurable equity or unmeasurable risk refuses
    never resizes   the gate reports a lot size, it never returns one
    policy          SAFETY, in the gate order, and never relaxable
    wiring          core/decision.py refuses MIN_LOT_RISK, but only
                    while MICRO_20 is active

WHY IT REFUSES RATHER THAN SHRINKING
------------------------------------
A position shrunk to fit the ceiling is a size the sizing never
approved. That is the same rule OPEN_RISK_CAP follows. The trade is
refused, and the reason states the risk and the ceiling.

ISOLATION. `_isolation.isolate()` redirects the writable paths. The
integration test patches the plan and the surrounding gates; it does
not place an order.

Run with:  python tests/test_min_lot_risk_gate.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _isolation
_isolation.isolate()

from unittest import mock

import explorer
import micro20
from core import decision as dec
from core import gate_policy as gp
from paper.broker import get_broker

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


def plan(risk, lots=0.01, pips=10.0, pip_value=10.0):
    """A plan in the shape risk.sizing.build_trade_plan returns."""
    return {
        "ok": True,
        "entry": 4000.0,
        "stop_loss": 3999.0,
        "take_profit": 4001.5,
        "lots": lots,
        "stop_pips": pips,
        "risk_reward": 1.5,
        "sizing": {"actual_risk": risk, "lots": lots},
        "economics": {"pip_value": pip_value},
    }


# ============================================================
# 1. THE ARITHMETIC
# ============================================================

@test
def test_the_ceiling_is_twenty_five_percent_of_equity():
    result = micro20.min_lot_risk_check(plan(1.00), balance=20.0)

    check("risk: 1.00 at 20.00 passes", result["pass"] is True,
          str(result))
    check("risk: the ceiling is 5.00", result["cap_usd"] == 5.00,
          str(result["cap_usd"]))
    check("risk: the risk is reported as 5.0% of equity",
          result["risk_percent"] == 5.0, str(result["risk_percent"]))
    check("risk: no reason on a pass", result["reason"] is None)


@test
def test_the_boundary_passes_and_a_cent_more_does_not():
    at_cap = micro20.min_lot_risk_check(plan(5.00), balance=20.0)
    over_cap = micro20.min_lot_risk_check(plan(5.01), balance=20.0)

    check("risk: exactly 25% passes (<=, not <)",
          at_cap["pass"] is True, str(at_cap))
    check("risk: 5.01 refuses", over_cap["pass"] is False, str(over_cap))
    check("risk: the refusal states the risk and the ceiling",
          "5.01" in (over_cap["reason"] or "")
          and "5.00" in (over_cap["reason"] or ""),
          str(over_cap["reason"]))


@test
def test_an_unmeasurable_ceiling_is_a_refusal():
    no_risk = plan(0.0)
    no_risk["sizing"] = {}
    no_risk["stop_pips"] = 0.0

    for label, result in (
        ("no equity", micro20.min_lot_risk_check(plan(1.00), balance=0)),
        ("no risk", micro20.min_lot_risk_check(no_risk, balance=20.0)),
        ("no plan", micro20.min_lot_risk_check(None, balance=20.0)),
        ("zero equity", micro20.min_lot_risk_check(plan(1.00),
                                                   balance=-1.0)),
    ):
        check("risk: %s refuses" % label, result["pass"] is False,
              str(result))


@test
def test_the_gate_never_resizes():
    original = plan(9.99)
    before = original["lots"]

    result = micro20.min_lot_risk_check(original, balance=20.0)

    check("size: the plan is refused", result["pass"] is False)
    check("size: the gate reports the lots it was given",
          result["lots"] == before, str(result["lots"]))
    check("size: the plan's own size is untouched",
          original["lots"] == before, str(original["lots"]))
    check("size: the reason says a shrunken position is not approved",
          "shrunk" in (result["reason"] or ""), str(result["reason"]))


# ============================================================
# 2. POLICY: SAFETY, AND NEVER RELAXABLE
# ============================================================

@test
def test_the_gate_is_declared_safety():
    check("policy: MIN_LOT_RISK is in the gate table",
          "MIN_LOT_RISK" in gp.GATE_CLASSES)
    check("policy: it classifies as SAFETY",
          gp.classify("MIN_LOT_RISK") == gp.SAFETY,
          gp.classify("MIN_LOT_RISK"))
    check("policy: it is in the gate order",
          "MIN_LOT_RISK" in gp.GATE_ORDER,
          str(gp.GATE_ORDER))
    check("policy: it sits between the plan and reward:risk",
          gp.GATE_ORDER.index("PLAN_OR_SIZING")
          < gp.GATE_ORDER.index("MIN_LOT_RISK")
          < gp.GATE_ORDER.index("REWARD_RISK"))


@test
def test_the_explorer_can_never_relax_it():
    check("explorer: it is a kept gate", "MIN_LOT_RISK" in
          explorer.KEPT_GATES, str(explorer.KEPT_GATES))
    check("explorer: kept() is True",
          explorer.kept("MIN_LOT_RISK") is True)
    check("explorer: relaxed() is False",
          explorer.relaxed("MIN_LOT_RISK") is False)
    check("explorer: it is not in the relaxed list",
          "MIN_LOT_RISK" not in explorer.RELAXED_GATES)


@test
def test_the_decision_layer_refuses_with_this_name():
    source = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "core", "decision.py"),
        encoding="utf-8-sig").read()

    check("wiring: decision.py refuses with MIN_LOT_RISK",
          'refuse("MIN_LOT_RISK"' in source)
    check("wiring: the gate is scoped to the profile",
          "_micro20.active()" in source
          and "_micro20.min_lot_risk_check(plan)" in source)


# ============================================================
# 3. WIRING, END TO END THROUGH evaluate_signal
# ============================================================

class _Basket:
    def blocked_reason(self, canonical):
        return None


def _verdict(equity):
    """Run the real gate chain with the plan and equity given."""
    broker = get_broker()
    saved = broker.balance
    broker.balance = equity

    analysis = {
        "overall": {"bias": "BULLISH", "score": 90},
        "timeframes": {},
        "key_levels": {},
    }
    quote = {"mid": 4000.0, "bid": 3999.9}

    try:
        with mock.patch.object(
                dec.risk_sizing, "build_trade_plan",
                lambda **kwargs: plan(1.00)), \
                mock.patch.object(
                    dec.quality_checklist, "check",
                    lambda *a, **k: {"pass": True,
                                     "quality": {"score": 9,
                                                 "maximum": 9,
                                                 "lines": {}}}), \
                mock.patch.object(
                    dec.session_filters, "run_all_filters",
                    lambda *a, **k: {"pass": True, "checks": [],
                                     "blocked_by": [], "reason": ""}), \
                mock.patch("risk.basket.get_manager",
                           lambda: _Basket()), \
                mock.patch.object(micro20, "active", lambda: True):
            return dec.evaluate_signal(
                analysis, "XAUUSD", quote=quote, when=None,
                open_positions=[], data_source="SIMULATED")

    finally:
        broker.balance = saved


@test
def test_the_gate_refuses_when_the_risk_exceeds_the_ceiling():
    verdict = _verdict(3.0)

    check("wiring: the trade was refused", verdict.get("ok") is False,
          str(verdict.get("ok")))
    check("wiring: the blocking rule is MIN_LOT_RISK",
          verdict.get("blocking_rule") == "MIN_LOT_RISK",
          str(verdict.get("blocking_rule")))
    check("wiring: it is reported as SAFETY",
          verdict.get("gate_class") == gp.SAFETY,
          str(verdict.get("gate_class")))
    check("wiring: the ceiling at 3.00 equity is 0.75",
          (verdict.get("min_lot_risk") or {}).get("cap_usd") == 0.75,
          str(verdict.get("min_lot_risk")))
    check("wiring: the lots were not reduced",
          verdict.get("lots") == 0.01, str(verdict.get("lots")))


@test
def test_the_gate_passes_at_twenty_and_the_chain_continues():
    verdict = _verdict(20.0)

    check("wiring: MIN_LOT_RISK did not refuse",
          verdict.get("blocking_rule") != "MIN_LOT_RISK",
          str(verdict.get("blocking_rule")))
    check("wiring: the gate recorded a pass",
          (verdict.get("min_lot_risk") or {}).get("pass") is True,
          str(verdict.get("min_lot_risk")))
    check("wiring: the chain moved on to a later gate",
          verdict.get("blocking_rule") is not None,
          "a later gate (entry location) should have refused")


@test
def test_the_gate_is_absent_outside_micro20():
    analysis = {
        "overall": {"bias": "BULLISH", "score": 90},
        "timeframes": {},
        "key_levels": {},
    }
    quote = {"mid": 4000.0, "bid": 3999.9}

    with mock.patch.object(
            dec.risk_sizing, "build_trade_plan",
            lambda **kwargs: plan(9.99)), \
            mock.patch.object(
                dec.quality_checklist, "check",
                lambda *a, **k: {"pass": True,
                                 "quality": {"score": 9, "maximum": 9,
                                             "lines": {}}}), \
            mock.patch.object(
                dec.session_filters, "run_all_filters",
                lambda *a, **k: {"pass": True, "checks": [],
                                 "blocked_by": [], "reason": ""}), \
            mock.patch("risk.basket.get_manager", lambda: _Basket()), \
            mock.patch.object(micro20, "active", lambda: False):
        verdict = dec.evaluate_signal(
            analysis, "XAUUSD", quote=quote, when=None,
            open_positions=[], data_source="SIMULATED")

    check("scoping: the shipped chain does not consult the gate",
          "min_lot_risk" not in verdict, str(verdict.get("min_lot_risk")))
    check("scoping: and does not refuse with its name",
          verdict.get("blocking_rule") != "MIN_LOT_RISK",
          str(verdict.get("blocking_rule")))


def main():
    print("=" * 74)
    print("MIN_LOT_RISK - %d tests" % len(_tests))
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
