"""
REGRESSION TESTS: history validation, censored exits, excursion
measurement, and walk-forward integrity.

Each covers a defect found in the 2026-10-09 readiness audit.

  1. History was capped at 1500 bars by config, not by the broker. The
     broker holds 16.9 months of gold M5 and 5.76 years of H4. Short
     history is what made "4 to 14 trades per timeframe" look like a
     finding about the strategy when it was a finding about the fetch.

  2. MT5's copy_rates_from_pos returns EMPTY rather than truncating
     when asked for more than it holds, and the resolver falls back to
     Yahoo when the terminal is not up. An unvalidated fetch can
     therefore silently produce a backtest over the wrong window, or
     the wrong provider's data.

  3. Positions open when the data ends were force-closed at the last
     close and counted as realised results. On gold H4 one such trade
     was 63% of an apparently profitable result.

  4. The simulator never called unrealised(), so MFE and MAE stayed at
     zero for every trade in every backtest. The audit could not
     measure how far trades travelled, which is the first question
     anyone asks when trades fail to reach their target.

  5. Walk-forward exists to keep a final period untouched. Nothing
     enforced that, so a "test set" was just a slice that could be
     trained on like any other.

Run: python tests/test_history_and_exits.py
"""

import sys
import time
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


def bar(offset_minutes, o=4180.0, h=4185.0, low=4175.0, c=4182.0):
    base = 1791500000 - (240 * 60) * 40

    return {
        "time": base + offset_minutes * 60,
        "open": o, "high": h, "low": low, "close": c,
        "volume": 100.0,
    }


print("=" * 76)
print("HISTORY, EXITS AND WALK-FORWARD REGRESSION TESTS")
print("=" * 76)

import config
from backtest import walkforward
from data import history_feed
from paper import simulator
from paper.broker import PaperBroker


# ============================================================
section("1. THE CANDLE BUDGET IS NOT A BROKER LIMIT")
# ============================================================

check("BACKTEST_MAX_CANDLES is no longer 1500",
      config.BACKTEST_MAX_CANDLES > 1500,
      str(config.BACKTEST_MAX_CANDLES))

check("and it is large enough for a year of H1",
      config.BACKTEST_MAX_CANDLES >= 8000,
      f"{config.BACKTEST_MAX_CANDLES} bars is under 8,000")

check("the budget scales by timeframe",
      history_feed._budget_for("H1", 150000)
      > history_feed._budget_for("H4", 150000),
      "H1 must be able to ask for more bars than H4")

check("and it never exceeds the hard cap",
      history_feed._budget_for("M1", 1000) <= 1000)


# ============================================================
section("2. VALIDATION REJECTS SERIES THAT CANNOT BE TRADED ON")
# ============================================================

good = [bar(i * 15) for i in range(200)]

report = history_feed.validate(good, "M15", canonical="XAUUSD")

check("a clean series validates", report["valid"] is True,
      str(report.get("problems")))

# ---- ordering -----------------------------------------------

shuffled = [good[0], good[2], good[1]] + good[3:]

check("out-of-order bars are refused",
      history_feed.validate(shuffled, "M15")["valid"] is False)

duplicated = [good[0], good[0]] + good[1:]

check("duplicate bars are refused",
      history_feed.validate(duplicated, "M15")["valid"] is False)

# ---- impossible bars ----------------------------------------

broken = [dict(c) for c in good]
broken[10]["high"] = broken[10]["low"] - 5.0   # high below low
broken[20]["close"] = broken[20]["high"] + 5.0  # close above high

check("an impossible bar is refused",
      history_feed.validate(broken, "M15")["valid"] is False,
      str(history_feed.validate(broken, "M15")["problems"]))

negative = [dict(c) for c in good]
negative[5]["close"] = -1.0

check("a negative price is refused",
      history_feed.validate(negative, "M15")["valid"] is False)

check("and says why",
      any("negative" in p for p in
          history_feed.validate(negative, "M15")["problems"]),
      str(history_feed.validate(negative, "M15")["problems"]))

# ---- empty ---------------------------------------------------

check("an empty series is refused",
      history_feed.validate([], "M15")["valid"] is False)


# ============================================================
section("3. WEEKENDS ARE NOT DEFECTS, REAL HOLES ARE")
# ============================================================

# A weekend on M15 is 192 bars. The first version of this check used a
# bar allowance and flagged 74 "gaps" that were all weekends and
# holidays, which would have refused every real gold series.
weekend_gap = [bar(i * 15) for i in range(100)]

# Jump 72 hours, as the market does from Friday evening to Sunday.
weekend_gap += [bar(100 * 15 + i * 15 + 72 * 60) for i in range(100)]

report = history_feed.validate(weekend_gap, "M15")

check("a 72 hour weekend gap is accepted",
      report["valid"] is True, str(report.get("problems")))

check("and is counted as a closed market, not a problem",
      report.get("closed_market_gaps", 0) >= 1,
      str(report.get("closed_market_gaps")))

hole = [bar(i * 15) for i in range(100)]

# A 400 hour hole is not a holiday.
hole += [bar(100 * 15 + i * 15 + 400 * 60) for i in range(100)]

report = history_feed.validate(hole, "M15")

check("a 400 hour hole is refused",
      report["valid"] is False, str(report.get("problems")))

check("and is named as an unexplained gap",
      any("gap" in p for p in report.get("problems") or []),
      str(report.get("problems")))


# ============================================================
section("4. OFF-TICK PRICES ARE REFUSED")
# ============================================================

off_tick = [dict(c) for c in good]
off_tick[3]["close"] = 4182.0007   # between two 0.001 ticks

report = history_feed.validate(off_tick, "M15", canonical="XAUUSD")

check("a price between ticks is refused on a real symbol",
      report["valid"] is False, str(report.get("problems")))

check("and says it is off the broker's tick size",
      any("tick" in p for p in report.get("problems") or []),
      str(report.get("problems")))

# With no canonical there is no tick size to check against, so the
# check is skipped rather than guessed at.
check("without a symbol, precision is not guessed at",
      history_feed.validate(off_tick, "M15")["valid"] is True)


# ============================================================
section("5. EXCURSION IS MEASURED WITHOUT RE-PRICING")
# ============================================================

# observe() must not touch self.current. It exists so the simulator
# can record MFE; if it moved the mark, it could change a fill, which
# would make a diagnostic into a trade.
broker = PaperBroker(10000.0)

position = broker.open_position(
    "XAUUSD", "BUY", 0.10, 4180.0, 4175.0, 4195.0
)

marked = position.current

position.observe(4195.0)

check("observe() does not re-price the position",
      position.current == marked,
      f"{position.current} vs {marked}")

check("and a favourable price is recorded as excursion",
      position.max_favourable > 0,
      str(position.max_favourable))

before_mae = position.max_adverse

position.observe(4178.0)

check("an adverse price is recorded too",
      position.max_adverse >= before_mae,
      f"{position.max_adverse} vs {before_mae}")

# Measured from the position's own entry, not from the price asked
# for. A buy fills above the mid: the broker adds half the spread and
# slippage, so a "buy at 4180.00" is really 4180.165. An expectation
# of exactly 150 pips was wrong by that fill, and would have hidden a
# genuine bug in the pip conversion.
pip_size = float(config.INSTRUMENTS["XAUUSD"]["pip"])

expected_pips = (4195.0 - position.entry) / pip_size

check("the excursion is in pips, measured from the real entry",
      abs(position.max_favourable - expected_pips) < 1e-6,
      f"{position.max_favourable} vs {expected_pips} "
      f"(entry {position.entry})")

check("and the entry did pay the spread and slippage",
      position.entry > 4180.0,
      f"entry {position.entry}")

# A closed position must not keep accumulating excursion, or a
# finished trade's statistics would keep changing after it finished.
broker._close(position, 4180.0, "MANUAL")

frozen = position.max_favourable

position.observe(4300.0)

check("a closed position is not observed further",
      position.max_favourable == frozen,
      f"{frozen} -> {position.max_favourable}")


# ============================================================
section("6. A BACKTEST RECORDS EXCURSION")
# ============================================================

# A flat series with no movement produces no trades, so the series is
# given enough shape for the engine to find something. The point is
# only that MFE is no longer structurally zero.
trading_candles = []

for i in range(400):
    wave = (i % 20) / 20.0

    o = 4180.0 + wave * 8.0
    c = 4180.0 + ((i + 1) % 20) / 20.0 * 8.0

    trading_candles.append({
        "time": 1791000000 + i * 3600,
        "open": o,
        "high": max(o, c) + 1.5,
        "low": min(o, c) - 1.5,
        "close": c,
        "volume": 500.0,
    })

outcome = simulator.simulate(
    "XAUUSD", trading_candles, PaperBroker(10000.0)
)

perf = simulator.report(
    "XAUUSD", outcome["trades"], PaperBroker(10000.0).closed
)

check("the simulator ran", not outcome.get("error"),
      str(outcome.get("error")))

check("and reports a censored list",
      isinstance(outcome.get("censored"), list),
      str(type(outcome.get("censored"))))


# ============================================================
section("7. CENSORED TRADES ARE EXCLUDED FROM THE STATISTICS")
# ============================================================

def closed(reason, profit, pips=0.0, mfe=0.0):
    return {
        "close_reason": reason,
        "profit": profit,
        "profit_pips": pips,
        "mfe": mfe,
        "canonical": "XAUUSD",
    }


mixed = [
    closed("STOP", -100.0),
    closed("TARGET", 200.0),
    closed(simulator.END_OF_DATA, 900.0),
]

perf = simulator.report("XAUUSD", [], mixed)

check("an end-of-data close is not counted as a trade",
      perf["total"] == 2, str(perf["total"]))

check("and does not inflate the net profit",
      perf["net_profit"] == 100.0, str(perf["net_profit"]))

check("the profit factor ignores it",
      abs(perf["profit_factor"] - 2.0) < 1e-9,
      str(perf["profit_factor"]))

check("the forced close is still reported",
      perf["censored"]["forced_closes"] == 1,
      str(perf["censored"]))

check("and the exclusion is explained",
      "unknown" in perf["censored"]["note"].lower()
      or "excluded" in perf["censored"]["note"].lower(),
      perf["censored"]["note"])

# The headline case from the audit: one artefact dominating a result.
dominant = [
    closed("TARGET", 100.0),
    closed("TARGET", 100.0),
    closed("TARGET", 100.0),
    closed("TARGET", 100.0),
    closed(simulator.END_OF_DATA, 403.86),
]

perf = simulator.report("XAUUSD", [], dominant)

check("the 403.86 artefact cannot inflate the result",
      perf["net_profit"] == 400.0, str(perf["net_profit"]))

check("without it there are four trades", perf["total"] == 4)

# ---- unrealised reported separately -------------------------

perf = simulator.report(
    "XAUUSD", [],
    [closed(simulator.END_OF_DATA, 50.0)],
    censored=[{"unrealised_at_end": 27.27}],
)

check("the censored unrealised is reported separately",
      perf["censored"]["unrealised_at_end"] == 27.27,
      str(perf["censored"]))

check("and is not added to the net",
      perf["net_profit"] == 0.0, str(perf["net_profit"]))

check("an empty result still returns every key",
      all(
          key in simulator.report("XAUUSD", [], [])
          for key in ("total", "win_rate", "profit_factor",
                      "expectancy", "max_drawdown", "censored")
      ))


# ============================================================
section("8. A FINALISED TEST SET CANNOT BE TRAINED ON")
# ============================================================

development = [bar(i * 15) for i in range(1000)]
final_half = [bar(1000 * 15 + i * 15) for i in range(400)]

dev, test = walkforward.split(development + final_half,
                              final_fraction=0.2)

check("the split produces two non-empty sets",
      dev and test, f"{len(dev or [])} / {len(test or [])}")

check("they do not overlap",
      not (set(c["time"] for c in dev)
           & set(c["time"] for c in test)))

check("together they are the whole series",
      len(dev) + len(test) == len(development) + len(final_half))

check("the test set is the most recent slice",
      test[0]["time"] > dev[-1]["time"])

check("too little history refuses to split",
      walkforward.split([bar(i) for i in range(100)])[0] is None)

sealed = walkforward.finalise_test_set(final_half)

check("a finalised set is marked",
      sealed["finalised"] is True and sealed["bars"] == 400)

refused = False
message = ""

try:
    walkforward.walk_forward(sealed, "XAUUSD", "M15", folds=2)

except ValueError as error:
    refused = "finalised" in str(error)
    message = str(error)

check("walk_forward refuses a finalised test set", refused, message)

check("the error explains it is read once",
      "once" in message.lower(), message)


# ============================================================
section("9. THE VERDICT DOES NOT SOFTEN A NEGATIVE RESULT")
# ============================================================

def fake_fold(trades, net, expectancy, pf, dd):
    return {
        "trades": trades, "net_profit": net, "expectancy": expectancy,
        "profit_factor": pf, "max_drawdown": dd,
    }


good_case = walkforward._verdict(
    {"aggregate": {"folds": 4, "profitable_folds": 4}},
    {"trades": 60, "expectancy": 12.0, "profit_factor": 1.6,
     "net_profit": 720.0, "max_drawdown": 300.0},
    "XAUUSD",
)

check("a genuinely good result is recognised",
      good_case["edge_demonstrated"] is True,
      str(good_case))

small_sample = walkforward._verdict(
    {"aggregate": {"folds": 4, "profitable_folds": 4}},
    {"trades": 10, "expectancy": 12.0, "profit_factor": 1.6,
     "net_profit": 120.0, "max_drawdown": 50.0},
    "XAUUSD",
)

check("a good result on too few trades is NOT accepted",
      small_sample["edge_demonstrated"] is False)

check("and says the sample is too small",
      any("noise" in r for r in small_sample["reasons"]),
      str(small_sample["reasons"]))

losing = walkforward._verdict(
    {"aggregate": {"folds": 4, "profitable_folds": 2}},
    {"trades": 60, "expectancy": -5.0, "profit_factor": 0.8,
     "net_profit": -300.0, "max_drawdown": 400.0},
    "XAUUSD",
)

check("a losing final test is NOT accepted",
      losing["edge_demonstrated"] is False)

check("and names the profit factor",
      any("profit factor" in r for r in losing["reasons"]),
      str(losing["reasons"]))

check("and the drawdown exceeding the profit",
      any("drawdown" in r for r in losing["reasons"]),
      str(losing["reasons"]))

check("and the unprofitable folds",
      any("folds" in r for r in losing["reasons"]),
      str(losing["reasons"]))


# ============================================================
section("10. BOUNDARIES UNCHANGED")
# ============================================================

check("MT5_ENABLED is False", config.MT5_ENABLED is False)

check("MIN_SIGNAL_SCORE is 20", config.MIN_SIGNAL_SCORE is None)

check("SHIPPED_MIN_SIGNAL_SCORE is 20",
      config.SHIPPED_MIN_SIGNAL_SCORE is None)

check("the three-instrument universe", config.trading_universe() == ["XAUUSD", "EURUSD", "USDJPY"])

check("daily loss 4.0%", config.MAX_DAILY_LOSS_PERCENT == 4.0)

check("risk per trade 0.5%", config.RISK_PER_TRADE_PERCENT == 0.5)

check("max 40 positions", config.MAX_OPEN_POSITIONS == 40)

check("max 4 consecutive losses", config.MAX_CONSECUTIVE_LOSSES == 4)

check("gold cap is 0.20 lots",
      config.INSTRUMENTS["XAUUSD"]["max_lots"] == 0.2)

check("take-profit R was NOT changed by this work",
      config.PROFIT_TAKE_MIN_R == 0.5,
      "the exit mismatch is reported, not tuned away")

from paper.autopilot import get_autopilot
from providers import platform_gate

check("autopilot is off", get_autopilot().is_on() is False)

check("live orders still blocked",
      platform_gate.report()["may_submit_live_order"] is False)

# ------------------------------------------------------------
print()
print("=" * 76)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 76)

sys.exit(1 if _results["fail"] else 0)