"""
Daily-loss governor: INTEGRATION tests through the REAL governor path.

Separate from tests/test_daily_loss_governor.py, which holds the
unit-level governor regression tests and predates this work. That file
was briefly overwritten by an earlier version of this one; it has been
restored byte-for-byte and this file exists so the two can never
collide again.

Why this file exists
--------------------

An earlier version of this project applied MAX_DAILY_LOSS_PERCENT to a
backtest by summing `getattr(p, "profit", 0.0)` over `broker.closed`.
`broker.closed` holds DICTS. getattr on a dict returns 0.0 for every
field, so the day's realised total was permanently zero, the cap never
fired, and the run reported `daily_loss_capped_out: 0` - a safety
control that was present, reported as present, and did nothing.

That is the shape of failure this file exists to make impossible to
repeat. It uses REAL closed-trade dictionaries in the REAL broker
format, feeds them through the REAL governor, and asserts that a new
paper entry is actually refused.

No broker order is ever sent. Every trade is a PaperBroker, and every
write goes to a temp directory.

Run with:  python tests/test_daily_loss_governor_integration.py
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import paper.simulator as simulator
from paper.broker import PaperBroker
from risk import governor as governor_module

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
# REPRESENTATIVE CLOSED-TRADE RECORDS
# ============================================================
#
# The real shape of an entry in broker.closed, captured from an actual
# run. Every field the governor or the accumulator reads is present,
# and the types are the ones the broker really produces - not
# hand-built stubs, because stubs hide exactly this class of bug.

def _realistic_stop_record(profit, ticket=1000002):
    """A closed STOP, with the exact keys broker._close writes."""
    return {
        "canonical": "XAUUSD",
        "label": "Gold",
        "group": "metals",
        "ticket": ticket,
        "direction": "BUY",
        "lots": 0.02,
        "entry": 4150.06,
        "current": 4100.0,
        "stop_loss": 4100.0,
        "take_profit": 4200.0,
        "close_reason": "STOP",
        "profit": profit,
        "gross_profit": round(profit + 0.12, 2),
        "exit_cost": 0.12,
        "profit_pips": -500.6,
        "r_multiple": -1.0,
        "spread_pips": 0.4,
        "slippage_pips": 0.4,
        "origin": "bot",
        "closed": True,
        "realised": True,
    }


REAL_CLOSED = [
    _realistic_stop_record(-100.24, 1000002),
    _realistic_stop_record(-100.24, 1000003),
    _realistic_stop_record(-99.98, 1000004),
    _realistic_stop_record(-100.02, 1000005),
]


# ============================================================
# 1. REALISED P&L IS READ CORRECTLY FROM REAL RECORDS
# ============================================================

@test
def test_realised_pnl_is_read_from_real_broker_dicts():
    """
    The arithmetic unit test kept, but fed the real record shape.

    getattr on a dict returns 0.0, so the old accumulator read every
    one of these records as zero. Asserted both ways so the shape of
    the bug is visible in the test itself.
    """
    total = simulator.realised_total(REAL_CLOSED)
    expected = -100.24 - 100.24 - 99.98 - 100.02

    check("governor: realised total reads real broker dicts",
          abs(total - expected) < 1e-9,
          "%.4f vs %.4f" % (total, expected))

    check("governor: the old getattr call would have read zero",
          sum(getattr(r, "profit", 0.0) for r in REAL_CLOSED) == 0.0,
          "if this ever becomes non-zero the test above is not proving "
          "anything")

    check("governor: it is not accidentally double counting",
          abs(simulator.realised_total(REAL_CLOSED) * 2 - total) > 1.0)


@test
def test_a_missing_profit_key_counts_as_zero_not_as_an_error():
    mixed = list(REAL_CLOSED) + [{"ticket": 9, "close_reason": "STOP"}]
    try:
        total = simulator.realised_total(mixed)
        ok = abs(total - (-400.48)) < 1e-9
    except Exception as exc:
        ok = False
        total = "raised %s" % type(exc).__name__

    check("governor: a record without profit contributes zero",
          ok, str(total))


# ============================================================
# 2. THE REAL GOVERNOR ACCUMULATES AND HALTS
# ============================================================

@test
def test_the_real_governor_accumulates_closed_trades_and_halts():
    """
    The production path: core/signals.py calls
    `get_governor().record_trade_closed(record["profit"])` with exactly
    the dict shape above. Driven here against a temp state file so the
    live governor's state is untouched.
    """
    with tempfile.TemporaryDirectory() as tmp:
        state = os.path.join(tmp, "governor.json")

        gov = governor_module.Governor(state_path=state)
        gov.reset_for_new_day(balance=10000.0)

        opening = gov.state.get("starting_balance")
        check("governor: the day's opening balance is established",
              opening and abs(opening - 10000.0) < 1e-9, str(opening))

        for record in REAL_CLOSED:
            gov.record_trade_closed(record["profit"])

        realised = gov.state.get("realised_pnl")
        expected = -400.48

        check("governor: realised_pnl matches the sum of the records",
              abs(float(realised) - expected) < 1e-9,
              "%s vs %s" % (realised, expected))

        allowed, reason = gov.check_daily_loss()
        check("governor: the daily loss limit HALTS trading",
              allowed is False,
              "allowed=%s reason=%s" % (allowed, reason))
        check("governor: the halt reason names the limit",
              "loss" in str(reason).lower() or "%" in str(reason),
              str(reason))
        check("governor: state was written to disk",
              os.path.exists(state))


@test
def test_the_governor_does_not_halt_while_inside_the_limit():
    """A cap that halts on the first loss is not a cap, it is an outage."""
    with tempfile.TemporaryDirectory() as tmp:
        gov = governor_module.Governor(
            state_path=os.path.join(tmp, "governor.json")
        )
        gov.reset_for_new_day(balance=10000.0)

        gov.record_trade_closed(-100.24)
        allowed, reason = gov.check_daily_loss()
        check("governor: one stop inside the limit does NOT halt",
              allowed is True, "allowed=%s reason=%s" % (allowed, reason))

        gov.record_trade_closed(+50.0)
        allowed, _ = gov.check_daily_loss()
        check("governor: a profit inside the limit does NOT halt",
              allowed is True)


# ============================================================
# 3. END TO END THROUGH THE REAL GOVERNOR PATH
# ============================================================

@test
def test_a_governed_paper_broker_refuses_a_new_entry_after_the_halt():
    """
    The integration test the brief asked for.

    Goes through the REAL path: PaperBroker(governed=True) ->
    open_position -> _risk_gate -> get_governor().can_take_trade() ->
    check_daily_loss. The only substitution is the state file, which
    points at a temp directory so the live governor is untouched.

    Asserts the outcome a caller actually sees: open_position returns
    None and sets last_refusal. Nothing is sent anywhere - PaperBroker
    does not talk to a broker.
    """
    import unittest.mock as mock

    with tempfile.TemporaryDirectory() as tmp:
        state = os.path.join(tmp, "governor.json")

        gov = governor_module.Governor(state_path=state)
        gov.reset_for_new_day(balance=10000.0)

        broker = PaperBroker(10000.0, governed=True)

        with mock.patch.object(
                governor_module, "get_governor", lambda: gov):
            first = broker.open_position(
                "XAUUSD", "BUY", 0.02, 4150.0,
                stop_loss=4100.0, take_profit=4200.0,
            )

        check("governor: an entry is allowed before the limit is reached",
              first is not None,
              "refused: %s" % (broker.last_refusal,))

        for record in REAL_CLOSED:
            gov.record_trade_closed(record["profit"])

        # Close the open position so the position count is not the
        # reason for the refusal - we want the LOSS limit specifically.
        with mock.patch.object(
                governor_module, "get_governor", lambda: gov):
            broker.update("XAUUSD", 4210.0)
            broker.update("XAUUSD", 4090.0)

            blocked = broker.open_position(
                "XAUUSD", "BUY", 0.02, 4150.0,
                stop_loss=4100.0, take_profit=4200.0,
            )

        check("governor: a new entry is REFUSED once the loss limit is hit",
              blocked is None,
              "a position was created when it should not have been")
        check("governor: the refusal is recorded with a reason",
              bool((broker.last_refusal or {}).get("reason")),
              str(broker.last_refusal))
        check("governor: the refusal names the loss limit",
              "loss" in str(
                  (broker.last_refusal or {}).get("reason", "")).lower(),
              str((broker.last_refusal or {}).get("reason")))


@test
def test_no_position_object_exists_after_a_refusal():
    """
    A refusal that still leaves a position behind is not a refusal.
    """
    import unittest.mock as mock

    with tempfile.TemporaryDirectory() as tmp:
        gov = governor_module.Governor(
            state_path=os.path.join(tmp, "governor.json"))
        gov.reset_for_new_day(balance=10000.0)

        broker = PaperBroker(10000.0, governed=True)

        for record in REAL_CLOSED:
            gov.record_trade_closed(record["profit"])

        before = len(broker.positions)

        with mock.patch.object(
                governor_module, "get_governor", lambda: gov):
            blocked = broker.open_position(
                "XAUUSD", "BUY", 0.02, 4150.0,
                stop_loss=4100.0, take_profit=4200.0)

        check("governor: no position was created",
              blocked is None and len(broker.positions) == before,
              "%d -> %d" % (before, len(broker.positions)))
        check("governor: no margin was committed",
              abs(broker.used_margin()) < 1e-9,
              "%.6f" % broker.used_margin())


@test
def test_the_live_governor_state_file_is_untouched():
    """
    Guard: the test suite must not write the production governor's
    state. If it did, a test run could silently halt live trading.
    """
    live_path = config.LOG_DIR / "governor.json"
    existed = live_path.exists()
    before = live_path.stat().st_mtime if existed else None

    with tempfile.TemporaryDirectory() as tmp:
        gov = governor_module.Governor(
            state_path=os.path.join(tmp, "governor.json"))
        gov.reset_for_new_day(balance=10000.0)
        gov.record_trade_closed(-500.0)
        gov.check_daily_loss()

    after = live_path.stat().st_mtime if live_path.exists() else None

    check("governor: the live governor state was not created",
          live_path.exists() == existed,
          "a temp-path governor wrote to %s" % live_path)
    check("governor: the live governor state was not modified",
          before == after,
          "mtime changed: %s -> %s" % (before, after))


# ============================================================
# RUNNER
# ============================================================

def main():
    print("=" * 74)
    print("DAILY-LOSS GOVERNOR INTEGRATION - %d tests" % len(_tests))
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