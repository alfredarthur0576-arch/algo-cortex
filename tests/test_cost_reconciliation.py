"""
Cost reconciliation regression (real-ticket fixture 675588711):
net = sum(profit+commission+swap+fee) signed; gross adds
spread back exactly once. Fails if sign flipped or any cost
double-counted. Fixtures only, no broker.

Run: python tests/test_cost_reconciliation.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tools.practice_checkpoint import cost_stack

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


# Real ticket 675588711 raw deals (MT5 history, 2026-12-15):
# entry: profit 0.0, commission -0.11, swap 0.0, fee 0.0
# exit:  profit 1.14, commission 0.0, swap 0.0, fee 0.0
row = {
    "symbol": "XAUUSD", "lots": 0.01, "_spread_points": 20,
    "_deal_costs": {"commission": -0.11, "swap": 0.0, "fee": 0.0,
                    "profit_sum": 1.14, "net": 1.03, "deals": 2},
    "exit": {"net": 1.14},
}
stack = cost_stack(row)
check("signed net = 1.14 + (-0.11) = 1.03 (no re-subtraction)",
      stack["net_usd"] == 1.03, str(stack))
check("stored net delta flags the old exclusion (+$0.11)",
      stack["stored_net_delta_usd"] == 0.11, str(stack))
check("gross adds spread back exactly once: 1.14 + 0.02 = 1.16",
      stack["gross_usd"] == 1.16, str(stack))
check("commission shown signed-cost magnitude, source deal_history",
      stack["commission_usd"] == 0.11
      and stack["flags"] == [], str(stack))

row_missing = {"symbol": "XAUUSD", "lots": 0.01,
               "exit": {"net": 1.14}}
stack2 = cost_stack(row_missing)
check("missing deal data flagged, net withheld (never zero)",
      stack2["net_usd"] is None
      and "deal_history_missing" in stack2["flags"]
      and stack2["gross_usd"] is None, str(stack2))


print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
