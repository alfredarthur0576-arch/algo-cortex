"""
Signal feed - read-only API payload
==================================

The dashboard gets one JSON object: recent events with their measured
follow-through, and rolling hit rates by timeframe, pattern, pattern x
timeframe and tier.

This is a read path. It opens two files, merges them in memory and
returns a dict.
"""

import config
from signalfeed import store
from signalfeed.feed import status


def _keep(event, tier, timeframe, pattern):
    if tier and str(event.get("tier") or "").lower() != tier.lower():
        return False

    if timeframe and str(event.get("timeframe") or "").upper() != timeframe.upper():
        return False

    if pattern and str(event.get("pattern") or "").lower() != pattern.lower():
        return False

    return True


def api_payload(limit=200, tier=None, timeframe=None, pattern=None):
    limit = max(1, min(int(limit or 200), 1000))

    events = store.read_events()
    outcomes = store.read_outcomes()
    merged = store.merge(events, outcomes)

    rows = [
        event for event in merged
        if _keep(event, tier, timeframe, pattern)
    ][-limit:]
    rows.reverse()

    return {
        "events": rows,
        "stats": store.stats(events, outcomes),
        "status": status(),
        "note": (
            "Alert-only observer. No orders are placed. Hit rates are "
            "measured from logged follow-through and are not proof of an edge."
        ),
        "limits": {
            "daily_alert_cap": int(
                getattr(config, "SIGNAL_FEED_DAILY_ALERT_CAP", 3)
            ),
            "alert_tiers": list(
                getattr(config, "SIGNAL_FEED_ALERT_TIERS", ("Strong",))
            ),
            "alert_timeframes": list(
                getattr(
                    config, "SIGNAL_FEED_ALERT_TIMEFRAMES",
                    ("M15", "H1", "H4"),
                )
            ),
            "logged_timeframes": list(
                getattr(config, "SIGNAL_FEED_TIMEFRAMES", store.TIMEFRAMES)
            ),
            "outcome_horizons": list(
                getattr(config, "SIGNAL_FEED_OUTCOME_HORIZONS", (4, 8, 16))
            ),
        },
        "patterns": list(store.PATTERNS),
    }
