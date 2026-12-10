"""
Automatic P&L-threshold close: bot positions are out of scope
=============================================================

The $1 profit rule belongs to manual trades. A position owned by this
bot (magic 20260001) must never be closed by it: the bot's exits are
the broker stop and target.

These tests exercise the same helper the scan loop calls, with a fake
route, so "closed" means close_any was actually invoked.

Run: python tests/test_route_close_threshold.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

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
print("AUTOMATIC P&L-THRESHOLD CLOSE - MANUAL POSITIONS ONLY")
print("=" * 76)

import config
import scanner


BOT_MAGIC = 20260001


class FakeRoute:
    """Records every close the rule asks for."""

    def __init__(self):
        self.closed = []

    def close_any(self, ticket, reason=None):
        self.closed.append((int(ticket), reason))


def position(ticket, magic, profit):
    return {
        "ticket": ticket,
        "magic": magic,
        "profit": profit,
        "symbol": "XAUUSDz",
    }


def apply(snapshot, loss_usd=None, profit_usd=1.0):
    route = FakeRoute()
    ticket = scanner._apply_threshold_close(
        route, snapshot, loss_usd, profit_usd
    )
    return route.closed, ticket


def snapshot(bot=(), manual=()):
    return {
        "bot_positions": list(bot),
        "unexpected_positions": list(manual),
    }


# ------------------------------------------------------------
section("0. THE MAGIC THIS TEST IS ABOUT")
# ------------------------------------------------------------

check("the bot magic is 20260001",
      int(config.MT5_MAGIC) == BOT_MAGIC,
      str(config.MT5_MAGIC))
check("the shipped profit threshold is $1.00",
      config.MT5_ROUTE_CLOSE_PROFIT_USD == 1.0,
      str(config.MT5_ROUTE_CLOSE_PROFIT_USD))
check("the loss threshold stays disabled",
      config.MT5_ROUTE_CLOSE_LOSS_USD is None,
      str(config.MT5_ROUTE_CLOSE_LOSS_USD))


# ------------------------------------------------------------
section("1. A BOT POSITION UP $1+ IS NOT CLOSED")
# ------------------------------------------------------------

closed, ticket = apply(snapshot(bot=[position(1001, BOT_MAGIC, 5.00)]))
check("a bot position up $5.00 is NOT closed", closed == [], str(closed))
check("  and the rule reports no ticket", ticket is None, str(ticket))

closed, ticket = apply(snapshot(bot=[position(1002, BOT_MAGIC, 1.00)]))
check("a bot position at exactly $1.00 is NOT closed", closed == [], str(closed))

# Even if it appears in the other bucket, the magic decides.
closed, ticket = apply(
    snapshot(manual=[position(1003, BOT_MAGIC, 9.00)])
)
check("bot magic is excluded even from the unexpected bucket",
      closed == [], str(closed))

# And the loss side of the same rule cannot touch it either.
closed, ticket = apply(
    snapshot(bot=[position(1004, BOT_MAGIC, -50.00)]),
    loss_usd=1.0,
)
check("a bot position down $50 is NOT closed by the loss side",
      closed == [], str(closed))


# ------------------------------------------------------------
section("2. A MANUAL POSITION UP $1+ IS CLOSED")
# ------------------------------------------------------------

closed, ticket = apply(
    snapshot(manual=[position(2001, 0, 1.25)])
)
check("a manual position up $1.25 IS closed",
      [t for t, _ in closed] == [2001], str(closed))
check("  and the reason names the profit threshold",
      closed and "profit threshold $1.00" in closed[0][1], str(closed))

closed, ticket = apply(
    snapshot(manual=[position(2002, 0, 1.00)])
)
check("a manual position at exactly $1.00 IS closed",
      [t for t, _ in closed] == [2002], str(closed))

closed, ticket = apply(
    snapshot(manual=[position(2003, 777, 2.00)])
)
check("a non-bot magic other than zero is also closed",
      [t for t, _ in closed] == [2003], str(closed))


# ------------------------------------------------------------
section("3. A MANUAL POSITION BELOW $1 IS NOT CLOSED")
# ------------------------------------------------------------

closed, ticket = apply(
    snapshot(manual=[position(3001, 0, 0.99)])
)
check("a manual position up $0.99 is NOT closed", closed == [], str(closed))
check("  and the rule reports no ticket", ticket is None, str(ticket))

closed, ticket = apply(
    snapshot(manual=[position(3002, 0, -0.50)])
)
check("a manual position at a loss is NOT closed while loss is disabled",
      closed == [], str(closed))


# ------------------------------------------------------------
section("4. ONE CLOSE PER PASS, IN SNAPSHOT ORDER")
# ------------------------------------------------------------

closed, ticket = apply(
    snapshot(
        bot=[position(4001, BOT_MAGIC, 20.00)],
        manual=[position(4002, 0, 2.00), position(4003, 0, 3.00)],
    )
)
check("only the first eligible manual position is closed",
      [t for t, _ in closed] == [4002], str(closed))
check("  and it is not the bot position above it", ticket == 4002)


print()
print("=" * 76)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 76)

raise SystemExit(1 if _results["fail"] else 0)
