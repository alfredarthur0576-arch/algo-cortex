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
