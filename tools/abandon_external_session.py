"""
Record the external session's stranded position, then stop it.
====================================================================

Context
-------

Two books were running at once: the internal autopilot inside the
dashboard, and tools/paper_session.py in its own process. That was the
configuration we had already ruled out - two books means two position
sets against one apparent account, and the daily-loss governor only
ever sees one of them.

The internal book is the one that matters: the economic calendar, the
net-cost accounting and the ticket-counter repair all live on that
path. The external session goes.

Its one open position is SELL XAUUSD 0.14 at 4165.591, showing -0.39
at the last observation. Stopping the process strands it - there is no
exit, so no outcome row will ever be written for it. This records it as
what it is, an unclosed mark, rather than letting it vanish the way
the two earlier positions did.

What it does NOT do
-------------------

Close the position, invent an exit price, or adjust the internal
balance. The external book was never the governing account and its
-0.39 does not belong in the internal P&L. This writes a record so the
stranded trade is visible in the reporting, and that is all.
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

os.chdir(Path(__file__).resolve().parent.parent)
sys.path.insert(0, ".")

from external_positions_view import external_positions  # noqa: E402

ADJUSTMENTS = Path("storage/restart_adjustments.jsonl")


def stop_external_processes():
    """Kill the external session and its watcher, shim and child alike."""
    import subprocess

    script = (
        "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
        "Where-Object { $_.CommandLine -match 'paper_session|session_watch' } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", script],
                   capture_output=True, text=True)


def main():
    external = external_positions()
    open_rows = external.get("open") or []

    print()
    print("  STRANDING THE EXTERNAL BOOK")
    print("  " + "-" * 62)

    if not open_rows:
        print("    no open positions to record")
    else:
        ADJUSTMENTS.parent.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc).isoformat()

        with ADJUSTMENTS.open("a", encoding="utf-8") as handle:
            for row in open_rows:
                record = {
                    "at": now,
                    "recorded_at": now,
                    "event": "SESSION_ABANDONED_OPEN",
                    "book": "external",
                    "ticket": row.get("ticket"),
                    "canonical": row.get("canonical"),
                    "direction": row.get("direction"),
                    "lots": row.get("lots"),
                    "entry_price": row.get("entry"),
                    "stop_loss": row.get("stop_loss"),
                    "take_profit": row.get("take_profit"),
                    "mark_profit": row.get("profit"),
                    "closed": False,
                    "note": (
                        "External session stopped while this position was "
                        "open. No exit occurred; the figure is a mark at "
                        "the last observation, not a realised close."
                    ),
                }
                handle.write(json.dumps(record) + "\n")
                print("    recorded #%s %s %s %s lots  mark %s  (not closed)" % (
                    row.get("ticket"), row.get("canonical"),
                    row.get("direction"), row.get("lots"),
                    row.get("profit")))

        print()
        print("    wrote %d record(s) -> %s" % (len(open_rows), ADJUSTMENTS))

    print()
    print("  stopping external session + watcher...")
    stop_external_processes()
    print("    done")
    print()
    print("  The internal autopilot remains the only book. Its balance is")
    print("  unaffected: the external book was never the governing account.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())