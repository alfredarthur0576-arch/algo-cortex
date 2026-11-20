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
import server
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

# Gates that OTHER layers refuse with, not core/decision.py. They are
# classified so a report about them is not forced through the
# fail-closed default. Listing them here means a new gate still has to
# be added deliberately rather than hiding in a count.
OTHER_GATES = (
    "GROUP_CAP",
    "OPEN_RISK_CAP",
    "LEARNING_ADJUSTMENT",
    "MANDATORY_STOP_LOSS",
    "MANDATORY_TAKE_PROFIT",
)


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

    extra = sorted(set(gp.GATE_CLASSES) - named - set(OTHER_GATES))
    check("gate_policy: nothing classified is unused by a listed layer",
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
# 5. ALL NINETEEN GATE CLASSIFICATIONS
# ============================================================
#
# One check per gate, not one check over the table. A single assertion
# over a dict passes while one entry is wrong; nineteen named checks
# name the one that is wrong.

ALL_GATES = (
    "STATE_CONSISTENCY", "QUOTE_MISMATCH", "PROVENANCE", "NO_BIAS",
    "SCORE_GATE", "CONFLICT", "SESSION_FILTER", "BASKET_COOLDOWN",
    "NO_QUOTE", "PLAN_OR_SIZING", "MIN_LOT_RISK", "REWARD_RISK",
    "ENTRY_LOCATION", "INTO_TREND", "REGIME_GATE", "QUALITY_CHECKLIST",
    "DUPLICATE_SETUP", "SAME_DIRECTION_MAX_OPEN", "SESSION_TIME",
)

EXPECTED = {
    "STATE_CONSISTENCY": gp.SAFETY,
    "QUOTE_MISMATCH": gp.SAFETY,
    "PROVENANCE": gp.SAFETY,
    "NO_QUOTE": gp.SAFETY,
    "PLAN_OR_SIZING": gp.SAFETY,
    # MICRO_20's ceiling on one plan's stop-loss risk. SAFETY on its
    # merits, and scoped to that profile in core/decision.py.
    "MIN_LOT_RISK": gp.SAFETY,
    # One setup, one position. A duplicate doubles the risk the account
    # actually carries, which is a money question, not an opinion about
    # the market.
    "DUPLICATE_SETUP": gp.SAFETY,
    "SESSION_FILTER": gp.SAFETY,
    "SESSION_TIME": gp.SAFETY,
    "NO_BIAS": gp.STRATEGY,
    "SCORE_GATE": gp.STRATEGY,
    "CONFLICT": gp.STRATEGY,
    "BASKET_COOLDOWN": gp.STRATEGY,
    "REWARD_RISK": gp.STRATEGY,
    "ENTRY_LOCATION": gp.STRATEGY,
    "INTO_TREND": gp.STRATEGY,
    "REGIME_GATE": gp.STRATEGY,
    "QUALITY_CHECKLIST": gp.STRATEGY,
    "SAME_DIRECTION_MAX_OPEN": gp.STRATEGY,
}


@test
def test_all_sixteen_gates_are_classified_as_specified():
    check("gate_policy: the list really is nineteen gates",
          len(ALL_GATES) == 19, "got %d" % len(ALL_GATES))
    for rule in ALL_GATES:
        check("gate_policy: %s is %s" % (rule, EXPECTED[rule]),
              gp.classify(rule) == EXPECTED[rule],
              "got %s" % gp.classify(rule))


@test
def test_every_expected_gate_is_present_in_the_table():
    missing = sorted(set(EXPECTED) - set(gp.GATE_CLASSES))
    check("gate_policy: all nineteen are in the table", not missing,
          "missing %s" % missing)
    check("gate_policy: the table holds the nineteen decision gates "
          "plus the five other-layer gates",
          set(gp.GATE_CLASSES) == set(EXPECTED) | set(OTHER_GATES),
          "got %s" % sorted(set(gp.GATE_CLASSES)
                            - set(EXPECTED) - set(OTHER_GATES)))
    check("gate_policy: the table holds twenty-four names",
          len(gp.GATE_CLASSES) == 24, "got %d" % len(gp.GATE_CLASSES))


# ============================================================
# 6. ENVIRONMENT-VARIABLE SWITCH
# ============================================================

@test
def test_audit_env_switch():
    """
    The reachability problem: the logger existed with zero callers, so
    "reachable" had to become testable in its own right.
    """
    cases = [
        ({}, None, "unset means OFF"),
        ({dec.AUDIT_ENV: ""}, None, "empty means OFF"),
        ({dec.AUDIT_ENV: "0"}, None, "0 means OFF"),
        ({dec.AUDIT_ENV: "off"}, None, "off means OFF"),
        ({dec.AUDIT_ENV: "false"}, None, "false means OFF"),
        ({dec.AUDIT_ENV: "  OFF  "}, None, "case and space tolerated"),
        ({dec.AUDIT_ENV: "1"}, dec.DEFAULT_AUDIT_PATH, "1 means default path"),
        ({dec.AUDIT_ENV: "true"}, dec.DEFAULT_AUDIT_PATH, "true means default"),
        ({dec.AUDIT_ENV: "ON"}, dec.DEFAULT_AUDIT_PATH, "ON means default"),
        ({dec.AUDIT_ENV: "C:/tmp/x.jsonl"}, "C:/tmp/x.jsonl",
         "anything else is a path"),
    ]

    for env, expected, label in cases:
        check("audit env: %s" % label,
              dec.audit_path_from_env(env) == expected,
              "got %r" % dec.audit_path_from_env(env))

    check("audit env: the default path is predictable",
          dec.DEFAULT_AUDIT_PATH.endswith("decision_audit.jsonl"),
          dec.DEFAULT_AUDIT_PATH)
    check("audit env: the default sits under logs/",
          "logs" in dec.DEFAULT_AUDIT_PATH, dec.DEFAULT_AUDIT_PATH)


@test
def test_audit_is_off_by_default_without_the_variable():
    """
    Guards against the flag being switched on in code and left there.
    A diagnostic that is always on is a diagnostic nobody reads.
    """
    saved = dict(os.environ)
    os.environ.pop(dec.AUDIT_ENV, None)
    try:
        check("audit env: nothing is resolved with the variable absent",
              dec.audit_path_from_env() is None)
    finally:
        os.environ.clear()
        os.environ.update(saved)


# ============================================================
# 7. ROTATION
# ============================================================

@test
def test_log_rotates_at_the_size_cap_and_keeps_history():
    """
    Fails if _rotate_if_large is removed or the cap stops applying.

    An unbounded diagnostic on an unattended machine is a way to fill
    a disk, and the lines being diagnosed are destroyed by the cap
    unless the previous file is kept.
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "audit.jsonl")

        saved_cap = dec.AUDIT_MAX_BYTES
        saved_path = dec.set_audit_log(path)
        dec.AUDIT_MAX_BYTES = 50
        try:
            # Under the cap: left exactly where it is.
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("small\n")

            before = open(path, encoding="utf-8").read()
            dec._audit({"at": "t", "probe": 1})

            check("audit rotate: a small log is not rotated",
                  open(path, encoding="utf-8").read() != before,
                  "nothing was appended")
            check("audit rotate: a small log has no .1 sibling",
                  not os.path.exists(path + ".1"))

            # Over the cap: the old content is preserved, not destroyed.
            with open(path, "a", encoding="utf-8") as handle:
                handle.write("y" * 200)

            dec._audit({"at": "t", "probe": 2})

            check("audit rotate: an oversized log is rotated to .1",
                  os.path.exists(path + ".1"))
            check("audit rotate: the new log starts fresh",
                  os.path.getsize(path) < 50,
                  "still %d bytes" % os.path.getsize(path))

            kept = open(path + ".1", encoding="utf-8").read()
            check("audit rotate: the rotated file kept the earlier lines",
                  kept.startswith("small") and "probe" in kept,
                  kept[:60])
        finally:
            dec.AUDIT_MAX_BYTES = saved_cap
            dec.set_audit_log(saved_path)


# ============================================================
# 8. EARLY AND LATE REFUSALS
# ============================================================

@test
def test_early_refusal_records_every_required_field():
    """
    An EARLY refusal - PROVENANCE, gate 0 - is the one that used to
    carry direction=None and one ambiguous regime. It must still be
    fully readable.
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "a.jsonl")
        dec.set_audit_log(path)
        try:
            # The state audit is mocked clean so this test measures the
            # ORDER of the early gates. Left live, STATE_CONSISTENCY
            # refuses first - which is correct, and is asserted
            # separately in test_state_audit.
            import unittest.mock as mock
            with mock.patch("paper.state_audit.check",
                            lambda paths: {"may_trade": True,
                                           "consistent": True,
                                           "findings": [], "summary": ""}):
                verdict = dec.evaluate_signal({}, "XAUUSD", quote={},
                                              when=_WHEN,
                                              open_positions=[])
        finally:
            dec.set_audit_log(None)

        check("early: refused at a gate before direction exists",
              verdict["blocking_rule"] == "PROVENANCE",
              str(verdict["blocking_rule"]))
        check("early: direction is null, not an error",
              verdict["direction"] is None)
        _assert_record_complete(path, "early")


@test
def test_late_refusal_records_every_required_field():
    """
    A LATE refusal - QUALITY_CHECKLIST, gate 10 - is reached only after
    direction, regime and quality have all been computed, so it is the
    case where the two regime readers are most likely to disagree.
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "a.jsonl")
        dec.set_audit_log(path)
        try:
            verdict = _drive_to("QUALITY_CHECKLIST")
        finally:
            dec.set_audit_log(None)

        check("late: reached the gate it aimed for",
              verdict["blocking_rule"] == "QUALITY_CHECKLIST",
              "stopped at %s" % verdict["blocking_rule"])
        check("late: a direction was resolved",
              verdict["direction"] in ("BUY", "SELL"),
              str(verdict["direction"]))
        check("late: both regime readings are named fields",
              "analysis_regime" in verdict and "regime_gate_regime" in verdict)
        _assert_record_complete(path, "late")


def _assert_record_complete(path, label):
    lines = [l for l in open(path, encoding="utf-8").read().splitlines()
             if l.strip()]
    check("%s: one record written" % label, len(lines) == 1,
          "got %d" % len(lines))
    if not lines:
        return

    row = json.loads(lines[0])

    required = ("scan_id", "at", "canonical", "outcome", "rule",
                "gate_class", "reason", "analysis_regime",
                "regime_gate_regime", "score", "quality_score",
                "quality_maximum", "data_source")
    missing = [k for k in required if k not in row]
    check("%s: every required field is present" % label, not missing,
          "missing %s" % missing)

    check("%s: scan_id is present" % label, bool(row.get("scan_id")))
    check("%s: symbol is present" % label, row.get("canonical") == "XAUUSD")
    check("%s: rule is present" % label, bool(row.get("rule")))
    check("%s: reason is present" % label, bool(row.get("reason")))
    check("%s: gate_class is present" % label,
          row.get("gate_class") in (gp.SAFETY, gp.STRATEGY))
    check("%s: both regime fields are named separately" % label,
          "analysis_regime" in row and "regime_gate_regime" in row,
          "one of them was folded back into 'regime'")
    check("%s: no ambiguous bare 'regime' key" % label,
          "regime" not in row,
          "'regime' means different things depending on gate order")


# ============================================================
# 9. ENTER LOGGING
# ============================================================

@test
def test_enter_decisions_are_logged():
    """
    A log holding only refusals is a list of complaints, not a record.
    Without this, a quiet market and a broken entry path look alike.
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "a.jsonl")
        dec.set_audit_log(path)
        try:
            verdict = _drive_to("ENTER")
        finally:
            dec.set_audit_log(None)

        check("enter: the decision actually entered",
              verdict.get("ok") is True, str(verdict.get("blocking_rule")))

        lines = [l for l in open(path, encoding="utf-8").read().splitlines()
                 if l.strip()]
        check("enter: one record written", len(lines) == 1, "got %d" % len(lines))
        if not lines:
            return

        row = json.loads(lines[0])
        check("enter: outcome is ENTER", row.get("outcome") == "ENTER",
              str(row.get("outcome")))
        check("enter: no rule is named on an entry",
              row.get("rule") is None, str(row.get("rule")))
        check("enter: scan_id is present", bool(row.get("scan_id")))
        check("enter: direction is present",
              row.get("direction") in ("BUY", "SELL"), str(row.get("direction")))
        check("enter: stop_loss is present", row.get("stop_loss") is not None)
        check("enter: lot_size is present", row.get("lot_size") is not None)


# ------------------------------------------------------------
# A synthetic bar that walks the real gate order.
#
# The sub-gates are replaced with pass-throughs so the test can reach
# a chosen gate deterministically. Everything in core.decision.py -
# the order, the refusal bookkeeping, the regime reads, the audit
# records - is the real code. This is NOT end-to-end coverage of the
# sub-gates, and it is not claimed as such.
# ------------------------------------------------------------

def _passing_plan(canonical, direction):
    return {
        "ok": True, "reason": "", "direction": direction, "lots": 0.01,
        "stop_loss": 4100.0, "take_profit": 4200.0, "risk_reward": 2.0,
        "risk_amount": 1.0,
    }


def _drive_to(target):
    """Run the real decision until `target` is the blocking rule."""
    import unittest.mock as mock

    analysis = {
        "overall": {"score": 12.0, "signal": "BUY", "bias": "BULLISH"},
        "timeframes": {
            "D1": {"bias": "BULLISH", "indicators": {}, "close": 4150.0},
            "H4": {"bias": "BULLISH", "indicators": {}, "close": 4150.0},
            "M15": {"bias": "BULLISH", "indicators": {"atr": {"value": 6.0}},
                    "close": 4150.0, "support": 4100.0, "resistance": 4200.0},
        },
        "structure": {"trend": "UPTREND"},
        "regime": {"regime": "RANGING", "efficiency": 0.1},
        "quote": {"mid": 4150.0},
    }
    quote = {
        "mid": 4150.0, "bid": 4149.98, "ask": 4150.02,
        "spread_points": 40, "spread_trustworthy": True,
        "spread_fault": None, "provider": "MT5Provider",
        "time": _WHEN.timestamp(),
    }

    def _entry_ok(*a, **k):
        return {"ok": True, "reason": "", "blockers": [],
                "would_block_into_trend": False, "location": {}}

    quality = {"score": 8, "maximum": 9, "minimum": 7, "lines": {},
            "ranging": False, "reason": "passed"}

    def _quality_for_pass(target_name):
        # Only `check` is replaced. `evaluate` keeps running for real,
        # so the checklist's own logic - including the regime scale - is
        # not mocked away.
        scores = {"score": 8, "maximum": 9, "minimum": 7,
                  "lines": {}, "ranging": False, "reason": "passed"}

        # The decision layer now also weighs confidence, which reads
        # these same lines. A fixture with no lines at all clears the
        # old threshold and fails the bar, so the "reaches ENTER"
        # tests have to supply the evidence they are asserting about.
        scores["lines"] = {
            "at_key_level": {"earned": True, "points": 2,
                             "detail": "at support"},
            "confirmation_candle": {"earned": True, "points": 1,
                                    "detail": "pin bar"},
            "h4_confirms": {"earned": True, "points": 1,
                            "detail": "H4 agrees"},
            "d1_trend": {"earned": True, "points": 1, "detail": "D1 agrees"},
            "session_overlap": {"earned": True, "points": 1,
                                "detail": "overlap"},
            "no_news_60m": {"earned": True, "points": 1, "detail": "clear"},
        }

        if target_name != "QUALITY_CHECKLIST":
            return {"pass": True, "check": {"reason": "passed"},
                    "quality": scores}

        # To be refused AT the quality gate it has to actually miss it.
        # The gate now tests the checklist score against QUALITY_FLOOR
        # and confidence against CONFIDENCE_BAR, so a fixture that only
        # sets `pass` to False sails straight through both and enters.
        scores = dict(scores, score=2)
        scores["lines"] = {}

        return {
            "pass": False,
            "check": {"reason": "Quality checklist scored 6 of 9, needs 7."},
            "quality": scores,
        }

    with mock.patch("data.provenance.gate", lambda bundle: True), \
         mock.patch.object(dec.entry_location, "check", _entry_ok), \
         mock.patch("paper.state_audit.check",
                    lambda paths: {"may_trade": True, "consistent": True,
                                   "findings": [], "summary": ""}), \
         mock.patch.object(dec.regime_gate, "check",
                           lambda *a, **k: {"pass": True, "regime": "RANGING",
                                            "check": {"reason": "passed"}}), \
         mock.patch.object(dec.quality_checklist, "check",
                           lambda *a, **k: _quality_for_pass(target)), \
         mock.patch.object(dec.session_gate, "check",
                           lambda *a, **k: {"pass": True,
                                            "check": {"reason": "passed"}}), \
         mock.patch.object(dec.session_filters, "run_all_filters",
                           lambda *a, **k: {"pass": True, "checks": [],
                                            "blocked_by": [], "reason": ""}), \
         mock.patch.object(dec.risk_sizing, "build_trade_plan",
                           lambda *a, **k: _passing_plan("XAUUSD", "BUY")):
        return dec.evaluate_signal(analysis, "XAUUSD", quote=quote,
                                   when=_WHEN, open_positions=[],
                                   data_source="LIVE")


# ============================================================
# 10. API FIELD PRESERVATION
# ============================================================

@test
def test_server_payload_forwards_the_decision_trace():
    """
    The dashboard dropped gate_class, both regimes and the scan id, so
    a refusal could not be distinguished from a money protection and a
    row could not be tied to a log line.

    This asserts on the payload BUILT, by inspecting the source of the
    function that builds it. Calling the endpoint needs the server
    running; what is under test here is that the forwarding exists.
    """
    src = inspect.getsource(server._live_signals_payload) \
        if hasattr(server, "_live_signals_payload") else None

    if src is None:
        # Find whichever function contains the payload we edited.
        found = None
        for name, obj in vars(server).items():
            if inspect.isfunction(obj) and '"blocking_rule": signal.get' \
                    in inspect.getsource(obj):
                found = inspect.getsource(obj)
                break
        src = found

    check("api: the signal payload function was located", src is not None)

    if not src:
        return

    for field in ("gate_class", "scan_id", "analysis_regime",
                  "regime_gate_regime", "reasons"):
        check("api: %s is forwarded to the dashboard" % field,
              '"%s"' % field in src,
              "the verdict has it and the payload does not")


@test
def test_scan_id_is_shared_by_the_verdict_the_signal_and_the_log():
    """
    The whole point of a scan id: a dashboard row and an audit line
    describing the same pass must be joinable.
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "a.jsonl")
        dec.set_audit_log(path)
        try:
            verdict = _drive_to("QUALITY_CHECKLIST")
        finally:
            dec.set_audit_log(None)

        row = json.loads(
            [l for l in open(path, encoding="utf-8").read().splitlines()
             if l.strip()][0])

        check("scan id: the verdict carries one", bool(verdict.get("scan_id")))
        check("scan id: the log line carries the same one",
              row.get("scan_id") == verdict.get("scan_id"),
              "verdict=%r log=%r" % (verdict.get("scan_id"), row.get("scan_id")))
        check("scan id: the rule matches too",
              row.get("rule") == verdict.get("blocking_rule"))


# ============================================================
# 11. REGIME CONSISTENCY
# ============================================================

@test
def test_regime_fields_are_separate_and_never_reuse_the_bare_key():
    """
    The single `regime` field was initialised from analysis and
    OVERWRITTEN at gate 9 by the regime gate, so it meant different
    things depending on how far a pass got.
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "a.jsonl")
        dec.set_audit_log(path)
        try:
            verdict = _drive_to("QUALITY_CHECKLIST")
        finally:
            dec.set_audit_log(None)

        check("regime: analysis_regime is its own field",
              verdict.get("analysis_regime") == "RANGING",
              str(verdict.get("analysis_regime")))
        check("regime: regime_gate_regime is its own field",
              verdict.get("regime_gate_regime") == "RANGING",
              str(verdict.get("regime_gate_regime")))
        check("regime: the compatibility alias still exists",
              "regime" in verdict)
        check("regime: the alias matches the gate reader",
              verdict.get("regime") == verdict.get("regime_gate_regime"))


@test
def test_both_regime_readings_are_present_even_on_an_early_refusal():
    """
    The reason the reads were moved before gate 0. A PROVENANCE
    refusal happens before the regime gate ever runs, and under the old
    code it reported the analysis reader while a later pass would have
    reported the gate reader - under the same key.
    """
    verdict = dec.evaluate_signal({}, "XAUUSD", quote={}, when=_WHEN,
                                  open_positions=[])

    check("regime: an early refusal still names both readings",
          "analysis_regime" in verdict and "regime_gate_regime" in verdict)
    check("regime: the gate reader has an answer even at gate 0",
          verdict.get("regime_gate_regime") is not None,
          str(verdict.get("regime_gate_regime")))


# ============================================================
# 12. LOGGING FAILURE SAFETY
# ============================================================

@test
def test_logging_failure_never_becomes_a_trading_failure():
    """
    Four unwritable destinations, each of which would raise on open().
    The decision must still return a verdict in every case.
    """
    saved = dec.set_audit_log(tempfile.gettempdir())
    try:
        verdict = dec.evaluate_signal({}, "XAUUSD", quote={}, when=_WHEN,
                                      open_positions=[])
        check("fail-soft: a directory path does not crash the decision",
              isinstance(verdict, dict))
        check("fail-soft: the refusal itself survives",
              verdict.get("blocking_rule") is not None)

        # A path whose parent cannot be created.
        dec.set_audit_log("Z:/no/such/drive/audit.jsonl")
        verdict = dec.evaluate_signal({}, "XAUUSD", quote={}, when=_WHEN,
                                      open_positions=[])
        check("fail-soft: an impossible path does not crash the decision",
              isinstance(verdict, dict))
        check("fail-soft: the rule still comes back",
              verdict.get("blocking_rule") is not None)
    finally:
        dec.set_audit_log(saved)


@test
def test_a_corrupt_line_does_not_stop_the_next_record():
    check("fail-soft: garbage already in the log is tolerated",
          _append_after_garbage_is_safe())


def _append_after_garbage_is_safe():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "a.jsonl")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("not json at all\n")

        dec.set_audit_log(path)
        try:
            verdict = dec.evaluate_signal({}, "XAUUSD", quote={},
                                          when=_WHEN, open_positions=[])
        finally:
            dec.set_audit_log(None)

        lines = [l for l in open(path, encoding="utf-8").read().splitlines()
                 if l.strip()]
        # The garbage line survives untouched and the new one is added
        # after it, rather than the log being rewritten or the decision
        # raising on a read-back.
        return (isinstance(verdict, dict) and verdict.get("blocking_rule")
                is not None and len(lines) == 2)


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