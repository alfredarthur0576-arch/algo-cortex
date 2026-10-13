"""
SCANNER STAGE PROFILER
======================

Answers one question: where do the 297-542 seconds go?

Earlier measurements said an individual instrument analyses in about
100 ms and builds its signal in under 12 ms. Nine instruments at that
rate is under two seconds, which cannot be the 297-542 seconds the
scan actually takes. Something between the fetch and the signal is
being paid for that the per-instrument measurement never touched.

So this does not measure an instrument in isolation. It runs the real
scan path, in the real order, with the real resolution argument, and
times every stage inside the loop:

    analyse      the full analysis for one instrument
    ai           the AI review, when the scanner decides to ask
    signal       plan construction, scoring, the filter chain
    log_scan     the database write
    per-instrument total

It also records, for every instrument, exactly what the question
asks for: the tick time, the receive time, the data age, when the
analysis started, how long it took, when the decision was made, and
the total latency from tick to decision.

Run: python tools/profile_scan.py
"""

import io
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.stdout = io.TextIOWrapper(
    sys.stdout.buffer, encoding="utf-8", errors="replace"
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from analysis import analyse_instrument
from core import signals as signal_engine
from providers import resolver
from storage.db import get_db

STAGE_NAMES = ("analyse", "ai", "signal", "log_scan")


def say(*parts):
    print(*parts, flush=True)


def clock_ms(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime(
        "%H:%M:%S.%f"
    )[:-3]


def should_ask_ai(analysis):
    """
    The scanner's real AI gate, reached through the real method.

    An earlier version of this profiler reimplemented the gate and got
    it wrong: it asked for a review on score alone, where the scanner
    also requires a directional bias. That produced 9 AI calls on a
    scan the scanner would have made 2, and a headline runtime that
    was partly the profiler's own doing.

    Profiling a gate you have retyped measures your retyping. So this
    borrows the scanner's method instead.
    """
    return _scanner()._should_ask_ai(analysis)


_SCANNER = None


def _scanner():
    global _SCANNER

    if _SCANNER is None:
        from scanner import Scanner

        # Constructed but never started, so no thread and no loop.
        _SCANNER = Scanner()

    return _SCANNER


def profile_once():
    scan_started = time.time()

    resolution = resolver.get_resolution()
    db = get_db()

    rows = []
    stage_totals = {name: 0.0 for name in STAGE_NAMES}

    for canonical in config.trading_universe():
        # ---- the quote the decision will act on -----------------
        provider = resolver.get_provider_for(canonical)
        quote_at = time.time()
        quote = provider.quote(canonical) if provider else None

        tick_msc = (quote or {}).get("time_msc") or 0
        data_age_ms = (
            (quote_at - tick_msc / 1000.0) * 1000.0 if tick_msc else None
        )

        instrument_started = time.time()

        # ---- stage 1: analysis ---------------------------------
        analysis_start = time.time()

        stage = time.time()
        try:
            analysis = analyse_instrument(canonical, resolution)
        except Exception as error:
            analysis = {"canonical": canonical, "error": str(error)}

        stage_totals["analyse"] += time.time() - stage
        analysis_ms = (time.time() - analysis_start) * 1000.0

        ai_ms = 0.0
        signal_ms = 0.0
        log_ms = 0.0

        if not analysis.get("error"):
            # ---- stage 2: AI review ----------------------------
            stage = time.time()

            if should_ask_ai(analysis):
                try:
                    from ai import review

                    analysis["ai"] = review(
                        analysis, analysis.get("quote")
                    )
                except Exception:
                    analysis["ai"] = None

            ai_ms = (time.time() - stage) * 1000.0
            stage_totals["ai"] += ai_ms / 1000.0

            # ---- stage 3: signal -------------------------------
            stage = time.time()
            signal = signal_engine.build_signal_plan(analysis)
            analysis["signal"] = signal
            signal_ms = (time.time() - stage) * 1000.0
            stage_totals["signal"] += signal_ms / 1000.0

            # ---- stage 4: database -----------------------------
            stage = time.time()

            try:
                setup_tf = config.TF_ROLES.get("setup", "M15")
                setup = (analysis.get("timeframes") or {}).get(
                    setup_tf, {}
                )
                indicators = setup.get("indicators") or {}

                db.log_scan({
                    "canonical": canonical,
                    "bias": signal.get("bias"),
                    "score": signal.get("score"),
                    "agreement": signal.get("agreement"),
                    "rsi": (indicators.get("rsi") or {}).get("value"),
                    "atr": (indicators.get("atr") or {}).get("value"),
                    "spread_points": (analysis.get("quote") or {}).get(
                        "spread_points"
                    ),
                    "decision": signal.get("decision"),
                })

            except Exception:
                pass

            log_ms = (time.time() - stage) * 1000.0
            stage_totals["log_scan"] += log_ms / 1000.0
        else:
            signal = {}

        decision_at = time.time()

        rows.append({
            "canonical": canonical,
            "symbol": (quote or {}).get("symbol") or canonical,
            "tick_msc": tick_msc,
            "quote_at": quote_at,
            "data_age_ms": data_age_ms,
            "analysis_start": analysis_start,
            "analysis_ms": analysis_ms,
            "ai_ms": ai_ms,
            "signal_ms": signal_ms,
            "log_ms": log_ms,
            "decision_at": decision_at,
            "total_ms": (decision_at - instrument_started) * 1000.0,
            "latency_ms": (
                (decision_at - tick_msc / 1000.0) * 1000.0
                if tick_msc else None
            ),
            "decision": signal.get("decision"),
            "score": signal.get("score"),
            "error": analysis.get("error"),
        })

    scan_ms = (time.time() - scan_started) * 1000.0

    return rows, stage_totals, scan_ms


def report(rows, stage_totals, scan_ms):
    say()
    say("=" * 100)
    say("PER-INSTRUMENT TIMING, REAL SCAN PATH")
    say("=" * 100)
    say()
    say("  %-8s %-9s %-13s %-13s %-9s %-9s %-9s %-9s"
        % ("instr", "symbol", "tick time", "quote recv", "age ms",
           "analyse", "signal", "total ms"))
    say("  " + "-" * 96)

    for row in rows:
        age = row["data_age_ms"]

        say("  %-8s %-9s %-13s %-13s %-9s %-9s %-9s %-9s"
            % (
                row["canonical"],
                row["symbol"][:9],
                clock_ms(row["tick_msc"] / 1000.0)
                if row["tick_msc"] else "-",
                clock_ms(row["quote_at"]),
                "%.0f" % age if age is not None else "-",
                "%.0f" % row["analysis_ms"],
                "%.0f" % row["signal_ms"],
                "%.0f" % row["total_ms"],
            ))

    say()
    say("  %-8s %-14s %-14s %-14s %-14s %s"
        % ("instr", "analysis start", "decision time", "analysis ms",
           "tick->dec ms", "note"))
    say("  " + "-" * 96)

    for row in rows:
        say("  %-8s %-14s %-14s %-14.0f %-14s %s"
            % (
                row["canonical"],
                clock_ms(row["analysis_start"]),
                clock_ms(row["decision_at"]),
                row["analysis_ms"],
                "%.0f" % row["latency_ms"]
                if row["latency_ms"] is not None else "-",
                row["error"] or row["decision"] or "",
            ))

    # ---- stage totals -----------------------------------------
    say()
    say("=" * 100)
    say("WHERE THE TIME GOES")
    say("=" * 100)
    say()
    say("  %-14s %-12s %-12s %s" % ("stage", "seconds", "% of scan",
                                    "per instrument"))
    say("  " + "-" * 96)

    accounted = 0.0

    for name in STAGE_NAMES:
        seconds = stage_totals[name]
        accounted += seconds

        share = (seconds / (scan_ms / 1000.0) * 100
                 if scan_ms else 0)

        per = (seconds / len(rows) * 1000.0) if rows else 0

        say("  %-14s %-12.2f %-12.1f %.0f ms"
            % (name, seconds, share, per))

    unaccounted = (scan_ms / 1000.0) - accounted

    say("  %-14s %-12.2f %-12.1f %.0f ms"
        % ("unaccounted", unaccounted,
           unaccounted / (scan_ms / 1000.0) * 100 if scan_ms else 0,
           unaccounted / len(rows) * 1000.0 if rows else 0))
    say("  " + "-" * 96)
    say("  %-14s %-12.2f" % ("TOTAL", scan_ms / 1000.0))

    # ---- headline numbers -------------------------------------
    totals = [r["total_ms"] for r in rows]
    analyses = [r["analysis_ms"] for r in rows]
    ais = [r["ai_ms"] for r in rows if r["ai_ms"] > 0]

    fastest = min(rows, key=lambda r: r["total_ms"])
    slowest = max(rows, key=lambda r: r["total_ms"])

    say()
    say("=" * 100)
    say("HEADLINE")
    say("=" * 100)
    say()
    say("  CURRENT FULL SCAN TIME     %.1f s" % (scan_ms / 1000.0))
    say("  FASTEST INSTRUMENT         %s  %.0f ms"
        % (fastest["canonical"], fastest["total_ms"]))
    say("  SLOWEST INSTRUMENT        %s  %.0f ms"
        % (slowest["canonical"], slowest["total_ms"]))
    say("  AVERAGE INSTRUMENT         %.0f ms"
        % (sum(totals) / len(totals) if totals else 0))
    say("  AVERAGE ANALYSIS           %.0f ms"
        % (sum(analyses) / len(analyses) if analyses else 0))

    if ais:
        say("  AI CALLS                   %d, %.0f ms each, %.1f s total"
            % (len(ais), sum(ais) / len(ais), sum(ais) / 1000.0))

    say()
    say("  AI_REMAINS OFF             %s" % config.AI_ENABLED)
    say("  MT5_ENABLED                %s" % config.MT5_ENABLED)
    say("  MIN_SIGNAL_SCORE           %s" % config.MIN_SIGNAL_SCORE)
    say("  AUTONOMOUS TRADING         not touched by this tool")


if __name__ == "__main__":
    say("=" * 100)
    say("SCANNER STAGE PROFILER")
    say("=" * 100)
    say()
    say("  universe %d instruments" % len(config.trading_universe()))

    resolver.resolve()

    rows, totals, elapsed = profile_once()

    report(rows, totals, elapsed)
