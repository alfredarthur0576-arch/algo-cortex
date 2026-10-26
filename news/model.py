"""
The news record, and the rules a record must satisfy.

ONE SHAPE, ONE PLACE
--------------------

Every source produces dicts in exactly this shape. The dashboard, MiG,
the log and the (Stage C) gate then read the same fields, so a change of
source cannot quietly change what a consumer sees.

The published text field is `headline`. It is DATA. Nothing in this
package evaluates it, and `news/gate.py` and `news/status.py` are tested
to prove they never read it.

TIMES
-----

All timestamps are ISO-8601 UTC strings with a "+00:00" offset, so they
sort correctly as text and cannot be mistaken for local time.
"""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

IMPACTS = ("low", "medium", "high")
IMPACT_RANK = {"low": 1, "medium": 2, "high": 3}

SOURCES = ("fred", "bls", "bea", "fed")

# `confirmed` means "this is a scheduled event on an official calendar".
# RSS items are official publications, not a schedule, and are marked
# confirmed=False so they can never be gated on.
CONFIDENCE = ("confirmed", "assumed", "published", "fetched")


class InvalidEvent(ValueError):
    """A record that must not be logged or shown as if it were valid."""


def utc_iso(value):
    """A datetime -> UTC ISO string. Naive values are taken as UTC."""
    if not isinstance(value, datetime):
        raise InvalidEvent("not a datetime: %r" % (value,))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def parse_iso(value):
    """An ISO string -> aware UTC datetime. Raises InvalidEvent."""
    if not isinstance(value, str) or not value:
        raise InvalidEvent("missing timestamp")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as error:
        raise InvalidEvent("bad timestamp %r: %s" % (value, error)) from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def epoch(value):
    """An ISO string -> Unix seconds. Raises InvalidEvent."""
    return parse_iso(value).timestamp()


@dataclass(frozen=True)
class NewsEvent:
    """One structured news or calendar record."""

    event_id: str
    source: str
    source_uid: str
    name: str
    headline: str
    category: str
    impact: str
    currency: str
    event_at: str
    fetched_at: str
    published_at: str = ""
    confirmed: bool = False
    time_confidence: str = "fetched"
    url: str = ""
    table_version: str = "v1"

    def validate(self):
        if not self.event_id or not isinstance(self.event_id, str):
            raise InvalidEvent("event_id is required")
        if self.source not in SOURCES:
            raise InvalidEvent("source is not on the allow-list: %r"
                               % (self.source,))
        if self.impact not in IMPACTS:
            raise InvalidEvent("impact is not low/medium/high: %r"
                               % (self.impact,))
        if self.time_confidence not in CONFIDENCE:
            raise InvalidEvent("time_confidence is not known: %r"
                               % (self.time_confidence,))
        if not self.currency:
            raise InvalidEvent("currency is required")

        when = parse_iso(self.event_at)

        # A calendar that claims a 1970 release is a parsing fault, not a
        # quiet day. Bound it so the log cannot be poisoned by one.
        if not (1990 <= when.year <= 2100):
            raise InvalidEvent("event_at is outside a believable range: %s"
                               % self.event_at)

        if self.published_at:
            parse_iso(self.published_at)

        parse_iso(self.fetched_at)

        return True

    def to_dict(self):
        self.validate()
        return asdict(self)


def dedupe_key(record):
    """The identity of an event across refreshes."""
    event_id = record.get("event_id")
    if event_id:
        return str(event_id)
    return "%s:%s:%s" % (
        record.get("source"), record.get("source_uid"),
        record.get("event_at"),
    )
