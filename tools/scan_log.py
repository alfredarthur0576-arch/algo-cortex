"""
Where the heartbeat is written.

Separate from the session logs because it is a different question:
the session log records what the bot DECIDED, this records whether the
loop is actually alive and on time. A scanner that reports decisions
from a stale cache looks identical to a healthy one unless the
heartbeats themselves are on disk with timestamps.

Kept deliberately small - one JSON object per line, appended, no
rotation. A heartbeat every 3s is about 28,800 lines a day, which is
a few megabytes; anything heavier would start costing more than the
thing it is measuring.
"""
import json
import os
import threading

import config

_LOCK = threading.Lock()

PATH = None


def log_path():
    global PATH

    if PATH is None:
        directory = getattr(config, "LOG_DIR", "logs")
        os.makedirs(str(directory), exist_ok=True)
        PATH = os.path.join(str(directory), "scan_heartbeat.jsonl")

    return PATH


def write(record):
    """Append one heartbeat. Never raises."""
    if not getattr(config, "SCAN_TICK_LOG", True):
        return

    try:
        with _LOCK:
            with open(log_path(), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, default=str) + "\n")
    except Exception:
        # A logging failure must never stop the scanner.
        pass


def read(limit=None):
    """Read heartbeats back, for verifying the cadence."""
    path = log_path()

    if not os.path.exists(path):
        return []

    rows = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:
                    continue
    except Exception:
        return []

    return rows[-limit:] if limit else rows


def cadence(limit=400):
    """
    The gap between heartbeats, and how many were missed.

    Returns a dict rather than a verdict. It reports what the file
    says and leaves the judgement to the caller, because "is this
    cadence acceptable" depends on what the caller was waiting for.
    """
    rows = read(limit)

    if len(rows) < 2:
        return {
            "samples": len(rows),
            "target_seconds": config.SCAN_INTERVAL_SECONDS,
            "median_gap": None,
            "max_gap": None,
            "missed": None,
        }

    stamps = [r.get("t") for r in rows if isinstance(r.get("t"), (int, float))]
    gaps = [round(stamps[i + 1] - stamps[i], 3) for i in range(len(stamps) - 1)]
    gaps_sorted = sorted(gaps)

    target = config.SCAN_INTERVAL_SECONDS

    # A missed interval means the loop SKIPPED BEATS, not that a beat
    # arrived a millisecond late.
    #
    # The threshold was previously `target * 1.0`, so a measured gap of
    # 3.001s against a 3s target counted as missed. On a correctly
    # running loop that reports a perfect 3.001s median as 7 missed
    # intervals - the measurement contradicting itself, and the
    # heartbeat being declared broken for being on time.
    #
    # A beat is only genuinely missed when the loop took long enough
    # to skip one, which is more than half again the target.
    missed_threshold = target * 1.5

    missed = len([g for g in gaps if g > missed_threshold])

    return {
        "samples": len(stamps),
        "target_seconds": target,
        "median_gap": gaps_sorted[len(gaps_sorted) // 2],
        "max_gap": max(gaps),
        "min_gap": min(gaps),
        "missed": missed,
        "missed_threshold": round(missed_threshold, 2),
        "moved": len([r for r in rows if r.get("moved")]),
    }
