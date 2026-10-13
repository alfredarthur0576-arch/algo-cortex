"""
Ranking and multi-timeframe grading across every instrument.

Shows what the scanner now decides and why, for all supported
instruments, in the order it would trade them.

Run: python tools/ranking_scan.py
"""

import io
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(
    sys.stdout.buffer, encoding="utf-8", errors="replace"
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from analysis import analyse_instrument
from core import signals as signal_engine
from core import ranking
from core import timeframes
from providers import resolver


def say(*parts):
    print(*parts, flush=True)


def main():
    resolver.resolve()

    say("=" * 88)
    say("EVERY INSTRUMENT, IN THE ORDER THE BOT WOULD TRADE THEM")
    say("=" * 88)
    say()
    say("  MIN_SIGNAL_SCORE   %s" % config.MIN_SIGNAL_SCORE)
    say("  entry tolerance    %s ATR (unchanged)" % config.ENTRY_LOCATION_ATR)
    say("  instruments        %d" % len(config.enabled_instruments()))
    say("  lot caps           BTCUSD 0.20, XAUUSD 0.20, others none")

    candidates = []
    rows = []

    for canonical in config.enabled_instruments():
        try:
            analysis = analyse_instrument(canonical)
        except Exception as error:
            rows.append((canonical, "FETCH FAILED", str(error)[:40], ""))
            continue

        if analysis.get("error"):
            rows.append((canonical, "ERROR", str(analysis["error"])[:40], ""))
            continue

        signal = signal_engine.build_signal_plan(analysis)

        decision = signal.get("decision")
        score = signal.get("score")
        grade = (signal.get("timeframe_grade") or {}).get("band")

        reason = "; ".join(signal.get("reasons") or [])[:64]

        rows.append((canonical, decision, score, reason, grade))

        if decision == "SIGNAL":
            candidates.append({
                "canonical": canonical,
                "analysis": analysis,
                "signal": signal,
            })

    # ---- The refused, with reasons ----------------------------
    say()
    say("-" * 88)
    say("NOT ELIGIBLE")
    say("-" * 88)
    say()
    say("  %-8s %-11s %-7s %-7s %s"
        % ("instr", "decision", "score", "mtf", "reason"))
    say("  " + "-" * 86)

    for row in sorted(rows, key=lambda r: str(r[1])):
        canonical, decision, score, reason = row[0], row[1], row[2], row[3]
        grade = row[4] if len(row) > 4 else ""

        if decision == "SIGNAL":
            continue

        say("  %-8s %-11s %-7s %-7s %s"
            % (canonical, decision, _n(score), grade or "-", reason))

    # ---- The eligible, ranked --------------------------------
    ordered = ranking.rank(candidates)

    say()
    say("-" * 88)
    say("ELIGIBLE, RANKED. This is the order they would be traded.")
    say("-" * 88)
    say()
    say("  %-5s %-8s %-6s %-7s %-8s %-8s %-9s %s"
        % ("rank", "instr", "side", "score", "mtf", "spread", "R:R", "lots"))
    say("  " + "-" * 86)

    for entry in ordered:
        say("  %-5s %-8s %-6s %-7s %-8s %-8s %-9s %s"
            % (entry["rank"], entry["canonical"],
               entry["direction"], entry["score"],
               entry["timeframe_band"] or "-",
               _spread(entry["spread_cost"]),
               entry["reward_risk"], entry["lots"]))

    if not ordered:
        say("  (nothing qualified this pass)")

    # ---- Band distribution ------------------------------------
    say()
    say("-" * 88)
    say("TIMEFRAME GRADING ACROSS ALL %d INSTRUMENTS"
        % len(config.enabled_instruments()))
    say("-" * 88)
    say()

    bands = {}
    for row in rows:
        band = row[4] if len(row) > 4 and row[4] else None
        bands[band or "no grade"] = bands.get(band or "no grade", 0) + 1

    for band in sorted(bands):
        say("  %-10s %d" % (band, bands[band]))

    say()
    say("  A PARTIAL setup keeps a reduced score and stays eligible.")
    say("  A FIGHTING setup is refused outright, whatever its score.")
    say()

    # ---- What the old order would have done -------------------
    say("-" * 88)
    say("WHY RANKING CHANGES THE OUTCOME")
    say("-" * 88)
    say()

    if len(ordered) > 1:
        alphabetical = sorted(e["canonical"] for e in ordered)
        ranked = [e["canonical"] for e in ordered]

        say("  ranked:      %s" % " > ".join(ranked))
        say("  alphabetical: %s" % " > ".join(alphabetical))
        say()

        if ranked != alphabetical:
            say("  These differ. With only %d position slots, the old"
                % config.MAX_OPEN_POSITIONS)
            say("  order would have filled them by alphabet rather than")
            say("  by score.")
        else:
            say("  These happen to agree this pass. They will not")
            say("  always.")
    else:
        say("  Only one setup qualified, so order could not matter.")

    return 0


def _n(value):
    if value is None:
        return "-"

    if isinstance(value, float):
        return f"{value:.0f}"

    return str(value)


def _spread(value):
    if value is None:
        return "unknown"

    return f"{value:.1%}"


if __name__ == "__main__":
    sys.exit(main())