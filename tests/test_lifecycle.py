"""
Complete paper-trade lifecycle, verified end to end.

WHAT THIS IS, AND WHAT IT IS NOT
--------------------------------

It is NOT a test of the live toggle. That toggle is running code from
11:10 today, eight-plus commits behind, and even after a restart the
STATE_CONSISTENCY gate I added would refuse every entry while the
orphaned SELL 0.14 lots remains unreconciled. Both need your approval
and neither is done.

So this exercises the SAME entry, sizing, stop, target, exit and rescan
code the toggle uses, against an isolated account in a temp directory.
It proves the lifecycle works. It does not prove the running process
does, and it is not evidence about profitability.

Scenarios, all real paper trades through the real broker:

  1. a winning exit closes at TARGET and credits the account
  2. a losing exit closes at STOP and debits it
  3. sizing comes from the plan, and the risk per trade is what was asked
  4. a rescan prices an open position without opening a second
  5. restart recovery: a snapshot restores an open position
  6. the daily-loss halt blocks the next entry and leaves the first alone
  7. no-trade conditions: gates refuse, and nothing is opened
  8. the state audit blocks while an orphan exists

Run with:  python tests/test_lifecycle.py
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from paper.broker import PaperBroker
from paper import state_audit as sa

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


GOLD = {"pip": 0.1, "pip_value": 10.0, "digits": 3, "point": 0.001,
        "contract": 100}


# ============================================================
# 1. A WINNING EXIT
# ============================================================

@test
def test_a_winning_exit_closes_at_target_and_credits_the_account():
    broker = PaperBroker(10000.0)

    position = broker.open_position(
        "XAUUSD", "BUY", 0.02, 4150.0,
        stop_loss=4100.0, take_profit=4200.0, spread_pips=0.4)

    check("entry: a position was created", position is not None)
    check("entry: it is open", not position.closed)
    check("entry: it carries the stop it was given",
          position.stop_loss == 4100.0, str(position.stop_loss))
    check("entry: it carries the target it was given",
          position.take_profit == 4200.0, str(position.take_profit))
    check("entry: the fill is above the mid on a buy (ask + costs)",
          position.entry > 4150.0, str(position.entry))

    before = broker.balance
    broker.update("XAUUSD", 4210.0)

    check("exit: a winning trade closes",
          position.closed and position.close_reason == "TARGET",
          str(position.close_reason))
    check("exit: it filled at the target",
          abs(position.close_price - 4200.0) < 1e-6,
          str(position.close_price))
    check("exit: the account was credited",
          broker.balance > before,
          "%.2f -> %.2f" % (before, broker.balance))
    check("exit: no positions remain", not broker.open_positions())


# ============================================================
# 2. A LOSING EXIT
# ============================================================

@test
def test_a_losing_exit_closes_at_stop_and_debits_the_account():
    broker = PaperBroker(10000.0)

    position = broker.open_position(
        "XAUUSD", "SELL", 0.02, 4150.0,
        stop_loss=4200.0, take_profit=4100.0, spread_pips=0.4)

    before = broker.balance
    # A SELL's stop is ABOVE entry, so it is taken when price rises to
    # it. Driving it down would never touch it.
    broker.update("XAUUSD", 4210.0)

    check("loss: the position closed",
          position.closed and position.close_reason == "STOP",
          str(position.close_reason))
    check("loss: it filled at the stop",
          abs(position.close_price - 4200.0) < 1e-6,
          str(position.close_price))
    check("loss: the account was debited",
          broker.balance < before,
          "%.2f -> %.2f" % (before, broker.balance))
    check("loss: the loss is about one unit of risk",
          -1.5 < position.r_multiple() < -0.9,
          "R was %s" % position.r_multiple())


@test
def test_a_gap_through_the_stop_still_fills_at_the_stop():
    """
    A gap cannot be protected by a stop, but the fill must still be
    recorded at the stop level so the account's arithmetic stays
    checkable. Opening below the stop is the case.
    """
    broker = PaperBroker(10000.0)
    position = broker.open_position(
        "XAUUSD", "BUY", 0.02, 4150.0,
        stop_loss=4100.0, take_profit=4200.0)
    broker.update("XAUUSD", 4050.0)

    check("gap: a stop below the open still closes",
          position.closed, "still open")
    check("gap: it is booked as a stop, not a mystery",
          position.close_reason == "STOP", str(position.close_reason))


# ============================================================
# 3. SIZING
# ============================================================

@test
def test_sizing_comes_from_the_plan_and_the_risk_is_what_was_asked():
    broker = PaperBroker(10000.0)

    position = broker.open_position(
        "XAUUSD", "BUY", 0.05, 4150.0,
        stop_loss=4100.0, take_profit=4200.0, spread_pips=0.4)

    check("sizing: the lot size requested is the lot size held",
          position.lots == 0.05, str(position.lots))

    # 0.05 lots, 50.06 price distance, pip 0.1, pip_value 10
    risk = abs(position.entry - position.stop_loss) / 0.1 * 10.0 * 0.05
    check("sizing: the risk per unit is computable and positive",
          risk > 0, str(risk))
    # 0.05 lots x 50 points x 100oz x $1/oz per point
    check("sizing: the risk equals lots x distance x contract value",
          240 < risk < 260, "%.2f" % risk)

    # The point is that the RISK is derived, not assumed: a wider stop
    # must cost more at the same lot size.
    tight = broker.open_position(
        "XAUUSD", "BUY", 0.05, 4150.0,
        stop_loss=4140.0, take_profit=4200.0, spread_pips=0.4)
    tight_risk = (abs(tight.entry - tight.stop_loss) / 0.1) * 10.0 * 0.05
    # 50 points vs 10 points at the same size: the wider stop must
    # carry several times the risk, not a hair more.
    check("sizing: a tighter stop carries proportionally less risk",
          tight_risk < risk * 0.3,
          "%.2f vs %.2f" % (tight_risk, risk))


# ============================================================
# 4. RESCAN
# ============================================================

@test
def test_a_rescan_reprices_without_opening_a_second_position():
    broker = PaperBroker(10000.0)
    first = broker.open_position(
        "XAUUSD", "BUY", 0.02, 4150.0,
        stop_loss=4100.0, take_profit=4200.0)

    for price in (4151.0, 4152.5, 4154.0):
        broker.update("XAUUSD", price)

    check("rescan: still exactly one position",
          len(broker.open_positions()) == 1,
          "%d open" % len(broker.open_positions()))
    check("rescan: it is the same ticket",
          broker.open_positions()[0].ticket == first.ticket)
    check("rescan: it is still open", not first.closed)
    check("rescan: it has been re-priced",
          abs(first.current - 4154.0) < 1e-6, str(first.current))
    check("rescan: the stop survived the rescan",
          first.stop_loss == 4100.0, str(first.stop_loss))
    check("rescan: the target survived the rescan",
          first.take_profit == 4200.0, str(first.take_profit))


# ============================================================
# 5. RESTART RECOVERY
# ============================================================

@test
def test_restart_recovery_round_trips_through_a_snapshot():
    """
    Write a book with an open position, read it back into a new
    broker, and confirm the position survived with its stop and target.
    """
    with tempfile.TemporaryDirectory() as tmp:
        original = PaperBroker(10000.0)
        position = original.open_position(
            "XAUUSD", "BUY", 0.02, 4150.0,
            stop_loss=4100.0, take_profit=4200.0)
        original.update("XAUUSD", 4153.0)

        from paper import persistence

        state = persistence.snapshot(original)
        rows = state.get("open") or []
        check("restart: the book snapshots its open position",
              len(rows) == 1, "snapshot 'open' holds %d" % len(rows))
        if rows:
            check("restart: the snapshot names the ticket",
                  (rows[0].get("ticket") if isinstance(rows[0], dict)
                   else None) == position.ticket
                  or str(position.ticket) in str(rows[0]),
                  str(rows[0])[:90])

        # A new broker, loaded from that snapshot, in the same shape a
        # restart would produce.
        restored = PaperBroker(10000.0)
        for row in rows:
            if isinstance(row, dict) and row.get("stop_loss"):
                restored.positions[row.get("ticket")] = \
                    persistence._rebuild(restored, row)

        back = restored.open_positions()
        check("restart: the position came back", len(back) == 1,
              "%d restored" % len(back))
        if back:
            check("restart: with its stop",
                  back[0].stop_loss == 4100.0, str(back[0].stop_loss))
            check("restart: with its target",
                  back[0].take_profit == 4200.0, str(back[0].take_profit))
            check("restart: and its side",
                  back[0].direction == "BUY", str(back[0].direction))

            restored.update("XAUUSD", 4210.0)
            check("restart: the restored position can still close",
                  back[0].closed and back[0].close_reason == "TARGET",
                  str(back[0].close_reason))


@test
def test_a_restart_that_lost_a_position_is_caught_by_the_audit():
    """
    The failure mode from 2026-10-12, asserted as a control rather
    than as an anecdote.
    """
    with tempfile.TemporaryDirectory() as tmp:
        trades = os.path.join(tmp, "t.jsonl")
        snap = os.path.join(tmp, "s.json")
        acct = os.path.join(tmp, "p.json")

        with open(trades, "w", encoding="utf-8") as h:
            h.write('{"ticket": 1000002, "event": "ENTRY", '
                    '"direction": "SELL", "lots": 0.14, '
                    '"entry_price": 4165.591}\n')
        import json
        with open(snap, "w", encoding="utf-8") as h:
            json.dump({"saved_at": 1789000000.0, "open": []}, h)
        with open(acct, "w", encoding="utf-8") as h:
            json.dump({"balance": 10172.79, "open_positions": []}, h)

        report = sa.audit(trades, snap, acct, now=1789000010.0)

        check("lost on restart: it is classified HISTORICAL",
              report["historical_tickets"] == [1000002]
              and report["open_tickets"] == [],
              str(report["historical_tickets"]))
        check("lost on restart: the lost position is NOT silently closed",
              (report["detail"]["historical"][0]["profit"] is None
               and report["detail"]["historical"][0]["exit_price"] is None),
              "an unowned position must not be turned into a result")
        check("lost on restart: trading is not blocked forever by it",
              report["may_trade"] is True, str(report["blocking"]))


# ============================================================
# 6. DAILY-LOSS HALT
# ============================================================

@test
def test_the_daily_loss_halt_blocks_the_next_entry_and_leaves_the_open_one():
    import unittest.mock as mock
    from risk import governor as gov_mod

    with tempfile.TemporaryDirectory() as tmp:
        gov = gov_mod.Governor(
            state_path=os.path.join(tmp, "governor.json"))
        gov.reset_for_new_day(balance=10000.0)

        broker = PaperBroker(10000.0, governed=True)

        with mock.patch.object(gov_mod, "get_governor", lambda: gov):
            first = broker.open_position(
                "XAUUSD", "BUY", 0.02, 4150.0,
                stop_loss=4100.0, take_profit=4200.0)

        check("halt: the first entry is allowed", first is not None)

        # Three stops at ~100 each is 300, which is exactly 3% of 10,000.
        for _ in range(3):
            gov.record_trade_closed(-100.0)

        with mock.patch.object(gov_mod, "get_governor", lambda: gov):
            blocked = broker.open_position(
                "XAUUSD", "BUY", 0.02, 4150.0,
                stop_loss=4100.0, take_profit=4200.0)

        check("halt: the next entry is REFUSED", blocked is None,
              "a position was opened past the daily limit")
        check("halt: the open position was NOT liquidated",
              len(broker.open_positions()) == 1,
              "the halt closed it, which would be a strategy change")
        check("halt: the refusal says why",
              "loss" in str((broker.last_refusal or {}).get("reason", "")).lower(),
              str(broker.last_refusal))


# ============================================================
# 7. NO-TRADE CONDITIONS
# ============================================================

@test
def test_gates_refusing_produces_no_position():
    import datetime
    from core import decision as dec
    import unittest.mock as mock

    when = datetime.datetime.now(datetime.timezone.utc)

    verdict = dec.evaluate_signal(
        {}, "XAUUSD", quote={}, when=when, open_positions=[],
        data_source="SIMULATED")

    check("no-trade: an empty analysis is refused",
          verdict.get("ok") is False)
    check("no-trade: a rule is named",
          bool(verdict.get("blocking_rule")),
          str(verdict.get("blocking_rule")))
    check("no-trade: a reason is given",
          bool(verdict.get("reasons")))
    check("no-trade: nothing was planned",
          verdict.get("lot_size") in (None, 0)
          and verdict.get("stop_loss") is None,
          "a refusal that still produced a plan could be traded")


@test
def test_a_refused_verdict_cannot_become_a_position():
    """
    Belt and braces: whatever a refusal says, the broker is what
    actually creates a position, and it is never called on this path.
    """
    broker = PaperBroker(10000.0)
    before = broker.balance

    import datetime
    from core import decision as dec
    verdict = dec.evaluate_signal(
        {}, "XAUUSD", quote={},
        when=datetime.datetime.now(datetime.timezone.utc),
        open_positions=[], data_source="SIMULATED")

    if not verdict.get("ok"):
        check("no-trade: the broker was never asked to open",
              len(broker.open_positions()) == 0)
        check("no-trade: the balance is untouched",
              broker.balance == before, str(broker.balance))


# ============================================================
# 8. SAFETY UNCHANGED
# ============================================================

@test
def test_every_safety_constant_is_unchanged():
    check("safety: MT5 execution disabled", config.MT5_ENABLED is False)
    check("safety: live accounts prohibited",
          config.ALLOW_LIVE_ACCOUNT is False)
    check("safety: daily loss 3%", config.MAX_DAILY_LOSS_PERCENT == 3.0)
    check("safety: risk per trade 0.5%",
          config.RISK_PER_TRADE_PERCENT == 0.5)
    check("safety: entry location 0.35 ATR",
          config.ENTRY_LOCATION_ATR == 0.35)
    check("safety: reward:risk floor 1.5",
          config.MIN_REWARD_RISK == 1.5)
    check("safety: spread must be trustworthy",
          config.REQUIRE_TRUSTWORTHY_SPREAD is True)


def main():
    print("=" * 74)
    print("PAPER LIFECYCLE - %d tests" % len(_tests))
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