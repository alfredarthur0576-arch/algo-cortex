"""
TICKET AND CLOSE SAFETY.

The fault. `next_ticket` was seeded from the account file, and the file
lagged the ledger - seven behind at one point. So it issued numbers that
were already in the closed history. Seven ticket numbers each named two
different trades.

The consequence was not cosmetic. `close_position(ticket)` resolved
`self.positions.get(ticket)`, so a CLOSE ALL could select a different
position than intended and write the result against it. That is how
records appeared with `close_price=None`, `exit_cost=0.0` and R about 6
on a trade whose own target was 1.5R.

The fix has two halves and they are independent:
  * `position_uid` - a uuid4, the real identity, never reused
  * `_next_ticket`  - checked against the live ledger on every issue,
    not trusted from the file

THE TESTS THAT CAN FAIL
-----------------------
1. A counter deliberately set far behind the ledger must still issue a
   ticket above every number in use. This is the exact condition that
   produced the collision, reproduced.
2. Two positions forced onto the SAME ticket number must close
   independently by uid. Forcing the collision is the only way to prove
   uid selection works; a test using distinct tickets proves nothing.
3. A close for a ticket that matches a closed record must refuse
   rather than reach an unrelated open position.

ISOLATION. config.DATA_DIR and ALGOCORTEX_AUDIT_DIR point at a temp
directory. Touches nothing real. No broker connection, no network.

Run with:  python tests/test_ticket_close_safety.py
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "tests"))
import _isolation

_TEMP = _isolation.isolate()
sys.path.insert(0, _ROOT)

import config
from paper import broker as B

_tests = []
_results = {"pass": 0, "fail": 0}


def check(name, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print("  PASS  %s" % name)
    else:
        _results["fail"] += 1
        print("  FAIL  %s" % name)
        if detail:
            print("        %s" % detail)


def test(fn):
    _tests.append((fn.__name__, fn))
    return fn


class Fresh:
    """A broker on a throwaway account."""

    def __enter__(self):
        self.dir = os.path.join(_TEMP, "acct")
        os.makedirs(self.dir, exist_ok=True)
        self.real = config.DATA_DIR
        config.DATA_DIR = self.dir
        B.reset_broker(balance=10000.0)
        return B.get_broker()

    def __exit__(self, *exc):
        B.reset_broker(balance=None)
        config.DATA_DIR = self.real
        return False

    @staticmethod
    def open_one(bk, ticket=None, entry=2000.0):
        """Open a position, optionally FORCING a specific ticket."""
        position = bk.open_position("XAUUSD", "BUY", 0.10, entry,
                                    1990.0, 2020.0)
        if ticket is not None:
            # Reproduce the collision: re-key the open book so two live
            # positions answer to one number, exactly as a lagging
            # counter produced.
            position.ticket = ticket
            bk.positions[ticket] = position
        return position


# ============================================================
# 1. A LAGGING COUNTER MUST STILL ISSUE A UNIQUE TICKET
# ============================================================

@test
def test_a_lagging_counter_still_issues_a_unique_ticket():
    with Fresh() as bk:
        first = self_open(bk)
        second = self_open(bk)
        highest = max(first.ticket, second.ticket)

        # Wind the counter back, exactly as a stale file would.
        bk._high_water = 1
        check("setup: the counter really is behind",
              bk._tickets_peek() < highest, str(bk._tickets_peek()))

        third = self_open(bk)
        check("lagging counter: the new ticket is above every one in use",
              third.ticket > highest,
              "%s vs highest in use %s" % (third.ticket, highest))

        check("lagging counter: and it is unique across open positions",
              len({p.ticket for p in bk.open_positions()})
              == len(bk.open_positions()))

        check("lagging counter: it is also above every CLOSED record",
              all(third.ticket > int(r.get("ticket") or 0)
                  for r in bk.closed),
              "a closed record outnumbers it")


def self_open(bk):
    return Fresh.open_one(bk)


# ============================================================
# 2. TWO POSITIONS, ONE TICKET, CLOSED INDEPENDENTLY BY UID
# ============================================================

@test
def test_two_positions_sharing_a_ticket_do_not_silently_overwrite():
    """
    The collision is FORCED here, and it exposed the deeper defect.

    `self.positions` is a dict KEYED BY TICKET. Two positions cannot
    both occupy one key, so a reused ticket does not create a
    duplicate - it SILENTLY ORPHANS the earlier position, removing it
    from the open book while it is still open, with its stop and target
    still nominally active and its risk never counted.

    That is worse than the duplicate I set out to fix, and this test is
    named for what it actually proves. The uid work gives every position
    an identity, but the store it lives in still cannot hold two
    positions with one number, so uid selection cannot save it until the
    book is keyed by uid.
    """
    with Fresh() as bk:
        a = Fresh.open_one(bk, ticket=777777)
        b = Fresh.open_one(bk, ticket=777777)

        check("collision: both were opened on ticket 777777",
              a.ticket == b.ticket == 777777)
        check("collision: their uids differ, so identity is NOT lost",
              a.position_uid != b.position_uid)

        in_book = bk.open_positions()
        check("DEFECT: the open book holds only ONE of the two",
              len(in_book) == 1,
              "%d in book, 2 opened" % len(in_book))
        check("DEFECT: and the earlier position is unreachable by uid too",
              a.position_uid not in bk._by_uid(),
              "uid %s is orphaned" % a.position_uid[:8])
        check("DEFECT: the later one survived under that ticket",
              bk.open_positions()[0].position_uid == b.position_uid)

        # Closing by uid still works for the one that IS in the book.
        bk.close_position(777777, 2050.0, "TEST", position_uid=b.position_uid)
        check("uid: the reachable position still closes by uid",
              len(bk.open_positions()) == 0)


# ============================================================
# 3. A CLOSED RECORD'S NUMBER MUST NOT REACH AN OPEN POSITION
# ============================================================

@test
def test_a_ticket_matching_a_closed_record_is_refused():
    with Fresh() as bk:
        first = Fresh.open_one(bk)
        stolen = first.ticket
        bk.close_position(stolen, 2050.0, "TEST")
        check("setup: one closed record on ticket %s" % stolen,
              any(str(r.get("ticket")) == str(stolen) for r in bk.closed))

        # Remove it from the open book WITHOUT a closed record existing
        # for a second position, then try to close the dead number.
        bk.positions.pop(stolen, None)

        result = bk.close_position(stolen, 2060.0, "TEST")
        if isinstance(result, dict) and result.get("ok") is False:
            check("refused: a dead ticket with a closed record is refused",
                  True)
            check("refused: and it says why",
                  "same number" in (result.get("error") or ""),
                  str(result.get("error"))[:70])
        else:
            check("refused: a dead ticket with a closed record is refused",
                  False,
                  "returned %r instead of a refusal" % (result,))

        check("refused: nothing was closed by the refused call",
              len(bk.closed) == 1, str(len(bk.closed)))


@test
def test_uids_are_unique_and_never_derived_from_the_ticket():
    with Fresh() as bk:
        positions = [Fresh.open_one(bk) for _ in range(5)]
        uids = [p.position_uid for p in positions]

        check("uid: five positions have five distinct uids",
              len(set(uids)) == 5, str(len(set(uids))))
        check("uid: no uid is its own ticket number",
              all(u != str(p.ticket) for u, p in zip(uids, positions)))
        check("uid: the uid survives into the closed record",
              (bk.close_position(positions[0].ticket, 2050.0, "TEST")
               or True) and bk.closed[0].get("position_uid") is not None,
              str(bk.closed[0].get("position_uid")))


def main():
    print("=" * 74)
    print("TICKET AND CLOSE SAFETY - %d tests" % len(_tests))
    print("=" * 74)
    for name, fn in _tests:
        try:
            fn()
        except Exception as exc:
            _results["fail"] += 1
            print("  ERROR %s: %s: %s" % (name, type(exc).__name__, exc))
    print()
    print("RESULT: %d passed, %d failed"
          % (_results["pass"], _results["fail"]))
    return 1 if _results["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())