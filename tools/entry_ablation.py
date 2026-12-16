"""
Entry-model Stage 2 ablation (preregistered in
docs/ENTRY_MODEL_PLAN.md section E, owner-approved 2026-12-16).

Challenger (e) "liquidity sweep -> MSS -> FVG/OTE retracement",
research only. Walk-forward over DEVELOPMENT data only (locked
holdout excluded by construction). Constants exactly as
preregistered; implementation constants where the plan is silent:
MSS search window 48 M15 bars; minimum stop enforced by widening
to 0.5xATR. Filter rungs (L4/L5): paired-on-common is degenerate
(same trades => delta 0), so those two comparisons use day-
cluster bootstrap of the difference of means; L1-L3 use paired
per-episode deltas. Stated here and in the report.

Run: python tools/entry_ablation.py [--json out.json] [--max-bars N]
"""

import argparse
import bisect
import collections
import datetime
import json
import random
import statistics
import sys
import time

sys.path.insert(0, ".")
from data import history
from analysis import perception as P
from analysis import structure as ST
from indicators import atr as atr_fn

SEED = 20261216
BOOT_N = 5000
MSS_WINDOW = 48
SETUP_EXPIRY = 24
OTE_LO, OTE_HI = 0.62, 0.79
STOP_BUFFER_ATR = 0.10
MIN_STOP_ATR = 0.5
CHASE_ATR = 0.5
SLIP_ATR = 0.05
CAP_USD = 30.0
SPREAD_USD = 0.20
COMMISSION_USD = 0.11
MIN_RR = 1.5
CONTRACT = 100.0
LOTS = 0.01
EQ_MAX_AGE_S = 10 * 86400


def day_of(ts):
    return datetime.datetime.fromtimestamp(int(ts), datetime.timezone.utc).date().isoformat()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", default=None)
    parser.add_argument("--max-bars", type=int, default=None)
    parser.add_argument("--dump-trades", default=None,
                        help="optional path to dump per-rung trades json")
    args = parser.parse_args()
    t0 = time.time()

    all_rows = history.read_rows("XAUUSD", "M15") or []
    end = int(all_rows[-1]["time"])
    holdout_start = end - 90 * 86400
    dev = [b for b in all_rows if int(b["time"]) < holdout_start]
    if args.max_bars:
        dev = dev[:args.max_bars]
    n = len(dev)
    times = [int(b["time"]) for b in dev]
    atrs = atr_fn(dev, 14)
    days_present = len({day_of(t) for t in times})
    print("dev bars %d days %d holdout_start %s excluded" % (
        n, days_present,
        datetime.datetime.fromtimestamp(holdout_start, datetime.timezone.utc).isoformat()), flush=True)

    swings = ST.find_swings(dev, atr_multiple=1.0)
    highs_conf = sorted((int(p["confirmed_index"]), float(p["price"]))
                         for p in swings["highs"])
    lows_conf = sorted((int(p["confirmed_index"]), float(p["price"]))
                        for p in swings["lows"])
    highs_idx = [c for c, _ in highs_conf]
    lows_idx = [c for c, _ in lows_conf]

    def last_confirmed(conf, idxs, j):
        k = bisect.bisect_right(idxs, j) - 1
        return conf[k][1] if k >= 0 else None

    zones = P.fvg_zones(dev)

    # Pool timeline events: (avail_ts, (type,kind), price)
    events = []
    for inst in P.session_instances(dev, 900):
        for kind, price in (("HIGH", inst["high"]), ("LOW", inst["low"])):
            events.append((inst["available_from"],
                           ("session_" + inst["session"], kind), price))
    day_insts = P.period_instances(dev, 900, "utc")
    for inst in day_insts:
        if not inst["is_prior_to_last"]:
            continue
        for kind, price in (("HIGH", inst["high"]), ("LOW", inst["low"])):
            events.append((inst["available_from"], ("prev_day", kind), price))
    by_week = collections.defaultdict(list)
    for inst in day_insts:
        d = datetime.date.fromisoformat(inst["day"])
        monday = d.fromordinal(d.toordinal() - d.weekday())
        by_week[monday.isoformat()].append(inst)
    for wk, xs in sorted(by_week.items()):
        if len(xs) < 5:
            continue
        avail = max(x["available_from"] for x in xs)
        events.append((avail, ("prev_week", "HIGH"), max(x["high"] for x in xs)))
        events.append((avail, ("prev_week", "LOW"), min(x["low"] for x in xs)))
    events.sort(key=lambda e: e[0])

    eq_pools = sorted(P.equal_pools(dev),
                      key=lambda e: int(e["available_time"] or 0))

    d1_rows = history.read_rows("XAUUSD", "D1") or []
    h4_rows = history.read_rows("XAUUSD", "H4") or []

    def htf_asof(day_start_ts):
        d1 = [b for b in d1_rows if int(b["time"]) + 86400 <= day_start_ts][-250:]
        h4 = [b for b in h4_rows if int(b["time"]) + 14400 <= day_start_ts][-250:]
        out = {"d1": None, "h4": None, "above200": None}
        if len(d1) >= 40:
            out["d1"] = ST.read_structure(d1).get("trend")
            closes = [float(b["close"]) for b in d1]
            if len(closes) >= 200:
                out["above200"] = closes[-1] > sum(closes[-200:]) / 200.0
        if len(h4) >= 40:
            out["h4"] = ST.read_structure(h4).get("trend")
        return out

    htf_cache = {}

    def atr_at(i):
        v = atrs[i] if 0 <= i < len(atrs) else None
        return float(v) if v else None

    def resolve_exit(entry_i, fill, stop, target, buy):
        for j in range(entry_i, n):
            b = dev[j]
            o, h, l = float(b["open"]), float(b["high"]), float(b["low"])
            if buy:
                if o <= stop:
                    return j, o, "SL"
                if l <= stop:
                    return j, stop, "SL"
                if h >= target:
                    return j, target, "TP"
            else:
                if o >= stop:
                    return j, o, "SL"
                if h >= stop:
                    return j, stop, "SL"
                if l <= target:
                    return j, target, "TP"
        return None, None, "unresolved"

    # mutable live state updated in the main loop
    live = {"pools": {}, "eq_active": []}

    def make_trade(ep_key, buy, sweep_i, sweep_extreme, entry_i, zone=None):
        a_entry = atr_at(entry_i) or atr_at(sweep_i) or 0.0
        a_sweep = atr_at(sweep_i) or a_entry
        raw_open = float(dev[entry_i]["open"])
        if zone is not None:
            if buy and raw_open < zone[0] - CHASE_ATR * a_entry:
                return "chase_skip", None
            if not buy and raw_open > zone[1] + CHASE_ATR * a_entry:
                return "chase_skip", None
        fill = raw_open + (SLIP_ATR * a_entry if buy else -SLIP_ATR * a_entry)
        if buy:
            stop = sweep_extreme - STOP_BUFFER_ATR * a_sweep
            if fill - stop < MIN_STOP_ATR * a_entry:
                stop = fill - MIN_STOP_ATR * a_entry
        else:
            stop = sweep_extreme + STOP_BUFFER_ATR * a_sweep
            if stop - fill < MIN_STOP_ATR * a_entry:
                stop = fill + MIN_STOP_ATR * a_entry
        dist = abs(fill - stop)
        risk_usd = dist * CONTRACT * LOTS
        if risk_usd > CAP_USD + 1e-9:
            return "cap_refused", None
        pools = live["pools"]
        cands = []
        for (ty, kind), price in pools.items():
            if buy and kind == "HIGH" and price > fill:
                cands.append(price)
            if not buy and kind == "LOW" and price < fill:
                cands.append(price)
        for e in live["eq_active"]:
            if buy and e["kind"] == "HIGH" and float(e["price"]) > fill:
                cands.append(float(e["price"]))
            if not buy and e["kind"] == "LOW" and float(e["price"]) < fill:
                cands.append(float(e["price"]))
        if not cands:
            return "no_target", None
        target = min(cands) if buy else max(cands)
        if dist <= 0 or abs(target - fill) / dist < MIN_RR:
            return "rr_skip", None
        exit_i, exit_px, exit_kind = resolve_exit(entry_i, fill, stop, target, buy)
        base = {"episode": ep_key, "entry_i": entry_i, "day": day_of(times[entry_i])}
        if exit_kind == "unresolved":
            return "unresolved", {**base, "exit_kind": "unresolved",
                                  "net": None, "r_net": None}
        gross = ((exit_px - fill) if buy else (fill - exit_px)) * CONTRACT * LOTS
        net = gross - SPREAD_USD - COMMISSION_USD
        return "ok", {**base, "exit_i": exit_i, "exit_kind": exit_kind,
                      "fill": round(fill, 5), "stop": round(stop, 5),
                      "target": round(target, 5),
                      "risk_usd": round(risk_usd, 4), "net": round(net, 4),
                      "r_net": round(net / risk_usd, 4) if risk_usd else None}

    rungs = {k: {"trades": [], "cap_refused": 0, "rr_skip": 0,
                 "chase_skip": 0, "no_target": 0, "unresolved": 0}
             for k in ("L0", "L1", "L2", "L3", "L4", "L5")}
    htf_filtered = [0]

    def record(rung, status, trade):
        if status == "ok":
            rungs[rung]["trades"].append(trade)
        elif status in rungs[rung]:
            rungs[rung][status] += 1

    swept_ids = set()
    ev_ptr = 0
    eq_ptr = 0

    for i in range(n):
        t = times[i]
        while ev_ptr < len(events) and events[ev_ptr][0] <= t:
            _, key, price = events[ev_ptr]
            live["pools"][key] = price
            ev_ptr += 1
        while eq_ptr < len(eq_pools) and int(eq_pools[eq_ptr]["available_time"] or 0) <= t:
            live["eq_active"].append(eq_pools[eq_ptr])
            eq_ptr += 1
        if live["eq_active"]:
            live["eq_active"] = [e for e in live["eq_active"]
                                  if t - int(e["available_time"] or 0) <= EQ_MAX_AGE_S]
        if i < 250:
            continue
        bar = dev[i]
        cands = []
        for (ty, kind), price in live["pools"].items():
            cands.append(("%s_%s" % (ty, kind.lower()), kind, price, None))
        for e in live["eq_active"]:
            cands.append(("equal_" + e["kind"].lower(), e["kind"],
                          float(e["price"]), e))
        for pool_id, kind, price, eq in cands:
            uid = (pool_id, round(price, 3), int(eq["first_time"]) if eq else 0)
            if uid in swept_ids:
                continue
            side = P.sweep_side(bar, price)
            want = "BUY" if kind == "LOW" else "SELL"
            if side != want:
                continue
            swept_ids.add(uid)
            buy = want == "BUY"
            sweep_extreme = float(bar["low"]) if buy else float(bar["high"])
            ep_key = "%s|%d|%.3f" % (pool_id, i, price)

            if i + 1 < n:
                st_, tr = make_trade(ep_key, buy, i, sweep_extreme, i + 1)
                record("L0", st_, tr)

            mss_i = None
            for j in range(i + 1, min(i + 1 + MSS_WINDOW, n)):
                bj = dev[j]
                body = float(bj["close"]) - float(bj["open"])
                aj = atr_at(j) or 0.0
                if aj <= 0 or abs(body) < 1.0 * aj:
                    continue
                if buy:
                    ref = last_confirmed(highs_conf, highs_idx, j)
                    if ref is not None and float(bj["close"]) > ref and body > 0:
                        mss_i = j
                        break
                else:
                    ref = last_confirmed(lows_conf, lows_idx, j)
                    if ref is not None and float(bj["close"]) < ref and body < 0:
                        mss_i = j
                        break
            if mss_i is None:
                continue
            if mss_i + 1 < n:
                st_, tr = make_trade(ep_key, buy, i, sweep_extreme, mss_i + 1)
                record("L1", st_, tr)

            if buy:
                leg_start = sweep_extreme
                leg_end = max(float(dev[k]["high"]) for k in range(i, mss_i + 1))
                span = leg_end - leg_start
                ote = (leg_end - OTE_HI * span, leg_end - OTE_LO * span)
            else:
                leg_start = sweep_extreme
                leg_end = min(float(dev[k]["low"]) for k in range(i, mss_i + 1))
                span = leg_start - leg_end
                ote = (leg_end + OTE_LO * span, leg_end + OTE_HI * span)
            if span <= 0:
                continue

            expiry = mss_i + SETUP_EXPIRY
            want_dir = "BULLISH" if buy else "BEARISH"
            cand_zones = [z for z in zones
                          if z["direction"] == want_dir
                          and z["formed_index"] <= expiry
                          and z["expiry_index"] > mss_i
                          and (z["invalidated_index"] is None
                               or z["invalidated_index"] > mss_i)]

            def unmit(z, at_idx):
                # Untouched BEFORE bar at_idx: a first touch ON the
                # confirmation bar itself is the confirming touch
                # and does not mitigate beforehand. (Bug found on
                # first full run: evaluating untouched-at-k made
                # confirmation nearly impossible by construction.)
                return (z["formed_index"] <= at_idx
                        and (z["invalidated_index"] is None
                             or at_idx < z["invalidated_index"])
                        and at_idx < z["expiry_index"]
                        and (z["first_touch_index"] is None
                             or z["first_touch_index"] >= at_idx))

            def confirm_search(pred, zone_of):
                for k in range(mss_i + 1, min(expiry + 1, n)):
                    cl = float(dev[k]["close"])
                    for z in cand_zones:
                        if not unmit(z, k) or not pred(z):
                            continue
                        zb, zt = zone_of(z)
                        if zb <= cl <= zt:
                            return k, (zb, zt)
                return None, None

            conf_i, conf_zone = confirm_search(
                lambda z: True, lambda z: (z["bottom"], z["top"]))
            if conf_i is not None and conf_i + 1 < n:
                st_, tr = make_trade(ep_key, buy, i, sweep_extreme,
                                     conf_i + 1, zone=conf_zone)
                record("L2", st_, tr)

            def inter(z):
                return (max(z["bottom"], ote[0]), min(z["top"], ote[1]))

            conf3_i, conf3_zone = confirm_search(
                lambda z: not (z["top"] < ote[0] or z["bottom"] > ote[1]),
                inter)
            if conf3_i is not None and conf3_i + 1 < n:
                st3, tr3 = make_trade(ep_key, buy, i, sweep_extreme,
                                      conf3_i + 1, zone=conf3_zone)
                record("L3", st3, tr3)
                if st3 == "ok" and tr3 is not None:
                    dkey = day_of(times[conf3_i])
                    if dkey not in htf_cache:
                        ds = int(datetime.datetime.fromisoformat(
                            dkey + "T00:00:00+00:00").timestamp())
                        htf_cache[dkey] = htf_asof(ds)
                    h = htf_cache[dkey]
                    if buy:
                        htf_ok = (h["d1"] == "UPTREND" and h["h4"] == "UPTREND"
                                  and h["above200"] is True)
                    else:
                        htf_ok = (h["d1"] == "DOWNTREND" and h["h4"] == "DOWNTREND"
                                  and h["above200"] is False)
                    if htf_ok:
                        record("L4", "ok", tr3)
                        if P.is_kill_zone(times[conf3_i]):
                            record("L5", "ok", tr3)
                    else:
                        htf_filtered[0] += 1
        if i % 20000 == 0 and i:
            print(" bar %d/%d elapsed %.0fs L0=%d L3=%d" % (
                i, n, time.time() - t0, len(rungs["L0"]["trades"]),
                len(rungs["L3"]["trades"])), flush=True)

    print("scan done %.0fs" % (time.time() - t0), flush=True)

    def day_cluster_ci(values_by_day, rng, n_boot=BOOT_N):
        days = sorted(values_by_day)
        if not days:
            return None, None, None, []
        allv = [v for d in days for v in values_by_day[d]]
        mean = sum(allv) / len(allv)
        boots = []
        for _ in range(n_boot):
            flat = []
            for _ in days:
                flat.extend(values_by_day[rng.choice(days)])
            boots.append(sum(flat) / len(flat))
        boots.sort()
        return (round(mean, 4), round(boots[int(0.025 * n_boot)], 4),
                round(boots[int(0.975 * n_boot) - 1], 4), boots)

    rng = random.Random(SEED)
    rung_stats = {}
    for name in ("L0", "L1", "L2", "L3", "L4", "L5"):
        trades = [t for t in rungs[name]["trades"] if t.get("r_net") is not None]
        by_day = collections.defaultdict(list)
        for t in trades:
            by_day[t["day"]].append(float(t["r_net"]))
        mean, lo, hi, _ = day_cluster_ci(by_day, rng)
        ordered = sorted(trades, key=lambda t: t.get("exit_i") or 0)
        cum = peak = maxdd = 0.0
        for t in ordered:
            cum += float(t["net"])
            peak = max(peak, cum)
            maxdd = max(maxdd, peak - cum)
        rung_stats[name] = {
            "signals": len(rungs[name]["trades"]),
            "resolved": len(trades),
            "unresolved": rungs[name]["unresolved"],
            "cap_refused": rungs[name]["cap_refused"],
            "rr_skip": rungs[name]["rr_skip"],
            "chase_skip": rungs[name]["chase_skip"],
            "no_target": rungs[name]["no_target"],
            "per_day": round(len(rungs[name]["trades"]) / days_present, 4) if days_present else 0,
            "avgR_net": mean, "ci_lo": lo, "ci_hi": hi,
            "net_usd": round(sum(float(t["net"]) for t in trades), 2),
            "maxdd_usd": round(maxdd, 2),
            "maxdd_pct_virtual": round(maxdd / 2000.0 * 100, 3),
        }
    rung_stats["L3"]["htf_filtered"] = htf_filtered[0]

    pairs = {}
    comparisons = []
    prev = "L0"
    for name in ("L1", "L2", "L3", "L4", "L5"):
        cur = {t["episode"]: t for t in rungs[name]["trades"] if t.get("r_net") is not None}
        old = {t["episode"]: t for t in rungs[prev]["trades"] if t.get("r_net") is not None}
        if name in ("L1", "L2", "L3"):
            common = sorted(set(cur) & set(old))
            by_day = collections.defaultdict(list)
            deltas = []
            for ep in common:
                d = float(cur[ep]["r_net"]) - float(old[ep]["r_net"])
                by_day[cur[ep]["day"]].append(d)
                deltas.append(d)
            mean, lo, hi, boots = day_cluster_ci(by_day, rng)
            method = "paired_by_episode"
            paired_n = len(common)
        else:
            # filter rungs: difference of means, day-cluster bootstrap
            by_day_cur = collections.defaultdict(list)
            by_day_old = collections.defaultdict(list)
            for t in cur.values():
                by_day_cur[t["day"]].append(float(t["r_net"]))
            for t in old.values():
                by_day_old[t["day"]].append(float(t["r_net"]))
            days_all = sorted(set(by_day_cur) | set(by_day_old))
            def diff_mean(days_sample):
                a = [v for d in days_sample for v in by_day_cur.get(d, [])]
                b = [v for d in days_sample for v in by_day_old.get(d, [])]
                if not a or not b:
                    return 0.0
                return sum(a) / len(a) - sum(b) / len(b)
            boots = []
            for _ in range(BOOT_N):
                samp = [rng.choice(days_all) for _ in days_all]
                boots.append(diff_mean(samp))
            boots_sorted = sorted(boots)
            mean = round(diff_mean(days_all), 4)
            lo = round(boots_sorted[int(0.025 * BOOT_N)], 4)
            hi = round(boots_sorted[int(0.975 * BOOT_N) - 1], 4)
            deltas = [float(cur[ep]["r_net"]) - float(old[ep]["r_net"])
                      for ep in sorted(set(cur) & set(old))]
            method = "diff_of_means_day_cluster"
            paired_n = len(set(cur) & set(old))
        if boots:
            p_le = sum(1 for b in boots if b <= 0) / BOOT_N
            p_ge = sum(1 for b in boots if b >= 0) / BOOT_N
            pval = min(1.0, 2 * min(p_le, p_ge))
        else:
            pval = 1.0
        pairs[name] = {
            "prev": prev, "method": method, "paired_n": paired_n,
            "delta_avgR": mean, "ci_lo": lo, "ci_hi": hi,
            "p_raw": round(pval, 6),
            "sigma_delta": (round(statistics.pstdev(deltas), 4)
                            if len(deltas) > 1 else None),
        }
        comparisons.append(name)
        prev = name

    ranked = sorted(comparisons, key=lambda k: pairs[k]["p_raw"])
    adj = {}
    running = 0.0
    for rank, name in enumerate(ranked):
        m = len(ranked)
        adj_p = min(1.0, (m - rank) * pairs[name]["p_raw"])
        running = max(running, adj_p)
        adj[name] = round(min(1.0, running), 6)
    kept = {}
    for name in comparisons:
        p = pairs[name]
        p["p_holm"] = adj[name]
        kept[name] = bool(p["delta_avgR"] is not None and p["delta_avgR"] > 0
                          and adj[name] < 0.05)
        if p["sigma_delta"]:
            n_req = ((1.96 + 0.8416) ** 2) * (p["sigma_delta"] ** 2) / 0.01
            per_day = rung_stats[name]["per_day"]
            p["n_required_0.10R_80pct"] = round(n_req, 1)
            p["months_to_evidence"] = (round(n_req / (per_day * 21.0), 1)
                                       if per_day else None)
        else:
            p["n_required_0.10R_80pct"] = None
            p["months_to_evidence"] = None

    out = {
        "dev_bars": n, "dev_days": days_present,
        "holdout_start_ts": holdout_start,
        "rungs": rung_stats, "paired": pairs, "kept": kept,
        "seed": SEED, "bootstrap_n": BOOT_N,
        "elapsed_s": round(time.time() - t0, 1),
    }
    print(json.dumps(out, indent=1), flush=True)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1)
    if args.dump_trades:
        with open(args.dump_trades, "w", encoding="utf-8") as fh:
            json.dump({k: v["trades"] for k, v in rungs.items()}, fh)
    return 0


if __name__ == "__main__":
    sys.exit(main())
