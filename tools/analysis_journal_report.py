"""
Analysis journal grading report (Master Brief Item 1).

Reads data/analysis_journal.jsonl, fills 1/3/7-day realised
moves in ATR units from the D1 history store, and reports
whether A-grade analyses beat B and C on directional move.
Honest small-n: unfilled horizons are counted, never hidden.

Usage: python tools/analysis_journal_report.py
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

from analysis import journal
from data import history as hist


def bars_for(symbol):
    roots = [None,
             str(hist.ROOT).replace("history", "history_binance"),
             str(hist.ROOT).replace("history", "history_yahoo")]
    for root in roots:
        try:
            bars = hist.read_rows(symbol, "D1", root=root)
        except Exception:
            bars = []
        if bars:
            return bars
    return []


def main():
    rows = journal.read_rows()
    symbols = sorted({r.get("symbol") for r in rows if r.get("symbol")})
    bars_by_symbol = {s: bars_for(s) for s in symbols}
    filled = journal.fill_forward(rows, bars_by_symbol)
    report = journal.grade_report(filled)

    print("analysis journal: %d rows, symbols=%s"
          % (len(rows), symbols))
    filled_counts = {}
    for days in journal.HORIZONS_DAYS:
        key = "%dd" % days
        filled_counts[key] = sum(
            1 for r in filled if (r.get("horizons") or {}).get(key))
    print("filled horizons:", filled_counts)
    print()
    for grade in ("A", "B", "C"):
        stats = report[grade]
        print("grade %s: rows=%s directional=%s"
              % (grade, stats["rows"], stats["directional_rows"]))
        for days in journal.HORIZONS_DAYS:
            print("  +%dd: n=%s mean_directional_atr=%s win_share=%s"
                  % (days, stats["%dd_n" % days],
                     stats["%dd_mean_directional_atr" % days],
                     stats["%dd_win_share" % days]))

    out = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "reports",
        "analysis_journal_report.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump({"rows": len(rows), "filled": filled_counts,
                   "grades": report}, fh, indent=1, default=str)
    print("\nwrote", out)

    any_filled = any(filled_counts.values())
    print("verdict: %s" % (
        "see grade table above" if any_filled else
        "NOT YET MEASURABLE - journal started 2026-12-13; "
        "horizons fill as real bars mature (1d tomorrow, "
        "7d in a week). No backfilled verdict is claimed."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
