"""
Track A candidates C1-C6 - preregistered in docs/TRIAL_LOG.md
(2026-12-12, committed before any run). Same harness, same costs,
same metrics as the ema_cross runs: tools/ema_walkforward.simulate
plus phase splits per GATES.md.

    C1 Donchian 55/20 breakout, H4, both directions
    C2 Donchian 55/20 breakout, D1, both directions
    C3 Donchian long-only, D1, close > 200-day MA
    C4 Donchian long-only, H4, close > 200-bar MA
    C5 Trend pullback, H4 (EMA50 trend + EMA20 touch)
    C6 Market structure + levels, H4 (5-bar fractals, structural
       stop, skip if structural risk > 3x ATR)

Datasets: XAUUSD H4 broker / D1 Yahoo GC=F; BTCUSD H4/D1 Binance
research (+ broker validation windows reported from the CSVs).
Gold Yahoo bars carry no spread: the median broker D1 spread (in
points) is stamped onto them for costing, documented in the log.

Usage:
    python tools/tracka_candidates.py                 # all
    python tools/tracka_candidates.py --only C1,C5
    python tools/tracka_candidates.py --dataset BTCUSD-binance-H4
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

from data import history as hist
from indicators import atr, ema
from tools.ema_walkforward import (
    DEFAULT_SCENARIOS, buy_and_hold, ma_baseline_signals, metrics,
    phase_label, simulate, _sma,
)

OUT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "reports", "tracka_results.json")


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


def structure(bars):
    """
    5-bar fractal swings; entry on close beyond the last confirmed
    swing in a confirmed HH/HL (or LL/LH) structure. Stop = last
    confirmed opposite swing, carried on the signal tuple.
    """
    highs = []
    lows = []

    for j in range(2, len(bars) - 2):
        window = bars[j - 2:j + 3]
        centre_h = float(bars[j]["high"])
        centre_l = float(bars[j]["low"])
        if centre_h == max(float(b["high"]) for b in window) \
                and centre_h > float(bars[j - 2]["high"]) \
                and centre_h > float(bars[j + 2]["high"]):
            highs.append((j + 2, centre_h))
        if centre_l == min(float(b["low"]) for b in window) \
                and centre_l < float(bars[j - 2]["low"]) \
                and centre_l < float(bars[j + 2]["low"]):
            lows.append((j + 2, centre_l))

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

        if up and close > ch[-1][1]:
            out.append((i, "BUY", cl[-1][1]))
        elif down and close < cl[-1][1]:
            out.append((i, "SELL", ch[-1][1]))

    return out


GENERATORS = {
    "C1": lambda bars: donchian(bars, 55),
    "C2": lambda bars: donchian(bars, 55),
    "C3": lambda bars: donchian(bars, 55, long_only=True, ma_period=200),
    "C4": lambda bars: donchian(bars, 55, long_only=True, ma_period=200),
    "C5": pullback,
    "C6": structure,
}


# ============================================================
# DATASETS
# ============================================================

def _median_spread_points(canonical, timeframe, root=None):
    rows = hist.read_rows(canonical, timeframe, root=root)
    vals = sorted(float(r.get("spread") or 0) for r in rows)
    return vals[len(vals) // 2] if vals else 0


def load_dataset(name):
    """Returns (canonical, bars, label)."""
    if name == "XAUUSD-broker-H4":
        return "XAUUSD", hist.read_rows("XAUUSD", "H4"), name
    if name == "XAUUSD-yahoo-D1":
        bars = hist.read_rows(
            "XAUUSD", "D1",
            root=os.path.join(str(hist.ROOT), "")[:-1].replace(
                "history", "history_yahoo"))
        median_spread = _median_spread_points("XAUUSD", "D1")
        for bar in bars:
            if not bar.get("spread"):
                bar["spread"] = median_spread
        return "XAUUSD", bars, name
    if name == "BTCUSD-binance-H4":
        root = str(hist.ROOT).replace("history", "history_binance")
        return "BTCUSD", hist.read_rows("BTCUSD", "H4", root=root), name
    if name == "BTCUSD-binance-D1":
        root = str(hist.ROOT).replace("history", "history_binance")
        return "BTCUSD", hist.read_rows("BTCUSD", "D1", root=root), name
    if name == "BTCUSD-broker-H4":
        return "BTCUSD", hist.read_rows("BTCUSD", "H4"), name
    if name == "BTCUSD-broker-D1":
        return "BTCUSD", hist.read_rows("BTCUSD", "D1"), name
    raise ValueError(f"unknown dataset {name!r}")


CANDIDATE_DATASETS = {
    "C1": ["XAUUSD-broker-H4", "BTCUSD-binance-H4"],
    "C2": ["XAUUSD-yahoo-D1", "BTCUSD-binance-D1"],
    "C3": ["XAUUSD-yahoo-D1", "BTCUSD-binance-D1"],
    "C4": ["XAUUSD-broker-H4", "BTCUSD-binance-H4"],
    "C5": ["XAUUSD-broker-H4", "BTCUSD-binance-H4"],
    "C6": ["XAUUSD-broker-H4", "BTCUSD-binance-H4"],
}


def run_candidate(candidate_id, dataset_name):
    canonical, bars, label = load_dataset(dataset_name)
    if len(bars) < 300:
        return {"candidate": candidate_id, "dataset": label,
                "error": f"insufficient bars {len(bars)}"}

    signals = GENERATORS[candidate_id](bars)
    atr_series = atr(bars, 14)
    closes = [float(b["close"]) for b in bars]
    sma200 = _sma(closes, 200)
    ma_signals = ma_baseline_signals(bars)

    result = {
        "candidate": candidate_id,
        "dataset": label,
        "symbol": canonical,
        "bars": len(bars),
        "first": bars[0]["time"],
        "last": bars[-1]["time"],
        "risk_cap_atr": 3.0 if candidate_id == "C6" else None,
        "scenarios": {},
    }

    for suffix, mult, add in DEFAULT_SCENARIOS:
        trades = simulate(
            bars, signals, atr_series, canonical, 1.5, 3.0, mult,
            fixed_add=add,
            risk_cap_atr=3.0 if candidate_id == "C6" else None)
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

        ma_trades = simulate(
            bars, ma_signals, atr_series, canonical, 1.5, 3.0, mult,
            fixed_add=add)
        ma_m = metrics(ma_trades)
        ma_m.pop("equity_curve", None)

        result["scenarios"][suffix] = {
            "candidate": m,
            "ma50_200": ma_m,
            "buyhold": buy_and_hold(bars, canonical, mult, fixed_add=add),
        }

    return result


def _print_result(result):
    if "error" in result:
        print(f"{result['candidate']} {result['dataset']}: "
              f"ERROR {result['error']}")
        return
    print(f"{result['candidate']} {result['dataset']} "
          f"bars={result['bars']}")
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
        print(f"    baselines: MA50/200 trades={scen['ma50_200'].get('trades')} "
              f"net%={scen['ma50_200'].get('net_pct')} | "
              f"B&H unlevered net%={bh.get('unlevered_net_pct')} "
              f"(gross {bh.get('unlevered_gross_pct')}%)")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Track A preregistered candidates C1-C6.")
    parser.add_argument("--only", default="",
                        help="comma list e.g. C1,C5 (default all)")
    parser.add_argument("--dataset", default="",
                        help="single dataset override, e.g. BTCUSD-broker-H4")
    args = parser.parse_args(argv)

    only = ([c.strip().upper() for c in args.only.split(",")]
            if args.only else list(CANDIDATE_DATASETS))

    results = []
    for candidate_id in only:
        datasets = ([args.dataset] if args.dataset
                    else CANDIDATE_DATASETS[candidate_id])
        for dataset_name in datasets:
            result = run_candidate(candidate_id, dataset_name)
            results.append(result)
            _print_result(result)

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as fh:
        json.dump(results, fh, indent=1, default=str)
    print(f"wrote {OUT_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
