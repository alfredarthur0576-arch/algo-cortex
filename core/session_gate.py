"""
Trading session gate
====================

Gold's own market hours are Sun 22:00 to Fri 21:00 UTC - nearly the
whole week. That answers "when is the market open?", which is not the
question here. The question is "when is it worth trading?", and the
answer is the London and New York sessions, not the twenty-odd hours
either side of them.

    London        08:00 - 17:00 UTC
    New York      13:00 - 22:00 UTC
    overlap       13:00 - 17:00 UTC   highest quality

Their union is a continuous 08:00-22:00 UTC with no gap in the middle
of the day. Worth stating plainly, because "London or New York" sounds
like it would exclude midday and it does not - it excludes the quiet
overnight hours at each end.

What this is not
----------------

It is not a volatility filter. Quiet hours are not dead hours; they
are hours when moves are smaller and the spread eats a larger share
of them. Blocking them is a decision about when to be present, made
before any signal exists, so it cannot be talked into or out of by a
particular trade.

What it deliberately does NOT do
-------------------------------

It does not block exits. A position opened at 17:30 and managed
overnight is not re-evaluated against this gate, and nothing here
touches the stop and target enforcement added on 2026-10-12. A
session filter that could abandon an open position would be a stop,
and stops belong to risk/entry.py where they can be seen.
"""

from datetime import datetime, timezone

import config


def _hours_utc(when=None):
    now = when or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now


def active_sessions(when=None):
    """
    Which of the named sessions contain this moment.

    A session may wrap midnight, so the test is written as an
    inequality that handles both shapes rather than assuming
    start < end.
    """
    now = _hours_utc(when)
    hour = now.hour + now.minute / 60.0

    hours = getattr(config, "TRADING_HOURS", {}) or {}
    out = []

    for key, window in hours.items():
        try:
            start, end = float(window[0]), float(window[1])
        except (TypeError, ValueError, IndexError):
            continue

        inside = start <= hour < end if start < end else (
            hour >= start or hour < end)
        if inside:
            out.append(key)

    return out


def session_quality(when=None):
    """
    'overlap', 'london' or 'newyork', or None.

    Ordered so the highest-quality window wins the label when more
    than one applies.
    """
    active = active_sessions(when)
    for key in ("overlap", "london", "newyork"):
        if key in active:
            return key
    return None


def check(when=None):
    """
    Gate the current moment.

    Returns the same verdict shape as every other entry gate, with a
    reason on BOTH outcomes - a gate that says nothing when it passes
    is indistinguishable from a gate that is not running.
    """
    now = _hours_utc(when)
    active = active_sessions(now)
    quality = session_quality(now)

    london = getattr(config, "TRADING_HOURS", {}).get("london", (8, 17))
    newyork = getattr(config, "TRADING_HOURS", {}).get("newyork", (13, 22))

    if active:
        reason = (
            "Inside %s (London %02d:00-%02d:00, New York "
            "%02d:00-%02d:00 UTC). Quality: %s."
            % (", ".join(active), london[0], london[1],
               newyork[0], newyork[1], quality)
        )
    else:
        reason = (
            "Outside London (%02d:00-%02d:00 UTC) and New York "
            "(%02d:00-%02d:00 UTC). Gold is open, but the quiet hours "
            "are where moves are smallest and spread costs the most."
            % (london[0], london[1], newyork[0], newyork[1])
        )

    verdict = {
        "name": "Trading session",
        "pass": bool(active),
        "reason": reason,
        "value": quality or "-",
        "limit": "London + New York",
    }

    return {
        "pass": verdict["pass"],
        "check": verdict,
        "active": active,
        "quality": quality,
        "hour_utc": now.hour + now.minute / 60.0,
    }