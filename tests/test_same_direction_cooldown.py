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


# ============================================================
section("1. THE SETTING EXISTS AND IS ON")
# ============================================================

check("the cooldown is configured",
      hasattr(config, "SAME_DIRECTION_COOLDOWN_MINUTES"),
      "SAME_DIRECTION_COOLDOWN_MINUTES is missing")

check("and the cap is 2",
      getattr(config, "SAME_DIRECTION_MAX_OPEN", None) == 2,
      str(getattr(config, "SAME_DIRECTION_MAX_OPEN", "MISSING")))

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

# The measured incident, reconstructed exactly. The cap stops it at
# two open rather than one.
flood = [
    FakePosition(1000003, "XAUUSD", "SELL", ago(4)),
    FakePosition(1000004, "XAUUSD", "SELL", ago(3)),
    FakePosition(1000005, "XAUUSD", "SELL", ago(2)),
    FakePosition(1000006, "XAUUSD", "SELL", ago(1)),
]

result = gate("SELL", flood)

check("a third SELL into that flood is refused",
      result["pass"] is False, str(result.get("reason")))

check("and it names the tickets it is waiting on",
      result["blocked_by_ticket"] == 1000003,
      str(result["blocked_by_ticket"]))

check("and it counts the same-direction positions",
      result["open_same_direction"] == 4,
      str(result["open_same_direction"]))

check("and it states the limit",
      result["same_direction_limit"] == 2,
      str(result["same_direction_limit"]))

# One open must ALLOW a second. This is the whole point of the change:
# the old gate refused here, so MAX_OPEN_POSITIONS could never be
# reached on one instrument.
result = gate("SELL", [FakePosition(1, "XAUUSD", "SELL", ago(2))])
check("one SELL open ALLOWS a second concurrent SELL",
      result["pass"] is True, str(result.get("reason")))

result = gate("SELL", [
    FakePosition(1, "XAUUSD", "SELL", ago(5)),
    FakePosition(2, "XAUUSD", "SELL", ago(1)),
])
check("two SELLs open refuse the third",
      result["pass"] is False, str(result.get("reason")))

# Age is irrelevant now. The cap counts positions, not minutes.
result = gate("SELL", [
    FakePosition(1, "XAUUSD", "SELL", ago(600)),
    FakePosition(2, "XAUUSD", "SELL", ago(600)),
])
check("two OLD SELLs still refuse a third",
      result["pass"] is False,
      "the cap is a count; ten-hour-old positions still occupy slots")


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

result = gate("SELL", [FakePosition(1, "XAUUSD", "SELL", ago(61))])
check("a single old SELL does not block - under the cap",
      result["pass"] is True, str(result.get("reason")))

result = gate("SELL", [FakePosition(1, "XAUUSD", "SELL", ago(59))])
check("a single young SELL does not block either",
      result["pass"] is True, str(result.get("reason")))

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

source = Path(parity.__file__).read_text(encoding="utf-8-sig")

check("the refusal names itself SAME_DIRECTION_COOLDOWN",
      '"SAME_DIRECTION_COOLDOWN"' in source)

check("and it sets blocking_rule like every other gate",
      'verdict["blocking_rule"] = "SAME_DIRECTION_COOLDOWN"' in source)

check("and it is recorded on the verdict either way",
      'verdict["same_direction_cooldown"] = cooldown' in source)

# The CALL SITE, not the definition - the def line comes first in the
# file and finding that proves nothing about ordering.
check("and it runs AFTER entry location, which is the more",
      source.index("cooldown = same_direction_cooldown(")
      > source.index("placement = entry_location.check"))

check("and BEFORE the trade is approved",
      source.index("cooldown = same_direction_cooldown(")
      < source.index('verdict.update({\n        "ok": True'))


# ============================================================
print()
print("=" * 76)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 76)

sys.exit(1 if _results["fail"] else 0)