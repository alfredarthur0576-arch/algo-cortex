"""
Control audit: who asked the engine to flatten the book
=======================================================

`POST /api/control/close-all` used to leave no trace except the ledger's
`closed_by=operator`. That word is true but thin: it says a person, not
which person, from where, or through which route. On 2026-10-26 four
positions were flattened through that endpoint and the only surviving
evidence was four records saying `operator` - which is also what the
ledger would have said if a script had called the same URL.

This module writes one append-only JSONL line per control request, under
`logs/control/`, before the action runs and again with its outcome. It
records the source (dashboard button or API call), the timestamp, the
client address and the user agent. Nothing here can stop a request: an
audit line that fails to write must not leave a position the operator
asked to close still open.

The directory is resolved at call time, with an environment override, so
`tests/_isolation.py` can point it at a temporary directory. A path
captured at import could not be redirected afterwards.
"""

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import config


ROOT = config.BASE_DIR / "logs" / "control"


def _root():
    override = os.environ.get("ALGOCORTEX_CONTROL_DIR")

    if override:
        return Path(override)

    return ROOT


def _today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _path(day=None):
    root = _root()
    root.mkdir(parents=True, exist_ok=True)

    return root / f"control-{(day or _today())}.jsonl"


def record(action, source, client_address=None, user_agent=None,
           phase="request", detail=None):
    """
    Append one control-audit line. Never raises into the request path.

    `phase` is "request" before the action and "completed" after it, so
    a close that was asked for but failed is still visible. The pair is
    append-only: neither line is ever rewritten.
    """
    payload = {
        "at": time.time(),
        "at_iso": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "action": action,
        "source": source,
        "phase": phase,
        "client_address": client_address,
        "user_agent": user_agent,
        "detail": detail or {},
    }

    try:
        with _path().open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, default=str) + "\n")

        return True

    except Exception:
        return False


def recent(limit=50):
    """The last `limit` audit lines for today, newest last."""
    target = _path()

    if not target.exists():
        return []

    rows = []

    try:
        with target.open(encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()

                if not line:
                    continue

                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue

    except OSError:
        return []

    return rows[-limit:]
