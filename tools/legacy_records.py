"""
LEGACY RECORD MARKER - a sidecar, never an edit.
=================================================

WHAT THIS DOES
--------------

Writes `data/legacy_records.json`: a copy of every closed record written
BEFORE the ticket fix, each stamped LEGACY with the reason it is not
trustworthy. The original `data/paper_account.json` is opened read-only
and its MD5 is asserted unchanged before and after.

Nothing is rewritten, re-priced, closed or deleted. A corrupted record is
still corrupted; this makes it say so where reporting will see it.

WHY A SIDECAR AND NOT A FIELD
-----------------------------

Adding a key to the original would mean writing to the one file that
decides the balance, and the writer cannot tell an already-corrupt
record from a good one - it would stamp whatever it found. The verdict
has to come from outside, and it has to be re-derivable, so that anyone
can check the marker against the data instead of trusting it.

HOW A RECORD IS DECIDED
-----------------------

  post-fix   it carries a `position_uid`. The ticket fix gave every
             record it created one, so its presence dates the record to
             after the fix. Two of these.

  pre-fix    no `position_uid` key at all, which is every record the fix
             did not create. Nineteen of these. Legacy is the DEFAULT
             for them, not a judgement about any single one.

Each pre-fix record then collects specific flags:

  TICKET_REUSED      the same ticket number appears on another pre-fix
                     record. Seven tickets are in this state, naming two
                     or three different trades each. A close by number
                     could have hit the wrong one.
  EXIT_PRICE_OUTLIER r_multiple outside what the trade's own target and
                     stop can produce. The target is 1.5R and a stop is
                     -1.0R before slippage, so anything past 2.0R or
                     -1.5R did not come from this market. Two records
                     carry R of 5.97 and 5.84, both claiming an exit
                     ~35 points from entry when every sibling exited
                     within ~2. That is the collision writing a price no
                     sibling ever saw.
  CROSSES_FIX        a post-fix record shares this number. The overlap is
                     the boundary between the two eras, and it is
                     recorded so the collision count has no hole in it.

NONE OF THIS IS A RESULT. A legacy record's profit is not a win, a loss
or a verified close, and must never be counted as one. That is what the
marker is for.

Run with:  python tools/legacy_records.py [--check]
           --check verifies the sidecar matches the data and exits
           non-zero if it does not, without writing.
"""
import hashlib
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

ACCOUNT = os.path.join(_ROOT, "data", "paper_account.json")
SIDECAR = os.path.join(_ROOT, "data", "legacy_records.json")

# The ticket fix, and the only thing that can date a record after it.
UID_KEY = "position_uid"

# r_multiple outside this cannot come from the trade's own target or
# stop. config.MIN_REWARD_RISK is 1.5, so a target is about +1.5R, and a
# stop is -1.0R before slippage.
OUTLIER_HIGH = 2.0
OUTLIER_LOW = -1.5

REASON_NO_UID = "NO_POSITION_UID"
REASON_REUSED = "TICKET_REUSED"
REASON_OUTLIER = "EXIT_PRICE_OUTLIER"
REASON_CROSSES = "CROSSES_FIX"


def _md5(path):
    with open(path, "rb") as handle:
        return hashlib.md5(handle.read()).hexdigest().upper()


def _as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def build(account_state):
    """Classify every closed record. Pure: takes the dict, returns the marker."""
    closed = [r for r in (account_state.get("closed") or [])
              if isinstance(r, dict)]

    post_fix = [r for r in closed if r.get(UID_KEY)]
    pre_fix = [r for r in closed if not r.get(UID_KEY)]

    pre_tickets = {}
    for r in pre_fix:
        pre_tickets.setdefault(r.get("ticket"), []).append(r)
    post_tickets = {r.get("ticket") for r in post_fix}

    legacy = []
    for index, r in enumerate(pre_fix):
        reasons = [REASON_NO_UID]
        ticket = r.get("ticket")

        siblings = pre_tickets.get(ticket) or []
        if len(siblings) > 1:
            reasons.append(REASON_REUSED)

        r_multiple = _as_float(r.get("r_multiple"))
        entry = _as_float(r.get("entry"))
        exit_price = _as_float(r.get("current"))
        move = None
        if entry is not None and exit_price is not None:
            move = abs(exit_price - entry)

        if r_multiple is not None and not (
            OUTLIER_LOW <= r_multiple <= OUTLIER_HIGH
        ):
            reasons.append(REASON_OUTLIER)

        crosses_fix = ticket in post_tickets
        if crosses_fix:
            reasons.append(REASON_CROSSES)

        legacy.append({
            "index": index,
            "legacy": True,
            "ticket": ticket,
            "reasons": reasons,
            # A verbatim copy, so the marker stands alone and the reason
            # can be read against the numbers it is about.
            "record": r,
            "observed": {
                "direction": r.get("direction"),
                "lots": r.get("lots"),
                "entry": entry,
                "exit_price": exit_price,
                "move_in_price": move,
                "profit": r.get("profit"),
                "r_multiple": r_multiple,
                "exit_cost": r.get("exit_cost"),
                "close_reason": r.get("close_reason"),
            },
            # Stated on every row so no consumer can read the profit
            # without also reading that it means nothing.
            "counts_as_result": False,
            "note": (
                "Written before position_uid existed. Its profit is not a "
                "verified close and must not appear in any total."
            ),
        })

    reused_tickets = sorted(t for t, rs in pre_tickets.items() if len(rs) > 1)
    outlier_tickets = sorted(
        {row["ticket"] for row in legacy if REASON_OUTLIER in row["reasons"]}
    )

    return {
        "version": 1,
        "kind": "legacy record marker",
        "basis": (
            "A closed record is pre-fix iff it carries no position_uid. "
            "The ticket fix gave every record it created one, so the "
            "absence of the key dates the record to before the fix."
        ),
        "source": os.path.relpath(ACCOUNT, _ROOT).replace("\\", "/"),
        "counts": {
            "closed_total": len(closed),
            "post_fix": len(post_fix),
            "pre_fix_legacy": len(legacy),
            "legacy_with_reused_ticket": sum(
                1 for row in legacy if REASON_REUSED in row["reasons"]),
            "legacy_with_outlier_exit": sum(
                1 for row in legacy if REASON_OUTLIER in row["reasons"]),
            "reused_tickets": len(reused_tickets),
        },
        "reused_tickets": reused_tickets,
        "outlier_tickets": outlier_tickets,
        "post_fix_records": [
            {"ticket": r.get("ticket"), "position_uid": r.get(UID_KEY),
             "direction": r.get("direction"), "lots": r.get("lots"),
             "entry": r.get("entry"), "r_multiple": r.get("r_multiple")}
            for r in post_fix
        ],
        "legacy": legacy,
    }


def main(argv):
    check_only = "--check" in argv

    if not os.path.exists(ACCOUNT):
        print("no account file at %s" % ACCOUNT)
        return 2

    before = _md5(ACCOUNT)
    with open(ACCOUNT, encoding="utf-8") as handle:
        account_state = json.load(handle)

    marker = build(account_state)

    print("=" * 72)
    print("LEGACY RECORD MARKER")
    print("=" * 72)
    print("  source            : %s" % marker["source"])
    print("  source MD5        : %s" % before)
    print()
    print("  closed records    : %d" % marker["counts"]["closed_total"])
    print("  post-fix (has uid): %d" % marker["counts"]["post_fix"])
    print("  LEGACY (no uid)   : %d" % marker["counts"]["pre_fix_legacy"])
    print("    reused ticket   : %d records across %d tickets"
          % (marker["counts"]["legacy_with_reused_ticket"],
             marker["counts"]["reused_tickets"]))
    print("    outlier exit    : %d records, tickets %s"
          % (marker["counts"]["legacy_with_outlier_exit"],
             marker["outlier_tickets"]))
    print()

    if marker["outlier_tickets"]:
        print("  THE OUTLIER RECORDS, in full:")
        for row in marker["legacy"]:
            if REASON_OUTLIER not in row["reasons"]:
                continue
            o = row["observed"]
            print("    ticket %s %s %s lots  entry %s -> exit %s "
                  "(move %.3f)"
                  % (row["ticket"], o["direction"], o["lots"],
                     o["entry"], o["exit_price"], o["move_in_price"] or 0.0))
            print("      profit %s   R %s   exit_cost %s   reason %s"
                  % (o["profit"], o["r_multiple"], o["exit_cost"],
                     o["close_reason"]))
            print("      marked LEGACY, counts_as_result = False")
        print()

    if check_only:
        if not os.path.exists(SIDECAR):
            print("  --check: no sidecar on disk")
            return 1
        with open(SIDECAR, encoding="utf-8") as handle:
            existing = json.load(handle)
        if existing == marker:
            print("  --check: sidecar MATCHES the account file")
            return 0
        print("  --check: sidecar DIFFERS from the account file")
        return 1

    with open(SIDECAR, "w", encoding="utf-8") as handle:
        json.dump(marker, handle, indent=2)

    after = _md5(ACCOUNT)
    print("  wrote             : %s" % os.path.relpath(SIDECAR, _ROOT)
          .replace("\\", "/"))
    print()
    print("  source MD5 after  : %s" % after)
    print("  ORIGINAL UNCHANGED: %s" % (before == after))
    if before != after:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
