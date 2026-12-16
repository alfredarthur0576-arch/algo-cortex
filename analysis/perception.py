"""
Entry-model perception (Stage 1, preregistered 2026-12-16 in
docs/ENTRY_MODEL_PLAN.md). Pure functions over CLOSED candles
only; display + logging + analysis. Nothing here gates a trade.

  * Equal highs/lows: >=2 confirmed swings within 0.10 x ATR14.
  * Session pools: prior-completed Asia/London/NY highs/lows
    (windows measured from our data; see plan sensitivity note).
  * FVG zones: 3-candle, size >= 0.25 x ATR14, invalid on close-
    through, expiry 96 bars (of the series passed in), untouched
    = unmitigated.
  * Displacement candles: body >= 1.0 x ATR14.
  * Period pools: PDH/PDL, PWH/PWL (broker-midnight-UTC day by
    default; "ny1700" boundary for the preregistered sensitivity).
  * Unified level score: TFweight x touches-factor x recency x
    (1 + overlap). TF weights D1 1.0 / H4 0.8 / H1 0.6 /
    M30 0.45 / M15 0.3 (cluster max); overlap +0.25 per extra
    type, capped +0.5.

Look-ahead safety: every function reads only the bars passed in,
and pools carry an `available_from` (the bar time at which the
level became knowable). Truncating the series at bar t yields
exactly the objects knowable at t (tested).
"""

import hashlib
from datetime import datetime, timezone

from analysis.structure import find_swings
from indicators import atr as _atr_series

TF_WEIGHTS = {"D1": 1.0, "H4": 0.8, "H1": 0.6, "M30": 0.45, "M15": 0.3}
EQUAL_TOL_ATR = 0.10
FVG_MIN_ATR = 0.25
FVG_EXPIRY_BARS = 96
DISPLACEMENT_ATR = 1.0
SESSION_WINDOWS = {          # name: (start_hour, end_hour) UTC, [start, end)
    "asia": (0, 7),
    "london": (7, 13),
    "newyork": (13, 19),
}
KILL_ZONE_HOURS = (12, 16)   # [12:00, 16:00) UTC


def occurrence_id(kind, bar_time, price):
    raw = "%s|%d|%d" % (kind, int(bar_time), int(round(float(price) * 1000)))
    return hashlib.sha1(raw.encode()).hexdigest()[:12]


def _atr_at(series, idx):
    if series is None or idx is None or idx < 0 or idx >= len(series):
        return None
    v = series[idx]
    return float(v) if v else None


def _last_atr(series):
    for v in reversed(series or []):
        if v:
            return float(v)
    return None


# ---- equal highs/lows ----------------------------------------------

def equal_pools(candles, atr_multiple=1.0, tol_atr=EQUAL_TOL_ATR):
    """Clusters of >=2 confirmed swings of the same kind within
    tol_atr x ATR14 (ATR at each pivot's confirmation bar)."""
    if not candles or len(candles) < 16:
        return []
    atrs = _atr_series(candles, 14)
    swings = find_swings(candles, atr_multiple=atr_multiple)
    out = []
    for kind in ("HIGH", "LOW"):
        pivots = sorted(swings["highs" if kind == "HIGH" else "lows"],
                        key=lambda p: p["confirmed_index"])
        clusters = []
        for p in pivots:
            a = _atr_at(atrs, p["confirmed_index"]) or _last_atr(atrs) or 0.0
            tol = tol_atr * a
            placed = False
            for cl in clusters:
                if abs(float(p["price"]) - cl["median"]) <= tol:
                    cl["members"].append(p)
                    prices = sorted(float(m["price"]) for m in cl["members"])
                    cl["median"] = prices[len(prices) // 2]
                    placed = True
                    break
            if not placed:
                clusters.append({"median": float(p["price"]),
                                 "members": [p]})
        for cl in clusters:
            if len(cl["members"]) < 2:
                continue
            members = cl["members"]
            out.append({
                "kind": kind,
                "price": round(cl["median"], 5),
                "touches": len(members),
                "first_index": members[0]["index"],
                "last_index": members[-1]["index"],
                "first_time": members[0]["time"],
                "last_time": members[-1]["time"],
                "available_from": members[-1]["confirmed_index"],
                "available_time": candles[members[-1]["confirmed_index"]]["time"]
                if members[-1]["confirmed_index"] < len(candles) else None,
                "types": ["equal"],
            })
    out.sort(key=lambda x: x["last_index"])
    return out


# ---- FVG zones -------------------------------------------------------

def fvg_zones(candles, min_atr=FVG_MIN_ATR, expiry_bars=FVG_EXPIRY_BARS):
    """3-candle FVGs with lifecycle. Bullish zone
    [high[i-1], low[i+1]] when low[i+1] > high[i-1] (mirror bearish).
    Invalidated by a CLOSE through the zone; expires after
    `expiry_bars` bars from formation (bar i+1). `first_touch_index`
    marks mitigation (any later range overlapping the zone)."""
    if not candles or len(candles) < 18:
        return []
    atrs = _atr_series(candles, 14)
    zones = []
    n = len(candles)
    for i in range(1, n - 1):
        a = _atr_at(atrs, i)
        if not a:
            continue
        hi_prev = float(candles[i - 1]["high"])
        lo_next = float(candles[i + 1]["low"])
        hi_next = float(candles[i + 1]["high"])
        lo_prev = float(candles[i - 1]["low"])
        bull_size = lo_next - hi_prev
        bear_size = lo_prev - hi_next
        formed = i + 1
        for direction, size, bottom, top in (
                ("BULLISH", bull_size, hi_prev, lo_next),
                ("BEARISH", bear_size, hi_next, lo_prev)):
            if size < min_atr * a or size <= 0:
                continue
            invalid_at = None
            first_touch = None
            for j in range(formed + 1, n):
                if j >= formed + expiry_bars:
                    break
                bj = candles[j]
                if first_touch is None and float(bj["low"]) <= top \
                        and float(bj["high"]) >= bottom:
                    first_touch = j
                close_j = float(bj["close"])
                if direction == "BULLISH" and close_j < bottom:
                    invalid_at = j
                    break
                if direction == "BEARISH" and close_j > top:
                    invalid_at = j
                    break
            expiry_index = formed + expiry_bars
            zones.append({
                "direction": direction,
                "top": round(top, 5), "bottom": round(bottom, 5),
                "size": round(size, 5),
                "atr_at_formation": round(a, 5),
                "formed_index": formed,
                "formed_time": candles[formed]["time"],
                "expiry_index": expiry_index,
                "invalidated_index": invalid_at,
                "first_touch_index": first_touch,
                "mitigated": first_touch is not None,
                "occurrence_id": occurrence_id(
                    "fvg_" + direction.lower(),
                    candles[formed]["time"], (top + bottom) / 2.0),
            })
    zones.sort(key=lambda z: z["formed_index"])
    return zones


def fvg_active_at(zones, idx):
    """Zones formed by idx, not yet invalidated/expired at idx."""
    return [z for z in zones
            if z["formed_index"] <= idx
            and (z["invalidated_index"] is None
                 or idx < z["invalidated_index"])
            and idx < z["expiry_index"]]


def fvg_unmitigated_at(zones, idx):
    """Active zones with no touch at or before idx (strict)."""
    return [z for z in fvg_active_at(zones, idx)
            if z["first_touch_index"] is None
            or z["first_touch_index"] > idx]


# ---- displacement ----------------------------------------------------

def displacement_bars(candles, mult=DISPLACEMENT_ATR):
    if not candles or len(candles) < 16:
        return []
    atrs = _atr_series(candles, 14)
    out = []
    for i, b in enumerate(candles):
        a = _atr_at(atrs, i)
        if not a:
            continue
        body = float(b["close"]) - float(b["open"])
        if abs(body) >= mult * a:
            out.append({
                "index": i, "time": b["time"],
                "direction": "BULLISH" if body > 0 else "BEARISH",
                "body": round(body, 5),
                "body_multiple": round(abs(body) / a, 3),
                "atr": round(a, 5),
                "occurrence_id": occurrence_id(
                    "disp", b["time"], float(b["close"])),
            })
    return out


# ---- session + period pools ------------------------------------------

def _day_key(ts, boundary="utc"):
    dt = datetime.fromtimestamp(int(ts), timezone.utc)
    if boundary == "ny1700":
        # NY-close day: 17:00Z..17:00Z belongs to the date of its start
        if dt.hour >= 17:
            return dt.date().isoformat()
        from datetime import timedelta

        return (dt.date() - timedelta(days=1)).isoformat()
    return dt.date().isoformat()


def _in_window(ts, day, start_h, end_h):
    dt = datetime.fromtimestamp(int(ts), timezone.utc)
    return dt.date().isoformat() == day and start_h <= dt.hour < end_h


def _window_epoch(day_iso, hour):
    dt = datetime.fromisoformat(day_iso + "T00:00:00+00:00")
    return int(dt.timestamp()) + hour * 3600


def session_instances(candles, span_seconds=900):
    """Every session window instance present in the series, with
    availability (window end) and H/L. Newest last."""
    if not candles:
        return []
    by_day = {}
    for b in candles:
        by_day.setdefault(_day_key(b["time"]), []).append(b)
    out = []
    for day in sorted(by_day):
        bars = by_day[day]
        for name, (sh, eh) in SESSION_WINDOWS.items():
            wb = [b for b in bars if _in_window(b["time"], day, sh, eh)]
            if not wb:
                continue
            out.append({
                "session": name, "day": day,
                "window_start": _window_epoch(day, sh),
                "window_end": _window_epoch(day, eh),
                "high": max(float(b["high"]) for b in wb),
                "low": min(float(b["low"]) for b in wb),
                "available_from": _window_epoch(day, eh),
            })
    return out


def prior_session_pools(candles, span_seconds=900):
    """Latest COMPLETED instance per session (knowable pools)."""
    if not candles:
        return []
    last_t = int(candles[-1]["time"]) + int(span_seconds or 0)
    latest = {}
    for inst in session_instances(candles, span_seconds):
        if inst["window_end"] <= last_t:
            latest[inst["session"]] = inst
    out = []
    for name, inst in latest.items():
        for kind, price in (("HIGH", inst["high"]), ("LOW", inst["low"])):
            out.append({
                "kind": kind, "session": name, "price": round(price, 5),
                "touches": 1,
                "first_time": inst["window_start"],
                "last_time": inst["window_end"],
                "available_from": inst["window_end"],
                "types": ["session"],
            })
    return out


def period_instances(candles, span_seconds=900, boundary="utc"):
    """Prior-day and prior-week H/L instances with availability.
    Day = _day_key under `boundary`; week = ISO week of day keys."""
    if not candles:
        return []
    by_day = {}
    for b in candles:
        by_day.setdefault(_day_key(b["time"], boundary), []).append(b)
    days = sorted(by_day)
    out = []
    for idx, day in enumerate(days):
        bars = by_day[day]
        avail = _window_epoch(day, 0) + 86400 if boundary == "utc" \
            else _window_epoch(day, 17) + 86400
        out.append({
            "day": day,
            "high": max(float(b["high"]) for b in bars),
            "low": min(float(b["low"]) for b in bars),
            "available_from": avail,
            "is_prior_to_last": idx < len(days) - 1,
        })
    return out


def prior_period_pools(candles, span_seconds=900, boundary="utc"):
    """Latest completed prior day + prior ISO week H/L pools."""
    if not candles:
        return []
    last_t = int(candles[-1]["time"]) + int(span_seconds or 0)
    insts = [x for x in period_instances(candles, span_seconds, boundary)
             if x["available_from"] <= last_t]
    if not insts:
        return []
    out = []
    last_day = insts[-1]
    for kind, price in (("HIGH", last_day["high"]),
                        ("LOW", last_day["low"])):
        out.append({
            "kind": kind, "session": "prev_day", "price": round(price, 5),
            "touches": 1,
            "first_time": _window_epoch(last_day["day"], 0),
            "last_time": last_day["available_from"],
            "available_from": last_day["available_from"],
            "types": ["period"],
        })
    # Prior ISO week = the 7 day-keys before the latest day's week start
    last_date = datetime.fromisoformat(last_day["day"] + "T00:00:00+00:00").date()
    monday = last_date.fromordinal(last_date.toordinal() - last_date.weekday())
    week_days = [x for x in insts
                 if monday.fromordinal(monday.toordinal() - 7)
                 <= datetime.fromisoformat(x["day"] + "T00:00:00+00:00").date()
                 < monday]
    if week_days:
        hi = max(x["high"] for x in week_days)
        lo = min(x["low"] for x in week_days)
        avail = max(x["available_from"] for x in week_days)
        for kind, price in (("HIGH", hi), ("LOW", lo)):
            out.append({
                "kind": kind, "session": "prev_week",
                "price": round(price, 5), "touches": 1,
                "first_time": _window_epoch(week_days[0]["day"], 0),
                "last_time": avail, "available_from": avail,
                "types": ["period"],
            })
    return out


def is_kill_zone(ts):
    h = datetime.fromtimestamp(int(ts), timezone.utc).hour
    return KILL_ZONE_HOURS[0] <= h < KILL_ZONE_HOURS[1]


def sweep_side(bar, level):
    """Trade-through + close back inside on one bar."""
    lo = float(bar["low"]); hi = float(bar["high"]); cl = float(bar["close"])
    if lo < level <= cl:
        return "BUY"
    if hi > level >= cl:
        return "SELL"
    return None


# ---- unified scoring + selection --------------------------------------

def score_level(level, tf_weight, reference_time):
    """TFweight x touches-factor x recency x (1 + overlap)."""
    touches = int(level.get("touches") or 1)
    touches_factor = 0.4 + 0.6 * min(touches, 5) / 5.0
    last_touch = level.get("last_time")
    if last_touch is not None and reference_time is not None:
        age_days = max((float(reference_time) - float(last_touch)) / 86400.0, 0.0)
        recency = 1.0 / (1.0 + age_days / 30.0)
    else:
        recency = 1.0
    n_types = len(set(level.get("types") or ["swing"]))
    overlap = min(0.5, 0.25 * max(0, n_types - 1))
    return round(tf_weight * touches_factor * recency * (1.0 + overlap), 4)


def nearest_levels(scored, price, n_above=3, n_below=3):
    above = sorted([l for l in scored if float(l["price"]) > price],
                   key=lambda l: float(l["price"]))[:n_above]
    below = sorted([l for l in scored if float(l["price"]) < price],
                   key=lambda l: -float(l["price"]))[:n_below]
    return {"above": above, "below": below}


def perception_snapshot(candles_by_tf, chart_tf="M15", span_seconds=900,
                        boundary="utc"):
    """Display set for one instrument: scored unified levels
    (period/session/equal/swing clusters), PDH/PDL always,
    FVG zones (still valid at series end), displacement (recent).
    Uses ONLY the bars passed in (closed series from callers)."""
    candles_by_tf = candles_by_tf or {}
    base = candles_by_tf.get(chart_tf) or []
    if not base:
        return {"available": False}
    ref_time = int(base[-1]["time"]) + int(span_seconds or 0)
    price = float(base[-1]["close"])
    levels = []

    def add(items, weight, default_types):
        for it in items or []:
            levels.append({
                "price": float(it["price"]),
                "kind": it.get("kind"),
                "session": it.get("session"),
                "touches": int(it.get("touches") or 1),
                "last_time": it.get("last_time"),
                "types": list(it.get("types") or default_types),
                "tf_weight": weight,
            })

    daily = candles_by_tf.get("D1") or base
    add(prior_period_pools(daily, 86400, boundary), TF_WEIGHTS["D1"],
        ["period"])
    add(prior_session_pools(base, span_seconds),
        TF_WEIGHTS.get(chart_tf, 0.3), ["session"])
    add(equal_pools(base), TF_WEIGHTS.get(chart_tf, 0.3), ["equal"])

    # Swing clusters via the house level engine on this timeframe.
    try:
        from analysis import levels as _levels_mod

        comp = _levels_mod.compute_levels(
            candles_by_tf, chart_tf, pip_size=0.10,
            reference_price=price, canonical="XAUUSD",
            atr_value=_last_atr(_atr_series(base, 14)))
        for cl in comp.get("all_levels") or []:
            src = str(cl.get("source") or "")
            types = ["swing"]
            if src.startswith("prev_"):
                types.append("period")
            if src.startswith("round"):
                types.append("round")
            levels.append({
                "price": float(cl["price"]), "kind": cl.get("type"),
                "session": src or None,
                "touches": int(cl.get("touches") or 1),
                "last_time": cl.get("last_touch_time"),
                "types": types,
                "tf_weight": float(cl.get("weight") or 0.3),
            })
    except Exception:
        pass

    for lv in levels:
        lv["score"] = score_level(lv, lv.pop("tf_weight"), ref_time)

    pd_pool = [l for l in levels if l.get("session") == "prev_day"]
    pdh = next((l for l in pd_pool if l.get("kind") == "HIGH"), None)
    pdl = next((l for l in pd_pool if l.get("kind") == "LOW"), None)

    zones = [z for z in fvg_zones(base)
             if z["invalidated_index"] is None
             and len(base) < z["expiry_index"]]
    zones.sort(key=lambda z: min(abs(z["top"] - price),
                                 abs(z["bottom"] - price)))
    disps = displacement_bars(base)[-10:]

    return {
        "available": True,
        "price": price,
        "reference_time": ref_time,
        "pdh": pdh, "pdl": pdl,
        "nearest": nearest_levels(levels, price),
        "levels": levels,
        "fvgs": zones[:6],
        "displacement_recent": disps,
        "kill_zone_now": is_kill_zone(ref_time),
        "boundary": boundary,
    }
