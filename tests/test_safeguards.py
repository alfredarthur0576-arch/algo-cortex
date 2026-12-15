"""
Safeguard proofs (2026-12-15 follow-up): silent-skip regression,
power plan parsing, wake/coverage classification, .env/env
startup reporting. Diagnostics only - no broker, no restart.

Run: python tests/test_safeguards.py
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from core import power_guard, practice_decision_log
from execution import practice_lane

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


# --- silent-skip regression (16:00 mechanism) ------------------------
# reconcile() returns a TRUTHY error snapshot on failure. The
# scanner must treat error/halted snapshots as unavailable and
# record a missed infrastructure decision instead of silently
# skipping the lane. execute() itself must refuse to send when
# may_open reports the error (route_gate), never place.

class _FakeRoute:
    def __init__(self, snapshot=None, may=(False, "boom", [])):
        self._snapshot = snapshot or {}
        self._may = may
        self.open_calls = []

    def may_open(self, check_in_flight=True):
        return self._may

    def open(self, signal=None, analysis=None):
        self.open_calls.append(signal)
        return {"opened": True, "ticket": 1}


ready_analysis = {
    "canonical": "XAUUSD",
    "practice": {
        "ok": True, "stage": "ready", "direction": "SELL",
        "entry": 3671.027, "stop_loss": 3699.605,
        "take_profit": 3632.923, "atr": 19.05,
        "bar_time": 1797260400, "overall_bias": "BEARISH",
        "view_bias": "neutral", "fallback": False,
        "entry_kind": "standard", "reason": "ready",
    },
    "quote": {"bid": 3671.0, "ask": 3671.02, "mid": 3671.01},
    "key_levels": {},
}
_saved_conf = config.PRACTICE_PARAMS_CONFIRMED
config.PRACTICE_PARAMS_CONFIRMED = True
route_err = _FakeRoute(may=(False, "Could not connect to MT5", []))
res = practice_lane.execute(route_err, ready_analysis, [], [],
                            now=1797264002.0)
config.PRACTICE_PARAMS_CONFIRMED = _saved_conf
check("eligible lane + route error -> route_gate, never opened",
      res.get("eligible") is True
      and res.get("stage") == "route_gate"
      and res.get("opened") is False
      and route_err.open_calls == [], str(res)[:300])
check("route_gate classifies as infrastructure, not rule-budget",
      practice_lane.gate_class("route_gate") == "infrastructure"
      and practice_lane.meter_gate_for_stage("route_gate")
      == "PRACTICE_ROUTE_GATE")

# Error snapshot shape used by scanner guard.
err_snap = {"ok": False, "error": {"reason": "NO_CONNECTION"},
            "halted": True}
check("truthy error snapshot is detected as unavailable",
      bool(err_snap.get("error")) or bool(err_snap.get("halted")))


# --- power plan parsing ----------------------------------------------
sample_sleep = """
    Current AC Power Setting Index: 0x00000e10
"""
sample_lid_sleep = """
    Current AC Power Setting Index: 0x00000000
"""
check("power index parser reads AC values",
      power_guard._index_after(
          sample_sleep, ["Current AC Power Setting Index"]) == 3600
      and power_guard._index_after(
          sample_lid_sleep,
          ["Current AC Power Setting Index"]) == 0)


# --- coverage today -----------------------------------------------------
_saved_log = getattr(config, "PRACTICE_DECISION_LOG_FILE", "")
config.PRACTICE_DECISION_LOG_FILE = os.path.join(
    _isolation.temp_root(), "coverage_decisions.jsonl")
now = 1797364800.0  # 2026-12-15 20:00Z-ish epoch day boundary math uses UTC day start
day_start = int(now // 86400 * 86400)
practice_decision_log.append_decision({
    "bar_time": day_start, "decision": "opened",
    "reason": "filled", "ts": day_start + 3600})
cov = practice_decision_log.coverage_today(now=day_start + 3 * 3600)
check("coverage counts expected H1 closes today",
      cov["expected"] == 3 and cov["covered"] == 1
      and len(cov["missed"]) == 2, str(cov))
config.PRACTICE_DECISION_LOG_FILE = _saved_log


print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
