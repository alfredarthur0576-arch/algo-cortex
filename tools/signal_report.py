"""Report every signal the paper session has evaluated, gate by gate.

Read-only. Reads logs/paper_session_events.jsonl and renders the full
decision trace for each pass so the gate order and the blocking rule
are visible rather than inferred.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVENTS = ROOT / "logs" / "paper_session_events.jsonl"
TRADES = ROOT / "logs" / "paper_session_trades.jsonl"

limit = int(sys.argv[1]) if len(sys.argv) > 1 else 10

rows = []
if EVENTS.exists():
    for line in EVENTS.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass

rows = rows[-limit:]
print("  passes in log: %d   showing: %d" % (len(rows), len(rows)))

ATR = re.compile(r"is ([-\d.]+) ATR from (support|resistance) at ([-\d.]+)")

for r in rows:
    trace = r.get("gate_trace") or {}
    at = (r.get("at") or "")[11:19]
    bid, ask = r.get("bid"), r.get("ask")
    mid = (bid + ask) / 2 if bid and ask else None

    print()
    print("  --- pass %s  %s UTC ---" % (r.get("pass"), at))
    print("    price    bid %s  ask %s  mid %s  spread %s pts"
          % (bid, ask, ("%.3f" % mid) if mid else "-", r.get("spread_points")))

    direction = r.get("bias")
    print("    bias     %s   regime %s   structure %s"
          % (direction, r.get("regime"), r.get("structure_trend")))

    print()
    print("    GATES")
    print("      1 direction        %s  (%s)"
          % ("PASS" if trace.get("passed_direction") else "BLOCK",
             direction))

    thr = trace.get("threshold")
    print("      2 score            %s  score=%s threshold=%s gate_active=%s"
          % ("PASS" if trace.get("passed_score") else "BLOCK",
             r.get("score"), thr, trace.get("score_gate_active")))

    filters = trace.get("filters") or {}
    checks = filters.get("checks") or []
    names = ", ".join("%s=%s" % (c.get("name"), "ok" if c.get("pass") else "NO")
                      for c in checks)
    print("      3 session filters  %s  %s"
          % ("PASS" if filters.get("pass") else "BLOCK", names))

    print("      4 quote            %s"
          % ("PASS" if r.get("market_open") else "BLOCK"))
    print("      5/6 plan + location evaluated only if the above passed")

    print()
    print("    VERDICT  %s   blocking_rule=%s"
          % (r.get("decision"), r.get("blocking_rule") or "-"))

    reason = r.get("reason")
    if reason:
        m = ATR.search(reason)
        if m:
            print("    ATR distance from nearest %s: %s ATR  (level %s)"
                  % (m.group(2), m.group(1), m.group(3)))
        print("    reason: %s" % reason)

    note = r.get("into_trend_note")
    if note:
        print("    MONITOR (not blocking): would_block_into_trend=%s"
              % r.get("would_block_into_trend"))
        print("      %s" % note)

print()
if TRADES.exists():
    trades = [l for l in TRADES.read_text(encoding="utf-8").splitlines() if l.strip()]
    print("  paper trades opened: %d" % len(trades))
    for t in trades:
        print("   ", t[:300])
else:
    print("  paper trades opened: 0  (no trades file yet)")