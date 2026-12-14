"""
Trade review recorder (Intraday Lab item 4, additive).

For every bot/manual/lab trade: context at entry (multi-TF
trend, nearest level, pattern, grade, spread, session),
MAE/MFE in R and ATR from the bar path between entry and
exit, exit reason and net, post-exit drift at 1h/4h/24h,
and deterministic entry/exit quality verdict tags.

Recording only: every public function swallows its own
errors, and callers wrap hooks defensively. Nothing here
feeds decisions, sizing or exits. Lab trades are tagged
`gold_intraday_lab` (practice, never forward-test evidence);
manual-path trades are tagged `manual_plumbing`.
"""

import bisect
import json
import os
import threading
import time

import config

_lock = threading.Lock()


def _path():
    configured = getattr(config, "TRADE_REVIEW_FILE", "")
    if configured:
        return configured
    root = getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")
    return os.path.join(str(root), "trade_reviews.json")


def _load():
    try:
        with open(_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save(rows):
    try:
        path = _path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, indent=1, default=str)
        os.replace(tmp, path)
    except Exception:
        pass


def session_label(ts):
    hour = time.gmtime(float(ts)).tm_hour
    if 8 <= hour < 13:
        return "london"
    if 13 <= hour < 17:
        return "overlap"
    if 17 <= hour < 22:
        return "new_york"
    if 0 <= hour < 8:
        return "asia"
    return "off_hours"


def context_from(signal, analysis=None):
    """Entry context from a signal dict (+ analysis when present)."""
    signal = signal or {}
    analysis = analysis or {}
    quote = analysis.get("quote") or {}
    view = analysis.get("view") or {}
    entry = signal.get("entry") or quote.get("mid") or quote.get("close")
    atr_value = signal.get("atr")
    nearest = None
    candidates = []
    for side in ("support", "resistance"):
        lvl = ((analysis.get("key_levels") or {}).get(side) or {})
        price = lvl.get("price")
        if price is not None:
            candidates.append((side, lvl))
        sig_price = signal.get(side)
        if sig_price is not None and not lvl:
            candidates.append((side, {"price": sig_price}))
    if candidates and entry:
        side, lvl = min(candidates,
                         key=lambda kv: abs(float(kv[1]["price"])
                                            - float(entry)))
        dist = abs(float(lvl["price"]) - float(entry))
        nearest = {
            "side": side, "price": float(lvl["price"]),
            "distance_atr": (round(dist / float(atr_value), 3)
                             if atr_value else None),
            "score": lvl.get("score"),
        }
    multi = {}
    for tf, entry_tf in (analysis.get("structure_multi") or {}).items():
        if isinstance(entry_tf, dict):
            multi[tf] = entry_tf.get("trend")
    patterns = signal.get("patterns") or []
    return {
        "entry_kind": signal.get("entry_kind")
        or ("fallback" if signal.get("fallback") else "standard"),
        "fallback": (
            {
                "htf_trends": signal.get("htf_trends"),
                "regime200": signal.get("regime200"),
                "fallback_info": signal.get("fallback_info"),
            } if signal.get("fallback") else None),
        "mtf_trend": multi,
        "nearest_level": nearest,
        "pattern": patterns[0] if patterns else None,
        "grade": view.get("grade"),
        "bias": signal.get("bias") or view.get("bias"),
        "spread_points": quote.get("spread_points"),
        "regime": (signal.get("analysis_regime")
                   or ((signal.get("regime") or {}).get("regime")
                       if isinstance(signal.get("regime"), dict)
                       else signal.get("regime"))),
    }


def _key(source, ticket):
    return "%s:%s" % (source, ticket)


def capture_entry(source, ticket, symbol, direction, lots,
                  entry_price, stop, target, context, tag,
                  ts=None):
    """Upsert an open review row. Never raises."""
    try:
        if ticket is None:
            return None
        with _lock:
            rows = _load()
            key = _key(source, ticket)
            for row in rows:
                if row.get("key") == key:
                    return row
            row = {
                "key": key, "source": str(source),
                "tag": str(tag or ""), "ticket": ticket,
                "symbol": str(symbol or "").upper(),
                "direction": str(direction or "").upper(),
                "lots": lots, "entry_price": entry_price,
                "entry_time": time.time() if ts is None else float(ts),
                "stop": stop, "target": target,
                "context": context or {},
                "session": session_label(
                    time.time() if ts is None else float(ts)),
                "status": "open",
            }
            rows.append(row)
            _save(rows)
            return row
    except Exception:
        return None


def _bars_for(symbol):
    try:
        from data import history as hist

        for tf in ("M15", "H1"):
            bars = hist.read_rows(str(symbol).upper(), tf)
            if bars:
                return bars, tf
    except Exception:
        pass
    return [], None


def _excursions(row, bars):
    """(mae_r, mfe_r, mae_atr, mfe_atr) from bars in [entry, exit]."""
    entry = float(row.get("entry_price") or 0)
    stop = row.get("stop")
    entry_time = float(row.get("entry_time") or 0)
    exit_time = float((row.get("exit") or {}).get("time") or 0)
    if entry <= 0 or not bars:
        return None, None, None, None
    # Overlap window, not just bar-open-inside: a trade that opens
    # and closes inside one M15 bar (e.g. a BE stop hit seconds
    # after entry) otherwise gets no excursion at all. Bars here
    # are M15-primary (see _bars_for); the containing bar's full
    # range is the honest bound for a sub-bar round trip.
    in_window = [b for b in bars
                 if float(b["time"]) + 900 >= entry_time
                 and float(b["time"]) <= exit_time]
    if not in_window:
        return None, None, None, None
    buy = str(row.get("direction") or "").upper() == "BUY"
    if buy:
        fav = max(float(b["high"]) for b in in_window) - entry
        adv = entry - min(float(b["low"]) for b in in_window)
    else:
        fav = entry - min(float(b["low"]) for b in in_window)
        adv = max(float(b["high"]) for b in in_window) - entry
    risk_dist = abs(entry - float(stop)) if stop else 0.0
    from indicators import atr as atr_fn

    atrs = atr_fn(bars, 14)
    idx = bisect.bisect_right(
        [float(b["time"]) for b in bars], entry_time) - 1
    atr_v = float(atrs[idx]) if 0 <= idx < len(atrs) and atrs[idx] else 0.0
    return (
        round(-adv / risk_dist, 3) if risk_dist > 0 else None,
        round(fav / risk_dist, 3) if risk_dist > 0 else None,
        round(-adv / atr_v, 3) if atr_v > 0 else None,
        round(fav / atr_v, 3) if atr_v > 0 else None,
    )


def _verdicts(row, r_value):
    mae_r, mfe_r = row.get("mae_r"), row.get("mfe_r")
    if mae_r is None or mfe_r is None:
        entry_q = "unknown"
    elif mfe_r < 0.5:
        entry_q = "failed_entry"
    elif mae_r >= -0.5:
        entry_q = "clean"
    else:
        entry_q = "rough_start"
    if r_value is None:
        exit_q = "unknown"
    elif r_value >= 2.0:
        exit_q = "full"
    elif r_value > 0:
        exit_q = "partial"
    else:
        exit_q = "loss"
    return {"entry_quality": entry_q, "exit_quality": exit_q}


def capture_exit(source, ticket, symbol, exit_price, exit_time,
                 reason, net=None, r=None, bars=None):
    """Close a review row (creating a minimal one if the entry
    was never captured). Never raises."""
    try:
        if ticket is None:
            return None
        if bars is None:
            bars, _tf = _bars_for(symbol)
        with _lock:
            rows = _load()
            key = _key(source, ticket)
            row = next((x for x in rows if x.get("key") == key), None)
            if row is None:
                row = {"key": key, "source": str(source), "tag": "",
                       "ticket": ticket,
                       "symbol": str(symbol or "").upper(),
                       "direction": "", "entry_price": None,
                       "entry_time": float(exit_time or 0),
                       "stop": None, "target": None, "context": {},
                       "session": session_label(exit_time or 0)}
                rows.append(row)
            row["status"] = "closed"
            row["exit"] = {
                "price": exit_price, "time": float(exit_time or 0),
                "reason": str(reason or ""), "net": net, "r": r}
            mae_r, mfe_r, mae_atr, mfe_atr = _excursions(row, bars)
            row["mae_r"], row["mfe_r"] = mae_r, mfe_r
            row["mae_atr"], row["mfe_atr"] = mae_atr, mfe_atr
            computed_r = r
            if computed_r is None and net is not None \
                    and row.get("stop") and row.get("entry_price"):
                risk_usd = (abs(float(row["entry_price"])
                                - float(row["stop"]))
                            * float(row.get("lots") or 0.01)
                            * (100.0 if "XAU" in str(symbol).upper()
                               else 1.0))
                if risk_usd > 0:
                    computed_r = float(net) / risk_usd
                    row["exit"]["r"] = round(computed_r, 3)
            row["verdict"] = _verdicts(row, computed_r)
            _save(rows)
            return row
    except Exception:
        return None


def fill_post_exit(rows, bars_by_symbol):
    """Add 1h/4h/24h post-exit drift (directional) to copies."""
    out = []
    for row in rows or []:
        item = dict(row)
        if item.get("status") != "closed":
            out.append(item)
            continue
        bars = (bars_by_symbol or {}).get(
            str(item.get("symbol") or "").upper()) or []
        exit_info = item.get("exit") or {}
        exit_time = float(exit_info.get("time") or 0)
        exit_price = exit_info.get("price")
        horizons = dict(item.get("post_exit") or {})
        if bars and exit_time and exit_price:
            times = [float(b["time"]) for b in bars]
            sign = 1.0 if str(item.get("direction") or "") == "BUY" \
                else -1.0
            for label, secs in (("1h", 3600), ("4h", 14400),
                                ("24h", 86400)):
                if label in horizons:
                    continue
                idx = bisect.bisect_left(times, exit_time + secs)
                if idx >= len(bars):
                    continue
                close = float(bars[idx]["close"])
                horizons[label] = {
                    "move_pct": round(
                        (close / float(exit_price) - 1) * 100, 3),
                    "directional_pct": round(
                        sign * (close / float(exit_price) - 1) * 100, 3),
                }
        item["post_exit"] = horizons
        out.append(item)
    return out


def aggregate(rows):
    """Weekly-style aggregate per (source, tag, symbol, grade)."""
    groups = {}
    for row in rows or []:
        if row.get("status") != "closed":
            continue
        grade = (row.get("context") or {}).get("grade") or "na"
        key = (row.get("source"), row.get("tag"),
               row.get("symbol"), grade)
        g = groups.setdefault(key, {
            "trades": 0, "mae_r": [], "mfe_r": [], "mae_atr": [],
            "r": [], "entry_quality": {}, "exit_quality": {},
            "post_24h_directional_pct": [],
        })
        g["trades"] += 1
        for field in ("mae_r", "mfe_r", "mae_atr"):
            if row.get(field) is not None:
                g[field].append(float(row[field]))
        r_value = (row.get("exit") or {}).get("r")
        if r_value is not None:
            g["r"].append(float(r_value))
        verdict = row.get("verdict") or {}
        for kind in ("entry_quality", "exit_quality"):
            label = verdict.get(kind) or "unknown"
            g[kind][label] = g[kind].get(label, 0) + 1
        drift = ((row.get("post_exit") or {}).get("24h") or {}) \
            .get("directional_pct")
        if drift is not None:
            g["post_24h_directional_pct"].append(float(drift))

    def mean(vals):
        return round(sum(vals) / len(vals), 4) if vals else None

    out = {}
    for key, g in groups.items():
        out[str(key)] = {
            "trades": g["trades"],
            "avg_mae_r": mean(g["mae_r"]), "avg_mfe_r": mean(g["mfe_r"]),
            "avg_mae_atr": mean(g["mae_atr"]),
            "avg_r": mean(g["r"]),
            "entry_quality": g["entry_quality"],
            "exit_quality": g["exit_quality"],
            "avg_post_exit_24h_directional_pct": mean(
                g["post_24h_directional_pct"]),
        }
    return out


def suggested_stops(rows, min_n=20):
    """
    PROPOSALS ONLY: per setup group, p80 adverse MAE depth in
    ATR as a data-driven stop suggestion. Never applied.
    """
    groups = {}
    for row in rows or []:
        if row.get("status") != "closed" or row.get("mae_atr") is None:
            continue
        grade = (row.get("context") or {}).get("grade") or "na"
        key = (row.get("source"), row.get("tag"),
               row.get("symbol"), grade)
        groups.setdefault(key, []).append(abs(float(row["mae_atr"])))
    proposals = []
    for key, depths in groups.items():
        if len(depths) < min_n:
            continue
        depths.sort()
        p80 = depths[min(len(depths) - 1, int(0.8 * len(depths)))]
        proposals.append({
            "group": str(key), "n": len(depths),
            "p80_mae_atr": round(p80, 3),
            "suggested_stop_atr": round(p80, 2),
            "note": "PROPOSAL ONLY (p80 adverse excursion); "
                    "preregister before any use.",
        })
    return proposals


def read_rows():
    return _load()
