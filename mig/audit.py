"""
Action log for the MiG front door.

Every confirmed action is written here before the response leaves the
server: who asked (the operator), through what (the chat), which of the two
actions it was, whether it succeeded, and the entries state on both sides.

This is a `logs/` file. The chat modules are forbidden from touching `data/`
and `storage/` because those hold account state the audit reconciles; this
file is a record of what a person asked for, not a source of truth about the
market, and nothing reads it back into a decision.
"""
import json
import os
import time

import config
from mig.actions import ALLOWED_ACTIONS

FILENAME = "mig_actions.jsonl"


def path(log_dir=None):
    """Resolved at call time, so tests can redirect it."""
    base = log_dir if log_dir is not None else config.LOG_DIR
    return os.path.join(str(base), FILENAME)


def record(action, result, before=None, after=None, now=None, log_dir=None):
    """
    Append one confirmed action. Returns True if it was written.

    `log_dir` exists so a test can prove the write happens without
    touching the live `logs/` directory. The server passes nothing and
    gets `config.LOG_DIR`, resolved at call time.

    A logging failure must not undo the action, so the caller is told and
    the engine carries on. The action already happened; pretending it did
    not because the note could not be written would be the lie.
    """
    row = {
        "at": time.time() if now is None else now,
        "actor": "operator",
        "via": "MiG chat",
        "action": action,
        "allowed_actions": list(ALLOWED_ACTIONS),
        "ok": bool((result or {}).get("ok")),
        "state": (result or {}).get("state"),
        "enabled": (result or {}).get("enabled"),
        "reason": (result or {}).get("reason"),
        "before": before or {},
        "after": after or {},
    }

    target = path(log_dir)

    try:
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)

        with open(target, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, default=str) + "\n")

        return True

    except Exception:
        return False


def recent(limit=20, log_dir=None):
    """The last N actions, newest first. Read-only."""
    target = path(log_dir)
    rows = []

    try:
        with open(target, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:
                    continue
    except Exception:
        return []

    return list(reversed(rows))[:max(0, int(limit))]
