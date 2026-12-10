"""
Signal feed - alert-only, read-only
===================================

A multi-timeframe candlestick observer for XAUUSD.

What it is
----------
Closed candles on M5, M15, H1 and H4 are inspected for the patterns the
project already knows, plus an inside-bar breakout. Each event is given
a top-down tier (Info / Watch / Strong) from the daily and four-hour
trend, the nearest confirmed H1 level, the London/New York session and
the economic calendar. Events are written to JSONL, shown on the
dashboard, and Strong M15/H1/H4 events may be sent to Telegram.

What it is not
--------------
It cannot trade. The package imports no execution, risk, paper or
scanner module and calls no broker function. There is no configuration
flag that turns it into an entry strategy. It records what the market
did after a pattern, which is the only way to find out whether the
pattern is worth anything.

Public API
----------
    observe()             one pass, returning a small summary
    start_background()    start the single daemon observer
    stop_background()     stop it
    status()              last run, last error, limits, log paths
    api_payload()         the read-only dashboard payload
"""

from signalfeed.api import api_payload
from signalfeed.feed import (
    observe,
    running,
    start_background,
    status,
    stop_background,
)
from signalfeed.store import events_path, outcomes_path, set_paths


__all__ = [
    "api_payload",
    "events_path",
    "observe",
    "outcomes_path",
    "running",
    "set_paths",
    "start_background",
    "status",
    "stop_background",
]
