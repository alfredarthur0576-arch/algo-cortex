"""
Which closed records are results, and which are wreckage.
=======================================================

THE PROBLEM
-----------

19 of the 21 closed records in the live ledger were written BEFORE the
ticket fix, so they carry no `position_uid`. Seven of those ticket
numbers name two or three DIFFERENT trades each, because `next_ticket`
was seeded from a file that lagged the ledger. And two of them carry an
exit price ~35 points from their entry, on the same instant, while every
sibling exited within 2 points:

    ticket 1000100  SELL 0.07  4141.932 -> 4106.607   +247.27  R 5.97
    ticket 1000101  SELL 0.07  4141.820 -> 4106.607   +246.49  R 5.84

The target is 1.5R and a stop is -1.0R before slippage. R of 5.97 does
not come from this market. A close resolved to the wrong position and
wrote a price no sibling ever saw. That is 493.76 of profit that never
happened.

WHY IT IS STILL IN THE HEADLINE
------------------------------

Because `total_profit` is `balance - starting_balance`. The fabricated
493.76 is inside the balance, so it is inside every figure derived from
it - win rate, expectancy, profit factor, drawdown. Nothing downstream
can subtract it, because by then it is indistinguishable from a real
result.

THE RULE
--------

A record is a RESULT only if it can be believed. Two independent tests,
and a record must pass both:

  has a position_uid    the ticket fix gave every record it created one,
                        so the key's absence dates the record to before
                        the fix. This is the primary test and it is
                        arithmetic, not judgement.

  a believable R        |r_multiple| inside what the trade's own target
                        and stop can produce. The target is 1.5R; a stop
                        is -1.0R before slippage.

Either failing makes the record UNTRUSTWORTHY. It is reported, counted
and displayed - never deleted, never rewritten - and it is excluded
from every total.

This module only reads. It never edits a record, never re-prices one,
and never decides what a trade was worth. It says which numbers can be
believed, and leaves the believing to the caller.

Run with:  python -m paper.legacy
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(HERE)

# The field the ticket fix introduced. Its absence dates a record.
UID_KEY = "position_uid"

# A target is about +1.5R and a stop is -1.0R before slippage. Past
# these, the number did not come from this market.
OUTLIER_HIGH = 2.0
OUTLIER_LOW = -1.5

# Why a record is untrustworthy. Reported, never acted on.
NO_UID = "NO_POSITION_UID"
REUSED_TICKET = "TICKET_REUSED"
OUTLIER_EXIT = "EXIT_PRICE_OUTLIER"
CROSSES_FIX = "CROSSES_FIX"

REASONS = (NO_UID, REUSED_TICKET, OUTLIER_EXIT, CROSSES_FIX)

# Only these two condemn a record.
#
# NO_UID says the record predates the ticket fix, so nothing about its
# identity can be checked. OUTLIER_EXIT says its R is outside what its
# own target and stop can produce.
#
# REUSED_TICKET and CROSSES_FIX are REPORTED, not condemning, and the
# distinction matters. Both describe a number that more than one record
# carries - but a post-fix record is closed by uid, not by number, so
# the collision cannot have corrupted it. Ticket 1000102 names two
# pre-fix SELLs and one post-fix BUY, and that BUY is a coherent -1.01R
# stop-out that exited exactly at its stop. Condemning it for sharing a
# number with two older records would discard a real trade, which is the
# same error as counting a wrecked one.
CONDEMNING = (NO_UID, OUTLIER_EXIT)


def as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def is_post_fix(record):
    """True if the ticket fix could have written this record."""
    return bool(isinstance(record, dict) and record.get(UID_KEY))


def classify_all(closed):
    """
    Split a list of closed records into trustworthy and untrustworthy.

    Returns a dict, never a list of indices, so a caller cannot
    accidentally filter positionally against a differently ordered list.
    """
    rows = [r for r in (closed or []) if isinstance(r, dict)]
    post = [r for r in rows if is_post_fix(r)]
    pre = [r for r in rows if not is_post_fix(r)]

    pre_tickets = {}
    for r in pre:
        pre_tickets.setdefault(r.get("ticket"), []).append(r)
    pre_ticket_set = {t for t in pre_tickets if t is not None}

    untrusted = []
    overlaps = []
    for index, record in enumerate(rows):
        reasons = []
        ticket = record.get("ticket")

        if not is_post_fix(record):
            reasons.append(NO_UID)

        if len(pre_tickets.get(ticket) or []) > 1:
            reasons.append(REUSED_TICKET)

        r_multiple = as_float(record.get("r_multiple"))
        if r_multiple is not None and not (
            OUTLIER_LOW <= r_multiple <= OUTLIER_HIGH
        ):
            reasons.append(OUTLIER_EXIT)

        # A post-fix record whose number a PRE-fix record already used.
        # The legacy side is inert, so this does not make the record
        # untrustworthy on its own - it is reported so the collision is
        # not invisible where the two eras meet. It is deliberately NOT
        # a reason: a position opened by the fixed code, on a number an
        # older record also held, is still a real trade.
        crosses_fix = is_post_fix(record) and ticket in pre_ticket_set
        if crosses_fix:
            reasons.append(CROSSES_FIX)

        blocking = [r for r in reasons if r in CONDEMNING]

        if blocking:
            entry = as_float(record.get("entry"))
            exit_price = as_float(record.get("current"))
            untrusted.append({
                "index": index,
                "ticket": ticket,
                "reasons": reasons,
                "trustworthy": False,
                "profit": record.get("profit"),
                "r_multiple": r_multiple,
                "entry": entry,
                "exit_price": exit_price,
                "move_in_price": (None if entry is None or exit_price is None
                                  else abs(exit_price - entry)),
                "close_reason": record.get("close_reason"),
            })
        elif reasons:
            # Reported, but still a result.
            overlaps.append({
                "index": index,
                "ticket": ticket,
                "reasons": reasons,
                "trustworthy": True,
            })

    untrusted_indexes = {row["index"] for row in untrusted}
    trusted = [r for i, r in enumerate(rows) if i not in untrusted_indexes]

    return {
        "total": len(rows),
        "trusted": trusted,
        "untrusted": untrusted,
        "untrusted_count": len(untrusted),
        "trusted_count": len(trusted),
        "post_fix_count": len(post),
        "pre_fix_count": len(pre),
        "reused_tickets": sorted(t for t, rs in pre_tickets.items()
                                if len(rs) > 1),
        "outlier_tickets": sorted({row["ticket"] for row in untrusted
                                   if OUTLIER_EXIT in row["reasons"]}),
        "trusted_overlaps": overlaps,
    }


def _stats(records, starting_balance=None):
    """Win rate, expectancy and profit factor over a set of records."""
    rows = [r for r in (records or []) if isinstance(r, dict)]

    wins = [r for r in rows if (as_float(r.get("profit")) or 0.0) > 0]
    losses = [r for r in rows if (as_float(r.get("profit")) or 0.0) < 0]

    gross_win = sum(as_float(r.get("profit")) or 0.0 for r in wins)
    gross_loss = abs(sum(as_float(r.get("profit")) or 0.0 for r in losses))

    with_r = [as_float(r.get("r_multiple")) for r in rows]
    with_r = [r for r in with_r if r is not None]

    net = sum(as_float(r.get("profit")) or 0.0 for r in rows)

    out = {
        "count": len(rows),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(100.0 * len(wins) / len(rows), 2) if rows else None,
        "net_profit": round(net, 2),
        "total_r": round(sum(with_r), 4) if with_r else None,
        "expectancy_r": (round(sum(with_r) / len(with_r), 4)
                         if with_r else None),
        "profit_factor": (round(gross_win / gross_loss, 4)
                          if gross_loss > 0 else None),
        "gross_win": round(gross_win, 2),
        "gross_loss": round(gross_loss, 2),
    }

    if starting_balance is not None:
        out["total_profit"] = round(
            (starting_balance + net) - starting_balance, 2)

    return out


def figures(closed, starting_balance=None):
    """
    The two figures, side by side. Neither is presented alone.

    `excluding_untrusted` is the one to quote. `including_untrusted` is
    shown so the gap is visible rather than discovered later - it is the
    number the dashboard used to print, and the difference between them
    is 493.76 of profit that never happened.
    """
    split = classify_all(closed)

    return {
        "counts": {
            "closed_total": split["total"],
            "trusted": split["trusted_count"],
            "untrusted": split["untrusted_count"],
            "post_fix": split["post_fix_count"],
            "pre_fix": split["pre_fix_count"],
        },
        "excluding_untrusted": _stats(split["trusted"], starting_balance),
        "including_untrusted": _stats(
            split["trusted"] + split["untrusted"], starting_balance),
        "untrusted_records": split["untrusted"],
        "reused_tickets": split["reused_tickets"],
        "outlier_tickets": split["outlier_tickets"],
        "note": (
            "Quote `excluding_untrusted`. A record is untrustworthy when "
            "it has no position_uid - it predates the ticket fix - or "
            "when its r_multiple is outside what its own target and stop "
            "can produce. Nothing is deleted; the records are listed in "
            "`untrusted_records` with the reason for each."
        ),
    }


if __name__ == "__main__":
    import json

    path = os.path.join(_ROOT, "data", "paper_account.json")

    with open(path, encoding="utf-8") as handle:
        account = json.load(handle)

    report = figures(account.get("closed"),
                     starting_balance=account.get("starting_balance"))

    print(json.dumps({
        "counts": report["counts"],
        "excluding_untrusted": report["excluding_untrusted"],
        "including_untrusted": report["including_untrusted"],
        "reused_tickets": report["reused_tickets"],
        "outlier_tickets": report["outlier_tickets"],
    }, indent=2))
