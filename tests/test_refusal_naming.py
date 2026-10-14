"""
EVERY REFUSAL CARRIES A RULE NAME.

All 698 WAIT rows in today's journal had `blocked_by = None` - 100%.
The cause was one expression in `core/signals.py`:

    result["decision"] = verdict.get("blocking_rule") and (...) or "WAIT"

`WAIT` was not a decision. It was the null case: a verdict that failed
without naming a rule fell through to "WAIT" and disappeared from every
rule-based count, while still being 67% of all decisions. A reader
filtering by rule counted the BLOCKED rows and believed it had counted
everything.

Now the name is derived when the verdict does not supply one, with
NO_SETUP as the floor so there is no route back to null.

WHAT MAKES THIS TEST WORTH ANYTHING
-----------------------------------
The UNRECOGNISED case. A refusal whose reason text matches none of the
patterns is exactly the situation that produced the bug, and it is the
case that has no hand-written answer. The test asserts such a refusal
still ends up named - so the guarantee is structural, not a lookup
table that happens to cover today's phrasings.

If the floor were removed, or the derivation removed, this fails.

ISOLATION. config.DATA_DIR and ALGOCORTEX_AUDIT_DIR point at a temp
directory. Touches nothing real.

Run with:  python tests/test_refusal_naming.py
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "tests"))
import _isolation

_TEMP = _isolation.isolate()
sys.path.insert(0, _ROOT)

from core import signals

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


def verdict(reasons, rule=None):
    return {"ok": False, "reasons": list(reasons), "blocking_rule": rule}


# ============================================================
# 1. THE UNRECOGNISED CASE - the one that caused the bug
# ============================================================

@test
def test_a_refusal_nobody_anticipated_is_still_named():
    """
    Reason text that matches nothing at all.
    """
    v = verdict(["Something nobody has ever seen before."])
    decision = signals._name_the_wait(v)

    check("unrecognised: the decision is still a refusal",
          decision == "BLOCKED", decision)
    check("unrecognised: and it carries a rule name",
          v["blocking_rule"] is not None, str(v["blocking_rule"]))
    check("unrecognised: the floor applies",
          v["blocking_rule"] == "NO_SETUP", str(v["blocking_rule"]))


@test
def test_a_verdict_with_no_reasons_at_all_is_still_named():
    """
    The emptiest possible refusal. It used to produce a bare WAIT.
    """
    v = verdict([])
    decision = signals._name_the_wait(v)
    check("empty: refused", decision == "BLOCKED", decision)
    check("empty: and named NO_SETUP", v["blocking_rule"] == "NO_SETUP",
          str(v["blocking_rule"]))


# ============================================================
# 2. THE NAMED CASES
# ============================================================

@test
def test_the_two_named_refusals_map_to_their_rules():
    learn = verdict(["Learned adjustment down to 58 based on what these "
                     "patterns have actually done: HAMMER x-12."])
    signals._name_the_wait(learn)
    check("learned: named LEARNING_ADJUSTMENT",
          learn["blocking_rule"] == "LEARNING_ADJUSTMENT",
          str(learn["blocking_rule"]))

    range_ = verdict(["Market reads as ranging (36% efficiency is too low "
                      "to call a trend. Trend needs 40%.)"])
    signals._name_the_wait(range_)
    check("regime: named REGIME_RANGING",
          range_["blocking_rule"] == "REGIME_RANGING",
          str(range_["blocking_rule"]))


@test
def test_a_rule_the_verdict_already_set_is_never_overridden():
    """
    A text match must never outvote the gate that actually stopped
    the pass. NO_BIAS would otherwise swallow a REFUSED row whose
    reason text happened to mention a direction.
    """
    v = verdict(["Direction is NEUTRAL. The engine has no opinion."],
                rule="NO_QUOTE")
    decision = signals._name_the_wait(v)
    check("authority: the verdict's own rule survives",
          v["blocking_rule"] == "NO_QUOTE", str(v["blocking_rule"]))
    check("authority: and it is a BLOCKED", decision == "BLOCKED")


@test
def test_conflict_stays_conflict():
    v = verdict(["both directions look valid"], rule="CONFLICT")
    check("conflict: still reported as CONFLICT",
          signals._name_the_wait(v) == "CONFLICT")


# ============================================================
# 3. IT CAN NEVER ALLOW A TRADE
# ============================================================

@test
def test_naming_never_turns_a_refusal_into_a_pass():
    """
    The most important property. A naming helper that could return a
    passing decision would be a catastrophic bug in a function whose
    whole job is a label.
    """
    for reasons in ([], ["Learned adjustment down"], ["Direction is NEUTRAL"],
                    ["reads as ranging"], ["unknown future wording"]):
        v = verdict(reasons)
        label = (reasons[0][:24] if reasons else "(no reasons)")
        check("never-passes: %-24s stays a refusal" % label,
              signals._name_the_wait(v) != "SIGNAL" and v.get("ok") is False,
              "ok=%s" % v.get("ok"))
        check("never-passes: %-24s and is named" % label,
              v.get("blocking_rule") is not None,
              str(v.get("blocking_rule")))


def main():
    print("=" * 74)
    print("REFUSAL NAMING - %d tests" % len(_tests))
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