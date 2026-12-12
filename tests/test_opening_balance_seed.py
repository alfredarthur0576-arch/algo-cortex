"""
THE DAY'S OPENING BALANCE MUST BE CAPTURED BEFORE THE FIRST LOSS
================================================================

The daily loss ceiling is 3% of the balance the day OPENED at. The
governor seeded that figure lazily, at the first gate check. If a close
happened first, the account balance it read already had the loss taken
out of it, while `realised_pnl` also contained the loss. The loss was
therefore counted twice: once by shrinking the baseline, once by
increasing the day's loss total. On a 10,000 account down 1,000 the
ceiling becomes 3% of 9,000 instead of 3% of 10,000.

The fix seeds the figure at the start of the scan pass and at the top
of every close path, while the balance is still the pre-close one.

THE TEST THAT CAN FAIL
----------------------

Close one position through `signals.close_position()` with a governor
whose provider is the live broker balance. The opening balance must be
the balance before the close, and the loss must appear in exactly one
place. Before the fix the opening balance is seeded afterwards from the
post-loss balance, so it reads 9,900 instead of 10,000 and the ceiling
is 297 instead of 300.
"""

import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _isolation

_isolation.isolate()

from core import signals as signal_engine  # noqa: E402
from risk.governor import Governor  # noqa: E402

_FAILURES = []


def check(label, condition, detail=""):
    if condition:
        print("  PASS  %s" % label)
    else:
        print("  FAIL  %s %s" % (label, detail))
        _FAILURES.append(label)


class FakeBroker:
    """A live balance and one close, with no disk or journal of its own."""

    def __init__(self, balance=10000.0):
        self.balance = balance
        self.closed_calls = []

    def close_position(self, ticket, price=None, reason=None,
                       respect_stop=True, closed_by=None,
                       closed_via=None):
        self.balance = round(self.balance - 100.0, 2)
        record = {
            "ticket": ticket,
            "canonical": "XAUUSD",
            "direction": "BUY",
            "lots": 1.0,
            "entry": 4148.0,
            "current": 4100.0,
            "stop_loss": 4140.0,
            "take_profit": 4160.0,
            "profit": -100.0,
            "profit_pips": -38.0,
            "r_multiple": -1.25,
            "close_reason": "MANUAL_CLOSE",
            "closed_by": closed_by,
            "closed_via": closed_via,
            "close_kind": "MANUAL_CLOSE",
            "opened_at": time.time() - 60,
            "closed_at": time.time(),
            "duration_seconds": 60,
            "origin": "bot",
            "pattern_names": [],
            "mfe": 2.0,
            "mae": 40.0,
        }
        self.closed_calls.append(record)
        return record


class FakeDB:
    def log_outcome(self, outcome):
        return 1


def run():
    print("=" * 70)
    print("opening balance is seeded before the loss")
    print("=" * 70)

    scratch = Path(tempfile.mkdtemp(prefix="acortex_openbal_"))
    book = FakeBroker(balance=10000.0)

    governor = Governor(
        state_path=scratch / "governor.json",
        balance_provider=lambda: book.balance,
    )

    originals = (
        signal_engine.get_broker,
        signal_engine.get_governor,
        signal_engine.get_db,
    )

    signal_engine.get_broker = lambda: book
    signal_engine.get_governor = lambda: governor
    signal_engine.get_db = lambda: FakeDB()

    try:
        result = signal_engine.close_position(
            1000001,
            reason="MANUAL_CLOSE",
            closed_by="operator",
        )
    finally:
        (signal_engine.get_broker,
         signal_engine.get_governor,
         signal_engine.get_db) = originals

    check("the close succeeded", result.get("ok") is True, str(result))
    check("the balance moved by the loss",
          book.balance == 9900.0, str(book.balance))

    check("the opening balance is the PRE-close balance",
          governor.state.get("starting_balance") == 10000.0,
          str(governor.state.get("starting_balance")))

    check("the loss is in realised_pnl",
          governor.state.get("realised_pnl") == -100.0,
          str(governor.state.get("realised_pnl")))

    check("the loss appears in exactly ONE place",
          governor.state.get("starting_balance", 0)
          + governor.state.get("realised_pnl", 0) == book.balance,
          "%s + %s != %s" % (
              governor.state.get("starting_balance"),
              governor.state.get("realised_pnl"),
              book.balance,
          ))

    allowed, reason = governor.check_daily_loss()

    check("the ceiling is 4% of 10,000, not 4% of 9,900",
          "of 400.00" in reason, reason)
    check("and the remaining budget is the full loss minus 100",
          "300.00" in reason, reason)
    check("the day is still allowed", allowed is True, reason)

    print()
    print("=" * 70)

    if _FAILURES:
        print("FAILED: %s" % ", ".join(_FAILURES))
        raise SystemExit(1)

    print("ALL PASSED")


if __name__ == "__main__":
    run()
