"""
THE GOVERNOR MUST SEE THE LOSSES IT EXISTS TO STOP
==================================================

THE DEFECT
----------

`PaperBroker(governed=True)` asks the governor before every fill, and
`risk/governor.py` measures the daily-loss ceiling and the
consecutive-loss halt on CLOSED trades. That part was connected.

What was not connected is the feed. Only `signals.close_position()` and
`signals.close_all()` reach `_record_outcome()`, and `_record_outcome()`
is the only caller of `governor.record_trade_closed()`. The bot's own
stop-outs take a different path:

    scanner.scan_once()
      -> signals.enforce_exits()
        -> broker.update_all(prices)
          -> PaperBroker._close(... "STOP" ...)

`enforce_exits` wrote the close to the database and stopped there. It
never told the governor. So every stop-out and every target hit was
invisible to the daily ceiling - including the stop-outs, which are the
only losses the ceiling can act on.

OBSERVED LIVE, 2026-10-26
-------------------------

The day's ledger held eight closes:

    00:01  #1000020 STOP/bot       -39.68
    00:01  #1000021 STOP/bot       -36.86
    00:18  #1000022 CLOSE ALL      +22.20   (basket rule)
    00:18  #1000023 CLOSE ALL      +23.70   (basket rule)
    00:18  #1000024 CLOSE ALL       +8.70   (basket rule)
    00:18  #1000025 CLOSE ALL      +13.63   (basket rule)
    01:00  #1000026 STOP/bot       -83.52
    01:00  #1000027 STOP/bot       -82.19

`GET /api/governor` reported `realised_pnl = +68.23`. That is exactly
22.20 + 23.70 + 8.70 + 13.63: the four basket closes. The four
stop-outs, -242.25 together, were absent. The gate then said

    "Daily loss budget remaining: 385.35 of 317.12."

which cannot mean anything - more room than the budget. The real day
P/L against the governor's own opening balance of 10,668.00 was
-97.48. A bot losing through its stops could have run through the 3%
ceiling without the ceiling ever moving.

A SECOND DEFECT, FOUND IN THE SAME RECORD
-----------------------------------------

All four 00:18 closes said `closed_by=operator`. Nobody clicked
anything: the scanner's basket profit rule called
`signal_engine.close_all()`, which had no `closed_by`, so
`PaperBroker.close_all`'s default of OPERATOR was written. The explorer
report separates strategy results from interruptions by reading that
field, so the ledger was attributing the bot's own profit-taking to a
person.

WHAT THIS PINS
--------------

  * a stop-out reaches `governor.record_trade_closed`, once, with the
    record's own profit
  * a target exit does too, with a positive figure
  * a governor that raises is reported and does not leave the other
    positions unprotected
  * a basket close says BOT
  * a dashboard close still says OPERATOR
  * the scanner passes BOT on its basket call (parsed, not grepped)

The first two fail on the code before this fix: the fake governor sees
nothing. The attribution tests fail too - `close_all(closed_by=...)`
did not exist.

ISOLATION. `_isolation.isolate()` runs before any project import, so
the governor state file, config.DATA_DIR and the order journal all live
in a temp directory. The fake governor replaces the real one, so this
file cannot move the live risk ledger.

Run with:  python tests/test_governor_feed.py
"""
import ast
import io
import os
import sys
from contextlib import redirect_stdout

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "tests"))
import _isolation

_TEMP = _isolation.isolate()
sys.path.insert(0, _ROOT)

import config
from core import signals as signal_engine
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


class _FakeGovernor:
    """A governor that only remembers what it was told."""

    def __init__(self, raises=False):
        self.closed = []
        self.raises = raises

    def record_trade_closed(self, profit):
        if self.raises:
            raise RuntimeError("forced governor failure")
        self.closed.append(float(profit))


def _fresh():
    """A throwaway, UNGOVERNED broker. The governor is faked per test."""
    d = os.path.join(_TEMP, "feed")
    os.makedirs(d, exist_ok=True)
    config.DATA_DIR = d
    B.reset_broker(balance=10000.0)
    broker = B.get_broker()
    broker.governed = False
    return broker


def _gold(bk, entry=4148.0, stop=4140.0, target=4160.0):
    return bk.open_position("XAUUSD", "BUY", 0.07, entry, stop, target)


def _with_governor(fake):
    """Point core.signals at the fake, and return the undo."""
    previous = signal_engine.get_governor
    signal_engine.get_governor = lambda: fake
    return lambda: setattr(signal_engine, "get_governor", previous)


def _with_quote(price):
    """Make enforce_exits see one price. Returns the undo."""
    from providers import resolver

    previous = resolver.quote
    resolver.quote = lambda canonical: {"mid": price}
    return lambda: setattr(resolver, "quote", previous)


# ============================================================
# 1. THE EXITS THE GOVERNOR COULD NOT SEE
# ============================================================

@test
def test_a_stop_out_reaches_the_governor():
    fake = _FakeGovernor()
    restore_governor = _with_governor(fake)
    restore_quote = _with_quote(4139.0)          # through the stop

    try:
        bk = _fresh()
        _gold(bk)
        closed = signal_engine.enforce_exits()
        record = closed[-1] if closed else None

        check("stop: the exit happened", record is not None)
        check("stop: it filled as STOP",
              record and record.get("close_reason") == "STOP",
              str(record and record.get("close_reason")))
        check("stop: the governor was told exactly once",
              len(fake.closed) == 1, str(fake.closed))
        check("stop: with the record's own profit",
              record is not None and fake.closed
              and abs(fake.closed[0] - float(record["profit"])) < 1e-9,
              "%s vs %s" % (fake.closed,
                            record and record.get("profit")))
        check("stop: and the profit is a LOSS, so the ceiling can act",
              bool(fake.closed) and fake.closed[0] < 0, str(fake.closed))
    finally:
        restore_quote()
        restore_governor()
        B.reset_broker(balance=None)


@test
def test_a_target_exit_reaches_the_governor():
    fake = _FakeGovernor()
    restore_governor = _with_governor(fake)
    restore_quote = _with_quote(4161.0)          # through the target

    try:
        bk = _fresh()
        _gold(bk)
        closed = signal_engine.enforce_exits()
        record = closed[-1] if closed else None

        check("target: the exit happened", record is not None)
        check("target: it filled as TARGET",
              record and record.get("close_reason") == "TARGET",
              str(record and record.get("close_reason")))
        check("target: the governor was told exactly once",
              len(fake.closed) == 1, str(fake.closed))
        check("target: with a positive profit",
              bool(fake.closed) and fake.closed[0] > 0, str(fake.closed))
    finally:
        restore_quote()
        restore_governor()
        B.reset_broker(balance=None)


@test
def test_a_governor_failure_is_reported_and_does_not_withhold_protection():
    """
    The close already happened. A governor that raises must not take the
    exit loop down with it - the next position's stop still has to be
    honoured - but it must not vanish either. A ceiling fed nothing reads
    as healthy, which is the defect this file exists for.
    """
    fake = _FakeGovernor(raises=True)
    restore_governor = _with_governor(fake)
    restore_quote = _with_quote(4139.0)

    buffer = io.StringIO()

    try:
        bk = _fresh()
        first = _gold(bk)
        second = _gold(bk, entry=4148.5)

        try:
            with redirect_stdout(buffer):
                closed = signal_engine.enforce_exits()
            raised = False
        except Exception:                        # noqa: BLE001
            raised = True
            closed = []

        check("failure: enforce_exits did not raise", not raised)
        check("failure: BOTH positions were still closed",
              len(closed) == 2, str(len(closed)))
        check("failure: the tickets are the two that were open",
              {r["ticket"] for r in closed} == {first.ticket, second.ticket},
              str(sorted(r["ticket"] for r in closed)))
        said = buffer.getvalue()
        check("failure: the failure was reported, not swallowed",
              "risk governor did not record" in said, said[:120])
        check("failure: and it names the ticket",
              str(first.ticket) in said and str(second.ticket) in said,
              said[:160])
    finally:
        restore_quote()
        restore_governor()
        B.reset_broker(balance=None)


# ============================================================
# 2. WHO CLOSED THE BASKET
# ============================================================

@test
def test_a_basket_close_says_the_bot_did_it():
    fake = _FakeGovernor()
    restore_governor = _with_governor(fake)

    try:
        bk = _fresh()
        _gold(bk)
        _gold(bk, entry=4148.5)

        out = signal_engine.close_all(closed_by=B.BOT)
        records = out["results"]

        check("basket: both closed", len(records) == 2, str(len(records)))
        check("basket: every record says the bot",
              all(r.get("closed_by") == B.BOT for r in records),
              str([r.get("closed_by") for r in records]))
        check("basket: none of them says a person",
              all(r.get("closed_by") != B.OPERATOR for r in records),
              str([r.get("closed_by") for r in records]))
        check("basket: the governor was told about each close",
              len(fake.closed) == 2, str(fake.closed))
    finally:
        restore_governor()
        B.reset_broker(balance=None)


@test
def test_a_dashboard_close_all_still_says_the_operator():
    """
    The default must not move. `server` calls `close_all()` with no
    attribution because that endpoint is a person clicking CLOSE ALL.
    """
    fake = _FakeGovernor()
    restore_governor = _with_governor(fake)

    try:
        bk = _fresh()
        _gold(bk)

        out = signal_engine.close_all()
        record = out["results"][-1] if out["results"] else None

        check("dashboard: the position closed", record is not None)
        check("dashboard: closed_by is still the operator",
              record and record.get("closed_by") == B.OPERATOR,
              str(record and record.get("closed_by")))
    finally:
        restore_governor()
        B.reset_broker(balance=None)


@test
def test_the_scanner_names_the_bot_on_its_basket_call():
    """
    Parsed, not grepped. The scanner's basket rule is the caller that
    must pass BOT; a comment or a docstring cannot satisfy this.
    """
    path = os.path.join(_ROOT, "scanner.py")
    with open(path, "r", encoding="utf-8") as handle:
        tree = ast.parse(handle.read())

    calls = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "close_all"):
            calls.append(node)

    check("scanner: it calls close_all", bool(calls),
          "no signal_engine.close_all call found")
    attributed = [
        call for call in calls
        if any(kw.arg == "closed_by" for kw in call.keywords)
    ]
    check("scanner: the basket call says who closed it",
          bool(attributed),
          "close_all called with no closed_by; the default says OPERATOR")

    names = [
        kw.value.id for call in attributed for kw in call.keywords
        if kw.arg == "closed_by" and isinstance(kw.value, ast.Name)
    ]
    check("scanner: and the value is BOT, not a person",
          "BOT" in names, str(names))
    check("scanner: BOT is imported, not a free name",
          "BOT" in _imported_names(tree), str(sorted(_imported_names(tree))))


def _imported_names(tree):
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.update(alias.asname or alias.name for alias in node.names)
    return names


# ============================================================
# 3. THE FEED AND THE GATE AGREE
# ============================================================

@test
def test_the_day_total_now_includes_the_stop_outs():
    """
    The arithmetic that exposed it, replayed on a fake governor: three
    closes, two of them stop-outs. The governor's total must equal the
    ledger's total, not just the part it used to see.
    """
    fake = _FakeGovernor()
    restore_governor = _with_governor(fake)
    restore_quote = _with_quote(4139.0)

    try:
        bk = _fresh()
        _gold(bk)
        signal_engine.enforce_exits()

        restore_quote()
        restore_quote = _with_quote(4161.0)
        _gold(bk, entry=4148.0, stop=4140.0, target=4160.0)
        signal_engine.enforce_exits()

        ledger = sum(float(r["profit"]) for r in bk.closed)
        check("agreement: the governor's total equals the ledger's",
              abs(sum(fake.closed) - ledger) < 1e-9,
              "governor %.2f vs ledger %.2f"
              % (sum(fake.closed), ledger))
        check("agreement: it saw two closes", len(fake.closed) == 2,
              str(fake.closed))
    finally:
        restore_quote()
        restore_governor()
        B.reset_broker(balance=None)


def main():
    print("=" * 74)
    print("GOVERNOR FEED - %d tests" % len(_tests))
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
