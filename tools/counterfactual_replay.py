"""
COUNTERFACTUAL REPLAY - the 99 days of stored history, decided again.

WHAT THIS DOES
--------------
Walks the stored M15 history one bar at a time, rebuilds the analysis the
live engine would have had at that moment, runs the REAL decision layer
(core.decision.evaluate_signal - the same function the scanner calls),
and writes one counterfactual record per M15 bar per instrument.

Then it resolves every record forward on M5 bars and prints first-passage
tables: for +-0.25R, 0.5R, 1R and 1.5R, at 15m, 1h, 4h and 24h, how often
price reached the favourable level first, the adverse level first,
neither, or both inside one bar.

WHAT IT DELIBERATELY DOES NOT DO
--------------------------------
  * It does not touch a broker, the live account, or the live database.
    `closed_positions=[]` and `open_positions=[]` are passed explicitly,
    so the live ledger cannot leak into the replay.
  * It does not simulate exits. A trade has one exit; a setup has many.
    First passage is the exit-independent measurement, and the exit
    question is answered from it later rather than baked in here.
  * It does not decide that a refused setup would have been taken. The
    population is "every bar the engine looked at", which includes the
    bars it refused - that is the comparison group.

THE ONE ASSUMPTION
------------------
The replay decides on the CLOSE of each M15 bar. The live engine decides
at a scan tick inside the bar, so its decision instant is earlier. Every
record therefore stores `decision_at`, and the forward walk starts there:
the replay can never use the decision bar's own high or low, which the
live engine also could not have seen at the close.

USAGE
-----
    python tools/counterfactual_replay.py --limit 2000
    python tools/counterfactual_replay.py --all
    python tools/counterfactual_replay.py --held

`--held` is the OTHER question: for the trades the account actually
closed, would the target have been reached if they had been left alone.
It reads the live ledger READ-ONLY and needs history covering the days
after those closes. If the stored history ends before them, it says so
instead of guessing.
"""

import argparse
import bisect
import datetime
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config

from core import decision as decision_module
from paper import counterfactual
from paper import counterfactual_store
from paper import simulator


HISTORY = os.path.join(config.DATA_DIR, "history", "XAUUSD")

# Bars of history handed to each timeframe analysis. The live engine sees
# whatever the feed holds; this is a fixed window so the replay is
# reproducible and so 99 days of M15 does not become an O(n^2) walk.
WINDOW = 300

# M15 bars needed before an analysis means anything.
WARMUP = 300


# ============================================================
# LOADING
# ============================================================

def load(name):
    """One stored timeframe as a list of dicts, oldest first."""
    path = os.path.join(HISTORY, "%s.csv" % name)

    if not os.path.exists(path):
        return []

    out = []

    with open(path, "r", encoding="utf-8-sig") as handle:
        header = handle.readline().strip().split(",")

        for line in handle:
            line = line.strip()

            if not line:
                continue

            parts = line.split(",")

            if len(parts) != len(header):
                continue

            row = {}

            for key, value in zip(header, parts):
                try:
                    row[key] = float(value) if key != "time" else int(value)
                except ValueError:
                    row[key] = None

            if row.get("time") and row.get("close") is not None:
                out.append(row)

    out.sort(key=lambda r: r["time"])

    return out


def index_of(series, when):
    """Last index whose time is <= when, or -1."""
    times = [r["time"] for r in series]
    position = bisect.bisect_right(times, when)

    return position - 1


def trailing(series, when, window=WINDOW):
    """The last `window` bars at or before `when`."""
    end = index_of(series, when)

    if end < 0:
        return []

    start = max(0, end - window + 1)

    return series[start:end + 1]


# ============================================================
# ANALYSIS
# ============================================================

def build_analysis(canonical, frames, when):
    """
    The analysis dict the scanner would have built at `when`.

    Uses the same functions as analysis.analyse_instrument: the same
    per-timeframe analysis, the same weighted combination, the same key
    levels and the same regime reader. The only difference is where the
    candles come from.
    """
    from analysis import (analyse_timeframe, combine_timeframes)
    from analysis import levels as levels_module
    from learning import regime as regime_module

    candles_by_timeframe = {
        name: trailing(series, when) for name, series in frames.items()
    }

    per_timeframe = {
        name: analyse_timeframe(candles, name)
        for name, candles in candles_by_timeframe.items()
    }

    combined = combine_timeframes(per_timeframe)

    setup_timeframe = config.TF_ROLES.get("setup", "M15")
    setup_candles = candles_by_timeframe.get(setup_timeframe, [])

    pip = float(
        (config.INSTRUMENTS.get(canonical) or {}).get("pip") or 0.0001
    )

    return {
        "canonical": canonical,
        "label": canonical,
        "group": (config.INSTRUMENTS.get(canonical) or {}).get("group"),
        "broker_symbol": canonical,
        "overall": combined,
        "timeframes": per_timeframe,
        "quote": None,
        "key_levels": levels_module.compute_levels(
            candles_by_timeframe, setup_timeframe, pip_size=pip,
        ),
        "regime": regime_module.detect_regime(setup_candles),
    }


# ============================================================
# THE WALK
# ============================================================

def replay(canonical="XAUUSD", limit=None, root=None, progress=True):
    """
    Decide every M15 bar again and write the records.

    Returns (records, store).
    """
    frames = {name: load(name) for name in ("D1", "H4", "H1", "M15", "M5")}

    m15 = frames.get("M15") or []

    if not m15:
        raise SystemExit("no M15 history at %s" % HISTORY)

    start = min(len(m15) - 1, WARMUP)
    end = len(m15) if limit is None else min(len(m15), start + int(limit))

    store = counterfactual_store.Store(root) if root else \
        counterfactual_store.store()

    records = []
    atr_history = []
    setup_tf = config.TF_ROLES.get("setup", "M15")
    started = time.time()

    for i in range(start, end):
        bar = m15[i]

        # The bar the decision belongs to, and the instant its
        # information was complete.
        when = bar["time"]
        decision_at = bar["time"] + counterfactual.BAR_SECONDS

        # The decision layer takes a DATETIME on this path (the live
        # scanner passes None, meaning now). Passing the epoch number
        # raised inside the session gate, which is how this was found.
        when_dt = datetime.datetime.fromtimestamp(
            decision_at, datetime.timezone.utc
        )

        analysis = build_analysis(
            canonical, frames, when,
        )

        spread_points = bar.get("spread") or 0.0
        quote = simulator._quote_for(canonical, bar["close"], spread_points)
        analysis["quote"] = quote

        try:
            verdict = decision_module.evaluate_signal(
                analysis=analysis,
                canonical=canonical,
                quote=quote,
                when=when_dt,
                open_positions=[],
                # An EMPTY closed list, not the live ledger. See the
                # docstring: a replay that reads the real book refuses
                # history as a duplicate of later trades.
                closed_positions=[],
                data_source="SIMULATED",
            )
        except Exception as exc:
            print("  bar %d (%s) failed: %s: %s"
                  % (i, when, type(exc).__name__, exc))

            continue

        # The same expanding history rule the live hook uses - append
        # first, then rank - so the percentile means the same thing on
        # both paths. Doing it in the other order would shift every
        # replay percentile by one observation.
        atr_value = (((analysis.get("timeframes") or {}).get(setup_tf)
                      or {}).get("indicators") or {})
        atr_value = (atr_value.get("atr") or {}).get("value")

        if atr_value:
            atr_history.append(float(atr_value))

            if len(atr_history) > 2000:
                del atr_history[:len(atr_history) - 2000]

        record = counterfactual.make_record(
            analysis, verdict, when, canonical=canonical, quote=quote,
            source="replay", decision_at=decision_at,
            atr_history=atr_history,
        )

        store.append_safe(record)
        records.append(record)

        if progress and (i - start) and (i - start) % 250 == 0:
            elapsed = time.time() - started
            print("  %d/%d bars  %.0fs  %.1f bars/s"
                  % (i - start, end - start, elapsed,
                     (i - start) / elapsed if elapsed else 0))

    return records, store


def resolve_all(records, frames=None):
    """Resolve every record forward on M5."""
    frames = frames or {"M5": load("M5")}
    m5 = frames["M5"]

    times = [r["time"] for r in m5]

    out = []

    for record in records:
        started = record.get("decision_at") or record.get("bar_open")

        if started is None:
            continue

        first = max(0, bisect.bisect_left(times, started) - 1)

        out.append((record, counterfactual.resolve(
            record, m5[max(0, first):],
        )))

    return out


def by_gate(resolved):
    """Split the population by decision and by refusing gate."""
    groups = {"all": resolved, "ENTER": [], "REFUSED": []}
    gates = {}

    for record, resolution in resolved:
        if record.get("decision") == "ENTER":
            groups["ENTER"].append((record, resolution))
        else:
            groups["REFUSED"].append((record, resolution))
            gate = record.get("refusing_gate") or "UNNAMED"
            gates.setdefault(gate, []).append((record, resolution))

    return groups, gates


# ============================================================
# THE HELD QUESTION
# ============================================================

def ledger_records():
    """Read the live account READ-ONLY. Never written, never repaired."""
    path = os.path.join(config.DATA_DIR, "paper_account.json")

    if not os.path.exists(path):
        return []

    with open(path, "r", encoding="utf-8") as handle:
        return list((json.load(handle) or {}).get("closed") or [])


def _rows(rates):
    out = []

    if rates is None:
        return out

    for row in rates:
        out.append({
            "time": int(row["time"]),
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "volume": int(row["tick_volume"]),
            "spread": int(row["spread"]),
        })

    return out


def terminal_m5(start=None, end=None, symbol="XAUUSDz"):
    """
    M5 bars from the terminal, READ-ONLY, in memory only.

    Why this exists: the stored history ends 2026-10-02 and the October
    trades closed on the 25th-27th, so the question "would they have
    reached target if held" is unanswerable from the files. The terminal
    has the bars.

    Alignment was checked rather than assumed: 93 bars from 2026-09-30
    were compared with the stored CSV, and every one had the same epoch
    and the same close to six decimals. If that ever stops being true,
    the answer this produces is wrong and the check is the way to find
    out.

    No order is placed, no account field is read or written, and the
    terminal is shut down in `finally`. Returns [] when MT5 is
    unavailable, so the caller can say "uncovered" rather than guess.
    """
    try:
        import MetaTrader5 as mt5

    except Exception:
        return []

    if start is None:
        start = datetime.datetime(2026, 10, 1)
    if end is None:
        end = datetime.datetime.now() + datetime.timedelta(days=1)

    if not mt5.initialize():
        return []

    try:
        mt5.symbol_select(symbol, True)

        return _rows(mt5.copy_rates_range(
            symbol, mt5.TIMEFRAME_M5, start, end
        ))

    finally:
        try:
            mt5.shutdown()
        except Exception:
            pass


def held_after_close(closed=None, bars=None, horizon=86400):
    """
    Would the trades that were closed have reached target if held?

    For each closed record, walk the M5 bars AFTER its `closed_at` and
    ask whether its take_profit was touched before its stop_loss, within
    `horizon` seconds. The answer is only as good as the history: with no
    bars after the close, the record is returned as UNCOVERED rather than
    as a win or a loss.

    This is the central unknown from the October ledger: 39 of 54 closes
    were CLOSE ALL, so their recorded outcome is the operator's timing.
    """
    closed = ledger_records() if closed is None else closed
    m5 = load("M5") if bars is None else list(bars)

    if not m5:
        return {"covered": 0, "uncovered": len(closed), "rows": [],
                "history_end": None, "horizon": horizon}

    times = [r["time"] for r in m5]
    history_end = times[-1]

    rows = []

    for record in closed:
        closed_at = record.get("closed_at")

        try:
            closed_at = float(closed_at)
        except (TypeError, ValueError):
            rows.append({"ticket": record.get("ticket"),
                         "status": "NO CLOSE TIME"})
            continue

        start = bisect.bisect_left(times, closed_at)

        if start >= len(times):
            rows.append({
                "ticket": record.get("ticket"),
                "status": "UNCOVERED",
                "closed_at": closed_at,
                "closed_by": record.get("closed_by"),
                "close_reason": record.get("close_reason"),
            })
            continue

        target = record.get("take_profit")
        stop = record.get("stop_loss")
        direction = str(record.get("direction") or "").upper()
        entry = record.get("entry")

        limit = closed_at + float(horizon)

        target_at = None
        stop_at = None
        mfe = 0.0
        mae = 0.0

        for candle in m5[start:]:
            if candle["time"] > limit:
                break

            high = candle.get("high")
            low = candle.get("low")

            if target_at is None:
                if direction == "BUY" and high >= target:
                    target_at = candle["time"]
                elif direction == "SELL" and low <= target:
                    target_at = candle["time"]

            if stop_at is None:
                if direction == "BUY" and low <= stop:
                    stop_at = candle["time"]
                elif direction == "SELL" and high >= stop:
                    stop_at = candle["time"]

            if entry:
                risk = abs(float(entry) - float(stop)) or 1.0
                if direction == "BUY":
                    mfe = max(mfe, (high - entry) / risk)
                    mae = min(mae, (low - entry) / risk)
                else:
                    mfe = max(mfe, (entry - low) / risk)
                    mae = min(mae, (entry - high) / risk)

            if target_at is not None or stop_at is not None:
                break

        if target_at is None and stop_at is None:
            status = "NEITHER"

        elif target_at is not None and stop_at is not None:
            status = ("TARGET" if target_at < stop_at else
                      "STOP" if stop_at < target_at else "AMBIGUOUS")

        elif target_at is not None:
            status = "TARGET"

        else:
            status = "STOP"

        rows.append({
            "ticket": record.get("ticket"),
            "status": status,
            "closed_at": closed_at,
            "closed_by": record.get("closed_by"),
            "close_reason": record.get("close_reason"),
            "target_at": target_at,
            "stop_at": stop_at,
            "seconds_to_target": (
                None if target_at is None else int(target_at - closed_at)
            ),
            "seconds_to_stop": (
                None if stop_at is None else int(stop_at - closed_at)
            ),
            "mfe_r_after_close": round(mfe, 3),
            "mae_r_after_close": round(mae, 3),
        })

    covered = sum(1 for r in rows if r["status"] not in
                  ("UNCOVERED", "NO CLOSE TIME"))

    return {
        "covered": covered,
        "uncovered": len(rows) - covered,
        "rows": rows,
        "history_end": history_end,
        "horizon": horizon,
    }


# ============================================================
# MAIN
# ============================================================

def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Replay the stored history into counterfactual records."
    )
    parser.add_argument("--instrument", default="XAUUSD")
    parser.add_argument("--limit", type=int, default=None,
                        help="bars to walk (default: all after warmup)")
    parser.add_argument("--all", action="store_true",
                        help="explicitly walk every bar")
    parser.add_argument("--root", default=None,
                        help="store root (default data/shadow)")
    parser.add_argument("--out", default=None,
                        help="write the JSON summary here")
    parser.add_argument("--held", action="store_true",
                        help="only answer the held-after-close question")
    parser.add_argument("--source", choices=("file", "terminal"),
                        default="file",
                        help="M5 bars for --held: stored history or the "
                             "terminal (read-only)")
    parser.add_argument("--horizon", type=int, default=86400,
                        help="seconds to look forward after each close")
    parser.add_argument("--quiet", action="store_true")

    args = parser.parse_args(argv)

    if args.held:
        bars = None

        if args.source == "terminal":
            bars = terminal_m5()

        result = held_after_close(bars=bars, horizon=args.horizon)

        print("HELD AFTER CLOSE - would the closed trades have reached "
              "target?")
        print("=" * 74)
        print("bars           : %s" % args.source)
        print("horizon        : %ds" % result["horizon"])
        print("records        : %d" % len(result["rows"]))
        print("covered        : %d" % result["covered"])
        print("uncovered      : %d" % result["uncovered"])
        print("history ends   : %s" % (
            "n/a" if result["history_end"] is None
            else time.strftime("%Y-%m-%d %H:%M UTC",
                               time.gmtime(result["history_end"]))
        ))

        counts = {}

        for row in result["rows"]:
            counts[row["status"]] = counts.get(row["status"], 0) + 1

        print("outcomes       : %s" % json.dumps(counts, sort_keys=True))

        # The split that matters: the operator's closes are the ones
        # whose recorded outcome is not the setup's.
        for field in ("closed_by", "close_reason"):
            groups = {}

            for row in result["rows"]:
                groups.setdefault(row.get(field) or "-", []).append(row)

            print()
            print("by %s:" % field)

            for name in sorted(groups):
                items = groups[name]
                tally = {}

                for row in items:
                    tally[row["status"]] = tally.get(row["status"], 0) + 1

                print("  %-24s %3d  %s"
                      % (name, len(items),
                         json.dumps(tally, sort_keys=True)))

        if args.out:
            with open(args.out, "w", encoding="utf-8") as handle:
                json.dump(result, handle, indent=2, default=str)

            print()
            print("written to     : %s" % args.out)

        return 0

    limit = None if args.all else args.limit

    print("COUNTERFACTUAL REPLAY")
    print("=" * 74)
    print("instrument : %s" % args.instrument)
    print("limit      : %s" % ("all" if limit is None else limit))
    print("store      : %s" % (args.root or counterfactual_store.default_root()))
    print()

    records, store = replay(args.instrument, limit=limit, root=args.root,
                            progress=not args.quiet)

    print()
    print("records written     : %d" % len(records))
    print("store collisions    : %d" % store.collisions)
    print("write failures      : %d %s" % (
        counterfactual_store.FAILURES["count"],
        counterfactual_store.FAILURES["last"] or "",
    ))

    resolved = resolve_all(records)
    groups, gates = by_gate(resolved)

    summaries = {
        key: counterfactual.summarise(items, key)
        for key, items in groups.items()
    }

    for gate in sorted(gates):
        summaries["gate:%s" % gate] = counterfactual.summarise(
            gates[gate], gate
        )

    print()
    print("ALL DECISIONS - %d observations, %d with plan geometry"
          % (summaries["all"]["n"], summaries["all"]["with_geometry"]))
    print(counterfactual.format_table(summaries["all"]))

    for gate in sorted(gates):
        summary = summaries["gate:%s" % gate]
        print()
        print("REFUSED BY %s - %d observations, %d with geometry"
              % (gate, summary["n"], summary["with_geometry"]))
        print(counterfactual.format_table(summary))

    if summaries["ENTER"]["n"]:
        print()
        print("ENTERED - %d observations, %d with geometry"
              % (summaries["ENTER"]["n"],
                 summaries["ENTER"]["with_geometry"]))
        print(counterfactual.format_table(summaries["ENTER"]))

    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump({
                "records": len(records),
                "summaries": summaries,
                "failures": dict(counterfactual_store.FAILURES),
            }, handle, indent=2, default=str)

        print()
        print("written to %s" % args.out)

    return 0


if __name__ == "__main__":
    sys.exit(main())
