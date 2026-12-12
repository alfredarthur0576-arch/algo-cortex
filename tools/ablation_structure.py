"""
Ablation: structure-only vs +levels vs +patterns (Item H).

Preregistered in docs/TRIAL_LOG.md before this run. All three
layers share the same exit machinery (1.5x/3.0x ATR on H4) and the
same costs; only the entry filters differ, one layer at a time:

  S0  structure only: trend-aligned swing break (new ATR engine)
  S1  S0 + entry within 1.0xATR of a scored level (causal levels)
  S2  S1 + preregistered ATR trigger pattern aligned with the trade

Datasets: XAUUSD broker H4, BTCUSD Binance H4 (the C6 windows, so
the numbers are comparable to the frozen C6 trial - but this is a
DIFFERENT engine and counts as new trials, never as C6 evidence).

Usage: python tools/ablation_structure.py
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import config
from analysis import levels as levels_mod
from analysis import structure as structure_mod
from data import history as hist
from indicators import atr
from patterns.triggers import detect_trigger_patterns
from tools.ema_walkforward import (
    buy_and_hold, metrics, phase_label, scenarios_for, simulate, _sma,
)

OUT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "reports", "ablation_structure.json")


def structure_signals(bars):
    """
    Trend-aligned swing breaks from the v2 engine.

    A swing is usable only from its confirmation bar (no look-
    ahead, proven in tests/test_structure_v2.py). Trend at bar i
    comes from the last two confirmed pivots of each kind, using
    the same classify_trend the live analysis uses.
    """
    swings = structure_mod.find_swings(bars, atr_multiple=1.0)
    all_pivots = sorted(
        swings["highs"] + swings["lows"],
        key=lambda p: p["confirmed_index"])

    signals = []
    confirmed_highs = []
    confirmed_lows = []
    ptr = 0

    for i, bar in enumerate(bars):
        while ptr < len(all_pivots) \
                and all_pivots[ptr]["confirmed_index"] <= i:
            pivot = all_pivots[ptr]
            if pivot["kind"] == "HIGH":
                confirmed_highs.append(pivot)
            else:
                confirmed_lows.append(pivot)
            ptr += 1

        if len(confirmed_highs) < 2 or len(confirmed_lows) < 2:
            continue

        reading = structure_mod.classify_trend({
            "highs": confirmed_highs, "lows": confirmed_lows})
        trend = reading.get("trend")
        close = float(bar["close"])

        if trend == "UPTREND" and close > confirmed_highs[-1]["price"]:
            signals.append((i, "BUY"))
        elif trend == "DOWNTREND" \
                and close < confirmed_lows[-1]["price"]:
            signals.append((i, "SELL"))

    return signals


def level_filtered(bars, signals, canonical, atr_series):
    """S1: keep signals whose entry is within 1.0xATR of a level."""
    pip = float((config.INSTRUMENTS.get(canonical) or {})
                .get("pip", 0.0001) or 0.0001)
    kept = []

    for sig_idx, direction in signals:
        atr_value = atr_series[sig_idx]
        if not atr_value:
            continue
        truncated = {"H4": bars[:sig_idx + 1]}
        result = levels_mod.compute_levels(
            truncated, "H4", pip_size=pip,
            reference_price=float(bars[sig_idx]["close"]),
            canonical=canonical, atr_value=float(atr_value))
        entry = float(bars[sig_idx + 1]["open"]) \
            if sig_idx + 1 < len(bars) else float(bars[sig_idx]["close"])
        near = any(
            abs(float(l["price"]) - entry) <= 1.0 * float(atr_value)
            for l in result.get("all_levels") or [])
        if near:
            kept.append((sig_idx, direction))

    return kept


def pattern_filtered(bars, signals, atr_series):
    """S2: keep signals with an aligned ATR trigger pattern at i."""
    kept = []

    for sig_idx, direction in signals:
        wanted = "BULLISH" if direction == "BUY" else "BEARISH"
        patterns = detect_trigger_patterns(
            bars, index=sig_idx, atr_value=atr_series[sig_idx])
        if any(p.get("bias") == wanted for p in patterns):
            kept.append((sig_idx, direction))

    return kept


def run_dataset(canonical, bars, label):
    atr_series = atr(bars, 14)
    closes = [float(b["close"]) for b in bars]
    sma200 = _sma(closes, 200)
    scenarios = scenarios_for(canonical, bars)

    s0 = structure_signals(bars)
    s1 = level_filtered(bars, s0, canonical, atr_series)
    s2 = pattern_filtered(bars, s1, atr_series)

    layers = {"S0-structure": s0, "S1-+levels": s1, "S2-+patterns": s2}
    result = {"dataset": label, "symbol": canonical, "bars": len(bars),
              "signals": {k: len(v) for k, v in layers.items()},
              "scenarios": {}}

    for layer_name, sigs in layers.items():
        result["scenarios"][layer_name] = {}
        for suffix, mult, stress in scenarios:
            trades = simulate(
                bars, sigs, atr_series, canonical, 1.5, 3.0, mult,
                stress_price=stress)
            for t in trades:
                t["phase"] = phase_label(
                    closes[t["entry_idx"]], sma200[t["entry_idx"]])

            m = metrics(trades)
            m.pop("equity_curve", None)

            by_phase = {}
            for phase in ("bull", "range", "bear"):
                ts = [t for t in trades if t["phase"] == phase]
                if ts:
                    sub = metrics(ts)
                    sub.pop("equity_curve", None)
                    by_phase[phase] = sub
            if by_phase:
                m["by_phase"] = by_phase

            result["scenarios"][layer_name][suffix] = m

    result["buyhold"] = {
        suffix: buy_and_hold(bars, canonical, mult, stress_price=stress)
        for suffix, mult, stress in scenarios
    }
    return result


def _print(result):
    print(f"{result['dataset']} bars={result['bars']} "
          f"signals={result['signals']}")
    for layer, scen in result["scenarios"].items():
        for suffix, m in scen.items():
            phases = " ".join(
                f"{p}:n={v.get('trades',0)}/avgR{v.get('avg_r')}"
                for p, v in (m.get("by_phase") or {}).items())
            print(f"  {layer} @{suffix}: trades={m.get('trades')} "
                  f"net%={m.get('net_pct')} PFnet={m.get('net_profit_factor')} "
                  f"PFgross={m.get('gross_profit_factor')} "
                  f"avgR={m.get('avg_r')} win={m.get('win_rate')} "
                  f"DD%={m.get('max_dd_pct')}")
            if phases:
                print(f"    phases: {phases}")
    bh = result["buyhold"].get("base") or {}
    print(f"  B&H unlevered net%={bh.get('unlevered_net_pct')} "
          f"(gross {bh.get('unlevered_gross_pct')}%)")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Structure ablation S0/S1/S2 (Item H).")
    args = parser.parse_args(argv)

    datasets = [
        ("XAUUSD", hist.read_rows("XAUUSD", "H4"), "XAUUSD-broker-H4"),
        ("BTCUSD", hist.read_rows(
            "BTCUSD", "H4",
            root=str(hist.ROOT).replace("history", "history_binance")),
         "BTCUSD-binance-H4"),
    ]

    results = []
    for canonical, bars, label in datasets:
        result = run_dataset(canonical, bars, label)
        results.append(result)
        _print(result)

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as fh:
        json.dump(results, fh, indent=1, default=str)
    print(f"wrote {OUT_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
