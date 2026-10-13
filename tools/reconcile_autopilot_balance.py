"""
Reconcile the internal autopilot balance against the durable ledger
====================================================================

Why this exists
---------------

On 2026-10-12 the internal paper book was found holding a starting
balance of exactly 10,000.00 with no open positions and no closed
history, while the `outcomes` table in db/algo_cortex.db held seven
closes for the same account totalling +84.84 - to the cent, the balance
the dashboard had been reporting an hour earlier.

The snapshot in data/paper_account.json had been overwritten with a
fresh account. The trade history itself was never at risk: `outcomes`
is the durable record and it still had every close, with profit, R
multiple and exit price. Only the *account* - the running balance and
the open book - was lost.

What it does
------------

Rebuilds the balance from two sources that are independent of the
snapshot:

  1. realised P&L, summed from `outcomes` for the current run
  2. an explicit, separately-stated deduction for open positions that
     were erased before they could be recorded

Point 2 is not cosmetic. Two BUY positions were open on XAUUSD at the
moment of the wipe, showing -11.61 and -10.63 at the last observation
before the process went down. They never closed, so no outcome row
exists for them. Leaving them out would flatter the account by 22.24
and, because the daily-loss governor reads the balance, would hand the
bot headroom it has not earned.

They are recorded as a MARK, not as a realised close, and the tool
says so in its output. The distinction matters: a mark can be wrong,
a realised close cannot.

Why the ticket counter is advanced
-----------------------------------

`outcomes.ticket` is not a unique key. Ticket 1000002 appears five
times in that table, and 1000003 four times, because a broker restart
used to reset the counter while the history survived. Every collision
makes the ledger ambiguous about which trade a row describes.

The counter is therefore pushed past every ticket ever issued, and my
restore-side fix in persistence.load() makes it survive future
restarts. This is a one-off repair; the persistence fix prevents
recurrence.

Usage
-----

    python tools/reconcile_autopilot_balance.py              # dry run
    python tools/reconcile_autopilot_balance.py --apply
    python tools/reconcile_autopilot_balance.py --apply --erased-mark -22.24

Refuses to run while the dashboard holds the broker, because the
running process would overwrite the corrected snapshot on its next
change. Stop the dashboard, run this, start it again.
"""

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

os.chdir(Path(__file__).resolve().parent.parent)
sys.path.insert(0, ".")

import config  # noqa: E402

# A gap larger than this between consecutive closes is treated as a
# boundary between runs. The autopilot's seven closes span 13:25-13:43;
# the preceding external-session trades stop at 10:21. Three hours
# apart, comfortably beyond the threshold.
RUN_GAP_SECONDS = 30 * 60

# Every ticket ever issued, so the repaired counter clears all of them.
TICKET_HEADROOM = 100


def current_run_outcomes(con):
    """
    The closes belonging to the most recent contiguous run.

    Taking the whole table would be wrong: it also contains the
    external session's trades and the manual tests from earlier days,
    none of which ever passed through this account. Summing all 24 rows
    would produce +3.01 and describe no account that has ever existed.
    """
    rows = list(con.execute(
        "SELECT id, ticket, closed_at, direction, profit, r_multiple, "
        "result FROM outcomes ORDER BY closed_at"))

    if not rows:
        return []

    run = [rows[-1]]
    for previous, latest in zip(reversed(rows[:-1]), reversed(rows)):
        if latest["closed_at"] - previous["closed_at"] > RUN_GAP_SECONDS:
            break
        run.append(previous)

    return list(reversed(run))


def ticket_high_water(con):
    row = con.execute("SELECT MAX(ticket) FROM outcomes").fetchone()
    ledger = row[0] if row and row[0] else 0

    snapshot = {}
    path = config.DATA_DIR / "paper_account.json"
    if path.exists():
        try:
            snapshot = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            snapshot = {}

    return max(ledger, int(snapshot.get("next_ticket") or 0))


def dashboard_alive():
    import socket

    with socket.socket() as probe:
        probe.settimeout(1.5)
        return probe.connect_ex(("127.0.0.1", 8000)) == 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true",
                        help="write the corrected snapshot")
    parser.add_argument("--erased-mark", type=float, default=0.0,
                        help="net float of positions lost before they "
                             "could be recorded, as a negative number")
    parser.add_argument("--force", action="store_true",
                        help="write even if the dashboard looks alive")
    parser.add_argument("--discard-open", action="store_true",
                        help="clear the open book. Only for a book known "
                             "to hold test debris - a planted position is "
                             "not a real trade and must not be restored "
                             "into a live account.")
    args = parser.parse_args()

    con = sqlite3.connect(str(config.DATABASE_PATH))
    con.row_factory = sqlite3.Row

    run = current_run_outcomes(con)
    realised = sum(r["profit"] for r in run)
    high_water = ticket_high_water(con)

    con.close()

    starting = 10000.0
    corrected = round(starting + realised + args.erased_mark, 2)
    next_ticket = high_water + TICKET_HEADROOM

    print()
    print("  RECONCILIATION OF THE INTERNAL PAPER ACCOUNT")
    print("  " + "-" * 62)
    print("    starting balance        %10.2f" % starting)
    print("    realised (%d closes)    %10.2f" % (len(run), realised))
    print("    erased-open mark        %10.2f   <- a mark, not a close"
          % args.erased_mark)
    print("    " + "-" * 58)
    print("    corrected balance       %10.2f" % corrected)
    print()
    print("    closes counted:")
    for r in run:
        when = datetime.fromtimestamp(
            r["closed_at"], tz=timezone.utc).strftime("%H:%M:%S")
        print("      #%-9s %s %-5s %8.2f  R %.2f  %s" % (
            r["ticket"], when, r["direction"], r["profit"],
            r["r_multiple"] or 0.0, r["result"]))
    print()
    print("    next_ticket             %10d  (clears ledger max %d)"
          % (next_ticket, high_water))
    print()

    if not args.apply:
        print("  DRY RUN - nothing written. Re-run with --apply.")
        return 0

    if dashboard_alive() and not args.force:
        print("  REFUSING: something is serving on 127.0.0.1:8000 and")
        print("  would overwrite this snapshot on its next change.")
        print("  Stop the dashboard, or pass --force.")
        return 1

    path = config.DATA_DIR / "paper_account.json"

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        data = {}

    data["starting_balance"] = starting
    data["balance"] = corrected
    data["next_ticket"] = next_ticket
    data["saved_at_iso"] = datetime.now(timezone.utc).isoformat()

    if args.discard_open:
        discarded = len(data.get("open") or [])
        data["open"] = []
        data["trades_closed"] = 0
        data["closed"] = []
        print("    discarded %d open position(s) and the closed list" % discarded)

    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(str(tmp), str(path))

    print("  WROTE %s" % path)
    print("    balance     %.2f" % corrected)
    print("    next_ticket %d" % next_ticket)
    print()
    print("  Start the dashboard to pick this up.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())