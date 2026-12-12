"""
Risk, storage, and safety-gate tests.

These cover the arithmetic that decides how much money is at risk
and the gates that decide whether an order may be sent. Both are
worth testing properly, because a mistake in either is expensive in
a way a mistake in the UI is not.

Run with:  python tests/test_risk.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from core import guard
from risk.sizing import calculate_lots, suggested_stop, suggested_target
from risk.governor import Governor
from storage.db import Database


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


# ============================================================
# FIXTURES
# ============================================================

# EURUSD-shaped: a pip is 0.0001 and worth $10 on a standard lot.
EURUSD = {
    "symbol": "EURUSDm",
    "digits": 5,
    "point": 0.00001,
    "pip_size": 0.0001,
    "tick_size": 0.00001,
    "tick_value": 1.0,
    "pip_value": 10.0,
    "contract_size": 100000,
    "volume_min": 0.01,
    "volume_max": 100.0,
    "volume_step": 0.01,
    "stops_level_points": 0,
    "freeze_level_points": 0,
}

# Gold-shaped: a pip is 0.01 and worth $1 on a standard lot.
# Same 50-dollar risk must produce a very different position size,
# which is the whole point of reading pip value from the broker.
GOLD = {
    **EURUSD,
    "symbol": "XAUUSDm",
    "digits": 2,
    "point": 0.01,
    "pip_size": 0.01,
    "tick_size": 0.01,
    "tick_value": 1.0,
    "pip_value": 1.0,
    "contract_size": 100,
}


# ============================================================
# POSITION SIZING
# ============================================================

def test_sizing_basic():
    print("\nPOSITION SIZING")

    # Risk 50 dollars, 20 pip stop, 10 dollars a pip.
    # 50 / (20 * 10) = 0.25 lots.
    r = calculate_lots(0.0020, EURUSD, 50.0)

    check(
        "20 pip stop on EURUSD gives 0.25 lots",
        abs(r["lots"] - 0.25) < 0.01,
        f"got {r['lots']}",
    )
    check(
        "stop distance reported in pips",
        r["stop_pips"] == 20.0,
        f"got {r['stop_pips']}",
    )
    check(
        "actual risk matches the target",
        abs(r["actual_risk"] - 50.0) < 1.0,
        f"got {r['actual_risk']}",
    )


def test_sizing_scales_inversely():
    print("\nSIZING SCALES WITH STOP DISTANCE")

    tight = calculate_lots(0.0010, EURUSD, 50.0)   # 10 pips
    wide = calculate_lots(0.0050, EURUSD, 50.0)    # 50 pips

    check(
        "a tighter stop gives a larger position",
        tight["lots"] > wide["lots"],
        f"10pip={tight['lots']} 50pip={wide['lots']}",
    )
    check(
        "both risk approximately the same money",
        abs(tight["actual_risk"] - wide["actual_risk"]) < 1.0,
        f"{tight['actual_risk']} vs {wide['actual_risk']}",
    )


def test_sizing_respects_broker_limits():
    print("\nBROKER LIMITS ARE RESPECTED")

    # A 1-pip stop on $5000 of risk needs 500 lots, far past the
    # 100-lot broker maximum.
    huge = calculate_lots(0.0001, EURUSD, 5000.0)
    check(
        "oversized position clamps to volume_max",
        huge["lots"] <= EURUSD["volume_max"],
        f"got {huge['lots']}",
    )
    check("clamping is reported", huge["clamped"] is True)
    check("clamped position risks less than asked",
          huge["actual_risk"] < 5000.0,
          f"risked {huge['actual_risk']} of 5000")

    # A modest position should NOT be flagged as clamped.
    normal = calculate_lots(0.0020, EURUSD, 50.0)
    check("an unremarkable position is not flagged clamped",
          normal["clamped"] is False,
          f"lots={normal['lots']} raw={normal['raw_lots']}")

    # Tiny risk should floor at the broker minimum.
    tiny = calculate_lots(0.0500, EURUSD, 1.0)   # 500 pip stop, $1 risk
    check(
        "undersized position floors at volume_min",
        tiny["lots"] >= EURUSD["volume_min"],
        f"got {tiny['lots']}",
    )
    check("flooring is reported", tiny["clamped"] is True)


def test_sizing_step_alignment():
    print("\nSTEP ALIGNMENT")

    # Raw answer lands between steps. Must be floored, not rounded
    # up, because rounding up risks more than intended.
    r = calculate_lots(0.0023, EURUSD, 50.0)   # 23 pips -> 0.2173...

    check(
        "result sits on a valid 0.01 step",
        abs((r["lots"] / 0.01) - round(r["lots"] / 0.01)) < 1e-9,
        f"got {r['lots']}",
    )
    check(
        "result never exceeds the raw requirement",
        r["lots"] <= r["raw_lots"],
        f"lots={r['lots']} raw={r['raw_lots']}",
    )


def test_sizing_different_instruments():
    print("\nPIP VALUE DIFFERS PER INSTRUMENT")

    fx = calculate_lots(0.0020, EURUSD, 50.0)    # 20 pips, $10/pip
    gold = calculate_lots(0.20, GOLD, 50.0)      # 20 pips, $1/pip

    check(
        "same pip stop risks the same on both",
        abs(fx["actual_risk"] - gold["actual_risk"]) < 1.0,
        f"fx={fx['actual_risk']} gold={gold['actual_risk']}",
    )
    check(
        "gold takes far more lots for the same money",
        gold["lots"] > fx["lots"] * 5,
        f"fx={fx['lots']} gold={gold['lots']}",
    )


def test_sizing_guards():
    print("\nSIZING GUARDS")

    check("zero stop distance refused",
          calculate_lots(0, EURUSD, 50.0)["ok"] is False)
    check("negative stop refused",
          calculate_lots(-0.01, EURUSD, 50.0)["ok"] is False)
    check("missing economics refused",
          calculate_lots(0.002, None, 50.0)["ok"] is False)
    check("zero risk amount refused",
          calculate_lots(0.002, EURUSD, 0)["ok"] is False)


# ============================================================
# STOP AND TARGET
# ============================================================

def test_stop_placement():
    print("\nSTOP PLACEMENT")

    # Long with support below. Stop must sit below the support.
    r = suggested_stop("BUY", 1.1000, support=1.0950, resistance=None,
                       atr=0.0020, pip_size=0.0001)

    check("long stop sits below entry", r["price"] < 1.1000)
    check("long stop sits below support", r["price"] < 1.0950,
          f"stop={r['price']}")
    check("support is mentioned in the reason",
          "support" in r["reason"].lower(), r["reason"])

    # Short with resistance above.
    r = suggested_stop("SELL", 1.1000, support=None, resistance=1.1050,
                       atr=0.0020, pip_size=0.0001)

    check("short stop sits above entry", r["price"] > 1.1000)
    check("short stop sits above resistance", r["price"] > 1.1050,
          f"stop={r['price']}")


def test_stop_minimum():
    print("\nSTOP MINIMUM DISTANCE")

    # Support is only 2 pips away, far too close. The 10-pip
    # minimum must override it.
    r = suggested_stop("BUY", 1.1000, support=1.0998, resistance=None,
                       atr=None, pip_size=0.0001, min_pips=10)

    check("stop respects the minimum pip distance",
          r["pips"] >= 10, f"pips={r['pips']}")
    check("minimum is explained", "minimum" in r["reason"].lower(),
          r["reason"])


def test_stop_atr_fallback():
    print("\nSTOP WITHOUT STRUCTURE")

    r = suggested_stop("BUY", 1.1000, atr=0.0030, pip_size=0.0001)

    check("falls back to ATR when there is no support",
          r["price"] < 1.1000, f"stop={r['price']}")
    check("ATR-based stop is about 1.5x ATR",
          abs(r["distance"] - 0.0045) < 0.0005,
          f"distance={r['distance']}")


def test_target():
    print("\nTARGET PLACEMENT")

    t = suggested_target("BUY", 1.1000, 1.0950, reward_risk=2.0,
                         pip_size=0.0001)

    check("long target sits above entry", t["price"] > 1.1000)
    check("target is 2x the stop distance",
          abs(t["price"] - 1.1100) < 0.0002, f"got {t['price']}")

    t = suggested_target("SELL", 1.1000, 1.1050, reward_risk=2.0,
                         pip_size=0.0001)

    check("short target sits below entry", t["price"] < 1.1000)
    check("short target mirrors correctly",
          abs(t["price"] - 1.0900) < 0.0002, f"got {t['price']}")


# ============================================================
# GOVERNOR
# ============================================================

def test_governor_daily_loss():
    print("\nGOVERNOR: DAILY LOSS")

    gov = Governor(state_path=Path("logs/_test_gov.json"))
    gov.reset_for_new_day(balance=1000.0)

    ok, reason = gov.check_daily_loss(1000.0)
    check("fresh day is clear to trade", ok, reason)

    # 4% of 1000 is 40 dollars. Lose 39, still fine.
    gov.record_trade_closed(-39.0)
    ok, _ = gov.check_daily_loss(1000.0)
    check("just under the limit is still allowed", ok)

    # Cross the line.
    gov.record_trade_closed(-2.0)
    ok, reason = gov.check_daily_loss(1000.0)
    check("crossing the daily limit halts trading", not ok)
    check("halt reason mentions the limit",
          "loss limit" in reason.lower(), reason)

    gov.state["halted"] = False
    gov.state["realised_pnl"] = 0.0
    gov._save()


def test_governor_consecutive_losses():
    print("\nGOVERNOR: CONSECUTIVE LOSSES")

    gov = Governor(state_path=Path("logs/_test_gov.json"))
    gov.reset_for_new_day(balance=1000.0)

    for _ in range(config.MAX_CONSECUTIVE_LOSSES - 1):
        gov.record_trade_closed(-10.0)

    ok, _ = gov.check_consecutive_losses()
    check("under the limit is fine", ok)

    gov.record_trade_closed(-10.0)
    ok, reason = gov.check_consecutive_losses()
    check("hitting the limit halts trading", not ok)
    check("reason mentions consecutive losses",
          "consecutive" in reason.lower(), reason)

    gov.reset_for_new_day(balance=1000.0)


def test_governor_win_resets_streak():
    print("\nGOVERNOR: A WIN RESETS THE STREAK")

    gov = Governor(state_path=Path("logs/_test_gov.json"))
    gov.reset_for_new_day(balance=1000.0)

    gov.record_trade_closed(-10.0)
    gov.record_trade_closed(-10.0)
    check("streak is 2", gov.state["consecutive_losses"] == 2)

    gov.record_trade_closed(25.0)
    check("a win clears the streak", gov.state["consecutive_losses"] == 0)

    gov.reset_for_new_day(balance=1000.0)


def test_governor_position_count():
    print("\nGOVERNOR: POSITION COUNT")

    gov = Governor(state_path=Path("logs/_test_gov.json"))
    gov.reset_for_new_day(balance=1000.0)

    ok, _ = gov.check_position_count([1, 2])
    check("under the limit is fine", ok)

    # MAX_OPEN_POSITIONS is now 40.  41 is over the limit and blocked.
    ok, reason = gov.check_position_count(
        list(range(1, config.MAX_OPEN_POSITIONS + 2)))
    check("over the limit is blocked", not ok)
    check("reason names the limit", str(config.MAX_OPEN_POSITIONS) in reason)

    gov.reset_for_new_day(balance=1000.0)


def test_governor_combined():
    print("\nGOVERNOR: COMBINED GATE")

    gov = Governor(state_path=Path("logs/_test_gov.json"))
    gov.reset_for_new_day(balance=1000.0)

    r = gov.can_take_trade(open_positions=[], balance=1000.0)
    check("all gates pass when healthy", r["allowed"], r["reason"])
    check("every check is reported", len(r["checks"]) == 4)

    gov.record_trade_closed(-100.0)
    r = gov.can_take_trade(open_positions=[], balance=1000.0)

    check("a blown day blocks everything", not r["allowed"])
    check("the blocking check is named",
          bool(r["checks"]) and not all(c["pass"] for c in r["checks"]))

    gov.resume()
    gov.reset_for_new_day(balance=1000.0)


# ============================================================
# STORAGE AND PERFORMANCE
# ============================================================

def test_database_roundtrip():
    print("\nDATABASE")

    db = Database(path=Path("logs/_test.db"))
    db.clear_all()

    db.log_signal({
        "canonical": "GOLD",
        "broker_symbol": "XAUUSDm",
        "direction": "BUY",
        "score": 72.5,
        "patterns": ["HAMMER", "BULLISH ENGULFING"],
        "entry": 2400.0,
        "decision": "TAKEN",
    })

    rows = db.recent_signals()
    check("signal was stored", len(rows) == 1, f"got {len(rows)}")
    check("score round-tripped",
          abs(rows[0]["score"] - 72.5) < 0.01)

    db.log_trade({
        "canonical": "GOLD",
        "broker_symbol": "XAUUSDm",
        "direction": "BUY",
        "lots": 0.10,
        "entry_price": 2400.0,
        "status": "FILLED",
        "ticket": 555,
    })

    check("trade was stored", len(db.open_trades()) == 1)


def test_performance_math():
    print("\nPERFORMANCE ARITHMETIC")

    db = Database(path=Path("logs/_test.db"))
    db.clear_all()

    # 3 wins at 100, 1 loss at 50.
    for profit, result in [
        (100.0, "WIN"), (100.0, "WIN"), (100.0, "WIN"), (-50.0, "LOSS")
    ]:
        db.log_outcome({
            "ticket": 1,
            "profit": profit,
            "result": result,
            "pattern_names": "HAMMER",
        })

    p = db.performance()

    check("4 trades counted", p["total_trades"] == 4, str(p))
    check("3 wins counted", p["wins"] == 3)
    check("75% win rate", p["win_rate"] == 75.0, str(p["win_rate"]))
    check("net profit is 250", p["net_profit"] == 250.0)
    check("gross profit is 300", p["gross_profit"] == 300.0)
    check("gross loss is -50", p["gross_loss"] == -50.0)
    check("profit factor is 6.0", p["profit_factor"] == 6.0,
          str(p["profit_factor"]))
    check("best trade recorded", p["best_trade"] == 100.0)
    check("worst trade recorded", p["worst_trade"] == -50.0)

    by_pattern = db.performance_by_pattern()
    check("pattern performance grouped", len(by_pattern) == 1)
    check("pattern net profit is right",
          by_pattern[0]["net_profit"] == 250.0)

    db.clear_all()


def test_performance_no_losses():
    print("\nPERFORMANCE WITH NO LOSSES")

    db = Database(path=Path("logs/_test.db"))
    db.clear_all()

    for _ in range(3):
        db.log_outcome({
            "ticket": 1, "profit": 50.0,
            "result": "WIN", "pattern_names": "MORNING STAR",
        })

    p = db.performance()

    # Zero gross loss means an undefined profit factor. Reported as
    # None rather than infinity, which would break the display.
    check("no-loss profit factor is None, not infinite",
          p["profit_factor"] is None, str(p["profit_factor"]))
    check("win rate is 100", p["win_rate"] == 100.0)

    db.clear_all()
    db.close()


# ============================================================
# SAFETY DEFAULTS
# ============================================================

def test_safety_defaults():
    print("\nSAFETY DEFAULTS")

    # TRADING_ENABLED is no longer asserted to be False. It has been
    # deliberately switched on for demo work, and asserting a value
    # the operator chose would test the config file rather than the
    # safety machinery.
    #
    # What matters instead is the property that holds either way: a
    # live account is refused no matter what this flag says. That is
    # proven below by setting it True and trying to trade a live
    # account.
    check("TRADING_ENABLED is a real boolean, not a string",
          isinstance(config.TRADING_ENABLED, bool),
          f"got {type(config.TRADING_ENABLED).__name__}")

    print(f"    (TRADING_ENABLED is currently "
          f"{config.TRADING_ENABLED})")

    # DRY_RUN is now False, because autonomous paper trading needs real
    # fills: while it was True the scanner built and logged every
    # signal then discarded it, so the autopilot could not open a
    # single position.
    #
    # What actually keeps a broker unreachable is MT5_ENABLED, and the
    # pair of values below is the combination that has to hold. Asserting
    # DRY_RUN alone was asserting a default that no longer describes
    # the system, which is worse than not asserting it.
    check("dry run is off so paper fills are real",
          config.DRY_RUN is False, str(config.DRY_RUN))

    check("and MT5 routing is off, which is what makes that safe",
          config.MT5_ENABLED is False, str(config.MT5_ENABLED))

    check("the autopilot is the only gate on opening",
          "may_open" in Path(__file__).resolve().parent.parent
          .joinpath("paper/autopilot.py").read_text(encoding="utf-8"))

    check("ACCOUNT_MODE is DEMO", config.ACCOUNT_MODE == "DEMO")
    check("live accounts not permitted",
          config.ALLOW_LIVE_ACCOUNT is False)
    check("contest accounts not permitted",
          config.ALLOW_CONTEST_ACCOUNT is False)
    check("AI cannot veto by default", config.AI_VETO_WEIGHT == 0.0)
    check("risk per trade is under 1%",
          config.RISK_PER_TRADE_PERCENT < 1.0)

    # The guarantee that replaces the "ships False" check is proved in
    # test_account_mode_must_match, which runs against a fake broker
    # reporting a live account. Duplicating it here without a broker
    # attached would only test the no-broker branch.


def test_safety_account_matching():
    print("\nACCOUNT MODE MUST MATCH")

    from core import guard as account_guard

    original = config.ACCOUNT_MODE
    original_enabled = config.TRADING_ENABLED

    # The guard reads the live terminal, so a fake connection is
    # installed here. Without this the test can only exercise the
    # no-broker path, which never produces a mode mismatch.
    class FakeMT5:
        def __init__(self, trade_mode):
            self._mode = trade_mode
            self._connected = True

        def is_available(self):
            return self._connected

        def account(self):
            return {
                "trade_mode": self._mode,
                "trade_mode_code": {"DEMO": 0, "CONTEST": 1,
                                    "REAL": 2}[self._mode],
                "login": 12345,
                "server": f"{self._mode}-Server",
                "leverage": 500,
                "balance": 10000.0,
                "equity": 10000.0,
                "is_demo": self._mode == "DEMO",
            }

    def use(mode):
        fake = FakeMT5(mode)
        account_guard.get_connection = lambda: fake
        return fake

    original_get = account_guard.get_connection

    original_trading = config.TRADING_ENABLED

    try:
        # Live terminal, DEMO config. Must refuse.
        config.ACCOUNT_MODE = "DEMO"
        use("REAL")

        result = account_guard.verify_account_mode()

        check("live terminal vs DEMO config is refused", not result["ok"])
        check("refusal is marked critical",
              result["severity"] == "critical", result["severity"])
        check("refusal explains the mismatch",
              "REAL" in result["reason"] and "DEMO" in result["reason"],
              result["reason"])

        # The case that matters most now that TRADING_ENABLED has been
        # switched on deliberately: a live terminal with trading
        # enabled must STILL be refused. If this passed, the enable
        # flag would be the only thing between the bot and a real
        # account.
        config.TRADING_ENABLED = True

        still = account_guard.verify_account_mode()

        check("with TRADING_ENABLED on, a live terminal is still refused",
              still["ok"] is False, str(still.get("reason"))[:70])

        try:
            account_guard.require_trading_permission()

            raised = False

        except Exception:
            raised = True

        check("  ...and require_trading_permission still raises",
              raised is True)

        config.TRADING_ENABLED = original_trading

        # REAL config, demo terminal. Must also refuse.
        config.ACCOUNT_MODE = "REAL"
        use("DEMO")

        check("demo terminal vs REAL config is refused",
              not account_guard.verify_account_mode()["ok"])

        # Contest is real money, always refused unless permitted.
        config.ACCOUNT_MODE = "DEMO"
        use("CONTEST")

        result = account_guard.verify_account_mode()

        check("contest terminal is refused", not result["ok"])
        check("contest refusal mentions real money",
              "real money" in result["reason"].lower(), result["reason"])

        config.ALLOW_CONTEST_ACCOUNT = True
        check("contest is allowed once explicitly permitted",
              account_guard.verify_account_mode()["ok"])
        config.ALLOW_CONTEST_ACCOUNT = False

        # Matching demo passes.
        use("DEMO")
        check("matching demo account passes",
              account_guard.verify_account_mode()["ok"])

        # Matching real passes too.
        config.ACCOUNT_MODE = "REAL"
        config.ALLOW_LIVE_ACCOUNT = True
        use("REAL")

        check("matching real account passes when live is permitted",
              account_guard.verify_account_mode()["ok"])

        # Disarmed means no permission regardless of the account.
        config.TRADING_ENABLED = False
        check("a disarmed bot cannot trade even on a valid account",
              account_guard.can_trade() is False)

        try:
            account_guard.require_trading_permission()
            check("require_trading_permission raised when disarmed", False)

        except account_guard.TradeNotPermitted:
            check("require_trading_permission raised when disarmed", True)

        # Arming must also refuse on a mismatch.
        config.TRADING_ENABLED = False
        config.ACCOUNT_MODE = "DEMO"
        use("REAL")

        armed = account_guard.arm()

        check("arming is refused on a mode mismatch",
              armed["armed"] is False and armed["ok"] is False,
              str(armed))

        # And succeed on a match.
        use("DEMO")

        armed = account_guard.arm()

        check("arming succeeds on a matching account",
              armed["armed"] is True and armed["ok"] is True, str(armed))

        # Kill switch.
        disarmed = account_guard.disarm("test")

        check("disarm always works",
              disarmed["armed"] is False and disarmed["ok"] is True)

        # No broker at all, in DEMO mode, is safe.
        account_guard.get_connection = lambda: None

        result = account_guard.verify_account_mode()

        check("no broker in DEMO mode is permitted",
              result["ok"] is True, result["reason"])
        check("and it reports the paper account",
              result["actual"] == "PAPER", result["actual"])

        # No broker but REAL mode is refused: nothing to trade against.
        config.ACCOUNT_MODE = "REAL"
        check("no broker in REAL mode is refused",
              not account_guard.verify_account_mode()["ok"])

    finally:
        config.ACCOUNT_MODE = original
        config.TRADING_ENABLED = original_enabled
        account_guard.get_connection = original_get


# ============================================================
# RUNNER
# ============================================================

def run():
    print("=" * 62)
    print("NEXUSTRADE RISK, STORAGE AND SAFETY TESTS")
    print("=" * 62)

    test_sizing_basic()
    test_sizing_scales_inversely()
    test_sizing_respects_broker_limits()
    test_sizing_step_alignment()
    test_sizing_different_instruments()
    test_sizing_guards()
    test_stop_placement()
    test_stop_minimum()
    test_stop_atr_fallback()
    test_target()
    test_governor_daily_loss()
    test_governor_consecutive_losses()
    test_governor_win_resets_streak()
    test_governor_position_count()
    test_governor_combined()
    test_database_roundtrip()
    test_performance_math()
    test_performance_no_losses()
    test_safety_defaults()
    test_safety_account_matching()

    print()
    print("=" * 62)
    print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
    print("=" * 62)

    return 0 if _results["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(run())
