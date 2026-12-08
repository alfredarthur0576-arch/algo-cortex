"""
logs/scan_decisions.py
======================
Persistent append-only log of strategy scan decisions.

One JSON line per record, written only when the decision, direction, or
blocking rule changes for an instrument, or at most once per minute per
instrument. Always written when confidence is within 10 points of the
confidence bar, so near-miss decisions are never silently dropped.

Never raises: every failure is swallowed so the scanner cannot be
stopped by its own logging.

Rotation: when the active file exceeds 20 MB, it is renamed with a
timestamp suffix and a new file is started. Only the three most recent
rotated files are kept.
"""

import json
import os
import threading
import time
from pathlib import Path

import config

_LOCK = threading.Lock()
_PATH = None

# Last written state per instrument:
# (decision, direction, blocking_rule, last_write_time)
_STATE = {}

MAX_BYTES = 20 * 1024 * 1024  # 20 MB
KEEP_FILES = 3
MIN_INTERVAL_SECONDS = 60  # at most once per minute per instrument
CONFIDENCE_NEAR_BAR_POINTS = 10


def log_path():
    global _PATH

    if _PATH is None:
        directory = getattr(config, "LOG_DIR", "logs")
        os.makedirs(str(directory), exist_ok=True)
        _PATH = Path(str(directory)) / "scan_decisions.jsonl"

    return _PATH


def _rotate_if_needed():
    """Rename the active file and prune old rotations if over the cap."""
    path = log_path()

    try:
        if path.exists() and path.stat().st_size > MAX_BYTES:
            stamp = time.strftime("%Y%m%d_%H%M%S")
            rotated = path.with_name(f"{path.stem}.{stamp}.jsonl")
            path.rename(rotated)

            rotated_files = sorted(
                path.parent.glob(f"{path.stem}.*.jsonl"),
                key=lambda p: p.stat().st_mtime,
            )

            while len(rotated_files) > KEEP_FILES:
                rotated_files[0].unlink()
                rotated_files.pop(0)

    except Exception:
        pass


def _should_write(canonical, decision, direction, blocking_rule,
                  confidence_score, confidence_bar):
    """
    Decide whether this instrument's decision deserves a log line.

    Writes when:
      * the instrument has never been logged, or
      * decision / direction / blocking rule changed since last write, or
      * at least one minute has passed since the last write, or
      * confidence is within 10 points of the confidence bar.

    Returns True and updates state when a write is warranted.
    """
    now = time.time()
    prev = _STATE.get(canonical)

    # Always write when confidence is within 10 points of the bar.
    if confidence_score is not None and confidence_bar is not None:
        try:
            if abs(float(confidence_score) - float(confidence_bar)) <= CONFIDENCE_NEAR_BAR_POINTS:
                _STATE[canonical] = (decision, direction, blocking_rule, now)
                return True
        except (TypeError, ValueError):
            pass

    # First write for this instrument.
    if prev is None:
        _STATE[canonical] = (decision, direction, blocking_rule, now)
        return True

    prev_decision, prev_direction, prev_blocking, prev_time = prev

    # Decision, direction, or blocking rule changed.
    if (decision != prev_decision or
            direction != prev_direction or
            blocking_rule != prev_blocking):
        _STATE[canonical] = (decision, direction, blocking_rule, now)
        return True

    # At most once per minute per instrument.
    if now - prev_time >= MIN_INTERVAL_SECONDS:
        _STATE[canonical] = (decision, direction, blocking_rule, now)
        return True

    return False


def write(record):
    """Append one scan decision record. Never raises."""
    try:
        canonical = record.get("instrument")
        decision = record.get("decision")
        direction = record.get("direction")
        blocking_rule = record.get("blocking_rule")
        # The scanner hands us the confidence SCORE (a number) while
        # older callers and tests hand us the whole assessment dict.
        # Accept both, never assume one: when this only understood a
        # dict, every production row logged confidence=null because the
        # scanner had already extracted the number, which also disabled
        # the "within 10 points of the bar" write rule.
        confidence = record.get("confidence")

        if isinstance(confidence, dict):
            confidence = confidence.get("score")

        try:
            confidence_score = (
                float(confidence) if confidence is not None else None
            )
        except (TypeError, ValueError):
            confidence_score = None
        confidence_bar = record.get("confidence_bar")
        quality = record.get("quality") or {}
        missing_factors = quality.get("missing") if isinstance(quality, dict) else None

        if not _should_write(canonical, decision, direction, blocking_rule,
                             confidence_score, confidence_bar):
            return

        # Build the output record from processed fields, never the raw
        # input, so the log always contains flat, searchable values.
        output = {
            "timestamp": record.get("timestamp") or time.time(),
            "instrument": canonical,
            "direction": direction,
            "score": record.get("score"),
            "confidence": confidence_score,
            "confidence_bar": confidence_bar,
            "decision": decision,
            "blocking_rule": blocking_rule,
            "quality": quality,
            "missing_factors": missing_factors,
        }

        with _LOCK:
            _rotate_if_needed()
            with open(log_path(), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(output, default=str) + "\n")

    except Exception:
        # A logging failure must never stop the scanner.
        pass
