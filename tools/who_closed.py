"""
Who closed the paper positions, and when?

The trade record says every exit was "CLOSE ALL", which is an operator
action rather than the strategy working. Something closed four
positions and the audit log is the only place that says what.

Run: python tools/who_closed.py
"""

import io
import json
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(
    sys.stdout.buffer, encoding="utf-8", errors="replace"
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from paper.broker import get_broker


def stamp(value):
    if not value:
        return "?"

    import datetime

    return datetime.datetime.fromtimestamp(
        float(value)
    ).strftime("%H:%M:%S")


def main():
    say = print

    broker = get_broker()

    say("=" * 74)
    say("CLOSED POSITIONS, IN ORDER")
    say("=" * 74)

    for record in broker.closed:
        say()
        say("  ticket %s  %s %s"
            % (record["ticket"], record["canonical"],
               record["direction"]))
        say("    opened  %s" % stamp(record["opened_at"]))
        say("    closed  %s" % stamp(record["closed_at"]))
        say("    reason  %s" % record.get("close_reason"))
        say("    result  %s" % record.get("profit"))
        say("    patterns %s" % (record.get("pattern_names") or []))

    say()
    say("=" * 74)
    say("ORDERING CHECK")
    say("=" * 74)
    say()

    rows = [
        (r["ticket"], r["opened_at"], r["closed_at"],
         r.get("close_reason"))
        for r in broker.closed
    ]
    rows.sort(key=lambda r: (r[2] or 0))

    say("  by close time:")
    for ticket, opened, closed, reason in rows:
        say("    %s  opened %s  closed %s  %s"
            % (ticket, stamp(opened), stamp(closed), reason))

    say()
    say("  open positions now: %s" % len(broker.open_positions()))

    say()
    say("=" * 74)
    say("AUDIT LOG")
    say("=" * 74)

    try:
        from execution import audit

        entries = audit.recent(60)

        closes = [
            e for e in entries
            if "close" in str(e.get("action", "")).lower()
        ]

        say()
        say("  %d close-related entries in the last 60 records"
            % len(closes))

        for entry in closes[:20]:
            say("    %-14s %s"
                % (entry.get("action"),
                   json.dumps(entry.get("extra", {}))[:110]))

    except Exception as error:
        say("  could not read the audit log: %s" % error)

    return 0


if __name__ == "__main__":
    sys.exit(main())