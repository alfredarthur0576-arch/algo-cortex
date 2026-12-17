"""
Exit-geometry shadow logging proofs (Part C): the record for a
new hourly fill carries X0-X4 initial SL/TP exactly as
preregistered in docs/EXIT_GEOMETRY_PLAN.md. Logging only.

Run: python tests/test_exit_geometry_shadow.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from execution.practice_lane import exit_geometry_shadow_record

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


rec = exit_geometry_shadow_record(
    12345, {"direction": "SELL", "entry": 3700.0, "atr": 20.0})
v = rec["variants"]
check("X0/X1/X2 stop 1.5xATR above entry, target 2.0x below (SELL)",
      v["X0"]["stop"] == 3730.0 and v["X0"]["target"] == 3660.0
      and v["X1"] == v["X0"]
      and v["X2"]["stop"] == 3730.0 and v["X2"]["time_stop_h"] == 3,
      str(v))
check("X3 stop 1.0xATR, X4 target 4.5xATR (3R), BE 0.5R",
      v["X3"]["stop"] == 3720.0 and v["X3"]["target"] == 3660.0
      and v["X4"]["target"] == 3610.0 and v["X4"]["be_at_r"] == 0.5,
      str(v))
check("record identity fields",
      rec["ticket"] == 12345 and rec["direction"] == "SELL"
      and rec["atr_h1"] == 20.0)

rec_buy = exit_geometry_shadow_record(
    999, {"direction": "BUY", "entry": 3700.0, "atr": 10.0})
check("X5 disaster stop/TP match X0 with invalidation flagged",
      v["X5"]["stop"] == v["X0"]["stop"]
      and v["X5"]["target"] == v["X0"]["target"]
      and "invalidation" in v["X5"], str(v.get("X5")))

check("BUY mirror: stop below, target above",
      rec_buy["variants"]["X0"]["stop"] == 3685.0
      and rec_buy["variants"]["X0"]["target"] == 3720.0
      and rec_buy["variants"]["X4"]["target"] == 3745.0,
      str(rec_buy))

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
