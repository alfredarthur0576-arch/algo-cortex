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
    check("approved: daily loss cap is 4.0%", config.MAX_DAILY_LOSS_PERCENT == 4.0)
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


@test
def test_a_dead_sessions_entry_is_historical_and_does_not_block():
    """
    The whole point of the change.

    An ENTRY with no EXIT in a session that died a day ago is a fact
    about the past. It must stay on the books - visible, with no exit
    price and no profit asserted - and it must NOT block the live
    engine forever. A hard block you cannot clear trains you to
    ignore hard blocks.
    """
    import json
    import tempfile
    from paper import state_audit as sa

    # "now" must be AFTER the entry, or the session reads as alive.
    # 1789000000 is 2026-09-11 and the entry is 2026-10-12.
    now = 1792000000.0
    old = "2026-10-12T16:05:34.559612+00:00"

    with tempfile.TemporaryDirectory() as tmp:
        t, s, a = (sa_dir(tmp, n) for n in ("t.jsonl", "s.json", "p.json"))

        with open(t, "w", encoding="utf-8") as h:
            h.write(json.dumps({
                "at": old, "ticket": 1000002, "event": "ENTRY",
                "direction": "SELL", "lots": 0.14,
                "entry_price": 4165.591, "stop_loss": 4168.97,
                "take_profit": 4160.522}) + "\n")

        with open(s, "w", encoding="utf-8") as h:
            json.dump({"saved_at": now - 90000, "open": []}, h)
        with open(a, "w", encoding="utf-8") as h:
            json.dump({"balance": 10172.79, "open_positions": []}, h)

        r = sa.audit(t, s, a, now=now)

        check("dead session: trading is ALLOWED",
              r["may_trade"] is True, str(r["blocking"]))
        check("dead session: current exposure was verified",
              r["current_exposure_verified"] is True)
        check("dead session: the session is reported as not alive",
              r["session_alive"] is False)
        check("dead session: it is classified HISTORICAL, not open",
              r["historical_tickets"] == [1000002]
              and r["open_tickets"] == [],
              str(r["historical_tickets"]))

        row = r["detail"]["historical"][0]
        check("dead session: NO exit price is asserted",
              row["exit_price"] is None, str(row["exit_price"]))
        check("dead session: NO profit is asserted",
              row["profit"] is None, str(row["profit"]))
        check("dead session: it stays VISIBLE with its real details",
              row["lots"] == 0.14 and row["entry"] == 4165.591
              and row["stop_loss"] == 4168.97,
              str(row))
        check("dead session: and it carries an explicit note",
              "no process owns it" in row["note"].lower(), row["note"])


@test
def test_a_live_sessions_unresolved_entry_still_blocks():
    """
    The other half. A session still writing events owns its exposure,
    and an unclosed entry there is somebody's money at risk.
    """
    import json
    import tempfile
    from paper import state_audit as sa

    # Derive "now" from the fixture's own clock, or the two drift apart and
    # a session that is supposed to be alive reads as dead.
    from datetime import datetime as _dt
    now = _dt.fromisoformat("2026-10-14T10:00:00+00:00").timestamp() + 10
    fresh = "2026-10-14T09:59:50+00:00"     # ten seconds before now

    with tempfile.TemporaryDirectory() as tmp:
        t, s, a = (sa_dir(tmp, n) for n in ("t.jsonl", "s.json", "p.json"))

        with open(t, "w", encoding="utf-8") as h:
            h.write(json.dumps({
                "at": "2026-10-14T09:59:00+00:00", "ticket": 2000001,
                "event": "ENTRY", "direction": "BUY", "lots": 0.05,
                "entry_price": 4150.0}) + "\n")
            h.write(json.dumps({
                "at": fresh, "ticket": None,
                "event": "TICK", "price": 4151.0}) + "\n")

        with open(s, "w", encoding="utf-8") as h:
            json.dump({"saved_at": now - 5, "open": []}, h)
        with open(a, "w", encoding="utf-8") as h:
            json.dump({"balance": 10172.79, "open_positions": []}, h)

        r = sa.audit(t, s, a, now=now)

        check("live session: trading is BLOCKED",
              r["may_trade"] is False, str(r["may_trade"]))
        check("live session: it is classified UNRESOLVED",
              r["open_tickets"] == [2000001], str(r["open_tickets"]))
        check("live session: the block explains itself",
              "still live" in r["summary"].lower()
              or "no exit" in r["summary"].lower(),
              r["summary"][:100])


@test
def test_an_unreadable_current_account_blocks_with_a_precise_reason():
    """
    Requirement: if current exposure or risk cannot be established,
    block - and say precisely what could not be established.
    """
    import tempfile
    from paper import state_audit as sa

    with tempfile.TemporaryDirectory() as tmp:
        t = sa_dir(tmp, "t.jsonl")
        bad = sa_dir(tmp, "corrupt.json")
        missing = sa_dir(tmp, "gone.json")

        with open(t, "w", encoding="utf-8") as h:
            h.write("")
        with open(bad, "w", encoding="utf-8") as h:
            h.write("{not json")

        r = sa.audit(t, missing, bad, now=1789000000.0)
        check("unreadable account: trading is BLOCKED",
              r["may_trade"] is False)
        check("unreadable account: it names the account",
              "account" in r["summary"].lower(), r["summary"][:90])

        r2 = sa.audit(t, missing, missing, now=1789000000.0)
        check("absent account: trading is BLOCKED",
              r2["may_trade"] is False)
        check("absent account: it says the file is absent",
              "absent" in r2["summary"].lower()
              or "cannot be established" in r2["summary"].lower(),
              r2["summary"][:90])


@test
def test_a_closed_position_is_verified_not_unresolved():
    import json
    import tempfile
    from paper import state_audit as sa

    with tempfile.TemporaryDirectory() as tmp:
        t, s, a = (sa_dir(tmp, n) for n in ("t.jsonl", "s.json", "p.json"))
        with open(t, "w", encoding="utf-8") as h:
            h.write(json.dumps({"at": "2026-10-14T00:00:00+00:00",
                                "ticket": 1, "event": "ENTRY"}) + "\n")
            h.write(json.dumps({"at": "2026-10-14T01:00:00+00:00",
                                "ticket": 1, "event": "EXIT",
                                "profit": 12.5}) + "\n")
        with open(s, "w", encoding="utf-8") as h:
            json.dump({"saved_at": 1789000000.0, "open": []}, h)
        with open(a, "w", encoding="utf-8") as h:
            json.dump({"balance": 10172.79, "open_positions": []}, h)

        r = sa.audit(t, s, a, now=1789000000.0)
        row = r["detail"]["positions"][0]
        check("closed: it is classified CLOSED", row["state"] == "CLOSED",
              row["state"])
        check("closed: and does not block", r["may_trade"] is True)


def sa_dir(root, name):
    import os
    return os.path.join(root, name)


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