"""
Audit log
=========

Every order attempt, append-only, as JSON lines.

Why this exists
---------------
The first time an order fails against a real broker, the useful
question is "what did the server say?". MT5 returns a numeric
retcode and a short comment, and the comment is written by the
broker's rejection engine. Losing it means guessing. This file keeps
it.

One file per day rather than a single rolling log, so a day of
trading can be read on its own and rotation needs no code.

Written before the result is returned, not after. A log written
after the response can be missing the entry for exactly the request
that crashed the process, which is the one you wanted.
"""

import json
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import config


TEST_BACKEND_NAME = "test-fake"


def _relabel(result):
    """
    Return the result with its backend marked as a test double.

    A frozen dataclass cannot be edited, so a copy is made with the
    replacement. If the copy fails for any reason the original is
    returned rather than losing the record entirely, because a
    mislabelled entry is recoverable and a missing one is not.
    """
    if result is None:
        return None

    try:
        from dataclasses import replace

        return replace(result, backend=TEST_BACKEND_NAME)

    except Exception:
        try:
            import copy

            duplicate = copy.copy(result)
            duplicate.backend = TEST_BACKEND_NAME

            return duplicate

        except Exception:
            return result


# Where order events are journalled.
#
# Overridable because this path is APPEND-ONLY and dated by day, which
# makes it the worst possible place for a test to land: a test that
# places a paper order writes `orders_<today>.jsonl` into the live
# journal, and nothing afterwards can remove it without violating
# append-only. One audit run put 1,243 fabricated order events into
# today's real log - demo_verified, place_attempt, place_filled - for
# a bot that had placed none. The journal then read as though the
# system had been trading all morning.
#
# A test sets ALGOCORTEX_AUDIT_DIR to a temporary directory and the
# fabrication goes somewhere disposable. Absent, which is the default
# and the only thing the engine ever does, the path is unchanged.
LOG_DIR = Path(os.environ.get("ALGOCORTEX_AUDIT_DIR") or
               (Path(__file__).resolve().parent.parent / "storage" / "orders"))

_lock = threading.Lock()

# In-process tail, so the dashboard can show recent attempts without
# re-reading the file. Bounded, because this is a display buffer and
# not an archive; the file on disk is the record of truth.
TAIL_LIMIT = 60
_tail = []


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def _path():
    return LOG_DIR / f"orders_{_today()}.jsonl"


def _fake_binding_active():
    """
    Is the MetaTrader 5 binding currently a test double?

    The tests install a fake module that impersonates MT5 completely,
    including TRADE_RETCODE_DONE. That fidelity is what makes them
    worth writing, and it is also what made the audit log unreadable:
    this project accumulated 171 records claiming backend "mt5" of
    which only 6 were real broker orders. Telling them apart required
    noticing that the doubles carried a four-digit ticket and a null
    entry price, which is an inference, and an inference that was
    gotten wrong.

    The marker is read from the module rather than inferred from the
    payload, so the distinction is recorded rather than deduced.
    """
    module = sys.modules.get("MetaTrader5")

    if module is None:
        return False

    return bool(getattr(module, "__is_fake__", False))


def record(event, request=None, result=None, account=None, extra=None):
    """
    Append one entry. Never raises.

    A failure to write a log must not stop a trade from being
    reported, or an audit trail becomes a way to lose money
    silently. Swallowed here deliberately, and the caller is none
    the wiser.

    Entries written while a fake binding is installed are marked, and
    the backend is rewritten to "test-fake". Leaving the real name in
    place produces a log that claims broker activity that never
    happened, which is worse than no log at all.
    """
    test_traffic = _fake_binding_active()

    if test_traffic:
        result = _relabel(result)

    entry = {
        "at": time.time(),
        "at_iso": datetime.now().isoformat(timespec="seconds"),
        "event": event,
        "account": account,
    }

    if request is not None:
        entry["request"] = {
            "canonical": getattr(request, "canonical", None),
            "direction": getattr(request, "direction", None),
            "lots": getattr(request, "lots", None),
            "stop_loss": getattr(request, "stop_loss", None),
            "take_profit": getattr(request, "take_profit", None),
            "magic": getattr(request, "magic", None),
            "comment": getattr(request, "comment", None),
            "idempotency_key": getattr(request, "idempotency_key", None),
        }

    if result is not None:
        # Only the fields that explain an outcome. `raw` is dropped:
        # MT5 returns a large structure per attempt and keeping it
        # all makes the log unreadable and large.
        entry["result"] = {
            "ok": getattr(result, "ok", None),
            "ticket": getattr(result, "ticket", None),
            "broker_symbol": getattr(result, "broker_symbol", None),
            "entry": getattr(result, "entry", None),
            "retcode": getattr(result, "retcode", None),
            "retcode_comment": getattr(result, "retcode_comment", None),
            "reason": getattr(result, "reason", None),
            "retryable": getattr(result, "retryable", None),
            "backend": getattr(result, "backend", None),
        }

    if extra:
        entry.update(extra)

    if test_traffic:
        entry["test_event"] = True
        entry["backend"] = "test-fake"

    global _tail

    with _lock:
        _tail.append(entry)

        if len(_tail) > TAIL_LIMIT:
            _tail = _tail[-TAIL_LIMIT:]

        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)

            with open(_path(), "a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, default=str) + "\n")

        except OSError:
            pass

    return entry


# ============================================================
# QUARANTINE
# ============================================================
#
# The journal is append-only. A record that should never have been
# written therefore cannot be removed without breaking the one
# property that makes the journal worth keeping. Deleting lines from
# an append-only audit trail is indistinguishable, after the fact,
# from tampering with it.
#
# So quarantined records stay exactly where they are, and a SIDECAR
# manifest names them. Readers skip them; the file is never rewritten.
#
# Identity is the `at` field, the float from time.time() taken as the
# record was written. The journal is append-only, so a record's `at`
# never changes and never collides with another. Line numbers would
# also be stable under append-only, but they break the moment anyone
# rotates or restores the file, and a silently-wrong index would hide
# real orders rather than hide fake ones.

def quarantine_path():
    return LOG_DIR / f"quarantine_{_today()}.json"


def quarantine_keys():
    """The `at` values currently quarantined, or an empty set."""
    path = quarantine_path()
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return {float(k) for k in (data.get("keys") or [])}
    except (OSError, ValueError, TypeError):
        return set()


def quarantine_info():
    """The manifest's metadata, for reporting. Never raises."""
    path = quarantine_path()
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def is_quarantined(entry):
    try:
        return float(entry.get("at")) in quarantine_keys()
    except (TypeError, ValueError):
        return False


def write_manifest(keys, reason, window=None, detail=None):
    """
    Write the sidecar naming quarantined records.

    Refuses to overwrite an existing manifest. A manifest is the only
    record that something was excluded, so silently replacing one would
    lose the previous explanation along with the previous count.
    """
    path = quarantine_path()
    if path.exists():
        raise RuntimeError(
            "A quarantine manifest already exists for %s: %s. Refusing to "
            "overwrite it - the existing one is the record of what was "
            "excluded and why." % (_today(), path)
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    manifest = {
        "journal": str(_path()),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "reason": reason,
        "window": window or {},
        "count": len(keys),
        "keys": sorted(float(k) for k in keys),
        "detail": detail or {},
        "policy": (
            "The journal is append-only and was NOT edited. These records "
            "are named here and skipped by every reader. They are "
            "fabricated test output, not evidence of any order."
        ),
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)
    return manifest


def _not_quarantined(entries):
    keys = quarantine_keys()
    if not keys:
        return list(entries)
    return [e for e in entries
            if not (isinstance(e, dict)
                    and e.get("at") in keys)]


def tail(limit=TAIL_LIMIT):
    """Recent entries, newest last, for the dashboard.

    Quarantined records are skipped. They are test output that reached
    the live journal and must not be displayed as broker activity.
    """
    with _lock:
        return _not_quarantined(list(_tail[-limit:]))


def read_today(limit=500):
    """
    Today's entries from disk.

    Falls back to the in-process tail if the file cannot be read, so
    the screen is never empty just because a file handle failed.
    Quarantined records are skipped here too.
    """
    try:
        with open(_path(), "r", encoding="utf-8") as handle:
            lines = handle.readlines()

        entries = [
            json.loads(line)
            for line in lines[-limit:]
            if line.strip()
        ]
        return _not_quarantined(entries)

    except (OSError, ValueError):
        return tail(limit)


def clear_tail():
    """Display buffer only. The file is the record and is not touched."""
    global _tail

    with _lock:
        _tail = []