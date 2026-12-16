"""
Net-after-costs reporting proofs: signed slippage convention
(trigger - actual), favourable fills never labelled costs,
MiG wording. Reporting only.

Run: python tests/test_net_reporting.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from mig.chat import respond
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


def _row(ticket, net, trig_net, delay=1.0):
    return {
        "_audit_reason": (
            "SINGLE EXIT (single trailing giveback): net $%.2f, "
            "peak $3.00" % trig_net),
        "tag": "practice", "status": "closed", "ticket": ticket,
        "direction": "SELL", "symbol": "XAUUSD", "lots": 0.01,
        "entry_price": 4000.0, "stop": 4020.0, "target": 3960.0,
        "entry_time": 1000.0,
        "exit": {"price": 4000.0, "time": 1100.0, "net": net,
                 "reason": "expert close (MiG)"},
        "_audit_events": [
            {"event": "close_attempt", "at": 1000.0,
             "reason": "SINGLE EXIT (single trailing giveback): "
                       "net $%.2f, peak $3.00" % trig_net},
            {"event": "route_close_any", "at": 1000.0 + delay,
             "ok": True},
        ],
    }


rows = [_row(1, 1.55, 1.45),   # favourable: signed -0.10
        _row(2, 1.14, 1.35)]   # cost: signed +0.21
report = build_report(rows, [], m1_bars=[])
bs = (report.get("bucket_slippage") or {}).get("single giveback") or {}
check("signed slippage keeps sign (favourable stays negative)",
      bs.get("signed_total_usd") == 0.11
      and bs.get("favourable_fills") == 1
      and bs.get("unfavourable_fills") == 1, str(bs))
check("absolute slippage reported separately, never as cost",
      bs.get("avg_abs_slippage_usd") == 0.155
      and bs.get("signed_avg_usd") == 0.055, str(bs))
check("convention string states trigger-actual sign rule",
      "trigger_net - actual_net" in str(bs.get("convention")), str(bs))

status = {
    "engine_up": True,
    "report": {"since": "UTC midnight", "closed": 4, "wins": 4,
               "losses": 0, "net": 12.5, "best": 8.0, "worst": 1.0,
               "open": 0, "floating": 0.0, "balance": 100.0,
               "equity": 100.0, "passes": 10, "opened": 4},
    "decisions": {"XAUUSD": {}},
}
reply = respond("report", status)
check("MiG report says net after costs + tiny-sample caution",
      "after spread, commission, swap and slippage" in reply["say"]
      and "tiny sample" in reply["say"], reply["say"][:300])


print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
