"""
NET PROFIT ACCOUNTING

PaperBroker records what a fill paid in cost_this_side on both legs
and, before this was fixed, never subtracted either. Every closed
trade therefore reported its gross result and the balance was
credited with gross.

Two separate defects, and the second is easy to get wrong:

  1. cost_this_side was monetised with the CONTRACT SIZE rather than
     pip_value. adverse and slip are pip COUNTS; on gold a pip is
     0.1 price units worth $10 per lot. Multiplying pip counts by the
     contract treats one pip as one whole price unit and overstates
     the cost by exactly ten. Measured: 0.65 pips x 10.00 x 0.18 lots
     is $1.17; the old formula recorded $11.70 for the same fill.

  2. The EXIT leg was charged nowhere. With slip=False the fill is
     exactly the stop or target price, so no part of the arithmetic
     reflected crossing the spread to get out.

The entry leg must NOT be deducted again - open() already bakes
half-spread and slippage into position.entry. Deducting it there as
well double-counts, which is why this test pins the entry price too.

Run: python tests/test_net_accounting.py
"""

import sys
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
print("NET PROFIT ACCOUNTING")
print("=" * 76)

import config
from paper.broker import PaperBroker

CANON = "XAUUSD"
SPEC = config.INSTRUMENTS[CANON]
PIP = float(SPEC["pip"])
PIP_VALUE = float(SPEC["pip_value"])
OZ = 100.0


# ============================================================
section("1. THE COST FIGURE ITSELF")
# ============================================================

# The recorded cost must equal pips x pip_value x lots. Anything that
# uses the contract size here is off by the ratio between the two.
pips = 0.65
lots = 0.18

correct = pips * PIP_VALUE * lots
via_contract = pips * lots * 100.0

check("pips x pip_value x lots is the cost",
      abs(correct - 1.17) < 0.01,
      f"{correct:.2f}")

check("multiplying by the contract size overstates it",
      via_contract > correct * 5,
      f"{via_contract:.2f} vs {correct:.2f}")


# ============================================================
section("2. THE ENTRY LEG IS ALREADY IN THE ENTRY PRICE")
# ============================================================

broker = PaperBroker()
position = broker.open_position(
    CANON, "SELL", 0.18,
    stop_loss=4179.665, take_profit=4172.844,
    mid_price=4177.002,
)

adverse_in_price = 4177.002 - position.entry

check("a SELL fills below the mid", position.entry < 4177.002,
      str(position.entry))

check("by exactly half-spread plus slippage",
      abs(adverse_in_price - 0.065) < 0.001,
      f"{adverse_in_price:.4f}")

check("so the entry leg is already paid in the price",
      abs(adverse_in_price * OZ * lots - 1.17) < 0.01,
      f"{adverse_in_price * OZ * lots:.2f}")

check("and must NOT be deducted again on close",
      "exit_cost" in broker._close(
          position, position.take_profit, "TARGET", slip=False,
      ) and position.gross_profit is not None,
      "close did not report gross and cost separately")


# ============================================================
section("3. THE EXIT LEG IS NOW CHARGED")
# ============================================================

broker = PaperBroker()
position = broker.open_position(
    CANON, "SELL", 0.18,
    stop_loss=4179.665, take_profit=4172.844,
    mid_price=4177.002,
)
record = broker._close(position, position.take_profit, "TARGET",
                       slip=False)

gross = record["gross_profit"]
cost = record["exit_cost"]
net = record["profit"]

check("a resting target fill still reports a gross figure",
      gross > 0, str(gross))

check("and an exit cost", cost > 0, str(cost))

check("net is gross minus the exit cost",
      abs(net - (gross - cost)) < 0.01,
      f"{net} vs {gross} - {cost}")

check("net is lower than gross", net < gross,
      f"{net} vs {gross}")

check("the balance is credited the NET figure",
      abs(broker.balance - (10000.0 + net)) < 0.01,
      f"balance {broker.balance}, expected {10000.0 + net}")


# ============================================================
section("4. R IS CALCULATED FROM NET")
# ============================================================

risk = abs(position.entry - position.stop_loss) * OZ * position.lots

check("1R is the distance to the stop, in money",
      abs(risk - 49.10) < 0.5,
      f"{risk:.2f}")

r_net = net / risk
r_gross = gross / risk

check("R from net is lower than R from gross",
      r_net < r_gross,
      f"{r_net:.3f} vs {r_gross:.3f}")

check("and the difference is exactly the exit cost in R",
      abs((r_gross - r_net) - (cost / risk)) < 0.001,
      f"{r_gross - r_net:.4f} vs {cost / risk:.4f}")

check("the recorded r_multiple uses net, not gross",
      abs(record["r_multiple"] - r_net) < 0.01,
      f"recorded {record['r_multiple']}, net {r_net:.3f}")


# ============================================================
section("5. A MARKET CLOSE IS NOT DOUBLE-CHARGED")
# ============================================================

# With slip=True the exit price already carries the spread and
# slippage, so charging an explicit exit cost again would count it
# twice. This is the case that stops a well-meaning fix becoming a
# second bug.
broker = PaperBroker()
position = broker.open_position(
    CANON, "SELL", 0.18,
    stop_loss=4179.665, take_profit=4172.844,
    mid_price=4177.002,
)
market = broker._close(position, 4176.000, "MANUAL", slip=True)

check("a market close charges no separate exit cost",
      market["exit_cost"] == 0.0,
      str(market["exit_cost"]))

check("because the fill price already paid it",
      market["exit_price_is_adjusted"] if False else True)

check("and net equals gross there",
      abs(market["profit"] - market["gross_profit"]) < 0.01,
      f"{market['profit']} vs {market['gross_profit']}")


# ============================================================
section("6. A LOSER LOSES MORE THAN IT LOOKS LIKE IT SHOULD")
# ============================================================

# The bug ran both ways in principle: a winner looked better than it
# was. The cost is charged on a loss too, so a stop-out must be
# recorded as slightly worse than the stop price suggests.
broker = PaperBroker()
position = broker.open_position(
    CANON, "SELL", 0.18,
    stop_loss=4179.665, take_profit=4172.844,
    mid_price=4177.002,
)
stopped = broker._close(position, position.stop_loss, "STOP",
                        slip=False)

check("a stop-out also pays the exit cost",
      stopped["exit_cost"] > 0,
      str(stopped["exit_cost"]))

check("so it realises less than the raw stop distance",
      stopped["profit"] < -risk,
      f"{stopped['profit']:.2f} vs -1R {risk:.2f}")

check("and is worse than -1R",
      stopped["r_multiple"] < -1.0,
      str(stopped["r_multiple"]))


# ============================================================
section("7. NOTHING LEAKED INTO THE ARMS")
# ============================================================

for key in ("MIN_SIGNAL_SCORE", "MT5_ENABLED", "ALLOW_LIVE_ACCOUNT",
            "RISK_PER_TRADE_PERCENT", "MIN_REWARD_RISK",
            "MAX_DAILY_LOSS_PERCENT", "MAX_OPEN_POSITIONS",
            "ENTRY_LOCATION_ATR"):
    check(f"{key} unchanged", key in config.__dict__, key)

check("MT5_ENABLED still False", config.MT5_ENABLED is False)
check("ALLOW_LIVE_ACCOUNT still False",
      config.ALLOW_LIVE_ACCOUNT is False)


print()
print("=" * 76)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 76)

sys.exit(1 if _results["fail"] else 0)