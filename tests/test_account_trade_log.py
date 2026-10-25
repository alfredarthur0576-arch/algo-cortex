"""
ACCOUNT TRADE LOG - the record the state audit reconciles against
================================================================

WHAT THIS PINS
--------------

`paper/state_audit.py` blocks new entries when the live account holds a
position that no trade record explains. Until 2026-10-25 it was pointed at
`logs/paper_session_trades.jsonl`, which the EXTERNAL paper session wrote
and the in-process engine never touched. The first two positions the engine
opened (1000004, 1000005) were therefore "unaccounted", and STATE_CONSISTENCY
blocked every entry after them - correctly, given the record it was reading,
but the record was about a different bot.

`paper/trade_log.py` is the missing writer, `paper/broker.py` calls it on
open and close, and `paper/simulator.state_audit_paths()` now points the
audit at it.

THE TEST THAT CAN FAIL
----------------------

  * an open position writes an ENTRY, and the audit then PASSES
  * closing it writes an EXIT, and the audit still PASSES
  * DELETING that ENTRY makes the audit BLOCK and name the ticket

The third case is the important one. Without it the first two could pass
against a stale file the audit never read.

Also pinned:

  * the path follows `config.DATA_DIR` at CALL time, so test isolation works
  * a broker that is not wired to persistence does NOT write (backtests and
    unit tests must never append to the live log)
  * `reset()` truncates, because ticket numbers restart at 1000001 and old
    lines would describe a different trade on the same number

ISOLATION. Everything is written under temp directories; `config.DATA_DIR`
is repointed before anything is imported and again per case. Nothing real is
read or written. No broker connection, no network.

Run with:  python tests/test_account_trade_log.py
"""
import json
import os
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "tests"))
import _isolation

_isolation.isolate()
sys.path.insert(0, _ROOT)

import config
from paper import broker as B
from paper import persistence
from paper import state_audit
from paper import trade_log
from paper import simulator as sim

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


def _tmp():
    return tempfile.mkdtemp(prefix="acortex_tradelog_")


def _live_wired():
    """A broker that writes the log, without the governed singleton.

    `on_change` is what marks a broker as the live account: it is set on
    the singleton and nowhere else. A lambda keeps persistence out of the
    way so each case controls exactly what is on disk.
    """
    b = B.PaperBroker(starting_balance=10000.0)
    b.on_change = lambda: None
    return b


def _save(b):
    persistence.save(b)


def _audit(data_dir, max_age=0):
    return state_audit.check(sim.state_audit_paths(data_dir=data_dir),
                             max_age=max_age)


# ============================================================
# CASES
# ============================================================

@test
def test_entry_is_written_and_the_audit_passes():
    d = _tmp()
    config.DATA_DIR = d

    b = _live_wired()
    p = b.open_position("XAUUSD", "BUY", 0.10, 4000.0,
                        stop_loss=3990.0, take_profit=4020.0)

    check("the position opened", p is not None)

    rows = trade_log.events(data_dir=d)
    check("one ENTRY was written", len(rows) == 1, str(rows))

    row = rows[0] if rows else {}
    check("it is an ENTRY", row.get("event") == "ENTRY", str(row.get("event")))
    check("it carries the ticket", row.get("ticket") == p.ticket,
          "%r vs %r" % (row.get("ticket"), p.ticket))
    check("it carries the position uid",
          row.get("position_uid") == p.position_uid)
    check("and the levels a reader needs",
          row.get("stop_loss") == 3990.0 and row.get("take_profit") == 4020.0,
          str(row))

    _save(b)
    report = _audit(d)

    check("the audit may trade with that position open",
          report.get("may_trade") is True, report.get("summary"))
    check("and it does not call the ticket unaccounted",
          "no record explains" not in str(report.get("summary")),
          report.get("summary"))


@test
def test_exit_is_written_and_the_book_finishes_clean():
    d = _tmp()
    config.DATA_DIR = d

    b = _live_wired()
    p = b.open_position("XAUUSD", "BUY", 0.10, 4000.0,
                        stop_loss=3990.0, take_profit=4020.0)

    record = b.close_position(p.ticket, 4010.0, "TARGET", closed_by="bot")

    check("the close succeeded", bool(record.get("closed")), str(record)[:200])

    rows = trade_log.events(data_dir=d)
    kinds = [r.get("event") for r in rows]
    check("both events are on record", kinds == ["ENTRY", "EXIT"], str(kinds))

    exit_row = rows[-1] if rows else {}
    check("the EXIT names the ticket", exit_row.get("ticket") == p.ticket)
    check("the EXIT records who closed it",
          exit_row.get("closed_by") == "bot", str(exit_row.get("closed_by")))
    check("and the reason", exit_row.get("close_reason") == "TARGET",
          str(exit_row.get("close_reason")))

    _save(b)
    report = _audit(d)

    check("the audit may trade on a flat book",
          report.get("may_trade") is True, report.get("summary"))


@test
def test_deleting_the_entry_makes_the_audit_refuse():
    d = _tmp()
    config.DATA_DIR = d

    b = _live_wired()
    p = b.open_position("XAUUSD", "BUY", 0.10, 4000.0,
                        stop_loss=3990.0, take_profit=4020.0)
    _save(b)

    check("the audit passes before the tamper",
          _audit(d).get("may_trade") is True)

    # Remove the ENTRY. The account still holds the position, so the two
    # records now disagree - which is exactly what must block.
    target = trade_log.path(data_dir=d)
    with open(target, "w", encoding="utf-8"):
        pass

    report = _audit(d)

    check("the audit refuses once the record is gone",
          report.get("may_trade") is False, report.get("summary"))
    check("and it names the ticket it cannot explain",
          str(p.ticket) in str(report.get("blocking")),
          str(report.get("blocking")))
    check("and current exposure is reported as unverified",
          report.get("current_exposure_verified") is False,
          str(report.get("current_exposure_verified")))


@test
def test_the_path_follows_data_dir_at_call_time():
    first = _tmp()
    second = _tmp()

    config.DATA_DIR = first
    check("the log is beside the account",
          trade_log.path() == os.path.join(first, trade_log.FILENAME),
          trade_log.path())

    config.DATA_DIR = second
    check("and it moves when DATA_DIR moves",
          trade_log.path() == os.path.join(second, trade_log.FILENAME),
          trade_log.path())

    paths = sim.state_audit_paths(data_dir=second)
    check("the audit reads that same file",
          paths["session_trades"] == trade_log.path(data_dir=second),
          str(paths))
    check("and has no second book to contradict the account",
          paths["session_snapshot"] is None, str(paths["session_snapshot"]))


@test
def test_an_unwired_broker_never_writes_the_log():
    d = _tmp()
    config.DATA_DIR = d

    trade_log.ensure(data_dir=d)
    before = len(trade_log.events(data_dir=d))

    # No on_change: a backtest or a unit test broker, not the live account.
    scratch = B.PaperBroker(starting_balance=10000.0)
    scratch.open_position("XAUUSD", "BUY", 0.10, 4000.0,
                          stop_loss=3990.0, take_profit=4020.0)

    after = len(trade_log.events(data_dir=d))
    check("a throwaway broker writes nothing", after == before,
          "%d -> %d" % (before, after))
    check("nothing was created either", os.path.exists(
        trade_log.path(data_dir=d)))


@test
def test_reset_truncates_because_tickets_restart():
    d = _tmp()
    config.DATA_DIR = d

    b = _live_wired()
    p = b.open_position("XAUUSD", "BUY", 0.10, 4000.0,
                        stop_loss=3990.0, take_profit=4020.0)
    check("something was recorded first",
          len(trade_log.events(data_dir=d)) == 1)

    b.reset(12345.0)

    rows = trade_log.events(data_dir=d)
    check("reset leaves no events behind", rows == [], str(rows))
    check("the file still exists, so absence is not ambiguous",
          os.path.exists(trade_log.path(data_dir=d)))
    check("the baseline moved with the reset",
          b.balance == 12345.0, "%s / %s" % (b.balance, b.starting_balance))

    # A new position on a restarted counter must not match an old line.
    q = b.open_position("XAUUSD", "SELL", 0.10, 4000.0,
                        stop_loss=4010.0, take_profit=3980.0)
    check("the new position reuses the first number",
          q.ticket == p.ticket, "%s vs %s" % (q.ticket, p.ticket))
    check("and the log holds only its entry",
          [r.get("event") for r in trade_log.events(data_dir=d)] == ["ENTRY"])


def main():
    print("=" * 74)
    print("ACCOUNT TRADE LOG - %d tests" % len(_tests))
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
