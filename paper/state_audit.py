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
TICKET_COLLISION = "TICKET_COLLISION"    # one number, two LIVE trades
LEGACY_TICKET_COLLISION = "LEGACY_TICKET_COLLISION"  # ...but both pre-fix

ALL_FINDINGS = (
    ORPHANED_ENTRY, MISSING_EXIT, DUPLICATE_EVENT, STALE_SNAPSHOT,
    UNREADABLE, MISSING_RECORD, TICKET_COLLISION, LEGACY_TICKET_COLLISION,
)

# Findings that make the account UNTRUSTWORTHY and block new entries.
#
# LEGACY_TICKET_COLLISION is deliberately NOT in here. See
# _ticket_collisions() for why: a collision that is entirely in records
# written before the ticket fix is a fact about the past, and blocking on
# it forever is how a hard block gets ignored.
BLOCKING_FINDINGS = (
    DUPLICATE_EVENT, UNREADABLE, MISSING_EXIT, TICKET_COLLISION,
)

# A session that has not written an event for this long is HISTORY.
# Not running, not holding live exposure, and not something the current
# engine's risk controls can see or act on.
#
# This is the distinction that stops an unresolved position from
# blocking trading forever while still refusing to let real exposure
# through unchecked. A position in a session dead for a day is a
# historical fact to record and display. A position in the account the
# engine is about to trade is current exposure, and that blocks.
HISTORICAL_AFTER_SECONDS = 3600

# Position states. Three, and they are not interchangeable.
OPEN = "OPEN"                    # open now, in a live session
CLOSED = "CLOSED"                # an ENTRY and an EXIT agree
UNRESOLVED = "UNRESOLVED"        # an ENTRY with no EXIT, no owner
HISTORICAL = "HISTORICAL"        # unresolved, in a session that is dead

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


def _open_rows(state):
    """The open book, whichever key this writer used for it.

    Both real writers - `data/paper_account.json` and
    `data/paper_sessions/active.json` - spell it `open`. This module used
    to read `open_positions` only, so on the real account it always saw an
    empty book.

    That was invisible while the book was genuinely empty, and the tests
    missed it because the fixtures wrote the same wrong key the reader
    wanted. So the audit had never once been pointed at a file the
    project actually produces - and an audit that cannot see the open
    book cannot check it for anything, which is exactly the check below.
    """
    if not isinstance(state, dict):
        return []
    return list(state.get("open") or state.get("open_positions") or [])


def _ticket_collisions(open_rows, closed_rows):
    """
    The same ticket number on two different trades, split by age.

    A ticket was reused because `next_ticket` was seeded from a file that
    lagged the ledger. Seven numbers each named two trades, and
    `close_position(ticket)` then resolved a CLOSE ALL to whichever it
    found first - which is how records appeared with an exit price ~35
    points from every sibling and an R of about 6 on a 1.5R target.

    The fix made `position_uid` the real identity. That stops new
    collisions but repairs no history, so this has to tell the two apart:

      BLOCKS   two OPEN positions on one number, or two records the
               ticket fix itself created (they carry a position_uid) on
               one number. That is the fault live, today, and it is the
               exact condition under which a close resolves to the wrong
               position. New entries stop.

      REPORTS  collisions confined to records written BEFORE the fix,
               which carry no position_uid. There are real ones: tickets
               1000102 and 1000103 each name two trades, and two more
               carry the +247.27 / +246.49 exits that no sibling saw.

               These are reported and counted, and they do NOT block.
               They are history, they can never be closed again, and a
               block that fires forever on a fact nobody can act on is a
               block people learn to ignore. The bot would sit paused
               against its own past with no action that could clear it.
    """
    open_tickets = [r.get("ticket") for r in open_rows if isinstance(r, dict)]
    open_tickets = [t for t in open_tickets if t is not None]

    open_collisions = sorted({t for t in open_tickets
                              if open_tickets.count(t) > 1})

    closed = [r for r in (closed_rows or []) if isinstance(r, dict)]

    # The ticket fix gave every record it created a position_uid. A record
    # without one was written before the fix existed.
    post_fix = [r for r in closed if r.get("position_uid")]
    pre_fix = [r for r in closed if not r.get("position_uid")]

    def _collide(rows):
        seen, out = {}, []
        for r in rows:
            t = r.get("ticket")
            if t is None:
                continue
            if t in seen:
                out.append(t)
            else:
                seen[t] = r
        return sorted(set(out))

    post_collisions = _collide(post_fix)

    # An open position sharing a number with a post-fix closed record is
    # the same fault one side still being live, so it blocks too.
    post_closed_tickets = {r.get("ticket") for r in post_fix}
    open_vs_closed = sorted(set(open_tickets) & post_closed_tickets)

    legacy_collisions = _collide(pre_fix)

    # A post-fix record whose number a pre-fix record already used. It
    # cannot block - the legacy side is inert - but it must still be
    # visible, or "which records collide" has a hole in it exactly where
    # the two eras meet.
    pre_fix_tickets = {r.get("ticket") for r in pre_fix}
    post_on_legacy = sorted(
        {r.get("ticket") for r in post_fix
         if r.get("ticket") in pre_fix_tickets} - {None}
    )

    blocking = sorted(set(open_collisions) | set(post_collisions)
                      | set(open_vs_closed))

    return {
        "blocking_tickets": blocking,
        "open_collisions": open_collisions,
        "post_fix_collisions": post_collisions,
        "open_vs_closed": open_vs_closed,
        "legacy_collisions": legacy_collisions,
        "post_fix_on_legacy_ticket": post_on_legacy,
        "post_fix_records": len(post_fix),
        "pre_fix_records": len(pre_fix),
    }


def _classify_positions(entries, exits, events, account_tickets, now):
    """
    Sort every position into OPEN, CLOSED, UNRESOLVED or HISTORICAL.

    The three-way distinction the recovery needs:

      OPEN       in the CURRENT account, and still listed as open.
                 Real exposure. Must be visible to the risk controls.
      CLOSED     an ENTRY and an EXIT both exist. Verified.
      UNRESOLVED an ENTRY with no EXIT, in a session that is still
                 live. Nobody owns it and the ceiling cannot see it.
                 BLOCKS.
      HISTORICAL an ENTRY with no EXIT, in a session that died. It is
                 a fact about the past, not exposure. Recorded and
                 displayed, and it does NOT block - but it is never
                 converted into a win, a loss or a verified close.
    """
    # When did this session last say anything? An absent or ancient
    # timestamp means the session is not running.
    stamps = []
    for event in events:
        if event.get("__unreadable__"):
            continue
        raw = event.get("at")
        if isinstance(raw, str):
            try:
                from datetime import datetime as _dt
                stamps.append(
                    _dt.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
                )
            except Exception:
                pass
        elif isinstance(raw, (int, float)):
            stamps.append(float(raw))

    last_event = max(stamps) if stamps else None
    session_alive = bool(
        last_event and (now - last_event) <= HISTORICAL_AFTER_SECONDS
    )

    rows = []
    for ticket in sorted(set(entries) | exits):
        entry = entries.get(ticket) or {}
        closed = ticket in exits

        if closed:
            state = CLOSED
        elif ticket in account_tickets:
            # In the CURRENT account and still listed as open. That is
            # real exposure, and the risk controls can see it - it is
            # exactly what OPEN means.
            #
            # The order of these two branches was reversed. Any position
            # the live account actually held was classified UNRESOLVED,
            # so the audit blocked EVERY entry made while ANY position was
            # open, and OPEN was a state the function could never return.
            # The docstring above describes the intended behaviour; the
            # code did not implement it. It only looked harmless while the
            # account was empty, which it was every time this ran until
            # the engine opened its own first trade.
            state = OPEN
        elif session_alive:
            state = UNRESOLVED
        else:
            state = HISTORICAL

        rows.append({
            "ticket": ticket,
            "state": state,
            "direction": entry.get("direction"),
            "lots": entry.get("lots"),
            "entry": entry.get("entry_price"),
            "stop_loss": entry.get("stop_loss"),
            "take_profit": entry.get("take_profit"),
            "opened_at": entry.get("at"),
            "exit_price": None if not closed else "recorded in the EXIT",
            "profit": None,
            "note": ("No exit exists and no process owns it. No exit "
                     "price, profit or loss is asserted."
                     if not closed else ""),
        })

    return rows, session_alive, last_event


def audit(session_trades=None, session_snapshot=None, account=None,
          now=None):
    """
    Reconcile the records. Read-only. Returns a plain dict.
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

    account_state, account_problem = _read_json(account)
    account_open = []
    account_tickets = set()
    if isinstance(account_state, dict):
        account_open = _open_rows(account_state)
        account_tickets = {
            p.get("ticket") for p in account_open if isinstance(p, dict)
        }
    elif account_problem == UNREADABLE:
        findings.append(UNREADABLE)
        detail["account_unreadable"] = True

    # ---- TICKET COLLISIONS ---------------------------------------
    #
    # A number that names two trades is what made a close resolve to the
    # wrong position. Split by age: anything the ticket fix created
    # blocks, anything it inherited is reported and left alone.
    collisions = _ticket_collisions(
        account_open,
        (account_state or {}).get("closed") if isinstance(account_state, dict)
        else [],
    )
    detail["ticket_collisions"] = collisions

    if collisions["blocking_tickets"]:
        findings.append(TICKET_COLLISION)
    if collisions["legacy_collisions"]:
        # Recorded, counted, never a block. See _ticket_collisions().
        findings.append(LEGACY_TICKET_COLLISION)

    positions, session_alive, last_event = _classify_positions(
        entries, exits, events, account_tickets, now)

    unresolved = [p for p in positions if p["state"] == UNRESOLVED]
    historical = [p for p in positions if p["state"] == HISTORICAL]
    current_open = [p for p in positions if p["state"] == OPEN]

    detail["positions"] = positions
    detail["unresolved"] = unresolved
    detail["historical"] = historical
    detail["session_alive"] = session_alive
    detail["last_event"] = last_event
    detail["account_open_count"] = len(account_open)

    if unresolved:
        findings.append(ORPHANED_ENTRY)
    if historical:
        # Visible, recorded, NOT a finding that blocks.
        detail["historical_count"] = len(historical)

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
    # know about either. This is a check about TWO SEPARATE BOOKS, so it
    # only applies when a second book was supplied.
    #
    # The internal engine has one book: `paper/trade_log.py` is the log of
    # how `paper_account.json` got into its current shape, so an open
    # position appearing in both is the normal, correct case. Treating
    # that as a duplicate blocked every entry on the freshly-journaled
    # account - the audit saw its own record and called it a second one.
    account_open = []
    if isinstance(account, dict):
        account_open = _open_rows(account)
        account_tickets = {
            p.get("ticket") for p in account_open if isinstance(p, dict)
        }
        if session_snapshot:
            known = set(entries) | exits
            shared = sorted(t for t in account_tickets if t in known)
            if shared:
                findings.append(DUPLICATE_EVENT)
                detail["tickets_in_both_books"] = shared

    consistent = not findings

    # ---- the rule -------------------------------------------------
    #
    # Two separate questions, and conflating them is what made this
    # unusable: a dead session's leftover entry blocked the live
    # engine forever, which trains you to ignore a hard block.
    #
    # CURRENT EXPOSURE must be establishable. If the account file
    # cannot be read, or it holds a position the trade log does not
    # explain, or the session that wrote the log is still live and owns
    # an unclosed entry, then entries are blocked - because the daily
    # loss ceiling, the position count and the lot cap are all
    # computed from exactly this state.
    #
    # HISTORICAL residue does not block, provided the current account
    # is verified. An entry in a session that died a day ago is a fact
    # about the past. It stays on the books as UNRESOLVED, with no
    # exit price and no profit, and it is displayed - but it is not
    # exposure this engine is about to add to.
    current_verified = True
    reasons = []

    if account_problem == UNREADABLE or not isinstance(account_state, dict):
        current_verified = False
        reasons.append(
            "the current paper account could not be read, so current "
            "exposure cannot be established"
        )

    if account_problem == MISSING_RECORD:
        current_verified = False
        reasons.append(
            "the current paper account file is absent, so current "
            "exposure cannot be established"
        )

    unaccounted = sorted(t for t in account_tickets
                         if t not in set(entries) | exits)
    if unaccounted:
        current_verified = False
        reasons.append(
            "the current account holds ticket(s) %s that no record "
            "explains" % unaccounted
        )

    if unresolved:
        current_verified = False
        reasons.append(
            "%d position(s) have an ENTRY and no EXIT in a session that "
            "is still live, so nobody owns them: %s"
            % (len(unresolved),
               ", ".join("ticket %s %s %s lots"
                         % (p["ticket"], p["direction"], p["lots"])
                         for p in unresolved))
        )

    if collisions["blocking_tickets"]:
        current_verified = False
        reasons.append(
            "ticket %s names more than one %s position, so a close by "
            "number could resolve to the wrong trade"
            % (", ".join(str(t) for t in collisions["blocking_tickets"]),
               "live" if (collisions["open_collisions"]
                          or collisions["open_vs_closed"]) else "post-fix")
        )

    for finding in findings:
        if finding in BLOCKING_FINDINGS:
            current_verified = False
            reasons.append(finding)

    may_trade = current_verified

    if may_trade and historical:
        summary = (
            "Current account verified: %d open, balance %s. %d "
            "UNRESOLVED historical position(s) are recorded and visible "
            "with no exit price, profit or loss asserted: %s"
            % (len(account_open),
               (account_state or {}).get("balance", "unknown"),
               len(historical),
               ", ".join("ticket %s %s %s lots opened %s"
                         % (p["ticket"], p["direction"], p["lots"],
                            p["opened_at"]) for p in historical))
        )
    elif may_trade:
        summary = ("Current account verified: %d open position(s). No "
                   "unresolved records." % len(account_open))
    else:
        summary = (
            "New entries blocked. " + "; ".join(reasons) + ". The "
            "daily-loss ceiling, the open-position count and the lot "
            "cap are all computed from state that could not be "
            "verified, so none of them can be trusted right now."
        )

    # Legacy collisions never block, so the summary is the ONLY place they
    # are guaranteed to be seen. Silence would read as "nothing there".
    if may_trade and collisions["legacy_collisions"]:
        summary += (
            " %d pre-fix ticket collision(s) are reported and excluded "
            "from every figure, and do not block: %s. They were written "
            "before position_uid existed, cannot be closed again, and no "
            "action can clear them."
            % (len(collisions["legacy_collisions"]),
               ", ".join(str(t) for t in collisions["legacy_collisions"]))
        )

    return {
        "checked_at": now,
        "consistent": consistent,
        "may_trade": may_trade,
        # Only the blocking findings. A historical entry is not one.
        "findings": sorted(set(findings)),
        "blocking": sorted(set(reasons)),
        "open_tickets": [p["ticket"] for p in unresolved],
        "historical_tickets": [p["ticket"] for p in historical],
        "current_exposure_verified": current_verified,
        "session_alive": session_alive,
        "detail": detail,
        "summary": summary,
    }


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