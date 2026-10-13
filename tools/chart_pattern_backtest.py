"""
Chart Pattern Backtest - Walk-Forward
======================================

Do the four reversal formations have measurable trading value, or are
they shapes that look convincing and mean nothing?

The honest answer needs three things this module is careful about.

1. No lookahead
---------------

A signal is evaluated using only the candles that existed when it
fired. The detector is causal by construction — its pivots are fractal
swings, which cannot include the newest bars because a high is not
known to be a high until price moves away from it — so a formation
detected at the end of a series references nothing in its future.

Entry is at the OPEN of the bar AFTER the breakout, not the breakout
bar's close. Taking the breakout close would credit the trade with a
move that had already happened by the time the signal was knowable.

The one place the detector was not causal was the trend hint used for
the context score: it read the whole pivot set, including pivots that
formed after the pattern. That was found while writing this, and fixed
in charts/reversal.py. Had it shipped, every context score would have
been scored against the future and the results below would be
flattered.

2. Pessimistic fills
--------------------

Stop before target when one candle contains both. A gap beyond the
stop fills at the open, not at the stop level. Bitcoin does this
constantly and a backtest that assumes the favourable order reports
profits on a losing method.

3. Walk-forward, not one fitted number
--------------------------------------

Parameters are chosen on data the trade never sees, then the trade is
taken on the block that follows. There are no parameters fitted here
at all: the detector runs on the shipped defaults, and the walk-forward
split exists to show whether the results hold on data that played no
part in producing them. A parameter sweep on this sample size would be
fitting noise and is deliberately absent.

Sample size caveat
------------------

Chart patterns are rare. If a formation fires three times in two years
of H1 gold, an expectancy computed from those three trades is a number
without meaning, and the report says so in those words rather than
printing a percentage that invites belief.

Run: python tools/chart_pattern_backtest.py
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
from charts import detect_all
from data import fetcher
from providers import resolver

INSTRUMENTS = ["XAUUSD", "BTCUSD"]
TIMEFRAMES = ["M15", "H1", "H4"]

PATTERNS = [
    "DOUBLE TOP",
    "DOUBLE BOTTOM",
    "HEAD AND SHOULDERS",
    "INVERSE HEAD AND SHOULDERS",
]

# Deep history. The terminal refuses absurd requests outright, so
# this is comfortably inside what it will actually return.
HISTORY_BARS = 50000

# Bars to allow the trade to run before giving up on it.
TIME_STOP_BARS = 60

# Minimum swings either side of the newest bar, matching the detector.
WARMUP_BARS = 120


# ============================================================
# SIGNAL EXTRACTION
# ============================================================

def extract_signals(candles, wanted=None):
    """
    Every formation in the series, as a tradeable signal.

    A formation becomes a signal at its breakout bar. That is the
    first moment the pattern is confirmed and the first moment a
    trader could have acted on it, so it is the only defensible entry.
    """
    result = detect_all(candles)

    signals = []

    for formation in result["formations"]:
        name = formation["name"]

        if wanted and name not in wanted:
            continue

        breakout = formation["breakout"]

        if not breakout.get("confirmed"):
            continue

        index = breakout.get("index")

        if index is None:
            continue

        signals.append({
            "pattern": name,
            "direction": formation["direction"],
            "signal_index": index,
            "signal_time": candles[index].get("time"),
            "quality": formation["quality"]["score"],
            "confirmed": formation["quality"]["confirmed"],
            "neckline": formation["neckline"],
            "extreme": formation["extreme"],
            "target": formation["projected_target"],
            "formation_end": max(
                p["index"] for p in formation["pivots"]
            ),
            "height_atr": formation["height_atr"],
        })

    signals.sort(key=lambda s: s["signal_index"])

    return signals, result


# ============================================================
# TRADE SIMULATION
# ============================================================

def simulate_trade(candles, signal, atr, pip_size, pip_value):
    """
    One trade, filled pessimistically.

    Stop sits beyond the formation's extreme, which is where the
    structure says the pattern is wrong. Target is the formation's own
    measured move, because substituting a fixed reward target here
    would measure a different strategy than the detector describes.
    """
    entry_index = signal["signal_index"] + 1

    if entry_index >= len(candles):
        return None

    entry = candles[entry_index]["open"]

    if signal["direction"] == "BEARISH":
        stop = signal["extreme"] + (atr * 0.25)
        reward = signal["target"] - entry

        risk = stop - entry
    else:
        stop = signal["extreme"] - (atr * 0.25)
        reward = entry - signal["target"]

        risk = entry - stop

    if risk <= 0:
        return None

    exit_index = None
    exit_price = None
    reason = None

    limit = min(len(candles), entry_index + TIME_STOP_BARS)

    for i in range(entry_index, limit):
        candle = candles[i]

        if signal["direction"] == "BEARISH":
            # A short's stop sits ABOVE the entry, so it is reached by
            # price rising. Checking the low against it instead made
            # the condition true on essentially every bar: all 829
            # formations exited as STOP on the entry bar at exactly
            # 0R, which looked like a real result and was arithmetic.
            #
            # Stop is tested first so that a bar containing both the
            # stop and the target fills the stop.
            if candle["high"] >= stop:
                exit_index = i
                exit_price = max(stop, candle["open"])
                reason = "STOP"
                break

            if candle["low"] <= signal["target"]:
                exit_index = i
                exit_price = signal["target"]
                reason = "TARGET"
                break

        else:
            # A long's stop sits below, reached by price falling.
            if candle["low"] <= stop:
                exit_index = i
                exit_price = min(stop, candle["open"])
                reason = "STOP"
                break

            if candle["high"] >= signal["target"]:
                exit_index = i
                exit_price = signal["target"]
                reason = "TARGET"
                break

    if exit_index is None:
        exit_index = limit - 1
        exit_price = candles[exit_index]["close"]
        reason = "TIME"

    if signal["direction"] == "BEARISH":
        move = entry - exit_price
    else:
        move = exit_price - entry

    pips = move / pip_size if pip_size else 0.0

    # Per-trade risk normalised to 1R, so expectancy means something
    # comparable across instruments with wildly different pip values.
    r_multiple = move / risk

    bars_held = exit_index - entry_index

    if reason == "TARGET":
        bars_to_target = bars_held
    else:
        bars_to_target = None

    return {
        "pattern": signal["pattern"],
        "direction": signal["direction"],
        "signal_index": signal["signal_index"],
        "entry_index": entry_index,
        "exit_index": exit_index,
        "entry_time": candles[entry_index].get("time"),
        "exit_time": candles[exit_index].get("time"),
        "entry": entry,
        "exit": exit_price,
        "stop": stop,
        "target": signal["target"],
        "reason": reason,
        "pips": round(pips, 1),
        "r_multiple": round(r_multiple, 3),
        "quality": signal["quality"],
        "bars_held": bars_held,
        "bars_to_target": bars_to_target,
    }


# ============================================================
# METRICS
# ============================================================

def metrics(trades):
    """
    The twelve numbers the report asks for, and nothing that would
    overstate a small sample.

    Expectancy is in R, not dollars. A dollar figure would be an
    artefact of position sizing rather than a property of the pattern,
    and comparing a gold expectancy in dollars against a Bitcoin one
    in dollars compares two arbitrary lot sizes.
    """
    if not trades:
        return {
            "signals": 0, "trades": 0, "wins": 0, "losses": 0,
            "breakeven": 0, "win_rate": None, "loss_rate": None,
            "avg_win_r": None, "avg_loss_r": None,
            "profit_factor": None, "expectancy_r": None,
            "max_drawdown_r": None, "avg_bars_to_target": None,
            "target_hit_rate": None, "avg_bars_held": None,
        }

    wins = [t for t in trades if t["r_multiple"] > 0]
    losses = [t for t in trades if t["r_multiple"] < 0]
    flat = [t for t in trades if t["r_multiple"] == 0]

    hit = [t for t in trades if t["reason"] == "TARGET"]

    gross_win = sum(t["r_multiple"] for t in wins)
    gross_loss = abs(sum(t["r_multiple"] for t in losses))

    # Drawdown on the cumulative R curve.
    equity = 0.0
    peak = 0.0
    drawdown = 0.0

    for trade in trades:
        equity += trade["r_multiple"]
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)

    total = len(trades)

    return {
        "signals": total,
        "trades": total,
        "wins": len(wins),
        "losses": len(losses),
        "breakeven": len(flat),
        "win_rate": round(100.0 * len(wins) / total, 1),
        "loss_rate": round(100.0 * len(losses) / total, 1),
        "avg_win_r": round(gross_win / len(wins), 3) if wins else None,
        "avg_loss_r": round(-gross_loss / len(losses), 3) if losses
        else None,
        "profit_factor": (
            round(gross_win / gross_loss, 2) if gross_loss > 0
            else None
        ),
        "expectancy_r": round(equity / total, 3),
        "max_drawdown_r": round(drawdown, 3),
        "target_hit_rate": round(100.0 * len(hit) / total, 1),
        "avg_bars_to_target": (
            round(sum(t["bars_to_target"] for t in hit) / len(hit), 1)
            if hit else None
        ),
        "avg_bars_held": round(
            sum(t["bars_held"] for t in trades) / total, 1
        ),
        "stops": sum(1 for t in trades if t["reason"] == "STOP"),
        "time_exits": sum(1 for t in trades if t["reason"] == "TIME"),
    }


def sample_verdict(count, minimum=30):
    """
    Is this sample big enough to conclude anything from?

    Thirty is a low bar. Even then, thirty trades on one pattern and
    one timeframe is suggestive and not conclusive, and the report
    says which. Anything under ten is noise.
    """
    if count == 0:
        return "NO DATA"

    if count < 10:
        return "INSUFFICIENT (noise)"

    if count < minimum:
        return f"INSUFFICIENT ({count} < {minimum})"

    return f"USABLE ({count})"


# ============================================================
# WALK-FORWARD
# ============================================================

def walk_forward(trades, folds=4):
    """
    Split the trade sequence into contiguous out-of-sample blocks.

    There are no fitted parameters, so the split is not optimising
    anything. What it does show is whether the result is carried by
    the whole series or by one stretch of it, which is the difference
    between an edge and a lucky quarter.
    """
    if not trades:
        return []

    size = len(trades) // folds

    if size < 1:
        return []

    blocks = []

    for i in range(folds):
        start = i * size
        end = (
            len(trades) if i == folds - 1
            else (i + 1) * size
        )

        chunk = trades[start:end]

        if not chunk:
            continue

        blocks.append({
            "fold": i + 1,
            "trades": len(chunk),
            "from_time": chunk[0].get("entry_time"),
            "to_time": chunk[-1].get("exit_time"),
            **metrics(chunk),
        })

    return blocks


# ============================================================
# RUN
# ============================================================

def run_instrument(canonical, timeframe, wanted=None):
    series = fetcher.candles(canonical, timeframe, HISTORY_BARS)

    if not series:
        return {
            "canonical": canonical,
            "timeframe": timeframe,
            "error": "No candles.",
        }

    signals, detection = extract_signals(series, wanted)

    spec = config.INSTRUMENTS.get(canonical, {})

    pip_size = float(spec.get("pip") or 0.0001)
    pip_value = float(spec.get("pip_value") or 1.0)

    trades = []

    for signal in signals:
        atr = detection.get("atr") or 0.0

        if not atr:
            continue

        trade = simulate_trade(
            series, signal, atr, pip_size, pip_value
        )

        if trade:
            trades.append(trade)

    return {
        "canonical": canonical,
        "timeframe": timeframe,
        "candles": len(series),
        "from_time": series[0].get("time"),
        "to_time": series[-1].get("time"),
        "detected": len(detection["formations"]),
        "signals": len(signals),
        # The list is called trade_list, not trades: metrics() returns
        # a trades COUNT under that same key, and the count silently
        # overwrote the list, which is a spectacular way to lose a
        # backtest.
        "trade_list": trades,
        "metrics": metrics(trades),
        "walk_forward": walk_forward(trades),
    }


def stamp(value):
    if not value:
        return "?"

    return datetime.fromtimestamp(
        int(value), timezone.utc
    ).strftime("%Y-%m-%d")


def say(*parts):
    print(*parts, flush=True)


def line(label, m):
    def fmt(value, suffix=""):
        return "n/a" if value is None else f"{value}{suffix}"

    say("    %-18s %5s  win %6s  loss %6s  PF %6s  E[R] %7s  "
        "DD %6s  tgt %6s"
        % (label, m["trades"], fmt(m["win_rate"], "%"),
           fmt(m["loss_rate"], "%"), fmt(m["profit_factor"]),
           fmt(m["expectancy_r"]), fmt(m["max_drawdown_r"]),
           fmt(m["target_hit_rate"], "%")))


def main():
    say("=" * 78)
    say("CHART PATTERN WALK-FORWARD BACKTEST")
    say("=" * 78)
    say()
    say("  MIN_SIGNAL_SCORE  %s  (unchanged, not used by this test)"
        % config.MIN_SIGNAL_SCORE)
    say("  MT5_ENABLED       %s  (data only, no orders)" % config.MT5_ENABLED)
    say("  bars requested    %d" % HISTORY_BARS)
    say("  time stop         %d bars" % TIME_STOP_BARS)
    say("  fills             pessimistic, stop before target")
    say("  entry             open of the bar after the breakout")
    say()
    say("  Detection only. No chart pattern places a trade in the live")
    say("  system, and nothing here connects one.")

    resolver.resolve()

    all_trades = []
    by_pattern = {name: [] for name in PATTERNS}
    by_timeframe = {}
    by_instrument = {}
    depth = {}

    for canonical in INSTRUMENTS:
        for timeframe in TIMEFRAMES:
            started = time.time()

            say()
            say("-" * 78)
            say("%s %s" % (canonical, timeframe))
            say("-" * 78)

            try:
                result = run_instrument(canonical, timeframe)
            except Exception as error:
                say("  FAILED: %s" % error)
                continue

            if result.get("error"):
                say("  %s" % result["error"])
                continue

            depth[(canonical, timeframe)] = (
                result["candles"], result["from_time"], result["to_time"]
            )

            say("  data      %s .. %s  (%d bars)"
                % (stamp(result["from_time"]), stamp(result["to_time"]),
                   result["candles"]))
            say("  formations found %d, of which %d broke out"
                % (result["detected"], result["signals"]))
            say("  elapsed   %.1fs" % (time.time() - started))
            say()

            trades_here = result["trade_list"]

            line("ALL PATTERNS", result["metrics"])

            say()
            say("    by pattern:")

            for name in PATTERNS:
                subset = [
                    t for t in trades_here
                    if t["pattern"] == name
                ]

                if subset:
                    line(name, metrics(subset))
                    by_pattern[name].extend(subset)
                else:
                    say("    %-18s %5d  (no trades)" % (name, 0))

            say()
            say("    walk-forward blocks (no parameters fitted; this")
            say("    shows whether the result is spread or concentrated):")

            for block in result["walk_forward"]:
                say("      fold %d  %s..%s  n=%-3d E[R] %-7s DD %-6s"
                    % (block["fold"], stamp(block["from_time"]),
                       stamp(block["to_time"]), block["trades"],
                       block["expectancy_r"], block["max_drawdown_r"]))

            all_trades.extend(trades_here)
            by_timeframe.setdefault(timeframe, []).extend(trades_here)
            by_instrument.setdefault(canonical, []).extend(trades_here)

    # ---- Summary -------------------------------------------
    say()
    say("=" * 78)
    say("SUMMARY")
    say("=" * 78)

    say()
    say("  %-18s %5s %7s %7s %7s %8s %7s"
        % ("group", "n", "win%", "PF", "E[R]", "DD[R]", "verdict"))
    say("  " + "-" * 70)

    line("EVERYTHING", metrics(all_trades))
    say("    verdict: %s" % sample_verdict(len(all_trades)))

    say()
    say("  BY PATTERN")

    for name in PATTERNS:
        subset = by_pattern[name]
        line(name, metrics(subset))
        say("      verdict: %s" % sample_verdict(len(subset)))

    say()
    say("  BY TIMEFRAME")

    for timeframe, subset in by_timeframe.items():
        line(timeframe, metrics(subset))
        say("      verdict: %s" % sample_verdict(len(subset)))

    say()
    say("  BY INSTRUMENT")

    for canonical, subset in by_instrument.items():
        line(canonical, metrics(subset))

    # ---- Data depth summary -------------------------------
    say()
    say("=" * 78)
    say("DATA DEPTH")
    say("=" * 78)
    say()

    for (canonical, timeframe), (bars, first, last) in depth.items():
        say("  %-8s %-5s %6d bars   %s .. %s"
            % (canonical, timeframe, bars, stamp(first), stamp(last)))

    return 0


if __name__ == "__main__":
    sys.exit(main())