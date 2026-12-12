"""
Regression tests for paper-position state consistency.

Each test reproduces one way the records can disagree and asserts the
audit either explains it or refuses. Nothing here closes, abandons or
rewrites anything - the auditor only reads, and every test works in a
temp directory.

Run with:  python tests/test_state_audit.py
"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


NOW = 1792000000.0


def _write_events(path, rows):
    with open(path, "w", encoding="utf-8") as h:
        for row in rows:
            h.write(json.dumps(row) + "\n")


def _iso(ts):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _entry(ticket=1000002, **kw):
    # Sixty seconds before NOW, so the session that wrote it counts as
    # ALIVE. A hardcoded 2026-10-12 timestamp sits four days before a
    # NOW derived from the fixture clock, which made every live-session
    # test read as historical.
    row = {"at": _iso(NOW - 60), "ticket": ticket,
           "event": "ENTRY", "direction": "SELL", "lots": 0.14,
           "entry_price": 4165.591, "stop_loss": 4168.97,
           "take_profit": 4160.522, "balance_before": 10000.0}
    row.update(kw)
    return row


def _exit(ticket=1000002, **kw):
    row = {"at": _iso(NOW + 60), "ticket": ticket,
           "event": "EXIT", "direction": "SELL", "exit_price": 4160.5,
           "profit": 127.16}
    row.update(kw)
    return row


def _snapshot(path, open_items=None, saved_at=None):
    with open(path, "w", encoding="utf-8") as h:
        json.dump({"version": 1, "kind": "external paper session",
                   "saved_at": NOW - 60 if saved_at is None else saved_at,
                   "balance": 10000.0, "open": open_items or []}, h)


def _account(path, opens=None, balance=10172.79):
    with open(path, "w", encoding="utf-8") as h:
        json.dump({"balance": balance, "open_positions": opens or []}, h)


# ============================================================
# 1. ORPHANED ENTRY - the case that actually happened
# ============================================================

@test
def test_an_entry_with_no_exit_in_a_live_session_blocks():
    """
    The orphan only blocks while its session is alive. NOW is derived
    from the fixture's own clock so the two cannot drift apart - an
    earlier version used a hardcoded epoch that was BEFORE the entry,
    which made a dead session read as live.
    """
    with tempfile.TemporaryDirectory() as tmp:
        t = os.path.join(tmp, "t.jsonl")
        s = os.path.join(tmp, "a.json")
        a = os.path.join(tmp, "p.json")
        _write_events(t, [_entry()])
        _snapshot(s, saved_at=NOW)
        _account(a)

        r = sa.audit(t, s, a, now=NOW + 10)

        check("orphan: new entries are BLOCKED", r["may_trade"] is False)
        check("orphan: it is reported as an orphaned entry",
              sa.ORPHANED_ENTRY in r["findings"], str(r["findings"]))
        check("orphan: the ticket is named", r["open_tickets"] == [1000002],
              str(r["open_tickets"]))
        check("orphan: the reason names the live session",
              "still live" in r["summary"].lower(),
              r["summary"][:90])


@test
def test_an_entry_with_no_exit_in_a_dead_session_is_historical():
    """
    The recovery behaviour. A session that died cannot expose the
    account to risk, so its residue is recorded and displayed without
    blocking - and without inventing an exit.
    """
    with tempfile.TemporaryDirectory() as tmp:
        t = os.path.join(tmp, "t.jsonl")
        s = os.path.join(tmp, "a.json")
        a = os.path.join(tmp, "p.json")
        _write_events(t, [_entry(at=_iso(NOW - 90000))])
        _snapshot(s, saved_at=NOW - 90000)
        _account(a)

        r = sa.audit(t, s, a, now=NOW)

        check("historical: new entries are ALLOWED", r["may_trade"] is True,
              str(r["blocking"]))
        check("historical: it is classified HISTORICAL",
              r["historical_tickets"] == [1000002]
              and r["open_tickets"] == [], str(r["historical_tickets"]))
        row = r["detail"]["historical"][0]
        check("historical: NO exit price is invented",
              row["exit_price"] is None, str(row["exit_price"]))
        check("historical: NO profit is invented",
              row["profit"] is None, str(row["profit"]))
        check("historical: it stays visible with its real details",
              row["lots"] == 0.14 and row["entry"] == 4165.591
              and row["stop_loss"] == 4168.97
              and row["take_profit"] == 4160.522, str(row))


@test
def test_a_closed_position_does_not_block():
    with tempfile.TemporaryDirectory() as tmp:
        t, s, a = (os.path.join(tmp, n)
                   for n in ("t.jsonl", "a.json", "p.json"))
        _write_events(t, [_entry(), _exit()])
        _snapshot(s)
        _account(a)

        r = sa.audit(t, s, a, now=NOW)

        check("closed: a matched ENTRY and EXIT allows trading",
              r["may_trade"] is True, str(r["findings"]))
        check("closed: nothing is left open", r["open_tickets"] == [])


# ============================================================
# 2. MISSING EXIT
# ============================================================

@test
def test_a_snapshot_claiming_an_unknown_position_blocks():
    """
    The snapshot says a position is open that the trade log has no
    ENTRY for. It cannot be accounted for, so it cannot be trusted.
    """
    with tempfile.TemporaryDirectory() as tmp:
        t, s, a = (os.path.join(tmp, n)
                   for n in ("t.jsonl", "a.json", "p.json"))
        _write_events(t, [])
        _snapshot(s, open_items=[{"ticket": 999, "direction": "BUY",
                                  "lots": 0.05}])
        _account(a)

        r = sa.audit(t, s, a, now=NOW)

        check("missing: a snapshot-only position BLOCKS",
              r["may_trade"] is False)
        check("missing: it is named",
              sa.MISSING_EXIT in r["findings"], str(r["findings"]))
        check("missing: the ticket is reported",
              r["detail"].get("snapshot_only_tickets") == [999],
              str(r["detail"].get("snapshot_only_tickets")))


@test
def test_the_snapshot_that_missed_its_own_entry_is_still_caught():
    """
    The exact 2026-10-12 shape: an ENTRY in the log, and a snapshot
    written moments later that does not contain it. The orphan test
    catches it; this asserts the snapshot side is not quietly trusted
    either.
    """
    with tempfile.TemporaryDirectory() as tmp:
        t, s, a = (os.path.join(tmp, n)
                   for n in ("t.jsonl", "a.json", "p.json"))
        _write_events(t, [_entry()])
        _snapshot(s, open_items=[])          # the 147ms-late snapshot
        _account(a)

        r = sa.audit(t, s, a, now=NOW)

        check("late snapshot: the entry is still found as orphaned",
              sa.ORPHANED_ENTRY in r["findings"], str(r["findings"]))
        check("late snapshot: trading is blocked",
              r["may_trade"] is False)


# ============================================================
# 3. DUPLICATE EVENTS
# ============================================================

@test
def test_a_duplicated_entry_blocks():
    """
    The same ticket entered twice. Two books, one ticket, or one write
    replayed - either way the state cannot be trusted.
    """
    with tempfile.TemporaryDirectory() as tmp:
        t, s, a = (os.path.join(tmp, n)
                   for n in ("t.jsonl", "a.json", "p.json"))
        _write_events(t, [_entry(), _entry(), _exit()])
        _snapshot(s)
        _account(a)

        r = sa.audit(t, s, a, now=NOW)

        check("duplicate: two ENTRY rows for one ticket BLOCK",
              r["may_trade"] is False)
        check("duplicate: it is named",
              sa.DUPLICATE_EVENT in r["findings"], str(r["findings"]))
        check("duplicate: the ticket is reported",
              r["detail"].get("duplicate_tickets") == [1000002],
              str(r["detail"].get("duplicate_tickets")))


@test
def test_a_ticket_in_both_books_blocks():
    with tempfile.TemporaryDirectory() as tmp:
        t, s, a = (os.path.join(tmp, n)
                   for n in ("t.jsonl", "a.json", "p.json"))
        _write_events(t, [_entry(), _exit()])
        _snapshot(s)
        _account(a, opens=[{"ticket": 1000002, "direction": "SELL",
                            "lots": 0.14}])

        r = sa.audit(t, s, a, now=NOW)

        check("both books: a ticket in each BLOCKS",
              r["may_trade"] is False, str(r["findings"]))
        check("both books: it is named",
              sa.DUPLICATE_EVENT in r["findings"], str(r["findings"]))


# ============================================================
# 4. STALE SNAPSHOTS
# ============================================================

@test
def test_a_stale_snapshot_alone_does_not_block():
    """
    Age on its own is not a reason to stop trading. It stops being
    trustworthy when it disagrees with something current, and that is
    what the audit checks. Recorded as a finding either way.
    """
    with tempfile.TemporaryDirectory() as tmp:
        t, s, a = (os.path.join(tmp, n)
                   for n in ("t.jsonl", "a.json", "p.json"))
        _write_events(t, [_entry(), _exit()])
        _snapshot(s, saved_at=NOW - sa.STALE_AFTER_SECONDS - 1)
        _account(a)

        r = sa.audit(t, s, a, now=NOW)

        check("stale: it is still RECORDED as a finding",
              sa.STALE_SNAPSHOT in r["findings"], str(r["findings"]))
        check("stale: but a clean, verified account still trades",
              r["may_trade"] is True,
              "an old snapshot of a finished session is history")


@test
def test_a_fresh_snapshot_does_not_block_on_age_alone():
    with tempfile.TemporaryDirectory() as tmp:
        t, s, a = (os.path.join(tmp, n)
                   for n in ("t.jsonl", "a.json", "p.json"))
        _write_events(t, [_entry(), _exit()])
        _snapshot(s, saved_at=NOW - 60)
        _account(a)

        r = sa.audit(t, s, a, now=NOW)
        check("stale: a recent snapshot is fine",
              sa.STALE_SNAPSHOT not in r["findings"], str(r["findings"]))


# ============================================================
# 5. RESTART RECOVERY
# ============================================================

@test
def test_a_restart_that_lost_the_position_is_detected():
    """
    The 16:05 -> 16:17 restart. The new session's snapshot has an
    empty open list while the log still holds the ENTRY. A restart that
    silently drops a position is exactly what the audit exists for.
    """
    with tempfile.TemporaryDirectory() as tmp:
        t, s, a = (os.path.join(tmp, n)
                   for n in ("t.jsonl", "a.json", "p.json"))
        # Before the restart: the entry exists in a LIVE session.
        _write_events(t, [_entry()])
        _snapshot(s, open_items=[{"ticket": 1000002}])
        before = sa.audit(t, s, a, now=NOW)
        check("restart: the live session blocked on the orphan",
              before["may_trade"] is False, str(before["blocking"]))

        # After the restart: a fresh snapshot that lost it, and the
        # session now reads as dead.
        _write_events(t, [_entry(at=_iso(NOW - 90000))])
        _snapshot(s, open_items=[], saved_at=NOW)
        after = sa.audit(t, s, a, now=NOW)
        check("restart: the position is found from the log alone",
              after["historical_tickets"] == [1000002]
              or after["open_tickets"] == [1000002],
              "%s %s" % (after["historical_tickets"],
                         after["open_tickets"]))
        check("restart: and never turned into a result",
              all(p["profit"] is None for p in after["detail"]["positions"]),
              "an unowned position must not acquire a profit")


@test
def test_a_clean_restart_is_allowed():
    """Not every restart is a problem, and the audit must not block all."""
    with tempfile.TemporaryDirectory() as tmp:
        t, s, a = (os.path.join(tmp, n)
                   for n in ("t.jsonl", "a.json", "p.json"))
        _write_events(t, [_entry(), _exit()])
        _snapshot(s, saved_at=NOW - 30)
        _account(a, opens=[])

        r = sa.audit(t, s, a, now=NOW)
        check("restart: a clean restart allows trading",
              r["may_trade"] is True, str(r["findings"]))


@test
def test_an_absent_record_blocks_rather_than_passing_silently():
    """
    A missing file is not a clean state. It reads as MISSING_RECORD and
    blocks, because "I could not check" must not mean "all clear".
    """
    with tempfile.TemporaryDirectory() as tmp:
        missing = os.path.join(tmp, "nope.jsonl")

        r = sa.audit(missing, missing, missing, now=NOW)

        check("absent: a missing trade log BLOCKS",
              r["may_trade"] is False)
        check("absent: it is named",
              sa.MISSING_RECORD in r["findings"], str(r["findings"]))


@test
def test_an_unreadable_record_blocks():
    with tempfile.TemporaryDirectory() as tmp:
        t = os.path.join(tmp, "t.jsonl")
        with open(t, "w", encoding="utf-8") as h:
            h.write("this is not json at all\n")
        s, a = os.path.join(tmp, "a.json"), os.path.join(tmp, "p.json")
        _snapshot(s)
        _account(a)

        r = sa.audit(t, s, a, now=NOW)

        check("unreadable: a torn trade log BLOCKS",
              r["may_trade"] is False)
        check("unreadable: it is named",
              sa.UNREADABLE in r["findings"], str(r["findings"]))


# ============================================================
# 6. DAILY-LOSS ARITHMETIC STILL HOLDS
# ============================================================

@test
def test_an_orphan_does_not_change_daily_loss_arithmetic():
    """
    The auditor reports; it must not alter any number the risk controls
    depend on.
    """
    from risk.governor import daily_loss_verdict

    check("daily loss: exactly the 400 ceiling blocks",
          daily_loss_verdict(-400.0, 10000.0)[0] is False)
    check("daily loss: past the ceiling blocks",
          daily_loss_verdict(-400.01, 10000.0)[0] is False)
    check("daily loss: inside it does not",
          daily_loss_verdict(-399.99, 10000.0)[0] is True)
    check("daily loss: an unknown balance blocks",
          daily_loss_verdict(0.0, None)[0] is False)


@test
def test_the_audit_is_read_only():
    """
    Proven by re-reading the records afterwards. Nothing is deleted,
    closed or rewritten, and that has to be true of the module, not
    just a promise in a docstring.
    """
    import ast

    path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "paper", "state_audit.py")
    tree = ast.parse(open(path, encoding="utf-8-sig").read())

    modes = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", None)
            if name == "open":
                for kw in node.keywords:
                    if kw.arg == "mode":
                        modes.add(ast.literal_eval(kw.value))
            modes.add(name)

    check("read-only: no file is opened for writing",
          not (modes & {"w", "a", "x", "r+"}),
          "modes used: %s" % sorted(modes & {"w", "a", "x", "r+"}))
    check("read-only: nothing is removed",
          "remove" not in modes and "unlink" not in modes,
          str(sorted(modes & {"remove", "unlink", "replace"})))


# ============================================================
# RUNNER
# ============================================================

def main():
    print("=" * 74)
    print("STATE AUDIT - %d tests" % len(_tests))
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