"""Persistent per-H1 practice decision log (availability audit).

One append-only JSONL row per finalised H1 decision, plus
explicit missed-decision rows when the lane never evaluates.
Best-effort: logging must never disturb trading.
"""

import json
import os
import threading
import time

import config

_lock = threading.Lock()


def log_path():
    configured = getattr(config, "PRACTICE_DECISION_LOG_FILE", "")
    root = getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")
    name = str(configured or "practice_decisions.jsonl")
    if os.path.isabs(name):
        return name
    return os.path.join(str(root), name)


def append_decision(row):
    try:
        record = dict(row or {})
        record.setdefault("ts", time.time())
        with _lock:
            path = log_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, default=str) + "\n")
        return True
    except Exception:
        return False


PLANNED_PAUSE = {
    "date": "2026-12-16",
    # Epochs corrected 2026-12-16 (housekeeping): 04:10Z/10:00Z are
    # 1797394200/1797415200; the previously staged values were
    # 01:30Z/07:20Z.
    "start_ts": 1797394200.0,   # 2026-12-16 04:10 UTC
    "end_ts": 1797415200.0,     # 2026-12-16 10:00 UTC
    "label": "planned internet pause (owner data bundle off)",
}


def is_planned_pause(ts):
    try:
        return PLANNED_PAUSE["start_ts"] <= float(ts) < PLANNED_PAUSE["end_ts"]
    except Exception:
        return False


def coverage_today(now=None, rows=None):
    """Decisions covered today vs expected H1 closes (UTC)."""
    now = time.time() if now is None else float(now)
    day_start = now - (now % 86400)
    expected = []
    close_ts = day_start + 3600
    while close_ts <= now:
        expected.append(int(close_ts))
        close_ts += 3600
    rows = read_decisions(limit=2000) if rows is None else rows
    by_bar = {}
    superseded = []
    for row in rows:
        bar = row.get("bar_time")
        if bar is None:
            continue
        try:
            bar = int(bar)
        except Exception:
            continue
        if day_start <= bar < day_start + 86400:
            existing = by_bar.get(bar)
            # Dedupe (2026-12-16 housekeeping): an "opened" row
            # wins over a "missed" row for the same bar; the loser
            # is reported superseded, never double-counted. (The
            # 2026-12-16 04:00 close carried both.)
            if existing is not None and (
                    str(existing.get("decision")) == "opened"
                    and str(row.get("decision")) == "missed"):
                superseded.append({
                    "bar_time": bar,
                    "decision": row.get("decision"),
                    "stage": row.get("stage"),
                    "ts": row.get("ts"),
                    "superseded_by": "opened",
                })
                continue
            if existing is not None and (
                    str(existing.get("decision")) == "missed"
                    and str(row.get("decision")) == "opened"):
                superseded.append({
                    "bar_time": bar,
                    "decision": existing.get("decision"),
                    "stage": existing.get("stage"),
                    "ts": existing.get("ts"),
                    "superseded_by": "opened",
                })
            by_bar[bar] = row
    covered = []
    missed = []
    planned = []
    for close_ts in expected:
        bar_time = close_ts - 3600
        row = by_bar.get(bar_time)
        if is_planned_pause(bar_time):
            planned.append({
                "close": close_ts,
                "reason": PLANNED_PAUSE["label"],
            })
            continue
        if row is not None:
            covered.append({
                "close": close_ts, "decision": row.get("decision"),
                "reason": str(row.get("reason") or "")[:300],
            })
        else:
            # No finalised row: classify from outage evidence is
            # the caller's job; here it is simply uncovered.
            missed.append({
                "close": close_ts,
                "reason": "no recorded H1 decision (see outage/log)",
            })
    return {
        "date": time.strftime("%Y-%m-%d", time.gmtime(day_start)),
        "expected": len(expected) - len(planned),
        "expected_total": len(expected),
        "planned_pause": planned,
        "covered": len(covered),
        "missed": missed,
        "decisions": covered,
        "superseded": superseded,
    }


def find_duplicates(rows=None):
    """Duplicate (signal_id, ticket) records in the log."""
    rows = read_decisions(limit=5000) if rows is None else rows
    seen = {}
    dups = []
    for row in rows:
        key = (row.get("signal_id"), row.get("ticket"),
               row.get("bar_time"))
        if key[0] is None and key[1] is None:
            continue
        if key in seen:
            dups.append({"key": list(key), "first_ts": seen[key],
                         "dup_ts": row.get("ts")})
        else:
            seen[key] = row.get("ts")
    return dups


def read_decisions(limit=500):
    rows = []
    try:
        with open(log_path(), encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        rows.append(json.loads(line))
                    except Exception:
                        pass
    except OSError:
        return []
    return rows[-int(limit):] if limit else rows
