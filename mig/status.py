"""
MiG status helpers - the heartbeat, derived only from a status snapshot.

READ-ONLY BY CONSTRUCTION
-------------------------
Nothing in this module opens a file, imports `os` or `pathlib`, or knows
where `data/` or `storage/` are. It receives a dictionary the server built
from the engine's own in-memory state and returns a description of it.

That is a requirement, not a preference: the front door must not be able to
answer a question by reading the account files directly, because then two
readers could disagree and the chat would be the one nobody audits. The
snapshot is the single source, and it is the same one the dashboard renders.

`tests/test_mig.py` scans this file's AST and fails if file access appears.
"""
import time

# A scan older than this means the head is not alive, whatever the process
# is doing. Three minutes is the instruction: two missed scans at the
# default interval is already one more than a stall.
ALIVE_WINDOW_SECONDS = 180

GREEN = "green"
AMBER = "amber"
RED = "red"


def scan_age(status, now=None):
    """Seconds since the last scan, or None if there has never been one."""
    last = (status or {}).get("last_scan")

    if not isinstance(last, (int, float)):
        return None

    now = time.time() if now is None else now

    return max(0.0, float(now) - float(last))


def heartbeat(status, now=None):
    """
    The head's state: green while the last scan is fresh, amber while
    entries are paused, red when the engine is gone or the scanner has
    stopped reporting.

    Precedence is deliberate and matches the instruction:

      engine down   -> RED    nothing can be trusted, and no GPS on the face
      entries paused -> AMBER  the operator's chosen state
      stale/never    -> RED    the engine exists but is not scanning
      fresh          -> GREEN  alive, blinking

    The caption always carries the age when there is one, so amber cannot
    quietly hide a scanner that also stopped.
    """
    status = status or {}
    now = time.time() if now is None else now
    age = scan_age(status, now)

    age_text = "no scan yet" if age is None else "last scan %ds ago" % int(age)

    if not status.get("engine_up"):
        return _result(RED, False, "MiG - OFF", age, "the engine is down")

    if status.get("entries_enabled") is False:
        return _result(
            AMBER, False,
            "MiG - paused, entries off, " + age_text,
            age, "entries are paused",
        )

    if age is None:
        return _result(RED, False, "MiG - OFF", age, "no scan has run")

    if age >= ALIVE_WINDOW_SECONDS:
        return _result(RED, False, "MiG - OFF", age, "no scan for %ds"
                       % int(age))

    return _result(GREEN, True, "MiG - alive, " + age_text, age, "scanning")


def _result(state, blinking, caption, age, reason):
    return {
        "state": state,
        "blinking": bool(blinking),
        "caption": caption,
        "age_seconds": None if age is None else round(float(age), 1),
        "reason": reason,
        "window_seconds": ALIVE_WINDOW_SECONDS,
    }


def latest_verdict(status):
    """
    The most recent verdict, as one record.

    The focus instrument wins when the status names one; otherwise gold,
    because that is what this bot trades; otherwise the first decision in
    sorted order. Returns None rather than inventing a verdict - a chat that
    makes one up is worse than one that says it has not looked yet.
    """
    decisions = (status or {}).get("decisions") or {}

    if not isinstance(decisions, dict) or not decisions:
        return None

    focus = (status or {}).get("focus")

    if focus and focus in decisions:
        key = focus
    elif "XAUUSD" in decisions:
        key = "XAUUSD"
    else:
        key = sorted(decisions)[0]

    row = dict(decisions.get(key) or {})
    row["canonical"] = key

    return row


def blocking_of(row):
    """
    The exact refusing rule, its class and its reason.

    `blocking_rule` is authoritative when present. When it is not, the only
    other place a refusal is named is the `skipped` sentence written by the
    autopilot/exposure gates, whose first token is the gate name - never
    guessed beyond that.
    """
    if not row:
        return None

    rule = row.get("blocking_rule")

    if not rule and row.get("skipped"):
        rule = str(row.get("skipped")).split(":")[0].strip().upper() or None

    if not rule:
        return None

    return {
        "rule": str(rule),
        "class": row.get("gate_class") or "",
        "reason": str(row.get("skipped") or row.get("reason") or ""),
    }
