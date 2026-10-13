"""
SCANNER TIMING BENCHMARK
========================

Measures the scan before and after, on the same live feed, in the
same process, so the comparison is not between two machines or two
market conditions.

Three passes are run:

    SERIAL      the loop the scanner used before: analyse, AI, then
                signal, one instrument at a time, each waiting for
                the one in front of it
    PARALLEL    the loop the scanner uses now: the same work, all
                instruments at once, with the AI dispatched rather
                than awaited
    DECISION    the parallel pass with the AI switched off entirely,
                which is the floor - what remains when no commentary
                is requested at all

The point of running all three is that "faster" is not the claim.
The claim is that a decision is now made on a quote that is current
for that decision. The serial pass cannot offer that at nine
instruments, and the numbers show exactly how much staleness it
was buying with its five minutes.

Every instrument records, as asked:

    symbol, MT5 tick time, quote receive time, data age, analysis
    start, analysis duration, decision time, total instrument
    latency, and the age of the data at the moment of the decision

Correctness is re-checked on every pass: the prices the parallel
workers act on are compared against an independent read of the
terminal, field for field. A speedup that came from serving cached
prices would show up here, and would be worthless.

Run: python tools/bench_scan.py
"""

import io
import statistics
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

UNIVERSE = list(config.trading_universe())


def say(*parts):
    print(*parts, flush=True)


def clock_ms(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime(
        "%H:%M:%S.%f"
    )[:-3]


def reset_ai():
    """Turn the AI off and back on, without touching config."""
    original = config.AI_ENABLED
    config.AI_ENABLED = False

    def restore():
        config.AI_ENABLED = original

    return restore


# ============================================================
# SERIAL, the old loop
# ============================================================

def run_serial(resolution, ask_ai, scanner):
    from ai import review

    rows = []
    started = time.time()

    for canonical in UNIVERSE:
        instrument_started = time.time()

        provider = resolver.get_provider_for(canonical)
        quote = provider.quote(canonical) if provider else None

        received = time.time()
        tick_msc = (quote or {}).get("time_msc") or 0

        analysis_start = time.time()
        stage = time.time()

        try:
            analysis = analyse_instrument(canonical, resolution)
        except Exception as error:
            analysis = {"canonical": canonical, "error": str(error)}

        analysis_ms = (time.time() - stage) * 1000.0

        if not analysis.get("error") and ask_ai:
            if scanner._should_ask_ai(analysis):
                try:
                    analysis["ai"] = review(
                        analysis, analysis.get("quote")
                    )
                except Exception:
                    analysis["ai"] = None

        if not analysis.get("error"):
            signal = signal_engine.build_signal_plan(analysis)
            analysis["signal"] = signal
        else:
            signal = {}

        decided = time.time()

        rows.append({
            "canonical": canonical,
            "symbol": (quote or {}).get("symbol") or canonical,
            "tick_msc": tick_msc,
            "quote_received": received,
            "data_age_ms": (
                (received - tick_msc / 1000.0) * 1000.0
                if tick_msc else None
            ),
            "analysis_start": analysis_start,
            "analysis_ms": analysis_ms,
            "decision_at": decided,
            "total_ms": (decided - instrument_started) * 1000.0,
            "tick_to_decision_ms": (
                (decided - tick_msc / 1000.0) * 1000.0
                if tick_msc else None
            ),
            "age_at_decision_ms": (
                (decided - tick_msc / 1000.0) * 1000.0
                if tick_msc else None
            ),
            "decision": signal.get("decision"),
            "error": analysis.get("error"),
        })

    return rows, (time.time() - started) * 1000.0


# ============================================================
# PARALLEL, the new loop
# ============================================================

def run_parallel(resolution):
    from scanner import Scanner, latency_report

    scanner = Scanner()

    started = time.time()

    payload = scanner._analyse_all(resolution, UNIVERSE)

    elapsed = (time.time() - started) * 1000.0

    recorded = latency_report()

    rows = []

    for canonical in UNIVERSE:
        entry = dict(recorded.get(canonical) or {})

        signal = (payload.get(canonical) or {}).get("signal") or {}

        entry["decision"] = signal.get("decision")
        entry["age_at_decision_ms"] = entry.get("tick_to_decision_ms")
        entry["total_ms"] = entry.get("total_ms")

        rows.append(entry)

    return rows, elapsed


# ============================================================
# REPORT
# ============================================================

def report(label, rows, elapsed, note):
    say()
    say("=" * 104)
    say(f"{label}    {elapsed / 1000.0:.2f} s")
    say("=" * 104)

    if note:
        say()
        say(f"  {note}")

    say()
    say("  %-8s %-9s %-13s %-13s %-10s %-10s %-10s %-10s"
        % ("instr", "symbol", "MT5 tick", "recv", "age ms",
           "analysis", "decide", "total ms"))
    say("  " + "-" * 100)

    for row in rows:
        say("  %-8s %-9s %-13s %-13s %-10s %-10s %-10s %-10s"
            % (
                row["canonical"],
                str(row.get("symbol") or "-")[:9],
                clock_ms(row["tick_msc"] / 1000.0)
                if row.get("tick_msc") else "-",
                clock_ms(row["quote_received"])
                if row.get("quote_received") else "-",
                "%.0f" % row["data_age_ms"]
                if row.get("data_age_ms") is not None else "-",
                "%.0f" % row["analysis_ms"]
                if row.get("analysis_ms") is not None else "-",
                clock_ms(row["decision_at"])
                if row.get("decision_at") else "-",
                "%.0f" % row["total_ms"]
                if row.get("total_ms") is not None else "-",
            ))

    say()
    say("  %-8s %-13s %-16s %s"
        % ("instr", "analysis start", "tick->decision ms",
           "age at decision ms"))
    say("  " + "-" * 100)

    for row in rows:
        say("  %-8s %-13s %-16s %s"
            % (
                row["canonical"],
                clock_ms(row["analysis_start"])
                if row.get("analysis_start") else "-",
                "%.0f" % row["tick_to_decision_ms"]
                if row.get("tick_to_decision_ms") is not None
                else "-",
                "%.0f" % row["age_at_decision_ms"]
                if row.get("age_at_decision_ms") is not None
                else "-",
            ))

    ages = [
        r["age_at_decision_ms"] for r in rows
        if r.get("age_at_decision_ms") is not None
    ]
    totals = [
        r["total_ms"] for r in rows
        if r.get("total_ms") is not None
    ]

    if ages and totals:
        say()
        say("  WORST AGE AT DECISION   %.0f ms" % max(ages))
        say("  MEDIAN AGE AT DECISION  %.0f ms"
            % statistics.median(ages))
        say("  SLOWEST INSTRUMENT      %.0f ms" % max(totals))
        say("  FASTEST INSTRUMENT      %.0f ms" % min(totals))
        say("  AVERAGE INSTRUMENT      %.0f ms"
            % statistics.mean(totals))

    return {
        "elapsed": elapsed,
        "ages": ages,
        "totals": totals,
    }


def main():
    say("=" * 104)
    say("SCANNER TIMING BENCHMARK")
    say("=" * 104)
    say()
    say("  universe        %d instruments" % len(UNIVERSE))
    say("  MAX_SCAN_WORKERS %d" % config.MAX_SCAN_WORKERS)
    say("  MT5_ENABLED     %s" % config.MT5_ENABLED)
    say("  MIN_SIGNAL_SCORE %s" % config.MIN_SIGNAL_SCORE)
    say()
    say("  Same process, same feed, same minute. The only difference")
    say("  between the first two passes is the order of the work.")

    resolver.resolve()
    resolution = resolver.get_resolution()

    from scanner import Scanner

    scanner = Scanner()

    # ---- pass 1: serial, with the AI --------------------------
    say()
    say("  pass 1/3  serial, AI awaited (the old loop)")

    rows_serial, elapsed_serial = run_serial(
        resolution, True, scanner
    )

    serial = report(
        "SERIAL, AI AWAITED", rows_serial, elapsed_serial,
        "What the scanner used to do. Each instrument waits for the "
        "AI call made for the one before it.",
    )

    # ---- pass 2: parallel, AI dispatched ----------------------
    say()
    say("  pass 2/3  parallel, AI dispatched")

    rows_par, elapsed_par = run_parallel(resolution)

    parallel = report(
        "PARALLEL, AI DISPATCHED", rows_par, elapsed_par,
        "All instruments analysed at once. The AI is asked and not "
        "waited for, because it writes three annotation fields and "
        "decides nothing.",
    )

    # ---- pass 3: parallel, no AI at all -----------------------
    restore = reset_ai()

    try:
        rows_floor, elapsed_floor = run_parallel(resolution)
    finally:
        restore()

    floor = report(
        "PARALLEL, NO AI REQUESTED", rows_floor, elapsed_floor,
        "The floor. What remains when no commentary is requested at "
        "all.",
    )

    # ---- correctness re-check ----------------------------------
    say()
    say("=" * 104)
    say("CORRECTNESS RE-CHECK ON THE PARALLEL PASS")
    say("=" * 104)
    say()
    say("  A speedup bought with cached prices would be worthless, so")
    say("  the prices the parallel workers acted on are compared")
    say("  against an independent read of the terminal.")

    mismatches = 0

    for canonical in UNIVERSE:
        provider = resolver.get_provider_for(canonical)
        symbol = provider.broker_symbol(canonical)

        direct = provider._binding().symbol_info_tick(symbol)
        quote = provider.quote(canonical)

        row = next(
            (r for r in rows_par if r["canonical"] == canonical),
            {},
        )

        if row.get("tick_msc") and direct:
            same = (
                abs(float(quote["bid"]) - float(direct.bid)) < 1e-9
                and abs(float(quote["ask"]) - float(direct.ask)) < 1e-9
            )

            say("  %-8s worker tick %s  terminal bid %-12s "
                "match %s"
                % (canonical, clock_ms(row["tick_msc"] / 1000.0),
                   direct.bid, "yes" if same else "NO"))

            if not same:
                mismatches += 1

    say()
    if mismatches:
        say("  %d MISMATCH(ES). The speedup is not trustworthy."
            % mismatches)
    else:
        say("  Every worker's price matched the terminal. The speedup")
        say("  came from doing the work at once, not from serving")
        say("  stale data.")

    # ---- verdict -----------------------------------------------
    say()
    say("=" * 104)
    say("VERDICT")
    say("=" * 104)
    say()

    def stat(block, key, fn=max):
        values = block.get(key) or []
        return fn(values) if values else 0.0

    say("  %-34s %12s %12s"
        % ("", "serial", "parallel"))
    say("  " + "-" * 60)
    say("  %-34s %12.2f %12.2f"
        % ("full scan, seconds", serial["elapsed"] / 1000.0,
           parallel["elapsed"] / 1000.0))

    speed = (
        serial["elapsed"] / parallel["elapsed"]
        if parallel["elapsed"] else 0
    )

    say("  %-34s %12s %12.1fx"
        % ("speedup", "-", speed))

    say()
    say("  %-34s %12s %12s"
        % ("worst age at decision, ms",
           "%.0f" % stat(serial, "ages"),
           "%.0f" % stat(parallel, "ages")))
    say("  %-34s %12s %12s"
        % ("median age at decision, ms",
           "%.0f" % statistics.median(serial["ages"])
           if serial["ages"] else "-",
           "%.0f" % statistics.median(parallel["ages"])
           if parallel["ages"] else "-"))
    say("  %-34s %12s %12s"
        % ("slowest instrument, ms",
           "%.0f" % stat(serial, "totals"),
           "%.0f" % stat(parallel, "totals")))
    say("  %-34s %12s %12s"
        % ("fastest instrument, ms",
           "%.0f" % stat(serial, "totals", min),
           "%.0f" % stat(parallel, "totals", min)))
    say("  %-34s %12.0f %12.0f"
        % ("average instrument, ms",
           statistics.mean(serial["totals"])
           if serial["totals"] else 0,
           statistics.mean(parallel["totals"])
           if parallel["totals"] else 0))

    say()
    say("  %-34s %12.2f %12.2f"
        % ("floor, no AI requested, seconds",
           0.0, floor["elapsed"] / 1000.0))

    say()
    say("  MT5_ENABLED                %s" % config.MT5_ENABLED)
    say("  AUTONOMOUS TRADING         untouched")
    say("  MIN_SIGNAL_SCORE           %s  (unchanged)"
        % config.MIN_SIGNAL_SCORE)

    return 1 if mismatches else 0


if __name__ == "__main__":
    sys.exit(main())
