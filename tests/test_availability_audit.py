"""
Availability-audit proofs (2026-12-15): gate classification,
uptime pairing, decision log, label/tag fireproofing.

Run: python tests/test_availability_audit.py
"""

import datetime
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from core import practice_decision_log, reluctance, uptime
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


check("lane gate_class: route_gate is infrastructure",
      practice_lane.gate_class("route_gate") == "infrastructure")
check("lane gate_class: kill_switch is infrastructure",
      practice_lane.gate_class("kill_switch") == "infrastructure")
check("lane gate_class: hour_cap is rule",
      practice_lane.gate_class("hour_cap") == "rule")
check("lane gate_class: bias is rule",
      practice_lane.gate_class("bias") == "rule")
check("meter gate_class agrees",
      reluctance.gate_class("PRACTICE_ROUTE_GATE") == "infrastructure"
      and reluctance.gate_class("PRACTICE_HOUR_CAP") == "rule"
      and reluctance.gate_class("PRACTICE_SPREAD") == "rule")

meter = reluctance.ReluctanceMeter(
    path=os.path.join(_isolation.temp_root(), "reluctance_audit.json"))
for _ in range(10):
    meter.record_signal(day="2026-12-15")
meter.record_blocked("PRACTICE_ROUTE_GATE", "down", day="2026-12-15")
meter.record_blocked("PRACTICE_HOUR_CAP", "cap", day="2026-12-15")
snap = meter.snapshot(day="2026-12-15")
check("infra blocks excluded from rule % and 5% flag",
      snap["rule_blocked_total"] == 1
      and snap["infrastructure_blocked_total"] == 1
      and snap["rule_blocked_pct_of_signals"] == 10.0
      and all(f["gate"] != "PRACTICE_ROUTE_GATE"
              for f in snap["flagged_over_threshold"]),
      str(snap))

rows = [
    {"ts": 1000.0, "kind": "mt5_sync", "event": "start"},
    {"ts": 4600.0, "kind": "mt5_sync", "event": "end",
     "duration_s": 3600.0},
    {"ts": 2000.0, "kind": "mig_scanner", "event": "start"},
]
_epoch_day = datetime.date(1970, 1, 1)
report = uptime.uptime_report(
    rows, days=1, now=86400.0, today=_epoch_day)
r0 = [r for r in report if r["date"] == "1970-01-01"]
check("uptime pairs start/end and open incidents",
      bool(r0) and r0[0]["mt5_sync"]["down_seconds"] == 3600.0
      and r0[0]["mig_scanner"]["down_seconds"] > 80000.0,
      str(report))

_saved_log = getattr(config, "PRACTICE_DECISION_LOG_FILE", "")
config.PRACTICE_DECISION_LOG_FILE = os.path.join(
    _isolation.temp_root(), "decisions_test.jsonl")
ok = practice_decision_log.append_decision({
    "bar_time": 111, "decision": "missed",
    "stage": "infrastructure", "reason": "mt5 down"})
read_back = practice_decision_log.read_decisions()
check("decision log appends and reads back",
      ok is True and len(read_back) == 1
      and read_back[0]["decision"] == "missed", str(read_back))
config.PRACTICE_DECISION_LOG_FILE = _saved_log

# Tag fireproofing: every practice signal path stamps practice.
signal = practice_lane.build_signal(
    {"key_levels": {}}, {
        "direction": "BUY", "entry": 4000.0, "stop_loss": 3980.0,
        "take_profit": 4040.0, "atr": 10.0, "bar_time": 123})
check("practice signal can never carry the C3 tag",
      signal.get("strategy_version") == "practice"
      and signal.get("strategy_version")
      != config.STRATEGY_VERSION_TAG
      and signal.get("strategy_version")
      != "c3_donchian_goldbtc_fwd1", str(signal.get("strategy_version")))
check("practice tag config is distinct from frozen tag",
      config.PRACTICE_TAG == "practice"
      and config.PRACTICE_TAG != config.STRATEGY_VERSION_TAG)

# Source scan: no practice-lane file may stamp the frozen tag.
hits = []
for rel in ("execution/practice_lane.py",
            "execution/practice_manager.py", "scanner.py"):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        text = fh.read()
    for line in text.splitlines():
        if "c3_donchian_goldbtc_fwd1" in line:
            hits.append((rel, line.strip()[:120]))
check("no source path stamps the frozen C3 tag on practice",
      hits == [], str(hits))


print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
