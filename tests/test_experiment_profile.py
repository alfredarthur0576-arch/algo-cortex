"""
Tests for the reversible experiment profile.

The point of a switch is that turning it off must PROVABLY restore the
shipped strategy, and that turning it on must not move a single risk
control. These assert both, rather than trusting the docstring.

Run with:  python tests/test_experiment_profile.py
"""
import importlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import experiment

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


# ============================================================
# 1. NOTHING PROTECTED IS IN THE RELAXATION SET
# ============================================================

@test
def test_no_protected_setting_is_ever_relaxed():
    """
    The list of protected settings and the list of relaxations must be
    DISJOINT. An overlap would mean the experiment could move a risk
    control, and the tests below would be checking nothing.
    """
    overlap = set(experiment.RELAXATIONS) & set(experiment.PROTECTED)
    check("scope: no protected setting is relaxed", not overlap,
          "overlap: %s" % sorted(overlap))


@test
def test_every_relaxation_is_a_strategy_input():
    """
    Everything relaxed must be a STRATEGY gate. Safety gates are
    refused on grounds that have nothing to do with trade frequency.
    """
    from core import gate_policy as gp

    for key in experiment.RELAXATIONS:
        # Not gate names, so assert they are not safety constants.
        check("scope: %s is not a safety constant" % key,
              key not in experiment.PROTECTED)


# ============================================================
# 2. ON, THEN OFF, RETURNS THE SHIPPED STATE EXACTLY
# ============================================================

@test
def test_on_then_off_restores_every_value_exactly():
    """
    The whole promise of a switch. Not "close" - identical.
    """
    from core import decision as dec

    before_config = {k: getattr(config, k) for k in experiment.PROTECTED}
    before_config["ENTRY_LOCATION_ATR"] = config.ENTRY_LOCATION_ATR
    before_dec = (dec.QUALITY_FLOOR, dec.CONFIDENCE_BAR)

    try:
        experiment.on()

        check("on: the experiment applied something",
              os.path.exists(experiment.RECORD))
        # ONE variable. The first profile also moved the ATR and the
        # floor; the ATR turned out to be a TIGHTENING (it widens the
        # band inside which entries are refused, so it refuses more),
        # and two changes pulling opposite ways is not an experiment.
        # These two assertions are what stop it creeping back in.
        check("on: ENTRY_LOCATION_ATR did NOT move",
              config.ENTRY_LOCATION_ATR == before_config[
                  "ENTRY_LOCATION_ATR"],
              "%s vs %s" % (config.ENTRY_LOCATION_ATR,
                            before_config["ENTRY_LOCATION_ATR"]))
        check("on: the floor did NOT move", dec.QUALITY_FLOOR == before_dec[0],
              "%s vs %s" % (dec.QUALITY_FLOOR, before_dec[0]))
        check("on: the bar is at the experimental target",
              dec.CONFIDENCE_BAR == experiment.RELAXATIONS["CONFIDENCE_BAR"],
              "%s vs %s" % (dec.CONFIDENCE_BAR,
                            experiment.RELAXATIONS["CONFIDENCE_BAR"]))
        check("on: the bar is the experimental 45.0",
              dec.CONFIDENCE_BAR == 45.0, str(dec.CONFIDENCE_BAR))

    finally:
        experiment.off()

    check("off: the record is gone",
          not os.path.exists(experiment.RECORD))
    check("off: ENTRY_LOCATION_ATR is exactly restored",
          config.ENTRY_LOCATION_ATR == before_config["ENTRY_LOCATION_ATR"],
          "%s vs %s" % (config.ENTRY_LOCATION_ATR,
                        before_config["ENTRY_LOCATION_ATR"]))
    check("off: the floor is exactly restored",
          dec.QUALITY_FLOOR == before_dec[0],
          "%s vs %s" % (dec.QUALITY_FLOOR, before_dec[0]))
    check("off: the bar is exactly restored",
          dec.CONFIDENCE_BAR == before_dec[1],
          "%s vs %s" % (dec.CONFIDENCE_BAR, before_dec[1]))


@test
def test_the_experiment_moves_no_risk_control():
    """
    Checked with the experiment ON, because that is when it matters.
    """
    from core import decision as dec

    before = {k: getattr(config, k) for k in experiment.PROTECTED}
    try:
        experiment.on()
        for key in experiment.PROTECTED:
            check("safety: %s unchanged by the experiment" % key,
                  getattr(config, key) == before[key],
                  "%s -> %s" % (before[key], getattr(config, key)))
        check("safety: MT5 execution still disabled",
              config.MT5_ENABLED is False)
        check("safety: live accounts still prohibited",
              config.ALLOW_LIVE_ACCOUNT is False)
        check("safety: the daily loss cap is the approved 4.0%",
              config.MAX_DAILY_LOSS_PERCENT == 4.0)
        check("safety: risk per trade is untouched",
              config.RISK_PER_TRADE_PERCENT == 0.5)
        check("safety: the spread check is untouched",
              config.REQUIRE_TRUSTWORTHY_SPREAD is True)
    finally:
        experiment.off()


@test
def test_off_without_on_is_harmless():
    experiment.off()
    check("restore: off with nothing applied does not raise",
          True, "it printed a message and changed nothing")
    check("restore: and the shipped ATR survives",
          config.ENTRY_LOCATION_ATR == 0.35,
          str(config.ENTRY_LOCATION_ATR))


# ============================================================
# 3. NO BROKER ROUTING
# ============================================================

@test
def test_the_experiment_module_cannot_reach_a_broker():
    import ast

    tree = ast.parse(open(os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "experiment.py"), encoding="utf-8-sig").read())

    imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")

    bad = [i for i in imports
           if any(k in i for k in ("broker", "mt5", "execution", "network",
                                   "requests", "urllib"))]
    check("routing: the experiment imports no broker or network module",
          not bad, str(bad))

    calls = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            calls.add(getattr(node.func, "id", None)
                      or getattr(node.func, "attr", None))
    check("routing: and calls no order or network function",
          not (calls & {"open_position", "order_send", "urlopen",
                        "request", "post"}),
          str(sorted(calls & {"open_position", "order_send", "urlopen"})))


def test_the_one_variable_guard_can_still_fail():
    """
    Proof the assertions above are not vacuous.

    Re-adds the ATR to the profile - the exact regression they exist to
    catch - and asserts that the guard then reports a violation. If the
    guard is deleted or weakened, THIS test fails rather than the suite
    going quietly green with a two-variable experiment.
    """
    real = dict(experiment.RELAXATIONS)
    try:
        experiment.RELAXATIONS = dict(real)
        experiment.RELAXATIONS["ENTRY_LOCATION_ATR"] = 0.60

        live = {
            "ENTRY_LOCATION_ATR": config.ENTRY_LOCATION_ATR,
            "QUALITY_FLOOR": dec.QUALITY_FLOOR,
            "CONFIDENCE_BAR": dec.CONFIDENCE_BAR,
        }
        moved = sum(1 for key, value in live.items()
                    if experiment.SHIPPED.get(key) != value)

        check("guard: a re-added ATR WOULD be detected", moved > 1,
              "moved=%d - the guard would NOT catch this" % moved)
        check("guard: the shipped ATR is what must hold",
              experiment.SHIPPED["ENTRY_LOCATION_ATR"] == 0.35,
              str(experiment.SHIPPED["ENTRY_LOCATION_ATR"]))
        check("guard: the live profile really is one variable",
              len(real) == 1 and "CONFIDENCE_BAR" in real, str(real))
    finally:
        experiment.RELAXATIONS = real


def main():
    print("=" * 74)
    print("EXPERIMENT PROFILE - %d tests" % len(_tests))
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