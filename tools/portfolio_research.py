"""
Portfolio research (Master Brief Item 1, preregistered in
docs/TRIAL_LOG.md 2026-12-13 before running; gate rules in
docs/GATES.md amendment 2026-12-13).

Frozen C2/C3 Donchian rules across the 11 markets, combined
as ONE portfolio:
  P1 equal risk per trade (0.5/1/2% of realised equity);
  P2 volatility-targeted (inverse-ATR% scaling clipped
     [0.5, 2.0], 6% total open-risk cap, halve new sizes
     while equity is >10% below its realised peak).
Comparators: gold+BTC only (same constructions), equal-
weight buy-and-hold on the stated common window.
Also: block-bootstrap PF CIs (5000, block 20, seed
20261213) at middle stress, Monte Carlo p95 drawdown,
phase/year splits, pre/post-2021 split, tradable-on-Exness
rerun with terminal contract/min-lot facts, C7 addendum
(maxDD/Calmar/MC p95), per-market correlation matrix.

Usage: python tools/portfolio_research.py
Writes reports/portfolio_research.json.
"""

import json
import math
import os
import random
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import config  # noqa: F401  (side-effect: env load, paths)
from data import history as hist
from indicators import atr
from tools.ema_walkforward import phase_label, _sma
from tools.tracka_candidates import (
    CANDIDATE_DATASETS, CROSS_MARKETS, GENERATORS, _base_and_middle,
    load_dataset, simulate_pyramid,
)
from tools.ema_walkforward import simulate

SEED = 20261213
BLOCK = 20
RESAMPLES = 5000
DATASETS = CANDIDATE_DATASETS["C2"] + CROSS_MARKETS  # 11 markets
OUT = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "reports", "portfolio_research.json")


def pf_of(pnls):
    gp = sum(p for p in pnls if p > 0)
    gl = -sum(p for p in pnls if p < 0)
    if gl == 0:
        return 99.9 if gp > 0 else 0.0
    return gp / gl


def date_of(epoch):
    return datetime.fromtimestamp(
        float(epoch), timezone.utc).date().isoformat()


def gen_trades(candidate, dataset_name, scenario_index):
    """Frozen per-market serial trades for one scenario index
    (0=base, 1=middle) via the Track A harness, enriched with
    market/phase/atr_pct for portfolio construction."""
    canonical, bars, label = load_dataset(dataset_name)
    signals = GENERATORS[candidate](bars)
    scenarios = _base_and_middle(canonical, bars)
    suffix, mult, stress = scenarios[scenario_index]
    atr_series = atr(bars, 14)
    closes = [float(b["close"]) for b in bars]
    sma200 = _sma(closes, 200)
    trades = simulate(bars, signals, atr_series, canonical,
                      1.5, 3.0, mult, stress_price=stress)
    out = []
    for t in trades:
        sig_idx = max(0, t["entry_idx"] - 1)
        atr_val = atr_series[sig_idx] or 0.0
        close = closes[sig_idx] or 1.0
        out.append({
            **t,
            "market": canonical, "dataset": label,
            "phase": phase_label(closes[t["entry_idx"]],
                                 sma200[t["entry_idx"]]),
            "atr_pct": (float(atr_val) / close * 100.0
                        if atr_val else None),
            "scenario": suffix,
        })
    return canonical, bars, out


def add_vol_scale(trades):
    """P2 vol scale: clip(expanding median atr_pct / atr_pct)."""
    ordered = sorted(trades, key=lambda t: t["entry_time"])
    seen = []
    for t in ordered:
        value = t.get("atr_pct")
        if value and seen:
            med = statistics.median(seen)
            scale = med / value if value > 0 else 1.0
            t["vol_scale"] = min(2.0, max(0.5, scale))
        else:
            t["vol_scale"] = 1.0
        if value:
            seen.append(value)
    return ordered


def run_portfolio(trades, base_risk_pct, mode):
    """
    Event-sweep portfolio over merged trades (entry order).
    Realised-equity curve: exits applied at exit_time.
    Returns metrics + curve.
    """
    equity = 10000.0
    peak = equity
    peak_at = None
    first_at = None
    curve = []          # (epoch, equity) at exits
    open_trades = []    # {exit_time, risk_usd, r}
    realised = []
    skipped_cap = 0

    def apply_exits(upto):
        nonlocal equity, peak, peak_at
        due = [o for o in open_trades if o["exit_time"] <= upto]
        for o in sorted(due, key=lambda x: x["exit_time"]):
            equity += o["risk_usd"] * o["r"]
            realised.append(o)
            curve.append((o["exit_time"], equity))
            if equity > peak:
                peak = equity
                peak_at = o["exit_time"]
        open_trades[:] = [o for o in open_trades
                          if o["exit_time"] > upto]

    for t in sorted(trades, key=lambda x: x["entry_time"]):
        if first_at is None:
            first_at = t["entry_time"]
        apply_exits(t["entry_time"])
        if equity <= 0:
            break

        risk_pct = float(base_risk_pct)
        if mode == "P2":
            risk_pct *= float(t.get("vol_scale") or 1.0)
            if peak > 0 and equity < 0.90 * peak:
                risk_pct *= 0.5
        risk_usd = equity * risk_pct / 100.0

        if mode == "P2":
            open_risk = sum(o["risk_usd"] for o in open_trades)
            room = 0.06 * equity - open_risk
            if room <= 0:
                skipped_cap += 1
                continue
            risk_usd = min(risk_usd, room)

        open_trades.append({
            "exit_time": t["exit_time"], "risk_usd": risk_usd,
            "r": float(t["r"]),
        })

    apply_exits(float("inf"))

    # Metrics on the realised curve (start point synthetic).
    points = [(first_at or 0, 10000.0)] + curve
    max_dd = 0.0
    run_peak = 10000.0
    peak_ts = points[0][0]
    longest_underwater_days = 0.0
    cur_peak_ts = points[0][0]
    for ts, eq in points:
        if eq > run_peak:
            run_peak = eq
            cur_peak_ts = ts
        dd = (run_peak - eq) / run_peak * 100 if run_peak else 0.0
        max_dd = max(max_dd, dd)
        longest_underwater_days = max(
            longest_underwater_days,
            (ts - cur_peak_ts) / 86400.0 if eq < run_peak else 0.0)
    years = max((points[-1][0] - points[0][0]) / (365.25 * 86400), 0.01)
    cagr = ((equity / 10000.0) ** (1.0 / years) - 1.0) * 100 \
        if equity > 0 else -100.0
    return {
        "final_equity": round(equity, 2),
        "net_pct": round((equity / 10000.0 - 1.0) * 100, 2),
        "cagr_pct": round(cagr, 3),
        "max_dd_pct": round(max_dd, 3),
        "calmar": round(cagr / max_dd, 3) if max_dd > 0 else None,
        "longest_underwater_days": round(longest_underwater_days, 1),
        "trades_taken": len(realised),
        "skipped_cap": skipped_cap,
        "years": round(years, 2),
        "curve": [[int(ts), round(eq, 2)] for ts, eq in points],
    }


def block_bootstrap_pf(rs, resamples=RESAMPLES, block=BLOCK, seed=SEED):
    """95% CI for PF (and avgR) via circular block bootstrap."""
    n = len(rs)
    if n < block:
        return {"n": n, "pf_ci": None, "avgr_ci": None}
    rng = random.Random(seed)
    pfs, avgrs = [], []
    for _ in range(resamples):
        sample = []
        while len(sample) < n:
            start = rng.randrange(n)
            for k in range(block):
                sample.append(rs[(start + k) % n])
                if len(sample) >= n:
                    break
        sample = sample[:n]
        # PF on R units is scale-free: gross R+ / |gross R-|.
        pfs.append(pf_of(sample))
        avgrs.append(sum(sample) / n)
    pfs.sort()
    avgrs.sort()

    def ci(series):
        return [round(series[int(0.025 * len(series))], 3),
                round(series[int(0.975 * len(series)) - 1], 3)]

    return {"n": n, "pf_ci": ci(pfs), "avgr_ci": ci(avgrs),
            "resamples": resamples, "block": block}


def mc_p95_drawdown(rs, risk_pct=1.0, paths=RESAMPLES, seed=SEED):
    """IID trade-R resampling at fixed risk%; p95 of maxDD%."""
    n = len(rs)
    if not n:
        return None
    rng = random.Random(seed)
    dds = []
    for _ in range(paths):
        eq = 10000.0
        peak = eq
        worst = 0.0
        for _i in range(n):
            eq += eq * risk_pct / 100.0 * rng.choice(rs)
            if eq > peak:
                peak = eq
            if peak > 0:
                worst = max(worst, (peak - eq) / peak * 100)
            if eq <= 0:
                worst = 100.0
                break
        dds.append(worst)
    dds.sort()
    return round(dds[int(0.95 * len(dds)) - 1], 3)


def pool_metrics(trades):
    pnls = [float(t["pnl"]) for t in trades]
    rs = [float(t["r"]) for t in trades]
    gp = sum(p for p in pnls if p > 0)
    gl = -sum(p for p in pnls if p < 0)
    return {
        "trades": len(trades),
        "net_pf": round(pf_of(rs), 3),
        "avg_r": round(statistics.mean(rs), 3) if rs else None,
        "win_rate": round(
            sum(1 for p in pnls if p > 0) / len(pnls), 3) if pnls else None,
        "pnl_001_total": round(sum(pnls), 2),
    }


def by_year(trades):
    out = {}
    years = defaultdict(list)
    for t in trades:
        years[date_of(t["entry_time"])[:4]].append(float(t["r"]))
    for year in sorted(years):
        rs = years[year]
        out[year] = {"trades": len(rs),
                     "net_r_sum": round(sum(rs), 2),
                     "pf": round(pf_of(rs), 3)}
    return out


def by_phase(trades):
    out = {}
    for phase in ("bull", "range", "bear"):
        sub = [t for t in trades if t.get("phase") == phase]
        if sub:
            out[phase] = pool_metrics(sub)
    return out


def correlation_matrix(bars_by_market, window):
    """Daily log-return correlations on the common window
    (union of dates, forward-filled closes)."""
    start_ts, end_ts = window
    dates = set()
    series = {}
    for market, bars in bars_by_market.items():
        closes = {}
        for b in bars:
            ts = float(b["time"])
            if start_ts <= ts <= end_ts:
                closes[date_of(ts)] = float(b["close"])
                dates.add(date_of(ts))
        series[market] = closes
    ordered = sorted(dates)
    markets = sorted(series)
    filled = {}
    for market in markets:
        last = None
        row = []
        cmap = series[market]
        for d in ordered:
            if d in cmap:
                last = cmap[d]
            row.append(last)
        filled[market] = row
    matrix = {m: {} for m in markets}
    for a in markets:
        for b in markets:
            pairs = [(filled[a][i], filled[b][i])
                     for i in range(1, len(ordered))
                     if filled[a][i] and filled[b][i]
                     and filled[a][i - 1] and filled[b][i - 1]]
            if a == b:
                matrix[a][b] = 1.0
                continue
            if len(pairs) < 10:
                matrix[a][b] = None
                continue
            ra = [math.log(x[0] / x[1]) for x, y in
                  [(p2, p1) for p1, p2 in pairs]] if False else \
                [math.log(pairs[i][0] / pairs[i - 1][0])
                 for i in range(1, len(pairs))]
            rb = [math.log(pairs[i][1] / pairs[i - 1][1])
                  for i in range(1, len(pairs))]
            ma, mb = statistics.mean(ra), statistics.mean(rb)
            num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
            den = math.sqrt(sum((x - ma) ** 2 for x in ra)
                            * sum((y - mb) ** 2 for y in rb))
            matrix[a][b] = round(num / den, 3) if den else None
    return {"window": [date_of(start_ts), date_of(end_ts)],
            "matrix": matrix}


def buy_hold_equal_weight(bars_by_market, window):
    start_ts, end_ts = window
    dates = set()
    series = {}
    for market, bars in bars_by_market.items():
        closes = {}
        for b in bars:
            ts = float(b["time"])
            if start_ts <= ts <= end_ts:
                closes[date_of(ts)] = float(b["close"])
                dates.add(date_of(ts))
        series[market] = closes
    ordered = sorted(dates)
    curves = {}
    for market, cmap in series.items():
        first = next((cmap[d] for d in ordered if d in cmap), None)
        if not first:
            continue
        last = first
        row = {}
        for d in ordered:
            if d in cmap:
                last = cmap[d]
            row[d] = last / first
        curves[market] = row
    points = []
    for d in ordered:
        vals = [curves[m][d] for m in curves if curves[m].get(d)]
        if vals:
            points.append((d, sum(vals) / len(vals)))
    if not points:
        return {}
    eq = [p[1] for p in points]
    peak = max(eq[:1])
    max_dd = 0.0
    run_peak = eq[0]
    for v in eq:
        run_peak = max(run_peak, v)
        max_dd = max(max_dd, (run_peak - v) / run_peak * 100)
    years = max(len(points) / 252.0, 0.01)
    cagr = ((eq[-1]) ** (1.0 / years) - 1.0) * 100
    return {
        "window": [points[0][0], points[-1][0]],
        "markets": len(curves),
        "net_pct": round((eq[-1] - 1) * 100, 2),
        "cagr_pct": round(cagr, 3),
        "max_dd_pct": round(max_dd, 3),
        "calmar": round(cagr / max_dd, 3) if max_dd else None,
    }


def query_tradable():
    """Read-only terminal symbol facts (Exness). Best effort."""
    try:
        import MetaTrader5 as mt5

        if not mt5.initialize():
            return {"error": "mt5 initialize failed"}
        try:
            syms = mt5.symbols_get()
            out = []
            for s in syms or []:
                out.append({
                    "name": s.name,
                    "volume_min": float(getattr(s, "volume_min", 0) or 0),
                    "volume_step": float(
                        getattr(s, "volume_step", 0) or 0),
                    "contract_size": float(
                        getattr(s, "trade_contract_size", 0) or 0),
                    "digits": int(getattr(s, "digits", 0) or 0),
                })
            return {"symbols": out}
        finally:
            mt5.shutdown()
    except Exception as error:
        return {"error": str(error)}


# canonical -> terminal name fragments to match
TRADABLE_MATCH = {
    "XAUUSD": ("XAUUSD", "GOLD"),
    "BTCUSD": ("BTCUSD", "BTC"),
    "XAGUSD": ("XAGUSD", "SILVER"),
    "XPTUSD": ("XPTUSD", "PLATINUM", "XPT"),
    "ETHUSD": ("ETHUSD", "ETH"),
    "EURUSD": ("EURUSD",),
    "GBPUSD": ("GBPUSD",),
    "USDJPY": ("USDJPY",),
    "SPX500": ("SPX500", "US500", "SPX"),
    "NDX100": ("USTEC", "NAS100", "NDX100"),
    "DJI30": ("US30", "DJI30", "USTEC30"),
}


def match_tradable(symbols):
    matched = {}
    for canonical, frags in TRADABLE_MATCH.items():
        # Exact-ish match first: symbol name starts with the
        # canonical (e.g. BTCUSDz for BTCUSD). Fragments are a
        # fallback (US500z for SPX500, USTECz for NDX100) - a
        # fragment-only match once picked BTCJPYz for BTCUSD.
        best = None
        for s in symbols:
            if s["name"].upper().startswith(canonical.upper()):
                if best is None or len(s["name"]) < len(best["name"]):
                    best = s
        if best is None:
            for s in symbols:
                name = s["name"].upper()
                if any(frag in name for frag in frags):
                    if best is None or len(s["name"]) < len(best["name"]):
                        best = s
        if best:
            matched[canonical] = best
    return matched


def main():
    report = {"seed": SEED, "block": BLOCK, "resamples": RESAMPLES,
              "candidates": {}}

    bars_by_market = {}
    datasets_by_candidate = {}

    for candidate in ("C2", "C3"):
        cand_report = {"scenarios": {}}
        for scenario_index, scenario_name in ((0, "base"),
                                              (1, "middle")):
            all_trades = []
            per_market = {}
            for dataset_name in DATASETS:
                canonical, bars, trades = gen_trades(
                    candidate, dataset_name, scenario_index)
                bars_by_market[canonical] = bars
                datasets_by_candidate.setdefault(
                    (candidate, scenario_name), []).append(
                    (dataset_name, trades))
                trades = add_vol_scale(trades)
                per_market[canonical] = pool_metrics(trades)
                for t in trades:
                    t["_dataset"] = dataset_name
                all_trades.extend(trades)
                print("%s %s %s: %d trades PF=%s"
                      % (candidate, dataset_name, scenario_name,
                         len(trades),
                         per_market[canonical]["net_pf"]))

            all_trades_sorted = sorted(
                all_trades, key=lambda t: t["entry_time"])
            entry = {
                "pooled": pool_metrics(all_trades_sorted),
                "per_market": per_market,
                "by_phase": by_phase(all_trades_sorted),
                "by_year": by_year(all_trades_sorted),
                "portfolios": {},
            }
            rs = [float(t["r"]) for t in all_trades_sorted]
            entry["bootstrap_ci"] = block_bootstrap_pf(rs)
            entry["mc_p95_dd_1pct"] = mc_p95_drawdown(rs)

            gold_btc = [t for t in all_trades_sorted
                        if t["market"] in ("XAUUSD", "BTCUSD")]
            subsets = {"all11": all_trades_sorted,
                       "gold_btc_only": gold_btc}
            for subset_name, subset in subsets.items():
                for mode in ("P1", "P2"):
                    for risk in (0.5, 1.0, 2.0):
                        res = run_portfolio(subset, risk, mode)
                        res.pop("curve", None)
                        entry["portfolios"][
                            "%s_%s_risk%s" % (
                                subset_name, mode, risk)] = res

            # Subset pooled PF/CI (R units): gold+BTC only and
            # all-except-silver sensitivity (silver's harness
            # middle stress is >1.6R at contract 5000; stated
            # artefact, sensitivity reported not hidden).
            for subset_name, subset in (
                    ("gold_btc_only", gold_btc),
                    ("all_except_XAGUSD",
                     [t for t in all_trades_sorted
                      if t["market"] != "XAGUSD"])):
                sub_rs = [float(t["r"]) for t in subset]
                entry["subset_%s" % subset_name] = {
                    "pooled": pool_metrics(subset),
                    "bootstrap_ci": block_bootstrap_pf(sub_rs),
                }

            # Pre/post-2021 split (entry date).
            pre = [t for t in all_trades_sorted
                   if t["entry_time"] < 1609459200]
            post = [t for t in all_trades_sorted
                    if t["entry_time"] >= 1609459200]
            entry["split_2021"] = {
                "pre_2021": pool_metrics(pre),
                "from_2021": pool_metrics(post),
            }
            cand_report["scenarios"][scenario_name] = entry
            print("  pooled %s @%s: %s CI=%s MCp95=%s"
                  % (candidate, scenario_name,
                     entry["pooled"], entry["bootstrap_ci"],
                     entry["mc_p95_dd_1pct"]))

        report["candidates"][candidate] = cand_report

    # Common window across all 11 markets (for correlations
    # and the buy-and-hold comparator).
    starts = [min(float(b["time"]) for b in bars)
              for bars in bars_by_market.values() if bars]
    ends = [max(float(b["time"]) for b in bars)
            for bars in bars_by_market.values() if bars]
    window = (max(starts), min(ends))
    report["common_window"] = [date_of(window[0]), date_of(window[1])]
    report["correlations"] = correlation_matrix(bars_by_market, window)
    report["buy_hold_equal_weight"] = buy_hold_equal_weight(
        bars_by_market, window)
    print("common window:", report["common_window"])
    print("buy&hold EW:", report["buy_hold_equal_weight"])

    # ---- Tradable-on-Exness rerun (read-only terminal facts) ----
    tradable = query_tradable()
    report["tradable_query"] = {
        k: v for k, v in tradable.items() if k != "symbols"}
    if tradable.get("symbols") is not None:
        matched = match_tradable(tradable["symbols"])
        report["tradable_symbols"] = matched
        print("tradable matches:", sorted(matched))
        # Datasets: prefer broker bar roots where they exist.
        wanted = set(matched)
        for candidate in ("C2", "C3"):
            base_trades = []
            for dataset_name, _t in datasets_by_candidate.get(
                    (candidate, "base"), []):
                canonical = dataset_name.split("-")[0]
                if canonical not in wanted:
                    continue
                # Reuse generated trades (same frozen rules);
                # cost basis differs only where broker bars
                # exist - those markets already used broker
                # D1 in the main run (EUR/GBP/JPY) or yahoo
                # with stamped spreads (XAU). Stated in report.
                _c, _b, trades = gen_trades(
                    candidate, dataset_name, 1)
                trades = add_vol_scale(trades)
                base_trades.extend(trades)
            res = run_portfolio(base_trades, 1.0, "P2")
            curve = res.pop("curve", None)
            rs = [float(t["r"]) for t in base_trades]
            report.setdefault("tradable_portfolio", {})[candidate] = {
                "at_middle_stress_P2_1pct": res,
                "pooled": pool_metrics(base_trades),
                "bootstrap_ci": block_bootstrap_pf(rs),
                "markets": sorted({t["market"] for t in base_trades}),
            }

        # Minimum account for 1% risk at minimum lot, per
        # tradable market (median stop distance from trades).
        report["min_account_1pct"] = {}
        for candidate in ("C3",):
            for dataset_name in DATASETS:
                canonical = dataset_name.split("-")[0]
                info = matched.get(canonical)
                if not info:
                    continue
                _c, _b, trades = gen_trades(candidate, dataset_name, 0)
                # stop distance = risk_usd / (harness_contract*0.01)
                from tools.ema_walkforward import _contract

                hc = float(_contract(canonical) or 1)
                dists = []
                for t in trades:
                    if t.get("risk_usd") and hc > 0:
                        dists.append(
                            float(t["risk_usd"]) / (hc * 0.01))
                if not dists:
                    continue
                med = statistics.median(dists)
                risk_at_min = med * info["contract_size"] \
                    * info["volume_min"]
                report["min_account_1pct"][canonical] = {
                    "terminal_symbol": info["name"],
                    "volume_min": info["volume_min"],
                    "contract_size": info["contract_size"],
                    "median_stop_distance": round(med, 6),
                    "risk_usd_at_min_lot_median": round(risk_at_min, 2),
                    "min_account_for_1pct_risk_usd": round(
                        risk_at_min / 0.01, 2),
                }
        print("min account (1% risk):",
              {k: v["min_account_for_1pct_risk_usd"]
               for k, v in report["min_account_1pct"].items()})

    # ---- C7 addendum (XAU+BTC pooled) ----
    report["c7_addendum"] = {}
    for scenario_index, scenario_name in ((0, "base"), (1, "middle")):
        chain_trades = []
        for dataset_name in CANDIDATE_DATASETS["C7"]:
            canonical, bars, _label = load_dataset(dataset_name)
            signals = GENERATORS["C3"](bars)
            scenarios = _base_and_middle(canonical, bars)
            _suffix, _mult, stress = scenarios[scenario_index]
            trades = simulate_pyramid(
                bars, signals, atr(bars, 14), canonical,
                stress_price=stress)
            chain_trades.extend(trades)
        chain_trades.sort(key=lambda t: t.get("exit_time", 0))
        # Equity curve on 10k base from per-trade pnl sequence.
        eq = 10000.0
        peak = eq
        max_dd = 0.0
        for t in chain_trades:
            eq += float(t.get("pnl") or 0)
            peak = max(peak, eq)
            max_dd = max(max_dd, (peak - eq) / peak * 100 if peak else 0)
        pnls_pct = [float(t.get("pnl") or 0) / 100.0
                    for t in chain_trades]  # % of 10k base
        # MC p95 on the same additive-% convention as the
        # reliability-layer MC.
        rng = random.Random(SEED)
        dds = []
        for _ in range(RESAMPLES):
            e2, p2, w2 = 10000.0, 10000.0, 0.0
            for _i in range(len(pnls_pct)):
                e2 += rng.choice(pnls_pct) / 100.0 * 10000.0
                p2 = max(p2, e2)
                w2 = max(w2, (p2 - e2) / p2 * 100 if p2 else 0)
            dds.append(w2)
        dds.sort()
        years = 26.4  # XAU yahoo 2000 + BTC binance span; stated approx
        net_pct = (eq / 10000.0 - 1) * 100
        cagr = ((eq / 10000.0) ** (1.0 / years) - 1) * 100 if eq > 0 else -100
        report["c7_addendum"][scenario_name] = {
            "chains": len(chain_trades),
            "net_pct_10k": round(net_pct, 2),
            "pf": round(pf_of(
                [float(t.get("pnl") or 0) for t in chain_trades]), 3),
            "max_dd_pct": round(max_dd, 3),
            "cagr_pct_26.4y_approx": round(cagr, 3),
            "calmar": round(cagr / max_dd, 3) if max_dd else None,
            "mc_p95_dd_pct": round(dds[int(0.95 * len(dds)) - 1], 3),
            "span_note": "pooled XAU(2000-2026)+BTC chains; CAGR "
                         "uses 26.4y span approximation",
        }
        print("C7 @%s:" % scenario_name,
              report["c7_addendum"][scenario_name])

    # ---- Gold splice split (Yahoo pre-2021 + broker 2021+) ----
    try:
        yahoo_bars = hist.read_rows(
            "XAUUSD", "D1",
            root=str(hist.ROOT).replace("history", "history_yahoo"))
        broker_bars = hist.read_rows("XAUUSD", "D1")
        splice = [b for b in yahoo_bars if float(b["time"]) < 1609459200]
        splice += [b for b in broker_bars
                   if float(b["time"]) >= 1609459200]
        splice.sort(key=lambda b: float(b["time"]))
        report["gold_splice"] = {"bars": len(splice),
                                 "from": date_of(splice[0]["time"]),
                                 "to": date_of(splice[-1]["time"])}
        for candidate in ("C2", "C3"):
            signals = GENERATORS[candidate](splice)
            scenarios = _base_and_middle("XAUUSD", splice)
            _suf, mult, stress = scenarios[1]
            trades = simulate(splice, signals, atr(splice, 14),
                              "XAUUSD", 1.5, 3.0, mult,
                              stress_price=stress)
            pre = [t for t in trades if t["entry_time"] < 1609459200]
            post = [t for t in trades if t["entry_time"] >= 1609459200]
            report["gold_splice"][candidate] = {
                "middle_stress_pre_2021": pool_metrics(pre),
                "middle_stress_from_2021": pool_metrics(post),
            }
    except Exception as error:
        report["gold_splice"] = {"error": str(error)}

    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, default=str)
    print("wrote", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
