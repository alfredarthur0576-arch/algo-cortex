"""
Reluctance meter (observe-only): how often MiG sees a signal,
opens a trade, or gets blocked - per gate, with reasons.

Nothing here blocks anything. It exists so reluctance is a
measured number (blocks as % of signals) instead of a feeling,
and so any blocking rule that would have blocked more than
RELUCTANCE_FLAG_PCT (5%, owner-set) of historical signals gets
flagged for owner approval (tools/reluctance_check.py).
"""

import datetime
import json
import os
import threading

import config

INFRASTRUCTURE_GATES = {
    "PRACTICE_ROUTE_GATE", "PRACTICE_INFRASTRUCTURE",
    "PRACTICE_CONFIRMATION", "PRACTICE_DISABLED",
    "route_gate", "autopilot_gate", "exposure_gate",
}


def gate_class(gate):
    return "infrastructure" if str(gate) in INFRASTRUCTURE_GATES else "rule"


def _state_path():
    configured = getattr(config, "RELUCTANCE_STATE_FILE", "")
    if configured:
        return configured
    root = getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")
    return os.path.join(str(root), "reliability", "reluctance.json")


def flag_overblocking(per_gate_counts, signals, threshold_pct=None):
    """
    Pure check: which gates blocked more than threshold_pct of
    the signals seen? Returns flagged gates sorted by share.
    """
    threshold = (float(getattr(config, "RELUCTANCE_FLAG_PCT", 5.0))
                 if threshold_pct is None else float(threshold_pct))
    signals = int(signals or 0)
    flagged = []
    if signals <= 0:
        return flagged
    for gate, count in (per_gate_counts or {}).items():
        if gate_class(gate) != "rule":
            continue
        count = int(count or 0)
        share = count / signals * 100.0
        if share > threshold:
            flagged.append({
                "gate": gate, "count": count,
                "share_pct": round(share, 2),
                "threshold_pct": threshold,
            })
    flagged.sort(key=lambda row: -row["share_pct"])
    return flagged


class ReluctanceMeter:
    def __init__(self, path=None):
        self._path = path or _state_path()
        self._lock = threading.Lock()
        self._days = self._load()

    def _load(self):
        try:
            with open(self._path, encoding="utf-8") as fh:
                data = json.load(fh)
            days = data.get("days") if isinstance(data, dict) else None
            return days if isinstance(days, dict) else {}
        except Exception:
            return {}

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"days": self._days}, fh, indent=1)
            os.replace(tmp, self._path)
        except Exception:
            pass

    @staticmethod
    def _day_key(day):
        if day is None:
            return datetime.datetime.now(
                datetime.timezone.utc).date().isoformat()
        return str(day)[:10]

    def _bucket(self, day):
        return self._days.setdefault(self._day_key(day), {
            "signals": 0, "opened": 0, "blocked": {}, "reasons": {},
        })

    def record_signal(self, day=None):
        with self._lock:
            self._bucket(day)["signals"] += 1
            self._save()

    def record_opened(self, day=None):
        with self._lock:
            self._bucket(day)["opened"] += 1
            self._save()

    def record_blocked(self, gate, reason="", day=None):
        gate = str(gate or "unknown")
        with self._lock:
            bucket = self._bucket(day)
            bucket["blocked"][gate] = int(bucket["blocked"].get(gate, 0)) + 1
            if reason:
                bucket["reasons"][gate] = str(reason)[:200]
            self._save()

    def snapshot(self, day=None):
        key = self._day_key(day)
        with self._lock:
            bucket = dict(self._days.get(key) or {})
        signals = int(bucket.get("signals") or 0)
        opened = int(bucket.get("opened") or 0)
        blocked = {g: int(n) for g, n in
                   (bucket.get("blocked") or {}).items()}
        blocked_total = sum(blocked.values())
        rule_blocked = {g: n for g, n in blocked.items()
                        if gate_class(g) == "rule"}
        infra_blocked = {g: n for g, n in blocked.items()
                         if gate_class(g) == "infrastructure"}
        reasons = bucket.get("reasons") or {}
        per_gate = {}
        for gate, count in sorted(blocked.items(),
                                   key=lambda kv: -kv[1]):
            per_gate[gate] = {
                "count": count,
                "share_pct": (round(count / signals * 100.0, 2)
                              if signals else 0.0),
                "class": gate_class(gate),
                "last_reason": reasons.get(gate, ""),
            }
        rule_total = sum(rule_blocked.values())
        return {
            "date": key,
            "signals": signals,
            "opened": opened,
            "blocked_total": blocked_total,
            "rule_blocked_total": rule_total,
            "infrastructure_blocked_total": sum(infra_blocked.values()),
            "blocked_pct_of_signals": (
                round(blocked_total / signals * 100.0, 2) if signals
                else 0.0),
            "rule_blocked_pct_of_signals": (
                round(rule_total / signals * 100.0, 2) if signals
                else 0.0),
            "per_gate": per_gate,
            "flagged_over_threshold": flag_overblocking(rule_blocked, signals),
            "flag_threshold_pct": float(
                getattr(config, "RELUCTANCE_FLAG_PCT", 5.0)),
        }


_meter = None
_meter_lock = threading.Lock()


def get_meter():
    global _meter
    with _meter_lock:
        if _meter is None:
            _meter = ReluctanceMeter()
        return _meter
