"""
Signal feed - append-only store and hit-rate statistics
======================================================

Two files, both JSONL and both append-only:

    logs/signal_feed.jsonl           one line per detected event
    logs/signal_feed_outcomes.jsonl  one line per measured horizon

A follow-through measurement arrives after the event, so it cannot be
written back into the event's line. The outcomes file is keyed by
(event_id, horizon) and merged at read time. That keeps the design
honest: nothing is ever rewritten in place.

Statistics deliberately exclude events whose horizon has not been
measured yet. A hit rate computed over "events we have not checked"
would be a number that moves for no market reason.
"""

import json
import threading
from pathlib import Path

import config
from signalfeed.detector import PATTERNS


HORIZONS = (4, 8, 16)
TIMEFRAMES = ("M5", "M15", "H1", "H4")
TIERS = ("Strong", "Watch", "Info")

_LOCK = threading.RLock()
_EVENTS_PATH = None
_OUTCOMES_PATH = None


def events_path():
    global _EVENTS_PATH

    if _EVENTS_PATH is None:
        _EVENTS_PATH = Path(config.LOG_DIR) / "signal_feed.jsonl"

    return _EVENTS_PATH


def outcomes_path():
    global _OUTCOMES_PATH

    if _OUTCOMES_PATH is None:
        _OUTCOMES_PATH = Path(config.LOG_DIR) / "signal_feed_outcomes.jsonl"

    return _OUTCOMES_PATH


def set_paths(events=None, outcomes=None):
    """
    Redirect both logs. Used by tests so a run cannot touch the live
    record, and by a profile that keeps its logs somewhere else.
    """
    global _EVENTS_PATH, _OUTCOMES_PATH

    _EVENTS_PATH = Path(events) if events else None
    _OUTCOMES_PATH = Path(outcomes) if outcomes else None


def _append(path, record):
    """Append one JSON line. Never raises: a log failure is not fatal."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)

        with _LOCK:
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(
                    json.dumps(record, default=str, allow_nan=False) + "\n"
                )

        return True

    except Exception:
        return False


def append_event(record):
    return _append(events_path(), record)


def append_outcome(record):
    return _append(outcomes_path(), record)


def read_jsonl(path, limit=None):
    if not path.exists():
        return []

    rows = []

    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()

                if not line:
                    continue

                try:
                    rows.append(json.loads(line))
                except Exception:
                    # A line being written while this read runs is not a
                    # record yet. Skip it rather than fail the screen.
                    continue

    except OSError:
        return []

    if limit is not None and len(rows) > limit:
        rows = rows[-limit:]

    return rows


def read_events(limit=None):
    return read_jsonl(events_path(), limit=limit)


def read_outcomes(limit=None):
    return read_jsonl(outcomes_path(), limit=limit)


def merge(events, outcomes):
    """Attach each event's measured horizons under `outcomes`."""
    measured = {}

    for row in outcomes:
        event_id = row.get("event_id")
        horizon = row.get("horizon")

        if event_id is None or horizon is None:
            continue

        measured[(event_id, int(horizon))] = row

    merged = []

    for event in events:
        copy = dict(event)
        copy["outcomes"] = {}

        for horizon in HORIZONS:
            row = measured.get((event.get("event_id"), horizon))

            if row is not None:
                copy["outcomes"][str(horizon)] = row

        merged.append(copy)

    return merged


def _summary(rows, measured):
    """Hit rate and mean ATR move at 4, 8 and 16 candles."""
    result = {}

    for horizon in HORIZONS:
        directional = []
        neutral = []

        for event in rows:
            outcome = measured.get((event.get("event_id"), horizon))

            if outcome is None:
                continue

            if int(event.get("direction_sign") or 0) == 0:
                neutral.append(outcome)
            else:
                directional.append(outcome)

        n = len(directional)
        result["n%d" % horizon] = n

        if n:
            hits = sum(1 for row in directional if row.get("hit") is True)
            result["hit%d" % horizon] = round(100.0 * hits / n, 1)

            values = [
                float(row["move_atr"])
                for row in directional
                if row.get("move_atr") is not None
            ]
            result["matr%d" % horizon] = (
                round(sum(values) / len(values), 3) if values else None
            )
        else:
            result["hit%d" % horizon] = None
            result["matr%d" % horizon] = None

        neutral_n = len(neutral)
        result["n_up%d" % horizon] = neutral_n

        if neutral_n:
            ups = sum(1 for row in neutral if row.get("up") is True)
            result["up%d" % horizon] = round(100.0 * ups / neutral_n, 1)
        else:
            result["up%d" % horizon] = None

    result["n"] = result.get("n4") or result.get("n_up4") or 0
    return result


def stats(events, outcomes):
    """Rolling hit rates by timeframe, pattern, pattern x timeframe, tier."""
    measured = {}

    for row in outcomes:
        event_id = row.get("event_id")
        horizon = row.get("horizon")

        if event_id is None or horizon is None:
            continue

        measured[(event_id, int(horizon))] = row

    timeframes = list(getattr(config, "SIGNAL_FEED_TIMEFRAMES", TIMEFRAMES))
    by_timeframe = []

    for timeframe in timeframes:
        rows = [
            event for event in events
            if event.get("timeframe") == timeframe
        ]
        by_timeframe.append({
            "timeframe": timeframe,
            **_summary(rows, measured),
        })

    by_pattern = []

    for pattern in PATTERNS:
        rows = [
            event for event in events
            if event.get("pattern") == pattern
        ]
        by_pattern.append({
            "pattern": pattern,
            **_summary(rows, measured),
        })

    matrix = []

    for timeframe in timeframes:
        for pattern in PATTERNS:
            rows = [
                event for event in events
                if event.get("timeframe") == timeframe
                and event.get("pattern") == pattern
            ]
            matrix.append({
                "timeframe": timeframe,
                "pattern": pattern,
                **_summary(rows, measured),
            })

    by_tier = []

    for tier in TIERS:
        rows = [
            event for event in events
            if event.get("tier") == tier
        ]
        by_tier.append({
            "tier": tier,
            **_summary(rows, measured),
        })

    alerts = sum(
        1 for event in events
        if (event.get("alert") or {}).get("sent") is True
    )

    return {
        "by_timeframe": by_timeframe,
        "by_pattern": by_pattern,
        "matrix": matrix,
        "by_tier": by_tier,
        "total": _summary(events, measured),
        "counts": {
            "events": len(events),
            "outcomes": len(outcomes),
            "alerts_sent": alerts,
            "strong": sum(
                1 for event in events if event.get("tier") == "Strong"
            ),
            "watch": sum(
                1 for event in events if event.get("tier") == "Watch"
            ),
            "info": sum(
                1 for event in events if event.get("tier") == "Info"
            ),
        },
        "since": events[0].get("bar_time") if events else None,
        "until": events[-1].get("bar_time") if events else None,
    }
