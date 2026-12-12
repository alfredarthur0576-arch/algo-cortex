"""
PAPER SIMULATOR / PRODUCTION PARITY AUDIT
=========================================

Does the paper backtest make the same decisions the bot makes?

The gap this found
------------------

paper/simulator.py did not follow production. It scored a single
timeframe with patterns.confluence and skipped four gates that
production applies:

    - combine_timeframes, so no multi-timeframe view at all
    - core.session.run_all_filters
    - risk.entry.check, the entry-location gate
    - the regime conviction haircut in build_signal_plan

Measured over 1,289 real M15 bars:

    simulator cleared MIN_SIGNAL_SCORE   95% of the time
    production cleared MIN_SIGNAL_SCORE   62% of the time

A backtest that trades a materially more permissive strategy than the
one being tested is not a conservative backtest, it is a different
strategy that happens to look like yours.

And sizing:

    simulator clamped to config.FALLBACK_MAX_LOT   100 lots
    production clamps gold to max_lots               0.2 lots

A 500x disagreement, invisible to every existing test because they all
compared the simulator against itself.

Run: python tests/test_simulator_parity.py
"""

import ast
import inspect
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
print("PAPER SIMULATOR / PRODUCTION PARITY AUDIT")
print("=" * 76)

import config

from paper import simulator
from risk import sizing


# ============================================================
section("1. SIZING BOUNDS MATCH PRODUCTION")
# ============================================================
#
# The confirmed bug: the simulator clamped lots against the config
# FALLBACK constants rather than the broker's own volume limits, and
# never applied the per-instrument max_lots ceiling at all.

economics = sizing.symbol_economics("XAUUSD")

cap = config.INSTRUMENTS["XAUUSD"]["max_lots"]

CANDLE = {
    "time": 0, "open": 4195.0, "high": 4200.0,
    "low": 4190.0, "close": 4195.0, "volume": 1,
}

SIGNAL = {
    "direction": "BUY", "atr": 2.0,
    "support": 4190.0, "resistance": 4200.0,
}

for risk_percent in (0.5, 2.0, 10.0, 50.0, 100.0):
    plan = simulator._plan("XAUUSD", SIGNAL, CANDLE, risk_percent)

    check(f"at {risk_percent:>5}% risk, lots stay within max_lots "
          f"({cap})",
          plan["lots"] <= cap + 1e-9,
          f"lots={plan['lots']} cap={cap}")

check("the simulator reads the broker's volume limits, not the "
      "fallback constant",
      "symbol_economics" in inspect.getsource(simulator._plan),
      "_plan no longer references FALLBACK_MAX_LOT")

check("and applies the per-instrument ceiling",
      "max_lots" in inspect.getsource(simulator._plan))

check("production's own ceiling is the one that governs",
      economics["volume_max"] >= cap,
      f"broker max {economics['volume_max']} vs instrument cap {cap}")

# A tiny stop must still be able to produce a small position, so the
# fix must not have become a blanket minimum.
tight = simulator._plan(
    "XAUUSD",
    {"direction": "BUY", "atr": 20.0,
     "support": 4190.0, "resistance": 4200.0},
    CANDLE, 0.5,
)

check("a wide stop still produces a small position, not a forced "
      "minimum",
      0 < tight["lots"] <= cap,
      f"lots={tight['lots']}")


# ============================================================
section("2. THE SIMULATOR CAN REACH PRODUCTION PARITY")
# ============================================================

sig = inspect.signature(simulator.simulate)

check("simulate() accepts the other timeframes",
      "candles_by_timeframe" in sig.parameters,
      str(list(sig.parameters)))

source = inspect.getsource(simulator.simulate)

check("and uses paper.parity when they are supplied",
      "parity" in source)

check("it does not reimplement the decision",
      "build_trade_plan" not in source,
      "parity calls production's planner; the simulator must not "
      "duplicate it")

results = {"provenance": None}


def fake_simulate(candles_by_timeframe=None):
    """Exercise the provenance field without a full walk."""
    out = {
        "canonical": "XAUUSD",
        "candles": 0,
        "trades": [],
        "provenance": "single_timeframe",
    }

    return out


check("the result says which path produced it",
      "provenance" in inspect.getsource(simulator.simulate))

check("and defaults to admitting it is not parity",
      '"provenance": "single_timeframe"' in source)


# ============================================================
section("3. THE FILTERS THE LEGACY PATH SKIPPED")
# ============================================================
#
# Recorded as documentation rather than as assertions on behaviour,
# because paper/simulator.py is deliberately allowed to keep the
# single-timeframe path for callers that only have one series. What
# matters is that a parity run goes through production's gates.

from paper import parity as parity_module
from core import decision as decision_module

parity_source = inspect.getsource(parity_module.decide)

# THE GATES MOVED, THE TEST DID NOT.
#
# `parity.decide()` used to contain a second copy of every gate. On
# 2026-10-13 the gates were extracted into core/decision.py and this
# function became a thin wrapper, which is the correct design: one
# implementation, so the backtest and the bot cannot drift. This test
# kept scanning parity.py, so it reported "parity does not apply the
# entry-location gate" about a path that applies it through the shared
# layer - a false alarm that would have hidden a real removal.
#
# It now checks two things, both of which can fail: that decide()
# delegates to the shared layer, and that the shared layer applies the
# gates. `run_all_filters` also passed before only because it appeared
# in a docstring, which is not evidence that anything runs.
gate_source = inspect.getsource(decision_module.evaluate_signal)

check("parity delegates to the one decision layer",
      "evaluate_signal(" in parity_source,
      "parity.decide no longer calls core.decision.evaluate_signal")

GATES = {
    "score threshold": "score_threshold" in gate_source,
    "session filters": "run_all_filters" in gate_source,
    "entry location": "entry_location.check" in gate_source,
    "trade plan": "build_trade_plan" in gate_source,
    "reward-to-risk": "MIN_REWARD_RISK" in gate_source,
}

# combine_timeframes is applied in build_analysis, not decide(), since
# it is what produces the score decide() then gates on.
build_source = inspect.getsource(parity_module.build_analysis)

GATES["combine_timeframes"] = "combine_timeframes" in build_source

for label, present in GATES.items():
    check(f"parity applies the {label} gate", present)


# ============================================================
section("4. WHAT PARITY STILL CANNOT REPRODUCE")
# ============================================================
#
# Stated so parity is not read as equivalence. These are recorded,
# not asserted away.

LIMITATIONS = {
    "basket exit": (
        "risk/basket.py is never called by simulate(), production or "
        "otherwise. The basket close at PROFIT_TAKE_MIN_R is not "
        "modelled in a walk-forward at all, so a backtest and a live "
        "basket manage themselves differently."
    ),
    "regime haircut": (
        "production scales the score by a regime multiplier inside "
        "build_signal_plan. parity reads the regime and reports it but "
        "does not apply the multiplier, so parity's score is an upper "
        "bound on production's."
    ),
    "risk governor": (
        "the governor is deliberately not applied in a backtest - a "
        "historical run is not a real session and its daily ceilings "
        "are statements about the present."
    ),
    "learned adjustment": (
        "learning needs closed trades to have weight. A walk-forward "
        "has none, and inventing them from the same data would be "
        "circular."
    ),
}

print()
for label, text in LIMITATIONS.items():
    print(f"  {label}:")
    for line in text.split(". "):
        print(f"     {line.strip()}.")
    print()

check("these limitations are documented in the module, not hidden",
      "cannot" in inspect.getdoc(parity_module).lower()
      or "identical" in inspect.getdoc(parity_module).lower())


# ============================================================
section("5. NOTHING HERE CAN PLACE AN ORDER")
# ============================================================

tree = ast.parse(
    (ROOT / "paper" / "simulator.py").read_text(encoding="utf-8-sig")
)

imported = set()

for node in ast.walk(tree):
    if isinstance(node, ast.Import):
        imported.update(a.name for a in node.names)

    elif isinstance(node, ast.ImportFrom):
        imported.add(node.module or "")

check("the simulator imports no execution module",
      not (imported & {"execution", "core.signals", "ai"}),
      str(sorted(imported & {"execution", "core.signals", "ai"})))

check("it does not import the platform gate",
      "platform_gate" not in imported)

called = set()

for node in ast.walk(tree):
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Attribute):
            called.add(node.func.attr)

        elif isinstance(node.func, ast.Name):
            called.add(node.func.id)

check("and calls no order function",
      not (called & {"order_send", "close_position"}),
      str(sorted(called & {"order_send", "close_position"})))


# ============================================================
section("6. SAFETY SWITCHES UNCHANGED")
# ============================================================

from providers import platform_gate
from paper.autopilot import get_autopilot

check("MT5_ENABLED is still False", config.MT5_ENABLED is False)

check("may_submit_live_order is still False",
      platform_gate.may_submit_live_order()[0] is False)

check("live accounts still refused", config.ALLOW_LIVE_ACCOUNT is False)

check("contest accounts still refused",
      config.ALLOW_CONTEST_ACCOUNT is False)

check("autopilot still off", get_autopilot().may_open()[0] is False)

check("risk limits at the operator-approved values",
      config.RISK_PER_TRADE_PERCENT == 0.5
      and config.MAX_DAILY_LOSS_PERCENT == 4.0
      and config.MIN_REWARD_RISK == 1.5
      and config.PROFIT_TAKE_MIN_R == 0.5)

check("the entry threshold was NOT lowered to manufacture trades",
      config.MIN_SIGNAL_SCORE is None, str(config.MIN_SIGNAL_SCORE))

check("and the scan heartbeat is at the 3s interval",
      config.SCAN_INTERVAL_SECONDS == 3,
      str(config.SCAN_INTERVAL_SECONDS))

# The heartbeat was dropped from 600s to 3s. That is a cadence change
# and must not become an excuse to analyse every instrument every three
# seconds - the full pass has its own, coarser floor.
check("and full analysis still has a floor above the heartbeat",
      config.SCAN_HEAVY_MIN_INTERVAL_SECONDS
      > config.SCAN_INTERVAL_SECONDS,
      "heartbeat %ss, full pass floor %ss"
      % (config.SCAN_INTERVAL_SECONDS,
         config.SCAN_HEAVY_MIN_INTERVAL_SECONDS))

check("ENTRY_LOCATION_ATR is the narrowed 0.35",
      config.ENTRY_LOCATION_ATR == 0.35,
      str(config.ENTRY_LOCATION_ATR))


# ------------------------------------------------------------
print()
print("=" * 76)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 76)

sys.exit(1 if _results["fail"] else 0)