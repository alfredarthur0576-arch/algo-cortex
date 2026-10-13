"""
What has the bot actually traded?

Reads the live activity record from the running server.

Run: python tools/watch_trades.py
"""

import io
import json
import sys
import urllib.request
from pathlib import Path

sys.stdout = io.TextIOWrapper(
    sys.stdout.buffer, encoding="utf-8", errors="replace"
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

BASE = "http://127.0.0.1:8000"


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=20) as response:
        return json.loads(response.read().decode())


def money(value):
    n = float(value or 0)
    return f"{n:+.2f}"


def main():
    say = print

    activity = get("/api/paper/activity")
    summary = activity["summary"]
    autopilot = activity["autopilot"]

    say("=" * 78)
    say("ALgO-CORTEX  -  LIVE TRADE ACTIVITY")
    say("=" * 78)

    say()
    say(f"  switch        {autopilot['label']}")
    say(f"  state         {autopilot['state']}")
    say(f"  threshold     {autopilot['threshold']}")
    say(f"  detail        {autopilot['detail']}")

    say()
    say("-" * 78)
    say("OPEN POSITIONS")
    say("-" * 78)

    if not activity["open"]:
        say("  none")

    for row in activity["open"]:
        tag = "" if row["source"] == "bot" else "  [MANUAL]"

        say()
        say("  %s  %s%s" % (row["label"], row["direction"], tag))
        say("    %s lots @ %s" % (row["lots"], row["entry"]))
        say("    stop     %s" % (row["stop_loss"] or "none"))
        say("    target   %s" % (row["take_profit"] or "none"))
        say("    now      %s" % row["current"])
        say("    P/L      %s   %s pips   R %s"
            % (money(row["profit"]), row["profit_pips"],
               row.get("r_multiple")))
        say("    range    MFE %s / MAE %s pips"
            % (row["mfe"], row["mae"]))

    say()
    say("-" * 78)
    say("CLOSED")
    say("-" * 78)

    if not activity["closed"]:
        say("  none yet. A position closes when price reaches its stop")
        say("  or its target, whichever comes first.")

    for row in activity["closed"]:
        tag = "" if row["source"] == "bot" else "  [MANUAL]"

        say()
        say("  %s  %s%s" % (row["label"], row["direction"], tag))
        say("    %s -> %s" % (row["entry"], row["exit"]))
        say("    closed   %s" % (row["reason"] or "?"))
        say("    result   %s   %s pips   R %s"
            % (money(row["profit"]), row["profit_pips"],
               row.get("r_multiple")))
        say("    held     %ss" % row["duration_seconds"])

    say()
    say("=" * 78)
    say("THE RECORD")
    say("=" * 78)
    say()
    say("  open now          %s" % summary["open_count"])
    say("  bot trades closed %s" % summary["bot_closed"])
    say("  manual closed     %s" % summary["manual_closed"])
    say("  wins / losses     %s / %s"
        % (summary["wins"], summary["losses"]))
    say("  win rate          %s"
        % ("no closed trades yet" if summary["win_rate"] is None
           else f"{summary['win_rate']}%"))
    say("  net realised      %s" % money(summary["net"]))
    say("  balance           %.2f" % summary["balance"])
    say("  equity            %.2f" % summary["equity"])
    say("  floating          %s" % money(summary["floating"]))
    say()
    say("=" * 78)

    return 0


if __name__ == "__main__":
    sys.exit(main())