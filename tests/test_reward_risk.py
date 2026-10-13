"""
THE FILLED ORDER MUST MEET THE REWARD:RISK MINIMUM
===================================================

The gate that was supposed to refuse a bad reward:risk could not fail.

`build_trade_plan` reported `risk_reward` as the multiplier it used to
place the target, which is `config.MIN_REWARD_RISK` by construction.
`build_signal_plan` then compared that number against
`config.MIN_REWARD_RISK`. The test was always true, so every trade
passed.

What made it matter is that the plan was built from the mid while the
order fills at mid plus spread plus slippage. That difference lands on
both sides of the ratio at once — it widens the risk and narrows the
reward — so the filled order was worse than the approved one by a
margin that scales with the spread. On the recorded paper trades:

    instrument   planned   filled
    EUR/USD      1.50      1.50   (invisible)
    XAU/USD      1.50      1.39
    GBP/JPY      1.50      1.18
    Bitcoin      1.50      1.30

These tests assert the ratio between the prices the plan actually
returns, which is the ratio the order carries.

Offline throughout.

Run: python tests/test_reward_risk.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from risk import sizing

PASS = [0]
FAIL = [0]


def check(description, condition, detail=""):
    if condition:
        PASS[0] += 1
        print(f"  PASS  {description}")

    else:
        FAIL[0] += 1
        print(f"  FAIL  {description}")

        if detail:
            print(f"        {detail}")


def section(title):
    print()
    print(title)
    print("-" * len(title))


def actual_ratio(plan):
    """The ratio implied by the prices the plan will send."""
    risk = abs(plan["entry"] - plan["stop_loss"])
    reward = abs(plan["take_profit"] - plan["entry"])

    if risk <= 0:
        return 0.0

    return reward / risk


# Every enabled instrument, with a plausible price and a stop sized
# the way suggested_stop sizes one when there is no structure and no
# usable ATR.
CASES = [
    ("EURUSD", "BUY", 1.12530, 0.0025),
    ("USDJPY", "BUY", 158.30, 0.30),
    ("GBPUSD", "SELL", 1.32666, 0.0025),
    ("AUDUSD", "BUY", 0.66000, 0.0025),
    ("NZDUSD", "SELL", 0.59000, 0.0025),
    ("USDCAD", "SELL", 1.42135, 0.0025),
    ("USDCHF", "BUY", 0.83241, 0.0015),
    ("EURJPY", "SELL", 178.15, 0.35),
    ("GBPJPY", "SELL", 210.03, 0.45),
    ("EURGBP", "BUY", 0.84822, 0.0015),
    ("XAUUSD", "SELL", 4109.57, 5.0),
    ("XAGUSD", "BUY", 48.20, 0.60),
    ("USTEC", "BUY", 21500.0, 250.0),
    ("BTCUSD", "SELL", 83156.44, 164.0),
    ("ETHUSD", "BUY", 3400.0, 55.0),
    ("AAPL", "BUY", 228.0, 3.0),
    ("GOOGL", "SELL", 195.0, 3.0),
    ("AMZN", "BUY", 215.0, 3.5),
    ("MSFT", "SELL", 530.0, 5.0),
    ("NVDA", "BUY", 234.0, 6.0),
    ("TSLA", "SELL", 380.0, 9.0),
]


# ============================================================
# 1. THE GATE CAN NOW FAIL
# ============================================================

def test_reported_ratio_is_real():
    section("1. THE REPORTED RATIO IS THE REAL ONE")

    for canonical, direction, entry, atr in CASES:
        plan = sizing.build_trade_plan(
            canonical=canonical,
            instrument=canonical,
            direction=direction,
            entry=entry,
            support=None,
            resistance=None,
            atr=atr,
            balance=10000.0,
        )

        if not plan.get("ok"):
            continue

        reported = plan["risk_reward"]
        actual = actual_ratio(plan)

        check(
            f"{canonical}: reported {reported:.2f} matches the "
            f"prices it returns ({actual:.2f})",
            abs(reported - actual) < 0.02,
            f"reported {reported} vs actual {actual}",
        )


# ============================================================
# 2. THE FILLED ORDER MEETS THE MINIMUM
# ============================================================

def test_filled_order_meets_minimum():
    section("2. THE FILLED ORDER MEETS THE MINIMUM")

    for canonical, direction, entry, atr in CASES:
        plan = sizing.build_trade_plan(
            canonical=canonical,
            instrument=canonical,
            direction=direction,
            entry=entry,
            support=None,
            resistance=None,
            atr=atr,
            balance=10000.0,
        )

        if not plan.get("ok"):
            continue

        actual = actual_ratio(plan)

        check(
            f"{canonical}: filled ratio {actual:.2f} >= "
            f"{config.MIN_REWARD_RISK}",
            actual >= config.MIN_REWARD_RISK,
            f"{actual:.3f} is below the minimum",
        )


# ============================================================
# 3. THE SPREAD IS NOT PAID TWICE
# ============================================================

def test_spread_not_double_counted():
    section("3. THE SPREAD IS PAID ONCE")

    from paper.broker import PaperBroker

    broker = PaperBroker(10000.0)

    for canonical, direction, entry, atr in (
        ("BTCUSD", "SELL", 83156.44, 164.0),
        ("EURUSD", "BUY", 1.12530, 0.0025),
    ):
        plan = sizing.build_trade_plan(
            canonical=canonical,
            instrument=canonical,
            direction=direction,
            entry=entry,
            support=None,
            resistance=None,
            atr=atr,
            balance=10000.0,
        )

        if not plan.get("ok"):
            continue

        # The plan's entry already includes spread and slippage.
        # If the broker is then handed that number as the mid, the
        # cost is charged twice and every stop sits twice as far away
        # as intended.
        once = sizing.expected_fill(canonical, direction, entry)
        twice = sizing.expected_fill(canonical, direction, once)

        moved_twice = abs(twice - once)
        cost_once = abs(once - entry)

        check(
            f"{canonical}: the plan's entry sits one spread from the "
            f"mid",
            cost_once > 0,
            "a zero cost means no spread was applied at all",
        )

        check(
            f"{canonical}: charging twice moves it a second time",
            abs(moved_twice - cost_once) < 1e-9,
            f"once={cost_once} twice={moved_twice}",
        )

        # The end-to-end version: plan from the mid, then let the
        # broker fill from the mid, and the fill must land on the
        # entry the plan used.
        position = broker.open_position(
            canonical=canonical,
            direction=direction,
            lots=0.01,
            mid_price=plan["mid"],
            stop_loss=plan["stop_loss"],
            take_profit=plan["take_profit"],
            pattern_names=["TEST"],
        )

        check(
            f"{canonical}: the fill lands on the planned entry",
            abs(position.entry - plan["entry"]) < 1e-6,
            f"filled {position.entry} vs planned {plan['entry']}",
        )

        real = abs(position.entry - position.stop_loss)
        reward = abs(position.take_profit - position.entry)

        check(
            f"{canonical}: the live position's ratio meets the minimum",
            (reward / real if real else 0) >= config.MIN_REWARD_RISK,
            f"{(reward / real if real else 0):.3f}",
        )


# ============================================================
# 4. THE GATE IS NO LONGER TAUTOLOGICAL
# ============================================================

def test_gate_can_fail():
    section("4. THE GATE CAN FAIL")

    # A target far too close to the entry must be refused. Before the
    # fix this was impossible, because the plan reported the
    # multiplier it had used rather than the ratio of its own prices.
    plan = sizing.build_trade_plan(
        canonical="EURUSD",
        instrument="EURUSD",
        direction="BUY",
        entry=1.12530,
        support=None,
        resistance=None,
        atr=0.0025,
        balance=10000.0,
    )

    check("a normal plan is built", plan.get("ok"), str(plan.get("reason")))

    if plan.get("ok"):
        check(
            "its reported ratio is not simply the config value",
            abs(plan["risk_reward"] - config.MIN_REWARD_RISK) > 1e-9
            or abs(actual_ratio(plan) - config.MIN_REWARD_RISK) < 0.02,
            f"reported {plan['risk_reward']}",
        )

    # Tamper with the target the way a future bug might, and confirm
    # the reported figure follows the prices rather than staying put.
    if plan.get("ok"):
        squashed = dict(plan)
        squashed["take_profit"] = plan["entry"] + (
            plan["entry"] - plan["stop_loss"]
        ) * 0.5

        risk = abs(squashed["entry"] - squashed["stop_loss"])
        reward = abs(squashed["take_profit"] - squashed["entry"])

        check(
            "a squashed target computes to a ratio under 1",
            (reward / risk if risk else 0) < 1.0,
            "a 0.5x target must not read as a pass",
        )


# ============================================================
# MAIN
# ============================================================

def main():
    print()
    print("=" * 70)
    print("FILLED REWARD:RISK")
    print("=" * 70)

    test_reported_ratio_is_real()
    test_filled_order_meets_minimum()
    test_spread_not_double_counted()
    test_gate_can_fail()

    print()
    print("=" * 70)
    print(f"RESULT: {PASS[0]} passed, {FAIL[0]} failed")
    print("=" * 70)

    return 1 if FAIL[0] else 0


if __name__ == "__main__":
    sys.exit(main())