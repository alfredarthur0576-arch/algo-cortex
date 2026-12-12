"""
Track A candidates C1-C8 - preregistered in docs/TRIAL_LOG.md
(2026-12-12, committed before testing). Same harness and costs as
the ema_cross runs (tools/ema_walkforward), GATES.md as amended:
price-terms stress (gold +0.25/+0.50/+1.00 per oz; BTC/ETH
+10/+25/+50 per coin; others % of median close), pass line at the
middle level, R-multiples primary, phase splits, pooled + per
symbol.

Usage:
    python tools/tracka_candidates.py                # C1-C6 rerun + pooled + sizing
    python tools/tracka_candidates.py --neighbours   # C2/C3/C6 grids
    python tools/tracka_candidates.py --cross-market # frozen C2/C3 elsewhere
    python tools/tracka_candidates.py --c7c8         # pyramid + re-entry
    python tools/tracka_candidates.py --only C2
"""

import argparse
import json
import os
import random
import statistics
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import config
from data import history as hist
from indicators import atr, ema
from tools.ema_walkforward import (
    _contract, _point, buy_and_hold, ma_baseline_signals, metrics,
    phase_label, scenarios_for, simulate, _sma,
)

OUT_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "reports")


# ============================================================
# CANDIDATE SIGNAL GENERATORS (preregistered rules, verbatim)
# ============================================================

def donchian(bars, lookback=55, long_only=False, ma_period=None):
    """Close beyond the prior-lookback channel (signal bar excluded)."""
    closes = [float(b["close"]) for b in bars]
    ma = _sma(closes, ma_period) if ma_period else [None] * len(bars)
    out = []

    for i in range(lookback, len(bars)):
        window = bars[i - lookback:i]
        prior_high = max(float(b["high"]) for b in window)
        prior_low = min(float(b["low"]) for b in window)
        close = closes[i]

        if ma_period and (ma[i] is None or close <= ma[i]):
            continue

        if close > prior_high:
            out.append((i, "BUY"))
        elif close < prior_low and not long_only:
            out.append((i, "SELL"))

    return out


def donchian_exit_map(bars, exit_len):
    """
    {fill_bar_index: direction} for Donchian-exit neighbours: a long
    exits at the next open after a close below the prior exit_len
    low; shorts mirrored. Keyed by the FILL bar (signal bar + 1).
    """
    out = {}
    for i in range(exit_len, len(bars)):
        window = bars[i - exit_len:i]
        prior_high = max(float(b["high"]) for b in window)
        prior_low = min(float(b["low"]) for b in window)
        close = float(bars[i]["close"])
        if close < prior_low:
            out[i + 1] = "BUY"
        elif close > prior_high:
            out[i + 1] = "SELL"
    return out


def pullback(bars):
    """EMA50 trend + EMA20 touch pullback (see TRIAL_LOG C5)."""
    fast = ema(bars, 20)
    trend = ema(bars, 50)
    out = []

    for i in range(55, len(bars)):
        if None in (fast[i], trend[i], trend[i - 5]):
            continue
        close = float(bars[i]["close"])
        was_up = close > trend[i] and trend[i] > trend[i - 5]
        was_down = close < trend[i] and trend[i] < trend[i - 5]

        if was_up and float(bars[i]["low"]) <= fast[i]:
            out.append((i, "BUY"))
        elif was_down and float(bars[i]["high"]) >= fast[i]:
            out.append((i, "SELL"))

    return out


def structure(bars, fractal=5, ma_filter=False):
    """
    Fractal swings (window `fractal`, odd); entry on close beyond
    the last confirmed swing in a confirmed HH/HL (or LL/LH)
    structure. Stop = last confirmed opposite swing. Optional
    200-bar MA filter: longs only above it, shorts only below.
    """
    half = fractal // 2
    highs = []
    lows = []

    for j in range(half, len(bars) - half):
        window = bars[j - half:j + half + 1]
        centre_h = float(bars[j]["high"])
        centre_l = float(bars[j]["low"])
        if centre_h == max(float(b["high"]) for b in window) \
                and centre_h > float(bars[j - half]["high"]) \
                and centre_h > float(bars[j + half]["high"]):
            highs.append((j + half, centre_h))
        if centre_l == min(float(b["low"]) for b in window) \
                and centre_l < float(bars[j - half]["low"]) \
                and centre_l < float(bars[j + half]["low"]):
            lows.append((j + half, centre_l))

    closes = [float(b["close"]) for b in bars]
    ma = _sma(closes, 200) if ma_filter else [None] * len(bars)

    out = []
    ch = []
    cl = []
    hi_ptr = 0
    lo_ptr = 0

    for i in range(len(bars)):
        while hi_ptr < len(highs) and highs[hi_ptr][0] <= i:
            ch.append(highs[hi_ptr])
            hi_ptr += 1
        while lo_ptr < len(lows) and lows[lo_ptr][0] <= i:
            cl.append(lows[lo_ptr])
            lo_ptr += 1

        if len(ch) < 2 or len(cl) < 2:
            continue

        close = float(bars[i]["close"])
        up = ch[-1][1] > ch[-2][1] and cl[-1][1] > cl[-2][1]
        down = ch[-1][1] < ch[-2][1] and cl[-1][1] < cl[-2][1]

        if ma_filter and ma[i] is None:
            continue

        if up and close > ch[-1][1] \
                and (not ma_filter or close > ma[i]):
            out.append((i, "BUY", cl[-1][1]))
        elif down and close < cl[-1][1] \
                and (not ma_filter or close < ma[i]):
            out.append((i, "SELL", ch[-1][1]))

    return out


GENERATORS = {
    "C1": lambda bars: donchian(bars, 55),
    "C2": lambda bars: donchian(bars, 55),
    "C3": lambda bars: donchian(bars, 55, long_only=True, ma_period=200),
    "C4": lambda bars: donchian(bars, 55, long_only=True, ma_period=200),
    "C5": pullback,
    "C6": lambda bars: structure(bars, fractal=5),
}


def c8_reset_bars(bars, lookback=55):
    """Bars where a long closes back below the prior channel high."""
    out = {}
    for i in range(lookback, len(bars)):
        prior_high = max(float(b["high"]) for b in bars[i - lookback:i])
        if float(bars[i]["close"]) < prior_high:
            out[i] = True
    return out


# ============================================================
# DATASETS (generic: CANONICAL-source-TF)
# ============================================================

def load_dataset(name):
    parts = name.split("-")
    if len(parts) != 3:
        raise ValueError(f"dataset name must be CANON-source-TF: {name!r}")
    canonical, source, tf = parts

    if source == "broker":
        root = None
    elif source == "binance":
        root = str(hist.ROOT).replace("history", "history_binance")
    elif source == "yahoo":
        root = str(hist.ROOT).replace("history", "history_yahoo")
    else:
        raise ValueError(f"unknown source {source!r} in {name!r}")

    bars = hist.read_rows(canonical, tf, root=root)

    # Yahoo bars carry no spread. For XAUUSD stamp the median broker
    # spread (points) onto zero-spread bars so costing is honest;
    # other Yahoo markets keep 0 and rely on the stress scenarios.
    if canonical == "XAUUSD" and source == "yahoo" and bars:
        broker_rows = hist.read_rows("XAUUSD", tf)
        vals = sorted(float(r.get("spread") or 0) for r in broker_rows)
        median_spread = vals[len(vals) // 2] if vals else 0
        for bar in bars:
            if not bar.get("spread"):
                bar["spread"] = median_spread

    return canonical, bars, name


CANDIDATE_DATASETS = {
    "C1": ["XAUUSD-broker-H4", "BTCUSD-binance-H4"],
    "C2": ["XAUUSD-yahoo-D1", "BTCUSD-binance-D1"],
    "C3": ["XAUUSD-yahoo-D1", "BTCUSD-binance-D1"],
    "C4": ["XAUUSD-broker-H4", "BTCUSD-binance-H4"],
    "C5": ["XAUUSD-broker-H4", "BTCUSD-binance-H4"],
    "C6": ["XAUUSD-broker-H4", "BTCUSD-binance-H4"],
    "C7": ["XAUUSD-yahoo-D1", "BTCUSD-binance-D1"],
    "C8": ["XAUUSD-yahoo-D1", "BTCUSD-binance-D1"],
}

CROSS_MARKETS = [
    "XAGUSD-yahoo-D1", "XPTUSD-yahoo-D1", "ETHUSD-binance-D1",
    "EURUSD-broker-D1", "GBPUSD-broker-D1", "USDJPY-broker-D1",
    "SPX500-yahoo-D1", "NDX100-yahoo-D1", "DJI30-yahoo-D1",
]


# ============================================================
# GENERIC VARIANT RUNNER
# ============================================================

def _phase_split(trades, bars):
    if not trades:
        return {}
    closes = [float(b["close"]) for b in bars]
    sma200 = _sma(closes, 200)
    out = {}
    for phase in ("bull", "range", "bear"):
        ts = [t for t in trades if t.get("phase") == phase]
        if ts:
            sub = metrics(ts)
            sub.pop("equity_curve", None)
            out[phase] = sub
    return out


def run_variant(label, canonical, bars, signals, scenarios=None,
                stop_mult=1.5, target_mult=3.0, risk_cap_atr=None,
                exit_at_open=None, reentry_window_bars=None,
                reset_bars=None, simulator=None):
    if len(bars) < 300:
        return {"label": label, "error": f"insufficient bars {len(bars)}"}

    atr_series = atr(bars, 14)
    closes = [float(b["close"]) for b in bars]
    sma200 = _sma(closes, 200)

    if scenarios is None:
        scenarios = scenarios_for(canonical, bars)

    result = {"label": label, "symbol": canonical, "bars": len(bars),
              "scenarios": {}}
    base_trades = []

    for suffix, mult, stress in scenarios:
        if simulator is not None:
            trades = simulator(bars, signals, atr_series, canonical,
                               stress_price=stress)
        else:
            trades = simulate(
                bars, signals, atr_series, canonical, stop_mult,
                target_mult, mult, stress_price=stress,
                risk_cap_atr=risk_cap_atr, exit_at_open=exit_at_open,
                reentry_window_bars=reentry_window_bars,
                reset_bars=reset_bars)

        for t in trades:
            t["phase"] = phase_label(
                closes[t["entry_idx"]], sma200[t["entry_idx"]])

        if suffix == "base":
            base_trades = trades

        m = metrics(trades)
        m.pop("equity_curve", None)
        by_phase = _phase_split(trades, bars)
        if by_phase:
            m["by_phase"] = by_phase

        result["scenarios"][suffix] = {
            "candidate": m,
            "buyhold": buy_and_hold(bars, canonical, mult,
                                    stress_price=stress),
        }

    result["_trades_base"] = base_trades
    return result


def _print_result(result):
    if "error" in result:
        print(f"{result['label']}: ERROR {result['error']}")
        return
    print(f"{result['label']} bars={result['bars']}")
    for suffix, scen in result["scenarios"].items():
        m = scen["candidate"]
        phases = " ".join(
            f"{p}:n={v.get('trades',0)}/avgR{v.get('avg_r')}"
            for p, v in (m.get("by_phase") or {}).items())
        print(f"  @{suffix}: trades={m.get('trades')} "
              f"net%={m.get('net_pct')} PFnet={m.get('net_profit_factor')} "
              f"PFgross={m.get('gross_profit_factor')} "
              f"avgR={m.get('avg_r')} win={m.get('win_rate')} "
              f"DD%={m.get('max_dd_pct')} streak={m.get('longest_loss_streak')}")
        if phases:
            print(f"    phases: {phases}")
        bh = scen["buyhold"]
        print(f"    B&H unlevered net%={bh.get('unlevered_net_pct')} "
              f"(gross {bh.get('unlevered_gross_pct')}%)")


def _base_and_middle(canonical, bars):
    scenarios = scenarios_for(canonical, bars)
    return [scenarios[0], scenarios[2]]


# ============================================================
# C7 PYRAMID SIMULATOR (preregistered in TRIAL_LOG)
# ============================================================

def simulate_pyramid(bars, signals, atr_series, canonical,
                     stress_price=0.0, lot=0.01):
    """
    C3 + pyramiding: add 1 unit every +0.5xATR0 close beyond the
    initial entry, max 4 units total; stop = initial 1.5xATR stop
    until the first add fills, then breakeven (initial entry) for
    all units; target = initial entry + 3.0xATR0 for all units.
    Long-only (C3 signals). R is measured on the single-unit risk.
    """
    point = _point(canonical)
    contract = _contract(canonical)
    commission = float(
        (getattr(config, "COMMISSION_PER_LOT_USD", {}) or {})
        .get(canonical, 0.0)) * lot
    btc_floor = float(
        getattr(config, "BTCUSD_ASSUMED_SPREAD_FLOOR", 0.0) or 0.0)

    def spread_price(bar):
        value = float(bar.get("spread") or 0) * point
        if canonical == "BTCUSD":
            value = max(value, btc_floor)
        return value

    trades = []
    free_at = 0

    for signal in signals:
        sig_idx, direction = signal[0], signal[1]
        if direction != "BUY":
            continue
        entry_idx = sig_idx + 1
        if entry_idx >= len(bars) or entry_idx < free_at:
            continue
        atr0 = atr_series[sig_idx]
        if atr0 is None or float(atr0) <= 0:
            continue
        atr0 = float(atr0)
        entry = float(bars[entry_idx]["open"])
        target = entry + 3.0 * atr0

        units = [(entry, entry_idx)]       # (price, bar index)
        pending = 0                        # adds scheduled at next open
        adds_done = 0
        stop = entry - 1.5 * atr0
        exit_idx = None
        exit_price = None

        j = entry_idx
        while j < len(bars):
            bar = bars[j]
            op, hi, lo = float(bar["open"]), float(bar["high"]), float(bar["low"])

            # Scheduled adds fill at this bar's open.
            while pending > 0 and len(units) < 4:
                units.append((op, j))
                pending -= 1
                adds_done += 1
                stop = entry  # breakeven for the whole chain

            if op <= stop:
                exit_price, exit_idx = op, j
                break
            if lo <= stop:
                exit_price, exit_idx = stop, j
                break
            if hi >= target:
                # Only units already open participate; a unit added
                # at this bar's open is open, later adds are not.
                exit_price, exit_idx = target, j
                break

            close = float(bar["close"])
            while len(units) + pending < 4 and \
                    close >= entry + (adds_done + pending + 1) * 0.5 * atr0:
                pending += 1

            j += 1

        if exit_idx is None:
            continue

        gross = sum((exit_price - u_price) * contract * lot
                    for u_price, _ui in units)
        cost = 0.0
        for _u_price, u_idx in units:
            cost += 1.1 * spread_price(bars[u_idx]) * contract * lot
            cost += 1.1 * spread_price(bars[exit_idx]) * contract * lot
            cost += commission + stress_price * contract * lot
        pnl = gross - cost
        risk = 1.5 * atr0 * contract * lot

        trades.append({
            "entry_time": bars[entry_idx]["time"],
            "exit_time": bars[exit_idx]["time"],
            "entry_idx": entry_idx,
            "direction": "BUY",
            "entry": entry,
            "exit": exit_price,
            "gross": gross,
            "pnl": pnl,
            "r": pnl / risk if risk > 0 else 0.0,
            "gross_r": gross / risk if risk > 0 else 0.0,
            "risk_usd": risk,
            "units": len(units),
            "year": datetime.fromtimestamp(
                bars[entry_idx]["time"], tz=timezone.utc).year,
        })
        free_at = exit_idx + 1

    return trades


# ============================================================
# SIZING / MONTE CARLO (task 5)
# ============================================================

def sizing_report(trades, label):
    if not trades:
        print(f"sizing {label}: no trades")
        return {}

    rs = [t["r"] for t in trades]
    risks = sorted(t.get("risk_usd", 0.0) for t in trades)
    start = min(t["entry_time"] for t in trades)
    end = max(t["exit_time"] for t in trades)
    years = max((end - start) / (365.25 * 86400), 0.01)

    def _curve(frac, order):
        equity = 1.0
        peak = 1.0
        max_dd = 0.0
        peak_i = 0
        longest_under = 0
        times = [trades[i]["exit_time"] for i in order]
        for k, idx in enumerate(order):
            equity *= max(1.0 + frac * rs[idx], 0.01)
            if equity >= peak:
                peak = equity
                peak_i = k
            else:
                max_dd = max(max_dd, (peak - equity) / peak)
                span_days = (times[k] - times[peak_i]) / 86400.0
                longest_under = max(longest_under, span_days)
        cagr = equity ** (1.0 / years) - 1.0
        return {
            "final_multiple": round(equity, 3),
            "cagr_pct": round(cagr * 100, 2),
            "max_dd_pct": round(max_dd * 100, 2),
            "longest_underwater_days": round(longest_under, 1),
            "calmar": round(cagr / max_dd, 3) if max_dd > 0 else None,
        }

    order = list(range(len(rs)))
    out = {}
    for frac in (0.005, 0.01, 0.02):
        out[f"risk_{frac:g}"] = _curve(frac, order)

    rng = random.Random(11)
    mc_dds = []
    for _ in range(2000):
        shuffled = order[:]
        rng.shuffle(shuffled)
        mc_dds.append(_curve(0.01, shuffled)["max_dd_pct"])
    mc_dds.sort()
    out["mc_maxdd_p95_at_1pct"] = mc_dds[int(len(mc_dds) * 0.95) - 1]

    median_risk = risks[len(risks) // 2]
    p90_risk = risks[int(len(risks) * 0.90) - 1]
    out["min_account"] = {
        "median_risk_usd_at_min_lot": round(median_risk, 2),
        "p90_risk_usd_at_min_lot": round(p90_risk, 2),
        "at_1pct_median": round(median_risk / 0.01, 0),
        "at_2pct_median": round(median_risk / 0.02, 0),
        "at_1pct_p90": round(p90_risk / 0.01, 0),
        "at_2pct_p90": round(p90_risk / 0.02, 0),
    }
    print(f"sizing {label}: {out}")
    return out


# ============================================================
# MODES
# ============================================================

def run_base(only):
    results = []
    pooled_sources = {}
    for candidate_id in only:
        for dataset_name in CANDIDATE_DATASETS[candidate_id]:
            canonical, bars, label = load_dataset(dataset_name)
            signals = GENERATORS[candidate_id](bars)
            result = run_variant(
                f"{candidate_id} {label}", canonical, bars, signals,
                risk_cap_atr=3.0 if candidate_id == "C6" else None)
            results.append(result)
            _print_result(result)
            if candidate_id in ("C2", "C3"):
                pooled_sources.setdefault(candidate_id, []).append(
                    (dataset_name, result))

    # Pooled gold+BTC for the trade-count clause (task 4).
    for candidate_id, runs in pooled_sources.items():
        trades = []
        for _name, res in runs:
            trades.extend(res.get("_trades_base") or [])
        trades.sort(key=lambda t: t["entry_time"])
        m = metrics(trades)
        m.pop("equity_curve", None)
        closes_phase = {}
        print(f"POOLED {candidate_id} gold+BTC @base: {m}")
        sizing_report(trades, f"{candidate_id} pooled")

    for candidate_id in ("C2", "C3"):
        for _name, res in pooled_sources.get(candidate_id, []):
            sizing_report(res.get("_trades_base") or [],
                          f"{candidate_id} {res.get('label')}")

    return results


def run_neighbours():
    results = []

    def add(label, canonical, bars, signals, **kw):
        scenarios = _base_and_middle(canonical, bars)
        result = run_variant(label, canonical, bars, signals,
                             scenarios=scenarios, **kw)
        results.append(result)
        _print_result(result)

    for dataset_name in CANDIDATE_DATASETS["C2"]:
        canonical, bars, label = load_dataset(dataset_name)
        for entry_len in (20, 30, 40, 80):
            add(f"C2-entry{entry_len} {label}", canonical, bars,
                donchian(bars, entry_len))
        for exit_len in (10, 20, 30):
            add(f"C2-exit{exit_len} {label}", canonical, bars,
                donchian(bars, 55),
                exit_at_open=donchian_exit_map(bars, exit_len))
        for sm, tm in ((1.25, 2.5), (1.75, 3.5)):
            add(f"C2-atr{sm}/{tm} {label}", canonical, bars,
                donchian(bars, 55), stop_mult=sm, target_mult=tm)
        add(f"C2-filterON {label}", canonical, bars,
            donchian(bars, 55, long_only=False, ma_period=200))

    for dataset_name in CANDIDATE_DATASETS["C3"]:
        canonical, bars, label = load_dataset(dataset_name)
        for entry_len in (20, 30, 40, 80):
            add(f"C3-entry{entry_len} {label}", canonical, bars,
                donchian(bars, entry_len, long_only=True, ma_period=200))
        for exit_len in (10, 20, 30):
            add(f"C3-exit{exit_len} {label}", canonical, bars,
                donchian(bars, 55, long_only=True, ma_period=200),
                exit_at_open=donchian_exit_map(bars, exit_len))
        for sm, tm in ((1.25, 2.5), (1.75, 3.5)):
            add(f"C3-atr{sm}/{tm} {label}", canonical, bars,
                donchian(bars, 55, long_only=True, ma_period=200),
                stop_mult=sm, target_mult=tm)

    for dataset_name in CANDIDATE_DATASETS["C6"]:
        canonical, bars, label = load_dataset(dataset_name)
        for fractal in (3, 7):
            add(f"C6-fractal{fractal} {label}", canonical, bars,
                structure(bars, fractal=fractal), risk_cap_atr=3.0)
        for tm in (2.5, 3.5):
            add(f"C6-target{tm} {label}", canonical, bars,
                structure(bars, fractal=5), target_mult=tm,
                risk_cap_atr=3.0)
        for cap in (2.0, 4.0):
            add(f"C6-riskcap{cap} {label}", canonical, bars,
                structure(bars, fractal=5), risk_cap_atr=cap)
        add(f"C6-filterON {label}", canonical, bars,
            structure(bars, fractal=5, ma_filter=True), risk_cap_atr=3.0)

    return results


def run_cross_market():
    results = []
    datasets = CROSS_MARKETS + CANDIDATE_DATASETS["C2"][:1] \
        + CANDIDATE_DATASETS["C2"][1:]
    # Gold/BTC rows already have full runs elsewhere; cross-market
    # adds the other markets under the identical frozen rules.
    for candidate_id in ("C2", "C3"):
        for dataset_name in datasets:
            canonical, bars, label = load_dataset(dataset_name)
            signals = GENERATORS[candidate_id](bars)
            scenarios = _base_and_middle(canonical, bars)
            result = run_variant(
                f"{candidate_id} {label}", canonical, bars, signals,
                scenarios=scenarios)
            results.append(result)
            _print_result(result)

    # Cross-market summary at base costs.
    for candidate_id in ("C2", "C3"):
        rows = [r for r in results
                if r["label"].startswith(candidate_id + " ")]
        prof = []
        all_trades = []
        for r in rows:
            base = (r.get("scenarios") or {}).get("base", {})
            cand = base.get("candidate") or {}
            if cand.get("net_pct", 0) and cand.get("net_pct", 0) > 0:
                prof.append(r["label"])
            all_trades.extend(r.get("_trades_base") or [])
        pooled = metrics(all_trades) if all_trades else {}
        print(f"CROSS-MARKET {candidate_id}: "
              f"{len(prof)}/{len(rows)} markets profitable @base; "
              f"pooled trades={pooled.get('trades')} "
              f"netPF={pooled.get('net_profit_factor')} "
              f"avgR={pooled.get('avg_r')}")

    return results


def run_c7c8():
    results = []

    for candidate_id in ("C7", "C8"):
        for dataset_name in CANDIDATE_DATASETS[candidate_id]:
            canonical, bars, label = load_dataset(dataset_name)
            signals = donchian(bars, 55, long_only=True, ma_period=200)

            if candidate_id == "C7":
                def _sim(b, s, a, c, stress_price=0.0):
                    return simulate_pyramid(
                        b, s, a, c, stress_price=stress_price)

                result = run_variant(
                    f"C7-pyramid {label}", canonical, bars, signals,
                    simulator=_sim)
            else:
                reset = c8_reset_bars(bars, 55)
                result = run_variant(
                    f"C8-reentry {label}", canonical, bars, signals,
                    reentry_window_bars=10, reset_bars=reset)

            results.append(result)
            _print_result(result)

    return results


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Track A candidates C1-C8 (preregistered).")
    parser.add_argument("--only", default="")
    parser.add_argument("--neighbours", action="store_true")
    parser.add_argument("--cross-market", action="store_true")
    parser.add_argument("--c7c8", action="store_true")
    args = parser.parse_args(argv)

    if args.neighbours:
        results = run_neighbours()
        outfile = "tracka_neighbours.json"
    elif args.cross_market:
        results = run_cross_market()
        outfile = "tracka_crossmarket.json"
    elif args.c7c8:
        results = run_c7c8()
        outfile = "tracka_c7c8.json"
    else:
        only = ([c.strip().upper() for c in args.only.split(",")]
                if args.only else ["C1", "C2", "C3", "C4", "C5", "C6"])
        results = run_base(only)
        outfile = "tracka_results.json"

    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, outfile)
    serialisable = []
    for r in results:
        r = dict(r)
        r.pop("_trades_base", None)
        serialisable.append(r)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(serialisable, fh, indent=1, default=str)
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
