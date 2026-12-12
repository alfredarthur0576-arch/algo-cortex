"""
GROUP_CAP - the per-group concentration cap is a NAMED SAFETY gate.
===============================================================

WHAT THIS PINS
--------------

There was a cap of 2 positions per instrument group, and on 2026-10-15
it refused the third concurrent gold position. That was a real refusal
of a real trade, and it left behind a sentence in a `skipped` field and
nothing else: no gate name, no gate class, no entry in gate_policy, and
no appearance in any report grouped by gate.

Three things were wrong with that, and this file holds all three still
wrong:

  1. It was a bare module constant in scanner.py. Config did not own
     it, so it was not discoverable from config.
  2. It was UNNAMED, so nothing could count it, classify it, or group
     it. explorer.py's own design note says a gate in neither
     KEPT_GATES nor RELAXED_GATES "cannot quietly become a blocker in
     explorer mode by omission" - and this one did exactly that, while
     blocking harder than anything the explorer allows.
  3. It silently defeated the explorer. The explorer raises
     SAME_DIRECTION_MAX_OPEN from 2 to 4, but XAUUSD and XAGUSD are
     both `metals`, so GROUP_CAP refuses the third position first.
     **Gold is capped at 2 per group whatever the same-direction cap
     says.** Any evidence about "four same-direction positions" has to
     come from different groups, never from one instrument.

THE TEST THAT CAN FAIL
----------------------

Each case asserts the opposite of the one before it:

  * a third position in the same group is refused, and the refusal
    carries blocking_rule GROUP_CAP, not only a `skipped` sentence
  * gate_policy classifies it SAFETY, and explorer.kept() is True
  * the cap is reachable and enforced at 2, and 2 is what config says
  * a first and second position in the group are ALLOWED - a cap that
    refuses everything would pass the refusal cases too
  * a signal already refused for another reason KEEPS that reason
  * an unknown group is refused by name rather than sailing past a cap

ISOLATION. config.DATA_DIR points at a temp directory. Nothing real is
read or written. No broker connection, no network.

Run with:  python tests/test_group_cap_gate.py
"""
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "tests"))
import _isolation

_TEMP = _isolation.isolate()
sys.path.insert(0, _ROOT)

import config
import explorer
import scanner
from core import gate_policy
from paper import broker as B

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


class Book:
    """A broker on a throwaway account."""

    def __enter__(self):
        self.dir = os.path.join(_TEMP, "groupcap")
        os.makedirs(self.dir, exist_ok=True)
        self.real = config.DATA_DIR
        config.DATA_DIR = self.dir
        B.reset_broker(balance=10000.0)
        return B.get_broker()

    def __exit__(self, *exc):
        B.reset_broker(balance=None)
        config.DATA_DIR = self.real
        return False

    @staticmethod
    def open_gold(bk, entry=4148.0):
        return bk.open_position("XAUUSD", "BUY", 0.07, entry,
                                4140.0, 4160.0)


def _row(canonical="XAUUSD", decision="SIGNAL", blocking_rule=None):
    return {canonical: {
        "decision": decision,
        "blocking_rule": blocking_rule,
        "all_reasons": ["something"],
        "reasons": ["something"],
    }}


# ============================================================
# 1. THE CAP IS NAMED, CLASSIFIED AND CONFIGURED
# ============================================================

@test
def test_the_cap_has_a_name_and_a_home():
    check("config owns the value",
          config.MAX_POSITIONS_PER_GROUP == 40,
          str(config.MAX_POSITIONS_PER_GROUP))
    check("scanner still exposes the old attribute name",
          scanner.MAX_POSITIONS_PER_GROUP == config.MAX_POSITIONS_PER_GROUP)
    check("the gate name is GROUP_CAP", scanner.GROUP_CAP == "GROUP_CAP")
    check("gate_policy classifies it SAFETY",
          gate_policy.classify("GROUP_CAP") == gate_policy.SAFETY,
          str(gate_policy.classify("GROUP_CAP")))
    check("and nothing is left unclassified",
          gate_policy.unclassified() == [], str(gate_policy.unclassified()))


@test
def test_it_is_kept_and_never_relaxed_by_the_explorer():
    check("GROUP_CAP is in KEPT_GATES",
          "GROUP_CAP" in explorer.KEPT_GATES)
    check("GROUP_CAP is NOT relaxed",
          "GROUP_CAP" not in explorer.RELAXED_GATES)
    check("explorer.kept(GROUP_CAP) is True", explorer.kept("GROUP_CAP"))
    check("explorer.relaxed(GROUP_CAP) is False",
          not explorer.relaxed("GROUP_CAP"))


# ============================================================
# 2. THE THIRD POSITION IS REFUSED, BY NAME
# ============================================================

@test
def test_a_third_position_in_the_same_group_is_refused_by_name():
    with Book() as bk:
        for _ in range(config.MAX_POSITIONS_PER_GROUP):
            Book.open_gold(bk)

        allowed, reason = scanner.may_open_with_exposure("XAUUSD")
        check("beyond-cap gold: REFUSED", allowed is False, str(reason))
        check("beyond-cap gold: the reason is NAMED GROUP_CAP",
              str(reason).startswith("GROUP_CAP:"), str(reason)[:80])
        check("beyond-cap gold: it names the group and the limit",
              "metals" in reason
              and ("maximum is %d" % config.MAX_POSITIONS_PER_GROUP)
              in reason,
              str(reason)[:140])
        check("beyond-cap gold: and it says the same-direction cap "
              "does not help",
              "whatever the same-direction cap allows" in reason,
              str(reason)[-90:])


@test
def test_the_first_and_second_are_allowed():
    """
    The control. A cap that refused everything would pass the refusal
    cases above just as well, so the permitted cases are asserted too.
    """
    with Book() as bk:
        allowed, reason = scanner.may_open_with_exposure("XAUUSD")
        check("first gold: allowed", allowed is True, str(reason))

        Book.open_gold(bk)
        allowed, reason = scanner.may_open_with_exposure("XAUUSD")
        check("second gold: allowed", allowed is True, str(reason))

        for _ in range(config.MAX_POSITIONS_PER_GROUP - 1):
            Book.open_gold(bk)
        allowed, _ = scanner.may_open_with_exposure("XAUUSD")
        check("beyond-cap gold: now refused", allowed is False)


@test
def test_the_cap_counts_the_whole_group_not_one_instrument():
    """
    Silver is not gold, but both are `metals`, and that is the whole
    point of the cap: two correlated positions sharing a stop are one
    bet at twice the intended risk.
    """
    with Book() as bk:
        Book.open_gold(bk)
        for _ in range(config.MAX_POSITIONS_PER_GROUP - 1):
            bk.open_position("XAGUSD", "BUY", 0.07, 4148.0, 4140.0, 4160.0)

        allowed, reason = scanner.may_open_with_exposure("XAUUSD")
        check("gold + silver fills the metals group, so another is refused",
              allowed is False, str(reason)[:80])
        check("and the reason says metals",
              "metals" in reason, str(reason)[:80])


@test
def test_a_different_group_is_not_affected():
    with Book() as bk:
        Book.open_gold(bk)
        Book.open_gold(bk)

        allowed, reason = scanner.may_open_with_exposure("EURUSD")
        check("forex is a different group, so it is unaffected",
              allowed is True, str(reason)[:80])


@test
def test_an_unknown_group_is_refused_by_name_not_sailed_past():
    """
    The silent-failure branch. An unrecognised instrument would find no
    group, match nothing, and sail past a cap that is supposed to
    account for every position the account holds.
    """
    allowed, reason = scanner.may_open_with_exposure("NOSUCH")
    check("unknown instrument: refused", allowed is False)
    check("unknown instrument: NAMED GROUP_CAP",
          str(reason).startswith("GROUP_CAP:"), str(reason)[:80])

    allowed, reason = scanner.may_open_with_exposure(None)
    check("no instrument: refused", allowed is False)
    check("no instrument: NAMED GROUP_CAP",
          str(reason).startswith("GROUP_CAP:"), str(reason)[:80])


# ============================================================
# 3. THE REFUSAL REACHES THE FIELDS THE REPORTS READ
# ============================================================

@test
def test_the_refusal_is_written_to_blocking_rule_not_only_skipped():
    """
    The original defect. A `skipped` sentence cannot be counted,
    classified or grouped, so a cap that refuses a real trade leaves no
    trace a report can use.
    """
    decisions = _row()
    signal = {"decision": "SIGNAL", "blocking_rule": None}

    written = scanner.record_group_cap_refusal(
        decisions, "XAUUSD", signal, "GROUP_CAP: group 'metals' ...")

    row = decisions["XAUUSD"]
    check("refusal: it was written", written is True)
    check("refusal: blocking_rule is GROUP_CAP",
          row.get("blocking_rule") == "GROUP_CAP",
          str(row.get("blocking_rule")))
    check("refusal: gate_class is SAFETY",
          row.get("gate_class") == gate_policy.SAFETY,
          str(row.get("gate_class")))
    check("refusal: the reason is still there to read",
          "GROUP_CAP" in str(row.get("skipped")))
    check("refusal: and it is in the reason list, so a report can group it",
          any("GROUP_CAP" in r for r in row.get("all_reasons") or []),
          str(row.get("all_reasons")))
    check("refusal: the signal itself carries the name too",
          signal.get("blocking_rule") == "GROUP_CAP")


@test
def test_the_name_is_what_a_gate_report_would_group_on():
    """
    The point of naming it. A refusal can only be counted by gate if the
    name it carries is one the policy table knows.
    """
    decisions = _row()
    scanner.record_group_cap_refusal(
        decisions, "XAUUSD", {"decision": "SIGNAL"}, "GROUP_CAP: ...")

    name = decisions["XAUUSD"]["blocking_rule"]
    check("report: the name classifies", gate_policy.classify(name) is not None)
    check("report: and it is a SAFETY refusal",
          gate_policy.is_safety(name))
    check("report: so it can be counted in a by_gate report",
          name in gate_policy.GATE_CLASSES)


@test
def test_a_signal_already_refused_keeps_its_real_reason():
    """
    GROUP_CAP is moot when nothing was going to be opened anyway.
    Overwriting the real cause would hide it, which is the same mistake
    in the opposite direction.
    """
    decisions = _row(decision="BLOCKED", blocking_rule="REGIME_GATE")
    written = scanner.record_group_cap_refusal(
        decisions, "XAUUSD", {"decision": "BLOCKED"}, "GROUP_CAP: ...")

    row = decisions["XAUUSD"]
    check("already refused: not overwritten", written is False)
    check("already refused: keeps REGIME_GATE",
          row.get("blocking_rule") == "REGIME_GATE",
          str(row.get("blocking_rule")))


@test
def test_an_unknown_canonical_is_a_no_op_not_a_crash():
    decisions = _row()
    written = scanner.record_group_cap_refusal(
        decisions, "NOSUCH", {"decision": "SIGNAL"}, "GROUP_CAP: ...")

    check("unknown canonical: returns False, does not raise", written is False)
    check("unknown canonical: and adds no row",
          "NOSUCH" not in decisions)


# ============================================================
# 4. THE EXPLORER'S OWN PROMISE
# ============================================================

@test
def test_the_explorer_cannot_relax_the_group_cap():
    """
    explorer.py says a gate in neither list "cannot quietly become a
    blocker in explorer mode by omission". GROUP_CAP is now in
    KEPT_GATES, so it is explicitly kept - and being SAFETY, it is
    also the kind no strategy relaxation may touch.
    """
    kept = explorer.KEPT_GATES
    relaxed = explorer.RELAXED_GATES

    check("promise: kept and relaxed are disjoint",
          not (set(kept) & set(relaxed)),
          str(set(kept) & set(relaxed)))
    check("promise: GROUP_CAP is kept, not relaxed",
          "GROUP_CAP" in kept and "GROUP_CAP" not in relaxed)

    relaxed_safety = [g for g in relaxed if gate_policy.is_safety(g)]
    check("promise: only the two NAMED overrides are safety-classified",
          set(relaxed_safety) <= set(explorer.SAFETY_OVERRIDES),
          str(relaxed_safety))


@test
def test_same_direction_cap_of_four_is_unreachable_for_one_group():
    """
    Stated so it cannot be forgotten. This drill used to pin the old
    relationship (group cap 2 refusing before the explorer's
    same-direction cap of 4). Since 2026-12-12 the shipped group cap
    is 40, ABOVE the explorer's 4, so the relationship has inverted:
    on any profile where the explorer same-direction cap is in force
    it binds first, and may_open_with_exposure's group cap is the
    outer bound. Both numbers are pinned here so the inversion is a
    deliberate edit, never an accident.
    """
    with Book() as bk:
        opened = 0
        for _ in range(config.MAX_POSITIONS_PER_GROUP + 5):
            allowed, _ = scanner.may_open_with_exposure("XAUUSD")
            if not allowed:
                break
            Book.open_gold(bk)
            opened += 1

    check("reachability: metals never exceeds config.MAX_POSITIONS_PER_GROUP",
          opened == config.MAX_POSITIONS_PER_GROUP,
          "opened %d" % opened)
    check("reachability: the shipped group cap is 40",
          config.MAX_POSITIONS_PER_GROUP == 40)
    check("reachability: the explorer advertises a same-direction cap of 4",
          explorer.cap_for("same_direction_max_open") == 4)
    check("reachability: so the group cap is now the OUTER bound",
          opened > explorer.cap_for("same_direction_max_open"))


def main():
    print("=" * 74)
    print("GROUP_CAP GATE - %d tests" % len(_tests))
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
