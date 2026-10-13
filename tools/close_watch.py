"""
Watches the paper session for position closes and reports each one.

Reads only the session's own trade log. Never opens, never closes,
never touches the broker. Its whole job is to notice an EXIT line that
was not there last time and write it out with the net result.

Net P&L is recomputed from prices and costs. PaperBroker records
cost_this_side on both legs but does not deduct it, so the `profit` in
the log is gross and overstates every trade by its own costs.
"""

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TRADES = ROOT / "logs" / "paper_session_trades.jsonl"
OUT = ROOT / "logs" / "close_reports.txt"

OZ_PER_LOT = 100.0


def read_trades():
    rows = []
    if not TRADES.exists():
        return rows
    for line in TRADES.read_text(
        encoding="utf-8", errors="ignore"
    ).splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def report(entry, exit_row):
    lots = entry.get("lots") or 0.0
    ep, xp = entry.get("entry_price"), exit_row.get("exit_price")
    direction = entry.get("direction")

    move = (xp - ep) if direction == "BUY" else (ep - xp)
    gross = abs(move) * OZ_PER_LOT * lots

    cost = (entry.get("cost_this_side") or 0.0) + \
           (exit_row.get("cost_this_side") or 0.0)
    net = gross - cost

    stop = entry.get("stop_loss") or 0.0
    risk = abs(ep - stop) * OZ_PER_LOT * lots if stop else 0.0

    lines = [
        "=" * 66,
        f"POSITION CLOSED  {datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} UTC",
        "=" * 66,
        f"  ticket      #{entry.get('ticket')}",
        f"  direction   {direction}  {lots} lots",
        f"  entry       {ep}",
        f"  exit        {xp}          ({move:+.3f})",
        f"  reason      {exit_row.get('reason')}",
        f"  stop was    {stop}",
        f"  target was  {entry.get('take_profit')}",
        f"  opened      {entry.get('at')}",
        f"  closed      {exit_row.get('at')}",
        f"  score       {entry.get('score')}   agreement {entry.get('agreement')}",
        "",
        f"  gross       {gross:+8.2f}",
        f"  costs       {cost:8.2f}   (entry {entry.get('cost_this_side')}"
        f" + exit {exit_row.get('cost_this_side')})",
        f"  NET         {net:+8.2f}",
        f"  risk (1R)   {risk:8.2f}",
        f"  RESULT      {(net / risk if risk else 0):+8.3f} R",
        "",
        f"  balance after  {exit_row.get('balance_after')}",
        f"  equity after   {exit_row.get('equity_after')}",
        "",
    ]
    return "\n".join(lines)


def main():
    minutes = int(sys.argv[1]) if len(sys.argv) > 1 else 60

    seen = set()
    for row in read_trades():
        if row.get("event") == "EXIT":
            seen.add(row.get("ticket"))

    print(f"close-watch started, {minutes} min, "
          f"{len(seen)} already closed", flush=True)

    deadline = time.time() + minutes * 60

    while time.time() < deadline:
        trades = read_trades()
        entries = {
            r.get("ticket"): r for r in trades if r.get("event") == "ENTRY"
        }

        for row in trades:
            if row.get("event") != "EXIT":
                continue
            ticket = row.get("ticket")
            if ticket in seen:
                continue

            seen.add(ticket)
            text = report(entries.get(ticket, {}), row)
            print(text, flush=True)

            with OUT.open("a", encoding="utf-8") as handle:
                handle.write(text + "\n")

        time.sleep(15)

    print("close-watch finished", flush=True)


if __name__ == "__main__":
    main()