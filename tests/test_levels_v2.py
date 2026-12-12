"""
Key levels v2 (Item D): period highs/lows, round numbers,
ATR-width clustering, touch x recency scoring.

Run: python tests/test_levels_v2.py
"""

import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from analysis import levels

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


def _day(y, m, d, high, low, close=None):
    ts = int(datetime(y, m, d, tzinfo=timezone.utc).timestamp())
    return {"time": ts, "open": (high + low) / 2, "high": high,
            "low": low, "close": close or (high + low) / 2,
            "volume": 10, "spread": 1}


print("1. PREVIOUS PERIOD HIGHS/LOWS")

# Current day: Wed 2026-12-09. Prev day Tue 12-08, prev week
# (Mon 11-30..Fri 12-04), prev month November 2026.
daily = [
    _day(2026, 11, 30, 110, 90),
    _day(2026, 12, 1, 115, 95),
    _day(2026, 12, 2, 118, 96),
    _day(2026, 12, 3, 120, 99),
    _day(2026, 12, 4, 125, 105),
    _day(2026, 12, 7, 130, 110),
    _day(2026, 12, 8, 140, 120),
    _day(2026, 12, 9, 150, 135),
]
found = {l["source"]: l["price"] for l in levels.prev_period_levels(daily)}

check("prev day high/low from the last completed day",
      found.get("prev_day_high") == 140 and found.get("prev_day_low") == 120,
      str(found))
check("prev week high/low span Mon-Fri of last week",
      found.get("prev_week_high") == 125
      and found.get("prev_week_low") == 90, str(found))
check("prev month high/low span November",
      found.get("prev_month_high") == 110
      and found.get("prev_month_low") == 90, str(found))

print("\n2. ROUND NUMBERS")

gold = levels.round_levels("XAUUSD", 3731.0, atr_value=20.0)
prices = [l["price"] for l in gold]
check("gold minor rounds at 50 steps present",
      3750.0 in prices and 3700.0 in prices, str(prices))
check("gold major 3800 flagged major",
      any(l["price"] == 3800.0 and l["source"] == "round_major"
          for l in gold), str(gold))

btc = levels.round_levels("BTCUSD", 47700.0, atr_value=200.0)
btc_prices = [l["price"] for l in btc]
check("BTC minor rounds at 1000 present",
      47000.0 in btc_prices and 48000.0 in btc_prices, str(btc_prices))
check("unknown canonical yields no round levels",
      levels.round_levels("EURUSD", 1.08, 0.001) == [])

print("\n3. SCORE = TOUCHES x RECENCY")

now = datetime(2026, 12, 9, tzinfo=timezone.utc).timestamp()
recent = levels.score_clusters([{
    "price": 100.0, "touches": 3, "last_touch_time": now - 86400,
}], reference_time=now)
old = levels.score_clusters([{
    "price": 100.0, "touches": 3, "last_touch_time": now - 300 * 86400,
}], reference_time=now)
check("recent cluster scores higher than an old one",
      recent[0]["score"] > old[0]["score"],
      f"{recent[0]['score']} vs {old[0]['score']}")
check("recency factor formula 1/(1+age_days/30)",
      abs(recent[0]["score"] - 3 / (1 + 1 / 30)) < 0.01,
      str(recent[0]["score"]))

print("\n4. COMPUTE_LEVELS INTEGRATION (period + round + ATR cluster)")

setup_bars = []
base_ts = int(datetime(2026, 12, 8, tzinfo=timezone.utc).timestamp())
for i in range(60):
    close = 3700.0 + (i % 7) * 3.0
    setup_bars.append({
        "time": base_ts + i * 900, "open": close,
        "high": close + 2.0, "low": close - 2.0, "close": close,
        "volume": 10, "spread": 20,
    })

result = levels.compute_levels(
    {"M15": setup_bars, "D1": daily}, "M15",
    pip_size=0.1, reference_price=3731.0,
    canonical="XAUUSD", atr_value=20.0)

sources = {l.get("source") for l in result["all_levels"]}
check("period levels appear in the cluster output",
      any(s and "prev_day" in s for s in sources), str(sources))
check("round levels appear in the cluster output",
      any(s and s.startswith("round") for s in sources), str(sources))
check("every level carries a score",
      all("score" in l for l in result["all_levels"]))

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
