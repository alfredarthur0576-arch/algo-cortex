"""Uptime computation from the outage incident log.

Kinds recorded separately:
  mig_scanner  - MiG scanner process/thread unhealthy
  mt5_sync     - MT5 terminal unreachable / RED sync
  route        - route not armed while expected (derived in
                 monitor cycles; absent today, kept for API)
  internet_or_healthchecks - heartbeat delivery failed

Incidents are paired start/end rows. An unclosed incident
counts as down until `now`. Per-day percentages overlap the
UTC day window; overlapping incidents are unioned so double
counting cannot occur.
"""

import datetime

DAY_SECONDS = 86400.0


def _day_window(day_iso):
    day = datetime.date.fromisoformat(str(day_iso)[:10])
    start = datetime.datetime(day.year, day.month, day.day,
                              tzinfo=datetime.timezone.utc).timestamp()
    return start, start + DAY_SECONDS


def _union_seconds(intervals, lo, hi):
    clipped = []
    for a, b in intervals:
        a2, b2 = max(a, lo), min(b, hi)
        if b2 > a2:
            clipped.append((a2, b2))
    clipped.sort()
    total = 0.0
    cur_a = cur_b = None
    for a, b in clipped:
        if cur_a is None:
            cur_a, cur_b = a, b
        elif a <= cur_b:
            cur_b = max(cur_b, b)
        else:
            total += cur_b - cur_a
            cur_a, cur_b = a, b
    if cur_a is not None:
        total += cur_b - cur_a
    return total


def incidents_by_kind(rows, now=None):
    import time as _time

    now = _time.time() if now is None else float(now)
    open_starts = {}
    by_kind = {}
    for row in rows or []:
        kind = str(row.get("kind") or "?")
        ts = float(row.get("ts") or 0)
        if row.get("event") == "start":
            open_starts.setdefault(kind, []).append(ts)
        elif row.get("event") == "end":
            starts = open_starts.get(kind) or []
            start = starts.pop(0) if starts else ts - float(
                row.get("duration_s") or 0)
            by_kind.setdefault(kind, []).append((start, ts))
    for kind, starts in open_starts.items():
        for start in starts:
            by_kind.setdefault(kind, []).append((start, now))
    return by_kind


def uptime_for_day(rows, day_iso, now=None):
    import time as _time

    now = _time.time() if now is None else float(now)
    lo, hi = _day_window(day_iso)
    hi = min(hi, now) if now > lo else hi
    total = max(0.0, hi - lo)
    by_kind = incidents_by_kind(rows, now=now)
    out = {"date": str(day_iso)[:10], "window_seconds": round(total, 1)}
    kinds = ["mig_scanner", "mt5_sync", "route",
             "internet_or_healthchecks"]
    all_intervals = []
    for kind in kinds:
        down = _union_seconds(by_kind.get(kind) or [], lo, hi)
        out[kind] = {
            "down_seconds": round(down, 1),
            "uptime_pct": (round((1.0 - down / total) * 100.0, 2)
                           if total > 0 else None),
            "incidents": len(by_kind.get(kind) or []),
        }
        all_intervals.extend(by_kind.get(kind) or [])
    any_down = _union_seconds(all_intervals, lo, hi)
    out["any_down_seconds"] = round(any_down, 1)
    out["any_uptime_pct"] = (round((1.0 - any_down / total) * 100.0, 2)
                             if total > 0 else None)
    return out


def uptime_report(rows, days=7, now=None, today=None):
    import time as _time

    now = _time.time() if now is None else float(now)
    if today is None:
        today = datetime.datetime.fromtimestamp(
            now, datetime.timezone.utc).date()
    out = []
    for offset in range(int(days) - 1, -1, -1):
        day = today - datetime.timedelta(days=offset)
        out.append(uptime_for_day(rows, day.isoformat(), now=now))
    return out
