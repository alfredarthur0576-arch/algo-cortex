"""
Amendment (4) evidence-diversity gate proofs (2026-12-16):
>=10 distinct trading days, >=3 sessions (Asia/London/NY),
no single day >25% of resolved. Pure helper + session mapping.

Run: python tests/test_v2_diversity_gate.py
"""

import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from execution.practice_v2_manager import diversity_ok, session_of_bar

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


def outcomes(spec):
    """spec: [(day, session, n), ...] expanded."""
    out = []
    for day, sess, n in spec:
        out.extend({"day": day, "session": sess} for _ in range(n))
    return out


ok, stats = diversity_ok(outcomes([
    ("2026-12-16", "asia", 2), ("2026-12-17", "london", 2),
    ("2026-12-18", "newyork", 2), ("2026-12-19", "asia", 2),
    ("2026-12-20", "london", 2), ("2026-12-21", "newyork", 2),
    ("2026-12-22", "asia", 2), ("2026-12-23", "london", 2),
    ("2026-12-24", "newyork", 2), ("2026-12-25", "asia", 2),
]))
check("20 resolved over 10 days / 3 sessions / max 10% -> pass",
      ok is True and stats["days"] == 10
      and len(stats["sessions"]) == 3, str(stats))

ok2, _ = diversity_ok(outcomes([("2026-12-16", "asia", 20)]))
check("all on one day -> fail", ok2 is False)

ok3, _ = diversity_ok(outcomes([
    ("2026-12-%02d" % (10 + i), "asia" if i % 2 else "london", 2)
    for i in range(9)] + [("2026-12-19", "asia", 2)]))
check("only 9 distinct days -> fail", ok3 is False)

ok4, _ = diversity_ok(outcomes([
    ("2026-12-%02d" % (10 + i), "asia" if i % 2 else "london", 2)
    for i in range(10)]))
check("only 2 sessions -> fail", ok4 is False)

ok5, stats5 = diversity_ok(outcomes([
    ("2026-12-16", "asia", 6), ("2026-12-17", "london", 2),
    ("2026-12-18", "newyork", 2), ("2026-12-19", "asia", 2),
    ("2026-12-20", "london", 2), ("2026-12-21", "newyork", 2),
    ("2026-12-22", "asia", 2), ("2026-12-23", "london", 1),
    ("2026-12-24", "newyork", 1)]))
check("one day 30% (6/20) -> fail despite 9 days/3 sessions",
      ok5 is False and abs(stats5["max_day_share"] - 0.3) < 1e-9,
      str(stats5))

ok6, _ = diversity_ok([])
check("empty outcomes -> fail (never qualifies on zero)", ok6 is False)

def ts(h):
    return int(datetime(2026, 12, 16, h, 0, tzinfo=timezone.utc).timestamp())

check("session_of_bar windows incl evening exclusion",
      session_of_bar(ts(0)) == "asia"
      and session_of_bar(ts(6)) == "asia"
      and session_of_bar(ts(7)) == "london"
      and session_of_bar(ts(12)) == "london"
      and session_of_bar(ts(13)) == "newyork"
      and session_of_bar(ts(18)) == "newyork"
      and session_of_bar(ts(19)) == "evening"
      and session_of_bar(ts(23)) == "evening")

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
