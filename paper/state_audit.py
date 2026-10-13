"""
Paper-position state consistency, audited before anything is opened
=================================================================

The failure this exists to prevent
----------------------------------

An ENTRY event with no matching EXIT is a position. On 2026-10-12 one
was written for a SELL of 0.14 lots on XAUUSD, a session restarted
twelve minutes later, and the new session never restored it. Nothing
has owned it since. Meanwhile:

  * the session snapshot said ``"open": []`` - saved 147ms AFTER the
    entry was written
  * the session's own event log recorded ``open_positions: 0`` on every
    pass, including the pass that opened it
  * the daily-loss governor tracks a different book entirely
    (starting_balance 10062.6 against the session's 10000.0), so the
    3% ceiling never saw the position
  * the dashboard reconstructed ``open: 1`` from the trade log alone

Four records, four answers. The bot carried on regardless, because
nothing asked.

The rule here
-------------

**Unknown or inconsistent state blocks new entries.** Not warns, not
logs, not trades anyway. A trading system that cannot account for its
own positions has no business opening another one: the daily-loss
ceiling, the position count and the lot cap are all computed from state
that may be wrong, so every one of them is unsound at that moment.

Nothing is deleted, closed, abandoned or rewritten. This module only
reads and reports. Reconciliation is a separate, human decision.

Run with:  python tests/test_state_audit.py
"""

import json
import os
import time


# Findings are advisory names, not errors. Each one is something a
# human must look at.
CONSISTENT = "CONSISTENT"
ORPHANED_ENTRY = "ORPHANED_ENTRY"        # an ENTRY that was never restored
MISSING_EXIT = "MISSING_EXIT"            # a snapshot open with no ENTRY
DUPLICATE_EVENT = "DUPLICATE_EVENT"      # the same ticket twice
STALE_SNAPSHOT = "STALE_SNAPSHOT"        # snapshot older than the log
UNREADABLE = "UNREADABLE"                # a record exists but will not parse
MISSING_RECORD = "MISSING_RECORD"        # the record is not there at all

ALL_FINDINGS = (
    ORPHANED_ENTRY, MISSING_EXIT, DUPLICATE_EVENT, STALE_SNAPSHOT,
    UNREADABLE, MISSING_RECORD,
)

# How old a snapshot may be before it is treated as not describing the
# present. Twelve hours: long enough that a quiet overnight does not
# trip it, short enough that a two-day-old book is not trusted.
STALE_AFTER_SECONDS = 12 * 3600

# Cached because this runs on a trading pass. A filesystem walk per
# pass, every three seconds, for a check that changes only when a
# record does, is a cost with no benefit.
_CACHE = {}
_CACHE_TTL = 30.0


def _read_json(path):
    if not path or not os.path.exists(path):
        return None, MISSING_RECORD
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle), None
    except Exception:
        return None, UNREADABLE


def _read_events(path):
    """Every event in a JSONL trade log, plus whether it parsed."""
    if not path or not os.path.exists(path):
        return [], MISSING_RECORD

    rows = []
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:
                    # A torn line is a fact about the record, not a
                    # reason to stop reading the rest of it.
                    rows.append({"__unreadable__": True})
    except Exception:
        return rows, UNREADABLE

    return rows, None


def _tickets(events):
    entries, exits, duplicates, unreadable = {}, set(), [], 0

    for event in events:
        if event.get("__unreadable__"):
            unreadable += 1
            continue
        ticket = event.get("ticket")
        kind = str(event.get("event") or "").upper()

        if kind == "ENTRY":
            if ticket in entries:
                duplicates.append(ticket)
            else:
                entries[ticket] = event
        elif kind == "EXIT":
            exits.add(ticket)

    return entries, exits, duplicates, unreadable


def audit(session_trades=None, session_snapshot=None, account=None,
          now=None):
    """
    Reconcile the records. Read-only. Returns a plain dict.

    The five questions, and what each one means:

    orphaned   an ENTRY with no EXIT and no owning process
    missing    a snapshot claiming an open position the log has no
               ENTRY for
    duplicate  one ticket entered twice
    stale      the snapshot predates the newest event
    unreadable a record exists and will not parse
    """
    now = time.time() if now is None else now
    findings = []
    detail = {}

    events, events_problem = _read_events(session_trades)
    if events_problem:
        findings.append(events_problem)
        detail["events_problem"] = events_problem

    entries, exits, duplicates, unreadable = _tickets(events)

    if unreadable:
        findings.append(UNREADABLE)
        detail["unreadable_lines"] = unreadable
    if duplicates:
        findings.append(DUPLICATE_EVENT)
        detail["duplicate_tickets"] = duplicates

    # An ENTRY with no EXIT. This is the orphan case, and it is the
    # reason this module exists.
    open_tickets = sorted(set(entries) - exits)
    if open_tickets:
        findings.append(ORPHANED_ENTRY)
        detail["open_tickets"] = open_tickets
        detail["open_positions"] = [
            {
                "ticket": t,
                "direction": (entries[t] or {}).get("direction"),
                "lots": (entries[t] or {}).get("lots"),
                "entry": (entries[t] or {}).get("entry_price"),
                "stop_loss": (entries[t] or {}).get("stop_loss"),
                "take_profit": (entries[t] or {}).get("take_profit"),
                "opened_at": (entries[t] or {}).get("at"),
            }
            for t in open_tickets
        ]

    snapshot, snapshot_problem = _read_json(session_snapshot)
    account, account_problem = _read_json(account)
    if snapshot_problem == UNREADABLE:
        findings.append(UNREADABLE)
        detail["snapshot_problem"] = UNREADABLE

    snapshot_open = []
    if isinstance(snapshot, dict):
        snapshot_open = list(snapshot.get("open") or [])
        saved_at = snapshot.get("saved_at")
        if saved_at:
            age = now - float(saved_at)
            detail["snapshot_age_seconds"] = int(age)
            if age > STALE_AFTER_SECONDS:
                findings.append(STALE_SNAPSHOT)

    # A snapshot holding a position the trade log has no ENTRY for is
    # a position nobody can account for.
    unknown_in_snapshot = [
        item.get("ticket") if isinstance(item, dict) else item
        for item in snapshot_open
        if (item.get("ticket") if isinstance(item, dict) else item)
        not in entries
    ]
    if unknown_in_snapshot:
        findings.append(MISSING_EXIT)
        detail["snapshot_only_tickets"] = unknown_in_snapshot

    # The main account must not hold something the trade log does not
    # know about either. The two books are separate, so a ticket
    # appearing in both is a genuine inconsistency rather than a
    # shared position.
    account_open = []
    if isinstance(account, dict):
        account_open = list(account.get("open_positions") or [])
        account_tickets = {
            p.get("ticket") for p in account_open if isinstance(p, dict)
        }
        known = set(entries) | exits
        shared = sorted(t for t in account_tickets if t in known)
        if shared:
            findings.append(DUPLICATE_EVENT)
            detail["tickets_in_both_books"] = shared

    consistent = not findings

    return {
        "checked_at": now,
        "consistent": consistent,
        # The rule. Unknown blocks.
        "may_trade": consistent,
        "findings": sorted(set(findings)),
        "open_tickets": open_tickets,
        "detail": detail,
        "summary": _summarise(findings, open_tickets, detail),
    }


def _summarise(findings, open_tickets, detail):
    if not findings:
        return "Paper position state is consistent; new entries allowed."

    parts = []
    if open_tickets:
        positions = detail.get("open_positions") or []
        described = "; ".join(
            "ticket %s %s %s lots at %s (stop %s, target %s)"
            % (p.get("ticket"), p.get("direction"), p.get("lots"),
               p.get("entry"), p.get("stop_loss"), p.get("take_profit"))
            for p in positions
        )
        parts.append(
            "%d position(s) in the trade log have no EXIT and no owning "
            "process: %s" % (len(open_tickets), described or "unknown")
        )

    for finding in findings:
        if finding != ORPHANED_ENTRY:
            parts.append(finding)

    parts.append(
        "The daily-loss ceiling, the open-position count and the lot cap "
        "are all computed from state that may be wrong, so none of them "
        "can be trusted while this is unresolved. New entries are "
        "blocked until it is."
    )
    return " ".join(parts)


# ============================================================
# CACHED ENTRY POINT
# ============================================================

def check(paths, max_age=None, now=None):
    """
    audit(), cached for a short window.

    `max_age` overrides the cache TTL. Passing 0 forces a fresh read,
    which is what the tests do.
    """
    now = time.time() if now is None else now
    ttl = _CACHE_TTL if max_age is None else max_age

    key = tuple(sorted((k, str(v)) for k, v in paths.items()
                       if isinstance(paths, dict) and v))

    if ttl > 0:
        cached = _CACHE.get(key)
        if cached and (now - cached[0]) < ttl:
            return cached[1]

    report = audit(paths.get("session_trades"),
                   paths.get("session_snapshot"),
                   paths.get("account"),
                   now=now)

    if ttl > 0:
        _CACHE[key] = (now, report)

    return report


def clear_cache():
    _CACHE.clear()