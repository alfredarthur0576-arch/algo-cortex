"""
Statistics + cost-stack proofs (2026-12-16 addendum):
paired variants, Holm, power from measured sigma, gross
derivation flags, duplicates. Fixtures only.

Run: python tests/test_v2_statistics.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import practice_decision_log
from tools.practice_checkpoint import (
    cost_stack, holm_adjust, paired_variant_stats, power_weeks)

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


rows = []
for i in range(40):
    rows.append({"day": "2026-12-%02d" % (1 + i % 10),
                 "r_a": 0.30, "r_b": 0.20})
stats = paired_variant_stats(rows)
check("paired mean diff + CI computed from data",
      stats["mean_diff_r"] == 0.1
      and stats["ci95_day_cluster"][0] <= 0.1
      <= stats["ci95_day_cluster"][1], str(stats))
check("sigma measured (zero when diffs constant)",
      stats["sigma_diff_r"] == 0.0, str(stats))
check("holm adjusts family conservatively",
      holm_adjust({"a": 0.01, "b": 0.04})
      == {"a": 0.02, "b": 0.04}, str(holm_adjust({"a": 0.01, "b": 0.04})))
check("power weeks helper",
      power_weeks(100, 5) == 4.0)

row = {
    "symbol": "XAUUSD", "lots": 0.01, "_spread_points": 20,
    "_deal_costs": {"commission": -0.11, "swap": 0.0, "fee": 0.0,
                    "profit_sum": 2.5, "net": 2.39, "deals": 2},
    "exit": {"net": 2.5},
}
stack = cost_stack(row)
check("gross = profit_sum + spread once (commission already in net)",
      stack["gross_usd"] == round(2.5 + 0.02, 2)
      and stack["net_usd"] == 2.39
      and stack["spread_est_usd"] == 0.02, str(stack))
row_missing = {"symbol": "XAUUSD", "lots": 0.01, "exit": {"net": 1.0}}
stack2 = cost_stack(row_missing)
check("missing spread flagged, gross withheld (never zero-filled)",
      stack2["gross_usd"] is None
      and "spread_missing" in stack2["flags"], str(stack2))

dups = practice_decision_log.find_duplicates([
    {"signal_id": "s1", "ticket": 1, "bar_time": 10, "ts": 1},
    {"signal_id": "s1", "ticket": 1, "bar_time": 10, "ts": 2},
])
check("duplicate records detected", len(dups) == 1, str(dups))


print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
