"""
`open_at_entry` MUST COUNT CONCURRENT POSITIONS, NOT CUMULATIVE OPENS
=====================================================================

`PaperBroker.open_position` stamped `open_at_entry=len(self.positions)`.
`self.positions` is keyed by uid and RETAINS closed positions, so the
number was every trade the session had ever opened, not the number that
was actually open when this one went in. Observed live: two positions
stopped out, `len(positions) == 2`, and the next entry recorded
`open_at_entry=2` while one position was open.

The field is explorer attribution, not a risk limit, but the report
groups results by it. A cumulative count makes "positions open at entry"
describe a number that was never true concurrency.

THE TEST THAT CAN FAIL
----------------------

Open two, close one, open a third. The third went in with exactly one
position open, so it must record 1. The old expression records 2.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _isolation

_isolation.isolate()

from paper import broker as B  # noqa: E402

_FAILURES = []


def check(label, condition, detail=""):
    if condition:
        print("  PASS  %s" % label)
    else:
        print("  FAIL  %s %s" % (label, detail))
        _FAILURES.append(label)


print("=" * 70)
print("open_at_entry counts concurrent open positions")
print("=" * 70)

book = B.PaperBroker(starting_balance=10000.0)

first = book.open_position(
    "XAUUSD", "BUY", 0.07, 4148.0, 4140.0, 4160.0,
)
second = book.open_position(
    "XAUUSD", "BUY", 0.07, 4148.5, 4140.0, 4160.0,
)

check("first entry saw no open positions",
      first.open_at_entry == 0, str(first.open_at_entry))
check("second entry saw one",
      second.open_at_entry == 1, str(second.open_at_entry))

# Close the first. The dict still holds it, which is the whole defect.
closed = book.close_position(
    first.ticket, 4161.0, "TARGET", closed_by=B.BOT,
)

check("the first position closed", closed is not None)
check("one position remains open",
      len(book.open_positions()) == 1,
      str(len(book.open_positions())))

third = book.open_position(
    "XAUUSD", "BUY", 0.07, 4149.0, 4141.0, 4161.0,
)

check("third entry saw ONE open position, not the cumulative count",
      third.open_at_entry == 1,
      "recorded %s, positions dict holds %s"
      % (third.open_at_entry, len(book.positions)))

check("closing did not remove the record from the book",
      len(book.positions) == 3, str(len(book.positions)))

print()
print("=" * 70)

if _FAILURES:
    print("FAILED: %s" % ", ".join(_FAILURES))
    raise SystemExit(1)

print("ALL PASSED")
