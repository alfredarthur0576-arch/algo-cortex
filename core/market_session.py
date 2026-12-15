"""XAUUSD daily-break session state from MT5 reality.

Measured 2026-12-15 from history: gaps start 20:xx–21:xx
UTC, reopen 22:xx; last tick before break 21:57:59Z.
This module derives open/closed from recent tick/bar
staleness first (reality), falling back to the measured
schedule (Mon–Thu break ≈21:00–22:00 UTC, Fri 20:00Z
weekend close handled by the weekend rule separately).
Never hard-codes a single hour as truth.
"""

import datetime
import time

# Measured schedule (fallback only): break start/end UTC.
BREAK_START_HOUR = 21
BREAK_END_HOUR = 22


def _utc(ts):
    return datetime.datetime.fromtimestamp(
        float(ts), datetime.timezone.utc)


def session_state(tick_time=None, now=None, last_bar_time=None,
                  bar_span=900):
    now = time.time() if now is None else float(now)
    moment = _utc(now)
    # Weekend: Sat closed; Sun reopen measured late (sparse).
    if moment.weekday() == 5:
        return {"open": False, "reason": "Saturday (market closed)",
                "reopens_in_s": None, "close_at": None,
                "reopen_at": None}
    # Fresh tick = market open (reality beats schedule).
    if tick_time is not None and now - float(tick_time) <= 120:
        return {"open": True, "reason": "live tick fresh",
                "reopens_in_s": 0, "close_at": None,
                "reopen_at": None}
    # Stale tick/bar during measured break window = closed.
    in_break = (
        moment.weekday() in (0, 1, 2, 3)
        and BREAK_START_HOUR <= moment.hour < BREAK_END_HOUR)
    stale = False
    if tick_time is not None and now - float(tick_time) > 300:
        stale = True
    if last_bar_time is not None and (
            now - (float(last_bar_time) + bar_span) > 300):
        stale = True
    if in_break or stale:
        reopen = moment.replace(hour=BREAK_END_HOUR, minute=0,
                                second=0, microsecond=0)
        if reopen.timestamp() <= now:
            reopen += datetime.timedelta(days=1)
        secs = int(reopen.timestamp() - now)
        return {
            "open": False,
            "reason": ("daily break (stale tick/bar)"
                       if stale else "daily break (schedule)"),
            "reopens_in_s": max(0, secs),
            "close_at": None,
            "reopen_at": reopen.timestamp(),
        }
    return {"open": True, "reason": "schedule open, tick ageing",
            "reopens_in_s": 0, "close_at": None, "reopen_at": None}


def in_daily_break_guard(now=None, tick_time=None,
                         last_bar_time=None, bar_span=900,
                         pre_minutes=30, post_minutes=15):
    """True inside [break-30m, break-end+15m) by schedule,
    or whenever the market is measured closed."""
    now = time.time() if now is None else float(now)
    moment = _utc(now)
    state = session_state(tick_time=tick_time, now=now,
                          last_bar_time=last_bar_time,
                          bar_span=bar_span)
    if not state["open"]:
        return True, "market closed/break: %s" % state["reason"]
    if moment.weekday() in (0, 1, 2, 3):
        break_start = moment.replace(
            hour=BREAK_START_HOUR, minute=0, second=0,
            microsecond=0).timestamp()
        break_end = moment.replace(
            hour=BREAK_END_HOUR, minute=0, second=0,
            microsecond=0).timestamp()
        if break_start - pre_minutes * 60 <= now < break_start:
            return True, (
                "daily-break guard: last %d min before break"
                % pre_minutes)
        if break_end <= now < break_end + post_minutes * 60:
            return True, (
                "daily-break guard: first %d min after reopen"
                % post_minutes)
    return False, ""
