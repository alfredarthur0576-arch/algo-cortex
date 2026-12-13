"""
Item 5 second-family research: band-fade mean reversion
(preregistered in docs/TRIAL_LOG.md 2026-12-13 before
running; family 7 in docs/GATES.md).

Frozen base: D1 closes beyond SMA20 ± 2.0 pstdev bands fade
(opposite direction), ATR14 stop 1.5x / target 2.0x, plus
mean-cross exit at next open. Neighbours per preregistration.
Evaluated through the amended gate (per-symbol + pooled PF
at base/middle stress, block-bootstrap CI at middle, phase
splits, both counting rules) plus correlation vs C3.

Usage: python tools/bandfade_research.py
Writes reports/bandfade_research.json.
"""

import json
import math
import os
import statistics
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

from indicators import atr
from tools.ema_walkforward import _sma, phase_label, simulate
from tools.portfolio_research import block_bootstrap_pf, pool_metrics
from tools.tracka_candidates import (
    GENERATORS, _base_and_middle, load_dataset,
)

OUT = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "reports",
    "bandfade_research.json")
DATASETS = ("XAUUSD-yahoo-D1", "BTCUSD-binance-D1")

CONFIGS = [
    {"name": "base", "band": 2.0, "stop": 1.5, "target": 2.0,
     "mean_exit": True},
    {"name": "band1.5", "band": 1.5, "stop": 1.5, "target": 2.0,
     "mean_exit": True},
    {"name": "band2.5", "band": 2.5, "stop": 1.5, "target": 2.0,
     "mean_exit": True},
    {"name": "atr1.25_1.75", "band": 2.0, "stop": 1.25,
     "target": 1.75, "mean_exit": True},
    {"name": "atr2.0_2.5", "band": 2.0, "stop": 2.0,
     "target": 2.5, "mean_exit": True},
    {"name": "nomeanexit", "band": 2.0, "stop": 1.5,
     "target": 2.0, "mean_exit": False},
]


def bandfade_signals(bars, band_mult=2.0, period=20):
    closes = [float(b["close"]) for b in bars]
    out = []
    for i in range(period, len(bars)):
        window = closes[i - period + 1:i + 1]
        mean = sum(window) / period
        sd = statistics.pstdev(window)
        if sd <= 0:
            continue
        close = closes[i]
        if close < mean - band_mult * sd:
            out.append((i, "BUY"))
        elif close > mean + band_mult * sd:
            out.append((i, "SELL"))
    return out


def mean_cross_exit_map(bars, period=20):
    closes = [float(b["close"]) for b in bars]
    sma = _sma(closes, period)
    out = {}
    for i in range(period, len(bars)):
        if sma[i] is None or sma[i - 1] is None:
            continue
        if closes[i] > sma[i] and closes[i - 1] <= sma[i - 1]:
            out[i + 1] = "BUY"
        elif closes[i] < sma[i] and closes[i - 1] >= sma[i - 1]:
            out[i + 1] = "SELL"
    return out


def run_config(cfg):
    result = {"config": cfg["name"], "by_dataset": {}}
    pooled = {"base": [], "mid": []}
    for ds in DATASETS:
        canonical, bars, label = load_dataset(ds)
        signals = bandfade_signals(bars, cfg["band"])
        atr_series = atr(bars, 14)
        closes = [float(b["close"]) for b in bars]
        sma200 = _sma(closes, 200)
        scenarios = _base_and_middle(canonical, bars)
        exit_map = (mean_cross_exit_map(bars)
                    if cfg["mean_exit"] else None)
        ds_entry = {}
        for scen_idx, (suffix, mult, stress) in enumerate(scenarios):
            suffix = "base" if scen_idx == 0 else "mid"
            trades = simulate(
                bars, signals, atr_series, canonical,
                cfg["stop"], cfg["target"], mult,
                stress_price=stress, exit_at_open=exit_map)
            for t in trades:
                t["phase"] = phase_label(
                    closes[t["entry_idx"]], sma200[t["entry_idx"]])
                t["market"] = canonical
            ds_entry[suffix] = pool_metrics(trades)
            pooled[suffix].extend(trades)
        result["by_dataset"][label] = ds_entry
    result["pooled"] = {k: pool_metrics(v) for k, v in pooled.items()}
    rs_mid = [float(t["r"]) for t in pooled["mid"]]
    result["pooled_mid_ci"] = block_bootstrap_pf(rs_mid)
    # Phase splits at base (pooled).
    phases = {}
    for phase in ("bull", "range", "bear"):
        sub = [t for t in pooled["base"] if t.get("phase") == phase]
        if sub:
            phases[phase] = pool_metrics(sub)
    result["by_phase_base"] = phases
    # Per-year PF at base (variant-tier every-year check).
    years = defaultdict(list)
    for t in pooled["base"]:
        years[t["year"]].append(float(t["r"]))
    result["losing_years_base"] = {
        str(y): round(sum(v), 2) for y, v in sorted(years.items())
        if sum(v) < 0}
    result["_pooled_base_trades"] = pooled["base"]
    result["_pooled_mid_trades"] = pooled["mid"]
    return result


def correlation_vs_c3(fade_base_trades):
    """Daily realised-return correlation + signal-day agreement
    vs frozen C3 (base costs, gold+BTC)."""
    from datetime import datetime, timezone

    def daily(trades):
        out = defaultdict(float)
        for t in trades:
            day = datetime.fromtimestamp(
                float(t["exit_time"]), timezone.utc).date().isoformat()
            # R as the common unit (dollars are contract-bound).
            out[day] += float(t["r"])
        return out

    fade_daily = daily(fade_base_trades)
    c3_daily = {}
    c3_signals = {}
    for ds in DATASETS:
        canonical, bars, _label = load_dataset(ds)
        sigs = GENERATORS["C3"](bars)
        scenarios = _base_and_middle(canonical, bars)
        trades = simulate(bars, sigs, atr(bars, 14), canonical,
                          1.5, 3.0, scenarios[0][1],
                          stress_price=scenarios[0][2])
        d = daily(trades)
        for k, v in d.items():
            c3_daily[k] = c3_daily.get(k, 0.0) + v
        for idx, direction in sigs:
            day = datetime.fromtimestamp(
                float(bars[idx]["time"]),
                timezone.utc).date().isoformat()
            c3_signals[(canonical, day)] = direction

    days = sorted(set(fade_daily) | set(c3_daily))
    xs = [c3_daily.get(d, 0.0) for d in days]
    ys = [fade_daily.get(d, 0.0) for d in days]
    if len(days) > 2:
        mx, my = statistics.mean(xs), statistics.mean(ys)
        num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
        den = math.sqrt(sum((x - mx) ** 2 for x in xs)
                        * sum((y - my) ** 2 for y in ys))
        corr = round(num / den, 3) if den else None
    else:
        corr = None

    fade_signals = {}
    for ds in DATASETS:
        canonical, bars, _label = load_dataset(ds)
        for idx, direction in bandfade_signals(bars, 2.0):
            day = datetime.fromtimestamp(
                float(bars[idx]["time"]),
                timezone.utc).date().isoformat()
            fade_signals[(canonical, day)] = direction
    shared = set(fade_signals) & set(c3_signals)
    agree = sum(1 for k in shared
                if fade_signals[k] == c3_signals[k])
    return {
        "daily_realised_r_correlation": corr,
        "shared_signal_days": len(shared),
        "direction_agreement": (
            round(agree / len(shared), 3) if shared else None),
        "fade_signal_days": len(fade_signals),
        "c3_signal_days": len(c3_signals),
    }


def main():
    report = {"configs": {}}
    base_trades = []
    for cfg in CONFIGS:
        res = run_config(cfg)
        pooled_base = res.pop("_pooled_base_trades")
        res.pop("_pooled_mid_trades")
        if cfg["name"] == "base":
            base_trades = pooled_base
        report["configs"][cfg["name"]] = res
        print("%-14s base PF=%s (n=%s) | mid PF=%s CI=%s"
              % (cfg["name"], res["pooled"]["base"]["net_pf"],
                 res["pooled"]["base"]["trades"],
                 res["pooled"]["mid"]["net_pf"],
                 res["pooled_mid_ci"].get("pf_ci")))

    report["correlation_vs_c3"] = correlation_vs_c3(base_trades)
    print("correlation vs C3:", report["correlation_vs_c3"])

    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, default=str)
    print("wrote", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
