"""
Analysis journal proofs (Master Brief Item 1): dedupe per
H1 hour, forward-fill 1/3/7d moves in ATR units with bias
signing, and the A/B/C grading aggregation.

Run: python tests/test_analysis_journal.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from analysis import journal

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


def fake_view(grade, bias):
    return {
        "canonical": "XAUUSD", "bias": bias, "grade": grade,
        "tradeable_now": grade == "A", "alignment": 0.8,
        "confluence": {"score": 9, "components": {
            "trend": {"points": 2}, "level": {"points": 2},
            "pattern": {"points": 2}, "regime": {"points": 2},
            "costs": {"points": 1}}},
    }


base_ts = 1767225600.0  # 2026-01-01T00:00Z-ish

row1 = journal.record("scanner_h1", "XAUUSD", fake_view("A", "bullish"),
                      4000.0, 10.0, ts=base_ts + 100)
check("first row of the hour recorded", row1 is not None)
check("row carries bias/grade/components/tradeable",
      row1["bias"] == "bullish" and row1["grade"] == "A"
      and row1["tradeable_now"] is True
      and row1["components"]["trend"] == 2
      and row1["confluence_score"] == 9, str(row1))

dup = journal.record("scanner_h1", "XAUUSD", fake_view("C", "bearish"),
                     4001.0, 10.0, ts=base_ts + 200)
check("same source+symbol+hour deduped", dup is None)

other_src = journal.record("chat", "XAUUSD", fake_view("A", "bullish"),
                           4000.0, 10.0, ts=base_ts + 200)
check("different source in same hour recorded separately",
      other_src is not None)

next_hour = journal.record("scanner_h1", "XAUUSD",
                           fake_view("B", "bearish"),
                           4010.0, 10.0, ts=base_ts + 3700)
check("next H1 hour recorded", next_hour is not None)

rows = journal.read_rows()
check("journal persisted rows", len(rows) == 3, str(len(rows)))

# Synthetic D1 bars: +20/day drift.
bars = [{"time": base_ts + i * 86400, "close": 4000.0 + 20 * i}
        for i in range(0, 12)]
filled = journal.fill_forward(rows, {"XAUUSD": bars})
by_key = {(r["source"], round(r["ts"])) for r in filled}

a_rows = [r for r in filled if r["grade"] == "A"]
check("bullish A row: 1d directional move = +2 ATR (20/10)",
      a_rows and a_rows[0]["horizons"]["1d"]["directional_atr"] == 2.0,
      str(a_rows[0]["horizons"] if a_rows else None))
check("7d horizon filled (+14 ATR directional)",
      a_rows[0]["horizons"]["7d"]["directional_atr"] == 14.0,
      str(a_rows[0]["horizons"]))

b_rows = [r for r in filled if r["grade"] == "B"]
check("bearish B row: rising price = negative directional move",
      b_rows and b_rows[0]["horizons"]["1d"]["directional_atr"] < 0,
      str(b_rows[0]["horizons"] if b_rows else None))

report = journal.grade_report(filled)
check("grade report aggregates A directional means",
      report["A"]["1d_n"] >= 2
      and report["A"]["1d_mean_directional_atr"] > 0,
      str(report["A"]))
check("grade report counts C rows honestly (zero filled ok)",
      report["C"]["rows"] == 0 and report["C"]["1d_n"] == 0,
      str(report["C"]))

neutral = journal.fill_forward(
    [journal.record("chat", "BTCUSD", fake_view("B", "neutral"),
                    60000.0, 500.0, ts=base_ts + 7200)],
    {"BTCUSD": [{"time": base_ts + 86400 * i,
                 "close": 60000.0 + 500 * i} for i in range(3)]})
check("neutral bias: raw move recorded, directional None",
      neutral[0]["horizons"]["1d"]["move_atr"] == 1.0
      and neutral[0]["horizons"]["1d"]["directional_atr"] is None,
      str(neutral[0]["horizons"]))

late_row = journal.record("chat", "XAUUSD", fake_view("A", "bullish"),
                          4000.0, 10.0, ts=base_ts + 11 * 86400)
late_filled = journal.fill_forward([late_row], {"XAUUSD": bars})
check("horizon beyond available bars stays unfilled (no stale fill)",
      "7d" not in late_filled[0]["horizons"],
      str(late_filled[0]["horizons"]))

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
