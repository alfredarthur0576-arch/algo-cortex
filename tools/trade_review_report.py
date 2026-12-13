"""
Trade review weekly aggregate (Lab item 4).

Loads data/trade_reviews.json, fills post-exit drift from
M15 bars, aggregates per setup type (source/tag/symbol/grade),
and prints data-driven stop proposals (PROPOSALS ONLY —
nothing here tunes live rules; any use must be preregistered
and pass docs/GATES.md).

Usage: python tools/trade_review_report.py
Writes reports/trade_review_report.md.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

from core import trade_review


def main():
    rows = trade_review.read_rows()
    bars_by_symbol = {}
    for row in rows:
        symbol = str(row.get("symbol") or "").upper()
        if symbol and symbol not in bars_by_symbol:
            bars, _tf = trade_review._bars_for(symbol)
            bars_by_symbol[symbol] = bars
    filled = trade_review.fill_post_exit(rows, bars_by_symbol)
    groups = trade_review.aggregate(filled)
    proposals = trade_review.suggested_stops(filled)

    lines = [
        "# Trade review report",
        "",
        "rows=%d closed=%d"
        % (len(rows),
           sum(1 for r in filled if r.get("status") == "closed")),
        "",
        "## Per setup type",
        "",
    ]
    if groups:
        for key in sorted(groups):
            lines.append("- %s: %s" % (key, groups[key]))
    else:
        lines.append("- (no closed trades recorded yet "
                     "under the review module)")
    lines += [
        "",
        "## Stop/target proposals (PROPOSALS ONLY — not applied)",
        "",
    ]
    if proposals:
        for p in proposals:
            lines.append("- %s: n=%s p80 MAE %.3f ATR → suggested "
                         "stop %.2f ATR (%s)"
                         % (p["group"], p["n"], p["p80_mae_atr"],
                            p["suggested_stop_atr"], p["note"]))
    else:
        lines.append("- Insufficient captured trades (<20 per "
                     "group) for any proposal. No tuning is "
                     "justified yet.")
    text = "\n".join(lines) + "\n"
    out = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "reports",
        "trade_review_report.md")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(text)
    print(text)
    print("wrote", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
