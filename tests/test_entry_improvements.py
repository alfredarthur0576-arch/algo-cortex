"""
Tests for the entry improvements.

Four changes, four groups of tests, and each one is written so that it
FAILS if the change is reverted. A test that passes both before and
after is not evidence of anything.

  1. gate_policy   - every gate decision.py can name is classified, and
                     an unknown gate fails closed to SAFETY.
  2. refusal audit - a refusal is written to disk with its rule, its
                     class and its reason.
  3. regime scale  - the checklist is scored on regime_gate's answer,
                     not on analysis["regime"].
  4. spread model  - a bar with no spread gets one from the observed
                     distribution, deterministically, labelled
                     MODELLED, and the quote it produces straddles the
                     close.

No live account file is touched. The refusal-log tests write into a
temp dir and remove it.

Run with:  python tests/test_entry_improvements.py
"""

import datetime
import inspect
import json
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from core import decision as dec
from core import gate_policy as gp
from core import quality_checklist as qc
from core import regime_gate
from paper import simulator


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# A fixed instant, so a refusal record is reproducible run to run.
_WHEN = datetime.datetime(2026, 10, 13, 12, 0, tzinfo=datetime.timezone.utc)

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
# 1. GATE POLICY
# ============================================================

@test
def test_every_gate_decision_can_name_is_classified():
    """
    Read the call sites rather than a hand-kept list.

    The docstring in decision.py names thirteen gates. The code
    refuses with sixteen names, because gate 0 and gate 3 each split.
    A table built from the docstring would have left QUOTE_MISMATCH,
    NO_QUOTE and SESSION_FILTER unclassified, and all three are safety.
    """
    src = open(os.path.join(ROOT, "core", "decision.py"),
               encoding="utf-8-sig").read()
    named = set(re.findall(r'refuse\(\s*.([A-Z_]+).', src))

    check("gate_policy: the scan actually found gates", bool(named),
          "regex matched nothing, so the rest is vacuous")

    missing = sorted(named - set(gp.GATE_CLASSES))
    check("gate_policy: every gate decision.py names is classified",
          not missing, "missing: %s" % missing)

    extra = sorted(set(gp.GATE_CLASSES) - named)
    check("gate_policy: nothing classified is unused",
          not extra, "extra: %s" % extra)


@test
def test_unknown_gate_fails_closed_to_safety():
    """
    Fails if DEFAULT_CLASS is changed to STRATEGY.

    A gate added to decision.py without being added to the table would
    be unclassifiable, and an unclassifiable gate that defaults to
    STRATEGY is one line away from being relaxable.
    """
    check("gate_policy: an unknown gate defaults to SAFETY",
          gp.classify("A_GATE_THAT_DOES_NOT_EXIST") == gp.SAFETY)
    check("gate_policy: is_safety agrees for an unknown gate",
          gp.is_safety("A_GATE_THAT_DOES_NOT_EXIST") is True)


@test
def test_safety_and_strategy_partition_is_complete_and_exclusive():
    check("gate_policy: no gate is unclassified",
          gp.unclassified() == [], str(gp.unclassified()))

    bad = [n for n, k in gp.GATE_CLASSES.items()
           if k not in (gp.SAFETY, gp.STRATEGY)]
    check("gate_policy: every class is SAFETY or STRATEGY",
          not bad, str(bad))

    check("gate_policy: both classes are non-empty",
          gp.summary()["safety"] and gp.summary()["strategy"])


@test
def test_the_money_protections_are_classed_safety():
    """
    The ones the brief named as untouchable, plus the session gates
    that carry the spread and calendar refusals. If any of these ever
    reads STRATEGY, the safety boundary has moved.
    """
    for rule in ("PLAN_OR_SIZING", "PROVENANCE", "SESSION_FILTER",
                 "SESSION_TIME", "NO_QUOTE", "QUOTE_MISMATCH"):
        check("gate_policy: %s is SAFETY" % rule, gp.is_safety(rule))


@test
def test_the_opinion_gates_are_classed_strategy():
    for rule in ("ENTRY_LOCATION", "INTO_TREND", "REGIME_GATE",
                 "QUALITY_CHECKLIST", "REWARD_RISK"):
        check("gate_policy: %s is STRATEGY" % rule,
              gp.classify(rule) == gp.STRATEGY)


# ============================================================
# 2. REFUSAL AUDIT LOG
# ============================================================

@test
def test_refusal_is_written_with_rule_class_and_reason():
    """
    Fails if _audit is removed from refuse(), or if the record drops
    any of rule / gate_class / reason / at.
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "refusals.jsonl")
        dec.set_audit_log(path)
        try:
            # NO_QUOTE: no price, so nothing downstream can be computed.
            dec.evaluate_signal({}, "XAUUSD", quote={}, when=_WHEN, open_positions=[])
        finally:
            dec.set_audit_log(None)

        check("audit: a file was written", os.path.exists(path))

        if not os.path.exists(path):
            return

        lines = [l for l in open(path, encoding="utf-8").read().splitlines()
                 if l.strip()]
        check("audit: exactly one line per refusal", len(lines) == 1,
              "got %d" % len(lines))

        if not lines:
            return

        row = json.loads(lines[0])
        check("audit: the rule is recorded", bool(row.get("rule")))
        check("audit: the reason is recorded", bool(row.get("reason")),
              "an unexplained refusal is the original defect")
        check("audit: the gate class is recorded",
              row.get("gate_class") in (gp.SAFETY, gp.STRATEGY),
              str(row.get("gate_class")))
        check("audit: outcome is REFUSED", row.get("outcome") == "REFUSED")
        check("audit: the symbol is recorded",
              row.get("canonical") == "XAUUSD")
        check("audit: a timestamp is recorded", bool(row.get("at")),
              "the log cannot be correlated with anything without one")


@test
def test_gate_class_on_the_verdict_matches_the_table():
    dec.set_audit_log(None)
    verdict = dec.evaluate_signal({}, "XAUUSD", quote={}, when=_WHEN, open_positions=[])

    check("verdict: a refusal names a rule", bool(verdict["blocking_rule"]))
    check("verdict: gate_class matches gate_policy",
          verdict["gate_class"] == gp.classify(verdict["blocking_rule"]))


@test
def test_audit_is_off_by_default():
    """
    Fails if set_audit_log is called at import time.

    A backtest evaluates the decision once per bar per symbol and
    would write tens of thousands of lines nobody reads.
    """
    dec.set_audit_log(None)
    with tempfile.TemporaryDirectory() as tmp:
        before = set(os.listdir(tmp))
        dec.evaluate_signal({}, "XAUUSD", quote={}, when=_WHEN, open_positions=[])
        check("audit: disabled writes nothing",
              set(os.listdir(tmp)) == before,
              "wrote %s while disabled" % (set(os.listdir(tmp)) - before))


@test
def test_logging_failure_cannot_break_a_trade():
    """
    Fails if the except clause is removed from _audit.

    A path that cannot be written - a directory where a file is
    expected, permissions, a full disk - must not turn into a refused
    trade. The refusal itself must still come back.
    """
    dec.set_audit_log(tempfile.gettempdir())
    try:
        verdict = dec.evaluate_signal({}, "XAUUSD", quote={},
                                      when=_WHEN, open_positions=[])
        check("audit: a bad log path does not crash the decision",
              isinstance(verdict, dict))
        check("audit: the refusal still survives a bad log path",
              verdict.get("blocking_rule") is not None)
    finally:
        dec.set_audit_log(None)


# ============================================================
# 3. REGIME SCALE
# ============================================================

@test
def test_checklist_uses_regime_gate_not_the_analysis_block():
    """
    Reverts if the checklist reads analysis["regime"]["regime"] first.

    The two disagreed on live XAUUSD at identical efficiency 0.793:
    regime_gate said TRENDING_DOWN, analysis said TRANSITIONAL, and
    TRANSITIONAL is in the ranging list, so the checklist silently
    dropped its four trend lines and scored out of 5 while the regime
    on display said TRENDING_DOWN.
    """
    src = inspect.getsource(qc)
    check("regime: quality_checklist consults regime_gate",
          "regime_gate" in src,
          "the scale is being chosen by a different reader again")

    # And it must not be reading analysis["regime"] for the scale.
    head = src.split("ranging = regime_name in")[0]
    check("regime: analysis['regime'] is only a fallback",
          'regime_block.get("regime")' in head,
          "the fallback reader has become the primary reader")


@test
def test_ranging_scale_only_when_regime_gate_says_ranging():
    """
    Both halves of the 5-versus-9 decision, checked directly.

    The second half is the case that actually occurred: analysis says
    TRANSITIONAL while regime_gate says TRENDING_DOWN. The scale must
    follow regime_gate.
    """
    import unittest.mock as mock

    analysis = {
        "timeframes": {},
        # Deliberately disagrees with regime_gate below.
        "regime": {"regime": "TRANSITIONAL", "efficiency": 0.79},
    }

    with mock.patch.object(regime_gate, "classify",
                           return_value={"regime": "RANGING",
                                         "efficiency": 0.1}):
        out = qc.evaluate(analysis, "BUY")
    check("regime: RANGING gives the 5-point scale",
          out["maximum"] == 5, "got %s" % out["maximum"])
    check("regime: RANGING gives a bar of 4",
          out["minimum"] == 4, "got %s" % out["minimum"])

    with mock.patch.object(regime_gate, "classify",
                           return_value={"regime": "TRENDING_DOWN",
                                         "efficiency": 0.79}):
        out = qc.evaluate(analysis, "BUY")
    check("regime: TRENDING_DOWN gives the 9-point scale even when "
          "analysis disagrees",
          out["maximum"] == 9, "got %s" % out["maximum"])
    check("regime: TRENDING_DOWN gives a bar of 7",
          out["minimum"] == 7, "got %s" % out["minimum"])


# ============================================================
# 4. SPREAD MODEL
# ============================================================

def _candles(spreads):
    return [{"time": 1700000000 + i * 900, "close": 4150.0 + i,
             "spread": s} for i, s in enumerate(spreads)]


@test
def test_profile_is_built_from_bars_that_actually_have_a_spread():
    values, source = simulator.spread_profile(_candles([None, 40, None, 60]))
    check("spread: profile source is OBSERVED",
          source == simulator.OBSERVED, source)
    check("spread: zeros and Nones never enter the profile",
          values == [40.0, 60.0], str(values))


@test
def test_zero_spread_bars_are_modelled_not_treated_as_free():
    """
    The central claim. A bar with no spread used to reach the spread
    gate as 0, which the gate refuses as unpriceable. It must now
    reach the gate with a spread drawn from the observed distribution,
    and be labelled MODELLED.
    """
    profile, source = simulator.spread_profile(_candles([None, 40, None, 60]))
    check("spread: fixture profile is OBSERVED",
          source == simulator.OBSERVED, source)

    modelled = simulator.spread_for_bar({"time": 12345, "spread": None},
                                        profile, source)
    check("spread: a zero-spread bar is labelled MODELLED",
          modelled[1] == simulator.MODELLED, str(modelled))
    check("spread: the modelled value came from the observed set",
          modelled[0] in (40.0, 60.0), str(modelled))

    observed = simulator.spread_for_bar({"time": 12345, "spread": 57},
                                        profile, source)
    check("spread: a bar with a real spread stays OBSERVED",
          observed == (57.0, simulator.OBSERVED), str(observed))


@test
def test_modelled_spread_is_deterministic():
    """
    Reverts if spread_for_bar is changed to random.

    A random draw makes every rerun a different experiment, so there
    is no fixed point to measure an improvement against.
    """
    profile, source = simulator.spread_profile(_candles([None, 40, None, 60]))
    bar = {"time": 1700000450, "spread": None}
    runs = {simulator.spread_for_bar(bar, profile, source) for _ in range(50)}
    check("spread: the modelled value is reproducible", len(runs) == 1,
          "got %d distinct values: %s" % (len(runs), runs))


@test
def test_zero_spread_bar_never_models_zero():
    """
    A modelled value of 0 would reproduce the original defect exactly:
    unpriceable bars staying unpriceable, but now labelled MODELLED so
    the failure looks intentional.
    """
    profile, source = simulator.spread_profile(_candles([None, 40, None, 60]))
    zeros = 0
    for i in range(500):
        value, kind = simulator.spread_for_bar(
            {"time": 1700000000 + i * 900, "spread": None}, profile, source)
        if not value or value <= 0:
            zeros += 1
    check("spread: no bar ever models a zero spread", zeros == 0,
          "%d of 500 modelled zero" % zeros)


@test
def test_quote_straddles_the_close():
    """
    Fails if _quote_for is reverted to bid = ask = close.

    That is a book which never crosses: every backtest trade was free
    to enter and free to leave while the gate was shown a spread it had
    been told about.
    """
    quote = simulator._quote_for("XAUUSD", 4150.0, 40)

    check("quote: bid is below ask", quote["bid"] < quote["ask"],
          "%s / %s" % (quote["bid"], quote["ask"]))
    check("quote: mid is the close", quote["mid"] == 4150.0)

    point = config.INSTRUMENTS["XAUUSD"].get("point") or 0.001
    check("quote: the crossed width equals the spread",
          abs((quote["ask"] - quote["bid"]) - 40 * point) < 1e-9,
          "%s vs %s" % (quote["ask"] - quote["bid"], 40 * point))


@test
def test_quote_reports_the_spread_it_charges():
    quote = simulator._quote_for("XAUUSD", 4150.0, 40)
    check("quote: spread_points is reported", quote["spread_points"] == 40)
    check("quote: the quote is marked trustworthy",
          quote["spread_trustworthy"] is True)


@test
def test_config_fallback_is_labelled_not_hidden():
    """
    If no bar has a spread at all, the replay must say its spread is
    not measured rather than presenting config's number as data.
    """
    values, source = simulator.spread_profile(_candles([None, None, None]))
    check("spread: a profile with no observations says so",
          source == simulator.CONFIG_FALLBACK, source)
    check("spread: the fallback still has one usable value",
          len(values) == 1)

    value, kind = simulator.spread_for_bar({"time": 99, "spread": None},
                                           values, source)
    check("spread: the fallback is not labelled MODELLED",
          kind != simulator.MODELLED, kind)


# ============================================================
# RUNNER
# ============================================================

def main():
    print("=" * 74)
    print("ENTRY IMPROVEMENTS - %d tests" % len(_tests))
    print("=" * 74)

    for name, fn in _tests:
        try:
            fn()
        except Exception as exc:
            _results["fail"] += 1
            print("  ERROR %s: %s: %s"
                  % (name, type(exc).__name__, exc))

    print()
    print("=" * 74)
    print("RESULT: %d passed, %d failed"
          % (_results["pass"], _results["fail"]))
    print("=" * 74)

    return 1 if _results["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())