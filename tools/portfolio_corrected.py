"""
Corrective portfolio rerun (Master Brief corrective round,
LAST portfolio test). Frozen C2/C3 + P1/P2 with the
corrected stress calibration preregistered in docs/GATES.md
Amendment 2026-12-13 (2): non-gold/BTC stress = multiples
(1.5/3/6) of realistic round-trip cost; gold/BTC defined
levels unchanged. Also: effective number of independent
markets, same-period buy-and-hold for gold/BTC, gold C3
by-year decomposition, and the exact span behind the
Item-1 gold+BTC +93% figure.

Usage: python tools/portfolio_corrected.py
Writes reports/portfolio_corrected.json.
"""

import json
import os
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

from data import history as hist
from indicators import atr
from tools.ema_walkforward import (
    _contract, _sma, phase_label, scenarios_for, simulate,
)
from tools.portfolio_research import (
    DATASETS, add_vol_scale, block_bootstrap_pf, correlation_matrix,
    date_of, mc_p95_drawdown, pf_of, pool_metrics, run_portfolio,
)
from tools.tracka_candidates import GENERATORS, load_dataset

OUT = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "reports",
    "portfolio_corrected.json")

# Corrected stress_price per unit by level (GATES Amendment
# 2026-12-13 (2)). Gold/BTC filled from scenarios_for.
CORRECTED = {
    "XAGUSD": {"low": 0.03, "mid": 0.06, "high": 0.12},
    "XPTUSD": {"low": 1.20, "mid": 2.40, "high": 4.80},
    "ETHUSD": {"low": 1.50, "mid": 3.00, "high": 6.00},
    "EURUSD": {"low": 0.0001425, "mid": 0.000285,
               "high": 0.00057},
    "GBPUSD": {"low": 0.00027, "mid": 0.00054,
               "high": 0.00108},
    "USDJPY": {"low": 0.018, "mid": 0.036, "high": 0.072},
    "SPX500": {"low": 1.935, "mid": 3.87, "high": 7.74},
    "NDX100": {"low": 1.02, "mid": 2.04, "high": 4.08},
    "DJI30": {"low": 3.00, "mid": 6.00, "high": 12.00},
}


def stress_for(canonical, bars, level):
    if level == "base":
        return 0.0
    if canonical in ("XAUUSD", "BTCUSD"):
        scenarios = scenarios_for(canonical, bars)
        idx = {"low": 1, "mid": 2, "high": 3}[level]
        return float(scenarios[idx][2])
    return float(CORRECTED[canonical][level])


def gen(candidate, dataset_name, level):
    canonical, bars, label = load_dataset(dataset_name)
    signals = GENERATORS[candidate](bars)
    stress = stress_for(canonical, bars, level)
    atr_series = atr(bars, 14)
    closes = [float(b["close"]) for b in bars]
    sma200 = _sma(closes, 200)
    trades = simulate(bars, signals, atr_series, canonical,
                      1.5, 3.0, 1.0, stress_price=stress)
    out = []
    for t in trades:
        sig_idx = max(0, t["entry_idx"] - 1)
        atr_val = atr_series[sig_idx] or 0.0
        out.append({
            **t, "market": canonical, "dataset": label,
            "phase": phase_label(closes[t["entry_idx"]],
                                 sma200[t["entry_idx"]]),
            "atr_pct": (float(atr_val) / closes[sig_idx] * 100.0
                        if atr_val and closes[sig_idx] else None),
        })
    return canonical, bars, add_vol_scale(out)


def curve_metrics(points):
    """points: [(epoch, equity)] starting at (t0, 10000)."""
    if len(points) < 2:
        return {}
    peak = points[0][1]
    max_dd = 0.0
    for _ts, eq in points:
        peak = max(peak, eq)
        if peak > 0:
            max_dd = max(max_dd, (peak - eq) / peak * 100)
    years = max((points[-1][0] - points[0][0])
                / (365.25 * 86400), 0.01)
    final = points[-1][1]
    cagr = ((final / 10000.0) ** (1.0 / years) - 1) * 100 \
        if final > 0 else -100.0
    return {
        "net_pct": round((final / 10000.0 - 1) * 100, 2),
        "cagr_pct": round(cagr, 3),
        "max_dd_pct": round(max_dd, 3),
        "calmar": round(cagr / max_dd, 3) if max_dd > 0 else None,
        "years": round(years, 2),
    }


def buy_hold(bars, start_ts, end_ts):
    window = [(float(b["time"]), float(b["close"])) for b in bars
              if start_ts <= float(b["time"]) <= end_ts]
    if len(window) < 2:
        return {}
    base = window[0][1]
    points = [(ts, 10000.0 * c / base) for ts, c in window]
    m = curve_metrics(points)
    m["from"] = date_of(window[0][0])
    m["to"] = date_of(window[-1][0])
    m["price_change_pct"] = round(
        (window[-1][1] / base - 1) * 100, 2)
    return m


def strategy_curve(trades):
    points = [(float(trades[0]["entry_time"]), 10000.0)]
    eq = 10000.0
    for t in sorted(trades, key=lambda x: x["exit_time"]):
        eq += float(t["pnl"])
        points.append((float(t["exit_time"]), eq))
    return points


def effective_markets(matrix):
    markets = sorted(matrix)
    n = len(markets)
    off = [matrix[a][b] for i, a in enumerate(markets)
           for b in markets[i + 1:]
           if matrix[a].get(b) is not None]
    avg_corr = statistics.mean(off) if off else 0.0
    simple = n / (1 + (n - 1) * avg_corr) if n > 1 else 1.0
    result = {"markets": n, "avg_pairwise_corr": round(avg_corr, 3),
              "n_eff_avgcorr": round(simple, 2)}
    try:
        import numpy as np

        mat = np.array([[matrix[a][b] if matrix[a][b] is not None
                          else 0.0 for b in markets] for a in markets],
                       dtype=float)
        eig = np.linalg.eigvalsh(mat)
        eig = np.clip(eig, 0, None)
        denom = float((eig ** 2).sum())
        result["n_eff_eigen"] = round(
            float(eig.sum() ** 2 / denom), 2) if denom else None
        result["eigenvalues"] = [round(float(x), 3) for x in eig]
    except Exception as error:
        result["n_eff_eigen_error"] = str(error)
    return result


def main():
    report = {"candidates": {}}
    bars_by_market = {}
    mid_trades = {}

    for candidate in ("C2", "C3"):
        cand = {"levels": {}}
        for level in ("base", "mid", "high"):
            all_trades = []
            per_market = {}
            for ds in DATASETS:
                canonical, bars, trades = gen(candidate, ds, level)
                bars_by_market[canonical] = bars
                per_market[canonical] = pool_metrics(trades)
                all_trades.extend(trades)
            all_trades.sort(key=lambda t: t["entry_time"])
            rs = [float(t["r"]) for t in all_trades]
            entry = {
                "pooled": pool_metrics(all_trades),
                "per_market": per_market,
                "portfolios": {},
            }
            if level == "mid":
                entry["bootstrap_ci"] = block_bootstrap_pf(rs)
                entry["mc_p95_dd_1pct"] = mc_p95_drawdown(rs)
                mid_trades[candidate] = all_trades
                gold_btc = [t for t in all_trades
                            if t["market"] in ("XAUUSD", "BTCUSD")]
                entry["gold_btc_only"] = {
                    "pooled": pool_metrics(gold_btc),
                    "bootstrap_ci": block_bootstrap_pf(
                        [float(t["r"]) for t in gold_btc]),
                }
                for subset_name, subset in (
                        ("all11", all_trades),
                        ("gold_btc_only", gold_btc)):
                    for mode in ("P1", "P2"):
                        for risk in (0.5, 1.0, 2.0):
                            res = run_portfolio(subset, risk, mode)
                            res.pop("curve", None)
                            entry["portfolios"][
                                "%s_%s_risk%s" % (
                                    subset_name, mode, risk)] = res
            cand["levels"][level] = entry
            print("%s corrected @%s pooled=%s"
                  % (candidate, level, entry["pooled"]))
        report["candidates"][candidate] = cand

    # Effective independent markets (common-window price corr).
    starts = [min(float(b["time"]) for b in bars)
              for bars in bars_by_market.values() if bars]
    ends = [max(float(b["time"]) for b in bars)
            for bars in bars_by_market.values() if bars]
    window = (max(starts), min(ends))
    corr = correlation_matrix(bars_by_market, window)
    report["correlations"] = corr
    report["effective_markets"] = effective_markets(corr["matrix"])
    print("effective markets:", report["effective_markets"])

    # ---- Buy-and-hold same-period comparisons (C3) ----
    report["buyhold_same_period"] = {}
    _c, gold_yahoo_bars, gold_yahoo_trades = gen(
        "C3", "XAUUSD-yahoo-D1", "base")
    _c, _gmid_bars, gold_yahoo_mid = gen(
        "C3", "XAUUSD-yahoo-D1", "mid")
    g_first = float(gold_yahoo_trades[0]["entry_time"])
    g_last = float(max(t["exit_time"] for t in gold_yahoo_trades))
    report["buyhold_same_period"]["gold_yahoo_2000_2026"] = {
        "full_span": buy_hold(gold_yahoo_bars,
                              float(gold_yahoo_bars[0]["time"]),
                              float(gold_yahoo_bars[-1]["time"])),
        "strategy_span": buy_hold(gold_yahoo_bars, g_first, g_last),
        "strategy": curve_metrics(strategy_curve(gold_yahoo_trades)),
        "strategy_mid_stress": curve_metrics(
            strategy_curve(gold_yahoo_mid)),
    }

    broker_bars = hist.read_rows("XAUUSD", "D1")
    _c, _b, gold_broker_trades = gen("C3", "XAUUSD-broker-D1", "base") \
        if False else (None, None, None)
    # Broker-D1 C3 via direct simulate (gen() loads by dataset
    # name; broker dataset label exists in CANDIDATE_DATASETS?
    # No - load manually.)
    canonical_b, bars_b, _label_b = load_dataset("XAUUSD-broker-D1") \
        if any("XAUUSD-broker-D1" == d for d in DATASETS) else (None, None, None)
    if bars_b is None:
        bars_b = broker_bars
        sigs_b = GENERATORS["C3"](bars_b)
        gold_broker_trades = simulate(
            bars_b, sigs_b, atr(bars_b, 14), "XAUUSD", 1.5, 3.0,
            1.0, stress_price=0.5)
    if gold_broker_trades:
        b_first = float(gold_broker_trades[0]["entry_time"])
        b_last = float(max(t["exit_time"] for t in gold_broker_trades))
        report["buyhold_same_period"]["gold_broker_2021_2026"] = {
            "full_span": buy_hold(bars_b,
                                  float(bars_b[0]["time"]),
                                  float(bars_b[-1]["time"])),
            "strategy_span": buy_hold(bars_b, b_first, b_last),
            "strategy": curve_metrics(
                strategy_curve(gold_broker_trades)),
    }

    _c, _b, btc_trades = gen("C3", "BTCUSD-binance-D1", "base")
    btc_first = float(btc_trades[0]["entry_time"])
    btc_last = float(max(t["exit_time"] for t in btc_trades))
    btc_bars = bars_by_market["BTCUSD"]
    report["buyhold_same_period"]["btc_binance"] = {
        "full_span": buy_hold(btc_bars,
                              float(btc_bars[0]["time"]),
                              float(btc_bars[-1]["time"])),
        "strategy_span": buy_hold(btc_bars, btc_first, btc_last),
        "strategy": curve_metrics(strategy_curve(btc_trades)),
    }

    # ---- Gold C3 by year + time in market ----
    by_year = {}
    buckets = defaultdict(list)
    for t in gold_yahoo_trades:
        year = date_of(t["entry_time"])[:4]
        buckets[year].append(t)
    total_r = sum(float(t["r"]) for t in gold_yahoo_trades)
    exposure_sec = sum(
        float(t["exit_time"]) - float(t["entry_time"])
        for t in gold_yahoo_trades)
    span_sec = g_last - g_first
    period_r = {"pre_2011": 0.0, "2011_2015": 0.0, "2016_plus": 0.0}
    for year in sorted(buckets):
        ts = buckets[year]
        rs = [float(t["r"]) for t in ts]
        by_year[year] = {
            "trades": len(ts),
            "net_r": round(sum(rs), 2),
            "pf": round(pf_of(rs), 3),
        }
        y = int(year)
        key = ("pre_2011" if y < 2011 else
               "2011_2015" if y <= 2015 else "2016_plus")
        period_r[key] += sum(rs)
    bh_2011_2015 = buy_hold(
        gold_yahoo_bars, 1293840000.0, 1451606400.0)  # 2011-01-01..2016-01-01
    report["gold_c3_by_year"] = {
        "by_year": by_year,
        "period_net_r": {k: round(v, 2) for k, v in period_r.items()},
        "period_share_of_total_r": {
            k: (round(v / total_r * 100, 1) if total_r else None)
            for k, v in period_r.items()},
        "total_net_r": round(total_r, 2),
        "time_in_market_pct": round(
            exposure_sec / span_sec * 100, 2) if span_sec else None,
        "avg_holding_days": round(
            exposure_sec / max(len(gold_yahoo_trades), 1) / 86400, 1),
        "buyhold_2011_2015": bh_2011_2015,
    }

    # ---- Exact span behind the Item-1 +93% (gold+BTC C3 P1) ----
    gb = [t for t in mid_trades.get("C3", [])
          if t["market"] in ("XAUUSD", "BTCUSD")]
    if gb:
        res = run_portfolio(gb, 1.0, "P1")
        report["gold_btc_c3_span93"] = {
            "portfolio_net_pct": res["net_pct"],
            "cagr_pct": res["cagr_pct"],
            "max_dd_pct": res["max_dd_pct"],
            "calmar": res["calmar"],
            "first_entry": date_of(min(t["entry_time"] for t in gb)),
            "last_exit": date_of(max(t["exit_time"] for t in gb)),
            "trades": len(gb),
            "per_market_span": {
                m: {"first_entry": date_of(min(
                        t["entry_time"] for t in gb
                        if t["market"] == m)),
                    "last_exit": date_of(max(
                        t["exit_time"] for t in gb
                        if t["market"] == m)),
                    "trades": sum(1 for t in gb
                                  if t["market"] == m)}
                for m in ("XAUUSD", "BTCUSD")},
        }
        print("gold+BTC C3 span93 check:", report["gold_btc_c3_span93"])

    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, default=str)
    print("wrote", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
