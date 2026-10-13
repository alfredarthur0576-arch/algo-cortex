"""
Crash recovery for the out-of-process paper session.

tools/paper_session.py builds its own PaperBroker rather than using
the singleton, so the persistence wired into paper/broker.py only
ever covers the internal account. The session therefore wrote no
snapshot at all: data/paper_account.json showed balance 10000.00 and
an empty open list while the session held a live position.

This module gives the session its own snapshot, at a path that cannot
collide with the dashboard's, and rebuilds enough to put every open
position back after a crash:

    balance, realised history, ticket counter, and each open position
    with its entry, stop, target, lots and direction.

Saved atomically, so a crash mid-write leaves the previous good file
rather than a truncated one that would restore a half-built account.

Usage:
    python tools/session_recovery.py save     # snapshot the live session
    python tools/session_recovery.py restore  # rebuild from the snapshot
    python tools/session_recovery.py show
"""

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

LOGS = ROOT / "logs"
DATA = ROOT / "data" / "paper_sessions"
STATE = DATA / "active.json"

EVENTS = LOGS / "paper_session_events.jsonl"
TRADES = LOGS / "paper_session_trades.jsonl"


def read_jsonl(path):
    rows = []
    if not Path(path).exists():
        return rows
    for line in Path(path).read_text(
        encoding="utf-8", errors="ignore"
    ).splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def build():
    """The current session state, reconstructed from its own logs."""
    events = read_jsonl(EVENTS)
    trades = read_jsonl(TRADES)

    if not events:
        return None, "no session log - nothing to recover"

    exits = {}
    entries = []
    for row in trades:
        if row.get("event") == "EXIT":
            exits[row.get("ticket")] = row
        elif row.get("event") == "ENTRY":
            entries.append(row)

    last = events[-1]

    # The session logs balance and equity on every pass, so the
    # balance is the one the session itself was using rather than a
    # figure reconstructed here.
    balance = last.get("balance")
    equity = last.get("equity")
    realised = (balance or 0) - 10000.0

    def _epoch(iso):
        """
        The trade log records timestamps as ISO strings; the broker
        stores opened_at as an epoch float and persistence._rebuild
        does float() on it. Passing the string through raises
        ValueError and loses the position on restore.
        """
        if not iso:
            return time.time()
        try:
            from datetime import datetime
            return datetime.fromisoformat(iso).timestamp()
        except (TypeError, ValueError):
            return time.time()

    open_positions = []
    for entry in entries:
        if entry.get("ticket") in exits:
            continue
        open_positions.append({
            "ticket": entry.get("ticket"),
            "canonical": "XAUUSD",
            "direction": entry.get("direction"),
            "lots": entry.get("lots"),
            "entry": entry.get("entry_price"),
            "stop_loss": entry.get("stop_loss"),
            "take_profit": entry.get("take_profit"),
            "opened_at": _epoch(entry.get("at")),
            "opened_at_iso": entry.get("at"),
            "spread_charged": entry.get("spread_charged"),
            "slippage_charged": entry.get("slippage_charged"),
        })

    next_ticket = max(
        [e.get("ticket") or 0 for e in entries] + [0]
    ) + 1

    return {
        "version": 1,
        "kind": "external paper session",
        "saved_at": time.time(),
        "saved_at_iso": time.strftime("%Y-%m-%d %H:%M:%S UTC",
                                      time.gmtime()),
        "starting_balance": 10000.0,
        "balance": balance,
        "equity": equity,
        "realised": round(realised, 2),
        "floating": round((equity or 0) - (balance or 0), 2),
        "next_ticket": next_ticket,
        "open": open_positions,
        "closed_count": len(exits),
        "entries_seen": len(entries),
        "passes_seen": len(events),
        "last_pass_at": last.get("at"),
        "events_path": str(EVENTS),
        "trades_path": str(TRADES),
    }, None


def save():
    payload, error = build()
    if error:
        print(f"  NOT SAVED: {error}")
        return False

    STATE.parent.mkdir(parents=True, exist_ok=True)

    handle = tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=str(STATE.parent),
        prefix=".recovery_", suffix=".tmp", delete=False,
    )
    try:
        with handle as stream:
            json.dump(payload, stream, indent=2, default=str)
        os.replace(handle.name, STATE)
    except Exception:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
        raise

    print(f"  saved -> {STATE}")
    print(f"    saved_at   {payload['saved_at_iso']}")
    print(f"    balance    {payload['balance']}")
    print(f"    equity     {payload['equity']}")
    print(f"    open       {len(payload['open'])}")
    for p in payload["open"]:
        print(f"      #{p['ticket']} {p['direction']} {p['lots']} lots "
              f"@ {p['entry']}  SL {p['stop_loss']}  TP {p['take_profit']}")
    print(f"    next ticket {payload['next_ticket']}")
    return True


def load():
    if not STATE.exists():
        return None
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def show():
    payload = load()
    if not payload:
        print("  no recovery snapshot on disk")
        return
    print(f"  {STATE}")
    print(f"  saved_at  {payload.get('saved_at_iso')}")
    print(f"  balance   {payload.get('balance')}")
    print(f"  open      {len(payload.get('open', []))}")
    for p in payload.get("open", []):
        print(f"    #{p['ticket']} {p['direction']} {p['lots']} lots "
              f"@ {p['entry']}")


def restore_into(broker):
    """
    Put the snapshot back into a live PaperBroker.

    Called at boot only. Restoring mid-run would resurrect a position
    the session had already closed.
    """
    from paper import persistence

    payload = load()
    if not payload:
        return {"restored": False, "warnings": ["no snapshot"]}

    broker.starting_balance = float(payload["starting_balance"])
    broker.balance = float(payload["balance"])

    rebuilt = 0
    warnings = []

    for row in payload.get("open", []):
        position = persistence._rebuild(broker, row)
        if position is None:
            warnings.append(
                f"stored position #{row.get('ticket')} could not be "
                f"rebuilt and was skipped"
            )
            continue
        broker.positions[position.ticket] = position
        rebuilt += 1

    # Keep issuing fresh ticket numbers.
    try:
        broker._high_water = max(
            int(payload.get("next_ticket") or 1) - 1,
            getattr(broker, "_high_water", 0),
        )
    except Exception:
        pass

    return {"restored": True, "open_positions": rebuilt,
            "balance": round(broker.balance, 2), "warnings": warnings}


def attach(broker):
    """Persist this broker to the session snapshot on every change."""
    def _save():
        try:
            save()
        except Exception:
            pass

    broker.on_change = _save
    return _save


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "save"

    if command == "save":
        sys.exit(0 if save() else 1)
    elif command == "restore":
        from paper.broker import PaperBroker
        print("  ", restore_into(PaperBroker()))
    else:
        show()