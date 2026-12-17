"""
Exit-geometry shadow lab replay (preregistered 2026-12-16 in
docs/EXIT_GEOMETRY_PLAN.md). Offline only: applies X0-X4 exit
geometries to the SAME hourly-lane fills on M1 path data.
Exploratory - development period, never promotion evidence.

Run: python tools/exit_geometry_lab.py [--json out.json]
"""

import argparse
import bisect
import collections
import datetime
import json
import random
import statistics
import sys

sys.path.insert(0, ".")
from data import history
from indicators import atr as atr_fn

SEED = 20261216
BOOT_N = 5000
COSTS = 0.20 + 0.11
CONTRACT = 100.0
LOTS = 0.01


def simulate(entry, direction, atr_h1, bars, variant, ctx=None):
    buy = direction == "BUY"
    sign = 1.0 if buy else -1.0
    sl_mult = 1.0 if variant == "X3" else 1.5
    dist0 = sl_mult * atr_h1
    if variant == "X4":
        tp = entry + sign * 3.0 * dist0
    else:
        tp = entry + sign * 2.0 * atr_h1
    init_stop = entry - sign * dist0
    active_stop = init_stop
    best = entry
    peak_net = 0.0
    be_done = False
    managed = variant in ("X0", "X2", "X3", "X4", "X5")
    t_end = entry_time + 7 * 86400
    _bias_events = list((ctx or {}).get("bias_events") or []) if variant == "X5" else []
    _m15_events = list((ctx or {}).get("m15_events") or []) if variant == "X5" else []
    _bias_ptr = 0
    _m15_ptr = 0
    for b in bars:
        bt = int(b["time"])
        if bt > t_end:
            break
        o, h, l, c = float(b["open"]), float(b["high"]), float(b["low"]), float(b["close"])
        # 0) X5 bias-flip invalidation: exit at this bar's open
        while _bias_ptr < len(_bias_events) and bt >= _bias_events[_bias_ptr]:
            return _finish(o, "INVALID_BIAS", False, dist0)
        # 1) adverse extreme vs active stop (gap at open)
        if buy and l <= active_stop:
            px = o if o <= active_stop else active_stop
            return _finish(px, "SL", active_stop == init_stop, dist0)
        if not buy and h >= active_stop:
            px = o if o >= active_stop else active_stop
            return _finish(px, "SL", active_stop == init_stop, dist0)
        # 2) favorable extreme updates best/peak
        best = max(best, h) if buy else min(best, l)
        fav_net = (best - entry) * sign * CONTRACT * LOTS
        peak_net = max(peak_net, fav_net)
        # BE / trail tighten for later bars
        if managed:
            if variant == "X4":
                be_price = entry + sign * 0.5 * dist0
                reached = (best >= be_price) if buy else (best <= be_price)
                if reached:
                    if (buy and entry > active_stop) or (not buy and entry < active_stop):
                        active_stop = entry
                    trail = best - sign * 1.5 * atr_h1
                    if (buy and trail > active_stop) or (not buy and trail < active_stop):
                        active_stop = trail
            else:
                # $2.50 per 0.01 lot == 2.50 price units at contract 100
                be_price = entry + sign * 2.50
                reached = (best >= be_price) if buy else (best <= be_price)
                if reached and ((buy and be_price > active_stop)
                                 or (not buy and be_price < active_stop)):
                    active_stop = be_price
                    be_done = True
                if be_done:
                    trail = best - sign * 1.5 * atr_h1
                    if (buy and trail > active_stop) or (not buy and trail < active_stop):
                        active_stop = trail
        # 3) TP
        if buy and h >= tp:
            return _finish(tp, "TP", False, dist0)
        if not buy and l <= tp:
            return _finish(tp, "TP", False, dist0)
        # 4) close-based exits
        if variant == "X5":
            while _m15_ptr < len(_m15_events) and _m15_events[_m15_ptr][0] <= bt + 60:
                return _finish(_m15_events[_m15_ptr][1], "INVALID_M15",
                               False, dist0)
        dt = datetime.datetime.fromtimestamp(bt, datetime.timezone.utc)
        if dt.weekday() == 4 and dt.hour >= 20:
            return _finish(c, "WEEKEND", False, dist0)
        net_close = (c - entry) * sign * CONTRACT * LOTS
        if variant == "X2" and bt >= entry_time + 10800 and net_close <= 0:
            return _finish(c, "TIME_STOP", False, dist0)
        if variant in ("X0", "X2", "X3", "X5"):
            if net_close >= 8.0:
                return _finish(c, "HARD8", False, dist0)
            if peak_net >= 2.0 and net_close <= 0.7 * peak_net:
                return _finish(c, "GIVEBACK", False, dist0)
    return {"exit_price": None, "exit_kind": "unresolved",
            "initial_stop": False, "dist0": dist0}


def _finish(px, kind, initial_stop, dist0):
    return {"exit_price": px, "exit_kind": kind,
            "initial_stop": bool(initial_stop), "dist0": dist0}


entry_time = 0.0  # set per entry in main (module-level for simulate)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", default=None)
    args = parser.parse_args()

    ledger = json.load(open("data/mt5_route/ledger.json", encoding="utf-8"))
    opened = [r for r in (ledger.get("opened") or [])
              if r.get("strategy_version") == "practice"]
    opened.sort(key=lambda r: float(r.get("opened_at") or 0))
    m1 = history.read_rows("XAUUSD", "M1") or []
    h1 = history.read_rows("XAUUSD", "H1") or []
    m1_times = [int(b["time"]) for b in m1]

    # X5 context precompute: M15 confirmed swings + overall bias
    # per H1 close over the lane period (patched-fetcher analyse
    # on truncated history, identical to the live wrapper inputs).
    m15_all = history.read_rows("XAUUSD", "M15") or []
    from analysis import structure as _ST
    _sw15 = _ST.find_swings(m15_all, atr_multiple=1.0)
    _conf_highs = sorted((int(p["confirmed_index"]), float(p["price"]))
                         for p in _sw15["highs"])
    _conf_lows = sorted((int(p["confirmed_index"]), float(p["price"]))
                        for p in _sw15["lows"])
    _conf_highs_idx = [c for c, _ in _conf_highs]
    _conf_lows_idx = [c for c, _ in _conf_lows]
    _m15_times = [int(b["time"]) for b in m15_all]

    def _last_conf(conf, idxs, j):
        k = bisect.bisect_right(idxs, j) - 1
        return conf[k][1] if k >= 0 else None

    _bias_by_close = {}
    try:
        import analysis as _analysis_pkg

        _TF_SPAN = {"D1": 86400, "H4": 14400, "H1": 3600,
                    "M15": 900, "M5": 300}
        _DATA = {tf: (history.read_rows("XAUUSD", tf) or [])
                 for tf in _TF_SPAN}

        def _slice_to(rows, now, span, limit=300):
            return [b for b in rows
                    if int(b["time"]) + span <= now][-limit:]

        _holder = {}
        _orig_fetch = _analysis_pkg.fetcher.full_instrument
        _analysis_pkg.fetcher.full_instrument = (
            lambda c, t: _holder["b"])
        try:
            _lane_start = int(float(opened[0].get("opened_at") or 0)) if opened else 0
            _last_close = (int(h1[-1]["time"]) + 3600) if h1 else 0
            _ct = (_lane_start // 3600) * 3600
            while _ct <= _last_close:
                _at = _ct + 120
                _candles = {tf: _slice_to(_DATA[tf], _at, _TF_SPAN[tf])
                            for tf in _TF_SPAN}
                if _candles["M5"]:
                    _lc = float(_candles["M5"][-1]["close"])
                    _holder["b"] = {
                        "label": "Gold", "group": "metals",
                        "quote": {"bid": _lc, "ask": _lc, "mid": _lc},
                        "provider": "history", "provider_label": "lab",
                        "realtime": False, "broker_symbol": "XAUUSDz",
                        "spec": {}, "timeframes": list(_TF_SPAN),
                        "candles": _candles}
                    _a = _analysis_pkg.analyse_instrument("XAUUSD")
                    _bias_by_close[int(_ct)] = (
                        (_a.get("overall") or {}).get("bias"))
                _ct += 3600
        finally:
            _analysis_pkg.fetcher.full_instrument = _orig_fetch
    except Exception as _bias_err:
        print("bias series unavailable (%s); X5 bias events empty"
              % _bias_err, flush=True)

    global entry_time
    variants = ("X0", "X1", "X2", "X3", "X4", "X5")
    per_variant = {v: [] for v in variants}
    for rec in opened:
        entry = float(rec.get("entry") or 0)
        direction = str(rec.get("direction") or "").upper()
        et = float(rec.get("opened_at") or 0)
        entry_time = et
        h1_closed = [b for b in h1 if int(b["time"]) + 3600 <= et]
        a_s = [x for x in atr_fn(h1_closed, 14) if x]
        atr_h1 = a_s[-1] if a_s else 0.0
        if entry <= 0 or atr_h1 <= 0:
            continue
        start_idx = bisect.bisect_left(m1_times, int(et // 60 * 60))
        path = m1[start_idx:start_idx + 60 * 24 * 7]
        day = datetime.datetime.fromtimestamp(et, datetime.timezone.utc).date().isoformat()
        # X5 context: M15 swing-break events + bias-flip closes
        _ctx5 = None
        if True:
            _buy5 = direction == "BUY"
            _entry_close_ts = int(et // 3600) * 3600
            _entry_bias = _bias_by_close.get(_entry_close_ts)
            _opp = "BEARISH" if _buy5 else "BULLISH"
            _bias_events = sorted(
                ts for ts, bias in _bias_by_close.items()
                if ts > et and bias == _opp)
            _m15_events = []
            _i0 = bisect.bisect_left(_m15_times, int(et))
            _i1 = bisect.bisect_right(_m15_times, int(et + 7 * 86400))
            for _mi in range(_i0, _i1):
                _bm = m15_all[_mi]
                _cl = float(_bm["close"])
                if _buy5:
                    _ref = _last_conf(_conf_lows, _conf_lows_idx, _mi)
                    if _ref is not None and _cl < _ref:
                        _m15_events.append((int(_bm["time"]) + 900, _cl))
                        break
                else:
                    _ref = _last_conf(_conf_highs, _conf_highs_idx, _mi)
                    if _ref is not None and _cl > _ref:
                        _m15_events.append((int(_bm["time"]) + 900, _cl))
                        break
            _ctx5 = {"bias_events": _bias_events,
                     "m15_events": _m15_events,
                     "entry_bias": _entry_bias}
        for v in variants:
            res = simulate(entry, direction, atr_h1, path, v,
                           ctx=_ctx5 if v == "X5" else None)
            risk_usd = res["dist0"] * CONTRACT * LOTS
            if res["exit_kind"] == "unresolved" or res["exit_price"] is None:
                per_variant[v].append({"ticket": rec.get("ticket"), "day": day,
                                       "exit_kind": "unresolved", "net": None,
                                       "r_net": None})
                continue
            sign = 1.0 if direction == "BUY" else -1.0
            gross = (float(res["exit_price"]) - entry) * sign * CONTRACT * LOTS
            net = gross - COSTS
            per_variant[v].append({
                "ticket": rec.get("ticket"), "day": day,
                "exit_kind": res["exit_kind"],
                "initial_stop": res["initial_stop"],
                "net": round(net, 4),
                "r_net": round(net / risk_usd, 4) if risk_usd else None,
            })

    def day_cluster_ci(values_by_day, rng):
        days = sorted(values_by_day)
        if not days:
            return None, None, None, []
        flat_all = [x for d in days for x in values_by_day[d]]
        mean = sum(flat_all) / len(flat_all)
        boots = []
        for _ in range(BOOT_N):
            flat = []
            for _ in days:
                flat.extend(values_by_day[rng.choice(days)])
            boots.append(sum(flat) / len(flat))
        boots.sort()
        return (round(mean, 4), round(boots[int(0.025 * BOOT_N)], 4),
                round(boots[int(0.975 * BOOT_N) - 1], 4), boots)

    rng = random.Random(SEED)
    stats = {}
    for v in variants:
        rows = per_variant[v]
        resolved = [r for r in rows if r.get("r_net") is not None]
        by_day = collections.defaultdict(list)
        for r in resolved:
            by_day[r["day"]].append(float(r["r_net"]))
        mean, lo, hi, _ = day_cluster_ci(by_day, rng)
        wins = [float(r["net"]) for r in resolved if float(r["net"]) > 0]
        losses = [float(r["net"]) for r in resolved if float(r["net"]) < 0]
        cum = peak = maxdd = 0.0
        for r in resolved:
            cum += float(r["net"])
            peak = max(peak, cum)
            maxdd = max(maxdd, peak - cum)
        stats[v] = {
            "n": len(rows), "resolved": len(resolved),
            "unresolved": len(rows) - len(resolved),
            "win_rate_pct": round(100 * len(wins) / len(resolved), 1) if resolved else None,
            "avg_win": round(sum(wins) / len(wins), 2) if wins else None,
            "avg_loss": round(sum(losses) / len(losses), 2) if losses else None,
            "largest_loss": round(min(losses), 2) if losses else None,
            "expectancy_usd": (round(sum(float(r["net"]) for r in resolved) / len(resolved), 4)
                               if resolved else None),
            "avgR_net": mean, "ci_lo": lo, "ci_hi": hi,
            "clusters": len(by_day),
            "cluster_label": ("insufficient clusters (unreliable)"
                              if len(by_day) < 10 else "ok"),
            "net_usd": round(sum(float(r["net"]) for r in resolved), 2),
            "maxdd_usd": round(maxdd, 2),
            "stopouts_per_100": (round(100 * sum(1 for r in resolved if r.get("initial_stop")) / len(resolved), 1)
                                 if resolved else None),
        }

    pairs = {}
    x0 = {r["ticket"]: r for r in per_variant["X0"] if r.get("r_net") is not None}
    for v in ("X1", "X2", "X3", "X4", "X5"):
        cur = {r["ticket"]: r for r in per_variant[v] if r.get("r_net") is not None}
        common = sorted(set(cur) & set(x0))
        by_day = collections.defaultdict(list)
        deltas = []
        for tk in common:
            d = float(cur[tk]["r_net"]) - float(x0[tk]["r_net"])
            by_day[cur[tk]["day"]].append(d)
            deltas.append(d)
        mean, lo, hi, boots = day_cluster_ci(by_day, rng)
        if boots:
            p_le = sum(1 for b in boots if b <= 0) / BOOT_N
            p_ge = sum(1 for b in boots if b >= 0) / BOOT_N
            pval = min(1.0, 2 * min(p_le, p_ge))
        else:
            pval = 1.0
        pairs[v] = {"paired_n": len(common), "delta_avgR": mean,
                    "clusters": len(by_day),
                    "cluster_label": ("insufficient clusters (unreliable)"
                                      if len(by_day) < 10 else "ok"),
                    "ci_lo": lo, "ci_hi": hi, "p_raw": round(pval, 6),
                    "sigma_delta": (round(statistics.pstdev(deltas), 4)
                                    if len(deltas) > 1 else None)}

    ranked = sorted(pairs, key=lambda k: pairs[k]["p_raw"])
    running = 0.0
    adj = {}
    for rank, name in enumerate(ranked):
        adj_p = min(1.0, (len(ranked) - rank) * pairs[name]["p_raw"])
        running = max(running, adj_p)
        adj[name] = round(min(1.0, running), 6)
    span_days = max(1.0, (max(float(r.get("opened_at") or 0) for r in opened)
                          - min(float(r.get("opened_at") or 0) for r in opened)) / 86400.0) if opened else 1.0
    entries_per_day = len(opened) / span_days if span_days else 0
    for name, p in pairs.items():
        p["p_holm"] = adj[name]
        p["kept"] = bool(p["delta_avgR"] is not None and p["delta_avgR"] > 0
                         and adj[name] < 0.05 and p["ci_lo"] is not None
                         and p["ci_lo"] > 0)
        if p["sigma_delta"]:
            n_req = ((1.96 + 0.8416) ** 2) * (p["sigma_delta"] ** 2) / 0.01
            p["n_required_0.10R_80pct"] = round(n_req, 1)
            p["months_to_evidence"] = (round(n_req / (entries_per_day * 21.0), 1)
                                       if entries_per_day else None)
        else:
            p["n_required_0.10R_80pct"] = None
            p["months_to_evidence"] = None

    out = {"entries": len(opened), "entries_per_day": round(entries_per_day, 3),
           "variants": stats, "paired_vs_X0": pairs,
           "seed": SEED, "bootstrap_n": BOOT_N}
    print(json.dumps(out, indent=1))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
