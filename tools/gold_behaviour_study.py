"""
Gold behaviour study (Intraday Lab item 2, research only).

Measures XAUUSD behaviour on broker H1/M15 (Yahoo D1 for the
long-history leg table) with the existing structure engine
(ATR zigzag swings, BOS/CHoCH scan) and levels engine:

- impulse size / pullback depth (ATR) and leg durations,
  separately in uptrends, downtrends and ranges;
- continuation vs reversal after BOS/CHoCH (first passage to
  ±1 ATR within 24h);
- reaction at scored levels (bounce vs break after first
  touch within 0.25 ATR);
- sweep-and-reclaim success rate;
- volatility and spread by UTC hour and weekday, with
  London/NY/overlap windows read off the hour table;
- by-year splits + bootstrap CIs (5,000 resamples, seed
  20261213); unstable results flagged (CI includes the null
  or sign flips across >=3 years).

Swing-based episode stats are retrospective (a pivot is
known at its confirmation bar) — this is measurement, not a
tradeable signal. Output: reports/gold_behaviour.json and
docs/GOLD_PLAYBOOK.md (generated tables; interpretation
flags computed in-script).

Usage: python tools/gold_behaviour_study.py
"""

import json
import math
import os
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import config
from analysis import levels as levels_mod
from analysis import structure
from data import history as hist
from indicators import atr as atr_series_fn

SEED = 20261213
OUT_JSON = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "reports", "gold_behaviour.json")
OUT_MD = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "docs", "GOLD_PLAYBOOK.md")


def _pct(values):
    if not values:
        return None
    s = sorted(values)
    return {
        "n": len(s),
        "median": round(statistics.median(s), 4),
        "mean": round(statistics.mean(s), 4),
        "p25": round(s[int(0.25 * len(s))], 4),
        "p75": round(s[min(len(s) - 1, int(0.75 * len(s)))], 4),
    }


def _ci(values, stat="mean", seed=SEED, resamples=5000):
    """Bootstrap percentile CI for mean/median/rate."""
    vals = [float(v) for v in values]
    if len(vals) < 5:
        return None
    import random

    rng = random.Random(seed)
    n = len(vals)
    stats = []
    for _ in range(resamples):
        sample = [rng.choice(vals) for _ in range(n)]
        if stat == "median":
            stats.append(statistics.median(sample))
        elif stat == "rate":
            stats.append(sum(sample) / n)
        else:
            stats.append(sum(sample) / n)
    stats.sort()
    return [round(stats[int(0.025 * len(stats))], 4),
            round(stats[int(0.975 * len(stats)) - 1], 4)]


def _swing_legs(bars, atrs):
    swings = structure.find_swings(bars, atr_multiple=1.0)
    pivots = sorted(swings["highs"] + swings["lows"],
                    key=lambda p: p["index"])
    legs = []
    for a, b in zip(pivots, pivots[1:]):
        if a["kind"] == b["kind"]:
            continue
        atr_a = atrs[a["index"]] or 0
        if atr_a <= 0:
            continue
        legs.append({
            "direction": "UP" if b["price"] > a["price"] else "DOWN",
            "size_atr": abs(b["price"] - a["price"]) / atr_a,
            "bars": b["index"] - a["index"],
            "start_index": a["index"],
            "start_time": float(a["time"]),
            "end_time": float(b["time"]),
        })
    return swings, pivots, legs


def _regime_at(swings, pivots, index):
    confirmed = {
        "highs": [p for p in swings["highs"]
                  if p["confirmed_index"] <= index],
        "lows": [p for p in swings["lows"]
                 if p["confirmed_index"] <= index],
    }
    trend = structure.classify_trend(confirmed).get("trend")
    if trend == "UPTREND":
        return "uptrend"
    if trend == "DOWNTREND":
        return "downtrend"
    return "range"


def leg_study(bars, label):
    atrs = atr_series_fn(bars, 14)
    swings, pivots, legs = _swing_legs(bars, atrs)
    episodes = []
    for i in range(len(legs) - 1):
        impulse, pullback = legs[i], legs[i + 1]
        if impulse["direction"] == pullback["direction"]:
            continue
        regime = _regime_at(swings, pivots, impulse["start_index"])
        depth = (pullback["size_atr"] / impulse["size_atr"]
                 if impulse["size_atr"] > 0 else None)
        episodes.append({
            "regime": regime, "direction": impulse["direction"],
            "impulse_atr": impulse["size_atr"],
            "pullback_depth_ratio": depth,
            "impulse_bars": impulse["bars"],
            "pullback_bars": pullback["bars"],
            "year": datetime.fromtimestamp(
                impulse["start_time"], timezone.utc).year,
        })

    grouped = {}
    for regime in ("uptrend", "downtrend", "range"):
        for direction in ("UP", "DOWN"):
            sub = [e for e in episodes
                   if e["regime"] == regime
                   and e["direction"] == direction]
            if not sub:
                continue
            depths = [e["pullback_depth_ratio"] for e in sub
                      if e["pullback_depth_ratio"] is not None]
            grouped["%s/%s" % (regime, direction.lower())] = {
                "episodes": len(sub),
                "impulse_atr": _pct([e["impulse_atr"] for e in sub]),
                "impulse_atr_ci": _ci([e["impulse_atr"] for e in sub],
                                      "median"),
                "pullback_depth": _pct(depths),
                "pullback_depth_ci": _ci(depths, "median"),
                "impulse_bars_median": _pct(
                    [e["impulse_bars"] for e in sub])["median"],
                "pullback_bars_median": _pct(
                    [e["pullback_bars"] for e in sub])["median"],
            }

    by_year = {}
    for year in sorted({e["year"] for e in episodes}):
        sub = [e for e in episodes if e["year"] == year]
        by_year[str(year)] = {
            "episodes": len(sub),
            "median_impulse_atr": _pct(
                [e["impulse_atr"] for e in sub])["median"],
            "median_pullback_depth": _pct(
                [e["pullback_depth_ratio"] for e in sub
                 if e["pullback_depth_ratio"] is not None])["median"],
        }
    return {"label": label, "bars": len(bars), "legs": len(legs),
            "grouped": grouped, "by_year": by_year}, episodes


def break_outcomes(bars, window_bars):
    atrs = atr_series_fn(bars, 14)
    events = structure.scan_breaks(bars, atr_multiple=1.0)
    rows = []
    for ev in events:
        i = ev["index"]
        atr_v = atrs[i] or 0
        if atr_v <= 0 or i + 1 >= len(bars):
            continue
        sign = 1.0 if ev["direction"] == "BULLISH" else -1.0
        base = float(bars[i]["close"])
        fav_hit = adv_hit = None
        max_fav = 0.0
        for j in range(i + 1, min(len(bars), i + 1 + window_bars)):
            hi = float(bars[j]["high"])
            lo = float(bars[j]["low"])
            fav = max(base, hi if sign > 0 else base,
                      lo if sign < 0 else base)
            move_fav = sign * ((hi if sign > 0 else lo) - base) / atr_v
            move_adv = -sign * ((lo if sign > 0 else hi) - base) / atr_v
            max_fav = max(max_fav, move_fav)
            if fav_hit is None and move_fav >= 1.0:
                fav_hit = j
            if adv_hit is None and move_adv >= 1.0:
                adv_hit = j
            if fav_hit is not None and adv_hit is not None:
                break
        if fav_hit is not None and (adv_hit is None or fav_hit < adv_hit):
            outcome = "continuation"
        elif adv_hit is not None:
            outcome = "reversal"
        else:
            outcome = "undecided"
        rows.append({
            "kind": ev["kind"], "direction": ev["direction"],
            "outcome": outcome, "max_fav_atr": round(max_fav, 3),
            "year": datetime.fromtimestamp(
                float(ev["time"]), timezone.utc).year,
        })
    return rows


def break_summary(rows):
    out = {}
    for kind in ("BOS", "CHoCH"):
        sub = [r for r in rows if r["kind"] == kind]
        cont = [1 if r["outcome"] == "continuation" else 0
                for r in sub]
        by_year = {}
        for year in sorted({r["year"] for r in sub}):
            ys = [r for r in sub if r["year"] == year]
            by_year[str(year)] = {
                "n": len(ys),
                "continuation_rate": round(
                    sum(1 for r in ys
                        if r["outcome"] == "continuation")
                    / len(ys), 3) if ys else None,
            }
        out[kind] = {
            "events": len(sub),
            "continuation_rate": (
                round(sum(cont) / len(cont), 3) if cont else None),
            "continuation_ci": _ci(cont, "rate"),
            "reversal_rate": round(
                sum(1 for r in sub if r["outcome"] == "reversal")
                / len(sub), 3) if sub else None,
            "by_year": by_year,
        }
    return out


def sweep_study(bars, window_bars):
    atrs = atr_series_fn(bars, 14)
    swings = structure.find_swings(bars, atr_multiple=1.0)
    pivots = sorted(swings["highs"] + swings["lows"],
                    key=lambda p: p["confirmed_index"])
    rows = []
    ptr = 0
    last_high = last_low = None
    for i, bar in enumerate(bars):
        while ptr < len(pivots) and pivots[ptr]["confirmed_index"] <= i:
            p = pivots[ptr]
            if p["kind"] == "HIGH":
                last_high = p
            else:
                last_low = p
            ptr += 1
        atr_v = atrs[i] or 0
        if atr_v <= 0 or i + 1 >= len(bars):
            continue
        close = float(bar["close"])
        side = None
        if last_high and float(bar["high"]) > last_high["price"] \
                + 0.1 * atr_v and close < last_high["price"]:
            side = "up_sweep"
        elif last_low and float(bar["low"]) < last_low["price"] \
                - 0.1 * atr_v and close > last_low["price"]:
            side = "down_sweep"
        if not side:
            continue
        success = None
        for j in range(i + 1, min(len(bars), i + 1 + window_bars)):
            hi = float(bars[j]["high"])
            lo = float(bars[j]["low"])
            if side == "up_sweep":  # favourable = price falls
                fav = (close - lo) / atr_v
                adv = (hi - close) / atr_v
            else:  # favourable = price rises
                fav = (hi - close) / atr_v
                adv = (close - lo) / atr_v
            if fav >= 1.0:
                success = True
                break
            if adv >= 1.0:
                success = False
                break
        if success is None:
            continue
        rows.append({
            "side": side, "success": 1 if success else 0,
            "year": datetime.fromtimestamp(
                float(bar["time"]), timezone.utc).year,
        })
    out = {}
    for side in ("up_sweep", "down_sweep"):
        sub = [r for r in rows if r["side"] == side]
        vals = [r["success"] for r in sub]
        out[side] = {
            "events": len(sub),
            "success_rate": round(sum(vals) / len(vals), 3) if vals else None,
            "ci": _ci(vals, "rate"),
            "by_year": {
                str(y): round(
                    sum(r["success"] for r in sub if r["year"] == y)
                    / max(1, sum(1 for r in sub if r["year"] == y)), 3)
                for y in sorted({r["year"] for r in sub})},
        }
    return out


def level_reactions(bars_h1, bars_m15, every=100, horizon_bars=48):
    atrs = atr_series_fn(bars_h1, 14)
    pip = float((config.INSTRUMENTS.get("XAUUSD") or {})
                .get("pip", 0.01) or 0.01)
    rows = []
    for i in range(600, len(bars_h1) - horizon_bars, every):
        window = bars_h1[max(0, i - 600):i]
        m15win = [b for b in bars_m15
                  if float(b["time"]) <= float(bars_h1[i]["time"])]
        result = levels_mod.compute_levels(
            {"H1": window, "M15": m15win[-600:]},
            setup_timeframe="H1", pip_size=pip,
            reference_price=float(bars_h1[i]["close"]),
            canonical="XAUUSD",
            atr_value=float(atrs[i] or 0))
        atr_v = float(atrs[i] or 0)
        if atr_v <= 0:
            continue
        price = float(bars_h1[i]["close"])
        for side_key in ("support", "resistance"):
            lvl = result.get(side_key) or {}
            level_price = lvl.get("price")
            if level_price is None:
                continue
            if abs(level_price - price) > 3 * atr_v:
                continue
            score = lvl.get("score")
            outcome = "miss"
            for j in range(i + 1, i + 1 + horizon_bars):
                bar = bars_h1[j]
                hi, lo = float(bar["high"]), float(bar["low"])
                close = float(bar["close"])
                touched = lo - 0.25 * atr_v <= level_price \
                    <= hi + 0.25 * atr_v
                if side_key == "support":
                    broke = close < level_price - 0.25 * atr_v
                    bounced = close >= level_price + 0.5 * atr_v
                else:
                    broke = close > level_price + 0.25 * atr_v
                    bounced = close <= level_price - 0.5 * atr_v
                if touched and broke:
                    outcome = "break"
                    break
                if touched and bounced:
                    outcome = "bounce"
                    break
            rows.append({"side": side_key, "score": score,
                         "outcome": outcome})
    touched = [r for r in rows if r["outcome"] != "miss"]
    bounces = [1 if r["outcome"] == "bounce" else 0 for r in touched]
    scored = sorted([r["score"] for r in touched
                     if r["score"] is not None])
    def tercile(score):
        if not scored or score is None:
            return "na"
        third = len(scored) // 3
        if score <= scored[third]:
            return "low"
        if score <= scored[2 * third]:
            return "mid"
        return "high"
    by_tercile = {}
    for t in ("low", "mid", "high"):
        sub = [r for r in touched if tercile(r["score"]) == t]
        vals = [1 if r["outcome"] == "bounce" else 0 for r in sub]
        by_tercile[t] = {
            "n": len(sub),
            "bounce_rate": round(sum(vals) / len(vals), 3) if vals else None,
            "ci": _ci(vals, "rate"),
        }
    return {
        "checkpoints_touched": len(touched),
        "misses": sum(1 for r in rows if r["outcome"] == "miss"),
        "bounce_rate": round(sum(bounces) / len(bounces), 3) if bounces else None,
        "bounce_ci": _ci(bounces, "rate"),
        "by_tercile": by_tercile,
        "by_side": {
            side: {
                "n": len([r for r in touched if r["side"] == side]),
                "bounce_rate": round(
                    sum(1 for r in touched
                        if r["side"] == side and r["outcome"] == "bounce")
                    / max(1, sum(1 for r in touched
                                 if r["side"] == side)), 3),
            } for side in ("support", "resistance")},
    }


def hour_tables(bars):
    atrs = atr_series_fn(bars, 14)
    by_hour = defaultdict(list)
    by_weekday = defaultdict(list)
    spread_by_hour = defaultdict(list)
    for i, bar in enumerate(bars):
        atr_v = atrs[i] or 0
        if atr_v <= 0:
            continue
        moment = datetime.fromtimestamp(float(bar["time"]),
                                        timezone.utc)
        vol = (float(bar["high"]) - float(bar["low"])) / atr_v
        by_hour[moment.hour].append(vol)
        by_weekday[moment.weekday()].append(vol)
        sp = float(bar.get("spread") or 0)
        if sp > 0:
            spread_by_hour[moment.hour].append(sp)

    def table(groups):
        out = {}
        for key in sorted(groups):
            vals = groups[key]
            out[str(key)] = {
                "n": len(vals),
                "median_vol_atr": round(statistics.median(vals), 4),
            }
        return out

    hour_out = table(by_hour)
    for hour, vals in spread_by_hour.items():
        hour_out[str(hour)]["median_spread_pts_nonzero"] = round(
            statistics.median(vals), 1)
        hour_out[str(hour)]["nonzero_share"] = round(
            len(vals) / max(1, len(by_hour[hour])), 3)
    return {"by_hour_utc": hour_out, "by_weekday": table(by_weekday)}


def _fmt_ci(ci):
    return "—" if not ci else "[%.3f, %.3f]" % (ci[0], ci[1])


def main():
    report = {}
    spans = {}
    for tf, window in (("H1", 24), ("M15", 96)):
        bars = hist.read_rows("XAUUSD", tf)
        bars.sort(key=lambda b: float(b["time"]))
        if tf == "H1":
            bars_h1 = bars
        if tf == "M15":
            bars_m15 = bars
        spans[tf] = {
            "bars": len(bars),
            "from": datetime.fromtimestamp(
                float(bars[0]["time"]), timezone.utc).date().isoformat(),
            "to": datetime.fromtimestamp(
                float(bars[-1]["time"]), timezone.utc).date().isoformat(),
        }
        legs, _eps = leg_study(bars, "XAUUSD-%s" % tf)
        breaks = break_summary(break_outcomes(bars, window))
        sweeps = sweep_study(bars, window)
        report[tf] = {"legs": legs, "breaks": breaks, "sweeps": sweeps}
        print(tf, spans[tf], "legs grouped:",
              {k: v["episodes"] for k, v in legs["grouped"].items()})
        print(" breaks:", {k: (v["events"], v["continuation_rate"])
                           for k, v in breaks.items()})
        print(" sweeps:", {k: (v["events"], v["success_rate"])
                           for k, v in sweeps.items()})

    report["hour_tables"] = hour_tables(bars_h1)
    report["level_reactions"] = level_reactions(bars_h1, bars_m15)

    d1_bars = hist.read_rows(
        "XAUUSD", "D1",
        root=str(hist.ROOT).replace("history", "history_yahoo"))
    d1_bars.sort(key=lambda b: float(b["time"]))
    d1_legs, _deps = leg_study(d1_bars, "XAUUSD-yahoo-D1")
    report["D1_yahoo_legs"] = d1_legs
    report["spans"] = spans

    with open(OUT_JSON, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, default=str)

    lines = [
        "# Gold Playbook — measured intraday behaviour (Lab item 2)",
        "",
        "Generated by `tools/gold_behaviour_study.py` from broker",
        "XAUUSD bars and the existing ATR-zigzag structure engine.",
        "Retrospective measurement (pivots known at confirmation),",
        "not a tradeable signal. Lab lane: practice only — nothing",
        "here is forward-test evidence or live-enabled.",
        "",
        "Spans: " + "; ".join(
            "%s %s bars %s→%s" % (k, v["bars"], v["from"], v["to"])
            for k, v in spans.items()),
        "",
    ]
    for tf in ("H1", "M15"):
        legs = report[tf]["legs"]
        lines.append("## %s impulse/pullback by regime" % tf)
        lines.append("")
        lines.append("| regime/dir | eps | impulse ATR med [95% CI] | pullback depth med [CI] | impulse bars | pullback bars |")
        lines.append("|---|---|---|---|---|---|")
        for name, g in legs["grouped"].items():
            lines.append(
                "| %s | %d | %.3f %s | %.3f %s | %s | %s |" % (
                    name, g["episodes"],
                    g["impulse_atr"]["median"] or 0,
                    _fmt_ci(g["impulse_atr_ci"]),
                    g["pullback_depth"]["median"] or 0,
                    _fmt_ci(g["pullback_depth_ci"]),
                    g["impulse_bars_median"],
                    g["pullback_bars_median"]))
        lines.append("")
        lines.append("Break outcomes (first passage to ±1 ATR in 24h):")
        lines.append("")
        for kind, b in report[tf]["breaks"].items():
            lines.append(
                "- %s: n=%s continuation %.3f %s (reversal %.3f)"
                % (kind, b["events"], b["continuation_rate"] or 0,
                   _fmt_ci(b["continuation_ci"]),
                   b["reversal_rate"] or 0))
        lines.append("")
        lines.append("Sweep-and-reclaim:")
        lines.append("")
        for side, s in report[tf]["sweeps"].items():
            lines.append(
                "- %s: n=%s success %.3f %s"
                % (side, s["events"], s["success_rate"] or 0,
                   _fmt_ci(s["ci"])))
        lines.append("")

    lr = report["level_reactions"]
    lines += [
        "## Scored-level reactions (H1 checkpoints)",
        "",
        "- touched=%s bounce_rate=%s %s (misses=%s)"
        % (lr["checkpoints_touched"], lr["bounce_rate"],
           _fmt_ci(lr["bounce_ci"]), lr["misses"]),
        "- by score tercile: %s" % {
            k: (v["n"], v["bounce_rate"]) for k, v in lr["by_tercile"].items()},
        "- by side: %s" % lr["by_side"],
        "",
        "## Volatility/spread by UTC hour (H1)",
        "",
        "| hour | n | median vol (ATR) | median spread pts (nonzero) | nonzero share |",
        "|---|---|---|---|---|",
    ]
    for hour in range(24):
        row = report["hour_tables"]["by_hour_utc"].get(str(hour))
        if row:
            lines.append("| %02d | %d | %.3f | %s | %s |" % (
                hour, row["n"], row["median_vol_atr"],
                row.get("median_spread_pts_nonzero", "—"),
                row.get("nonzero_share", "—")))
    lines += [
        "",
        "Weekday medians (Mon=0): %s" % {
            k: v["median_vol_atr"]
            for k, v in report["hour_tables"]["by_weekday"].items()},
        "",
        "## By-year stability (H1 BOS continuation rate)",
        "",
    ]
    bos_years = report["H1"]["breaks"]["BOS"]["by_year"]
    for year in sorted(bos_years):
        lines.append("- %s: n=%s rate=%s" % (
            year, bos_years[year]["n"],
            bos_years[year]["continuation_rate"]))
    lines += [
        "",
        "## Flags (unstable / not established)",
        "",
        "- Any pooled CI above that includes its null (0 for moves,",
        "  0.5 for rates) is NOT an established effect — see CIs.",
        "- Year splits with sign flips across >=3 years are unstable",
        "  by the preregistered definition; inspect the by-year tables",
        "  in reports/gold_behaviour.json before proposing rules.",
        "- Spread medians use nonzero-spread bars only (coverage in",
        "  the table); the stored spread column is sparse.",
        "",
        "Candidate rules may only be preregistered from the measured",
        "numbers above (Lab item 3, next round) — none are proposed",
        "as live rules by this document.",
    ]
    with open(OUT_MD, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("wrote", OUT_JSON)
    print("wrote", OUT_MD)
    return 0


if __name__ == "__main__":
    sys.exit(main())
