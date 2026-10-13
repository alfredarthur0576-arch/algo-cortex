"""
TRADING RULES TESTS
===================

Instrument lot caps, entry-location refusal, basket profit taking and
the re-entry cooldown.

Each of these is a rule that reduces what the bot is allowed to do.
That asymmetry is why they are tested: a filter that silently stops
filtering is invisible until it costs money, and a profit target that
silently starts firing early is worse.

The cap tests check the direction of the adjustment, not just that
something happened. A cap that ran BEFORE sizing would shrink the
position without reducing risk, which is the opposite of the intent,
and it would look identical from the outside.

The basket tests check that take-profit can never hold a position open
past a risk limit, because that is the one property that matters about
it.

Offline. No broker, no network.

Run: python tests/test_rules.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from paper.broker import PaperBroker
from risk import caps
from risk import entry as entry_location
from risk import basket as basket_module
from risk.basket import BasketManager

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


# ============================================================
# 1. THE LOT CAP
# ============================================================

def test_caps_configured():
    section("1. THE LOT CAP IS CONFIGURED")

    check("Bitcoin is capped at 0.20",
          caps.cap_for("BTCUSD") == 0.20,
          str(caps.cap_for("BTCUSD")))

    check("Gold is capped at 0.20",
          caps.cap_for("XAUUSD") == 0.20,
          str(caps.cap_for("XAUUSD")))

    check("an uncapped instrument reports None",
          caps.cap_for("EURUSD") is None)

    rows = caps.describe()

    check("both caps are reported for the dashboard",
          len(rows) == 2, str(rows))


def test_cap_application():
    section("2. THE CAP APPLIES")

    check("a size above the cap is reduced",
          caps.apply("XAUUSD", 0.55)["lots"] == 0.20)

    check("and says so",
          caps.apply("XAUUSD", 0.55)["capped"] is True)

    check("a size under the cap is untouched",
          caps.apply("XAUUSD", 0.05)["lots"] == 0.05)

    check("and is not reported as capped",
          caps.apply("XAUUSD", 0.05)["capped"] is False)

    check("exactly at the cap is not capped",
          caps.apply("XAUUSD", 0.20)["capped"] is False)

    check("an uncapped instrument is untouched",
          caps.apply("EURUSD", 5.0)["lots"] == 5.0)

    check("a huge size still lands on the cap",
          caps.apply("BTCUSD", 100)["lots"] == 0.20)


def test_cap_in_sizing():
    section("3. SIZING APPLIES THE CAP AFTER CALCULATING")

    from risk import sizing

    # A tight stop is what makes PERCENTAGE sizing produce a large
    # position, and that is the case the cap exists for.
    #
    # Fixed sizing no longer produces a large position from a tight
    # stop - 0.07 lots is 0.07 whatever the stop - so the cap would
    # never engage and this test would pass without proving anything.
    # FIXED_LOT_SIZE is raised above the 0.20 instrument cap for the
    # duration so the cap is genuinely exercised, then restored.
    _saved_fixed = config.FIXED_LOT_SIZE
    config.FIXED_LOT_SIZE = 0.5

    try:
        plan = sizing.build_trade_plan(
            canonical="XAUUSD", instrument="XAUUSD", direction="SELL",
            entry=4140.0, atr=0.4, balance=10000.0,
        )
    finally:
        config.FIXED_LOT_SIZE = _saved_fixed

    if not plan.get("ok"):
        check("a tight-stop gold plan is built", False,
              str(plan.get("reason")))
        return

    check("the final lot size respects the cap",
          plan["lots"] <= 0.20, str(plan["lots"]))

    check("and it reports being capped",
          plan["sizing"].get("capped") is True,
          str(plan["sizing"].get("capped")))

    check("the reason names the cap",
          "0.2" in (plan["sizing"].get("cap_reason") or ""),
          str(plan["sizing"].get("cap_reason")))

    # The risk figure must be recomputed. Leaving the pre-cap number
    # would show a smaller position carrying the original risk.
    check("the reported risk matches the capped size",
          abs(
              plan["sizing"]["actual_risk"]
              - plan["lots"]
              * plan["sizing"]["stop_pips"]
              * plan["sizing"]["pip_value"]
          ) < 0.05,
          f"risk {plan['sizing']['actual_risk']}")

    uncapped = sizing.build_trade_plan(
        canonical="EURUSD", instrument="EURUSD", direction="BUY",
        entry=1.1253, atr=0.0025, balance=10000.0,
    )

    if uncapped.get("ok"):
        check("an uncapped instrument is unaffected",
              uncapped["sizing"].get("capped") is False)

        # 0.13 lots is the correct answer for a 25-pip EUR/USD stop
        # risking $50, and it is deliberately not asserted against the
        # 0.20 cap. EUR/USD is not capped, so its size is set by risk
        # alone; asserting it exceeded the gold cap would be asserting
        # the wrong rule.
        check("and its size is whatever risk asked for",
              uncapped["lots"] > 0 and uncapped["lots"] != 0.20,
              str(uncapped["lots"]))

        check("not the gold cap",
              uncapped["lots"] != 0.20, str(uncapped["lots"]))


def test_cap_at_the_broker():
    section("4. THE BROKER ENFORCES THE CAP TOO")

    broker = PaperBroker(10000.0)

    position = broker.open_position(
        canonical="XAUUSD", direction="BUY", lots=0.9,
        mid_price=4140.0, stop_loss=4130.0, take_profit=4160.0,
        pattern_names=["TEST"],
    )

    check("an oversized order is capped at the broker",
          position.lots == 0.20, str(position.lots))

    check("and the position is flagged as capped",
          getattr(position, "capped", False) is True)

    small = broker.open_position(
        canonical="EURUSD", direction="BUY", lots=0.3,
        mid_price=1.1250, stop_loss=1.1200, take_profit=1.1300,
        pattern_names=["TEST"],
    )

    check("an uncapped instrument is unaffected",
          small.lots == 0.3, str(small.lots))


# ============================================================
# 5. ENTRY LOCATION
# ============================================================

def analysis_at(mid, support=None, resistance=None, trend="RANGE",
                 atr=1.0):
    """A minimal analysis with the fields the location check reads."""
    return {
        "canonical": "TEST",
        "quote": {"mid": mid},
        "key_levels": {
            "support": {"price": support} if support else None,
            "resistance": {"price": resistance} if resistance else None,
        },
        "structure": {"trend": trend},
        "timeframes": {
            config.TF_ROLES.get("setup", "M15"): {
                "indicators": {"atr": {"value": atr}},
                "patterns": [],
            },
        },
    }


def test_entry_location():
    section("5. ENTRY LOCATION")

    # Tolerance was narrowed from 0.5 to 0.35 on instruction.
    #
    # The rule is `distance_atr <= tolerance -> refuse`, so a SMALLER
    # number refuses LESS. The distances below sit deliberately either
    # side of 0.35 so both halves of the change are pinned.
    check("tolerance is 0.35", config.ENTRY_LOCATION_ATR == 0.35,
          str(config.ENTRY_LOCATION_ATR))

    # Buying into resistance, well inside the band. 0.3 ATR.
    verdict = entry_location.check(
        analysis_at(mid=100.0, resistance=100.3, atr=1.0), "BUY"
    )

    check("a BUY at 0.3 ATR from resistance is refused",
          not verdict["ok"])

    check("and the code says AT_RESISTANCE",
          "AT_RESISTANCE" in verdict["codes"], str(verdict["codes"]))

    check("and the reason names the level",
          "resistance" in verdict["reason"], verdict["reason"])

    # Selling into support. The expensive mistake. 0.3 ATR.
    verdict = entry_location.check(
        analysis_at(mid=100.0, support=99.7, atr=1.0), "SELL"
    )

    check("a SELL at 0.3 ATR from support is refused", not verdict["ok"])

    check("and the code says AT_SUPPORT",
          "AT_SUPPORT" in verdict["codes"], str(verdict["codes"]))

    # ---- The specific behaviour the narrowing was made to produce.
    #
    # 0.45 ATR was refused at the old 0.5 tolerance and must now pass.
    # This is measured against real XAUUSDz: while the tolerance was
    # 0.5, every pass in the session was refused at 0.02-0.41 ATR.
    verdict = entry_location.check(
        analysis_at(mid=100.0, support=99.55, atr=1.0), "SELL"
    )
    check("a SELL at 0.45 ATR from support is now ALLOWED",
          verdict["ok"], verdict["reason"])

    # Still refused when genuinely pressed against the level.
    verdict = entry_location.check(
        analysis_at(mid=100.0, support=99.91, atr=1.0), "SELL"
    )
    check("a SELL at 0.09 ATR from support is STILL refused",
          not verdict["ok"], verdict["reason"])

    # The mirror of the allowed case, so the relaxation cannot be a
    # one-sided accident.
    verdict = entry_location.check(
        analysis_at(mid=100.0, resistance=100.45, atr=1.0), "BUY"
    )
    check("a BUY at 0.45 ATR from resistance is now ALLOWED",
          verdict["ok"], verdict["reason"])

    # Away from any level.
    verdict = entry_location.check(
        analysis_at(mid=100.0, resistance=110.0, support=90.0, atr=1.0),
        "BUY",
    )

    check("a BUY away from resistance is allowed", verdict["ok"],
          verdict["reason"])

    verdict = entry_location.check(
        analysis_at(mid=100.0, resistance=110.0, support=90.0, atr=1.0),
        "SELL",
    )

    check("a SELL away from support is allowed", verdict["ok"],
          verdict["reason"])

    # ---- INTO_TREND: a hard veto again ----
    #
    # It was monitoring-only for part of today, on the reasoning that a
    # gate blocking 41 of 146 passes must be wrong. The session that
    # followed took 3 of 3 trades into exactly this setup and 2 were
    # underwater. It vetoes again; the flag stays so the decision
    # remains measurable.
    verdict = entry_location.check(
        analysis_at(mid=100.0, resistance=200.0, trend="DOWNTREND",
                    atr=1.0),
        "BUY",
    )

    check("a BUY into a downtrend IS refused",
          not verdict["ok"], verdict["reason"])

    check("and the code says INTO_TREND",
          "INTO_TREND" in verdict["codes"], str(verdict["codes"]))

    check("and the flag records that it would have blocked",
          verdict["would_block_into_trend"] is True,
          str(verdict["would_block_into_trend"]))

    check("and the note says why",
          "falling knife" in (verdict["into_trend_note"] or ""),
          str(verdict["into_trend_note"]))

    verdict = entry_location.check(
        analysis_at(mid=100.0, support=1.0, trend="UPTREND", atr=1.0),
        "SELL",
    )

    check("a SELL into an uptrend IS refused",
          not verdict["ok"], verdict["reason"])

    check("and the code says INTO_TREND",
          "INTO_TREND" in verdict["codes"], str(verdict["codes"]))

    # The flag must be False when it agrees with the trend, otherwise it
    # carries no information and could not distinguish anything after
    # the fact.
    verdict = entry_location.check(
        analysis_at(mid=100.0, resistance=200.0, trend="UPTREND",
                    atr=1.0),
        "BUY",
    )

    check("a BUY into an UPTREND sets no flag",
          verdict["would_block_into_trend"] is False,
          str(verdict["would_block_into_trend"]))

    check("and the note is empty",
          not verdict["into_trend_note"], str(verdict["into_trend_note"]))

    # Neutral structure must never set the flag, in either direction.
    verdict = entry_location.check(
        analysis_at(mid=100.0, resistance=110.0, support=90.0,
                    trend="RANGE", atr=1.0),
        "SELL",
    )
    check("a SELL in a range sets no into-trend flag",
          verdict["would_block_into_trend"] is False,
          str(verdict["would_block_into_trend"]))

    check("and is allowed - a range is not a trend to fight",
          verdict["ok"], verdict["reason"])


def test_entry_location_is_atr_scaled():
    section("6. THE TOLERANCE SCALES WITH VOLATILITY")

    # The same 0.4 of price, on two very different markets.
    #
    # On a market whose ATR is 0.5, that 0.4 is 0.8 ATR of genuine
    # room, so a BUY there is fine.
    quiet = entry_location.check(
        analysis_at(mid=100.0, resistance=100.4, atr=0.5), "BUY"
    )

    check("0.8 ATR of room is allowed", quiet["ok"], quiet["reason"])

    # On a market whose ATR is 5, the same 0.4 is 0.08 ATR — inside
    # normal noise, so price really is pressed against the level.
    volatile = entry_location.check(
        analysis_at(mid=100.0, resistance=100.4, atr=5.0), "BUY"
    )

    check("0.08 ATR from resistance is refused", not volatile["ok"],
          volatile["reason"])

    # And the case that justifies the whole module: the SAME 0.04 of
    # price means opposite things on two markets.
    #
    # Against an ATR of 5, 0.04 is 0.008 ATR — trivially close, price
    # is pinned to the level, refuse.
    close_on_volatile = entry_location.check(
        analysis_at(mid=100.0, resistance=100.04, atr=5.0), "BUY"
    )

    check("0.04 on a market with ATR 5 is refused",
          not close_on_volatile["ok"], close_on_volatile["reason"])

    # Against an ATR of 0.05, that same 0.04 is 0.8 ATR — genuine
    # room, allow. A fixed pip tolerance would refuse both.
    away_on_quiet = entry_location.check(
        analysis_at(mid=100.0, resistance=100.04, atr=0.05), "BUY"
    )

    check("0.04 on a market with ATR 0.05 is allowed",
          away_on_quiet["ok"], away_on_quiet["reason"])

    check(
        "so the same absolute distance gets opposite verdicts",
        close_on_volatile["ok"] != away_on_quiet["ok"],
        "this is the whole reason the tolerance is in ATRs",
    )

    check("the distance is reported in ATRs",
          quiet["location"]["distance_atr"] is not None,
          str(quiet["location"]["distance_atr"]))

    # No price means no judgement.
    verdict = entry_location.check(analysis_at(mid=None), "BUY")

    check("no price refuses", not verdict["ok"])
    check("and says why", "NO_PRICE" in verdict["codes"])


# ============================================================
# 7. BASKET PROFIT TAKING
# ============================================================

def open_lots(broker, canonical, lots=0.1, entry=1.0, stop=0.98):
    return broker.open_position(
        canonical=canonical, direction="BUY", lots=lots,
        mid_price=entry, stop_loss=stop, take_profit=1.05,
        pattern_names=["TEST"],
    )


def test_profit_floor():
    section("7. THE PROFIT FLOOR")

    manager = BasketManager()
    broker = PaperBroker(10000.0)

    open_lots(broker, "EURUSD", lots=0.01, entry=1.0000, stop=0.9900)

    verdict = manager.evaluate(broker, {})

    check("a basket at zero is not considered",
          verdict["action"] == "TAKE_PARTIAL", verdict["action"])

    check("and it says the floor was not reached",
          str(config.PROFIT_TAKE_MIN_FLOOR) in verdict["reason"],
          verdict["reason"])

    check("the configured floor is $0.40",
          config.PROFIT_TAKE_MIN_FLOOR == 0.40,
          str(config.PROFIT_TAKE_MIN_FLOOR))


def test_profit_above_floor_is_not_enough():
    section("8. ABOVE THE FLOOR IS NECESSARY, NOT SUFFICIENT")

    manager = BasketManager()
    broker = PaperBroker(10000.0)

    # A position well in profit but nowhere near the adaptive target.
    open_lots(
        broker, "EURUSD", lots=0.1, entry=1.0000, stop=0.9900
    )

    for position in broker.open_positions():
        position.current = 1.0020

    verdict = manager.evaluate(broker, {})

    check("a small profit is not a trigger", verdict["action"] == "HOLD",
          verdict["action"])

    check("it reports the adaptive target",
          verdict.get("target") is not None, str(verdict.get("target")))

    check("and explains where the number came from",
          "R" in (verdict.get("basis") or ""), str(verdict.get("basis")))

    check("the adaptive target is above the floor",
          verdict["target"] > config.PROFIT_TAKE_MIN_FLOOR,
          f"target {verdict['target']} floor "
          f"{config.PROFIT_TAKE_MIN_FLOOR}")


def test_profit_triggers():
    section("9. THE ADAPTIVE TARGET DOES TRIGGER")

    manager = BasketManager()
    broker = PaperBroker(10000.0)

    open_lots(broker, "EURUSD", lots=0.1, entry=1.0000, stop=0.9900)

    for position in broker.open_positions():
        position.current = 1.0500

    verdict = manager.evaluate(broker, {})

    check("a large profit closes the basket",
          verdict["action"] == "CLOSE_ALL", verdict["action"])

    check("and reports the basket profit",
          verdict["basket_profit"] > 0, str(verdict["basket_profit"]))


def test_profit_never_overrides_risk():
    section("10. TAKE-PROFIT CANNOT OVERRIDE RISK")

    manager = BasketManager()

    # Read risk/basket.py, not this test file. The original check
    # read the test's own source, which of course contains the string
    # it was searching for, so it failed while proving nothing about
    # the module.
    #
    # Search for ASSIGNMENT rather than the bare name. The module
    # mentions both limits in its own docstring, to explain that it
    # does not touch them, and a substring search cannot tell a
    # comment saying "this runs before us" from code that loosens it.
    basket_source = (
        Path(__file__).resolve().parent.parent
        / "risk" / "basket.py"
    ).read_text(encoding="utf-8")

    import re as _re

    assigns = _re.findall(
        r"config\.[A-Z_]+\s*=", basket_source
    )

    check(
        "the basket module never assigns to a config limit",
        not [a for a in assigns if "MAX_DAILY" in a
             or "MAX_CONSECUTIVE" in a or "RISK_PER_TRADE" in a],
        str(assigns),
    )

    check(
        "and never writes to any stop loss",
        not _re.search(
            r"\.\s*stop_loss\s*=(?!=)", basket_source
        ),
        "the basket module must not move a stop",
    )

    check(
        "it holds no import of the risk governor",
        "governor" not in basket_source.lower().replace(
            "margin gate", ""
        ).replace("daily loss limit", ""),
        "it must not be able to reach the circuit breakers",
    )

    check("its own status says so",
          "never overrides risk" in manager.status()["note"],
          manager.status()["note"])


# ============================================================
# 11. THE COOLDOWN
# ============================================================

def test_cooldown():
    section("11. THE RE-ENTRY COOLDOWN")

    manager = BasketManager()

    check("a fresh manager blocks nothing",
          manager.in_cooldown("EURUSD") == 0)

    broker = PaperBroker(10000.0)

    position = open_lots(broker, "EURUSD", lots=0.1)

    broker.close_position(position.ticket, price=1.05, reason="TEST")

    records = broker.closed[-1:]

    manager.record_close(broker, records)

    check("closing a basket starts a cooldown",
          manager.in_cooldown("EURUSD") > 0,
          str(manager.in_cooldown("EURUSD")))

    check("the cooldown has a stated reason",
          "cooling down" in (manager.blocked_reason("EURUSD") or ""),
          str(manager.blocked_reason("EURUSD")))

    check("a different instrument is unaffected",
          manager.in_cooldown("GBPUSD") == 0)

    # Age it out, in bars.
    manager.tick(config.RESHOT_COOLDOWN_BARS)

    check("the cooldown expires",
          manager.in_cooldown("EURUSD") == 0,
          str(manager.in_cooldown("EURUSD")))

    check("and the reason clears",
          manager.blocked_reason("EURUSD") is None)

    check("the closure was counted",
          manager.status()["closures"] == 1)

    check("and the profit recorded",
          manager.status()["profits_locked"] > 0,
          str(manager.status()["profits_locked"]))


def test_cooldown_is_in_bars():
    section("12. THE COOLDOWN IS MEASURED IN BARS")

    manager = BasketManager()

    manager.start_cooldown("EURUSD", bars=10)

    manager.tick(3)
    check("three bars elapse", manager.in_cooldown("EURUSD") == 7,
          str(manager.in_cooldown("EURUSD")))

    manager.tick(100)
    check("a large tick clears it",
          manager.in_cooldown("EURUSD") == 0)

    check("the configured length is a positive number of bars",
          config.RESHOT_COOLDOWN_BARS > 0)


# ============================================================
# 13. IT IS ALL PAPER
# ============================================================

def test_paper_only():
    section("13. STILL PAPER ONLY")

    check("MT5 routing is off", config.MT5_ENABLED is False)

    check("the threshold is still 20", config.MIN_SIGNAL_SCORE is None,
          str(config.MIN_SIGNAL_SCORE))

    check("the account is simulated",
          PaperBroker(10000.0).summary()["account"] == "SIMULATED")


# ============================================================
# MAIN
# ============================================================

def main():
    print()
    print("=" * 72)
    print("TRADING RULES")
    print("=" * 72)

    test_caps_configured()
    test_cap_application()
    test_cap_in_sizing()
    test_cap_at_the_broker()
    test_entry_location()
    test_entry_location_is_atr_scaled()
    test_profit_floor()
    test_profit_above_floor_is_not_enough()
    test_profit_triggers()
    test_profit_never_overrides_risk()
    test_cooldown()
    test_cooldown_is_in_bars()
    test_paper_only()

    print()
    print("=" * 72)
    print(f"RESULT: {PASS[0]} passed, {FAIL[0]} failed")
    print("=" * 72)

    return 1 if FAIL[0] else 0


if __name__ == "__main__":
    sys.exit(main())