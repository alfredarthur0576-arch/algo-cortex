"""
Exit-transparency proofs: exit-plan lines, plain-words exit
summaries, bucket averages. Display only.

Run: python tests/test_exit_transparency.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import server as app_server
from tools.practice_checkpoint import build_report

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


ledger = [
    {"ticket": 1, "strategy_version": "practice"},
    {"ticket": 2, "strategy_version": "practice_v2"},
    {"ticket": 3, "strategy_version": "plumbing_test"},
]
p_hourly = app_server._exit_plan_for({"ticket": 1}, ledger)
check("hourly exit plan names giveback rule + backstop",
      "30% giveback from peak" in p_hourly
      and "hard close at $8" in p_hourly
      and "backstop" in p_hourly, p_hourly)
p_v2 = app_server._exit_plan_for({"ticket": 2}, ledger)
check("v2 exit plan names scale-out + chandelier + backstop",
      "scale out" in p_v2 and "chandelier" in p_v2
      and "backstop" in p_v2, p_v2)

row = {
    "tag": "practice", "status": "closed", "ticket": 675588711,
    "direction": "SELL", "entry_price": 3703.73, "stop": 3729.052,
    "target": 3669.343,
    "exit": {"price": 3702.585, "net": 1.14,
             "reason": "expert close (MiG)"},
}
summary = app_server._exit_summary_for(
    row,
    audit_reason="SINGLE EXIT (single trailing giveback): "
                 "net $1.35, peak $2.14 on XAUUSDZ",
    peak_usd=2.14)
check("675588711 summary: peak, giveback (designed), exec slippage split",
      "single trailing giveback" in summary
      and "peak +$2.14" in summary
      and "giveback from peak $0.64 (designed rule)" in summary
      and "execution slippage vs trigger $0.36" in summary
      and "negative = favourable" in summary, summary)
check("summary says MiG vs broker explicitly",
      "closed by MiG" in summary, summary)

row_enriched = dict(row)
row_enriched["_audit_reason"] = (
    "SINGLE EXIT (single trailing giveback): net $1.35, "
    "peak $2.14 on XAUUSDZ")
rows = [row_enriched, {
    "tag": "practice", "status": "closed", "ticket": 9,
    "direction": "BUY", "entry_price": 4000.0, "stop": 3980.0,
    "target": 4040.0,
    "exit": {"price": 3980.0, "net": -20.0,
             "reason": "broker stop loss"},
}]
report = build_report(rows, [], m1_bars=[])
check("bucket averages computed per exit bucket (deal-derived nets)",
      report["bucket_avg_usd"].get("single giveback") == 1.03
      and report["bucket_avg_usd"].get("broker SL") == -20.0,
      str(report["bucket_avg_usd"]))


print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
