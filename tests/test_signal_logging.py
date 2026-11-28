"""
SIGNAL LOGGING - exercised against the REAL database
====================================================

Whether the item-3 repair actually works against the real schema,
rather than only against the fake in tests/test_execution_defects.py.

A repair that passes against a stub and fails against SQLite is not a
repair, and the stub in that test file had been missing
mark_signal_taken until it was added - which is exactly the class of
bug a stub cannot catch.

This writes a marked row, reads it back, and deletes it. It places no
order, touches no paper position, and leaves the table as it found it.

Run: python tests/test_signal_logging.py
"""

import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(ROOT))

_results = {"pass": 0, "fail": 0}


def check(name, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {name}")
    else:
        _results["fail"] += 1
        print(f"  FAIL  {name}")
        if detail:
            print(f"        {detail}")


def section(title):
    print()
    print(title)
    print("-" * len(title))


print("=" * 76)
print("SIGNAL LOGGING - REAL DATABASE")
print("=" * 76)

import config
from storage.db import get_db


db = get_db()
db.connect()

check("the real storage.db.Database is in use",
      type(db).__name__ == "Database", type(db).__name__)

print(f"  database: {db.path}")

MARKER = f"__parity_probe_{int(time.time())}__"

written_id = None
historic_id = None

try:
    # ---- 1. log a signal with every field the repair fills ----
    section("1. THE REPAIRED FIELDS PERSIST")

    written_id = db.log_signal({
        "timestamp": time.time(),
        "canonical": "XAUUSD",
        "broker_symbol": "XAUUSDz",
        "timeframe": "M15",
        "direction": "SELL",
        "score": 42.0,
        "patterns": [{"name": "ENGULFING"}],
        "entry": 4195.0,
        "stop_loss": 4200.0,
        "take_profit": 4185.0,
        "risk_reward": 1.5,
        "suggested_lots": 0.1,
        "support": "4190.0",
        "resistance": "4205.0",
        "decision": "ATTEMPTED",
        "filter_status": "PASS: all session filters allowed it",
    })

    check("log_signal returned a row id", bool(written_id), str(written_id))

    row = db._query(
        "SELECT * FROM signals WHERE id = ?", (written_id,)
    )[0]

    check("filter_status is persisted, not dropped",
          row["filter_status"] == "PASS: all session filters allowed it",
          repr(row["filter_status"]))

    check("was_taken starts at 0",
          row["was_taken"] == 0, str(row["was_taken"]))

    check("decision is ATTEMPTED before the outcome is known",
          row["decision"] == "ATTEMPTED", str(row["decision"]))

    # ---- 2. a blocked outcome --------------------------------
    section("2. A REFUSED TRADE CLOSES THE LOOP")

    db.mark_signal_taken(written_id, decision="BLOCKED_BY_RISK")

    row = db._query(
        "SELECT * FROM signals WHERE id = ?", (written_id,)
    )[0]

    check("decision is corrected to what actually happened",
          row["decision"] == "BLOCKED_BY_RISK", str(row["decision"]))

    check("and was_taken is still 0, because no trade happened",
          row["was_taken"] == 0, str(row["was_taken"]))

    check("the signal is not silently dropped",
          row["id"] == written_id)

    # ---- 3. a taken outcome ----------------------------------
    section("3. AN OPENED TRADE CLOSES THE LOOP")

    db.mark_signal_taken(written_id, decision="TAKEN")

    row = db._query(
        "SELECT * FROM signals WHERE id = ?", (written_id,)
    )[0]

    check("was_taken is now 1",
          row["was_taken"] == 1, str(row["was_taken"]))

    check("decision reads TAKEN",
          row["decision"] == "TAKEN", str(row["decision"]))

    # ---- 4. the historical gap --------------------------------
    section("4. THE REPAIR IS FORWARD-ONLY")

    # A synthetic historic row, so this assertion does not depend on the
    # database happening to contain old rows.
    #
    # This check used to count every was_taken=0 row in the table and
    # assert the count was above zero. Under test isolation the database
    # is empty and the only row is the probe this test wrote and marked
    # taken, so the count was zero and the check failed - not because
    # the repair had retroactively fixed anything, but because there was
    # nothing historic to fix. On a live database it passed for the
    # opposite reason: unrelated rows existed, so it measured whether
    # the bot had run, not whether the repair was forward-only.
    #
    # What the repair promises is that mark_signal_taken touches the row
    # it is given and no other. So this writes an old-looking row that
    # was never taken, marks the probe again, and asserts the historic
    # row is still untouched. Any bulk UPDATE in the repair flips it to
    # 1 and this fails.
    historic_id = db.log_signal({
        "timestamp": time.time() - 86400,
        "canonical": "XAUUSD",
        "broker_symbol": "XAUUSDz",
        "timeframe": "M15",
        "direction": "BUY",
        "score": 55.0,
        "patterns": [],
        "entry": 4100.0,
        "stop_loss": 4090.0,
        "take_profit": 4120.0,
        "risk_reward": 2.0,
        "suggested_lots": 0.1,
        "support": "4090.0",
        "resistance": "4120.0",
        "decision": "ATTEMPTED",
        "filter_status": "historic row, never marked",
    })

    db.mark_signal_taken(written_id, decision="TAKEN")

    connection = sqlite3.connect(str(db.path))

    untaken = connection.execute(
        "SELECT COUNT(*) FROM signals WHERE was_taken = 0"
    ).fetchone()[0]

    taken = connection.execute(
        "SELECT COUNT(*) FROM signals WHERE was_taken = 1"
    ).fetchone()[0]

    no_filter = connection.execute(
        "SELECT COUNT(*) FROM signals "
        "WHERE filter_status IS NULL OR filter_status = ''"
    ).fetchone()[0]

    total = connection.execute(
        "SELECT COUNT(*) FROM signals"
    ).fetchone()[0]

    print()
    print(f"  total signals      : {total}")
    print(f"  was_taken = 0      : {untaken}")
    print(f"  was_taken = 1      : {taken}")
    print(f"  filter_status empty: {no_filter}")

    historic = connection.execute(
        "SELECT was_taken, decision FROM signals WHERE id = ?",
        (historic_id,),
    ).fetchone()

    check("historic rows are NOT retroactively fixed",
          historic is not None and historic[0] == 0,
          f"historic row was_taken={historic[0] if historic else None}; "
          "the repair must be forward-only")

    # Scoped to the row THIS test wrote.
    #
    # These two assertions used to be global - "exactly one row in the
    # whole table has was_taken=1", "every row but mine has an empty
    # filter_status". Both only held while nothing else wrote to
    # signals. With the autopilot running the bot does write rows, so
    # the counts measured whether the bot was on rather than whether
    # this repair worked, and the test failed for an unrelated reason.
    my_row = connection.execute(
        "SELECT was_taken, filter_status FROM signals WHERE id = ?",
        (written_id,),
    ).fetchone()

    check("the row this test wrote is marked as taken",
          my_row is not None and my_row[0] == 1, str(my_row))

    check("and its filter_status was written, not left empty",
          my_row is not None and (my_row[1] or "").strip() != "",
          str(my_row))

    connection.close()

    # ---- 5. the mark survives a reconnection -----------------
    section("5. THE WRITE IS A REAL COMMIT")

    db2 = get_db()
    db2.connection = None

    row = db2._query(
        "SELECT * FROM signals WHERE id = ?", (written_id,)
    )[0]

    check("the row survives a fresh connection",
          row["was_taken"] == 1, str(row["was_taken"]))

finally:
    # ---- cleanup ---------------------------------------------
    if written_id:
        db._execute("DELETE FROM signals WHERE id = ?", (written_id,))

    if historic_id:
        db._execute("DELETE FROM signals WHERE id = ?", (historic_id,))

    left = db._query(
        "SELECT COUNT(*) c FROM signals WHERE id IN (?, ?)",
        (written_id or -1, historic_id or -1),
    )[0]["c"] if True else 0

    print()
    print(f"  probe rows removed : {left == 0} (remaining: {left})")
    print("  no order was placed, no position touched.")

print()
print("=" * 76)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 76)

sys.exit(1 if _results["fail"] else 0)