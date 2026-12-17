"""
Entry-quality shadow lab (preregistered 2026-12-17 in
docs/ENTRY_QUALITY_PLAN.md). Decision-level shadow log for
EVERY H1 close with directional overall bias since the lane
started, backfilled retro from the candle store, outcomes
under the current exit rule (lab X0) plus entry variants:
  baseline  every directional decision traded (hypothetical)
  Y1        regime-aligned only (skip counter-regime)
  Y2        confirmed entry (first directional closed M15
            candle within 3 bars; next-open fill + 0.05xATR
            adverse; chase skip >0.5xATR(H1))
  Y1+Y2     both
Offline analysis only; writes data/h1_shadow_decisions.jsonl
(decision + outcome events, idempotent by decision_id).
Exploratory: development period, NOT promotion evidence.
H-2026-12-16-SELL arose from the used replay period and the
lane trades since then share the same below-SMA200 regime -
a pass here is not independent confirmation (see plan).

Run: python tools/entry_quality_lab.py [--json out.json]
"""

import argparse
import bisect
import collections
import datetime
import json
import os
import random
import statistics
import sys
import time

sys.path.insert(0, ".")
from data import history
from indicators import atr as atr_fn
import tools.exit_geometry_lab as lab
import analysis as analysis_pkg

SEED = 20261216
BOOT_N = 5000
LANE_START = 1797246001.0


def outcome_validity(net, risk_usd, first_bar_ts, entry_ts):
    """Replay hygiene (docs/REPLAY_HYGIENE.md): INVALID if the
    loss exceeds 1.1x planned stop risk, or the path starts
    after a store gap at entry. Returns (ok, reason_or_None)."""
    if net is not None and risk_usd and float(net) < -1.1 * float(risk_usd):
        return False, "over_stop"
    if first_bar_ts is not None and entry_ts is not None:
        if int(first_bar_ts) > int(entry_ts) + 120:
            return False, "store_gap_at_entry"
    return True, None


def day_of(ts):
    return datetime.datetime.fromtimestamp(int(ts), datetime.timezone.utc).date().isoformat()


def session_of(ts):
    h = datetime.datetime.fromtimestamp(int(ts), datetime.timezone.utc).hour
    return "asia" if h < 7 else "london" if h < 13 else "newyork" if h < 19 else "evening"


def h1_shadow_path():
    root = getattr(__import__("config"), "DATA_DIR", "data")
    return os.path.join(str(root), "h1_shadow_decisions.jsonl")


def load_existing():
    seen_dec, seen_out = set(), {}
    try:
        with open(h1_shadow_path(), encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if rec.get("event") == "decision":
                    seen_dec.add(rec.get("decision_id"))
                elif rec.get("event") == "outcome":
                    # last event per (decision, variant) wins
                    seen_out[(rec.get("decision_id"), rec.get("variant"))] = rec
    except OSError:
        pass
    return seen_dec, seen_out


def append_record(rec):
    path = h1_shadow_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, default=str) + "\n")


def y2_entry(m15_all, m15_times, close_ts, buy, h1_close_price,
             atr_h1):
    """Y2 confirmed entry (preregistered): first of up to 3 M15
    candles starting at/after the H1 close that closes in the
    bias direction; skip on chase (>0.5xATR(H1) already moved
    in bias direction at confirmation close). Returns
    (fill_price, fill_ts, reason_or_None)."""
    if atr_h1 <= 0:
        return None, None, "no_atr"
    i0 = bisect.bisect_left(m15_times, int(close_ts))
    sign = 1.0 if buy else -1.0
    for idx in range(i0, min(i0 + 3, len(m15_all))):
        b = m15_all[idx]
        o, c = float(b["open"]), float(b["close"])
        if not ((c > o) if buy else (c < o)):
            continue
        moved = (c - h1_close_price) if buy else (h1_close_price - c)
        if moved > 0.5 * atr_h1:
            return None, None, "chase_skip"
        nxt_i = idx + 1
        if nxt_i >= len(m15_all):
            return None, None, "no_next_bar"
        nxt = m15_all[nxt_i]
        fill = float(nxt["open"]) + sign * 0.05 * atr_h1
        return round(fill, 5), int(nxt["time"]), None
    return None, None, "no_confirmation"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", default=None)
    parser.add_argument("--no-append", action="store_true")
    args = parser.parse_args()
    t0 = time.time()

    TF_SPAN = {"D1": 86400, "H4": 14400, "H1": 3600, "M15": 900, "M5": 300}
    DATA = {tf: (history.read_rows("XAUUSD", tf) or []) for tf in TF_SPAN}
    m1 = DATA.get("M5") or []
    # M1 path from history store (separate read for lab simulate)
    m1_path = history.read_rows("XAUUSD", "M1") or []
    m1_times = [int(b["time"]) for b in m1_path]
    h1_all = DATA["H1"]
    ledger = json.load(open("data/mt5_route/ledger.json", encoding="utf-8"))
    opened = sorted(ledger.get("opened") or [],
                    key=lambda r: float(r.get("opened_at") or 0))
    closures = ledger.get("closures") or []
    try:
        drows = [json.loads(l) for l in
                 open("data/practice_decisions.jsonl", encoding="utf-8") if l.strip()]
    except Exception:
        drows = []
    dec_by_bar = {}
    for r in drows:
        if r.get("bar_time") is not None:
            dec_by_bar.setdefault(int(r["bar_time"]), []).append(r)

    def slice_to(rows, now, span, limit=300):
        return [b for b in rows if int(b["time"]) + span <= now][-limit:]

    holder = {}
    orig_fetch = analysis_pkg.fetcher.full_instrument
    analysis_pkg.fetcher.full_instrument = lambda c, t: holder["b"]

    closes = []
    _h1_times = {int(b["time"]) for b in h1_all}
    _ct = int(LANE_START // 3600) * 3600 + 3600
    _last_h1_close = int(h1_all[-1]["time"]) + 3600 if h1_all else 0
    while _ct <= _last_h1_close:
        # Replay hygiene rule 2: never fabricate a decision from
        # a stale slice - the H1 bar for this close must exist.
        if (_ct - 3600) in _h1_times:
            closes.append(_ct)
        _ct += 3600

    decisions = []
    try:
        for close_ts in closes:
            at = close_ts + 120
            candles = {tf: slice_to(DATA[tf], at, TF_SPAN[tf]) for tf in TF_SPAN}
            if not candles["M5"] or not candles["H1"]:
                continue
            lc = float(candles["M5"][-1]["close"])
            holder["b"] = {
                "label": "Gold", "group": "metals",
                "quote": {"bid": lc, "ask": lc, "mid": lc},
                "provider": "history", "provider_label": "lab",
                "realtime": False, "broker_symbol": "XAUUSDz",
                "spec": {}, "timeframes": list(TF_SPAN), "candles": candles}
            a = analysis_pkg.analyse_instrument("XAUUSD")
            overall = str(((a.get("overall") or {}).get("bias") or "")).upper()
            if overall not in ("BULLISH", "BEARISH"):
                continue
            view = str(((a.get("view") or {}).get("bias") or "")).lower()
            reg = a.get("regime200") or {}
            sm = a.get("structure_multi") or {}
            atr_s = [x for x in atr_fn(candles["H1"], 14) if x]
            atr_h1 = atr_s[-1] if atr_s else 0.0
            h1_close_price = float(candles["H1"][-1]["close"])
            buy = overall == "BULLISH"
            # lane action actually taken
            took = [o for o in opened
                    if close_ts <= float(o.get("opened_at") or 0) < close_ts + 300
                    and o.get("strategy_version") == "practice"]
            if took:
                action = {"traded": True, "ticket": took[0].get("ticket"),
                          "reason": "opened"}
            else:
                rows_bar = dec_by_bar.get(close_ts - 3600) or []
                reason = None
                for rr in rows_bar:
                    if rr.get("decision") in ("missed", "blocked", "skipped"):
                        reason = "%s/%s" % (rr.get("decision"), rr.get("stage"))
                        break
                if reason is None:
                    # infer hour cap: another practice entry same clock hour
                    same_hour = [o for o in opened
                                 if int(float(o.get("opened_at") or 0)) // 3600 == close_ts // 3600
                                 and o.get("strategy_version") == "practice"]
                    reason = ("hour_cap" if same_hour else
                              "not_traded_prelog_or_host_asleep")
                action = {"traded": False, "ticket": None, "reason": reason}
            decisions.append({
                "decision_id": "h1shadow|%d|%s" % (close_ts, overall),
                "close_ts": close_ts,
                "buy": buy,
                "bias": overall, "view_bias": view,
                "d1_trend": (sm.get("D1") or {}).get("trend"),
                "h4_trend": (sm.get("H4") or {}).get("trend"),
                "above200": reg.get("above"),
                "sma200": reg.get("sma200"),
                "d1_close": reg.get("close"),
                "session": session_of(close_ts),
                "atr_h1": round(float(atr_h1), 4),
                "spread_usd": 0.20,
                "h1_close_price": h1_close_price,
                "lane_action": action,
                "day": day_of(close_ts),
            })
    finally:
        analysis_pkg.fetcher.full_instrument = orig_fetch

    print("directional decisions:", len(decisions), flush=True)
    seen_dec, seen_out = load_existing()

    def outcome_for(dec, entry_price, entry_ts, variant_label):
        lab.entry_time = float(entry_ts)
        start_idx = bisect.bisect_left(m1_times, int(entry_ts // 60 * 60))
        path = m1_path[start_idx:start_idx + 60 * 24 * 7]
        first_ts = int(path[0]["time"]) if path else None
        direction = "BUY" if dec["buy"] else "SELL"
        res = lab.simulate(entry_price, direction, dec["atr_h1"], path, "X0")
        risk = res["dist0"] * 100.0 * 0.01
        _ok_gap, _why_gap = outcome_validity(None, risk, first_ts, entry_ts)
        if res["exit_kind"] == "unresolved" or res["exit_price"] is None:
            return {"exit_kind": "unresolved", "net": None, "r_net": None,
                    "initial_stop": bool(res.get("initial_stop")),
                    "valid": _ok_gap, "invalid_reason": _why_gap}
        sign = 1.0 if dec["buy"] else -1.0
        gross = (float(res["exit_price"]) - entry_price) * sign * 100.0 * 0.01
        net = gross - 0.31
        _ok, _why = outcome_validity(net, risk, first_ts, entry_ts)
        return {"exit_kind": res["exit_kind"], "net": round(net, 4),
                "r_net": round(net / risk, 4) if risk else None,
                "initial_stop": bool(res.get("initial_stop")),
                "valid": _ok, "invalid_reason": _why}

    m15_all = DATA["M15"]
    m15_times = [int(b["time"]) for b in m15_all]
    outcomes = {"baseline": {}, "Y1": {}, "Y2": {}, "Y1Y2": {}}
    for dec in decisions:
        did = dec["decision_id"]
        if not args.no_append and did not in seen_dec:
            append_record({"event": "decision", **dec, "retro": True})
            seen_dec.add(did)
        buy = dec["buy"]
        above = dec["above200"]
        # baseline
        o_base = outcome_for(dec, dec["h1_close_price"], dec["close_ts"], "baseline")
        outcomes["baseline"][did] = o_base
        # Y1
        y1_skip = (buy and above is False) or ((not buy) and above is True)
        outcomes["Y1"][did] = None if y1_skip else o_base
        # Y2 confirmation (helper shared with tests)
        _fill, _fill_ts, _y2_reason = y2_entry(
            m15_all, m15_times, dec["close_ts"], buy,
            dec["h1_close_price"], dec["atr_h1"])
        if _fill is not None:
            y2 = outcome_for(dec, _fill, _fill_ts, "Y2")
            dec["_y2_fill"] = _fill
        else:
            y2 = _y2_reason
        outcomes["Y2"][did] = y2 if isinstance(y2, dict) else None
        outcomes["Y1Y2"][did] = None if y1_skip else outcomes["Y2"][did]
        if not args.no_append:
            for vname, o in (("baseline", o_base), ("Y1", outcomes["Y1"][did]),
                             ("Y2", outcomes["Y2"][did]),
                             ("Y1Y2", outcomes["Y1Y2"][did])):
                _stored = seen_out.get((did, vname))
                if _stored is not None:
                    _same = (
                        _stored.get("exit_kind") == (o.get("exit_kind") if o else "skipped")
                        and _stored.get("net") == (o.get("net") if o else None)
                        and _stored.get("valid") == (o.get("valid") if o else None))
                    if _same:
                        continue
                if o is None:
                    append_record({"event": "outcome", "decision_id": did,
                                   "variant": vname, "exit_kind": "skipped",
                                   "net": None, "r_net": None,
                                   "day": dec["day"], "buy": buy, "retro": True})
                else:
                    append_record({"event": "outcome", "decision_id": did,
                                   "variant": vname, "exit_kind": o.get("exit_kind"),
                                   "net": o.get("net"), "r_net": o.get("r_net"),
                                   "initial_stop": o.get("initial_stop"),
                                   "valid": o.get("valid"),
                                   "invalid_reason": o.get("invalid_reason"),
                                   "day": dec["day"], "buy": buy, "retro": True})
                seen_out[(did, vname)] = {"exit_kind": (o.get("exit_kind") if o else "skipped"),
                                          "net": (o.get("net") if o else None),
                                          "valid": (o.get("valid") if o else None)}

    invalid_outcomes = []
    for _vn, _mp in outcomes.items():
        for _did, _o in _mp.items():
            if _o is not None and _o.get("valid") is False:
                invalid_outcomes.append({
                    "decision_id": _did, "variant": _vn,
                    "reason": _o.get("invalid_reason"),
                    "net": _o.get("net")})

    def stats_for(vname, dec_filter=None):
        rows = []
        for dec in decisions:
            if dec_filter and not dec_filter(dec):
                continue
            o = outcomes[vname].get(dec["decision_id"])
            if o is None or o.get("valid") is False:
                continue
            rows.append((dec, o))
        resolved = [(d, o) for d, o in rows if o.get("r_net") is not None]
        wins = [float(o["net"]) for _, o in resolved if float(o["net"]) > 0]
        losses = [float(o["net"]) for _, o in resolved if float(o["net"]) < 0]
        by_day = collections.defaultdict(list)
        for d, o in resolved:
            by_day[d["day"]].append(float(o["r_net"]))
        return rows, resolved, wins, losses, by_day

    def cluster_ci(by_day, rng):
        days = sorted(by_day)
        if not days:
            return None, None, None, []
        flat = [v for d in days for v in by_day[d]]
        mean = sum(flat) / len(flat)
        boots = []
        for _ in range(BOOT_N):
            samp = []
            for _ in days:
                samp.extend(by_day[rng.choice(days)])
            boots.append(sum(samp) / len(samp))
        boots.sort()
        return (round(mean, 4), round(boots[int(0.025 * BOOT_N)], 4),
                round(boots[int(0.975 * BOOT_N) - 1], 4), boots)

    rng = random.Random(SEED)
    report = {"decisions": len(decisions), "variants": {}}
    base_by_id = outcomes["baseline"]
    comparisons = {}
    for vname in ("baseline", "Y1", "Y2", "Y1Y2"):
        rows, resolved, wins, losses, by_day = stats_for(vname)
        mean, lo, hi, _ = cluster_ci(by_day, rng)
        cum = peak = maxdd = 0.0
        for d, o in resolved:
            cum += float(o["net"])
            peak = max(peak, cum)
            maxdd = max(maxdd, peak - cum)
        dir_split = {}
        for side in (True, False):
            xs = [(d, o) for d, o in resolved if d["buy"] == side]
            dir_split["BUY" if side else "SELL"] = {
                "n": len(xs),
                "avgR": (round(sum(float(o["r_net"]) for _, o in xs) / len(xs), 4)
                         if xs else None),
                "net": round(sum(float(o["net"]) for _, o in xs), 2),
            }
        report["variants"][vname] = {
            "n_trades": len(resolved),
            "unresolved": len(rows) - len(resolved),
            "win_rate_pct": round(100 * len(wins) / len(resolved), 1) if resolved else None,
            "avg_win": round(sum(wins) / len(wins), 2) if wins else None,
            "avg_loss": round(sum(losses) / len(losses), 2) if losses else None,
            "largest_loss": round(min(losses), 2) if losses else None,
            "expectancy_usd": (round(sum(float(o["net"]) for _, o in resolved) / len(resolved), 4)
                               if resolved else None),
            "avgR_net": mean, "ci_lo": lo, "ci_hi": hi,
            "net_usd": round(sum(float(o["net"]) for _, o in resolved), 2),
            "maxdd_usd": round(maxdd, 2),
            "stopouts_per_100": (round(100 * sum(1 for _, o in resolved if o.get("initial_stop")) / len(resolved), 1)
                                 if resolved else None),
            "direction_split": dir_split,
        }
    # paired / diff-of-means vs baseline
    for vname in ("Y1", "Y2", "Y1Y2"):
        cur = outcomes[vname]
        if vname == "Y2":
            common = [d for d in decisions
                      if cur.get(d["decision_id"]) and cur[d["decision_id"]].get("r_net") is not None
                      and base_by_id.get(d["decision_id"]) and base_by_id[d["decision_id"]].get("r_net") is not None]
            by_day = collections.defaultdict(list)
            deltas = []
            for d in common:
                delta = float(cur[d["decision_id"]]["r_net"]) - float(base_by_id[d["decision_id"]]["r_net"])
                by_day[d["day"]].append(delta)
                deltas.append(delta)
            mean, lo, hi, boots = cluster_ci(by_day, rng)
            method = "paired_by_decision"
            paired_n = len(common)
        else:
            by_cur = collections.defaultdict(list)
            by_base = collections.defaultdict(list)
            for d in decisions:
                o = cur.get(d["decision_id"])
                if o and o.get("r_net") is not None:
                    by_cur[d["day"]].append(float(o["r_net"]))
                b = base_by_id.get(d["decision_id"])
                if b and b.get("r_net") is not None:
                    by_base[d["day"]].append(float(b["r_net"]))
            days_all = sorted(set(by_cur) | set(by_base))
            def diff_mean(sample):
                a = [v for dd in sample for v in by_cur.get(dd, [])]
                bb = [v for dd in sample for v in by_base.get(dd, [])]
                return (sum(a) / len(a) - sum(bb) / len(bb)) if a and bb else 0.0
            boots = sorted(diff_mean([rng.choice(days_all) for _ in days_all])
                           for _ in range(BOOT_N))
            mean = round(diff_mean(days_all), 4)
            lo = round(boots[int(0.025 * BOOT_N)], 4)
            hi = round(boots[int(0.975 * BOOT_N) - 1], 4)
            deltas = [float(cur[d["decision_id"]]["r_net"]) - float(base_by_id[d["decision_id"]]["r_net"])
                      for d in decisions
                      if cur.get(d["decision_id"]) and cur[d["decision_id"]].get("r_net") is not None
                      and base_by_id.get(d["decision_id"]) and base_by_id[d["decision_id"]].get("r_net") is not None]
            method = "diff_of_means_day_cluster"
            paired_n = len(deltas)
        p_le = sum(1 for b in boots if b <= 0) / BOOT_N if boots else 1.0
        p_ge = sum(1 for b in boots if b >= 0) / BOOT_N if boots else 1.0
        pval = min(1.0, 2 * min(p_le, p_ge)) if boots else 1.0
        comparisons[vname] = {
            "method": method, "paired_n": paired_n,
            "delta_avgR": mean, "ci_lo": lo, "ci_hi": hi, "p_raw": round(pval, 6),
            "sigma_delta": (round(statistics.pstdev(deltas), 4) if len(deltas) > 1 else None),
        }
    ranked = sorted(comparisons, key=lambda k: comparisons[k]["p_raw"])
    running = 0.0
    for rank, name in enumerate(ranked):
        adj_p = min(1.0, (len(ranked) - rank) * comparisons[name]["p_raw"])
        running = max(running, adj_p)
        comparisons[name]["p_holm"] = round(min(1.0, running), 6)
        comparisons[name]["kept"] = bool(
            comparisons[name]["delta_avgR"] is not None
            and comparisons[name]["delta_avgR"] > 0
            and comparisons[name]["p_holm"] < 0.05
            and comparisons[name]["ci_lo"] is not None
            and comparisons[name]["ci_lo"] > 0)
        sd = comparisons[name]["sigma_delta"]
        if sd:
            n_req = ((1.96 + 0.8416) ** 2) * (sd ** 2) / 0.01
            per_day = report["variants"][name]["n_trades"] / max(1, len({d["day"] for d in decisions}))
            comparisons[name]["n_required_0.10R_80pct"] = round(n_req, 1)
            comparisons[name]["months_to_evidence"] = (
                round(n_req / (per_day * 21.0), 1) if per_day else None)
    report["comparisons_vs_baseline"] = comparisons
    report["invalid_outcomes"] = invalid_outcomes
    report["elapsed_s"] = round(time.time() - t0, 1)
    print(json.dumps(report, indent=1), flush=True)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
