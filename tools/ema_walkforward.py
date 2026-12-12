"""
ema_cross walk-forward research driver (Phase 1, pre-Phase-2 gate).

Runs the LIVE detector's maths (indicators.ema / indicators.atr,
the same helpers core/entry_strategy.observe uses) over stored
closed bars:

  * signal: EMA fast/slow cross on the last CLOSED M15 bar, taken
    only when the last closed H1 bar is on the trade's side of its
    EMA200;
  * entry: next M15 bar's open;
  * stop/target: 1.5x / 3.0x ATR(14) from the entry (parameters
    configurable for neighbour checks);
  * one position at a time (signals while open are skipped - the
    conservative serial reading of the rule);
  * exits assumed pessimistically: if one bar contains both stop
    and target, the stop fills first; a gap through the stop fills
    at the open.

Costs (docs/GATES.md): spread crossed on entry and exit using each
bar's stored spread, slippage = 10% of spread per side, commission
from config.COMMISSION_PER_LOT_USD (measured). Multipliers 1x/2x/4x
scale all three. Fixed 0.01 lot, as live.

An equivalence check runs first: sampled signal bars are re-decided
through the real entry_strategy.observe() on truncated series and
must agree with the vectorised precompute, or the run aborts.

Usage:
    python tools/ema_walkforward.py --symbol XAUUSD
    python tools/ema_walkforward.py --symbol BTCUSD --root binance
"""

import argparse
import bisect
import csv
import os
import random
import statistics
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import config
from core import entry_strategy as es
from data import history as hist
from indicators import atr, ema

EPS = 1e-9
SLIPPAGE_FRACTION = 0.10


def _point(canonical):
    digits = int((config.INSTRUMENTS.get(canonical) or {})
                 .get("digits", 2))
    return 10 ** (-digits)


def _contract(canonical):
    return float((config.INSTRUMENTS.get(canonical) or {})
                 .get("contract", 1) or 1)


def check_equivalence(m15, h1, fast_p, slow_p, samples=40, seed=7):
    """Vectorised cross/filter vs the live observe(), sampled."""
    fast = ema(m15, fast_p)
    slow = ema(m15, slow_p)
    h1_ema = ema(h1, es.TREND_EMA)

    def mine(index):
        if None in (fast[index], slow[index], fast[index - 1],
                    slow[index - 1]):
            return None
        cross = None
        if fast[index - 1] <= slow[index - 1] + EPS \
                and fast[index] > slow[index] + EPS:
            cross = "BULLISH"
        elif fast[index - 1] >= slow[index - 1] - EPS \
                and fast[index] < slow[index] - EPS:
            cross = "BEARISH"
        if cross is None:
            return None
        close_time = m15[index]["time"] + 900
        h1_idx = bisect.bisect_right(
            [c["time"] + 3600 for c in h1], close_time) - 1
        if h1_idx < 0 or h1_ema[h1_idx] is None:
            return None
        h1_close = float(h1[h1_idx]["close"])
        if cross == "BULLISH" and h1_close > float(h1_ema[h1_idx]):
            return "BUY"
        if cross == "BEARISH" and h1_close < float(h1_ema[h1_idx]):
            return "SELL"
        return None

    rng = random.Random(seed)
    lo = max(fast_p, slow_p) + 2
    indices = sorted(rng.sample(range(lo, len(m15) - 1),
                                 min(samples, len(m15) - 1 - lo)))
    mismatches = 0

    for index in indices:
        expected = mine(index)
        # The live detector on the series truncated to this bar,
        # evaluated just after its close, quoted at the next open.
        m15_slice = m15[:index + 1]
        h1_slice = [c for c in h1
                    if c["time"] + 3600 <= m15[index]["time"] + 900]
        now = m15[index]["time"] + 930
        verdict = es.observe(
            {"M15": m15_slice, "H1": h1_slice},
            quote={"mid": m15[index + 1]["open"]}, now=now)
        got = verdict.get("direction") if verdict.get("ok") else None
        if got != expected:
            mismatches += 1

    return mismatches, len(indices)


def generate_signals(m15, h1, fast_p, slow_p):
    """All (signal_index, direction) with the H1 EMA200 filter met."""
    fast = ema(m15, fast_p)
    slow = ema(m15, slow_p)
    h1_ema = ema(h1, es.TREND_EMA)
    h1_closes = [c["time"] + 3600 for c in h1]

    signals = []

    for i in range(1, len(m15)):
        if None in (fast[i], slow[i], fast[i - 1], slow[i - 1]):
            continue

        cross = None
        if fast[i - 1] <= slow[i - 1] + EPS and fast[i] > slow[i] + EPS:
            cross = "BULLISH"
        elif fast[i - 1] >= slow[i - 1] - EPS \
                and fast[i] < slow[i] - EPS:
            cross = "BEARISH"

        if cross is None:
            continue

        h1_idx = bisect.bisect_right(
            h1_closes, m15[i]["time"] + 900) - 1
        if h1_idx < 0 or h1_ema[h1_idx] is None:
            continue

        h1_close = float(h1[h1_idx]["close"])
        trend = float(h1_ema[h1_idx])

        if cross == "BULLISH" and h1_close > trend:
            signals.append((i, "BUY"))
        elif cross == "BEARISH" and h1_close < trend:
            signals.append((i, "SELL"))

    return signals


def simulate(m15, signals, atr_series, canonical, stop_mult,
             target_mult, cost_mult, lot=0.01):
    """Serial trades from signals; returns trade dicts."""
    point = _point(canonical)
    contract = _contract(canonical)
    commission = float(
        (getattr(config, "COMMISSION_PER_LOT_USD", {}) or {})
        .get(canonical, 0.0)) * lot

    trades = []
    free_at = 0  # first bar index available for a new signal

    def spread_price(bar):
        return float(bar.get("spread") or 0) * point

    for sig_idx, direction in signals:
        entry_idx = sig_idx + 1
        if entry_idx >= len(m15) or entry_idx < free_at:
            continue

        atr_value = atr_series[sig_idx]
        if atr_value is None or float(atr_value) <= 0:
            continue

        atr_value = float(atr_value)
        entry = float(m15[entry_idx]["open"])

        if direction == "BUY":
            stop = entry - stop_mult * atr_value
            target = entry + target_mult * atr_value
        else:
            stop = entry + stop_mult * atr_value
            target = entry - target_mult * atr_value

        exit_price = None
        exit_idx = None

        for j in range(entry_idx, len(m15)):
            bar = m15[j]
            hi, lo = float(bar["high"]), float(bar["low"])
            op = float(bar["open"])

            if direction == "BUY":
                if op <= stop:
                    exit_price, exit_idx = op, j
                    break
                if lo <= stop:
                    exit_price, exit_idx = stop, j
                    break
                if hi >= target:
                    exit_price, exit_idx = target, j
                    break
            else:
                if op >= stop:
                    exit_price, exit_idx = op, j
                    break
                if hi >= stop:
                    exit_price, exit_idx = stop, j
                    break
                if lo <= target:
                    exit_price, exit_idx = target, j
                    break

        if exit_idx is None:
            continue  # ran out of history inside the trade; skip

        sign = 1.0 if direction == "BUY" else -1.0
        gross = (exit_price - entry) * sign * contract * lot

        cost = cost_mult * (
            (1.0 + SLIPPAGE_FRACTION) * spread_price(m15[entry_idx])
            + (1.0 + SLIPPAGE_FRACTION) * spread_price(m15[exit_idx])
        ) * contract * lot + cost_mult * commission

        pnl = gross - cost
        risk = stop_mult * atr_value * contract * lot

        trades.append({
            "entry_time": m15[entry_idx]["time"],
            "exit_time": m15[exit_idx]["time"],
            "direction": direction,
            "entry": entry,
            "exit": exit_price,
            "pnl": pnl,
            "r": pnl / risk if risk > 0 else 0.0,
            "year": datetime.fromtimestamp(
                m15[entry_idx]["time"], tz=timezone.utc).year,
        })
        free_at = exit_idx + 1

    return trades


def metrics(trades, equity_start=10000.0):
    if not trades:
        return {"trades": 0}

    equity = equity_start
    curve = []
    wins = 0
    longest_loss_streak = 0
    streak = 0
    peak = equity
    max_dd = 0.0

    for t in trades:
        equity += t["pnl"]
        curve.append((t["exit_time"], equity))
        if t["pnl"] > 0:
            wins += 1
            streak = 0
        elif t["pnl"] < 0:
            streak += 1
            longest_loss_streak = max(longest_loss_streak, streak)
        peak = max(peak, equity)
        if peak > 0:
            max_dd = max(max_dd, (peak - equity) / peak * 100.0)

    gross_profit = sum(t["pnl"] for t in trades if t["pnl"] > 0)
    gross_loss = -sum(t["pnl"] for t in trades if t["pnl"] < 0)

    return {
        "trades": len(trades),
        "net_pct": round((equity / equity_start - 1.0) * 100.0, 2),
        "max_dd_pct": round(max_dd, 2),
        "profit_factor": (
            round(gross_profit / gross_loss, 3) if gross_loss > 0 else None),
        "win_rate": round(wins / len(trades), 3),
        "avg_r": round(statistics.mean(t["r"] for t in trades), 3),
        "longest_loss_streak": longest_loss_streak,
        "equity_curve": curve,
    }


def buy_and_hold(m15, canonical, cost_mult):
    if len(m15) < 2:
        return {"trades": 0}
    point = _point(canonical)
    contract = _contract(canonical)
    entry = float(m15[0]["open"])
    exit_ = float(m15[-1]["close"])
    spread_cost = cost_mult * (
        float(m15[0].get("spread") or 0) * point
        + float(m15[-1].get("spread") or 0) * point
    ) * contract * 0.01
    commission = cost_mult * float(
        (getattr(config, "COMMISSION_PER_LOT_USD", {}) or {})
        .get(canonical, 0.0)) * 0.01
    pnl = (exit_ - entry) * contract * 0.01 - spread_cost - commission
    return {
        "trades": 1,
        "net_pct": round(pnl / 10000.0 * 100.0, 3),
        "note": f"entry {entry} exit {exit_}",
    }


def ma_baseline_signals(m15, fast_p=50, slow_p=200):
    fast = ema(m15, fast_p)
    slow = ema(m15, slow_p)
    out = []
    for i in range(1, len(m15)):
        if None in (fast[i], slow[i], fast[i - 1], slow[i - 1]):
            continue
        if fast[i - 1] <= slow[i - 1] and fast[i] > slow[i]:
            out.append((i, "BUY"))
        elif fast[i - 1] >= slow[i - 1] and fast[i] < slow[i]:
            out.append((i, "SELL"))
    return out


def run_symbol(canonical, root, fast_p=20, slow_p=50, stop_mult=1.5,
               target_mult=3.0, cost_mults=(1.0, 2.0, 4.0),
               label="base", equiv_samples=40):
    m15 = hist.read_rows(canonical, "M15", root=root)
    h1 = hist.read_rows(canonical, "H1", root=root)

    if len(m15) < 500 or len(h1) < 250:
        return {"error": f"insufficient bars M15={len(m15)} H1={len(h1)}"}

    mismatches, checked = check_equivalence(
        m15, h1, fast_p, slow_p, samples=equiv_samples)
    if mismatches:
        return {"error": f"equivalence check FAILED: "
                         f"{mismatches}/{checked} sampled bars disagree "
                         f"with entry_strategy.observe()"}

    atr_series = atr(m15, es.ATR_PERIOD)
    signals = generate_signals(m15, h1, fast_p, slow_p)
    ma_signals = ma_baseline_signals(m15)

    result = {
        "symbol": canonical,
        "root": root,
        "bars_m15": len(m15),
        "first": datetime.fromtimestamp(
            m15[0]["time"], tz=timezone.utc).strftime("%Y-%m-%d"),
        "last": datetime.fromtimestamp(
            m15[-1]["time"], tz=timezone.utc).strftime("%Y-%m-%d"),
        "equivalence_checked": checked,
        "variants": {},
    }

    for mult in cost_mults:
        trades = simulate(m15, signals, atr_series, canonical,
                          stop_mult, target_mult, mult)
        m = metrics(trades)
        curve = m.pop("equity_curve", [])
        result["variants"][f"{label}@x{mult:g}"] = m

        # Yearly folds (reporting slices; parameters are fixed, so
        # every fold is out-of-sample by construction).
        by_year = {}
        for t in trades:
            by_year.setdefault(t["year"], []).append(t)
        result["variants"][f"{label}@x{mult:g}"]["by_year"] = {
            y: {k: v for k, v in metrics(ts).items()
                if k != "equity_curve"}
            for y, ts in sorted(by_year.items())
        }

        ma_trades = simulate(m15, ma_signals, atr_series, canonical,
                             stop_mult, target_mult, mult)
        ma_m = metrics(ma_trades)
        ma_m.pop("equity_curve", None)
        result["variants"][f"MA50/200@x{mult:g}"] = ma_m

        result["variants"][f"buyhold@x{mult:g}"] = buy_and_hold(
            m15, canonical, mult)

        # Equity curve CSV for the base variant at 1x.
        if mult == 1.0 and label == "base":
            out_dir = os.path.join(
                os.path.dirname(os.path.dirname(
                    os.path.abspath(__file__))), "reports")
            os.makedirs(out_dir, exist_ok=True)
            path = os.path.join(
                out_dir, f"ema_walkforward_{canonical}.csv")
            with open(path, "w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(["exit_time", "equity_usd_10k_base"])
                for ts, eq in curve:
                    writer.writerow([
                        datetime.fromtimestamp(
                            ts, tz=timezone.utc).isoformat(), round(eq, 2)])
            result["equity_csv"] = path

    return result


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="ema_cross walk-forward research run.")
    parser.add_argument("--symbol", default="XAUUSD")
    parser.add_argument("--root", default="broker",
                        choices=["broker", "binance"])
    parser.add_argument("--fast", type=int, default=20)
    parser.add_argument("--slow", type=int, default=50)
    parser.add_argument("--stop-mult", type=float, default=1.5)
    parser.add_argument("--target-mult", type=float, default=3.0)
    parser.add_argument("--label", default="base")
    parser.add_argument("--equiv-samples", type=int, default=40)
    args = parser.parse_args(argv)

    root = None
    if args.root == "binance":
        root = str(hist.ROOT.replace("history", "history_binance"))

    result = run_symbol(
        args.symbol, root=root, fast_p=args.fast, slow_p=args.slow,
        stop_mult=args.stop_mult, target_mult=args.target_mult,
        label=args.label, equiv_samples=args.equiv_samples)

    print(f"{args.symbol} [{args.root}] bars={result.get('bars_m15')} "
          f"{result.get('first')}..{result.get('last')} "
          f"equiv_checked={result.get('equivalence_checked')}")
    if "error" in result:
        print(f"ERROR: {result['error']}")
        return 1

    for name, m in result["variants"].items():
        if "by_year" in m:
            years = " ".join(
                f"{y}:n={v.get('trades',0)}/"
                f"{v.get('net_pct',0)}%/PF{v.get('profit_factor')}"
                for y, v in m["by_year"].items())
            summary = {k: v for k, v in m.items() if k != "by_year"}
        else:
            years = ""
            summary = m
        print(f"  {name}: {summary}")
        if years:
            print(f"    by_year: {years}")

    if result.get("equity_csv"):
        print(f"  equity curve: {result['equity_csv']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
