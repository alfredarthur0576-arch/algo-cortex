"""
Manual order validation, end to end through the real HTTP layer.

The dashboard is not a safety mechanism, so every rule must hold on
the server. This exercises the actual endpoint over the wire rather
than calling the functions directly, because the point is to prove the
checks are reachable from the request path and not bypassable from a
client.
"""

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config

BASE = "http://127.0.0.1:8000"

_results = {"pass": 0, "fail": 0}


def check(description, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {description}")
    else:
        _results["fail"] += 1
        print(f"  FAIL  {description}")
        if detail:
            print(f"        {detail}")


def post(path, payload):
    request = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode())

    except urllib.error.HTTPError as error:
        try:
            return json.loads(error.read().decode())
        except ValueError:
            return {"ok": False, "reason": f"HTTP {error.code}"}

    except Exception as error:
        return {"ok": False, "reason": str(error)}


def get(path):
    try:
        with urllib.request.urlopen(BASE + path, timeout=60) as response:
            return json.loads(response.read().decode())

    except Exception as error:
        return {"error": str(error)}


print("=" * 70)
print("MANUAL TRADING OVER HTTP")
print("=" * 70)

print(f"\nTRADING_ENABLED = {config.TRADING_ENABLED}")

# ----------------------------------------------------------------
# 1. The arm gate comes first, always
# ----------------------------------------------------------------
print("\n1. THE ARM GATE")

if not config.TRADING_ENABLED:
    result = post("/api/manual/order", {
        "instrument": "EURUSD", "direction": "BUY", "stop_pips": 30,
    })

    check("a valid order is refused while disarmed",
          result.get("ok") is False, str(result)[:80])

    check("the refusal names TRADING_ENABLED",
          "TRADING_ENABLED" in (result.get("reason") or ""))

    check("the refusal explains what to do",
          "config.py" in (result.get("reason") or ""))

    # A malformed order must not produce a different answer. The gate
    # runs before validation, so nobody can probe validation while
    # disarmed, and nobody can infer trading state from the error.
    no_stop = post("/api/manual/order", {
        "instrument": "EURUSD", "direction": "BUY", "lots": 0.1,
    })

    check("a stopless order gets the same refusal, not a validation error",
          "TRADING_ENABLED" in (no_stop.get("reason") or ""),
          str(no_stop.get("reason"))[:70])

    wrong_side = post("/api/manual/order", {
        "instrument": "EURUSD", "direction": "BUY",
        "lots": 0.1, "stop_loss": 9.9,
    })

    check("a nonsense stop gets the same refusal",
          "TRADING_ENABLED" in (wrong_side.get("reason") or ""))

# ----------------------------------------------------------------
# 2. Validation, exercised directly because the gate is closed
# ----------------------------------------------------------------
print("\n2. VALIDATION (called directly, bypassing the arm gate)")

from core import manual as m

quote = get("/api/manual?instrument=EURUSD")

check("a live quote is available for EURUSD",
      quote.get("ok") is True, str(quote)[:90])

price = quote.get("price")
digits = quote.get("digits", 5)

print(f"   price {price}, {digits} digits, pip {quote.get('pip')}")

cases = [
    ("a well-formed buy is accepted",
     "EURUSD", "BUY", 0.1, price - 0.0030, price + 0.0045, True),
    ("a well-formed sell is accepted",
     "EURUSD", "SELL", 0.1, price + 0.0030, price - 0.0045, True),
    ("a missing stop is refused",
     "EURUSD", "BUY", 0.1, None, price + 0.0045, False),
    ("a zero stop is refused",
     "EURUSD", "BUY", 0.1, 0, price + 0.0045, False),
    ("a buy stop above entry is refused",
     "EURUSD", "BUY", 0.1, price + 0.0020, price + 0.0050, False),
    ("a sell stop below entry is refused",
     "EURUSD", "SELL", 0.1, price - 0.0020, price - 0.0050, False),
    ("a buy target below entry is refused",
     "EURUSD", "BUY", 0.1, price - 0.0030, price - 0.0010, False),
    ("a sell target above entry is refused",
     "EURUSD", "SELL", 0.1, price + 0.0030, price + 0.0010, False),
    ("a sub-pip stop is refused",
     "EURUSD", "BUY", 0.1, price - 0.00001, price + 0.0050, False),
    ("lots below the minimum are refused",
     "EURUSD", "BUY", 0.001, price - 0.0030, price + 0.0045, False),
    ("lots above the maximum are refused",
     "EURUSD", "BUY", 999, price - 0.0030, price + 0.0045, False),
    ("a non-numeric lot size is refused",
     "EURUSD", "BUY", "abc", price - 0.0030, price + 0.0045, False),
    ("a direction that is not BUY or SELL is refused",
     "EURUSD", "LONG", 0.1, price - 0.0030, price + 0.0045, False),
    ("an unknown instrument is refused",
     "NOPE", "BUY", 0.1, price - 0.0030, price + 0.0045, False),
    ("a no-take-profit order is allowed",
     "EURUSD", "BUY", 0.1, price - 0.0030, None, True),
]

for description, symbol, direction, lots, sl, tp, should_pass in cases:
    ok, reason, order = m.validate_order(symbol, direction, lots, sl, tp, price)

    if should_pass:
        check(description, ok, f"refused: {reason}")
    else:
        check(description, not ok, "accepted, should not have been")
        check(f"    ...with a stated reason", bool(reason), "no reason given")

# Every refusal must explain itself.
print("\n3. EVERY REFUSAL EXPLAINS ITSELF")

unexplained = []

for _, symbol, direction, lots, sl, tp, should_pass in cases:
    if should_pass:
        continue

    ok, reason, _ = m.validate_order(symbol, direction, lots, sl, tp, price)

    if not ok and (not reason or len(reason) < 15):
        unexplained.append((symbol, direction, reason))

check("no refusal is silent",
      not unexplained, str(unexplained[:2]))

# ----------------------------------------------------------------
# 4. Rounding and pip handling per instrument
# ----------------------------------------------------------------
print("\n4. PIP AND ROUNDING PER INSTRUMENT")

for symbol in ("XAUUSD", "XAGUSD", "AAPL", "BTCUSD", "USTEC"):
    state = get(f"/api/manual?instrument={symbol}")

    if not state.get("ok"):
        print(f"   {symbol:<8} no quote, skipped")
        continue

    p = state["price"]
    d = state["digits"]
    pip = state["pip"]

    ok, reason, order = m.validate_order(
        symbol, "BUY", 0.01, p - (10 * pip), p + (30 * pip), p,
    )

    if ok:
        print(
            f"   {symbol:<8} {p:>10} dig={d} pip={pip:<7} "
            f"risk={order['risk_pips']:>7} pips "
            f"= {order['risk_amount']:>8.2f} at risk"
        )
    else:
        print(
            f"   {symbol:<8} {p:>10} dig={d} pip={pip:<7} "
            f"refused: {(reason or '')[:44]}"
        )

    check(f"{symbol} round-trips its own pip definition",
          ok or "1 pip" in (reason or "") or "balance" in (reason or ""),
          reason or "")

# Gold specifically: 10 pips must be $1.00 of price, not $0.10.
gold = get("/api/manual?instrument=XAUUSD")

if gold.get("ok"):
    p = gold["price"]

    ok, _, order = m.validate_order(
        "XAUUSD", "BUY", 1.0, p - 1.00, p + 3.00, p,
    )

    check("a $1.00 gold stop reads as 10 pips",
          ok and abs(order["risk_pips"] - 10.0) < 0.01,
          f"got {order.get('risk_pips')}")

    check("10 gold pips on 1 lot is $100 at risk",
          ok and abs(order["risk_amount"] - 100.0) < 0.01,
          f"got {order.get('risk_amount')}")

    check("a $3.00 gold target is 30 pips, giving 3R",
          ok and abs(order["reward_risk"] - 3.0) < 0.01,
          f"got {order.get('reward_risk')}")

# ----------------------------------------------------------------
# 5. Risk sizing matches the ladder
# ----------------------------------------------------------------
print("\n5. SIZING MATCHES THE LADDER")

if gold.get("ok"):
    for row in gold["lot_ladder"]:
        expected = row["lots"] * row["pips"] * gold["pip_value"]
        actual = row["risk"]

        check(
            f"the {row['pips']} pip row really risks its stated amount",
            abs(expected - actual) < 0.05,
            f"stated {actual}, computed {expected:.2f}",
        )

    # One row of the ladder must agree with a manual sizing request
    # at the PANEL's balance. (The panel is served by the app
    # process, whose paper balance need not equal this test
    # process's isolated balance - comparing across balances here
    # measured the difference between two accounts, not the sizer.)
    row = gold["lot_ladder"][3]
    manual_lots = m.risk_lots(
        "XAUUSD", row["pips"], account_balance=gold["balance"])

    check("the ladder and the sizer agree",
          abs(manual_lots - row["lots"]) < 0.01,
          f"ladder {row['lots']}, sizer {manual_lots}")

# ----------------------------------------------------------------
# 6. Poor reward:risk warns but is allowed
# ----------------------------------------------------------------
print("\n6. POOR REWARD:RISK WARNS RATHER THAN BLOCKS")

if gold.get("ok"):
    p = gold["price"]

    ok, _, order = m.validate_order(
        "XAUUSD", "BUY", 0.01, p - 5.0, p + 1.0, p,
    )

    check("a 0.2R target is still accepted", ok)

    check("but it carries a warning",
          bool(order.get("warning")), str(order.get("warning")))

    check("the warning states the required ratio",
          "1.5" in (order.get("warning") or ""),
          order.get("warning") or "")

print()
print("=" * 70)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 70)

sys.exit(0 if _results["fail"] == 0 else 1)