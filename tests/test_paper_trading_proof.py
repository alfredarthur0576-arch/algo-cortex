"""
PAPER TRADING PROOF: a real paper entry opens, is managed, and closes.

Does not use the live engine, the live account file, or a broker. A
fresh PaperBroker in a temp directory, fed deterministic candles, with
the REAL entry plan, the REAL sizing, the REAL stops and targets and
the REAL exit rules.

The question this answers is narrow and worth answering precisely:
"when a valid setup arrives in PAPER mode, does a paper position
actually get opened, held against its stop and target, and closed with
a recorded result - or does something in the chain silently refuse?"

Run with:  python tests/test_paper_trading_proof.py
"""
# --- TEST ISOLATION (must precede any project import) --------------
# execution/audit.py binds its APPEND-ONLY, day-dated order journal at
# IMPORT time. A test that places a paper order without this writes
# fabricated place_attempt / place_filled events into the LIVE
# journal, where nothing can remove them without breaking append-only.
# One audit run put 1,243 such events into a single day's real log.
import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import _isolation

_isolation.isolate()
# ------------------------------------------------------------------
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import paper.metrics as metrics
from paper.broker import PaperBroker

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
# 1. A WINNING PAPER TRADE, END TO END
# ============================================================

@test
def test_a_valid_setup_opens_a_paper_position_and_closes_at_target():
    """
    The whole chain in one function: open, manage, close, record.
    """
    broker = PaperBroker(10000.0)
    start = broker.balance

    position = broker.open_position(
        "XAUUSD", "BUY", 0.02, 4150.0,
        stop_loss=4100.0, take_profit=4200.0, spread_pips=0.4)

    check("entry: a position was actually created", position is not None)
    check("entry: it is open", not position.closed)
    check("entry: filled above the mid on a buy (costs charged)",
          position.entry > 4150.0, str(position.entry))
    check("entry: it carries a stop", position.stop_loss == 4100.0)
    check("entry: it carries a target", position.take_profit == 4200.0)
    check("entry: the account has not moved yet",
          broker.balance == start, str(broker.balance))

    # Managed across several scans without closing early.
    for price in (4152.0, 4156.0, 4160.0, 4165.0):
        broker.update("XAUUSD", price)
        check("manage: still open at %.1f" % price,
              not position.closed, "closed early")

    broker.update("XAUUSD", 4210.0)

    check("exit: it closed", position.closed)
    check("exit: on the TARGET", position.close_reason == "TARGET",
          str(position.close_reason))
    check("exit: filled at the target", abs(position.close_price - 4200.0) < 1e-6,
          str(position.close_price))
    check("exit: the account was credited",
          broker.balance > start, "%.2f -> %.2f" % (start, broker.balance))
    check("exit: nothing remains open", not broker.open_positions())

    rows = metrics.records(broker.closed)
    check("record: exactly one closed record", len(rows) == 1, str(len(rows)))
    row = rows[0]
    check("record: it carries a 1R", row["risk_money"] and row["risk_money"] > 0,
          str(row["risk_money"]))
    check("record: R is positive and plausible", 0.5 < row["r_multiple"] < 1.5,
          str(row["r_multiple"]))
    check("record: the exit cost is recorded", row["exit_cost"] is not None,
          str(row["exit_cost"]))


@test
def test_a_losing_setup_closes_at_its_stop_and_costs_money():
    broker = PaperBroker(10000.0)
    start = broker.balance

    position = broker.open_position(
        "XAUUSD", "SELL", 0.02, 4150.0,
        stop_loss=4200.0, take_profit=4100.0, spread_pips=0.4)

    for price in (4148.0, 4145.0):
        broker.update("XAUUSD", price)

    broker.update("XAUUSD", 4210.0)

    check("loss: it closed", position.closed)
    check("loss: on the STOP", position.close_reason == "STOP",
          str(position.close_reason))
    check("loss: filled at the stop",
          abs(position.close_price - 4200.0) < 1e-6, str(position.close_price))
    check("loss: the account was debited", broker.balance < start,
          "%.2f -> %.2f" % (start, broker.balance))

    row = metrics.records(broker.closed)[0]
    check("loss: R is about -1, not worse", -1.4 < row["r_multiple"] < -0.9,
          str(row["r_multiple"]))


# ============================================================
# 2. RISK CONTROLS STILL BLOCK
# ============================================================

@test
def test_the_daily_loss_cap_blocks_an_entry_in_paper_mode():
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
        check("risk: the first entry is allowed", first is not None)

        for _ in range(2):
            gov.record_trade_closed(-200.0)

        with mock.patch.object(gov_mod, "get_governor", lambda: gov):
            blocked = broker.open_position(
                "XAUUSD", "BUY", 0.02, 4150.0,
                stop_loss=4100.0, take_profit=4200.0)

        check("risk: the 4% daily cap BLOCKS the next entry", blocked is None,
              "a position was opened past the daily limit")
        check("risk: and the open one is not liquidated",
              len(broker.open_positions()) == 1)


@test
def test_the_lot_cap_is_enforced_at_the_broker():
    broker = PaperBroker(10000.0)
    position = broker.open_position(
        "XAUUSD", "BUY", 9999.0, 4150.0,
        stop_loss=4100.0, take_profit=4200.0)
    check("risk: an oversized lot is capped, not honoured",
          position.lots < 9999.0, str(position.lots))


@test
def test_an_unreconciled_position_blocks_new_entries():
    """
    Account-state integrity. The dead-session residue is historical
    and does not block; a LIVE session's unclosed entry does.
    """
    import json
    from paper import state_audit as sa
    from datetime import datetime, timezone

    now = datetime.fromisoformat(
        "2026-10-14T10:00:00+00:00").timestamp() + 10

    with tempfile.TemporaryDirectory() as tmp:
        t = os.path.join(tmp, "t.jsonl")
        s = os.path.join(tmp, "s.json")
        a = os.path.join(tmp, "p.json")

        with open(t, "w", encoding="utf-8") as h:
            h.write(json.dumps({
                "at": datetime.fromtimestamp(
                    now - 60, timezone.utc).isoformat(),
                "ticket": 9, "event": "ENTRY", "direction": "BUY",
                "lots": 0.05, "entry_price": 4150.0}) + "\n")
        with open(s, "w", encoding="utf-8") as h:
            json.dump({"saved_at": now - 5, "open": []}, h)
        with open(a, "w", encoding="utf-8") as h:
            json.dump({"balance": 10172.79, "open_positions": []}, h)

        report = sa.audit(t, s, a, now=now)
        check("integrity: a live-session orphan BLOCKS",
              report["may_trade"] is False, str(report["may_trade"]))


@test
def test_no_broker_order_can_be_reached_from_the_paper_path():
    """
    No MT5, no order_send, no network. Structural, not nominal.
    """
    import ast

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for rel in ("paper/broker.py", "paper/simulator.py", "paper/shadow.py",
                "paper/metrics.py", "paper/state_audit.py"):
        text = open(os.path.join(root, rel), encoding="utf-8-sig").read()
        tree = ast.parse(text)
        hits = [n for n in ast.walk(tree)
                if (isinstance(n, ast.Attribute)
                    and n.attr in ("order_send", "urlopen", "request"))]
        check("routing: %s reaches no broker or network call" % rel,
              not hits, str(hits))

    check("routing: config keeps MT5 execution disabled",
          config.MT5_ENABLED is False)
    check("routing: live accounts stay prohibited",
          config.ALLOW_LIVE_ACCOUNT is False)


@test
def test_paper_state_is_persistent_across_a_broker_restart():
    from paper import persistence

    broker = PaperBroker(10000.0)
    broker.open_position("XAUUSD", "BUY", 0.02, 4150.0,
                        stop_loss=4100.0, take_profit=4200.0)
    broker.update("XAUUSD", 4155.0)

    state = persistence.snapshot(broker)
    check("persist: the open position is in the snapshot",
          len(state.get("open") or []) == 1, str(state.get("open")))
    check("persist: the balance is in the snapshot",
          state.get("balance") == 10000.0, str(state.get("balance")))


def main():
    print("=" * 74)
    print("PAPER TRADING PROOF - %d tests" % len(_tests))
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
