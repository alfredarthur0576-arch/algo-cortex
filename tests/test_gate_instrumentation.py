"""
Tests for the gate instrumentation and its defect classifier.

The distinction being tested is the one that matters: a refusal
because the market did not qualify is the strategy working, and a
refusal because a gate contradicted itself is a software defect. Only
the second justifies changing code.

A contradiction is observable and does not require judgement:

  * the gate that blocked had already been called and reported pass
  * a sub-gate reported pass=True while the decision refused on it

Everything else is a legitimate refusal and must be left alone.

Run with:  python tests/test_gate_instrumentation.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import gate_policy as gp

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


def _classify(blocked, calls, verdict_quality_pass=None):
    """
    The same rule the instrument applies, kept here so it can be tested
    without running a replay.
    """
    defect = None

    if blocked:
        same = [c for c in calls if c["gate"] == blocked]
        if same and any(c["verdict"] is True for c in same):
            defect = "%s blocked after reporting pass=True" % blocked

    if blocked == "QUALITY_CHECKLIST" and verdict_quality_pass is True:
        defect = "QUALITY_CHECKLIST blocked after pass=True"

    return defect


# ============================================================
# 1. CONTRADICTIONS ARE DEFECTS
# ============================================================

@test
def test_a_gate_that_passed_then_blocked_is_a_defect():
    calls = [{"gate": "ENTRY_LOCATION", "verdict": False}]
    check("defect: a clean refusal is NOT a defect",
          _classify("ENTRY_LOCATION", calls) is None)

    calls = [{"gate": "ENTRY_LOCATION", "verdict": True}]
    defect = _classify("ENTRY_LOCATION", calls)
    check("defect: blocking after pass=True IS a defect",
          defect is not None, str(defect))
    check("defect: it names the gate",
          defect and "ENTRY_LOCATION" in defect, str(defect))


@test
def test_a_quality_refusal_contradicting_the_checklist_is_a_defect():
    check("defect: a genuine quality refusal is not a defect",
          _classify("QUALITY_CHECKLIST", [], False) is None)
    check("defect: the checklist passing but the gate blocking IS",
          _classify("QUALITY_CHECKLIST", [], True) is not None)


@test
def test_a_gate_that_never_ran_cannot_be_contradicting():
    """
    The common false positive. A candidate refused at gate 3 never
    reached gate 7, so there is no verdict for it and nothing to
    contradict. Calling that a defect would condemn every early gate.
    """
    calls = [{"gate": "PROVENANCE", "verdict": False}]
    check("defect: an unreached gate is not a contradiction",
          _classify("ENTRY_LOCATION", calls) is None)

    calls = [{"gate": "PROVENANCE", "verdict": True}]
    check("defect: a different gate passing is not a contradiction",
          _classify("ENTRY_LOCATION", calls) is None)


# ============================================================
# 2. LEGITIMATE REFUSALS ARE LEFT ALONE
# ============================================================

@test
def test_every_current_gate_produces_a_classification():
    """A refusal must be attributable to a known gate, or the audit
    cannot distinguish a typo from a strategy judgement."""
    for rule in gp.GATE_CLASSES:
        klass = gp.classify(rule)
        check("classify: %-24s -> %s" % (rule, klass),
              klass in (gp.SAFETY, gp.STRATEGY))


@test
def test_an_unknown_rule_fails_closed():
    check("classify: an unknown gate is SAFETY, never STRATEGY",
          gp.classify("NOT_A_GATE") == gp.SAFETY)


# ============================================================
# 3. THE INSTRUMENT DOES NOT CHANGE BEHAVIOUR
# ============================================================

@test
def test_instrumentation_does_not_move_any_threshold():
    import config

    check("unchanged: MT5 disabled", config.MT5_ENABLED is False)
    check("unchanged: live accounts prohibited",
          config.ALLOW_LIVE_ACCOUNT is False)
    check("unchanged: daily loss cap", config.MAX_DAILY_LOSS_PERCENT == 3.0)
    check("unchanged: risk per trade", config.RISK_PER_TRADE_PERCENT == 0.5)
    check("unchanged: entry location tolerance",
          config.ENTRY_LOCATION_ATR == 0.35)
    check("unchanged: reward:risk floor", config.MIN_REWARD_RISK == 1.5)
    check("unchanged: spread must be trustworthy",
          config.REQUIRE_TRUSTWORTHY_SPREAD is True)


@test
def test_the_instrument_is_read_only():
    import ast

    path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "paper", "state_audit.py")
    src = open(path, encoding="utf-8-sig").read()
    tree = ast.parse(src)

    modes = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id",
                                                    None) == "open":
            for kw in node.keywords:
                if kw.arg == "mode":
                    modes.add(ast.literal_eval(kw.value))

    check("read-only: the state audit writes nothing", not modes,
          str(modes))


# ============================================================
# RUNNER
# ============================================================

def main():
    print("=" * 74)
    print("GATE INSTRUMENTATION - %d tests" % len(_tests))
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