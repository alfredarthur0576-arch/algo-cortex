"""
FRED release dates - the scheduled half of the news layer.

WHY FRED
--------

The St. Louis Fed publishes the official release calendar for US
statistical agencies through `fred/releases/dates`. It is free, needs a
key, and returns dated releases rather than a headline stream.

WHAT IT DOES NOT GIVE
---------------------

FRED gives a DATE, not a time of day. The US statistical agencies
release at 08:30 New York (12:30 UTC in winter) and the FOMC announces
at 14:00 New York (19:00 UTC). Stage A therefore labels each event
`time_confidence="assumed"` and uses 12:30 UTC, with 19:00 UTC for an
FOMC statement. An assumed time is honest about what it is; inventing a
confirmed one would not be.

Only names the local impact table knows are emitted. FRED lists hundreds
of low-value releases, and logging them all would bury the ones that
matter without adding a decision the bot can use.
"""
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from .. import classify
from ..model import NewsEvent, utc_iso
from .base import Source, SourceError, SourceUnconfigured

BASE_URL = "https://api.stlouisfed.org/fred/releases/dates"

# 08:30 New York is 12:30 UTC in EST and 13:30 UTC in EDT. Stage A uses
# one labelled assumption rather than carrying a timezone database for a
# field that is already marked assumed.
US_DATA_HOUR_UTC = 12
US_DATA_MINUTE_UTC = 30
FOMC_HOUR_UTC = 19


class FredSource(Source):
    name = "fred"
    requires_key = True

    def __init__(self, transport, api_key=None, days_ahead=45):
        self.transport = transport
        self.api_key = api_key
        self.days_ahead = int(days_ahead)
        self.last_skipped = 0

    def _key(self):
        import os

        return self.api_key or os.environ.get("FRED_API_KEY") or ""

    def fetch(self, now=None):
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        key = self._key()

        if not key:
            raise SourceUnconfigured("FRED_API_KEY is not set")

        start = now.astimezone(timezone.utc).date()
        end = start + timedelta(days=self.days_ahead)

        query = urlencode({
            "api_key": key,
            "file_type": "json",
            "sort_order": "asc",
            "include_release_dates_with_no_data": "true",
            "realtime_start": start.isoformat(),
            "realtime_end": end.isoformat(),
            "limit": 1000,
        })

        body = self.transport.get(BASE_URL + "?" + query, timeout=8.0)

        try:
            payload = json.loads(body)
        except ValueError as error:
            raise SourceError("FRED did not return JSON: %s" % error) from error

        if not isinstance(payload, dict):
            raise SourceError("FRED returned %s, not an object"
                              % type(payload).__name__)

        if payload.get("error_message"):
            raise SourceError("FRED: %s" % payload["error_message"])

        rows = payload.get("release_dates") or []
        fetched_at = utc_iso(now)
        events = []
        self.last_skipped = 0

        for row in rows:
            if not isinstance(row, dict):
                continue

            name = str(row.get("release_name") or "").strip()
            raw_date = str(row.get("date") or "").strip()
            release_id = row.get("release_id")

            if not name or not raw_date or release_id is None:
                continue

            verdict = classify.scheduled(name)

            if not verdict["matched"]:
                self.last_skipped += 1
                continue

            try:
                day = datetime.strptime(raw_date, "%Y-%m-%d").replace(
                    tzinfo=timezone.utc)
            except ValueError:
                self.last_skipped += 1
                continue

            is_fomc = verdict["category"] == "monetary_policy"
            event_at = day.replace(
                hour=FOMC_HOUR_UTC if is_fomc else US_DATA_HOUR_UTC,
                minute=0 if is_fomc else US_DATA_MINUTE_UTC,
            )

            event = NewsEvent(
                event_id="fred:%s:%s" % (release_id, raw_date),
                source="fred",
                source_uid="%s:%s" % (release_id, raw_date),
                name=name,
                # Stored as data. Nothing in gate.py or status.py reads it.
                headline=name,
                category=verdict["category"],
                impact=verdict["impact"],
                currency="USD",
                event_at=utc_iso(event_at),
                fetched_at=fetched_at,
                published_at="",
                confirmed=True,
                time_confidence="assumed",
                url="https://fred.stlouisfed.org/release?rid=%s" % release_id,
                table_version=verdict["table_version"],
            )

            events.append(event)

        return events
