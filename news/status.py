"""
Read-only summary of the news snapshot for MiG and the dashboard.

WHAT THIS MODULE MAY READ
-------------------------

Only structured fields: when, where from, category, impact, currency,
whether the event is confirmed, and the event NAME. It does not read and
must not read the published-text field. `tests/test_news_inert.py` parses
this file and fails if the field name appears in it at all.

That is not decoration. The status path is the one MiG speaks from, and a
status line assembled from an article is one step away from an article
steering a sentence that sounds like the engine's own decision.

NO I/O
------

It receives a snapshot dictionary and returns a dictionary. It opens no
file, imports no network module, and cannot change anything.
"""
from datetime import datetime, timezone

from . import gate

MAX_NEXT = 5


def summarize(snapshot, now=None, limit=MAX_NEXT):
    """
    A small, stable view: status, per-source health, the next scheduled
    events, and the (unwired) would-block verdict.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    overall = (snapshot or {}).get("status") or "NEWS_NOT_FETCHED"
    sources = (snapshot or {}).get("sources") or {}
    events = (snapshot or {}).get("events") or []

    summary = {
        "status": overall,
        "as_of": (snapshot or {}).get("as_of"),
        "generated_at": (snapshot or {}).get("generated_at"),
        "sources": {
            name: {
                "state": value.get("state"),
                "count": value.get("count", 0),
                "error": value.get("error"),
            }
            for name, value in sources.items() if isinstance(value, dict)
        },
        "healthy_sources": sum(
            1 for value in sources.values()
            if isinstance(value, dict) and value.get("state") == "ok"
        ),
        "total_sources": len(sources),
        "next": [],
        "would_block": None,
        "warning": None,
        "blocks_trading": False,
    }

    upcoming = []

    for event in events:
        if not isinstance(event, dict) or not event.get("confirmed"):
            continue

        try:
            stamp = _epoch(event.get("event_at"))
        except Exception:                                          # noqa: BLE001
            continue

        minutes = (stamp - now.timestamp()) / 60.0

        if minutes < -gate.COOLDOWN_MINUTES:
            continue

        upcoming.append((stamp, minutes, event))

    upcoming.sort(key=lambda row: row[0])

    for stamp, minutes, event in upcoming[:max(0, int(limit))]:
        summary["next"].append({
            "name": event.get("name") or "",
            "event_at": event.get("event_at") or "",
            "category": event.get("category") or "",
            "impact": event.get("impact") or "",
            "currency": event.get("currency") or "",
            "source": event.get("source") or "",
            "time_confidence": event.get("time_confidence") or "",
            "minutes_away": round(minutes, 1),
        })

    summary["would_block"] = gate.risk_state(snapshot, when=now)

    if overall == "NEWS_FEED_DOWN":
        summary["warning"] = (
            "News feed is DOWN: no source is delivering. Trading continues "
            "and nothing is refused because of this."
        )
    elif overall == "NEWS_NOT_FETCHED":
        summary["warning"] = (
            "News has not been fetched yet in this process. Trading "
            "continues."
        )

    return summary


def _epoch(value):
    from .model import epoch

    return epoch(value)
