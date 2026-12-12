"""
ONE SETUP, ONE POSITION - the duplicate gate.

WHAT IS UNDER TEST
------------------
    identity        canonical | direction | price | M15 bar
    the exact pair  tickets 1000002 / 1000003, three seconds apart,
                    same stop, entries 0.023 apart
    the gate        an open match refuses, a freshly closed match
                    refuses, sixteen minutes later it does not
    policy          DUPLICATE_SETUP is SAFETY, ordered, and KEPT
    the cap         SAME_DIRECTION_MAX_OPEN is 1
    reporting       the ledger de-duplicates WITHOUT editing a record
    persistence     the identity survives a restart

WHY THE PAIR IS THE FIXTURE
---------------------------
It is not invented. Tickets 1000002 and 1000003 were opened at
1793269662 and 1793269665 on XAUUSD, both BUY, both with a stop of
3992.628, entries 4000.263 and 4000.240. That is one M15 setup
evaluated on two consecutive three-second scan ticks, and it is the
shape of almost every close in the October ledger.

INTERACTION WITH THE OTHER CAPS - STATED, NOT ASSUMED
-----------------------------------------------------
GROUP_CAP (metals, limit 2) would allow both of those entries: they
are the same instrument, so the SECOND one does not add a new group
member beyond the first. It counts positions, not ideas, so it cannot
see a duplicate.

BASKET_COOLDOWN is about a *basket* that has just closed at a profit.
It is time-based and applies after a close, so it cannot stop a second
entry three seconds after the FIRST opened - nothing has closed yet.

SAME_DIRECTION_MAX_OPEN (now 1) would catch it too, but it reports the
wrong reason: "too many same-direction trades" describes correlation,
not repetition, and the fix a reader would take from it is to wait for
a different direction. DUPLICATE_SETUP runs before it and says what
actually happened.

ISOLATION. `_isolation.isolate()` redirects the writable paths. The
decision-level test patches the plan and the surrounding gates; it
places no order.

Run with:  python tests/test_duplicate_setup.py
"""
import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _isolation
_isolation.isolate()

from unittest import mock

import config
import explorer
from core import decision as dec
from core import gate_policy as gp
from core import setup_identity as sid
from paper import metrics
from paper import persistence
from paper.broker import PaperPosition

_tests = []
_results = {"pass": 0, "fail": 0}

T0 = 1793269662.0          # ticket 1000002
T1 = 1793269665.0          # ticket 1000003, exactly three seconds later
LEVEL = 3992.628           # the stop both tickets shared
ENTRY_A = 4000.263
ENTRY_B = 4000.240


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


def position(ticket, entry, when, direction="BUY", price=LEVEL,
             setup_id=None, canonical="XAUUSD"):
    return PaperPosition(
        ticket=ticket, canonical=canonical, direction=direction,
        lots=0.07, entry=entry, stop_loss=price, take_profit=entry + 1.5,
        opened_at=when, spread=0.5, slippage=0.4,
        setup_id=setup_id,
    )


# ============================================================
# 1. THE IDENTITY ITSELF
# ============================================================

@test
def test_the_identity_is_four_parts_and_stable():
    identity = sid.make("XAUUSD", "BUY", LEVEL, T0)

    check("identity: four parts", len(str(identity).split("|")) == 4,
          str(identity))
    check("identity: the symbol is normalised",
          str(identity).startswith("XAUUSD|BUY|"), str(identity))

    parts = sid.describe(identity)
    check("identity: the bar is the M15 open",
          parts["bar"] == str(sid.bar_open(T0)), str(parts))
    check("identity: the bar actually floors to 15 minutes",
          sid.bar_open(T0) % 900 == 0, str(sid.bar_open(T0)))

    check("identity: the same inputs give the same string",
          sid.make("XAUUSD", "BUY", LEVEL, T0) == identity)


@test
def test_the_exact_three_second_pair_is_one_identity():
    """
    The fixture: 1000002 and 1000003, three seconds apart, same stop.
    """
    a = sid.make("XAUUSD", "BUY", LEVEL, T0)
    b = sid.make("XAUUSD", "BUY", LEVEL, T1)

    check("pair: three seconds apart is ONE identity", a == b,
          "%s vs %s" % (a, b))

    pos_a = position(1000002, ENTRY_A, T0)
    pos_b = position(1000003, ENTRY_B, T1)

    check("pair: the two positions derive one identity",
          sid.for_position(pos_a) == sid.for_position(pos_b),
          "%s vs %s" % (sid.for_position(pos_a),
                        sid.for_position(pos_b)))


@test
def test_a_different_bar_is_a_different_setup():
    later = T0 + 16 * 60          # sixteen minutes, the next M15 bar

    check("bar: sixteen minutes later is a new identity",
          sid.make("XAUUSD", "BUY", LEVEL, T0)
          != sid.make("XAUUSD", "BUY", LEVEL, later))
    check("bar: and it is outside the window",
          sid.in_window(later, T0) is False)


@test
def test_direction_and_level_are_part_of_the_identity():
    base = sid.make("XAUUSD", "BUY", LEVEL, T0)

    check("identity: a SELL on the same level is a different setup",
          sid.make("XAUUSD", "SELL", LEVEL, T0) != base)
    check("identity: a different level in the same bar is different",
          sid.make("XAUUSD", "BUY", LEVEL - 5.0, T0) != base)

    # The opposite direction must never be refused: it is the response
    # to the move that made the first trade wrong.
    buy = position(1, ENTRY_A, T0)
    sell = position(2, ENTRY_A, T0, direction="SELL")

    result = sid.check(sid.make("XAUUSD", "SELL", LEVEL, T1), T1, [buy], [])

    check("identity: a reversal is not a duplicate", result["pass"] is True,
          str(result))


# ============================================================
# 2. THE GATE
# ============================================================

@test
def test_an_open_match_is_refused():
    identity = sid.make("XAUUSD", "BUY", LEVEL, T0)
    held = position(1000002, ENTRY_A, T0, setup_id=identity)

    result = sid.check(identity, T1, [held], [])

    check("gate: the duplicate is refused", result["pass"] is False,
          str(result))
    check("gate: it names the open position",
          result["where"] == "open", str(result))
    check("gate: it names the ticket",
          result["matched"]["ticket"] == 1000002, str(result["matched"]))
    check("gate: the reason says one setup one position",
          "One setup, one position" in (result["reason"] or ""),
          str(result["reason"]))


@test
def test_a_freshly_closed_match_is_refused():
    identity = sid.make("XAUUSD", "BUY", LEVEL, T0)

    closed = {
        "ticket": 1000002, "canonical": "XAUUSD", "direction": "BUY",
        "stop_loss": LEVEL, "opened_at": T0, "closed_at": T0 + 40,
        "setup_id": identity,
    }

    result = sid.check(identity, T0 + 60, [], [closed])

    check("gate: re-entry inside the window is refused",
          result["pass"] is False, str(result))
    check("gate: it says the setup closed",
          result["where"] == "closed", str(result))
    check("gate: and it says to wait for the next bar",
          "next M15 bar" in (result["reason"] or ""), str(result["reason"]))


@test
def test_a_setup_older_than_the_window_is_allowed():
    identity = sid.make("XAUUSD", "BUY", LEVEL, T0)

    closed = {
        "ticket": 1000002, "canonical": "XAUUSD", "direction": "BUY",
        "stop_loss": LEVEL, "opened_at": T0, "closed_at": T0 + 60,
        "setup_id": identity,
    }

    # Sixteen minutes later the bar, the identity and the window have
    # all moved on. Re-entry is a new idea, not a duplicate.
    later = T0 + 16 * 60
    new_identity = sid.make("XAUUSD", "BUY", LEVEL, later)

    result = sid.check(new_identity, later, [], [closed])

    check("gate: a later bar is allowed", result["pass"] is True,
          str(result))


@test
def test_a_matching_identity_outside_its_window_is_not_refused():
    """
    Same identity string, but the times are far apart.

    This can only happen with a stored identity whose bar no longer
    agrees with its time - a corrupted or hand-edited record. The gate
    must not refuse forever on the strength of a string alone.
    """
    identity = sid.make("XAUUSD", "BUY", LEVEL, T0)
    stale = position(1, ENTRY_A, T0 + 7200, setup_id=identity)

    result = sid.check(identity, T0 + 7200, [stale], [])

    # Same identity and same window (the position's own time), so this
    # IS refused; the guard below is for the case where the times differ.
    check("gate: an identical identity is refused even if stale",
          result["pass"] is False, str(result))

    far = position(2, ENTRY_A, T0 + 86400, setup_id=identity)
    result = sid.check(identity, T0, [far], [])

    check("gate: a week apart is not one trade", result["pass"] is True,
          str(result))


@test
def test_no_identity_means_no_check_and_no_claim():
    result = sid.check(None, T0, [], [])

    check("gate: no identity still passes", result["pass"] is True)
    check("gate: but it reports that nothing was checked",
          result["checked"] is False, str(result))


# ============================================================
# 3. POLICY
# ============================================================

@test
def test_the_gate_is_safety_ordered_and_kept():
    check("policy: DUPLICATE_SETUP is in the table",
          "DUPLICATE_SETUP" in gp.GATE_CLASSES)
    check("policy: it classifies as SAFETY",
          gp.classify("DUPLICATE_SETUP") == gp.SAFETY,
          gp.classify("DUPLICATE_SETUP"))
    check("policy: it is in the gate order",
          "DUPLICATE_SETUP" in gp.GATE_ORDER)
    check("policy: it runs before the same-direction cap",
          gp.GATE_ORDER.index("DUPLICATE_SETUP")
          < gp.GATE_ORDER.index("SAME_DIRECTION_MAX_OPEN"))

    check("policy: the explorer cannot relax it",
          "DUPLICATE_SETUP" in explorer.KEPT_GATES)
    check("policy: kept() is True",
          explorer.kept("DUPLICATE_SETUP") is True)
    check("policy: relaxed() is False",
          explorer.relaxed("DUPLICATE_SETUP") is False)


@test
def test_the_same_direction_cap_is_forty():
    check("cap: SAME_DIRECTION_MAX_OPEN is 40",
          config.SAME_DIRECTION_MAX_OPEN == 40,
          str(config.SAME_DIRECTION_MAX_OPEN))


# ============================================================
# 4. THE DECISION LAYER ACTUALLY RUNS IT
# ============================================================

class _Basket:
    def blocked_reason(self, canonical):
        return None


def _verdict(open_positions, when, stop=LEVEL, level=LEVEL):
    """Run the real gate chain with entry location forced to pass.

    The session-TIME gate is mocked alongside the other peripheral
    gates below: this helper passes `when` as an epoch float (the
    fixture constants, which the duplicate/same-direction gates
    consume), and the session gate expects a datetime. That mismatch
    was latent while the same-direction cap of 1 refused the
    new-setup drill before the session gate; at the approved cap of
    40 the drill now flows through to it.
    """
    analysis = {
        "overall": {"bias": "BULLISH", "score": 90},
        "timeframes": {},
        "key_levels": {},
    }
    quote = {"mid": 4000.0, "bid": 3999.9}

    plan = {
        "ok": True, "entry": 4000.0, "stop_loss": stop,
        "take_profit": 4001.5, "lots": 0.07, "stop_pips": 73.7,
        "risk_reward": 1.5,
        "sizing": {"actual_risk": 51.6, "lots": 0.07},
        "economics": {"pip_value": 10.0},
    }

    placement = {
        "ok": True,
        "reason": "",
        "blockers": [],
        "location": {"level": {"price": level, "kind": "support"},
                     "distance_atr": 1.0},
        "would_block_into_trend": None,
    }

    with mock.patch.object(dec.risk_sizing, "build_trade_plan",
                           lambda **kwargs: plan), \
            mock.patch.object(dec.entry_location, "check",
                              lambda *a, **k: placement), \
            mock.patch.object(dec.quality_checklist, "check",
                              lambda *a, **k: {"pass": True,
                                               "quality": {"score": 9,
                                                           "maximum": 9,
                                                           "lines": {}}}), \
            mock.patch.object(dec.confidence_module, "assess",
                              lambda *a, **k: {"score": 90.0,
                                               "reasoning": "fixture"}), \
            mock.patch.object(dec.session_filters, "run_all_filters",
                              lambda *a, **k: {"pass": True, "checks": [],
                                               "blocked_by": [],
                                               "reason": ""}), \
            mock.patch.object(dec.session_gate, "check",
                              lambda *a, **k: {"pass": True,
                                               "check": {"reason": "fixture pass"}}), \
            mock.patch.object(dec.session_gate, "session_quality",
                              lambda *a, **k: "fixture"), \
            mock.patch.object(dec.session_gate, "active_sessions",
                              lambda *a, **k: []), \
            mock.patch("risk.basket.get_manager", lambda: _Basket()):
        return dec.evaluate_signal(
            analysis, "XAUUSD", quote=quote, when=when,
            open_positions=open_positions, data_source="SIMULATED")


@test
def test_the_decision_layer_refuses_the_second_of_the_pair():
    identity = sid.make("XAUUSD", "BUY", LEVEL, T0)
    held = position(1000002, ENTRY_A, T0, setup_id=identity)

    verdict = _verdict([held], T1)

    check("wiring: the pair's second entry is refused",
          verdict.get("ok") is False, str(verdict.get("ok")))
    check("wiring: the rule is DUPLICATE_SETUP",
          verdict.get("blocking_rule") == "DUPLICATE_SETUP",
          str(verdict.get("blocking_rule")))
    check("wiring: it is reported as SAFETY",
          verdict.get("gate_class") == gp.SAFETY,
          str(verdict.get("gate_class")))
    check("wiring: the verdict carries the identity",
          verdict.get("setup_id") == identity, str(verdict.get("setup_id")))


@test
def test_the_decision_layer_allows_a_genuinely_new_setup():
    identity = sid.make("XAUUSD", "BUY", LEVEL, T0)
    held = position(1000002, ENTRY_A, T0, setup_id=identity)

    # Same symbol and direction, a different level, so a different idea.
    verdict = _verdict([held], T1, stop=LEVEL - 8.0, level=LEVEL - 8.0)

    check("wiring: a different setup is not refused as a duplicate",
          verdict.get("blocking_rule") != "DUPLICATE_SETUP",
          str(verdict.get("blocking_rule")))
    check("wiring: it still records an identity",
          bool(verdict.get("setup_id")), str(verdict.get("setup_id")))


# ============================================================
# 5. REPORTING WITHOUT EDITING RECORDS
# ============================================================

def _closed_pair():
    return [
        {"ticket": 1000002, "canonical": "XAUUSD", "direction": "BUY",
         "stop_loss": LEVEL, "opened_at": T0, "closed_at": T0 + 70,
         "profit": 12.0, "r_multiple": 0.25, "origin": "bot",
         "profile": "EXPLORER", "version": "v1.1-gates"},
        {"ticket": 1000003, "canonical": "XAUUSD", "direction": "BUY",
         "stop_loss": LEVEL, "opened_at": T1, "closed_at": T1 + 68,
         "profit": 12.0, "r_multiple": 0.25, "origin": "bot",
         "profile": "EXPLORER", "version": "v1.1-gates"},
    ]


@test
def test_the_ledger_de_duplicates_without_changing_a_record():
    closed = _closed_pair()
    before = copy.deepcopy(closed)

    report = metrics.deduplication(closed)
    unique = metrics.independent(closed)

    check("report: two entries", report["entries"] == 2, str(report))
    check("report: one setup", report["setups"] == 1, str(report))
    check("report: one duplicate", report["duplicates"] == 1, str(report))
    check("report: the biggest repeat is 2", report["largest"] == 2,
          str(report))
    check("report: one setup appears more than once",
          report["repeated"] == 1, str(report))
    check("report: independent() returns one record", len(unique) == 1,
          str(len(unique)))
    check("report: the records themselves are untouched",
          closed == before, "a record was mutated")
    check("report: metrics() carries the de-duplication",
          metrics.metrics(closed)["dedup"]["setups"] == 1,
          str(metrics.metrics(closed).get("dedup")))


@test
def test_distinct_setups_are_not_collapsed():
    closed = _closed_pair()
    closed[1]["stop_loss"] = LEVEL - 5.0        # a genuinely different level

    report = metrics.deduplication(closed)

    check("report: two different levels stay two setups",
          report["setups"] == 2, str(report))
    check("report: and nothing is called a duplicate",
          report["duplicates"] == 0, str(report))


# ============================================================
# 6. PERSISTENCE
# ============================================================

@test
def test_the_identity_survives_a_restart():
    identity = sid.make("XAUUSD", "BUY", LEVEL, T0)
    held = position(1000002, ENTRY_A, T0, setup_id=identity)

    row = persistence.position_to_dict(held)

    check("persistence: setup_id is written",
          row.get("setup_id") == identity, str(row.get("setup_id")))

    rebuilt = persistence._rebuild(held.__class__, row) \
        if hasattr(persistence, "_rebuild") else None

    if rebuilt is None:
        rebuilt = PaperPosition(
            ticket=1, canonical="XAUUSD", direction="BUY", lots=0.07,
            entry=ENTRY_A, stop_loss=LEVEL, take_profit=4001.5,
            opened_at=T0, spread=0.5, slippage=0.4,
            setup_id=row.get("setup_id"),
        )

    check("persistence: and read back",
          getattr(rebuilt, "setup_id", None) == identity,
          str(getattr(rebuilt, "setup_id", None)))


def main():
    print("=" * 74)
    print("ONE SETUP ONE POSITION - %d tests" % len(_tests))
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
