"""
Practice Mode proofs (owner instruction 2026-12-14):

- C3 disabled live by config switch, code/map retained;
- H1-close detector: window, bias (overall/view), ATR levels;
- lane evaluate: confirmation hold, spread ceiling, caps;
- practice signal tagging (never the frozen C3 tag);
- adopted-style manager: BE/trail profit-direction only,
  basket floor, episode reset.

Run: python tests/test_practice_mode.py
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from core import entry_strategy
from execution import practice_lane, practice_manager
from indicators import atr as atr_fn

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


# ---------------------------------------------------------------
# Live config posture (as committed in config.py)
# ---------------------------------------------------------------

check("C3 disabled live by switch",
      config.DONCHIAN_C3_ENABLED is False)
check("C3 selection map retained (reversible)",
      config.ENTRY_STRATEGY_BY_INSTRUMENT.get("XAUUSD") == "donchian_c3"
      and config.ENTRY_STRATEGY_BY_INSTRUMENT.get("BTCUSD") == "donchian_c3")
check("active() reports disabled while switch is off",
      entry_strategy.active("XAUUSD") == "disabled"
      and entry_strategy.active("BTCUSD") == "disabled")
check("observe_donchian_c3 code still callable directly",
      callable(entry_strategy.observe_donchian_c3))

_saved_c3 = config.DONCHIAN_C3_ENABLED
config.DONCHIAN_C3_ENABLED = True
check("switch back on re-enables donchian_c3 (reversible)",
      entry_strategy.active("XAUUSD") == "donchian_c3")
config.DONCHIAN_C3_ENABLED = _saved_c3

check("practice enabled, params confirmed by owner (2026-12-14)",
      config.PRACTICE_MODE_ENABLED is True
      and config.PRACTICE_PARAMS_CONFIRMED is True
      and config.PRACTICE_BIAS_SOURCE == "overall"
      and config.PRACTICE_EXIT_MODE == "fast_basket")
check("practice tag is 'practice', not the C3 tag",
      config.PRACTICE_TAG == "practice"
      and config.STRATEGY_VERSION_TAG == "c3_donchian_goldbtc_fwd1")


# ---------------------------------------------------------------
# Detector
# ---------------------------------------------------------------

NOW = 1_800_000_000 - (1_800_000_000 % 3600) + 120  # 2 min past an H1 close
CLOSE_TIME = NOW - 120
BAR_TIME = CLOSE_TIME - 3600


def h1_bars(n=40, base=4000.0, drift=1.0):
    bars = []
    start = BAR_TIME - (n - 1) * 3600
    for i in range(n):
        close = base + drift * i
        bars.append({
            "time": start + i * 3600, "open": close - drift,
            "high": close + 5.0, "low": close - 6.0, "close": close,
        })
    return bars


BARS = h1_bars()
QUOTE = {"bid": 4049.0, "ask": 4049.02, "mid": 4049.01}
EXPECTED_ATR = float(atr_fn(BARS, 14)[-1])

bull = entry_strategy.observe_practice(
    {"H1": BARS}, quote=QUOTE, overall_bias="BULLISH",
    view_bias="neutral", now=NOW)
check("bullish overall -> BUY ready inside window",
      bull.get("ok") is True and bull.get("direction") == "BUY"
      and bull.get("name") == "practice", str(bull)[:200])
check("stop 1.5xATR / target 2.0xATR from entry",
      abs(bull.get("stop_loss") - (4049.01 - 1.5 * EXPECTED_ATR)) < 1e-6
      and abs(bull.get("take_profit")
              - (4049.01 + 2.0 * EXPECTED_ATR)) < 1e-6,
      str((bull.get("stop_loss"), bull.get("take_profit"),
           EXPECTED_ATR)))
check("both bias readings carried on the verdict",
      bull.get("overall_bias") == "BULLISH"
      and bull.get("view_bias") == "neutral"
      and bull.get("bias_source") == "overall")

bear = entry_strategy.observe_practice(
    {"H1": BARS}, quote=QUOTE, overall_bias="BEARISH",
    view_bias="bearish", now=NOW)
check("bearish -> SELL with mirrored levels",
      bear.get("ok") is True and bear.get("direction") == "SELL"
      and bear.get("stop_loss") > bear.get("entry")
      > bear.get("take_profit"), str(bear)[:200])

neutral = entry_strategy.observe_practice(
    {"H1": BARS}, quote=QUOTE, overall_bias="NEUTRAL",
    view_bias="neutral", now=NOW)
check("neutral bias skips with bias stage",
      neutral.get("ok") is False and neutral.get("stage") == "bias"
      and "Neutral" in str(neutral.get("reason")), str(neutral))

late = entry_strategy.observe_practice(
    {"H1": BARS}, quote=QUOTE, overall_bias="BULLISH",
    view_bias="bullish", now=CLOSE_TIME + 301)
check("past the entry window refuses (no chasing)",
      late.get("ok") is False and late.get("stage") == "window",
      str(late))

_saved_source = config.PRACTICE_BIAS_SOURCE
config.PRACTICE_BIAS_SOURCE = "view"
view_refused = entry_strategy.observe_practice(
    {"H1": BARS}, quote=QUOTE, overall_bias="BULLISH",
    view_bias="neutral", now=NOW)
check("view bias source refuses when view is neutral",
      view_refused.get("ok") is False
      and view_refused.get("stage") == "bias", str(view_refused))
config.PRACTICE_BIAS_SOURCE = _saved_source


# Neutral fallback (owner deadline instruction 2026-12-14)
_saved_fb = getattr(config, "PRACTICE_NEUTRAL_FALLBACK", True)
config.PRACTICE_NEUTRAL_FALLBACK = True
fb_up = entry_strategy.observe_practice(
    {"H1": BARS}, quote=QUOTE, overall_bias="NEUTRAL",
    view_bias="neutral", now=NOW,
    htf_trends={"D1": "UPTREND", "H4": "UPTREND"},
    regime200={"above": True, "sma200": 3900.0})
check("neutral + D1/H4 uptrend + above SMA200 -> BUY fallback",
      fb_up.get("ok") is True and fb_up.get("direction") == "BUY"
      and fb_up.get("fallback") is True
      and fb_up.get("entry_kind") == "fallback"
      and "FALLBACK" in str(fb_up.get("reason")), str(fb_up)[:220])

fb_dn = entry_strategy.observe_practice(
    {"H1": BARS}, quote=QUOTE, overall_bias="NEUTRAL",
    view_bias="bearish", now=NOW,
    htf_trends={"D1": "DOWNTREND", "H4": "DOWNTREND"},
    regime200={"above": False, "sma200": 4100.0})
check("neutral + D1/H4 downtrend + below SMA200 -> SELL fallback",
      fb_dn.get("ok") is True and fb_dn.get("direction") == "SELL"
      and fb_dn.get("fallback") is True, str(fb_dn)[:220])

fb_conflict = entry_strategy.observe_practice(
    {"H1": BARS}, quote=QUOTE, overall_bias="NEUTRAL",
    view_bias="neutral", now=NOW,
    htf_trends={"D1": "UPTREND", "H4": "DOWNTREND"},
    regime200={"above": True})
check("conflicting HTF readings refuse with readings + fix",
      fb_conflict.get("ok") is False
      and fb_conflict.get("stage") == "bias"
      and "UPTREND" in str(fb_conflict.get("reason"))
      and "Fix:" in str(fb_conflict.get("reason")),
      str(fb_conflict)[:240])

fb_regime = entry_strategy.observe_practice(
    {"H1": BARS}, quote=QUOTE, overall_bias="NEUTRAL",
    view_bias="neutral", now=NOW,
    htf_trends={"D1": "UPTREND", "H4": "UPTREND"},
    regime200={"above": False})
check("structure up but regime below SMA200 refuses (no fallback)",
      fb_regime.get("ok") is False
      and fb_regime.get("stage") == "bias", str(fb_regime)[:200])

config.PRACTICE_NEUTRAL_FALLBACK = False
fb_off = entry_strategy.observe_practice(
    {"H1": BARS}, quote=QUOTE, overall_bias="NEUTRAL",
    view_bias="neutral", now=NOW,
    htf_trends={"D1": "UPTREND", "H4": "UPTREND"},
    regime200={"above": True})
check("fallback OFF restores plain neutral skip",
      fb_off.get("ok") is False and fb_off.get("stage") == "bias",
      str(fb_off)[:200])
config.PRACTICE_NEUTRAL_FALLBACK = _saved_fb

fb_signal = practice_lane.build_signal({"key_levels": {}}, fb_up)
check("fallback signal carries entry_kind + readings for review",
      fb_signal.get("fallback") is True
      and fb_signal.get("entry_kind") == "fallback"
      and (fb_signal.get("fallback_info") or {}).get("d1_trend")
      == "UPTREND", str(fb_signal.get("fallback_info")))
from core import trade_review as _treview

_ctx = _treview.context_from(fb_signal)
check("trade-review context logs fallback entry separately",
      _ctx.get("entry_kind") == "fallback"
      and (_ctx.get("fallback") or {}).get("htf_trends") is not None,
      str(_ctx.get("fallback")))


# ---------------------------------------------------------------
# Lane evaluate
# ---------------------------------------------------------------

ANALYSIS = {
    "canonical": "XAUUSD",
    "practice": bull,
    "quote": {"bid": 4049.0, "ask": 4049.02, "mid": 4049.01},
}

_saved_conf0 = config.PRACTICE_PARAMS_CONFIRMED
config.PRACTICE_PARAMS_CONFIRMED = False
held = practice_lane.evaluate(ANALYSIS, [], [], now=NOW)
config.PRACTICE_PARAMS_CONFIRMED = _saved_conf0
check("unconfirmed params refuse every send (exact reason)",
      held.get("eligible") is False
      and held.get("stage") == "confirmation"
      and "owner confirmation" in held.get("reason", ""), str(held))

import calendar as _calendar
_FRIDAY_2030 = _calendar.timegm((2026, 12, 18, 20, 30, 0, 0, 0, 0))
_FRIDAY_1959 = _calendar.timegm((2026, 12, 18, 19, 59, 0, 0, 0, 0))
check("fixture check: 2026-12-18 is a Friday",
      time.gmtime(_FRIDAY_2030).tm_wday == 4)
wk = practice_lane.evaluate(ANALYSIS, [], [], now=_FRIDAY_2030)
check("Friday >=20:00 UTC refuses new entries (weekend stage)",
      wk.get("eligible") is False and wk.get("stage") == "weekend"
      and "20:00" in wk.get("reason", ""), str(wk)[:300])
wk_ok = practice_lane.evaluate(ANALYSIS, [], [], now=_FRIDAY_1959)
check("Friday 19:59 UTC is not weekend-blocked",
      wk_ok.get("stage") != "weekend", str(wk_ok)[:200])

_saved_conf = config.PRACTICE_PARAMS_CONFIRMED
config.PRACTICE_PARAMS_CONFIRMED = True

ready = practice_lane.evaluate(ANALYSIS, [], [], now=NOW)
check("confirmed + ready block -> eligible",
      ready.get("eligible") is True and ready.get("stage") == "ready",
      str(ready))
check("spread measured in pips vs metals ceiling",
      ready.get("spread_cap_pips") == 6.0
      and abs((ready.get("spread_pips") or 99) - 0.2) < 1e-9,
      str(ready.get("spread_pips")))

wide = dict(ANALYSIS)
wide["quote"] = {"bid": 4049.0, "ask": 4050.0, "mid": 4049.5}
wide_result = practice_lane.evaluate(wide, [], [], now=NOW)
check("spread above ceiling refuses with threshold stated",
      wide_result.get("eligible") is False
      and wide_result.get("stage") == "spread"
      and "6.0" in wide_result.get("reason", ""), str(wide_result))

opened3 = [{"ticket": 101 + i, "strategy_version": "practice",
            "opened_at": NOW - 7200 - i * 3600} for i in range(3)]
open_positions = [{"ticket": 101 + i} for i in range(3)]
capped = practice_lane.evaluate(ANALYSIS, opened3, open_positions,
                                now=NOW)
check("3 open practice positions hit the (shared) open cap",
      capped.get("eligible") is False
      and capped.get("stage") in ("open_cap", "shared_cap"),
      str(capped))

hour_open = [{"ticket": 201, "strategy_version": "practice",
              "opened_at": NOW - 60}]  # same UTC clock hour as NOW
hour_result = practice_lane.evaluate(ANALYSIS, hour_open, [], now=NOW)
check("second order in the same UTC hour hits the hour cap",
      hour_result.get("eligible") is False
      and hour_result.get("stage") == "hour_cap", str(hour_result))

day_start = NOW - (NOW % 86400)
day_open = [{"ticket": 300 + i, "strategy_version": "practice",
             "opened_at": day_start + 3600 * i} for i in range(17)]
# Evaluate in a later UTC hour with no fixture record in it, so
# the hour cap cannot mask the daily-cap assertion (stage
# order: hour before daily).
_next_hour = day_start + 36000 + 1830
day_result = practice_lane.evaluate(ANALYSIS, day_open, [],
                                    now=_next_hour)
check("17 practice trades today hit the (shared) daily cap",
      day_result.get("eligible") is False
      and day_result.get("stage") in ("daily_cap", "shared_cap"),
      str(day_result))

config.PRACTICE_PARAMS_CONFIRMED = _saved_conf


# ---------------------------------------------------------------
# Signal shape
# ---------------------------------------------------------------

signal = practice_lane.build_signal(ANALYSIS, bull)
check("signal carries practice tag, never the C3 tag",
      signal.get("strategy_version") == "practice"
      and signal.get("strategy_version")
      != config.STRATEGY_VERSION_TAG)
check("signal is fixed 0.01 lot XAUUSD with setup id per H1 bar",
      signal.get("lots") == 0.01 and signal.get("canonical") == "XAUUSD"
      and str(signal.get("setup_id", "")).startswith(
          "practice|XAUUSD|BUY|"), str(signal.get("setup_id")))
check("signal stop/target are the detector levels",
      signal.get("stop_loss") == bull.get("stop_loss")
      and signal.get("take_profit") == bull.get("take_profit"))


# ---------------------------------------------------------------
# Manager (adopted-style, dynamic)
# ---------------------------------------------------------------

_mpath = os.path.join(_isolation.temp_root(), "practice_mgr.json")
_mgr = practice_manager.PracticeManager(
    state_path_override=_mpath, enabled=True)
_mods = []
_closes = []


def _modify(ticket, stop, reason=""):
    _mods.append((ticket, stop, reason))
    return {"ok": True}


def _close(ticket, reason=""):
    _closes.append((ticket, reason))
    return {"ok": True}


buy_pos = {"ticket": 9001, "type": 0, "direction": "BUY",
           "price_open": 4000.0, "price_current": 4005.0,
           "sl": 3980.0, "volume": 0.01, "profit": 5.0}
actions = _mgr.evaluate([buy_pos], _modify, _close, atr_h1=20.0,
                        now=NOW)
check("breakeven+buffer stop placed at broker (entry + 2.50)",
      any(t == 9001 and abs(s - 4002.5) < 1e-9 for t, s, _ in _mods),
      str(_mods))

_mods.clear()
buy_pos = dict(buy_pos)
buy_pos["sl"] = 4002.5
buy_pos["price_current"] = 4004.0
actions2 = _mgr.evaluate([buy_pos], _modify, _close, atr_h1=20.0,
                         now=NOW + 60)
check("no widening / no useless modify on the next pass",
      _mods == [], str(_mods))

def _fresh_mgr(tag):
    return practice_manager.PracticeManager(
        state_path_override=os.path.join(
            _isolation.temp_root(), "practice_%s.json" % tag),
        enabled=True)


def _buy(ticket, profit, sl=3980.0):
    return {"ticket": ticket, "type": 0, "direction": "BUY",
            "price_open": 4000.0, "price_current": 4000.0 + profit,
            "sl": sl, "volume": 0.01, "profit": profit,
            "symbol": "XAUUSDz", "canonical": "XAUUSD"}


# Single-position rule: arm $2.00, 30% giveback close, hard $8.00.
_mgr_s = _fresh_mgr("single")
_closes.clear()
_mgr_s.evaluate([_buy(9101, 2.50)], _modify, _close, atr_h1=20.0,
                now=NOW)
check("single at +$2.50 arms but does not close at its peak",
      _closes == [], str(_closes))
_mgr_s.evaluate([_buy(9101, 1.70)], _modify, _close, atr_h1=20.0,
                now=NOW + 60)
check("single closes on 30% giveback from peak (2.50 -> 1.70)",
      len(_closes) == 1 and _closes[0][0] == 9101, str(_closes))

_mgr_h = _fresh_mgr("hard")
_closes.clear()
_mgr_h.evaluate([_buy(9102, 8.50)], _modify, _close, atr_h1=20.0,
                now=NOW)
check("single hard-closes at net >= $8.00 per 0.01 lot",
      len(_closes) == 1 and "hard" in _closes[0][1], str(_closes))

_mgr_l = _fresh_mgr("loss")
_closes.clear()
_mgr_l.evaluate([_buy(9103, -5.0)], _modify, _close, atr_h1=20.0,
                now=NOW)
check("fast-basket rule never closes at a net loss",
      _closes == [], str(_closes))

# Basket rule: 3+ positions, $1.00 per 0.01 target / $0.70 accept.
_mgr_b = _fresh_mgr("basket")
_closes.clear()
_mgr_b.evaluate([_buy(9201, 0.95), _buy(9202, 0.94),
                 _buy(9203, 0.94)], _modify, _close, atr_h1=20.0,
                now=NOW)
check("basket at peak (net of $0.11 commission) does not close",
      _closes == [], str(_closes))
_mgr_b.evaluate([_buy(9201, 0.85), _buy(9202, 0.84),
                 _buy(9203, 0.84)], _modify, _close, atr_h1=20.0,
                now=NOW + 60)
check("basket trailing-accept closes all 3 (nets now net of $0.11 measured commission)",
      sorted(t for t, _ in _closes) == [9201, 9202, 9203],
      str(_closes))

_mgr_b2 = _fresh_mgr("basket2")
_closes.clear()
_mgr_b2.evaluate([_buy(9301, 1.21), _buy(9302, 1.21),
                  _buy(9303, 1.21)], _modify, _close, atr_h1=20.0,
                 now=NOW)
check("basket closes at net >= $1.00 per 0.01 lot net of measured commission",
      sorted(t for t, _ in _closes) == [9301, 9302, 9303],
      str(_closes))

_mgr_2 = _fresh_mgr("two")
_closes.clear()
_mgr_2.evaluate([_buy(9401, 10.0), _buy(9402, 10.0)],
                _modify, _close, atr_h1=20.0, now=NOW)
check("exactly 2 positions: neither basket nor single rule closes",
      _closes == [], str(_closes))

# Weekend flatten: Friday >= 20:00 UTC closes even at a loss;
# Friday 19:59 does not.
_mgr_w = _fresh_mgr("weekend")
_closes.clear()
_mgr_w.evaluate([_buy(9501, -30.0)], _modify, _close, atr_h1=20.0,
                now=_FRIDAY_1959)
check("Friday 19:59 UTC: no weekend flatten",
      _closes == [], str(_closes))
_mgr_w.evaluate([_buy(9501, -30.0)], _modify, _close, atr_h1=20.0,
                now=_FRIDAY_2030)
check("Friday 20:30 UTC: weekend flatten closes practice (even at a loss)",
      len(_closes) == 1 and "WEEKEND FLATTEN" in _closes[0][1],
      str(_closes))

# Non-practice isolation: the global XAUUSD mode stays "trend"
# and the main ExitManager (default mode) never touches these
# positions, while the practice manager (lane mode) does.
from execution.exit_manager import ExitManager as _ExitManager
from execution.exit_manager import symbol_mode as _symbol_mode

check("global XAUUSD mode stays trend; lane mode is fast_basket",
      _symbol_mode("XAUUSD") == "trend"
      and config.PRACTICE_EXIT_MODE == "fast_basket"
      and config.SYMBOL_STRATEGY_MODE.get("XAUUSD") == "trend")
_manual_book = [_buy(9601, 1.10), _buy(9602, 1.10), _buy(9603, 1.10)]
_closes.clear()
_main_actions = _ExitManager().evaluate(
    _manual_book, close_fn=lambda t, r: _close(t, r))
check("main exit manager (global trend mode) never touches XAUUSD",
      _main_actions == [] and _closes == [],
      str((_main_actions, _closes)))

_mixed_opened = [{"ticket": 9701, "strategy_version": "practice",
                  "opened_at": NOW}]
_mixed_book = [_buy(9701, 1.10), _buy(9702, 1.10), _buy(9703, 1.10)]
_filtered = practice_lane.practice_open_positions(
    _mixed_book, _mixed_opened)
check("practice ticket filter excludes non-practice positions",
      [p["ticket"] for p in _filtered] == [9701], str(_filtered))


# ---------------------------------------------------------------
# DecisionCounter: one reluctance outcome per H1 bar
# ---------------------------------------------------------------

counter = practice_lane.DecisionCounter()
ev = []
ev += counter.observe(111, "bias", "neutral", opened=False)
ev += counter.observe(111, "bias", "neutral again", opened=False)
ev += counter.observe(111, "spread", "wide", opened=False)
check("repeated passes within one bar emit nothing yet", ev == [], str(ev))
ev += counter.observe(111, "window", "expired", opened=False)
check("window expiry finalises ONE blocked outcome (last stage)",
      ev == [("signal",), ("blocked", "PRACTICE_SPREAD", "wide")],
      str(ev))
ev2 = counter.observe(111, "bias", "neutral again", opened=False)
check("same bar never counted twice", ev2 == [], str(ev2))

counter2 = practice_lane.DecisionCounter()
ev3 = counter2.observe(222, "ready", "", opened=True)
check("fill finalises signal+opened once",
      ev3 == [("signal",), ("opened",)], str(ev3))
ev4 = counter2.observe(222, "hour_cap", "cap", opened=False)
check("post-fill passes on the same bar emit nothing", ev4 == [], str(ev4))

counter3 = practice_lane.DecisionCounter()
counter3.observe(333, "spread", "wide", opened=False)
ev5 = counter3.observe(333, "ready", "", opened=True)
check("fill after an in-window refusal counts opened, not blocked",
      ev5 == [("signal",), ("opened",)], str(ev5))

counter4 = practice_lane.DecisionCounter()
counter4.observe(444, "bias", "neutral", opened=False)
ev6 = counter4.observe(555, "hour_cap", "cap", opened=False)
check("next bar supersedes: previous bar finalises blocked",
      ev6 == [("signal",),
              ("blocked", "PRACTICE_NEUTRAL_BIAS", "neutral")], str(ev6))
check("stage->gate mapping covers the breakdown",
      practice_lane.meter_gate_for_stage("open_cap")
      == "PRACTICE_POSITION_CAP"
      and practice_lane.meter_gate_for_stage("weekend")
      == "PRACTICE_WEEKEND")


# ---------------------------------------------------------------
# Entry-trace payload (practice gates + active source label)
# ---------------------------------------------------------------

import types as _types
from unittest import mock as _mock

import server as _app_server


def _fake_route():
    route = _types.SimpleNamespace()
    route.ledger = _types.SimpleNamespace(state={"halted": False})
    route.status = lambda: {
        "armed": True, "state": "ARMED",
        "risk": {"loss_used": 0.0, "loss_limit": 27050.0,
                 "trades_today": 0, "consecutive_losses": 0,
                 "open_count": 0, "open_positions": 0,
                 "bot_positions": []}}
    route.is_armed = lambda: True
    return route


_saved_mt5 = config.MT5_ENABLED
config.MT5_ENABLED = True
_trace_results = {
    "XAUUSD": {
        "canonical": "XAUUSD",
        "practice": bull,
        "quote": {"bid": 4049.0, "ask": 4049.02, "mid": 4049.01},
        "signal": {"decision": "WAIT", "blocking_rule": "NO_SETUP",
                   "reasons": ["disabled"],
                   "entry_strategy": {"ok": False, "name": "disabled",
                                      "reason": "disabled"}},
    },
    "BTCUSD": {
        "canonical": "BTCUSD",
        "quote": {"bid": 46871.0, "ask": 46871.0, "mid": 46871.0},
        "signal": {"decision": "WAIT", "blocking_rule": "NO_SETUP",
                   "reasons": ["disabled"],
                   "entry_strategy": entry_strategy.observe_active(
                       "BTCUSD", {})},
    },
}
with _mock.patch.object(
        _app_server, "get_scanner",
        lambda: _types.SimpleNamespace(results=_trace_results)), \
        _mock.patch("execution.mt5_autopilot.get_route",
                    lambda: _fake_route()), \
        _mock.patch("execution.selector.status",
                    lambda: {"current": "paper",
                             "backends": {"mt5": {
                                 "demo_verified": True}}}):
    _payload = _app_server._entry_trace_payload()
config.MT5_ENABLED = _saved_mt5

_src = _payload.get("active_entry_source") or {}
check("trace labels Practice Mode (gold) the active source",
      _src.get("label") == "Practice Mode (gold)"
      and _src.get("donchian_c3_enabled") is False, str(_src))
_xau_gates = _payload["symbols"]["XAUUSD"]["auto"]["gates"]
_xau_fb = (_payload["symbols"]["XAUUSD"]["auto"]
           .get("first_blocker") or {})
check("XAU confirmation gate passes (owner confirmed) and is not "
      "the blocker",
      _xau_gates[1]["name"] == "Owner confirmation of parameters"
      and _xau_gates[1]["status"] == "pass"
      and _xau_fb.get("name") != "Owner confirmation of parameters",
      str((_xau_gates[1], _xau_fb)))
_gate_names = [g["name"] for g in _xau_gates]
check("practice gates (incl. weekend) precede the route gates",
      _gate_names[:4] == ["Practice Mode enabled",
                          "Owner confirmation of parameters",
                          "Weekend rule (entries)",
                          "H1 close entry window"],
      str(_gate_names[:4]))
_btc_fb = (_payload["symbols"]["BTCUSD"]["auto"]
           .get("first_blocker") or {})
check("BTC first blocker is the disabled C3 source",
      "disabled" in str(_btc_fb.get("name"))
      and "DONCHIAN_C3_ENABLED" in str(_btc_fb.get("reason")),
      str(_btc_fb))


print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
