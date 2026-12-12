"""
EMA CROSS entry strategy
========================

Pins the rules the operator asked for:

  * EMA 20/50 cross on CLOSED M15 bars,
  * only in the direction of the H1 EMA200,
  * ATR(14) stop at 1.5x and target at 3.0x, both mandatory,
  * one check per closed bar, entry at the next bar's open,
  * the checklist profile is unchanged and is the fallback profile.

The detector is exercised on synthetic candles whose cross is known,
with a fake quote and a known ATR, so every relationship asserted here
is arithmetic rather than a market opinion.

Run: python tests/test_ema_cross.py
"""

import datetime
import os
import sys
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from core import decision as dec
from core import entry_strategy as es
from core import signals as signal_engine
from risk import sizing as risk_sizing

_results = {"pass": 0, "fail": 0}


def check(name, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print("  PASS  %s" % name)
    else:
        _results["fail"] += 1
        print("  FAIL  %s" % name)
        if detail:
            print("        %s" % detail)


def section(title):
    print()
    print(title)
    print("-" * len(title))


# ============================================================
# SYNTHETIC CANDLES
# ============================================================

M15_SPAN = 900
H1_SPAN = 3600


def m15_series(last_close=1200.0, now=None, count=120, forming=None):
    """
    A flat series whose LAST CLOSED bar alone moves.

    A flat EMA 20/50 pair (both exactly 1100) followed by one jump makes
    the cross land on the final closed bar by construction:
    EMA20 reacts by 2/21 of the jump, EMA50 by 2/51, so the fast line
    crosses the slow one only on that bar.
    """
    now = int(now if now is not None else __import__("time").time())
    last_open = now - M15_SPAN - 30
    start = last_open - (count - 1) * M15_SPAN

    bars = []

    for index in range(count):
        close = 1100.0 if index < count - 1 else last_close
        stamp = start + index * M15_SPAN

        bars.append({
            "time": stamp, "open": close,
            "high": close + 1.0, "low": close - 1.0, "close": close,
        })

    if forming is not None:
        bars.append({
            "time": last_open + M15_SPAN, "open": forming,
            "high": forming + 1.0, "low": forming - 1.0,
            "close": forming,
        })

    return bars


def h1_series(up=True, now=None, count=250):
    """A clean trend so the H1 EMA200 filter is unambiguous."""
    now = int(now if now is not None else __import__("time").time())

    bars = []

    for index in range(count):
        close = (1000.0 + index * 0.5) if up else (2200.0 - index * 0.5)
        stamp = now - (count + 1 - index) * H1_SPAN

        bars.append({
            "time": stamp, "open": close,
            "high": close + 2.0, "low": close - 2.0, "close": close,
        })

    return bars


def frame(last_close=1200.0, up=True, now=None, forming=None):
    return {
        "M15": m15_series(last_close=last_close, now=now, forming=forming),
        "H1": h1_series(up=up, now=now),
    }


# ============================================================
# 0. THE SWITCH
# ============================================================

section("0. THE SWITCH AND THE SHIPPED PROFILE")

check("the shipped ENTRY_STRATEGY is a known strategy",
      config.ENTRY_STRATEGY in (es.CHECKLIST, es.EMA_CROSS),
      str(config.ENTRY_STRATEGY))
check("active() reads the shipped value unchanged",
      es.active() == config.ENTRY_STRATEGY, es.active())

_previous = config.ENTRY_STRATEGY

try:
    config.ENTRY_STRATEGY = "not_a_strategy"

    check("an unknown strategy falls back to checklist",
          es.active() == "checklist", es.active())

finally:
    config.ENTRY_STRATEGY = _previous


# ============================================================
# 1. THE CROSS
# ============================================================

section("1. EMA 20/50 ON CLOSED M15 BARS")

_now = 1796937000
_bull = es.observe(frame(last_close=1200.0, up=True, now=_now),
                   quote={"mid": 1200.0}, now=_now)

check("a bullish cross is detected", _bull.get("ok") is True,
      _bull.get("reason"))
check("  its direction is BUY", _bull.get("direction") == "BUY",
      _bull.get("direction"))
check("  its entry is the next bar's open",
      _bull.get("entry") == 1200.0, str(_bull.get("entry")))
check("  it reports the closed signal bar", _bull.get("bar_time") is not None)
check("  ATR is a real number", (_bull.get("atr") or 0) > 0,
      str(_bull.get("atr")))

_atr = _bull.get("atr")

check("  stop is entry minus 1.5 x ATR",
      abs(_bull["stop_loss"] - (1200.0 - 1.5 * _atr)) < 1e-9,
      str(_bull["stop_loss"]))
check("  target is entry plus 3.0 x ATR",
      abs(_bull["take_profit"] - (1200.0 + 3.0 * _atr)) < 1e-9,
      str(_bull["take_profit"]))
check("  reward:risk is 2.0", abs(_bull.get("reward_risk") - 2.0) < 1e-9,
      str(_bull.get("reward_risk")))

_bear = es.observe(frame(last_close=1000.0, up=False, now=_now),
                   quote={"mid": 1000.0}, now=_now)

check("a bearish cross is detected", _bear.get("ok") is True,
      _bear.get("reason"))
check("  its direction is SELL", _bear.get("direction") == "SELL",
      _bear.get("direction"))
check("  stop is entry plus 1.5 x ATR",
      abs(_bear["stop_loss"] - (1000.0 + 1.5 * _bear["atr"])) < 1e-9,
      str(_bear["stop_loss"]))
check("  target is entry minus 3.0 x ATR",
      abs(_bear["take_profit"] - (1000.0 - 3.0 * _bear["atr"])) < 1e-9,
      str(_bear["take_profit"]))


# ============================================================
# 2. THE H1 EMA200 FILTER
# ============================================================

section("2. ONLY WITH THE H1 EMA200")

_long_against_h1 = es.observe(
    frame(last_close=1200.0, up=False, now=_now),
    quote={"mid": 1200.0}, now=_now)

check("a bullish cross below the H1 EMA200 is refused",
      _long_against_h1.get("ok") is False)
check("  and it says the trend filter refused it",
      "higher-timeframe trend filter" in _long_against_h1.get("reason", ""),
      _long_against_h1.get("reason"))

_short_against_h1 = es.observe(
    frame(last_close=1000.0, up=True, now=_now),
    quote={"mid": 1000.0}, now=_now)

check("a bearish cross above the H1 EMA200 is refused",
      _short_against_h1.get("ok") is False)
check("  and it says the trend filter refused it",
      "higher-timeframe trend filter" in _short_against_h1.get("reason", ""),
      _short_against_h1.get("reason"))


# ============================================================
# 3. CLOSED BARS AND THE NEXT BAR'S OPEN
# ============================================================

section("3. CLOSED BARS ONLY, ENTRY ON THE NEXT BAR")

_no_cross = es.observe(
    frame(last_close=1100.0, up=True, now=_now),
    quote={"mid": 1100.0}, now=_now)

check("a flat series has no cross", _no_cross.get("ok") is False,
      _no_cross.get("reason"))

# A forming bar that would reverse the cross must not be read.
_with_forming = es.observe(
    frame(last_close=1200.0, up=True, now=_now, forming=900.0),
    quote={"mid": 900.0}, now=_now)

check("a forming bar after the signal is ignored for the cross",
      _with_forming.get("ok") is True, _with_forming.get("reason"))
check("  and its real open is used as the entry",
      _with_forming.get("entry") == 900.0 and
      _with_forming.get("entry_source") == "next_bar_open",
      "%r %r" % (_with_forming.get("entry"),
                 _with_forming.get("entry_source")))

# The history feed skips the forming bar, so the first live quote after
# the close stands in for the next bar's open.
check("with no next candle, the live quote is the entry",
      _bull.get("entry_source") == "first_quote_after_close",
      _bull.get("entry_source"))

# The candle series stays where it was; only the clock moves. The
# scan must not chase a bar whose opening window has passed.
_late = es.observe(
    frame(last_close=1200.0, up=True, now=_now),
    quote={"mid": 1200.0}, now=_now + 200)

check("a scan outside the next-bar window does not chase",
      _late.get("ok") is False, _late.get("reason"))

_short = es.observe(
    {"M15": m15_series(last_close=1200.0, now=_now)[-40:],
     "H1": h1_series(up=True, now=_now)},
    quote={"mid": 1200.0}, now=_now)

check("too few closed M15 bars is a refusal, not a guess",
      _short.get("ok") is False, _short.get("reason"))


# ============================================================
# 4. THE PLAN USES THE STRATEGY'S STOP AND TARGET
# ============================================================

section("4. THE PLAN USES THE STRATEGY'S LEVELS")

plan = risk_sizing.build_trade_plan(
    "XAUUSD", direction="BUY", entry=1200.0,
    stop_loss=1186.392857142857, take_profit=1227.2142857142858,
    balance=10000.0,
)

check("the plan is accepted", plan.get("ok") is True, plan.get("reason"))
check("  its entry is the strategy's entry", plan.get("entry") == 1200.0,
      str(plan.get("entry")))
check("  its stop is the strategy's stop", plan.get("stop_loss") == 1186.393,
      str(plan.get("stop_loss")))
check("  its target is the strategy's target",
      plan.get("take_profit") == 1227.214, str(plan.get("take_profit")))
check("  its reward:risk is 2.0", plan.get("risk_reward") == 2.0,
      str(plan.get("risk_reward")))
check("  its lots are the approved 0.01", plan.get("lots") == 0.01,
      str(plan.get("lots")))

_one_side = risk_sizing.build_trade_plan(
    "XAUUSD", direction="BUY", entry=1200.0,
    stop_loss=1186.392857142857, take_profit=None, balance=10000.0,
)

check("a stop without a target is refused", _one_side.get("ok") is False,
      _one_side.get("reason"))

_wrong_side = risk_sizing.build_trade_plan(
    "XAUUSD", direction="BUY", entry=1200.0,
    stop_loss=1210.0, take_profit=1230.0, balance=10000.0,
)

check("a BUY stop above the entry is refused",
      _wrong_side.get("ok") is False, _wrong_side.get("reason"))


# ============================================================
# 5. THE DECISION LAYER: SAFETY GATES STILL RUN,
#    CHECKLIST GATES ARE SKIPPED FOR THE STRATEGY
# ============================================================

section("5. THE DECISION LAYER")

WHEN = datetime.datetime(2026, 10, 13, 12, 0, tzinfo=datetime.timezone.utc)

QUOTE = {
    "mid": 1200.0, "bid": 1199.9, "ask": 1200.1,
    "spread_points": 20, "spread_trustworthy": True,
    "spread_fault": None, "point": 0.001,
    "provider": "mt5", "time": WHEN.timestamp(),
}

ANALYSIS = {
    "canonical": "XAUUSD",
    "broker_symbol": "XAUUSDz",
    "provider": "mt5",
    "overall": {"bias": "NEUTRAL", "score": 0, "agreement": "NONE"},
    "timeframes": {
        "M15": {"indicators": {"atr": {"value": 9.0714}}, "close": 1200.0},
    },
    "key_levels": {
        "support": {"price": 1180.0},
        "resistance": {"price": 1220.0},
    },
    "regime": {"regime": "RANGING", "efficiency": 0.1},
    "quote": QUOTE,
}

STRATEGY = {
    "ok": True,
    "name": "ema_cross",
    "direction": "BUY",
    "entry": 1200.0,
    "stop_loss": 1186.392857142857,
    "take_profit": 1227.2142857142858,
    "atr": 9.071428571428571,
    "bar_time": int(WHEN.timestamp()),
}


def _safety_patches():
    return [
        mock.patch("paper.state_audit.check",
                   lambda paths: {"may_trade": True, "consistent": True,
                                  "findings": [], "summary": ""}),
        mock.patch("data.provenance.gate", lambda bundle: True),
        mock.patch.object(
            dec.session_filters, "run_all_filters",
            lambda *a, **k: {"pass": True, "checks": [], "blocked_by": [],
                             "reason": ""}),
        mock.patch.object(
            dec.session_gate, "check",
            lambda *a, **k: {"pass": True, "check": {"reason": "passed"}}),
        mock.patch.object(
            risk_sizing, "margin_check",
            lambda *a, **k: {"ok": True, "reason": "", "required": 0.0,
                             "available": 10000.0}),
        mock.patch.object(
            risk_sizing, "_broker_margin_gate",
            lambda *a, **k: {"ok": True, "reason": "", "checked": []}),
    ]


def _evaluate(strategy):
    patches = _safety_patches()
    for patcher in patches:
        patcher.start()

    try:
        return dec.evaluate_signal(
            ANALYSIS, "XAUUSD", quote=QUOTE, when=WHEN,
            open_positions=[], closed_positions=[], balance=10000.0,
            strategy=strategy,
        )

    finally:
        for patcher in reversed(patches):
            patcher.stop()


verdict = _evaluate(STRATEGY)

check("the strategy trade clears every safety gate",
      verdict.get("ok") is True, str(verdict.get("blocking_rule")))
check("  direction comes from the strategy",
      verdict.get("direction") == "BUY", str(verdict.get("direction")))
check("  the strategy is named on the verdict",
      verdict.get("strategy") == "ema_cross", str(verdict.get("strategy")))
check("  the stop is the strategy's stop",
      verdict.get("stop_loss") == 1186.393, str(verdict.get("stop_loss")))
check("  the target is the strategy's target",
      verdict.get("take_profit") == 1227.214,
      str(verdict.get("take_profit")))
check("  the size is the approved 0.01", verdict.get("lots") == 0.01,
      str(verdict.get("lots")))
check("  the checklist was not scored",
      verdict.get("quality") is None, str(verdict.get("quality")))
check("  entry-location is recorded as not applied",
      (verdict.get("entry_location") or {}).get("skipped_by_strategy") is True,
      str(verdict.get("entry_location")))

_missing = _evaluate({"ok": False, "reason": "No cross."})

check("a strategy with no setup does not fall back to the checklist",
      _missing.get("ok") is False, str(_missing.get("ok")))
check("  it refuses with the strategy's reason",
      "No cross." in " ".join(_missing.get("reasons") or []),
      str(_missing.get("reasons")))


# ============================================================
# 6. WIRING: THE CHECKLIST IS UNCHANGED AND FROZEN
# ============================================================

section("6. THE CHECKLIST PROFILE IS UNCHANGED")

# The shipped profile's own numbers. Freezing them here means a change
# to the checklist cannot arrive by accident while another strategy is
# being added; it has to be a deliberate edit that also updates this.
check("MIN_SIGNAL_SCORE is still disabled", config.MIN_SIGNAL_SCORE is None,
      str(config.MIN_SIGNAL_SCORE))
check("QUALITY_FLOOR is still 4", dec.QUALITY_FLOOR == 4,
      str(dec.QUALITY_FLOOR))
check("CONFIDENCE_BAR is still 45.0", dec.CONFIDENCE_BAR == 45.0,
      str(dec.CONFIDENCE_BAR))
check("MIN_REWARD_RISK is still 1.5", config.MIN_REWARD_RISK == 1.5,
      str(config.MIN_REWARD_RISK))

_checklist_gates = (
    "NO_BIAS", "CONFLICT", "ENTRY_LOCATION", "INTO_TREND",
    "REGIME_GATE", "QUALITY_CHECKLIST",
)

from core import gate_policy as gp

for gate in _checklist_gates:
    check("  %s is still a STRATEGY gate" % gate,
          gp.classify(gate) == gp.STRATEGY, str(gp.classify(gate)))

# In checklist mode, a perfect EMA block on the analysis must be
# ignored: the strategy switch is off, and the checklist path does not
# consult the block.
_captured = {}


def _fake_evaluate(*args, **kwargs):
    _captured["strategy"] = kwargs.get("strategy")
    return {
        "ok": False,
        "decision": "WAIT",
        "blocking_rule": "NO_BIAS",
        "gate_class": "STRATEGY",
        "reasons": ["fixture refusal"],
        "score": 0,
    }


_wire_analysis = dict(ANALYSIS)
_wire_analysis["ema_cross"] = {
    "ok": True, "name": "ema_cross", "direction": "BUY",
    "entry": 1200.0, "stop_loss": 1186.0, "take_profit": 1227.0,
}

_previous = config.ENTRY_STRATEGY
_previous_map6 = dict(config.ENTRY_STRATEGY_BY_INSTRUMENT)

try:
    # The per-instrument map is cleared so this section exercises the
    # global-switch fallback exactly as it did before the map existed.
    config.ENTRY_STRATEGY_BY_INSTRUMENT = {}
    config.ENTRY_STRATEGY = "checklist"

    with mock.patch.object(signal_engine, "evaluate_signal",
                           _fake_evaluate):
        result = signal_engine.build_signal_plan(_wire_analysis)

    check("checklist mode passes no strategy to the decision layer",
          _captured.get("strategy") is None,
          str(_captured.get("strategy")))
    check("  and it does not use the EMA block to signal",
          result.get("decision") != "SIGNAL", str(result.get("decision")))

    config.ENTRY_STRATEGY = "ema_cross"
    _captured.clear()

    with mock.patch.object(signal_engine, "evaluate_signal",
                           _fake_evaluate):
        result = signal_engine.build_signal_plan(_wire_analysis)

    check("ema_cross mode passes the strategy to the decision layer",
          (_captured.get("strategy") or {}).get("name") == "ema_cross",
          str(_captured.get("strategy")))

    _captured.clear()
    _no_cross = dict(ANALYSIS)
    _no_cross["ema_cross"] = {"ok": False, "reason": "No cross."}

    with mock.patch.object(signal_engine, "evaluate_signal",
                           _fake_evaluate):
        result = signal_engine.build_signal_plan(_no_cross)

    check("ema_cross with no cross does not call the decision layer",
          _captured.get("strategy") is None, str(_captured.get("strategy")))
    check("  and it returns a WAIT with NO_SETUP",
          result.get("decision") == "WAIT" and
          result.get("blocking_rule") == "NO_SETUP",
          str(result.get("blocking_rule")))

finally:
    config.ENTRY_STRATEGY = _previous
    config.ENTRY_STRATEGY_BY_INSTRUMENT = _previous_map6


# ============================================================
# 7. EACH INSTRUMENT RUNS ITS OWN BRAIN
# ============================================================

section("7. EACH INSTRUMENT RUNS ITS OWN BRAIN")

_previous_map = dict(config.ENTRY_STRATEGY_BY_INSTRUMENT)

try:
    config.ENTRY_STRATEGY_BY_INSTRUMENT = {
        "XAUUSD": "ema_cross",
        "BTCUSD": "checklist",
    }

    check("BTCUSD follows its own map entry",
          es.active("BTCUSD") == "checklist", es.active("BTCUSD"))
    check("  and XAUUSD keeps its own brain",
          es.active("XAUUSD") == "ema_cross", es.active("XAUUSD"))
    check("  an unlisted instrument falls back to the global setting",
          es.active("ETHUSD") == config.ENTRY_STRATEGY,
          es.active("ETHUSD"))

    _btc_analysis = dict(ANALYSIS)
    _btc_analysis["canonical"] = "BTCUSD"
    _btc_analysis["ema_cross"] = {
        "ok": True, "name": "ema_cross", "direction": "BUY",
        "entry": 1200.0, "stop_loss": 1186.0, "take_profit": 1227.0,
    }

    _captured.clear()

    with mock.patch.object(signal_engine, "evaluate_signal",
                           _fake_evaluate):
        signal_engine.build_signal_plan(_btc_analysis)

    check("BTCUSD on the checklist brain ignores its EMA block",
          _captured.get("strategy") is None,
          str(_captured.get("strategy")))

    config.ENTRY_STRATEGY_BY_INSTRUMENT["BTCUSD"] = "ema_cross"
    _captured.clear()

    with mock.patch.object(signal_engine, "evaluate_signal",
                           _fake_evaluate):
        signal_engine.build_signal_plan(_btc_analysis)

    check("BTCUSD on the ema_cross brain passes its strategy",
          (_captured.get("strategy") or {}).get("name") == "ema_cross",
          str(_captured.get("strategy")))

finally:
    config.ENTRY_STRATEGY_BY_INSTRUMENT = _previous_map


print()
print("=" * 76)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 76)

raise SystemExit(1 if _results["fail"] else 0)
