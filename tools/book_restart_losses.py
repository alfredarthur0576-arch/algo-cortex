"""
Book the losses the pre-persistence restart erased.

On 2026-10-12 a restart killed tools/paper_session.py while six
correlated SELLs were open. The broker had no persistence wired in,
so the restart began a fresh account at 10,000.00 and the six
positions vanished from the record without ever being closed.

They were not orphans that never resolved. Gold rose to 4177.824 and
filled every one of them at their shared stop. Five EXIT rows survive
in logs/paper_session_trades.precooldown.jsonl; ticket 1000003's row
is missing, and its result is recoverable from the stop it was
sitting on and reconciles exactly:

    10000.00 + (-158.66 logged) + (-49.90 inferred) = 9791.44

which is the balance that session actually recorded.

Recorded as a balance reconciliation rather than as
RESTART_ORPHANED, because these were six genuine stop-outs at one
shared price. "Orphaned" would misdescribe what happened and would
hide the lesson: correlation, not a crash, is what closed them.

This lowers the account by the amount it really lost. Daily loss used
becomes 2.09% against the 3.0% limit, which is the correct figure
and the reason it is worth writing down.

Usage:  python tools/book_restart_losses.py [--dry-run]
"""

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "logs" / "paper_session_trades.precooldown.jsonl"
LEDGER = ROOT / "storage" / "restart_adjustments.jsonl"

OZ = 100.0
REASON = "RESTART_ERASED"
NOTE = (
    "Closed at a shared stop of 4177.824 when a restart began a fresh "
    "account. Correlation closed them, not a crash."
)


def load():
    if not SOURCE.exists():
        raise SystemExit(f"  source log not found: {SOURCE}")

    rows = []
    for line in SOURCE.read_text(
        encoding="utf-8", errors="ignore"
    ).splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue

    entries = {
        r["ticket"]: r for r in rows if r.get("event") == "ENTRY"
    }
    exits = {r["ticket"]: r for r in rows if r.get("event") == "EXIT"}

    return entries, exits


def build():
    entries, exits = load()

    records = []

    for ticket, entry in sorted(entries.items()):
        exit_row = exits.get(ticket)

        if exit_row:
            lots = entry.get("lots") or 0.0
            ep = entry.get("entry_price")
            xp = exit_row.get("exit_price")
            # SIGNED. abs() here turns every stop-out into a win: a
            # SELL that exits above its entry lost money, and taking
            # the magnitude of that move reports it as a gain. The
            # direction has to survive into the arithmetic.
            move = (
                (xp - ep) if entry.get("direction") == "BUY"
                else (ep - xp)
            )
            gross = move * OZ * lots
            cost = (
                (entry.get("cost_this_side") or 0.0)
                + (exit_row.get("cost_this_side") or 0.0)
            )
            net = gross - cost
            inferred = False
            reason = exit_row.get("reason")
            at = exit_row.get("at")
        else:
            # No EXIT row. The stop it was resting on was hit with the
            # rest of the basket; recompute from that stop.
            lots = entry.get("lots") or 0.0
            ep = entry.get("entry_price")
            stop = entry.get("stop_loss")
            move = (ep - stop) if entry.get("direction") == "SELL" \
                else (stop - ep)
            gross = move * OZ * lots
            net = gross
            cost = 0.0
            inferred = True
            reason = "STOP"
            at = None

        records.append({
            "at": at,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "event": "RESTART_ERASED_CLOSE",
            "ticket": ticket,
            "canonical": "XAUUSD",
            "direction": entry.get("direction"),
            "lots": lots,
            "entry": ep,
            "stop_loss": entry.get("stop_loss"),
            "take_profit": entry.get("take_profit"),
            "close_reason": reason,
            "gross": round(gross, 2),
            "cost": round(cost, 2),
            "profit": round(net, 2),
            "inferred_from_stop": inferred,
            "adjustment_reason": REASON,
            "note": NOTE,
        })

    return records


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    records = build()

    print("  ticket   dir   lots   reason      gross     cost      net")
    total = 0.0
    for r in records:
        total += r["profit"]
        flag = " (inferred)" if r["inferred_from_stop"] else ""
        print("  #%-7d %-5s %-6s %-11s %8.2f %8.2f %8.2f%s"
              % (r["ticket"], r["direction"], r["lots"],
                 r["close_reason"], r["gross"], r["cost"], r["profit"],
                 flag))

    print()
    print("  TOTAL adjustment : %+.2f USD" % total)
    print("  daily loss used  : %.2f%% of the 3.0%% limit"
          % (abs(total) / 10000.0 * 100))
    print("  headroom left    : %.2f%%"
          % (3.0 - abs(total) / 10000.0 * 100))

    if args.dry_run:
        print()
        print("  DRY RUN - nothing written")
        return

    LEDGER.parent.mkdir(parents=True, exist_ok=True)

    existing = LEDGER.read_text(encoding="utf-8").splitlines() \
        if LEDGER.exists() else []

    already = set()
    for line in existing:
        if line.strip():
            try:
                already.add(json.loads(line)["ticket"])
            except (ValueError, KeyError):
                continue

    fresh = [r for r in records if r["ticket"] not in already]

    if not fresh:
        print()
        print("  nothing new to book - these are already recorded")
        return

    with LEDGER.open("a", encoding="utf-8") as handle:
        for r in fresh:
            handle.write(json.dumps(r) + "\n")

    print()
    print("  wrote %d records -> %s" % (len(fresh), LEDGER))
    print("  run tools/session_report.py --include-adjustments to see them")


if __name__ == "__main__":
    main()