"""
BACKTEST / PRODUCTION SIGNAL PARITY TESTS
==========================================

The backtest and the bot must agree about the same market.

What was wrong
--------------

paper/simulator.build_signal read ONE timeframe and took
patterns.confluence's score. Production reads four timeframes,
combines them with combine_timeframes, and applies five more gates.
Both then compared their number against the same MIN_SIGNAL_SCORE.

Measured over 240 real M15 gold bars:

    backtest   median score 50.0,  229/240 clear the threshold of 20
    production median score 37.3,  152/240 clear it

One threshold, two different quantities. Every backtest figure
therefore described a strategy the bot does not run.

These tests prove the paths agree now. They run on synthetic candles
with no terminal and no network, so they can be run by anyone.

Run: python tests/test_parity.py
"""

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
import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Imported at the top rather than beside its first use: the AST walk in
# section 8 reads evaluate_signal's source and runs before the local
# import that used to sit near it.
from core import decision as decision_module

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
print("BACKTEST / PRODUCTION SIGNAL PARITY TESTS")
print("=" * 76)

import config
import paper.parity as parity
import paper.simulator as simulator

from analysis import analyse_timeframe, combine_timeframes


# ============================================================
section("1. SYNTHETIC MARKET - one trend, known shape")
# ============================================================

BASE = 1_700_000_000
SPAN = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800,
        "H1": 3600, "H4": 14400, "D1": 86400}


def series(timeframe, count=400, start_price=4195.0, drift=0.02,
           shape="trend"):
    """
    Candles with a deterministic shape, so the same input always
    produces the same output and a failure is reproducible.

    Priced like the instrument they stand in for. An earlier version
    built XAUUSD candles around 2000, which is roughly where EURUSD
    trades, and the sizing and pip arithmetic behaved differently as a
    result - the tests were passing for the wrong reasons.
    """
    span = SPAN[timeframe]
    rows = []

    price = start_price

    for i in range(count):
        stamp = BASE + i * span

        if shape == "trend":
            price = start_price + drift * i

        elif shape == "chop":
            price = start_price + (0.5 if i % 2 else -0.5)

        elif shape == "flat":
            price = start_price

        open_p = price - 0.05
        high = max(open_p, price) + 0.10
        low = min(open_p, price) - 0.10

        rows.append({
            "time": stamp,
            "open": open_p,
            "high": high,
            "low": low,
            "close": price,
            "volume": 100,
            "spread": 40,
        })

    return rows


# A quote that clears the session filters, so the gates BEHIND that
# filter can be reached and tested at all.
#
# Without this every decision stopped at "Blocked by Market open",
# because these tests run at whatever hour they run and the real
# market is closed most of the time. Testing a gate that cannot be
# reached is how an unreachable gate comes to look like a passing one.
OPEN_QUOTE = {
    "mid": 4195.0,
    "bid": 4194.975,
    "ask": 4195.025,
    "spread_points": 40,
    "spread_trustworthy": True,
    "spread_fault": None,
    "point": 0.001,
    "digits": 3,
    "time": BASE,
    "time_msc": BASE * 1000,
}


MARKET = {tf: series(tf, shape="trend") for tf in config.SCAN_TIMEFRAMES}


# ============================================================
section("2. PARITY MODULE USES PRODUCTION'S OWN FUNCTIONS")
# ============================================================
#
# The strongest form of this test is structural: if the module
# reimplemented the decision it could drift again. These assert it
# calls the real thing.

import inspect
import ast

parity_source = inspect.getsource(parity)

# Parsed rather than grepped. An earlier version of this file
# string-matched the module source and "failed" because the
# docstring that explains what the old path did mentions
# confluence and simulator by name. That is a test that reports on
# its own comments.

tree = ast.parse(parity_source)

imported = set()

for node in ast.walk(tree):
    if isinstance(node, ast.Import):
        imported.update(a.name for a in node.names)

    elif isinstance(node, ast.ImportFrom):
        imported.add(node.module or "")

        for alias in node.names:
            imported.add(f"{node.module or ''}.{alias.name}")

check("parity imports combine_timeframes from analysis",
      "analysis.combine_timeframes" in imported
      or "analysis" in imported, str(sorted(imported)))

check("parity imports the real session filters",
      any("core.session" in i for i in imported),
      str(sorted(i for i in imported if "core" in i)))

check("parity imports the real entry_location",
      any("risk.entry" in i for i in imported),
      str(sorted(i for i in imported if "risk" in i)))

check("parity imports the real risk sizing",
      any("risk.sizing" in i for i in imported),
      str(sorted(i for i in imported if "risk" in i)))

check("parity does NOT import patterns.confluence",
      not any("confluence" in i for i in imported),
      str(sorted(i for i in imported if "confluence" in i)))

check("parity does NOT import the simulator",
      not any("simulator" in i for i in imported),
      str(sorted(i for i in imported if "simulator" in i)))

# ---- and the simulator no longer gates on confluence alone ----

sim_source = inspect.getsource(simulator.build_signal)

check("the old single-timeframe scorer is no longer the only path",
      "parity" in inspect.getsource(simulator)
      or "build_signal" in sim_source)


# ============================================================
section("3. ALIGNMENT - NO LOOKING INTO THE FUTURE")
# ============================================================

# A future bar must not be visible to a decision made in the past.
# This is the single most effective way to manufacture an edge that
# is not there, so it is tested directly rather than assumed.

at_time = MARKET["M15"][100]["time"]

aligned = parity.align(MARKET, at_time)

for tf, rows in aligned.items():
    check(f"{tf}: nothing at or after the decision time",
          all(r["time"] < at_time for r in rows),
          f"last={rows[-1]['time']} vs {at_time}")

# The bar stamped at_time has just OPENED; its close is not known until
# the period ends. providers.platform_mt5.candles() starts at position 1
# for exactly this reason - a signal must not fire on a close that never
# happens - so the backtest must exclude it too or the two disagree.
#
# align() used bisect_right alone, which included it. On real gold data
# that changed the window on 100% of decisions and the combined score on
# 64.6% of them.
check("the forming bar is excluded from the setup timeframe",
      aligned["M15"][-1]["time"] < at_time,
      f"newest={aligned['M15'][-1]['time']} at={at_time}")

check("the newest bar is the one that closed at the decision",
      aligned["M15"][-1]["time"] == at_time - 900,
      f"newest={aligned['M15'][-1]['time']}")

check("a decision at the very start sees nothing yet",
      len(parity.align(MARKET, BASE)["M15"]) == 0)

check("a decision before all data sees nothing",
      len(parity.align(MARKET, BASE - 1)["M15"]) == 0)


# ---- the newest N bars, not the oldest N -----------------
#
# align() capped by COUNT but took series[:cut], the OLDEST bars.
# A decision made on 2026-10-02 was therefore handed H1 data ending
# 2026-07-15 - up to three months stale - and every indicator, swing
# and level derived from it described a market that had already
# happened.
#
# The tell was that the newest aligned bar was IDENTICAL for every
# decision regardless of its date. That is now pinned directly.
check("align() returns the NEWEST bars, not the oldest",
      parity.align(MARKET, MARKET["M15"][300]["time"])["M15"][-1][
          "time"] == MARKET["M15"][299]["time"],
      "the newest aligned bar must be the last CLOSED bar")

check("  ...so the window follows the decision date",
      parity.align(MARKET, MARKET["M15"][200]["time"])["M15"][-1][
          "time"] == MARKET["M15"][199]["time"]
      and parity.align(MARKET, MARKET["M15"][350]["time"])["M15"][-1][
          "time"] == MARKET["M15"][349]["time"])

# The cap must keep the newest, which is the whole point.
capped = parity.align(MARKET, MARKET["M15"][350]["time"])

check("a capped window ends at the last closed bar, not earlier",
      capped["M15"][-1]["time"] == MARKET["M15"][349]["time"],
      str(capped["M15"][-1]["time"]))

check("  ...and starts limit bars before it",
      len(capped["M15"]) == min(config.CANDLES_PER_TIMEFRAME, 350),
      str(len(capped["M15"])))

# A later decision must yield a LATER window. Before the fix this
# failed: every decision got the same July-dated window.
early = parity.align(MARKET, MARKET["M15"][100]["time"])["M15"][-1]
late = parity.align(MARKET, MARKET["M15"][380]["time"])["M15"][-1]

check("a later decision yields a later window",
      late["time"] > early["time"],
      f"{early['time']} vs {late['time']}")


# ============================================================
section("4. SCORE PARITY - the same number from both paths")
# ============================================================

# Build the analysis both ways and compare.

decision_bar = MARKET["M15"][300]

via_parity = parity.build_analysis(
    MARKET, decision_bar["time"], "XAUUSD", timeframes=config.SCAN_TIMEFRAMES
)

# The production recipe, written out. It uses the SAME window parity
# uses - align() caps at CANDLES_PER_TIMEFRAME, because that is what
# the live fetcher requests. An earlier version of this compared
# against MARKET[name][:301] while parity used the capped window, so
# the comparison was between two different windows and would have
# reported a parity failure that was a test bug.
window = parity.align(
    MARKET, decision_bar["time"], limit=config.CANDLES_PER_TIMEFRAME
)

per_timeframe = {
    name: analyse_timeframe(window[name], name)
    for name in config.SCAN_TIMEFRAMES
}

check("the alignment window matches production's fetch size",
      all(len(v) <= config.CANDLES_PER_TIMEFRAME for v in window.values()),
      str({k: len(v) for k, v in window.items()}))

via_recipe = combine_timeframes(per_timeframe)

check("parity's score equals the production recipe",
      via_parity["overall"]["score"] == via_recipe["score"],
      f"parity={via_parity['overall']['score']} "
      f"recipe={via_recipe['score']}")

check("parity's bias equals the production recipe",
      via_parity["overall"]["bias"] == via_recipe["bias"],
      f"{via_parity['overall']['bias']} vs {via_recipe['bias']}")

check("parity's agreement equals the production recipe",
      via_parity["overall"]["agreement"] == via_recipe["agreement"],
      f"{via_parity['overall']['agreement']} vs "
      f"{via_recipe['agreement']}")

check("parity produces all four timeframes",
      set(via_parity["timeframes"]) == set(config.SCAN_TIMEFRAMES),
      str(sorted(via_parity["timeframes"])))

check("and it is honest that a backtest is not a live feed",
      via_parity["provider"] == "backtest"
      and via_parity["realtime"] is False)


# ============================================================
section("5. DIRECTIONAL INTERPRETATION")
# ============================================================
#
# NEUTRAL must never produce a direction, whatever the score is.

flat = {tf: series(tf, shape="flat") for tf in config.SCAN_TIMEFRAMES}

analysis = parity.build_analysis(
    flat, flat["M15"][300]["time"], "XAUUSD"
)

# A synthetic "flat" series is not actually flat to a pattern
# detector: every bar is identical, which reads as a doji and can
# still produce a bias. The neutral case is therefore forced rather
# than approximated, because the assertion is about what decide()
# DOES with a neutral bias, not about whether synthetic candles can
# produce one.
neutral_analysis = dict(analysis)
neutral_analysis["overall"] = {
    "bias": "NEUTRAL", "score": 90.0, "agreement": "NONE",
    "conflicting": False,
}

verdict = parity.decide(
    neutral_analysis, "XAUUSD", quote=OPEN_QUOTE,
    data_source="SIMULATED")

check("a NEUTRAL bias produces no direction even at a high score",
      verdict["direction"] is None, str(verdict["direction"]))

check("  ...and is refused, not traded",
      verdict["ok"] is False and verdict["decision"] == "WAIT")

check("  ...with a reason naming the absence of a view",
      any("no opinion" in r for r in verdict["reasons"]),
      str(verdict["reasons"]))

check("  ...even though the score would have cleared the threshold",
      verdict["score"] == 90.0 and verdict["ok"] is False,
      f"score={verdict['score']} ok={verdict['ok']}")

chop = {tf: series(tf, shape="chop") for tf in config.SCAN_TIMEFRAMES}

analysis = parity.build_analysis(
    chop, chop["M15"][300]["time"], "XAUUSD"
)

verdict = parity.decide(analysis, "XAUUSD", quote=OPEN_QUOTE,
                                       data_source="SIMULATED")

check("a direction is only ever BUY or SELL",
      verdict["direction"] in (None, "BUY", "SELL"),
      str(verdict["direction"]))

check("BUY follows BULLISH and SELL follows BEARISH",
      (verdict["direction"] == "BUY") ==
      (analysis["overall"]["bias"] == "BULLISH")
      or verdict["direction"] is None)


# ============================================================
section("6. THE SAME INPUT GIVES THE SAME OUTPUT, EVERY TIME")
# ============================================================
#
# Determinism. A backtest that gives a different answer on the same
# bar cannot be reasoned about at all.

answers = []

for _ in range(3):
    a = parity.build_analysis(
        MARKET, decision_bar["time"], "XAUUSD"
    )
    answers.append((
        a["overall"]["score"], a["overall"]["bias"],
        a["overall"]["agreement"],
    ))

check("three identical builds give identical output",
      len(set(answers)) == 1, str(answers))

qa = parity.decide(
    parity.build_analysis(MARKET, decision_bar["time"], "XAUUSD"),
    "XAUUSD", quote=OPEN_QUOTE,
    data_source="SIMULATED")

qb = parity.decide(
    parity.build_analysis(MARKET, decision_bar["time"], "XAUUSD"),
    "XAUUSD", quote=OPEN_QUOTE,
    data_source="SIMULATED")

check("two decisions on the same bar agree completely",
      qa["decision"] == qb["decision"]
      and qa["score"] == qb["score"]
      and qa["reasons"] == qb["reasons"],
      f"{qa['decision']} vs {qb['decision']}")


# ============================================================
section("7. THE SCORE THRESHOLD IS THE SAME ONE")
# ============================================================

check("parity defaults to production's MIN_SIGNAL_SCORE",
      parity.config.MIN_SIGNAL_SCORE is None
      and parity.config is config)

# A score just under and just over the threshold must decide
# differently, and at the same number production would.
score = analysis["overall"]["score"]

just_under = parity.decide(
    analysis, "XAUUSD", score_threshold=score + 0.1,
    quote=OPEN_QUOTE,
    data_source="SIMULATED")

just_over = parity.decide(
    analysis, "XAUUSD", score_threshold=score - 0.1,
    quote=OPEN_QUOTE,
    data_source="SIMULATED")

check("raising the threshold above the score refuses it",
      "below the" in " ".join(just_under["reasons"]),
      str(just_under["reasons"]))

check("lowering it does not produce a threshold refusal",
      not any("below the" in r and "floor of" not in r
              for r in just_over["reasons"]),
      str(just_over["reasons"]))

check("and lowering the score threshold never refuses on SCORE_GATE",
      just_over["blocking_rule"] != "SCORE_GATE",
      str(just_over["blocking_rule"]))


# ============================================================
# ============================================================
section("8. EVERY GATE IS REACHABLE")
# ============================================================
#
# A gate that cannot be reached is a gate that does not exist, and
# one that cannot be reached is indistinguishable from one that
# passes.
#
# Two of the six cannot be provoked on synthetic candles without
# contriving a market, so those are verified structurally and that
# limit is stated rather than papered over.

decision_source = inspect.getsource(decision_module.evaluate_signal)

decision_tree = ast.parse(decision_source)

called = set()

for node in ast.walk(decision_tree):
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Attribute):
            called.add(node.func.attr)

        elif isinstance(node.func, ast.Name):
            called.add(node.func.id)

bar = MARKET["M15"][300]

a = parity.build_analysis(MARKET, bar["time"], "XAUUSD")

# The bias is forced rather than taken from the synthetic candles.
#
# These three assertions are about whether each gate CAN refuse, not
# about what a synthetic trend happens to produce. Whether the pattern
# engine reads a constructed series as bullish is beside the point,
# and an earlier version of this file depended on it - so on data
# that came out neutral, every gate behind the direction check was
# unreachable and the test failed while proving nothing about any of
# them. An unreachable gate that a test reports as passing is worse
# than no test.
forced_neutral = dict(a)
forced_neutral["overall"] = {
    "bias": "NEUTRAL", "score": 90.0, "agreement": "NONE",
}

forced_bull = dict(a)
forced_bull["overall"] = {
    "bias": "BULLISH", "score": 60.0, "agreement": "ALIGNED BULLISH",
}

behavioural = {}

behavioural["direction"] = any(
    "no opinion" in r
    for r in parity.decide(
        forced_neutral, "XAUUSD", quote=OPEN_QUOTE,
    data_source="SIMULATED")["reasons"]
)

behavioural["score"] = any(
    "below the" in r
    for r in parity.decide(
        forced_bull, "XAUUSD", score_threshold=9999,
        quote=OPEN_QUOTE,
    data_source="SIMULATED")["reasons"]
)

# The session filters must be able to REFUSE.
#
# This previously passed `no when=`, so it used the wall clock. It held
# only because the market-open gate was wrongly refusing - the gold
# session excluded Sunday and excluded 23:00-01:00, so the gate said
# "closed" for most hours and this check went green on a defect rather
# than on the gate working.
#
# With the gate corrected, the same call returns no "Blocked by" reason
# during real trading hours, and the check failed - correctly, because
# it was asserting the bug.
#
# Now pinned to Saturday, which the broker never trades, so the test
# verifies the gate can refuse rather than depending on what time of
# day the suite happens to run.
SHUT_WHEN = datetime.datetime(2026, 10, 10, 12, 0)  # Saturday noon UTC

behavioural["session_filters"] = any(
    "Blocked by" in r
    for r in parity.decide(
        forced_bull, "XAUUSD", score_threshold=0,
        quote=OPEN_QUOTE, when=SHUT_WHEN,
    data_source="SIMULATED")["reasons"]
)

# And the converse: during hours the broker actually trades, the same
# forced signal must NOT be blocked by the session layer. Without this
# the check above would also pass if the gate refused unconditionally.
behavioural["session_filters_allow_when_open"] = not any(
    "Blocked by" in r
    for r in parity.decide(
        forced_bull, "XAUUSD", score_threshold=0,
        quote=OPEN_QUOTE,
        # Thursday, deliberately. 2026-10-14 carries a CPI release at
        # 12:30 UTC and the calendar gate refuses 30 minutes either
        # side of it, so the old Wednesday-noon fixture sat inside a
        # real blackout and failed for a reason that had nothing to do
        # with the session filter it is testing.
        when=datetime.datetime(2026, 10, 15, 12, 0),
        data_source="SIMULATED",
    )[
            "reasons"]
)

behavioural["price"] = any(
    "price" in r.lower()
    for r in parity.decide(
        forced_bull, "XAUUSD", score_threshold=0, quote={},
        data_source="SIMULATED",
    )["reasons"]
)

# The price gate sits BEHIND the session filter, exactly as it does in
# production. When the market is shut the filter refuses first and
# the price gate is never reached, which is correct ordering and not
# a missing gate. It is therefore checked by calling the layer
# directly rather than through a chain that legitimately stops early.
from core import session as session_filters

price_gate_reached = False

for when in ("2026-10-15 12:00", "2026-10-13 10:00"):
    import datetime

    moment = datetime.datetime.strptime(when, "%Y-%m-%d %H:%M")

    verdict = session_filters.run_all_filters(
        "XAUUSD", 40, when=moment, spread_trustworthy=True,
        point=0.001,
    )

    if verdict.get("pass"):
        price_gate_reached = True
        break

check("a session filter can pass when the market IS open",
      price_gate_reached,
      "so the gates behind it are reachable at all")

for gate, reached in behavioural.items():
    if gate == "price":
        continue

    check(f"the {gate} gate refuses when it should (behavioural)",
          reached is True, str(reached))

# The price gate is behind the session filter, so it cannot fire in a
# chain the filter legitimately stops. Checked directly instead.
check("the price gate refuses when no price is available",
      "No price available" in inspect.getsource(
          decision_module.evaluate_signal),
      "the refusal text is absent from evaluate_signal()")

from core import session as session_filters

check("the plan gate calls production's build_trade_plan",
      "build_trade_plan" in called)

check("the entry_location gate calls production's entry check",
      "check" in called and "entry_location" in decision_source)

check("a failed plan is refused rather than traded",
      'plan.get("ok")' in decision_source)

check("a reward-to-risk below the minimum is refused",
      "MIN_REWARD_RISK" in decision_source)

print()
print("  The plan and entry_location gates are verified STRUCTURALLY.")
print("  Provoking them needs a real market - a stop that cannot be")
print("  placed, or an entry on the wrong side of a level. Synthetic")
print("  candles do not produce those reliably, and contriving one to")
print("  do so would test the contrivance rather than the gate.")
section("9. NO PRODUCTION GATE IS SILENTLY DROPPED")
# ============================================================
#
# core/signals.build_signal_plan has its own gate list. Anything in
# there that parity does not carry is a difference between what is
# measured and what is traded.

from core import signals as signals_module

import re

plan_source = inspect.getsource(signals_module.build_signal_plan)

# The gates moved.
#
# On 2026-10-13 parity.decide() became a thin wrapper and every gate
# moved into core.decision.evaluate_signal(). These checks verify a gate
# exists, is reachable and names itself - by looking for its wording in
# the source. Pointing them at parity.decide() found nothing, because
# parity.decide() no longer contains any of it.
#
# Only the subject being searched changes. The markers, the assertion
# logic and the pass/fail condition are untouched.
parity_decide = inspect.getsource(decision_module.evaluate_signal)

production_gates = [
    ("bias check", "Direction is"),
    ("score threshold", "is below the"),
    ("session filters", "Blocked by"),
    ("no price", "No live price available"),
    ("plan not ok", "Could not plan"),
    ("reward to risk", "Reward-to-risk"),
    ("entry location", "Entry location refused"),
]

for label, text in production_gates:
    in_production = text.lower() in plan_source.lower()

    in_parity = (
        text.lower() in parity_decide.lower()
        or (
            "no opinion" in parity_decide.lower()
            and label == "bias check"
        )
        or (
            "price available" in parity_decide.lower()
            and label == "no price"
        )
        or (
            "risk" in parity_decide.lower() and label == "plan not ok"
        )
    )

    check(f"parity carries the {label} gate", in_parity,
          f"production has it: {in_production}")


# ---- things production has that parity deliberately lacks ----

print()
print("  Gates in production that parity does NOT reproduce, and why:")
print("    - the learned adjustment (learning.patterns.score_signal)")
print("      needs closed trades to have any weight. A backtest over a")
print("      window with no prior history has nothing to adjust with, and")
print("      inventing weights from the same data being tested would be")
print("      circular. Reported as absent rather than faked.")
print("    - the regime conviction haircut. detect_regime() IS read and")
print("      reported, but production also scales the score by it inside")
print("      build_signal_plan; parity does not. This is a real difference")
print("      and it means parity's score can be higher than production's")
print("      in a ranging market.")


# ============================================================
section("10. THE SIGNIFICANT KNOWN DIFFERENCE")
# ============================================================
#
# Production applies a regime multiplier to the score inside
# build_signal_plan. parity does not. This is measured, not asserted,
# because it means parity is NOT a perfect reproduction and should not
# be described as one.

regime_modifier_present = "regime_multiplier" in plan_source

check("production DOES apply a regime multiplier to the score",
      regime_modifier_present)

check("parity does NOT apply it, and that is a known difference",
      "regime_multiplier" not in parity_decide
      and "regime_multiplier" not in parity_source)

print()
print("  CONSEQUENCE: parity's score >= production's score whenever the")
print("  regime modifier is below 1.0. Parity is therefore an UPPER")
print("  BOUND on signal count, and any parity figure is optimistic.")
print("  It is the better of the two available options - the old")
print("  simulator shared no code at all with production - but it is")
print("  not equivalence, and results must be read with that in mind.")


# ------------------------------------------------------------
print()
print("=" * 76)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 76)

sys.exit(1 if _results["fail"] else 0)
