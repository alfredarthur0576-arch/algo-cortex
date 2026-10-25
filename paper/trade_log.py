"""
The account trade log: the ENTRY/EXIT record the state audit reconciles
=======================================================================

Why this exists
---------------
`paper/state_audit.py` refuses new entries when the live account holds a
position that no trade record explains. It was pointed at
`logs/paper_session_trades.jsonl` - the log of the EXTERNAL paper session,
a separate process that last wrote on 2026-10-12. The in-process engine has
never written a line to it.

So on 2026-10-25, the first time the engine opened positions of its own,
the audit did exactly what it was designed to do: it found tickets
1000004/1000005 in `data/paper_account.json`, found no ENTRY for them in a
log that only ever described a different bot, and blocked every subsequent
entry as STATE_CONSISTENCY.

The account was correct. The record the audit was reading was not about
this account. This module is the missing writer.

Format
------
One JSON object per line, in the shape `state_audit._tickets()` already
reads:

    {"event": "ENTRY", "ticket": 1000004, "position_uid": "...", ...}
    {"event": "EXIT",  "ticket": 1000004, "close_reason": "STOP", ...}

Design rules
------------
* The path is resolved from `config.DATA_DIR` at CALL time, beside the
  account it describes. That is the same rule `paper/persistence.py`
  follows, so `tests/_isolation.py` redirects this log exactly as it
  redirects `paper_account.json` - a test cannot append to the live log.
* Append-only, one record per line. Torn lines are tolerated by the
  audit (it counts them as UNREADABLE) rather than silently skipped.
* A write failure NEVER stops a trade. The account snapshot is written
  first; losing an audit line is bookkeeping damage, and refusing a fill
  because a file handle failed would be worse than the damage.
* `reset()` TRUNCATES. The paper broker restarts ticket numbers at
  1000001 on reset, so leaving old lines behind would hand a fresh
  position a number the log already describes as closed - the exact
  collision class the audit exists to detect.
"""
import json
import os
import time

import config

FILENAME = "paper_account_trades.jsonl"


def path(data_dir=None):
    """Where the log lives, resolved now rather than at import time."""
    base = data_dir if data_dir is not None else config.DATA_DIR
    return os.path.join(str(base), FILENAME)


def _append(row, data_dir=None):
    """Append one event. Returns True if it was written."""
    target = path(data_dir)

    try:
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)

        with open(target, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, default=str) + "\n")

        return True

    except Exception:
        # Never let a record keep a trade from happening.
        return False


def entry(position, data_dir=None):
    """Record that a position exists."""
    row = {
        "event": "ENTRY",
        "at": time.time(),
        "ticket": getattr(position, "ticket", None),
        "position_uid": getattr(position, "position_uid", None),
        "canonical": getattr(position, "canonical", None),
        "direction": getattr(position, "direction", None),
        "lots": getattr(position, "lots", None),
        "entry": getattr(position, "entry", None),
        "stop_loss": getattr(position, "stop_loss", None),
        "take_profit": getattr(position, "take_profit", None),
        "opened_at": getattr(position, "opened_at", None),
        "origin": getattr(position, "origin", None),
        "profile": getattr(position, "profile", None),
        "session": getattr(position, "session", None),
        "signal_id": getattr(position, "signal_id", None),
    }

    return _append(row, data_dir)


def exit(record, data_dir=None):
    """Record that a position has closed. `record` is the closed dict."""
    row = {
        "event": "EXIT",
        "at": time.time(),
        "ticket": record.get("ticket"),
        "position_uid": record.get("position_uid"),
        "canonical": record.get("canonical"),
        "direction": record.get("direction"),
        "lots": record.get("lots"),
        "entry": record.get("entry"),
        "exit": record.get("current"),
        "close_reason": record.get("close_reason"),
        "closed_by": record.get("closed_by"),
        "profit": record.get("profit"),
        "closed_at": record.get("closed_at"),
    }

    return _append(row, data_dir)


def ensure(data_dir=None):
    """Create an empty log if there is none, so absence is not the default.

    An absent log and a cleared log would otherwise look the same to a
    reader. A fresh account says "no events yet" explicitly.
    """
    target = path(data_dir)

    try:
        if not os.path.exists(target):
            parent = os.path.dirname(target)
            if parent:
                os.makedirs(parent, exist_ok=True)
            open(target, "a", encoding="utf-8").close()

        return True

    except Exception:
        return False


def reset(data_dir=None):
    """Truncate the log, because the ledger it describes was cleared."""
    target = path(data_dir)

    try:
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)

        with open(target, "w", encoding="utf-8"):
            pass

        return True

    except Exception:
        return False


def events(data_dir=None):
    """Read the log back. Used by tests and by reconciliation tooling."""
    target = path(data_dir)
    rows = []

    try:
        with open(target, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:
                    rows.append({"__unreadable__": True})
    except Exception:
        return rows

    return rows
