"""
Shared practice caps across lanes: both lanes together can
never exceed max open / daily / risk / loss envelope.

Run: python tests/test_shared_caps.py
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
from execution import practice_lane, practice_shared, practice_v2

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


NOW = int(time.time() // 3600 * 3600) + 120
opened = [
    {"ticket": 1, "strategy_version": "practice",
     "opened_at": NOW - 100},
    {"ticket": 2, "strategy_version": "practice_v2",
     "opened_at": NOW - 200},
    {"ticket": 3, "strategy_version": "practice",
     "opened_at": NOW - 300},
]
positions = [
    {"ticket": 1, "price_open": 4000.0, "sl": 4015.0,
     "volume": 0.01},
    {"ticket": 2, "price_open": 4000.0, "sl": 4015.0,
     "volume": 0.01},
    {"ticket": 3, "price_open": 4000.0, "sl": 4015.0,
     "volume": 0.01},
]
ok, why, counts = practice_shared.shared_caps(
    opened, positions, realised_today=0.0, now=NOW)
check("3 open across lanes hits shared max-open",
      ok is False and counts["open"] == 3 and "3 open" in why,
      str((ok, why, counts)))

# Hourly lane must refuse via shared cap even though its own
# hour/daily counts look fine.
analysis_h = {
    "canonical": "XAUUSD",
    "practice": {"ok": True, "stage": "ready",
                 "direction": "SELL", "entry": 4000.0,
                 "stop_loss": 4015.0, "take_profit": 3970.0,
                 "atr": 10.0, "bar_time": NOW - 120,
                 "reason": "ready"},
    "quote": {"bid": 3999.9, "ask": 4000.1, "mid": 4000.0},
}
saved_conf = config.PRACTICE_PARAMS_CONFIRMED
config.PRACTICE_PARAMS_CONFIRMED = True
res_h = practice_lane.evaluate(analysis_h, opened, positions,
                               now=NOW)
config.PRACTICE_PARAMS_CONFIRMED = saved_conf
check("hourly lane blocked by shared cap",
      res_h.get("eligible") is False
      and res_h.get("stage") == "shared_cap", str(res_h)[:300])

analysis_v2 = {
    "canonical": "XAUUSD",
    "practice_v2": {"ok": True, "stage": "ready",
                    "direction": "SELL", "entry": 4000.0,
                    "atr_m15": 10.0, "atr_h1": 20.0,
                    "bar_time": NOW - 120,
                    "regime": {"dead": False, "spike": False},
                    "reason": "trigger"},
    "view": {"confluence": {"score": 6}},
    "quote": {"bid": 3999.9, "ask": 4000.1, "mid": 4000.0},
}
res_v = practice_v2.evaluate_v2(analysis_v2, opened, positions,
                                now=NOW)
check("v2 lane blocked by shared cap at the same envelope",
      res_v.get("eligible") is False
      and res_v.get("stage") == "shared_cap", str(res_v)[:300])

# Risk cap: three wide-stop positions exceed 2% of $2,000 ($40).
wide = [dict(p, sl=4100.0) for p in positions]
ok_r, why_r, counts_r = practice_shared.shared_caps(
    opened[:1], wide[:1], realised_today=0.0, now=NOW)
# single wide: risk = 100*100*0.01 = $100 > $40 cap
check("open-risk cap breaches at >2% of $2,000 virtual",
      ok_r is False and "risk cap" in why_r, str((ok_r, why_r, counts_r)))

# Daily shared trade cap (17 since amendment 2026-12-17).
_day_start = NOW - (NOW % 86400)
many16 = [{"ticket": 100 + i, "strategy_version": "practice",
           "opened_at": _day_start + 1000 + i} for i in range(16)]
ok_16, why_16, counts_16 = practice_shared.shared_caps(
    many16, [], realised_today=0.0, now=NOW)
check("16 combined trades today still allowed under cap 17",
      ok_16 is True and counts_16["today"] == 16
      and counts_16["max_daily"] == 17, str((why_16, counts_16)))
many = [{"ticket": 200 + i, "strategy_version": "practice",
         "opened_at": _day_start + 1000 + i} for i in range(17)]
ok_d, why_d, counts_d = practice_shared.shared_caps(
    many, [], realised_today=0.0, now=NOW)
check("shared daily cap blocks at 17 combined trades",
      ok_d is False and counts_d["today"] == 17, str((why_d, counts_d)))
# Interaction: -$25 daily loss stop still binds below the count cap.
ok_l, why_l, _c = practice_shared.shared_caps(
    many16, [], realised_today=-30.0, now=NOW)
check("-$25 daily loss stop still binds at 16 trades (below cap)",
      ok_l is False and "daily loss cap" in why_l, str((ok_l, why_l)))


print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
