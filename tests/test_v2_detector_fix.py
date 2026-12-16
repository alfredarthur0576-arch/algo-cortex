"""
v2 detector bug-fix proofs (2026-12-16 housekeeping):
- observe_practice_v2 evaluates (no TypeError), returns bar_time
  on EVERY path, and fires a trigger on a synthetic pullback.
- Integration: detector -> evaluate_v2 -> note_v2_bar rows ->
  decision log (shadow rows + heartbeat row), the identical
  helper path the scanner uses.
- Errors: log_v2_error writes a counted decision-log row (the
  flip gate reads these; it was blind before).
- Watchdog predicate boundaries; averaging-down detection.
- Coverage dedupe: opened row wins over missed (superseded).
- Hourly lane unchanged: golden-formula fixture on
  observe_practice (stop = 1.5xATR, target = 2.0xATR).

Run: python tests/test_v2_detector_fix.py
"""

import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import practice_decision_log as pdl
from core.entry_strategy import observe_practice, observe_practice_v2
from execution import risk_guard
from execution.practice_v2 import evaluate_v2
from execution.practice_v2_manager import (
    V2State, count_v2_errors, log_v2_error, v2_shadow_status,
    watchdog_due)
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


def bars(start_time, span, count, base=3700.0, step=0.05,
         rng=10.0, last_close=None):
    out = []
    price = base
    for i in range(count):
        o = price
        c = price + step
        if last_close is not None and i == count - 1:
            c = last_close
            o = c - step
        out.append({
            "time": start_time + i * span, "open": o,
            "high": max(o, c) + rng * 0.4,
            "low": min(o, c) - rng * 0.4,
            "close": c,
        })
        price = c
    return out


# A Wednesday mid-morning anchor, minute != 0.
ANCHOR = int(datetime(2026, 12, 16, 10, 5, tzinfo=timezone.utc).timestamp())
NOW = ANCHOR + 60

m5 = bars(ANCHOR - 300 * 41, 300, 41, last_close=3710.5)
m15 = bars(ANCHOR - 900 * 61, 900, 61, rng=10.0)
h1 = bars(ANCHOR - 3600 * 41, 3600, 41, rng=17.0)
candles = {"M5": m5, "M15": m15, "H1": h1}
atr_m15 = [x for x in atr_fn(m15, 14) if x][-1]

# ---- 1. Detector evaluates; bar_time on every path ------------------

block_none = observe_practice_v2(
    candles, quote={"mid": 3710.5}, key_levels={},
    h1_trend="UPTREND", now=NOW)
check("no-trigger path returns (no TypeError) with bar_time",
      block_none.get("bar_time") is not None
      and block_none.get("stage") == "trigger",
      str(block_none)[:300])

block_short = observe_practice_v2(
    {"M5": m5[:1]}, quote={}, key_levels={}, now=NOW)
check("insufficient-bars path returns with bar_time key present",
      "bar_time" in block_short
      and block_short.get("bar_time") == m5[0]["time"],
      str(block_short)[:300])

# ---- 2. Trigger fixture: pullback to scored level -------------------

support_price = 3710.5 - 0.10 * atr_m15
block = observe_practice_v2(
    candles, quote={"mid": 3710.5},
    key_levels={"support": {"price": support_price, "score": 5.0},
                "resistance": {"price": 3760.0, "score": 5.0}},
    h1_trend="UPTREND", now=NOW)
check("pullback trigger fires with bar_time + direction",
      block.get("ok") is True
      and block.get("trigger") == "pullback_to_level"
      and block.get("direction") == "BUY"
      and block.get("bar_time") == m5[-1]["time"],
      str(block)[:400])

# ---- 3. evaluate_v2 eligibility (regime neutralised fixture) --------

block_eval = dict(block)
block_eval["regime"] = {"dead": False, "spike": False,
                        "atr_pct": 50.0, "squeeze_pct": 50.0}
analysis = {
    "practice_v2": block_eval,
    "view": {"confluence": {"score": 6}},
    "quote": {"mid": 3710.5},
    "timeframes": {"M15": {"candles": m15}},
}
verdict = evaluate_v2(analysis, [], [], now=NOW)
check("evaluate_v2: grade B+ pullback is eligible",
      verdict.get("eligible") is True and verdict.get("stage") == "ready",
      str(verdict)[:300])

# ---- 4. Integration: note_v2_bar rows -> decision log ---------------

state = V2State()
all_rows = []
_day10 = (ANCHOR - (ANCHOR % 86400)) + 36000  # 10:00Z today
bar_times = [_day10 + 300 * i for i in range(12)]
for bt in bar_times:
    blk = dict(block_eval)
    blk["bar_time"] = bt
    rows = state.note_v2_bar(blk, verdict, bt, route_armed=True)
    for r in rows:
        pdl.append_decision(r)
        all_rows.append(r)
logged = [r for r in pdl.read_decisions(limit=500)
          if str(r.get("lane") or "").startswith("practice_v2")]
shadow_rows = [r for r in logged
               if r.get("lane") == "practice_v2_shadow"]
heartbeat_rows = [r for r in logged
                  if r.get("lane") == "practice_v2_heartbeat"]
check("12 evaluated bars -> 12 shadow rows in the log",
      len(shadow_rows) == 12, str(len(shadow_rows)))
check("heartbeat aggregate row written (12th evaluation)",
      len(heartbeat_rows) == 1
      and heartbeat_rows[0].get("decision") == "heartbeat",
      str(heartbeat_rows)[:200])
check("state tracks last evaluated bar + today count",
      state.last_eval_bar == bar_times[-1] and state.evals_today == 12,
      str((state.last_eval_bar, state.evals_today)))

status = v2_shadow_status(logged, now=NOW)
check("status: last bar/today/unique read back from the log",
      status["last_evaluated_bar"] == bar_times[-1]
      and status["bars_evaluated_today"] == 12
      and status["unique_signals"] == 12,
      str(status))

# ---- 5. Errors are logged + counted (gate no longer blind) ----------

log_v2_error(state, "test injected failure", ValueError("boom"))
logged2 = pdl.read_decisions(limit=500)
check("injected error lands in the decision log, counted",
      count_v2_errors(logged2) == 1 and len(state.errors) == 1,
      str(count_v2_errors(logged2)))
check("flip-gate zero-errors condition now sees the error",
      count_v2_errors(logged2, since_ts=0) != 0)

# ---- 6. Watchdog predicate ------------------------------------------

check("watchdog: >2h silent + open + armed + connected -> due",
      watchdog_due(NOW - 7201, now=NOW, market_open=True,
                   armed=True, connected=True) is True)
check("watchdog: <2h silent -> not due",
      watchdog_due(NOW - 7199, now=NOW, market_open=True,
                   armed=True, connected=True) is False)
check("watchdog: market closed -> not due",
      watchdog_due(NOW - 99999, now=NOW, market_open=False,
                   armed=True, connected=True) is False)
check("watchdog: disarmed/unconnected -> not due",
      watchdog_due(NOW - 99999, now=NOW, market_open=True,
                   armed=False, connected=True) is False
      and watchdog_due(NOW - 99999, now=NOW, market_open=True,
                       armed=True, connected=False) is False)

# ---- 7. Averaging-down detection ------------------------------------

prev = {101: {"symbol": "XAUUSDz", "direction": "BUY"}}
positions = [
    {"ticket": 101, "symbol": "XAUUSDz", "type": 0, "magic": 20260001,
     "volume": 0.01, "price_open": 3700.0, "price_current": 3690.0,
     "sl": 3680.0, "tp": 3730.0, "profit": -10.0},
    {"ticket": 102, "symbol": "XAUUSDz", "type": 0, "magic": 0,
     "volume": 0.01, "price_open": 3691.0, "price_current": 3690.0,
     "sl": 3671.0, "tp": 3721.0, "profit": -1.0},
]
flags = risk_guard.detect_averaging_down(prev, positions)
check("add-to-loser flagged with combined risk $40.00",
      len(flags) == 1 and flags[0]["new_ticket"] == 102
      and abs(flags[0]["combined_risk_usd"] - 40.0) < 1e-9
      and flags[0]["emergency_stop_attached"] is True, str(flags))
positions_win = [dict(positions[0], profit=5.0), positions[1]]
check("add while existing is winning -> no flag",
      risk_guard.detect_averaging_down(prev, positions_win) == [])
positions_sell = [positions[0], dict(positions[1], type=1, ticket=103)]
check("opposite-direction new ticket -> no flag",
      risk_guard.detect_averaging_down(prev, positions_sell) == [])

# ---- 8. Coverage dedupe: opened wins, missed superseded ------------

day_start = NOW - (NOW % 86400)
rows = [
    {"bar_time": day_start, "decision": "opened", "stage": "ready",
     "reason": "Opened BUY ticket 999", "ts": day_start + 3660},
    {"bar_time": day_start, "decision": "missed",
     "stage": "infrastructure", "reason": "snapshot unavailable",
     "ts": day_start + 3700},
]
cov = pdl.coverage_today(now=day_start + 7200, rows=rows)
check("coverage counts the bar once, as opened; missed superseded",
      cov["covered"] == 1 and cov["decisions"][0]["decision"] == "opened"
      and len(cov["superseded"]) == 1
      and cov["superseded"][0]["decision"] == "missed",
      str(cov)[:400])

# ---- 9. Hourly lane unchanged (golden formula fixture) --------------

h1_span = 3600
close_time = ANCHOR - (ANCHOR % 3600)  # last hour boundary <= anchor
hourly_bars = bars(close_time - 3600 * 61, 3600, 61,
                   last_close=3710.0)
h_now = close_time + 30  # 30s after H1 close: inside 300s window
exp_atr = [x for x in atr_fn(hourly_bars, 14) if x][-1]
hblock = observe_practice(
    {"H1": hourly_bars}, quote={"mid": 3710.0},
    overall_bias="BULLISH", view_bias="bullish", now=h_now)
check("hourly detector fixture: BUY, stop 1.5xATR / target 2.0xATR",
      hblock.get("ok") is True and hblock.get("direction") == "BUY"
      and abs(hblock.get("stop_loss", 0)
              - (3710.0 - 1.5 * exp_atr)) < 1e-9
      and abs(hblock.get("take_profit", 0)
              - (3710.0 + 2.0 * exp_atr)) < 1e-9,
      str(hblock)[:400])

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
