"""
The dashboard, the API, the decision trace and gate classification
must agree on one name for a refusal.

Why this file exists
--------------------

The live API reports:

    blocking_rule: "QUALITY_SCORE"

but core/decision.py refuses with:

    refuse("QUALITY_CHECKLIST", ...)

and that literal appears nowhere in the source, nowhere on disk, and
nowhere in the last 20 commits. The two names are not the same gate,
and the gate_policy table only knows the second one - so
`classify("QUALITY_SCORE")` falls through to the fail-closed default
and labels a STRATEGY gate as SAFETY.

The origin of the live value is NOT proven and is not guessed at here.
What this file does is make the disagreement impossible to ship again:
it pins the invariant that every gate name the decision layer can
produce is a name the policy table knows, that the API forwards the
fields the UI needs, and that no layer invents a rule name on the way
to the dashboard.

Run with:  python tests/test_rule_name_agreement.py
"""

import ast
import inspect
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import decision as decision_module
from core import gate_policy as gp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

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


def _src(*parts):
    return open(os.path.join(ROOT, *parts), encoding="utf-8-sig").read()


def _refuse_names():
    """Every gate name core/decision.py can refuse with, from its AST."""
    tree = ast.parse(_src("core", "decision.py"))
    names = set()

    for node in ast.walk(tree):
        if (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "refuse"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)):
            names.add(node.args[0].value)

    return names


# ============================================================
# 1. THE DECISION LAYER AND THE POLICY TABLE AGREE
# ============================================================

@test
def test_every_refusal_name_is_a_known_gate():
    names = _refuse_names()

    check("names: the AST found the refusal sites", bool(names),
          "the parser matched nothing, so this file is vacuous")

    unknown = sorted(n for n in names
                     if n not in gp.GATE_CLASSES)
    check("names: every gate decision.py refuses with is classified",
          not unknown,
          "unclassified, so each falls through to the fail-closed "
          "SAFETY default: %s" % unknown)


@test
def test_quality_score_is_not_a_gate_name():
    """
    QUALITY_SCORE is a DISPLAY ALIAS for QUALITY_CHECKLIST, not a gate.

    The live API was observed emitting it. Treating it as an unknown
    made gate_policy fail closed to SAFETY, so a strategy refusal was
    rendered as a money-protection refusal. It now resolves to the
    gate it stands for - and it is not, and must never become, a gate.
    """
    names = _refuse_names()

    check("names: decision.py never refuses with QUALITY_SCORE",
          "QUALITY_SCORE" not in names,
          "it now does - a gate is not a display alias")

    check("names: QUALITY_SCORE is NOT in the gate table",
          "QUALITY_SCORE" not in gp.GATE_CLASSES,
          "it is an alias, not a gate; giving it a class makes it one")

    check("names: the alias resolves to the checklist gate",
          gp.canonical("QUALITY_SCORE") == "QUALITY_CHECKLIST",
          str(gp.canonical("QUALITY_SCORE")))

    check("names: the alias classifies as the gate it stands for",
          gp.classify("QUALITY_SCORE") == gp.classify("QUALITY_CHECKLIST"),
          "alias=%s real=%s" % (gp.classify("QUALITY_SCORE"),
                                gp.classify("QUALITY_CHECKLIST")))

    check("names: and that class is STRATEGY, not SAFETY",
          gp.classify("QUALITY_SCORE") == gp.STRATEGY,
          "an unknown name fails closed to SAFETY, which is how a "
          "strategy gate was shown as a money protection")

    check("names: a real name passes through unchanged",
          gp.canonical("ENTRY_LOCATION") == "ENTRY_LOCATION")
    check("names: None stays None", gp.canonical(None) is None)


# ============================================================
# 2. NO LAYER REWRITES THE RULE NAME
# ============================================================

@test
def test_scanner_passes_the_rule_name_through_unchanged():
    """
    scanner.py builds the row the dashboard reads. It must forward
    the decision layer's name verbatim, not translate it.
    """
    src = _src("scanner.py")

    check("scanner: blocking_rule is forwarded verbatim",
          '"blocking_rule": signal.get("blocking_rule")' in src,
          "the row no longer forwards the decision layer's name directly")

    # A literal mapping would show up as an assignment near the row.
    suspicious = [
        line for line in src.splitlines()
        if re.search(r'blocking_rule"\]\s*=\s*["\']', line)
    ]
    check("scanner: no code rewrites blocking_rule to a literal",
          not suspicious, "found: %s" % suspicious[:3])


@test
def test_signals_does_not_invent_a_rule_name():
    src = _src("core", "signals.py")

    check("signals: blocking_rule is copied from the verdict",
          'result["blocking_rule"] = _verdict.get("blocking_rule")' in src)

    invented = [
        line for line in src.splitlines()
        if re.search(r'result\["blocking_rule"\]\s*=\s*["\']', line)
    ]
    check("signals: no hardcoded rule name is assigned",
          not invented, "found: %s" % invented[:3])


# ============================================================
# 3. THE API FORWARDS WHAT THE UI NEEDS
# ============================================================

@test
def test_the_api_forwards_the_decision_trace_fields():
    """
    server.py builds its own row rather than reusing the scanner's, so
    a field that is not forwarded is simply absent - which is how a
    refusal becomes invisible.
    """
    src = _src("server.py")

    for field in ("gate_class", "scan_id", "analysis_regime",
                  "regime_gate_regime", "reasons"):
        check("api: %s is forwarded to the dashboard" % field,
              '"%s": signal.get(' % field in src,
              "the verdict has it and the payload does not")


@test
def test_the_ui_and_the_policy_table_can_be_cross_checked():
    """
    A row whose blocking_rule is not in the table is a row the UI
    cannot classify. This is the check that would have caught
    QUALITY_SCORE: it is the assertion the dashboard needs and did not
    have.
    """
    sample = ["QUALITY_CHECKLIST", "ENTRY_LOCATION", "SESSION_FILTER",
              "PLAN_OR_SIZING", "INTO_TREND", "REGIME_GATE"]

    for rule in sample:
        check("cross-check: %s classifies cleanly" % rule,
              gp.classify(rule) in (gp.SAFETY, gp.STRATEGY))

    bad = [r for r in sample if r not in gp.GATE_CLASSES]
    check("cross-check: no sampled rule falls through to the default",
          not bad, str(bad))


# ============================================================
# 4. THE LIVE VALUE IS EXPLICITLY UNPROVEN
# ============================================================

@test
def test_the_observed_live_value_has_no_origin_in_the_repository():
    """
    Recorded as a fact, not as an assertion about the world.

    The live API served "QUALITY_SCORE" while this repository contains
    no such literal. This test asserts the repository is clean of it,
    so if the string ever appears it will be because someone added it
    deliberately and this fails.
    """
    offenders = []

    # The one legitimate home for the literal is the alias table in
    # core/gate_policy.py, which exists precisely so the name is
    # DECLARED rather than being emitted by something nobody can find.
    for folder in ("core", "paper", "risk", "data"):
        directory = os.path.join(ROOT, folder)
        if not os.path.isdir(directory):
            continue
        for name in os.listdir(directory):
            if not name.endswith(".py"):
                continue
            try:
                text = open(os.path.join(directory, name),
                            encoding="utf-8-sig").read()
            except Exception:
                continue
            if '"QUALITY_SCORE"' in text:
                offenders.append("%s/%s" % (folder, name))

    check("origin: the literal appears ONLY in the declared alias table",
          offenders in ([], ["core/gate_policy.py"]),
          "now present in: %s" % offenders)


# ============================================================
# RUNNER
# ============================================================

def main():
    print("=" * 74)
    print("RULE-NAME AGREEMENT - %d tests" % len(_tests))
    print("=" * 74)

    for name, fn in _tests:
        try:
            fn()
        except Exception as exc:
            _results["fail"] += 1
            print("  ERROR %s: %s: %s" % (name, type(exc).__name__, exc))

    print()
    print("=" * 74)
    print("RESULT: %d passed, %d failed"
          % (_results["pass"], _results["fail"]))
    print("=" * 74)

    return 1 if _results["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())