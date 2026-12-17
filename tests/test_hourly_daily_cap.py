"""
Hourly own daily cap 10 -> 17 (amendment 2026-12-17): boundaries,
shared-cap interaction, -$25 loss stop precedence, and hourly
decision invariance on identical inputs below the cap.

Run: python tests/test_hourly_daily_cap.py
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
from execution import practice_lane, practice_shared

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


NOW = int(time.time() // 86400 * 86400) + 20 * 3600 + 120  # 20:02 UTC today


def opened_today(n, tag="practice", base=5000):
    # One entry per clock hour earlier today (none this hour), so
    # the 1-per-hour stage never binds and only the daily stage is
    # exercised.
    return [{"ticket": base + i, "strategy_version": tag,
             "opened_at": NOW - 3600 * (i + 1) + 60} for i in range(n)]


def ready_analysis():
    return {
        "canonical": "XAUUSD",
        "practice": {"ok": True, "stage": "ready", "direction": "SELL",
                     "entry": 4000.0, "stop_loss": 4015.0,
                     "take_profit": 3970.0, "atr": 10.0,
                     "bar_time": NOW - 120, "reason": "ready"},
        "quote": {"bid": 3999.9, "ask": 4000.1, "mid": 4000.0},
    }


saved = config.PRACTICE_PARAMS_CONFIRMED
config.PRACTICE_PARAMS_CONFIRMED = True
try:
    check("config hourly own cap is 17",
          int(config.PRACTICE_MAX_DAILY_TRADES) == 17)
    res16 = practice_lane.evaluate(ready_analysis(), opened_today(16), [],
                                   now=NOW)
    check("16 hourly trades today: daily_cap does NOT bind",
          res16.get("stage") != "daily_cap", str(res16)[:240])
    # Isolate the hourly OWN cap: raise shared cap out of the way
    # (shared stage runs first at equal counts).
    _saved_shared = config.PRACTICE_SHARED_MAX_DAILY_TRADES
    config.PRACTICE_SHARED_MAX_DAILY_TRADES = 25
    try:
        res17 = practice_lane.evaluate(ready_analysis(), opened_today(17), [],
                                       now=NOW)
    finally:
        config.PRACTICE_SHARED_MAX_DAILY_TRADES = _saved_shared
    check("17 hourly trades today: hourly daily_cap binds",
          res17.get("stage") == "daily_cap", str(res17)[:240])
    # Shared interaction: 10 hourly + 7 v2 = 17 combined -> shared_cap
    # (shared stage runs before hourly own daily stage).
    mixed = opened_today(10, "practice", 6000) + \
        opened_today(7, "practice_v2", 7000)
    res_mix = practice_lane.evaluate(ready_analysis(), mixed, [], now=NOW)
    check("10 hourly + 7 v2 = 17 combined hits shared cap first",
          res_mix.get("stage") == "shared_cap", str(res_mix)[:240])
    # Below every cap: identical decision to the pre-change fixture
    # (3 opened -> ready, SELL plan from the same analysis).
    res3 = practice_lane.evaluate(ready_analysis(), opened_today(3), [],
                                  now=NOW)
    check("below-cap fixture unchanged: eligible/ready",
          res3.get("eligible") is True and res3.get("stage") == "ready",
          str(res3)[:240])
finally:
    config.PRACTICE_PARAMS_CONFIRMED = saved

# -$25 shared daily loss stop binds regardless of count (16 trades).
ok_l, why_l, _ = practice_shared.shared_caps(
    opened_today(16), [], realised_today=-30.0, now=NOW)
check("-$25 loss stop binds at 16 trades (below both caps)",
      ok_l is False and "daily loss cap" in why_l, str(why_l))
ok_l17, why_l17, _ = practice_shared.shared_caps(
    opened_today(17), [], realised_today=-30.0, now=NOW)
check("at 17 trades the count cap refuses (loss stop also present)",
      ok_l17 is False and "trades today" in why_l17, str(why_l17))

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
