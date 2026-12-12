"""
SAME-DIRECTION COOLDOWN

A gate added after the first live run opened four SELLs on XAUUSDz
inside four minutes - tickets 1000003 to 1000006, entries 4174.705 /
4174.807 / 4174.816 / 4174.484, all sharing the stop 4177.824. Six of
the six permitted slots went to one bet on one instrument.

MAX_OPEN_POSITIONS did not stop it and could not have: it counts
positions, and four trades at a quarter of the intended risk each is
one trade at full risk when they move together, which they do.

Run: python tests/test_same_direction_cooldown.py
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(ROOT))

_results = {"pass": 0, "fail": 0}


def check(name, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {name}")
    else:
        _results["fail"] += 1
        print(f"  FAIL  {name}")
        if detail:
            print(f"        {detail}")


def section(title):
    print()
    print(title)
    print("-" * len(title))


print("=" * 76)
print("SAME-DIRECTION COOLDOWN")
print("=" * 76)

import config
from paper import parity


class FakePosition:
    """Only the four attributes the gate is allowed to read."""

    def __init__(self, ticket, canonical, direction, opened_at):
        self.ticket = ticket
        self.canonical = canonical
        self.direction = direction
        self.opened_at = opened_at


NOW = datetime.now(timezone.utc)


def ago(minutes):
    return (NOW - timedelta(minutes=minutes)).timestamp()


def gate(direction="SELL", positions=None):
    return parity.same_direction_cooldown(
        "XAUUSD", direction, positions or [], NOW
    )


def flood_of(count, direction="SELL", minutes=2, first_ticket=1):
    """`count` same-direction positions, oldest first in ticket order."""
    return [
        FakePosition(first_ticket + i, "XAUUSD", direction,
                     ago(minutes + count - 1 - i))
        for i in range(count)
    ]


# ============================================================
section("1. THE SETTING EXISTS AND IS ON")
# ============================================================

check("the cooldown is configured",
      hasattr(config, "SAME_DIRECTION_COOLDOWN_MINUTES"),
      "SAME_DIRECTION_COOLDOWN_MINUTES is missing")

check("and the cap is 40",
      getattr(config, "SAME_DIRECTION_MAX_OPEN", None) == 40,
      str(getattr(config, "SAME_DIRECTION_MAX_OPEN", "MISSING")))

# WHY THIS IS NOW 1 AND NOT 2.
#
# The cap of two was added to stop six SELLs stacking. It permitted the
# second one on the theory that it was "room to add to a winner". The
# October ledger shows what it actually permitted: on almost every
# close, a second position opened THREE SECONDS after the first, same
# symbol, same direction, same stop, entry a few cents away. That is one
# M15 setup evaluated on the next scan tick, not a second idea.
#
# R1 (2026-10-29) reduces the shipped cap to 1 and adds DUPLICATE_SETUP,
# which refuses the repeat by identity before this cap is reached. The
# cap is now the dumber net underneath the identity check: one position
# per direction per instrument, whatever the identity says.
#
# RAISED TO 40 ON 2026-12-12 on the operator's instruction, matching
# the route's concurrent-position cap. DUPLICATE_SETUP remains the
# binding protection against the same setup taken twice; this count
# cap is now the outer bound, and the drills below build their floods
# from the configured value so they keep tripping the gate.
check("the cap is the operator-approved forty value",
      config.SAME_DIRECTION_MAX_OPEN == 40,
      "a smaller value would silently override the route cap")

check("the gate function is exported from parity",
      callable(getattr(parity, "same_direction_cooldown", None)))

check("decide() accepts open_positions",
      "open_positions" in parity.decide.__code__.co_varnames,
      str(parity.decide.__code__.co_varnames))


# ============================================================
section("2. IT BLOCKS THE STACKING IT WAS ADDED TO STOP")
# ============================================================

result = gate("SELL", [])
check("with nothing open the gate passes",
      result["pass"] is True, str(result.get("reason")))

# The measured incident's shape, at the approved cap: a same-direction
# flood occupying every slot.
flood = flood_of(config.SAME_DIRECTION_MAX_OPEN, first_ticket=1000003)

result = gate("SELL", flood)

check("a SELL into that flood is refused",
      result["pass"] is False, str(result.get("reason")))

check("and it names the tickets it is waiting on",
      result["blocked_by_ticket"] == 1000003,
      str(result["blocked_by_ticket"]))

check("and it counts the same-direction positions",
      result["open_same_direction"] == config.SAME_DIRECTION_MAX_OPEN,
      str(result["open_same_direction"]))

check("and it states the limit",
      result["same_direction_limit"] == config.SAME_DIRECTION_MAX_OPEN,
      str(result["same_direction_limit"]))

# A FULL BOOK refuses the next, and that is the cap in one check. The
# gate still works exactly as before - it counts - but the number it
# counts against is the configured cap. A repeat of the same set-up is
# the duplicate the identity gate refuses; this is the backstop if
# anything ever bypasses the decision layer.
result = gate("SELL", flood_of(config.SAME_DIRECTION_MAX_OPEN))
check("a full same-direction book REFUSES the next SELL",
      result["pass"] is False, str(result.get("reason")))
check("and the refusal counts the capped positions",
      result["open_same_direction"] == config.SAME_DIRECTION_MAX_OPEN,
      str(result["open_same_direction"]))

# THE MECHANISM IS UNCHANGED: it is a COUNT against whatever the config
# says, not a clock. Raising the cap to 2 must let the same fixture
# through, which proves the refusal above came from the number and not
# from the age of the position.
_saved = config.SAME_DIRECTION_MAX_OPEN

try:
    config.SAME_DIRECTION_MAX_OPEN = 2
    result = gate("SELL", [FakePosition(1, "XAUUSD", "SELL", ago(2))])
    check("with the cap temporarily at 2, one open allows a second",
          result["pass"] is True, str(result.get("reason")))
finally:
    config.SAME_DIRECTION_MAX_OPEN = _saved

result = gate("SELL", flood_of(config.SAME_DIRECTION_MAX_OPEN))
check("a full book of SELLs refuses the next",
      result["pass"] is False, str(result.get("reason")))

# Age is irrelevant now. The cap counts positions, not minutes.
result = gate("SELL", flood_of(config.SAME_DIRECTION_MAX_OPEN,
                               minutes=600))
check("a full book of OLD SELLs still refuses the next",
      result["pass"] is False,
      "the cap is a count; ten-hour-old positions still occupy slots")

result = gate("SELL", flood_of(config.SAME_DIRECTION_MAX_OPEN,
                               minutes=600))
check("a full OLD book refuses the next under the cap",
      result["pass"] is False,
      str(result.get("reason")))


# ============================================================
section("3. IT MUST NOT TRAP THE ACCOUNT")
# ============================================================

# The failure mode of a cooldown is a position that cannot be
# escaped. A genuine reversal is a different bet.
result = gate("BUY", [FakePosition(1, "XAUUSD", "SELL", ago(2))])
check("the OPPOSITE direction is still allowed",
      result["pass"] is True, str(result.get("reason")))

result = gate("BUY", flood)
check("and is allowed into the full SELL flood",
      result["pass"] is True, str(result.get("reason")))

# Two same-direction SELLs plus a BUY is three positions. The
# opposite direction is never the thing that is capped.
result = gate("BUY", [
    FakePosition(1, "XAUUSD", "SELL", ago(5)),
    FakePosition(2, "XAUUSD", "SELL", ago(4)),
])
check("two SELLs do not block a BUY",
      result["pass"] is True, str(result.get("reason")))

# A different instrument is a different account of risk.
result = gate("SELL", [FakePosition(1, "EURUSD", "SELL", ago(2))])
check("another instrument is unaffected",
      result["pass"] is True, str(result.get("reason")))


# ============================================================
section("4. IT IS A COUNT, NOT A CLOCK")
# ============================================================

result = gate("SELL", flood_of(config.SAME_DIRECTION_MAX_OPEN,
                               minutes=61))
check("a full book of old SELLs still occupies every slot",
      result["pass"] is False, str(result.get("reason")))

result = gate("SELL", flood_of(config.SAME_DIRECTION_MAX_OPEN,
                               minutes=59))
check("a full book of young SELLs occupies them just the same",
      result["pass"] is False, str(result.get("reason")))

# A position that closed is simply gone. The gate has no memory of it,
# so there is nothing to expire and nothing to revive.
result = gate("SELL", [])
check("with the positions closed the gate is clear again",
      result["pass"] is True, str(result.get("reason")))


# ============================================================
section("5. IT CAN BE SWITCHED OFF")
# ============================================================

_saved = config.SAME_DIRECTION_MAX_OPEN

try:
    config.SAME_DIRECTION_MAX_OPEN = 0
    result = gate("SELL", flood)
    check("a cap of zero disables the gate entirely",
          result["pass"] is True, str(result.get("reason")))
finally:
    config.SAME_DIRECTION_MAX_OPEN = _saved

check("and the setting is restored",
      config.SAME_DIRECTION_MAX_OPEN == _saved,
      str(config.SAME_DIRECTION_MAX_OPEN))


# ============================================================
section("6. IT IS A NAMED GATE LIKE THE OTHERS")
# ============================================================
#
# THIS SECTION USED TO READ paper/parity.py. It was already broken
# before R1: the cap was moved into the single decision layer
# (core/decision.py) so the live path and the backtest share it, and
# the older assertions were looking for strings that had moved. A test
# that reads the wrong file is worse than no test - it fails for a
# reason that has nothing to do with the behaviour, and gets ignored.
# It now reads the file that actually refuses.

source = Path(Path(__file__).resolve().parent.parent
              / "core" / "decision.py").read_text(encoding="utf-8-sig")

check("the refusal names itself SAME_DIRECTION_MAX_OPEN",
      '"SAME_DIRECTION_MAX_OPEN",' in source)

check("and it goes through refuse(), which sets blocking_rule",
      'return refuse(\n            "SAME_DIRECTION_MAX_OPEN"' in source)

check("and it is recorded on the verdict either way",
      'verdict["same_direction_cooldown"] = cooldown' in source)

# The CALL SITE, not the definition - the import comes first in the
# block and finding that proves nothing about ordering.
check("and it runs AFTER entry location, which is the more",
      source.index("cooldown = same_direction_cooldown(")
      > source.index("placement = entry_location.check"))

check("and BEFORE the trade is approved",
      source.index("cooldown = same_direction_cooldown(")
      < source.index('verdict["ok"] = True'))

check("and the gate is classified in the policy table",
      __import__("core.gate_policy", fromlist=["x"]).classify(
          "SAME_DIRECTION_MAX_OPEN") is not None)


# ============================================================
print()
print("=" * 76)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 76)

sys.exit(1 if _results["fail"] else 0)