"""
Paper account persistence
=========================

The paper broker is an in-memory singleton. Everything it holds dies
with the process, which makes a multi-week paper run impossible to
observe: the balance resets to the starting figure, open positions
vanish, and the only thing left to review is whatever SQLite happened
to record. A restart in the middle of a position is worse than a
restart with no position, because the position is neither open nor
closed and the record of it is incomplete.

This module closes that gap. It writes the account to a small JSON file
and reads it back at boot, following the pattern risk.governor already
uses for the same problem. Reusing a proven approach beats inventing a
second one.

What survives
-------------

  balance, realised P/L, open positions, excursion tracking, and the
  ticket counter

What does not, and why
----------------------

  nothing about market data. Prices are re-fetched, not stored.

Open positions are restored and then re-marked to market before
anything else touches them, so a position that was stopped out while
the process was down closes at its stop rather than sitting there
looking healthy. That case is reported rather than quietly absorbed:
an exit nobody saw is exactly the kind of thing that makes a paper
record untrustworthy later.

Writes are atomic. A crash mid-write leaves the previous good snapshot
intact, because a truncated state file that reads as a fresh account is
worse than no persistence at all.
"""

import json
import os
import tempfile
import time
from pathlib import Path

import config

STATE_FILE = "paper_account.json"

# Bounded, because an unbounded journal turns into an unreadable file
# and the performance metrics are computed from the database anyway.
MAX_CLOSED_RETAINED = 500


def state_path(root=None):
    """Where the snapshot lives."""
    base = Path(root or config.DATA_DIR)

    return base / STATE_FILE


# ============================================================
# SERIALISATION
# ============================================================

def position_to_dict(position):
    """One open position as plain data."""
    return {
        "ticket": position.ticket,
        "canonical": position.canonical,
        "direction": position.direction,
        "lots": position.lots,
        "entry": position.entry,
        "stop_loss": position.stop_loss,
        "take_profit": position.take_profit,
        "opened_at": position.opened_at,
        "spread": position.spread,
        "slippage": position.slippage,
        "pattern_names": list(position.pattern_names or []),
        "signal_id": position.signal_id,
        "current": position.current,
        "max_favourable": position.max_favourable,
        "max_adverse": position.max_adverse,
        # Survives a restart with the position. A tag lost on reload
        # would silently reclassify a manual trade as the bot's, which
        # is the exact confusion the tag exists to prevent.
        "origin": getattr(position, "origin", "bot"),
    }


def snapshot(broker):
    """
    The whole account as plain data.

    Written on every mutation, so it must be cheap and must never
    raise. Storage errors are swallowed by the caller rather than
    here, because a broker that refuses to trade because a file handle
    failed is worse than one that trades and loses its history.
    """
    return {
        "version": 1,
        "saved_at": time.time(),
        "saved_at_iso": time.strftime("%Y-%m-%d %H:%M:%S"),
        "starting_balance": broker.starting_balance,
        "balance": broker.balance,
        "leverage": broker.leverage,
        "next_ticket": broker._tickets_peek()
        if hasattr(broker, "_tickets_peek") else None,
        "open": [
            position_to_dict(p) for p in broker.open_positions()
        ],
        "closed": list(broker.closed[-MAX_CLOSED_RETAINED:]),
        "trades_closed": len(broker.closed),
    }


# ============================================================
# WRITE
# ============================================================

def save(broker, root=None):
    """
    Write the account. Returns True on success, False on failure.

    Atomic via a temporary file in the same directory followed by a
    rename, so the snapshot on disk is always a complete one.
    """
    path = state_path(root)

    try:
        path.parent.mkdir(parents=True, exist_ok=True)

        payload = json.dumps(snapshot(broker), default=str, indent=2)

        handle = tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=str(path.parent),
            prefix=".paper_", suffix=".tmp", delete=False,
        )

        try:
            with handle as stream:
                stream.write(payload)

            os.replace(handle.name, path)

        except Exception:
            try:
                os.unlink(handle.name)
            except OSError:
                pass

            raise

        return True

    except Exception:
        # A failed snapshot must never stop a trade. Losing the history
        # is bad; refusing to trade because of a file handle is worse.
        return False


# ============================================================
# READ
# ============================================================

def load(broker, root=None):
    """
    Restore an account from disk.

    Returns a summary describing what was restored, including anything
    that looked wrong. A caller that cannot tell whether the restore
    succeeded will happily go on to report a fresh account as a
    restored one.
    """
    path = state_path(root)

    summary = {
        "restored": False,
        "path": str(path),
        "balance": None,
        "open_positions": 0,
        "closed_retained": 0,
        "warnings": [],
    }

    if not path.exists():
        summary["warnings"].append(
            "No snapshot on disk. Starting a fresh paper account."
        )

        return summary

    try:
        data = json.loads(path.read_text(encoding="utf-8"))

    except (OSError, ValueError) as error:
        summary["warnings"].append(
            f"Snapshot could not be read ({error}). Starting fresh; "
            "the file has been left alone for inspection."
        )

        return summary

    if data.get("version") != 1:
        summary["warnings"].append(
            f"Unknown snapshot version {data.get('version')!r}. "
            "Starting fresh."
        )

        return summary

    starting = data.get("starting_balance")

    if not isinstance(starting, (int, float)):
        starting = config.PAPER_STARTING_BALANCE

        summary["warnings"].append(
            "Snapshot had no usable starting balance; using the "
            "configured figure."
        )

    broker.starting_balance = float(starting)
    broker.balance = float(data.get("balance", starting))

    leverage = data.get("leverage")

    if isinstance(leverage, (int, float)) and leverage > 0:
        broker.leverage = int(leverage)

    closed = data.get("closed")

    if isinstance(closed, list):
        broker.closed = list(closed)
        summary["closed_retained"] = len(broker.closed)

    restored = 0

    for row in data.get("open") or []:
        position = _rebuild(broker, row)

        if position is None:
            summary["warnings"].append(
                "A stored position could not be rebuilt and was "
                "skipped. It is absent from the account rather than "
                "silently zeroed."
            )

            continue

        # ---- UID BACKFILL ---------------------------------------
        #
        # A position saved before position_uid existed comes back
        # without one, so it has no identity: uid-based closing cannot
        # find it, and the open book - now keyed by uid - could not
        # hold it at all.
        #
        # A uid is minted here, and a FRESH ticket is issued, because
        # the stored number may already name a closed record - which is
        # the collision this whole change exists to end. The original
        # is kept in ticket_alias, so nothing about the position is
        # lost and the collision stays visible rather than being
        # quietly papered over.
        from paper.broker import _ensure_uid, _reissue_ticket

        _ensure_uid(position)
        _reissue_ticket(broker, position)

        broker.positions[position.position_uid] = position
        restored += 1

    if restored:
        summary["open_positions"] = restored

    # Restore the ticket counter.
    #
    # snapshot() has always saved next_ticket and load() has always
    # ignored it, so every restart began again at 1000001 and reissued
    # ticket numbers that already existed in the closed history. Two
    # different trades then carried the same ticket, and a journal
    # row, a dashboard row and a close-by-ticket could not be told
    # apart. Observed live: a closed #1000002 at +11.61 and an open
    # #1000002 at -11.61 in the same account at the same time.
    #
    # Never go backwards. If the counter is already past the stored
    # value, whatever issued those tickets did so more recently than
    # the snapshot was written.
    stored_next = data.get("next_ticket")

    if isinstance(stored_next, int) and stored_next > 0:
        current = getattr(broker, "_high_water", 0)

        broker._high_water = max(current, stored_next - 1)
        summary["next_ticket"] = broker._tickets_peek()

        if stored_next - 1 > current:
            summary.setdefault("warnings", []).append(
                f"Ticket counter advanced from {current} to "
                f"{stored_next - 1} so restored history is not reissued."
            )

    summary["balance"] = round(broker.balance, 2)
    summary["restored"] = True

    return summary


def _rebuild(broker, row):
    """
    Rebuild one position from stored data.

    Returns None rather than a half-built object. A position missing
    its stop or entry is not a position, and carrying one forward would
    put an unbounded risk into the account.
    """
    from paper.broker import PaperPosition

    try:
        entry = float(row["entry"])
        lots = float(row["lots"])
        ticket = int(row["ticket"])
        direction = str(row["direction"])

    except (KeyError, TypeError, ValueError):
        return None

    if lots <= 0 or entry <= 0:
        return None

    if direction not in ("BUY", "SELL"):
        return None

    def optional(key):
        value = row.get(key)

        if value in (None, ""):
            return None

        try:
            return float(value)

        except (TypeError, ValueError):
            return None

    return PaperPosition(
        ticket=ticket,
        canonical=row.get("canonical"),
        direction=direction,
        lots=lots,
        entry=entry,
        stop_loss=optional("stop_loss"),
        take_profit=optional("take_profit"),
        opened_at=float(row.get("opened_at") or time.time()),
        spread=float(row.get("spread") or 0),
        slippage=float(row.get("slippage") or 0),
        pattern_names=row.get("pattern_names") or [],
        signal_id=row.get("signal_id"),
        # Defaults to "bot" for snapshots written before the tag
        # existed, which is correct: every position in those files was
        # opened by the autopilot.
        origin=row.get("origin") or "bot",
    )


# ============================================================
# REMARK AFTER A RESTART
# ============================================================

def remark_after_restart(broker, quotes):
    """
    Re-price restored positions and close any whose stop was crossed
    while the process was down.

    Returns what happened, including the exits. An exit that occurred
    while nothing was watching is exactly the event a paper record
    must not lose, so each one is named rather than folded into a
    count.

    This is only ever called after a restore, never during normal
    operation, because during normal operation broker.update() has
    already been checking stops on every tick.
    """
    outcomes = []

    for position in broker.open_positions():
        price = (quotes or {}).get(position.canonical)

        if price is None:
            outcomes.append({
                "ticket": position.ticket,
                "canonical": position.canonical,
                "action": "unpriced",
                "detail": (
                    "No quote was available at restart, so this "
                    "position is still open at its last stored price."
                ),
            })

            continue

        position.current = float(price)

        breached = (
            position.stop_loss is not None
            and (
                (position.direction == "BUY" and price <= position.stop_loss)
                or (position.direction == "SELL" and price >= position.stop_loss)
            )
        )

        if breached:
            record = broker._close(
                position, position.stop_loss, "STOP", slip=False,
            )

            outcomes.append({
                "ticket": position.ticket,
                "canonical": position.canonical,
                "action": "stopped",
                "exit_price": record.get("close_price"),
                "profit": record.get("profit"),
                "detail": (
                    "The stop was reached while the server was not "
                    "running. Closed at the stop rather than left open."
                ),
            })

            continue

        outcomes.append({
            "ticket": position.ticket,
            "canonical": position.canonical,
            "action": "reopened",
            "current": position.current,
            "detail": "Restored and re-marked to the current price.",
        })

    return outcomes


# ============================================================
# STATUS
# ============================================================

def status(broker, root=None):
    """Whether a snapshot exists, for the dashboard."""
    path = state_path(root)

    return {
        "path": str(path),
        "exists": path.exists(),
        "bytes": path.stat().st_size if path.exists() else 0,
        "balance": round(broker.balance, 2),
        "open_positions": len(broker.open_positions()),
        "closed_retained": len(broker.closed),
        "note": (
            "The paper account is written to disk on every change, so "
            "balance, open positions and realised results survive a "
            "restart."
        ),
    }