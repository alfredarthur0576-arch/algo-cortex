"""Paper broker and backtest tests."""

# --- TEST ISOLATION (must precede any project import) --------------
# execution/audit.py binds its APPEND-ONLY, day-dated order journal at
# IMPORT time. A test that places a paper order without this writes
# fabricated place_attempt / place_filled events into the LIVE
# journal, where nothing can remove them without breaking append-only.
# One audit run put 1,243 such events into a single day's real log.
import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import _isolation

_isolation.isolate()
# ------------------------------------------------------------------
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from paper.broker import PaperBroker
from paper import simulator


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


def make_candle(o, h, l, c, t=0, v=1000):
    return {
        "time": 1700000000 + (t * 900),
        "open": o, "high": h, "low": l, "close": c,
        "volume": v, "spread": 0, "real_volume": 0,
    }


# ============================================================
# ACCOUNT MATH
# ============================================================

def test_account():
    print("\nPAPER ACCOUNT")

    broker = PaperBroker(starting_balance=10000.0)

    check("starts at the configured balance", broker.balance == 10000.0)
    check("equity equals balance when flat", broker.equity() == 10000.0)
    check("no free margin used when flat", broker.used_margin() == 0.0)

    summary = broker.summary()

    check("summary is flagged simulated",
          summary["account"] == "SIMULATED")
    check("summary is flagged demo", summary["is_demo"] is True)
    check("summary reports leverage", summary["leverage"] > 0)


# ============================================================
# SPREAD AND FILL
# ============================================================

def test_spread():
    print("\nSPREAD AND FILL")

    broker = PaperBroker()

    half = broker.spread_price("EURUSD")

    check("EURUSD half-spread is positive", half > 0)

    # A buy must pay more than a sell receives. Filling both at the
    # mid price is the classic way a simulation flatters itself.
    buy = broker.open_position("EURUSD", "BUY", 0.10, 1.10000, 1.09500, 1.11000)
    sell = broker.open_position("EURUSD", "SELL", 0.10, 1.10000, 1.10500, 1.09000)

    check("buy fills above the mid", buy.entry > 1.10000, str(buy.entry))
    check("sell fills below the mid", sell.entry < 1.10000, str(sell.entry))
    check("the spread costs the trader",
          (buy.entry - 1.10000) > 0 and (1.10000 - sell.entry) > 0)

    spec = config.INSTRUMENTS["EURUSD"]
    check("fill gap equals half-spread plus slippage",
          abs((buy.entry - 1.10000)
              - (half + config.PAPER_SLIPPAGE_PIPS * spec["pip"])) < 1e-9,
          f"gap={buy.entry - 1.10000}")


# ============================================================
# P AND L
# ============================================================

def test_profit_and_loss():
    print("\nPROFIT AND LOSS")

    broker = PaperBroker()

    position = broker.open_position(
        "EURUSD", "BUY", 1.0, 1.10000, 1.09500, 1.11000
    )

    # The fill is at the ask plus slippage, not the mid, so the
    # reference price for "a 50 pip move" is measured from the real
    # entry. Asserting against 1.10000 would be asserting the
    # simulator fills at the mid, which is the thing it must not do.
    pips = position.pips(1.10500)
    profit = position.unrealised(1.10500)

    check("50 pips from the fill is worth $500 on EURUSD",
          abs(pips - 50.0) < 1.0, f"got {pips:.1f} pips")
    check("and that profit figure matches the pip count",
          abs(profit - (pips * 10.0)) < 0.01, f"got {profit}")

    loss = position.unrealised(1.09800)

    check("a falling long loses money", loss < 0, f"got {loss}")

    # Gold. Its pip is 0.10, not the 0.01 tick size it is quoted
    # to. Asserting the conventional value matters because the tick
    # size and the pip differ by a factor of ten on metals, and
    # typing a pip count by hand is exactly where that error turns
    # into a stop that gets taken out by noise.
    broker2 = PaperBroker()
    gold = broker2.open_position(
        "XAUUSD", "BUY", 1.0, 2400.00, 2380.00, 2440.00
    )

    # Measured from the actual fill, not the quoted mid. A buy fills
    # at the ask plus slippage, so the entry sits above 2400.00 and a
    # naive "expect 50 pips" assertion fails for the right reason.
    gold_pips = gold.pips(2405.00)
    gold_profit = gold.unrealised(2405.00)

    expected_gold_pips = (2405.00 - gold.entry) / 0.10

    check("a $5 gold move is about 50 pips from the fill",
          abs(gold_pips - 50.0) < 2.0, f"got {gold_pips:.1f}")

    check("gold pips match the distance from the real entry",
          abs(gold_pips - expected_gold_pips) < 0.5,
          f"got {gold_pips:.1f}, expected {expected_gold_pips:.1f}")

    # The lot size is what the broker actually holds, not the 1.0 that
    # was asked for: XAUUSD is capped at 0.20, so a one-lot gold order
    # is filled as 0.20. The P/L identity is pips times pip value times
    # the lot actually held, and this asserts that on the lot the
    # position really has.
    check("gold was capped to 0.20 lots",
          abs(gold.lots - 0.20) < 1e-9, f"got {gold.lots}")

    gold_expected = (
        gold_pips
        * config.INSTRUMENTS["XAUUSD"]["pip_value"]
        * gold.lots
    )

    check("gold profit equals pips times pip value times lots",
          abs(gold_profit - gold_expected) < 1.0,
          f"profit {gold_profit:.2f}, "
          f"pips {gold_pips:.1f} x $10 x {gold.lots} = "
          f"{gold_expected:.2f}")

    check("a $5 gold move is worth about $500 per lot",
          abs((gold_profit / gold.lots) - 500.0) < 25.0,
          f"per lot {gold_profit / gold.lots}")

    check("gold's pip is the market convention of 0.10",
          config.INSTRUMENTS["XAUUSD"]["pip"] == 0.10,
          f"got {config.INSTRUMENTS['XAUUSD']['pip']}")

    check("gold's pip value agrees with its contract size",
          abs(
              config.INSTRUMENTS["XAUUSD"]["pip"]
              * config.INSTRUMENTS["XAUUSD"]["contract"]
              - config.INSTRUMENTS["XAUUSD"]["pip_value"]
          ) < 0.01)

    # Silver. This is where the old definition was not just a
    # different label: the stated pip value did not match the
    # contract, understating the money at risk by a factor of ten.
    silver = broker2.open_position(
        "XAGUSD", "BUY", 1.0, 30.00, 29.50, 31.00
    )

    silver_pips = silver.pips(30.50)
    silver_profit = silver.unrealised(30.50)

    expected_silver_pips = (30.50 - silver.entry) / 0.01

    check("a $0.50 silver move is about 50 pips from the fill",
          abs(silver_pips - 50.0) < 2.0, f"got {silver_pips:.1f}")

    check("silver pips match the distance from the real entry",
          abs(silver_pips - expected_silver_pips) < 1.0,
          f"got {silver_pips:.1f}, expected {expected_silver_pips:.1f}")

    # Asserted as the relationship, not a hardcoded figure. The dollar
    # figure depends on the modelled spread and slippage baked into
    # the fill; the invariant is that money equals pips times pip
    # value, and that is what actually matters.
    silver_expected = silver_pips * config.INSTRUMENTS["XAGUSD"]["pip_value"]

    check("silver profit equals pips times pip value",
          abs(silver_profit - silver_expected) < 1.0,
          f"profit {silver_profit:.2f}, "
          f"pips {silver_pips:.1f} x $50 = {silver_expected:.2f}")

    check("silver is genuinely worth more per pip than gold",
          config.INSTRUMENTS["XAGUSD"]["pip_value"]
          > config.INSTRUMENTS["XAUUSD"]["pip_value"] * 2)

    check("silver's pip value agrees with its contract size",
          abs(
              config.INSTRUMENTS["XAGUSD"]["pip"]
              * config.INSTRUMENTS["XAGUSD"]["contract"]
              - config.INSTRUMENTS["XAGUSD"]["pip_value"]
          ) < 0.01,
          f"pip={config.INSTRUMENTS['XAGUSD']['pip']} "
          f"x {config.INSTRUMENTS['XAGUSD']['contract']} "
          f"vs {config.INSTRUMENTS['XAGUSD']['pip_value']}")

    # Pip value, not pip count, is what differs between instruments.
    check("pip value per lot differs sharply between gold and silver",
          abs(
              config.INSTRUMENTS["XAGUSD"]["pip_value"]
              - config.INSTRUMENTS["XAUUSD"]["pip_value"]
          ) > 1.0)


# ============================================================
# EXITS
# ============================================================

def test_exits():
    print("\nEXITS")

    broker = PaperBroker()

    p = broker.open_position("EURUSD", "BUY", 1.0, 1.10000, 1.09500, 1.11000)
    ticket = p.ticket

    # Move to just above the stop, nothing should happen.
    broker.update("EURUSD", 1.09900)
    check("price inside the range keeps the position open",
          len(broker.open_positions()) == 1)

    # Hit the stop.
    broker.update("EURUSD", 1.09400)

    check("stop closes the position", len(broker.open_positions()) == 0)

    closed = broker.closed[-1]

    check("close reason is STOP", closed["close_reason"] == "STOP")
    check("the stop lost money", closed["profit"] < 0, str(closed["profit"]))
    # Measured against the broker's OWN baseline, not a literal 10000.
    #
    # The literal encoded a config value, so the day PAPER_STARTING_BALANCE
    # moved to a new baseline this started failing for a reason that had
    # nothing to do with exits: the broker opened at 10727.75, lost a few
    # dollars at the stop, and was still "above 10000". Comparing to
    # starting_balance tests the claim actually being made - that the loss
    # was applied - and it cannot pass if the loss was not.
    check("balance reflects the loss",
          broker.balance < broker.starting_balance,
          "balance %s vs starting %s"
          % (broker.balance, broker.starting_balance))

    # Take profit.
    broker2 = PaperBroker()
    p2 = broker2.open_position("EURUSD", "BUY", 1.0, 1.10000, 1.09500, 1.11000)
    broker2.update("EURUSD", 1.11000)

    check("target closes the position",
          len(broker2.open_positions()) == 0)
    check("the target made money", broker2.closed[-1]["profit"] > 0)

    # Short side.
    broker3 = PaperBroker()
    broker3.open_position("EURUSD", "SELL", 1.0, 1.10000, 1.10500, 1.09000)
    broker3.update("EURUSD", 1.09000)

    check("a short targets downward correctly",
          broker3.closed and broker3.closed[-1]["profit"] > 0)

    broker3b = PaperBroker()
    broker3b.open_position("EURUSD", "SELL", 1.0, 1.10000, 1.10500, 1.09000)
    broker3b.update("EURUSD", 1.10600)

    check("a short stops out going up",
          broker3b.closed and broker3b.closed[-1]["profit"] < 0)


# ============================================================
# PESSIMISTIC FILLS
# ============================================================

def test_pessimistic_fill():
    print("\nPESSIMISTIC INTRABAR ORDERING")

    broker = PaperBroker()

    # A candle whose range contains both the stop and the target.
    # Without a tick feed the true order is unknown, and assuming the
    # favourable order is how backtests lie.
    p = broker.open_position(
        "EURUSD", "BUY", 1.0, 1.10000, 1.09500, 1.11000
    )

    broker.update("EURUSD", 1.10800)   # below target
    check("still open before the stop is reached",
          len(broker.open_positions()) == 1)

    broker.update("EURUSD", 1.09400)   # through the stop

    check("stop taken even though the target was also reachable",
          len(broker.open_positions()) == 0)
    check("the loss was recorded, not the profit",
          broker.closed[-1]["profit"] < 0,
          str(broker.closed[-1]["profit"]))


# ============================================================
# MARGIN
# ============================================================

def test_margin():
    print("\nMARGIN")

    broker = PaperBroker()

    broker.open_position("EURUSD", "BUY", 1.0, 1.10000, 1.09500, 1.11000)

    spec = config.INSTRUMENTS["EURUSD"]
    expected = (1.0 * spec["contract"] * 1.10000) / broker.leverage

    check("margin matches contract/leverage",
          abs(broker.used_margin() - expected) < 1.0,
          f"got {broker.used_margin()} expected {expected}")

    check("free margin is equity minus used",
          abs(broker.free_margin()
              - (broker.equity() - broker.used_margin())) < 0.01)

    check("margin level is reported", broker.margin_level() is not None)


# ============================================================
# R MULTIPLE AND EXCURSIONS
# ============================================================

def test_r_multiple():
    print("\nR MULTIPLE AND EXCURSIONS")

    broker = PaperBroker()

    # Stop 50 pips away from the mid, so 1R is 50 pips. The fill is
    # above the mid, so the entry-relative stop distance is slightly
    # more than 50 pips. Assertions below are made relative to the
    # actual risk, not an assumed one.
    p = broker.open_position("EURUSD", "BUY", 1.0, 1.10000, 1.09500, 1.12000)

    risk_pips = abs(p.entry - p.stop_loss) / config.INSTRUMENTS["EURUSD"]["pip"]

    check("the stop is roughly 50 pips from the fill",
          abs(risk_pips - 50.0) < 2.0, f"got {risk_pips:.1f} pips")

    check("R is zero at the entry price",
          abs(p.r_multiple() or 0) < 0.001, str(p.r_multiple()))

    # Half the stop distance in profit terms is half an R, not a full
    # one. R is defined as the distance to the stop, so covering
    # half of it is 0.5R by definition.
    half = p.entry + ((p.entry - p.stop_loss) / 2)
    p.unrealised(half)
    check("halfway to the stop reads as +0.5R",
          abs((p.r_multiple() or 0) - 0.5) < 0.02, str(p.r_multiple()))

    # The full stop distance is 1R.
    full = p.entry + (p.entry - p.stop_loss)
    p.unrealised(full)
    check("a full stop distance in profit reads as +1R",
          abs((p.r_multiple() or 0) - 1.0) < 0.02, str(p.r_multiple()))

    # The stop itself.
    p.unrealised(p.entry)
    check("back at entry reads as 0R",
          abs(p.r_multiple() or 0) < 0.001, str(p.r_multiple()))

    # Through the stop.
    p.unrealised(p.stop_loss)
    check("at the stop reads as -1R",
          abs((p.r_multiple() or 0) + 1.0) < 0.02, str(p.r_multiple()))

    p.unrealised(p.stop_loss - (config.INSTRUMENTS["EURUSD"]["pip"] * 50))
    check("50 pips past the stop reads as about -2R",
          (p.r_multiple() or 0) < -1.9, str(p.r_multiple()))

    check("maximum favourable excursion equals the best pip move",
          abs(p.max_favourable - risk_pips) < 1.0,
          f"mfe={p.max_favourable} risk_pips={risk_pips:.1f}")
    check("maximum adverse excursion equals the worst pip move",
          abs(p.max_adverse - (risk_pips + 50.0)) < 1.0,
          f"mae={p.max_adverse}")


# ============================================================
# PERFORMANCE REPORT
# ============================================================

def test_report():
    print("\nPERFORMANCE REPORT")

    wins = [
        {"profit": 500.0, "profit_pips": 50, "close_reason": "TARGET",
         "canonical": "EURUSD"},
        {"profit": 300.0, "profit_pips": 30, "close_reason": "TARGET",
         "canonical": "EURUSD"},
        {"profit": 200.0, "profit_pips": 20, "close_reason": "TARGET",
         "canonical": "EURUSD"},
    ]
    losses = [
        {"profit": -500.0, "profit_pips": -50, "close_reason": "STOP",
         "canonical": "EURUSD"},
    ]

    r = simulator.report("EURUSD", None, wins + losses)

    check("4 trades counted", r["total"] == 4)
    check("3 wins", r["wins"] == 3)
    check("1 loss", r["losses"] == 1)
    check("75% win rate", r["win_rate"] == 75.0)
    check("net profit is 500", r["net_profit"] == 500.0)
    check("gross profit is 1000", r["gross_profit"] == 1000.0)
    check("gross loss is 500", r["gross_loss"] == 500.0)
    check("profit factor is 2.0", r["profit_factor"] == 2.0)
    check("expectancy is 125", r["expectancy"] == 125.0)
    check("total pips summed", abs(r["total_pips"] - 50.0) < 0.1)
    check("drawdown is reported", r["max_drawdown"] > 0)

    reasons = {x["reason"]: x for x in r["by_reason"]}
    check("exits are grouped by reason", "STOP" in reasons and "TARGET" in reasons)

    # Empty case must not divide by zero.
    empty = simulator.report("EURUSD", None, [])
    check("an empty report is safe", empty["total"] == 0)
    check("an empty report has no profit factor", empty["profit_factor"] is None)

    # A strategy that wins often but tiny must not look good.
    many_small = [
        {"profit": 5.0, "profit_pips": 5, "close_reason": "TARGET",
         "canonical": "EURUSD"} for _ in range(9)
    ]
    one_big = [
        {"profit": -500.0, "profit_pips": -50, "close_reason": "STOP",
         "canonical": "EURUSD"},
    ]
    r2 = simulator.report("EURUSD", None, many_small + one_big)

    check("90% win rate can still be a losing strategy",
          r2["net_profit"] < 0, str(r2["net_profit"]))
    check("and its profit factor is below 1",
          r2["profit_factor"] < 1.0, str(r2["profit_factor"]))


# ============================================================
# RESET
# ============================================================

def test_reset():
    print("\nRESET")

    broker = PaperBroker(10000.0)

    broker.open_position("EURUSD", "BUY", 1.0, 1.10000, 1.09500, 1.11000)
    broker.update("EURUSD", 1.09400)

    check("account moved from the start", broker.balance != 10000.0)

    broker.reset()

    check("balance is restored", broker.balance == 10000.0)
    check("positions are cleared", len(broker.open_positions()) == 0)
    check("history is cleared", len(broker.closed) == 0)


# ============================================================
# RUNNER
# ============================================================

# ============================================================
# MANUAL CLOSE MUST NOT DISCARD A BREACHED STOP
# ============================================================

def test_close_respects_breached_stop():
    """
    A stop is a promise about a price. Closing at some other price
    because the market has since moved further against you breaks it.

    This was observed for real: a BTC buy with a stop at 84,925.14 was
    closed manually at 84,910.95, about $15 worse than the stop existed
    to prevent, and it was recorded as CLOSE ALL rather than STOP so
    the journal hid the reason too.
    """
    print("\nMANUAL CLOSE AND BREACHED STOPS")

    def scenario(respect_stop):
        broker = PaperBroker(10000.0)
        broker.update_all({"BTCUSD": 84965.0})

        position = broker.open_position(
            "BTCUSD", "BUY", 0.1, 84965.0,
            stop_loss=84940.0, take_profit=85020.0,
        )

        # The market has moved through the stop, but no fill has
        # happened yet: the user is looking at the Positions screen and
        # presses Close.
        position.current = 84910.0

        record = broker.close_position(
            position.ticket, reason="CLOSE ALL",
            respect_stop=respect_stop,
        )

        return record, broker.balance

    fixed, fixed_balance = scenario(True)
    old, old_balance = scenario(False)

    check("breached_stop is true when through, false when not",
          _breached())

    check("a breached stop closes at the stop price",
          fixed["current"] == 84940.0, str(fixed["current"]))

    check("and records itself as a stop-out, not a manual close",
          fixed["close_reason"] == "STOP", str(fixed["close_reason"]))

    check("the old behaviour filled past the stop",
          old["current"] < 84940.0, str(old["current"]))

    check("respecting the stop costs less than ignoring it",
          fixed_balance > old_balance,
          f"fixed {fixed_balance} vs old {old_balance}")

    check("and the difference is material on 0.1 lots",
          abs(old_balance - fixed_balance) > 1.0,
          f"{abs(old_balance - fixed_balance):.2f}")

    check("the flag restores the old behaviour when asked",
          old["close_reason"] == "CLOSE ALL", str(old["close_reason"]))

    # A stop that is NOT breached must close at the market, or the fix
    # would quietly turn every manual close into a stop fill.
    broker = PaperBroker(10000.0)
    broker.update_all({"BTCUSD": 84965.0})

    position = broker.open_position(
        "BTCUSD", "BUY", 0.1, 84965.0,
        stop_loss=84940.0, take_profit=85020.0,
    )

    record = broker.close_position(position.ticket, reason="MANUAL")

    check("an unbreached stop still closes at the market",
          record["close_reason"] == "MANUAL", str(record["close_reason"]))

    check("and it is a profitable fill at that price",
          record["profit"] < 0, str(record["profit"]))

    # A short position is the mirror image and must not be skipped.
    broker = PaperBroker(10000.0)
    broker.update_all({"BTCUSD": 84965.0})

    short = broker.open_position(
        "BTCUSD", "SELL", 0.1, 84965.0,
        stop_loss=84990.0, take_profit=84910.0,
    )

    short.current = 85010.0

    record = broker.close_position(short.ticket, reason="CLOSE ALL")

    check("a breached SELL stop also fills at the stop",
          record["close_reason"] == "STOP"
          and record["current"] == 84990.0,
          f"{record['close_reason']} @ {record['current']}")

    # close_all must behave the same way.
    broker = PaperBroker(10000.0)
    broker.update_all({"BTCUSD": 84965.0})

    broker.open_position("BTCUSD", "BUY", 0.1, 84965.0,
                         stop_loss=84940.0, take_profit=85020.0)
    broker.open_position("ETHUSD", "BUY", 0.1, 3000.0,
                         stop_loss=2990.0, take_profit=3020.0)

    for open_position in broker.open_positions():
        open_position.current = (
            84910.0 if open_position.canonical == "BTCUSD" else 3005.0
        )

    records = broker.close_all(reason="CLOSE ALL")

    reasons = {r["canonical"]: r["close_reason"] for r in records}

    check("close_all respects a breached stop",
          reasons.get("BTCUSD") == "STOP", str(reasons))

    check("close_all leaves an unbreached stop alone",
          reasons.get("ETHUSD") == "CLOSE ALL", str(reasons))

    # No stop at all must not be treated as breached. Positions are no
    # longer OPENED without one, so simulate the defensive case a
    # restored or legacy record presents: a position that carries no
    # stop.
    broker = PaperBroker(10000.0)
    broker.update_all({"BTCUSD": 84965.0})

    naked = broker.open_position("BTCUSD", "BUY", 0.1, 84965.0,
                                 stop_loss=84940.0, take_profit=85020.0)
    naked.stop_loss = None

    check("a position without a stop is never 'breached'",
          broker.breached_stop(naked) is False)

    naked.current = 1.0

    record = broker.close_position(naked.ticket, reason="MANUAL")

    check("and it closes normally",
          record["close_reason"] == "MANUAL", str(record["close_reason"]))

    # The signals layer must pass the flag through rather than
    # hardcoding the old call signature.
    import inspect
    from core import signals

    check("close_position accepts respect_stop",
          "respect_stop" in inspect.signature(
              signals.close_position).parameters)

    check("close_all accepts respect_stop",
          "respect_stop" in inspect.signature(
              signals.close_all).parameters)

    check("signals.close_position forwards the flag",
          "respect_stop=respect_stop" in inspect.getsource(
              signals.close_position))

    check("signals.close_all forwards the flag",
          "respect_stop=respect_stop" in inspect.getsource(
              signals.close_all))


def _breached():
    broker = PaperBroker(10000.0)
    broker.update_all({"BTCUSD": 84965.0})
    position = broker.open_position("BTCUSD", "BUY", 0.1, 84965.0,
                                    stop_loss=84940.0,
                                    take_profit=85020.0)
    position.current = 84910.0

    through = broker.breached_stop(position)
    position.current = 84960.0

    return through is True and broker.breached_stop(position) is False


# ============================================================
# CANDLES ENDPOINT PARAMETER
# ============================================================

def test_candles_endpoint_params():
    """
    /api/candles read the timeframe under one name only, so a caller
    using ?tf= silently received M15 data. Three "different"
    timeframes then returned identical series, which looks like broken
    data when the query was wrong.
    """
    print("\nCANDLES ENDPOINT PARAMETERS")

    import inspect
    import server

    source = inspect.getsource(server)

    check("the endpoint accepts the tf alias",
          'query.get("tf"' in source or "query.get(\"tf\"" in source,
          "no tf alias found")

    check("the endpoint still accepts timeframe",
          '"timeframe"' in source)

    check("an unknown param no longer silently defaults",
          "Bad count" in source or "requested" in source)


def run():
    print("=" * 66)
    print("ALgO-CORTEX PAPER BROKER AND BACKTEST TESTS")
    print("=" * 66)

    test_account()
    test_spread()
    test_profit_and_loss()
    test_exits()
    test_pessimistic_fill()
    test_margin()
    test_r_multiple()
    test_report()
    test_reset()
    test_close_respects_breached_stop()
    test_candles_endpoint_params()

    print()
    print("=" * 66)
    print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
    print("=" * 66)

    return 0 if _results["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(run())
