"""
Safety-floor gate proofs: v2 cannot flip ACTIVE when net
avgR < 0, or unique/resolved counts < 20, or errors exist.
Fixtures only - mirrors scanner gate conditions exactly.

Run: python tests/test_v2_gate.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from execution.practice_v2_manager import V2State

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


def gate_ok(state):
    avg = getattr(state, "shadow_net_avg_r", None)
    return bool(
        not state.errors
        and len(getattr(state, "shadow_signal_ids", set())) >= 20
        and int(getattr(state, "shadow_resolved", 0) or 0) >= 20
        and state.shadow_signals > 0
        and avg is not None and float(avg) >= 0)


# Negative floor blocks even with counts satisfied.
st = V2State()
st.shadow_signal_ids = {"s%d" % i for i in range(25)}
st.shadow_signals = 25
st.note_shadow_outcomes(
    [{"r": -0.1, "day": "2026-12-16"} for _ in range(25)])
check("negative net avgR blocks flip despite counts",
      gate_ok(st) is False and st.shadow_net_avg_r < 0,
      str((st.shadow_net_avg_r, st.shadow_resolved)))

# Short counts block even with positive floor.
st2 = V2State()
st2.shadow_signal_ids = {"s%d" % i for i in range(5)}
st2.shadow_signals = 5
st2.note_shadow_outcomes(
    [{"r": 0.5, "day": "2026-12-16"} for _ in range(5)])
check("few signals block flip despite positive floor",
      gate_ok(st2) is False, str(st2.shadow_net_avg_r))

# Zero signals never qualifies.
st0 = V2State()
check("zero signals never flips", gate_ok(st0) is False)

# All conditions pass -> gate opens.
st3 = V2State()
st3.shadow_signal_ids = {"s%d" % i for i in range(25)}
st3.shadow_signals = 25
st3.note_shadow_outcomes(
    [{"r": 0.2, "day": "2026-12-16"} for _ in range(25)])
check("all conditions pass -> gate opens",
      gate_ok(st3) is True
      and st3.shadow_floor_ci is not None, str(st3.shadow_net_avg_r))

# Errors block.
st3.errors.append("boom")
check("any error blocks flip", gate_ok(st3) is False)


print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
